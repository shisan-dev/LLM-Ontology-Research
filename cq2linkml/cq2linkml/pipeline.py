"""Shared pipeline orchestration for the CLI and local web worker.

Stages retain their current artifacts, error semantics and evidence. The CLI
only parses arguments; this module owns the execution order and report state.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .config import get_paths, get_api_key, read_prefs
from .llm import PROVIDERS, LLMClient, LLMError
from .offline import FakeLLM
from .merge import assemble
from .sources import split_segments, verify_segment
from .stages import generate_cqs, generate_fragments
from .coverage import generate_coverage_fragments
from .coverage_v2 import CoverageV2Config, run_coverage_v2
from .extraction import extract_instances_direct_llm
from .validate import (CQ_COVERAGE_METHOD, CQ_COVERAGE_NOTE, check_cq_coverage, format_cq_coverage,
                       validate_consistency, validate_evidence,
                       validate_syntax, validate_template, write_report)

try:
    from .export import export_owl, export_owl_rdfxml, save_schema_mapping
    EXPORT_AVAILABLE, EXPORT_ERROR = True, ""
except ImportError as e:                                  # rdflib 缺失时降级
    EXPORT_AVAILABLE, EXPORT_ERROR = False, f"{type(e).__name__}: {e}"

def _save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def run(args, progress=print) -> Path:
    text = Path(args.input).read_text(encoding="utf-8-sig")
    if not text.strip():
        raise LLMError("输入文本为空。")
    if len(text) > args.max_input_chars:
        raise LLMError(f"输入 {len(text)} 字符超过上限 {args.max_input_chars}；"
                       "长文分块尚未实现，请先精简。")

    # ---- 阶段 0：原文与段落实体 ----
    source_doc = split_segments(text)
    if not source_doc.segments:
        raise LLMError("没有切出任何段落实体（原文可能只有单行短文本）。")
    segment_errors: list[str] = []
    for seg in source_doc.segments:
        segment_errors += verify_segment(seg, text)

    out_dir = (Path(args.output) if args.output
               else get_paths().results /
               (datetime.now().strftime("%Y%m%d-%H%M%S") + "-cq2linkml"))
    out_dir.mkdir(parents=True, exist_ok=bool(args.offline_response))
    (out_dir / "input.txt").write_text(text, encoding="utf-8")

    _save_json(out_dir / "sources.json", {
        "content_hash": source_doc.content_hash,
        "characters": len(text),
        "segment_count": len(source_doc.segments),
        "locator_check": "通过" if not segment_errors else f"{len(segment_errors)} 处不符",
        "segment_errors": segment_errors,
        "segments": [{"segment_id": s.segment_id, "char_start": s.char_start,
                      "char_end": s.char_end, "content_hash": s.content_hash,
                      "content": s.content} for s in source_doc.segments],
    })

    # ---- LLM 客户端 ----
    if args.offline_response:
        client = FakeLLM(Path(args.offline_response))
        provider, model, mode = "offline", "fake-model", "offline"
        progress(f"离线模式：假 LLM 响应目录 {Path(args.offline_response).resolve()}")
    else:
        provider = args.provider or read_prefs()[0]
        model = args.model or read_prefs()[1]
        if provider not in PROVIDERS:
            raise LLMError(f"未知平台 {provider}。")
        key, key_source = ((args.api_key, "页面输入（仅本次进程）")
                           if getattr(args, "api_key", None) else get_api_key())
        client = LLMClient(provider, model, key,
                           cache_dir=get_paths().cache,
                           use_cache=not args.no_cache)
        mode = "live"
        progress(f"平台：{provider}  模型：{model}\n密钥来源：{key_source}")
    progress(f"输出目录：{out_dir}\n")

    _save_json(out_dir / "manifest.json", {
        "tool": "cq2linkml",
        "version": getattr(__import__("cq2linkml"), "__version__", "unknown"),
        "mode": mode, "provider": provider, "model": model,
        "input_file": str(Path(args.input).resolve()),
        "input_characters": len(text),
        "input_content_hash": source_doc.content_hash,
        "segment_count": len(source_doc.segments),
        "n_cqs": args.n_cqs, "retries": args.retries,
        "use_cache": (not args.no_cache) and mode == "live",
        "grounding": args.grounding,
        "tbox_strategy": getattr(args, 'tbox_strategy', 'per-cq'),
    })

    grounding = None
    if args.grounding:
        grounding = {p.strip().upper(): "" for p in args.grounding.split(",") if p.strip()}

    # ---- 运行状态（每阶段 success / failed / partial / skipped）----
    status = {"stage_sources": "success" if not segment_errors else "partial",
              "stage_cq": "pending", "stage_tbox": "pending", "stage_merge": "pending",
              "stage_export": "pending", "stage_validate": "pending",
              "stage_extract": "pending", "stage_instances": "pending",
              "stage_baseline": "skipped"}
    notes = {
        "stage_extract": "直接 LLM 抽取模式（direct_llm），以统一中间模型摘要抽取实例关系。",
        "stage_instances": "规范化实例与关系输出（含来源原句校验）。",
        "stage_baseline": "未执行：需要 A 链路（automatic-KG-creation-with-LLM）用同一输入单独对照运行。",
    }
    errors: dict[str, list[str]] = {}
    if segment_errors:
        errors["stage_sources"] = segment_errors

    validation_report = None

    def extraction_state():
        state = status['stage_extract']
        attempted = state in ('running', 'success', 'failed', 'partial')
        reason = errors.get('stage_extract', [notes['stage_extract']])[0]
        return {'executed': attempted, 'state': state,
                'backend': None if args.offline_response else 'direct_llm',
                'reason': reason}

    def save_status():
        _save_json(out_dir / "status.json", {
            "mode": mode, "provider": provider, "model": model,
            "stages": status, "stage_notes": notes, "errors": errors,
        })
        if validation_report is not None:
            validation_report['layer_5_extraction'] = extraction_state()
            _save_json(out_dir / 'validation_report.json', validation_report)

    def stage_failed(name: str, exc: Exception) -> None:
        status[name] = "failed"
        errors[name] = [f"{type(exc).__name__}: {exc}"]
        save_status()

    # ---- 阶段 1：带证据的 CQ 生成 ----
    progress("[1/5] 生成能力问题（CQ，带证据引用）...")
    try:
        cqs = generate_cqs(client, text, args.n_cqs, out_dir / "stage_cq",
                           retries=args.retries)
        status["stage_cq"] = "success"
    except Exception as e:
        stage_failed("stage_cq", e)
        raise
    progress(f"      {len(cqs)} 条 CQ 已落盘 stage_cq/cqs.json")

    # ---- 阶段 2：逐条 CQ -> TBox 片段（无记忆、含证据定位）----
    strategy = getattr(args, 'tbox_strategy', 'per-cq')
    progress("[2/5] 逐条 CQ 生成 TBox 片段（无记忆独立生成）..." if strategy == 'per-cq'
             else f"[2/5] 需求驱动 TBox 生成（实验策略：{strategy}）...")
    try:
        if strategy == 'per-cq':
            fragments = generate_fragments(client, cqs, source_doc,
                                           out_dir / "stage_tbox", retries=args.retries)
        elif strategy in {'coverage', 'coverage-no-repair'}:
            fragments = generate_coverage_fragments(client, cqs, source_doc,
                out_dir / "stage_tbox", retries=args.retries, repair=strategy == 'coverage')
        elif strategy == 'coverage-v2-full':
            defaults = CoverageV2Config()
            config = CoverageV2Config(**{
                field: getattr(args, 'coverage_v2_' + field, getattr(defaults, field))
                for field in ('relation_requirements', 'decision_audit', 'candidate_reopen',
                              'taxonomy', 'targeted_repair', 'repair_rounds', 'max_attempts')},
                total_token_budget=getattr(args, 'coverage_v2_token_budget', defaults.total_token_budget))
            source = '\n\n'.join(f'[{s.segment_id}]\n{s.content}' for s in source_doc.segments)
            result = run_coverage_v2(client, cqs, source, out_dir / 'stage_tbox', config)
            fragments = result.fragments
            status['stage_tbox'] = result.state
            notes['stage_tbox'] = f'Coverage V2: {result.stop_reason}; semantic accuracy not established.'
            if result.errors:
                errors['stage_tbox'] = result.errors
            save_status()
            if not fragments:
                raise LLMError(f'Coverage V2 stopped without a draft: {result.stop_reason}')
        else:
            raise ValueError(f'Unknown TBox strategy: {strategy}')
        if strategy != 'coverage-v2-full':
            status["stage_tbox"] = "success"
    except Exception as e:
        stage_failed("stage_tbox", e)
        raise
    n_cls = sum(len(f.classes) for f in fragments)
    progress(f"      {len(fragments)} 个片段 / {n_cls} 个类定义")

    # ---- 阶段 3：合并 -> 统一中间模型 + LinkML 模板 ----
    progress("[3/5] 合并片段 -> 统一中间模型 -> LinkML 模板...")
    try:
        template_path, im = assemble(
            fragments, out_dir,
            template_id=args.template_id or "Auto-generated domain template",
            template_name=args.template_name or "cq2linkml_domain",
            grounding=grounding)
        status["stage_merge"] = "success"
    except Exception as e:
        stage_failed("stage_merge", e)
        raise
    progress(f"      模板：{template_path}"
             f"（{len(im.classes)} 类 / {len(im.object_properties)} 对象属性 / "
             f"{len(im.data_properties)} 数据属性）")

    # ---- 阶段 4：同源导出 OWL/Turtle + schema 映射 ----
    progress("[4/5] 从统一中间模型导出 ontology.ttl + schema_mapping.json...")
    if not EXPORT_AVAILABLE:
        status["stage_export"] = "failed"
        errors["stage_export"] = [f"导出依赖不可用（{EXPORT_ERROR}）"]
        progress(f"      跳过：{EXPORT_ERROR}")
    else:
        try:
            export_owl(im, file_path=out_dir / "ontology.ttl")
            export_owl_rdfxml(im, file_path=out_dir / "ontology.owl")
            save_schema_mapping(im, out_dir)
            status["stage_export"] = "success"
            progress(f"      ontology.ttl + ontology.owl + schema_mapping.json 已生成")
        except Exception as e:
            stage_failed("stage_export", e)
            progress(f"      导出失败：{type(e).__name__}: {e}")

    # ---- 阶段 5：分层验收 ----
    progress("[5/7] 分层验收（语法 / 一致性 / 证据 / CQ 覆盖 / 模板）...")
    syntax_errors = validate_syntax(im)
    consistency_errors = validate_consistency(im)
    evidence_errors = validate_evidence(source_doc, im)
    coverage = check_cq_coverage(im, cqs)
    template_errors = validate_template(template_path)
    all_errors = syntax_errors + consistency_errors + evidence_errors + template_errors
    status["stage_validate"] = "success" if not all_errors else "partial"

    validation_report = {
        "note": ("格式与结构检查通过，不等于本体语义正确；"
                 "第 5 层（LLM 直接抽取核对）见 stage_extract 产物。"),
        "layer_1_syntax": {"passed": not syntax_errors, "errors": syntax_errors},
        "layer_2_consistency": {"passed": not consistency_errors,
                                "errors": consistency_errors},
        "layer_3_evidence": {"passed": not evidence_errors, "errors": evidence_errors},
        "layer_4_cq_coverage": coverage,
        "cq_coverage_method": CQ_COVERAGE_METHOD,
        "unresolved": [u.model_dump() for u in im.unresolved],
    }
    save_status()

    # ---- 阶段 6：直接 LLM 实例抽取 ----
    if args.offline_response:
        progress("[6/7] 离线模式跳过实例抽取。")
        status["stage_extract"] = "skipped"
        status["stage_instances"] = "skipped"
        notes['stage_extract'] = '离线夹具回放未尝试实例抽取。'
        notes['stage_instances'] = '离线模式没有实例抽取结果，跳过实例格式化。'
    else:
        progress("[6/7] 直接 LLM 抽取实例与关系（direct_llm）...")
        status['stage_extract'] = 'running'
        save_status()
        try:
            extraction_result = extract_instances_direct_llm(
                client, text, im, out_dir / "stage_extract", retries=args.retries)
            status["stage_extract"] = "success"
            _save_json(out_dir / "stage_extract" / "extraction_result.json",
                       extraction_result.model_dump())
            progress(f"      抽取到 {len(extraction_result.entities)} 个实例, {len(extraction_result.relations)} 条关系")
        except Exception as e:
            stage_failed("stage_extract", e)
            progress(f"      抽取失败：{type(e).__name__}: {e}")
    save_status()

    # ---- 阶段 7：格式化实例结果 ----
    if args.offline_response:
        pass
    else:
        try:
            if status["stage_extract"] == "success":
                extract_dir = out_dir / "stage_extract"
                result_path = extract_dir / "extraction_result.json"
                if result_path.exists():
                    eraw = json.loads(result_path.read_text(encoding="utf-8"))
                    entities = eraw.get("entities", [])
                    relations = eraw.get("relations", [])
                    # 校验证据原句
                    evidence_errors_local: list[str] = []
                    for ent in entities:
                        for attr in ent.get("attributes", []):
                            quote = attr.get("evidence_quote", "")
                            if quote and quote not in text:
                                evidence_errors_local.append(
                                    f"实体 {ent.get('entity_id','?')} 属性 {attr.get('attr_name','?')} "
                                    f"证据原句不在输入文本中: {quote[:60]}")
                    for rel in relations:
                        quote = rel.get("evidence_quote", "")
                        if quote and quote not in text:
                            evidence_errors_local.append(
                                f"关系 {rel.get('source_id','?')}->{rel.get('property_name','?')}->{rel.get('target_id','?')} "
                                f"证据原句不在输入文本中: {quote[:60]}")
                    if evidence_errors_local:
                        status["stage_instances"] = "partial"
                        _save_json(extract_dir / "evidence_check_errors.json", evidence_errors_local)
                    else:
                        status["stage_instances"] = "success"
                    # 记录实例负责人
                    _save_json(out_dir / "stage_instances" / "instances.json", {
                        "extraction_backend": "direct_llm",
                        "entities": entities,
                        "relations": relations,
                        "entity_count": len(entities),
                        "relation_count": len(relations),
                        "evidence_verified": not evidence_errors_local,
                    })
            else:
                status["stage_instances"] = "skipped"
                notes['stage_instances'] = '实例抽取失败，未执行实例格式化。'
        except Exception as e:
            stage_failed("stage_instances", e)
            progress(f"      实例格式化失败：{type(e).__name__}: {e}")

    _save_json(out_dir / "cq_evaluation.json", {
        "generated_cqs": [c.model_dump() for c in cqs],
        "answerability_summary": {
            v: sum(1 for c in cqs if c.answerability == v)
            for v in sorted({c.answerability for c in cqs})},
        "fixture": None,
        "evaluation_scope": "current_run",
        "method": CQ_COVERAGE_METHOD,
        "structural_support": coverage,
        "answer_details": CQ_COVERAGE_NOTE,
    })

    (out_dir / "baseline_comparison.md").write_text(
        "# A 与 A+B 对照\n\n"
        "**未执行。** 本文件不提供任何比较分数或结论。\n\n"
        "- 原因：对照需要 A 链路（`automatic-KG-creation-with-LLM`）用**同一份输入**、"
        "尽可能一致的 provider/model 单独跑一遍，本次运行没有执行 A 链路。\n"
        "- 待比较维度（规格 §5 阶段六）：关系端点完整性、数据属性归属、错误逆关系、"
        "来源追溯、本次 CQ 结构来源关联。基线没有的抽取功能应标「不适用」。\n"
        "- 单次运行只支持本样例结论，不作跨领域泛化证明。\n",
        encoding="utf-8")

    # ---- 报告 ----
    unresolved_text = ("无" if not im.unresolved else "\n".join(
        f"- `{u.element}`：{u.reason}（候选：{'、'.join(u.candidates) or '—'}）"
        for u in im.unresolved))
    coverage_text = format_cq_coverage(coverage)
    stage_text = "\n".join(f"- {k}：{v}" for k, v in status.items())
    extraction_label = {'pending': '未开始', 'running': '运行中', 'success': '已完成',
                        'failed': '失败', 'partial': '部分完成', 'skipped': '已跳过'}[status['stage_extract']]

    report_path = write_report(out_dir, {
        "概览": (f"{len(text)} 字符 / {len(source_doc.segments)} 个段落 -> "
                 f"{len(cqs)} 条 CQ -> {len(fragments)} 个片段 -> "
                 f"{len(im.classes)} 类 / {len(im.object_properties)} 对象属性 / "
                 f"{len(im.data_properties)} 数据属性"),
        "运行模式": f"{mode}（provider={provider}, model={model}）",
        "阶段状态": stage_text,
        "分层验收": (
            f"1 语法结构：{'通过' if not syntax_errors else '发现 ' + str(len(syntax_errors)) + ' 项'}\n"
            f"2 引用/端点/逆关系一致性：{'通过' if not consistency_errors else '发现 ' + str(len(consistency_errors)) + ' 项'}\n"
            f"3 证据定位：{'通过' if not evidence_errors else '发现 ' + str(len(evidence_errors)) + ' 项'}\n"
            f"4 本次 CQ 结构来源关联：见下节（语义可回答性未自动验收）\n"
            f"5 直接实例抽取（direct_llm）：{extraction_label}。"
            f"实例格式化与原句检查：{status['stage_instances']}；不等于语义正确性验收。\n"
            f"OntoGPT/SPIRES：未执行"),
        "本次 CQ 结构来源关联": coverage_text,
        "待确认项": unresolved_text,
        "未执行项": "\n".join(f"- {k}：{v}" for k, v in notes.items()),
        "产物": "\n".join(sorted(
            str(p.relative_to(out_dir)) for p in out_dir.rglob("*") if p.is_file())),
        "接续用法": (f"conda activate ontogpt && cd {out_dir} && "
                     f"cat stage_extract/extraction_result.json"),
    })

    save_status()
    if all_errors:
        progress(f"验收发现 {len(all_errors)} 项问题（状态 partial）：")
        for e in all_errors[:12]:
            progress("  -", e)
        if len(all_errors) > 12:
            progress(f"  ... 其余 {len(all_errors) - 12} 项见 validation_report.json")
    else:
        progress("结构与证据检查通过；CQ 来源关联见报告，语义可回答性未自动验收。")
    for name, state in status.items():
        if state == "skipped":
            progress(f"未执行 {name}：{notes[name]}")
    progress(f"\n报告：{report_path}")
    return out_dir
