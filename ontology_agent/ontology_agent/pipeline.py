"""V2.0-style auditable Palantir ontology build pipeline with bounded monotonic repair."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from .contracts import (accept_monotonic_repair, assemble_and_validate,
                        decode_json_response, validate_cqs, validate_mappings,
                        validate_plan)
from .io import ontology_to_data
from .llm import redact_secrets
from .prompts import build_prompt
from .sources import SourceDocument, split_segments, verify_segment


def _save_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _normalize_case(case_or_text: dict[str, Any] | str) -> tuple[dict[str, Any], SourceDocument]:
    if isinstance(case_or_text, str):
        case: dict[str, Any] = {"text": case_or_text}
    else:
        case = dict(case_or_text)

    if "segments" in case and "text" not in case:
        full = "\n\n".join(s["content"] if "content" in s else s["text"] for s in case["segments"])
        doc = split_segments(full, min_chars=1)
    else:
        text = case.get("text", "")
        if not text.strip():
            raise ValueError("输入业务文本不能为空")
        doc = split_segments(text)

    for seg in doc.segments:
        errs = verify_segment(seg, doc.full_text)
        if errs:
            raise ValueError("; ".join(errs))

    normalized = {
        "apiName": case.get("apiName") or case.get("api_name") or "generated-ontology",
        "displayName": case.get("displayName") or case.get("display_name") or "自动构建本体",
        "goal": case.get("goal", ""),
        "segments": [
            {"id": s.segment_id, "content": s.content, "char_start": s.char_start, "char_end": s.char_end}
            for s in doc.segments
        ],
        "tables": case.get("tables") or {},
    }
    return normalized, doc


def _build_evidence_report(ont_data: dict[str, Any], doc: SourceDocument) -> dict[str, Any]:
    valid_ids = {s.segment_id for s in doc.segments}
    records: list[dict[str, Any]] = []

    def collect(element_id: str, kind: str, node: dict[str, Any], extra_items: list[dict] | None = None):
        items = list(node.get("evidenceItems", []))
        effective_items = items if items else list(extra_items or [])
        seg_ids = [sid for ei in effective_items for sid in ei.get("evidenceIds", [])]
        records.append({
            "element": element_id,
            "kind": kind,
            "decisionType": node.get("decisionType", "explicit"),
            "evidenceIds": seg_ids,
            "valid": bool(seg_ids) and all(sid in valid_ids for sid in seg_ids),
            "evidenceItems": effective_items,
        })

    for ot in ont_data.get("objectTypes", []):
        collect(ot["apiName"], "object_type", ot)
        for pname, pdef in ot.get("properties", {}).items():
            if pdef.get("evidenceItems"):
                collect(f"{ot['apiName']}.{pname}", "property", pdef)
    for it in ont_data.get("interfaceTypes", []):
        collect(it["apiName"], "interface_type", it)
    for lt in ont_data.get("linkTypes", []):
        collect(lt["apiName"], "link_type", lt)
    for at in ont_data.get("actionTypes", []):
        child_items = [
            ei
            for child in (*at.get("submissionCriteria", []), *at.get("unformalizedCriteria", []))
            for ei in child.get("evidenceItems", [])
        ]
        collect(at["apiName"], "action_type", at, extra_items=child_items)
        for sc in at.get("submissionCriteria", []):
            collect(f"{at['apiName']}.{sc['criterionId']}", "submission_criterion", sc)
    for r in ont_data.get("roles", []):
        collect(r["roleId"], "role", r)

    verified = sum(1 for rec in records if rec["valid"])
    return {
        "documentHash": doc.content_hash,
        "segmentCount": len(doc.segments),
        "totalRecords": len(records),
        "verifiedRecords": verified,
        "records": records,
    }


def run_build(
    case_or_text: dict[str, Any] | str,
    complete: Callable[[str], tuple[str, dict]],
    output_dir: Path,
    *,
    max_repairs: int = 2,
    format_retries: int = 1,
    mode: str = "offline",
    on_stage: Callable[[str, str], None] | None = None,
    api_key_to_redact: str | None = None,
) -> dict[str, Any]:
    if not 0 <= max_repairs <= 2 or not 0 <= format_retries <= 2:
        raise ValueError("max_repairs 必须在 0..2，format_retries 必须在 0..2")

    case, doc = _normalize_case(case_or_text)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    _save_json(out / "input.json", case)
    _save_json(
        out / "resolved-evidence.json",
        {s.segment_id: {"quote": s.content, "hash": s.content_hash} for s in doc.segments},
    )
    pkg_files = sorted(Path(__file__).parent.glob("*.py"))
    _save_json(out / "manifest.json", {
        "mode": mode,
        "maxRepairs": max_repairs,
        "formatRetries": format_retries,
        "maxCalls": (4 + max_repairs) * (1 + format_retries),
        "documentHash": doc.content_hash,
        "sources": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in pkg_files},
    })

    calls = 0
    tokens = 0
    unknown_usage = 0

    def notify(stage_name: str, msg: str) -> None:
        if on_stage is not None:
            on_stage(stage_name, msg)

    def run_stage(stage_name: str, prompt_text: str, validator):
        nonlocal calls, tokens, unknown_usage
        current = prompt_text
        for attempt in range(1, format_retries + 2):
            folder = out / stage_name / f"attempt-{attempt}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "prompt.txt").write_text(current, encoding="utf-8")
            calls += 1
            try:
                raw, meta = complete(current)
            except Exception as exc:
                _save_json(folder / "error.json", {"type": type(exc).__name__, "message": str(exc)})
                raise
            safe_raw = redact_secrets(raw, api_key_to_redact)
            safe_meta = json.loads(redact_secrets(json.dumps(meta, ensure_ascii=False), api_key_to_redact))
            (folder / "raw.txt").write_text(safe_raw, encoding="utf-8")
            _save_json(folder / "receipt.json", safe_meta)
            usage = safe_meta.get("usage", {}).get("total_tokens")
            if isinstance(usage, int):
                tokens += usage
            else:
                unknown_usage += 1
            try:
                decoded = decode_json_response(safe_raw)
                validated = validator(decoded)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                _save_json(folder / "validation.json", {"valid": False, "error": str(exc)})
                if attempt > format_retries:
                    raise ValueError(f"{stage_name}：{exc}") from None
                current = (
                    prompt_text
                    + "\n\n上次输出（仅作为失败数据）：\n"
                    + safe_raw
                    + "\n请修正以下格式或结构校验错误：\n"
                    + str(exc)
                )
                continue
            _save_json(folder / "validation.json", {"valid": True})
            return validated
        raise AssertionError("unreachable")

    try:
        notify("cq", "正在识别语义型与操作型能力问题（CQ）")
        cqs = run_stage(
            "01-cq",
            build_prompt("01-cq", {"goal": case["goal"], "segments": case["segments"]}),
            lambda x: validate_cqs(x, doc),
        )
        _save_json(out / "01-cq.json", cqs)

        notify("plan", f"已生成 {len(cqs['cqs'])} 条 CQ，正在制定显式建模决策计划")
        plan = run_stage(
            "02-plan",
            build_prompt("02-plan", {"goal": case["goal"], "segments": case["segments"]}, cqs=cqs),
            lambda x: validate_plan(x, doc, cqs),
        )
        _save_json(out / "02-plan.json", plan)

        notify("generate", f"正在按 {len(plan['decisions'])} 条决策生成 Palantir 三层本体")
        ont, report = run_stage(
            "03-generate",
            build_prompt(
                "03-generate",
                {
                    "apiName": case["apiName"],
                    "displayName": case["displayName"],
                    "goal": case["goal"],
                    "segments": case["segments"],
                },
                cqs=cqs,
                plan=plan,
            ),
            lambda x: assemble_and_validate(x, plan, cqs, doc),
        )
        _save_json(out / "audit-0.json", report)

        repairs = 0
        while report["issues"] and repairs < max_repairs:
            repairs += 1
            notify("repair", f"发现 {len(report['issues'])} 处计划对齐问题，执行第 {repairs} 轮单调修补")
            cand_ont, cand_report = run_stage(
                f"04-repair-{repairs}",
                build_prompt(
                    "04-repair",
                    {"apiName": case["apiName"], "displayName": case["displayName"], "segments": case["segments"]},
                    plan=plan,
                    ontology=ontology_to_data(ont),
                    issues=report["issues"],
                ),
                lambda x: assemble_and_validate(x, plan, cqs, doc),
            )
            accepted, preserved = accept_monotonic_repair(
                ont, report["issues"], cand_ont, cand_report["issues"]
            )
            _save_json(
                out / f"audit-{repairs}.json",
                {"accepted": accepted, "unaffectedPreserved": preserved, **cand_report},
            )
            if accepted:
                ont, report = cand_ont, cand_report

        bindings_data: list[dict[str, Any]] = []
        if case["tables"]:
            notify("map", f"正在为 {len(case['tables'])} 张数据表生成字段绑定")
            bindings = run_stage(
                "05-map",
                build_prompt(
                    "05-map",
                    {"tables": case["tables"]},
                    ontology=ontology_to_data(ont),
                ),
                lambda x: validate_mappings(x, ont, case["tables"]),
            )
            bindings_data = [
                {
                    "objectType": b.object_type,
                    "table": b.table,
                    "primaryKeyColumn": b.primary_key_column,
                    "propertyMappings": b.property_mappings,
                }
                for b in bindings
            ]
        _save_json(out / "mappings.json", {"mappings": bindings_data})

        ont_data = ontology_to_data(ont)
        evidence_report = _build_evidence_report(ont_data, doc)
        unformalized_list = [
            {
                "actionApiName": at.api_name,
                "text": uc.text,
                "reason": uc.reason,
                "evidenceItems": [ei.model_dump(mode="json", by_alias=True) for ei in uc.evidence_items],
            }
            for at in ont.action_types
            for uc in at.unformalized_criteria
        ]
        unformalized_report = {
            "actionUnformalizedCriteria": unformalized_list,
            "planUnsupported": report["unsupported"],
            "unresolved": report["unresolved"],
        }

        _save_json(out / "ontology.json", ont_data)
        _save_json(out / "evidence_report.json", evidence_report)
        _save_json(out / "unformalized_report.json", unformalized_report)

        result = {
            "status": "structurally_aligned" if not report["issues"] else "needs_review",
            "mode": mode,
            "semanticCorrectness": "not_verified",
            "repairs": repairs,
            "calls": calls,
            "reportedTokens": tokens,
            "unknownUsageCalls": unknown_usage,
            "audit": report,
            "cqs": cqs,
            "plan": plan,
            "ontology": ont_data,
            "mappings": bindings_data,
            "evidenceReport": evidence_report,
            "unformalizedReport": unformalized_report,
        }
        _save_json(out / "result.json", result)
        notify("done", f"构建完成：{len(ont.object_types)} 个对象类型，{len(ont.action_types)} 个动作")
        return result
    except Exception as exc:
        _save_json(
            out / "result.json",
            {
                "status": "failed",
                "mode": mode,
                "semanticCorrectness": "not_verified",
                "errorType": type(exc).__name__,
                "error": str(exc),
                "calls": calls,
                "reportedTokens": tokens,
                "unknownUsageCalls": unknown_usage,
            },
        )
        raise
