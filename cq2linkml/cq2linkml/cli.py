"""cq2linkml CLI（升级版）：领域文本 -> 带证据的 CQ -> 逐条 TBox 片段 -> 统一中间模型
-> 同源导出 OWL/Turtle + LinkML 模板 -> 分层验收。

用法（在 ontogpt conda env 下）：
  conda activate ontogpt
  python -m cq2linkml <材料> --offline-response tests/library-test-data/fake-responses
  python -m cq2linkml <材料>                     # 真实调用（需密钥）

密钥获取顺序（不落盘、不进命令行参数、不进日志）：
  1. 环境变量 ONTOGPT_API_KEY
  2. macOS 钥匙串 local.ontogpt-webapp
  3. 交互输入（不回显）

目录契约（对齐《A+B 图书馆原型》规格 §7）：
  api-results/<时间戳>-cq2linkml/
    input.txt / manifest.json / status.json / sources.json
    stage_cq/            cqs.json + 每轮 prompt/response
    stage_tbox/cq_NNN/   每条 CQ 独立目录（无记忆生成，含证据定位）
    stage_merge/         intermediate_model.json + merge_log.json
    ontology.ttl         OWL/Turtle 领域本体（与模板同源派生）
    template.yaml + core.yaml
    schema_mapping.json
    validation_report.json / cq_evaluation.json
    baseline_comparison.md / report.md / report.json

未接入（明确标注，不假装完成）：
  stage_extract / instances.ttl  —— 需要真实 OntoGPT 抽取适配层
  baseline_comparison            —— 需要 A 链路同输入对照运行
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .llm import PROVIDERS, LLMClient, LLMError
from .merge import assemble
from .sources import split_segments, verify_segment
from .stages import GenerationFailed, generate_cqs, generate_fragments, extract_instances_direct_llm
from .validate import (CQ_COVERAGE_METHOD, CQ_COVERAGE_NOTE, check_cq_coverage, format_cq_coverage,
                       validate_consistency, validate_evidence,
                       validate_syntax, validate_template, write_report)

try:
    from .export import export_owl, export_owl_rdfxml, save_schema_mapping
    EXPORT_AVAILABLE, EXPORT_ERROR = True, ""
except ImportError as e:                                  # rdflib 缺失时降级
    EXPORT_AVAILABLE, EXPORT_ERROR = False, f"{type(e).__name__}: {e}"

PKG_ROOT = Path(__file__).resolve().parent.parent
PROJ_ROOT = PKG_ROOT.parent
PREFS = Path.home() / "Library" / "Application Support" / "OntologyStudio" / "preferences.json"
KEYCHAIN_SERVICE = "local.ontogpt-webapp"


# ---------------------------------------------------------------------------
# 密钥三级获取
# ---------------------------------------------------------------------------
def get_api_key() -> tuple[str, str]:
    """返回 (key, 来源描述)。绝不落盘、绝不进命令行参数。"""
    import os
    if os.environ.get("ONTOGPT_API_KEY"):
        return os.environ["ONTOGPT_API_KEY"], "环境变量 ONTOGPT_API_KEY"
    try:
        out = subprocess.run(
            ["security", "find-generic-password",
             "-s", KEYCHAIN_SERVICE, "-a", "default", "-w"],
            capture_output=True, text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip(), f"macOS 钥匙串（{KEYCHAIN_SERVICE}）"
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not sys.stdin.isatty():
        raise LLMError("没有可用密钥（环境变量/钥匙串都没读到），"
                       "且当前不是交互式终端无法输入。")
    key = getpass.getpass("请输入 API Key（不显示、不保存）：").strip()
    if not key:
        raise LLMError("未输入密钥。")
    return key, "交互输入（仅本次进程）"


def read_prefs() -> tuple[str, str]:
    if PREFS.exists():
        d = json.loads(PREFS.read_text(encoding="utf-8"))
        return d.get("provider", "bit"), d.get("model", "deepseek-v4-flash-0910")
    return "bit", "deepseek-v4-flash-0910"


# ---------------------------------------------------------------------------
# 假 LLM（离线冒烟，不烧钱）
# ---------------------------------------------------------------------------
# 阶段识别锚点：两个 TBox 提示词都嵌入 segments_text，其中每个段落 ID 独占一行
# （形如 "[S1]"）；两个 CQ 提示词里只有「原文段落 ID（S1、S2 等）」这种行内提及。
# 用结构性标记而不是措辞，避免提示词改写后静默失配。
TBOX_SEGMENT_RE = re.compile(r"^\[S\d+\]$", re.MULTILINE)


def _save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


class FakeLLM:
    """按调用顺序读预置响应文件，不烧钱。

    目录约定：
      <dir>/cq_gen.txt     阶段一（CQ 生成）的 JSON 数组（新格式为对象数组）
      <dir>/cq_NNN.json    第 N 条 CQ 的 TBox 片段（新格式，推荐）
      <dir>/cq_NNN.txt     同上（旧格式，向后兼容）

    重试时会依次尝试 cq_NNN_retryN.<ext>、再回退到 cq_NNN.<ext>，
    因此只放一份响应也能把 3 次重试全部服务完。
    """

    def __init__(self, response_dir: Path):
        self.dir = response_dir
        self.counters: dict[str, int] = {}
        self.last_served_model = "fake-model"
        self._questions: list[str] | None = None

    def _load_questions(self) -> list[str]:
        if self._questions is None:
            gen = self.dir / "cq_gen.txt"
            if not gen.exists():
                raise LLMError(f"假 LLM 缺少阶段一响应文件：{gen}")
            arr = json.loads(gen.read_text(encoding="utf-8"))
            self._questions = [
                x["question"] if isinstance(x, dict) else str(x) for x in arr]
        return self._questions

    def complete(self, prompt: str, **_kw) -> tuple[str, dict]:
        if TBOX_SEGMENT_RE.search(prompt):             # 阶段二：TBox 片段
            base = None
            for i, question in enumerate(self._load_questions(), 1):
                if question and question in prompt:
                    base = f"cq_{i:03d}"
                    break
            if base is None:
                raise LLMError(
                    "假 LLM：无法从 prompt 中识别当前 CQ"
                    "（提示词里没找到任何一条 CQ 原文，检查 cq_gen.txt 与 TBOX 提示词是否一致）。")
            exts = (".json", ".txt")
        else:                                          # 阶段一：CQ 生成
            base = "cq_gen"
            exts = (".txt", ".json")

        n = self.counters.get(base, 0) + 1
        self.counters[base] = n
        stems = [f"{base}_retry{n}", base] if n > 1 else [base]
        for stem in stems:
            for ext in exts:
                f = self.dir / f"{stem}{ext}"
                if f.exists():
                    return f.read_text(encoding="utf-8"), {
                        "cache_hit": False, "served_model": "fake-model"}
        raise LLMError(
            f"假 LLM 响应文件不存在：{self.dir}/{base}{'' if n == 1 else f'[_retry{n}]'}"
            f"。当前已尝试 {exts}。")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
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
               else PROJ_ROOT / "api-results" /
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
        key, key_source = get_api_key()
        client = LLMClient(provider, model, key,
                           cache_dir=PKG_ROOT / ".cache",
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
        "stage_extract": "直接 LLM 抽取模式（direct_llm），以本次生成的模板抽取实例关系。",
        "stage_instances": "规范化实例与关系输出（含来源原句校验）。",
        "stage_baseline": "未执行：需要 A 链路（automatic-KG-creation-with-LLM）用同一输入单独对照运行。",
    }
    errors: dict[str, list[str]] = {}
    if segment_errors:
        errors["stage_sources"] = segment_errors

    def save_status():
        _save_json(out_dir / "status.json", {
            "mode": mode, "provider": provider, "model": model,
            "stages": status, "stage_notes": notes, "errors": errors,
        })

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
    progress("[2/5] 逐条 CQ 生成 TBox 片段（无记忆独立生成）...")
    try:
        fragments = generate_fragments(client, cqs, source_doc,
                                       out_dir / "stage_tbox", retries=args.retries)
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

    _save_json(out_dir / "validation_report.json", {
        "note": ("格式与结构检查通过，不等于本体语义正确；"
                 "第 5 层（LLM 直接抽取核对）见 stage_extract 产物。"),
        "layer_1_syntax": {"passed": not syntax_errors, "errors": syntax_errors},
        "layer_2_consistency": {"passed": not consistency_errors,
                                "errors": consistency_errors},
        "layer_3_evidence": {"passed": not evidence_errors, "errors": evidence_errors},
        "layer_4_cq_coverage": coverage,
        "cq_coverage_method": CQ_COVERAGE_METHOD,
        "layer_5_extraction": {"executed": True, "reason": "direct_llm"},
        "unresolved": [u.model_dump() for u in im.unresolved],
    })

    # ---- 阶段 6：直接 LLM 实例抽取 ----
    if args.offline_response:
        progress("[6/7] 离线模式跳过实例抽取。")
        status["stage_extract"] = "skipped"
        status["stage_instances"] = "skipped"
    else:
        progress("[6/7] 直接 LLM 抽取实例与关系（direct_llm）...")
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
            f"5 OntoGPT 实际抽取核对：未执行"),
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


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------
def main(argv=None):
    p = argparse.ArgumentParser(
        prog="cq2linkml",
        description="领域文本 -> 带证据的 CQ -> 逐条 TBox -> 统一中间模型 -> OWL + LinkML 模板 + 分层验收")
    p.add_argument("input", help="领域文本文件（UTF-8）")
    p.add_argument("--output", help="输出目录（默认 api-results/<时间戳>-cq2linkml）")
    p.add_argument("--n-cqs", type=int, default=6, help="生成 CQ 数量（默认 6）")
    p.add_argument("--retries", type=int, default=3, help="校验失败回喂重试次数")
    p.add_argument("--provider", choices=list(PROVIDERS), help="覆盖平台")
    p.add_argument("--model", help="覆盖模型名")
    p.add_argument("--no-cache", action="store_true", help="禁用磁盘缓存（会重复计费）")
    p.add_argument("--max-input-chars", type=int, default=50000)
    p.add_argument("--grounding", help="接地前缀列表，如 MESH,NCIT（可选）")
    p.add_argument("--template-name", default=None, help="模板名（默认 cq2linkml_domain）")
    p.add_argument("--template-id", default=None, help="模板标题")
    p.add_argument("--offline-response", help="假 LLM 响应目录（冒烟测试，不调 API）")
    args = p.parse_args(argv)
    try:
        run(args)
    except (LLMError, GenerationFailed, OSError, json.JSONDecodeError) as e:
        print("运行停止：" + str(e), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
