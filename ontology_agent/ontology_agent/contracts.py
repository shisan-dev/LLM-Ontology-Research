"""V2.0-style build contracts, evidence resolution, plan auditing and monotonic repair."""
from __future__ import annotations

import copy
import re
from typing import Any

from .io import DuplicateKeyError, ontology_from_data, ontology_to_data, parse_json_strict
from .schema import CAMEL, KEBAB, PASCAL, UPPER, Ontology
from .sources import SourceDocument, resolve_evidence_items
from .storage import DataSourceBinding
from .validate import OntologyValidationError

CQ_TYPES = frozenset({
    "object", "link", "interface", "action", "criterion", "governance", "scope", "ambiguity"
})
CQ_KINDS = frozenset({"semantic", "operational"})
EVIDENCE_SUPPORTS = frozenset({"explicit", "modeling_choice", "uncertain"})
DISPOSITIONS = frozenset({"emit", "unresolved", "unsupported", "excluded"})
CHECK_KINDS = frozenset({
    "object_type", "interface_type", "link_type", "action_type",
    "submission_criterion", "role", "marking",
})
CARDINALITIES = frozenset({"ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_MANY"})


def _req(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def _nonempty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def decode_json_response(raw: str) -> Any:
    """Strip optional markdown code fences and decode JSON rejecting duplicate keys."""
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
        elif "\n" in text:
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return parse_json_strict(text)
    except DuplicateKeyError as e:
        raise ValueError(str(e)) from None
    except Exception as e:
        raise ValueError(f"JSON 解析失败：{e}") from None


def check_evidence_ids(ids: Any, doc: SourceDocument, where: str) -> list[str]:
    valid = {s.segment_id for s in doc.segments}
    _req(isinstance(ids, list) and bool(ids), f"{where}：evidence_ids 必须是非空列表")
    _req(all(_nonempty_str(s) and s in valid for s in ids), f"{where}：存在未知段落 ID {ids!r}")
    _req(len(ids) == len(set(ids)), f"{where}：evidence_ids 不能重复")
    return list(ids)


# ---------------------------------------------------------------------------
# Stage 1: CQ contract
# ---------------------------------------------------------------------------
def validate_cqs(value: Any, doc: SourceDocument) -> dict[str, Any]:
    _req(isinstance(value, dict) and set(value) == {"cqs", "unresolved"},
         "CQ 输出根节点只能包含 cqs 和 unresolved")
    _req(isinstance(value["cqs"], list) and len(value["cqs"]) <= 30,
         "cqs 必须为列表且不超过 30 条")
    seen_ids: set[str] = set()
    seen_q: set[str] = set()
    for c in value["cqs"]:
        _req(isinstance(c, dict), "每条 CQ 必须是对象")
        cid = c.get("id") or c.get("cqId")
        _req(_nonempty_str(cid), "CQ 缺少 id")
        _req(_nonempty_str(c.get("question")) and _nonempty_str(c.get("expected_check")),
             f"{cid}：question 和 expected_check 必填")
        _req(c.get("kind") in CQ_KINDS, f"{cid}：kind 必须是 semantic 或 operational")
        _req(c.get("requirement_type") in CQ_TYPES, f"{cid}：未知 requirement_type {c.get('requirement_type')!r}")
        _req(cid not in seen_ids and c["question"].strip() not in seen_q, f"{cid}：CQ ID 或问题重复")
        check_evidence_ids(c.get("evidence_ids"), doc, cid)
        seen_ids.add(cid)
        seen_q.add(c["question"].strip())

    _req(isinstance(value["unresolved"], list), "unresolved 必须是列表")
    pending: set[str] = set()
    for i, u in enumerate(value["unresolved"], 1):
        _req(isinstance(u, dict) and _nonempty_str(u.get("item")) and _nonempty_str(u.get("reason")),
             "unresolved 条目缺少 item/reason")
        u.setdefault("id", f"U{i}")
        _req(_nonempty_str(u["id"]) and u["id"] not in pending, f"unresolved ID 重复或为空：{u.get('id')!r}")
        check_evidence_ids(u.get("evidence_ids"), doc, u["id"])
        pending.add(u["id"])
    return value


# ---------------------------------------------------------------------------
# Stage 2: Modeling plan contract
# ---------------------------------------------------------------------------
def _check_identity(c: dict[str, Any]) -> tuple[str, ...]:
    _req(isinstance(c, dict) and c.get("kind") in CHECK_KINDS, f"未知 check kind：{c!r}")
    k = c["kind"]
    if k == "object_type":
        _req(re.fullmatch(PASCAL, str(c.get("api_name", ""))) is not None, f"object_type api_name 非 PascalCase：{c}")
        _req(re.fullmatch(CAMEL, str(c.get("primary_key", ""))) is not None, f"object_type primary_key 非 camelCase：{c}")
        return (k, c["api_name"])
    if k == "interface_type":
        _req(re.fullmatch(PASCAL, str(c.get("api_name", ""))) is not None, f"interface_type api_name 非 PascalCase：{c}")
        return (k, c["api_name"])
    if k == "link_type":
        _req(re.fullmatch(CAMEL, str(c.get("api_name", ""))) is not None, f"link_type api_name 非 camelCase：{c}")
        _req(re.fullmatch(PASCAL, str(c.get("source", ""))) is not None, f"link_type source 无效：{c}")
        _req(re.fullmatch(PASCAL, str(c.get("target", ""))) is not None, f"link_type target 无效：{c}")
        _req(c.get("cardinality") in CARDINALITIES, f"link_type cardinality 无效：{c}")
        return (k, c["api_name"])
    if k == "action_type":
        _req(re.fullmatch(KEBAB, str(c.get("api_name", ""))) is not None, f"action_type api_name 非 kebab-case：{c}")
        return (k, c["api_name"])
    if k == "submission_criterion":
        _req(re.fullmatch(KEBAB, str(c.get("action_api_name", ""))) is not None, f"criterion action_api_name 无效：{c}")
        _req(re.fullmatch(CAMEL, str(c.get("criterion_id", ""))) is not None, f"criterion_id 非 camelCase：{c}")
        return (k, c["action_api_name"], c["criterion_id"])
    if k == "role":
        _req(re.fullmatch(KEBAB, str(c.get("role_id", ""))) is not None, f"role_id 非 kebab-case：{c}")
        return (k, c["role_id"])
    if k == "marking":
        _req(re.fullmatch(UPPER, str(c.get("marking_id", ""))) is not None, f"marking_id 非 UPPER_SNAKE：{c}")
        return (k, c["marking_id"])
    raise ValueError(f"不支持的 check kind {k!r}")


def validate_plan(plan: Any, doc: SourceDocument, cqs: dict[str, Any]) -> dict[str, Any]:
    _req(isinstance(plan, dict) and set(plan) == {"decisions"} and isinstance(plan["decisions"], list),
         "计划根节点只能包含 decisions 列表")
    cq_ids = {c.get("id") or c.get("cqId") for c in cqs["cqs"]}
    u_ids = {u["id"] for u in cqs["unresolved"]}
    seen_decisions: set[str] = set()
    covered_cqs: set[str] = set()
    emit_checks: dict[tuple[str, ...], dict[str, Any]] = {}

    for d in plan["decisions"]:
        _req(isinstance(d, dict), "每条决策必须是对象")
        did = d.get("id", "R?")
        _req(all(_nonempty_str(d.get(k)) for k in ("id", "claim", "evidence_support", "disposition", "rationale")),
             f"{did}：缺少必填字段")
        _req(did not in seen_decisions, f"{did}：决策 ID 重复")
        seen_decisions.add(did)

        _req(isinstance(d.get("cq_ids"), list) and all(_nonempty_str(i) and i in cq_ids for i in d["cq_ids"]),
             f"{did}：cq_ids 包含未知 CQ ID")
        covered_cqs.update(d["cq_ids"])
        check_evidence_ids(d.get("evidence_ids"), doc, did)
        _req(d["evidence_support"] in EVIDENCE_SUPPORTS, f"{did}：无效 evidence_support")
        _req(d["disposition"] in DISPOSITIONS, f"{did}：无效 disposition")
        refs = d.get("unresolved_ids", [])
        _req(isinstance(refs, list) and all(_nonempty_str(u) and u in u_ids for u in refs),
             f"{did}：未知 unresolved_ids {refs!r}")
        _req(isinstance(d.get("checks"), list), f"{did}：checks 必须是列表")

        if d["disposition"] == "emit":
            _req(d["evidence_support"] != "uncertain", f"{did}：uncertain 证据不能 disposition=emit")
            _req(bool(d["checks"]), f"{did}：disposition=emit 必须提供非空 checks")
        else:
            _req(not d["checks"], f"{did}：disposition={d['disposition']} 必须保持 checks=[]")

        for chk in d["checks"]:
            ident = _check_identity(chk)
            if ident in emit_checks:
                _req(emit_checks[ident] == chk, f"{did}：计划内存在冲突声明 {ident}")
            emit_checks[ident] = chk

    _req(covered_cqs == cq_ids, f"计划漏掉了 CQ：{sorted(cq_ids - covered_cqs)}")

    object_names = {k[1] for k in emit_checks if k[0] == "object_type"}
    action_names = {k[1] for k in emit_checks if k[0] == "action_type"}
    for key_tuple, chk in emit_checks.items():
        if key_tuple[0] == "link_type":
            _req(chk["source"] in object_names and chk["target"] in object_names,
                 f"关系 {chk['api_name']} 引用了计划中未声明的对象类型 {chk['source']}->{chk['target']}")
        if key_tuple[0] == "submission_criterion":
            _req(chk["action_api_name"] in action_names,
                 f"条件 {chk['criterion_id']} 引用了计划中未声明的动作 {chk['action_api_name']}")
    return plan


def pending_records(plan: dict[str, Any], cqs: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    records: dict[str, list[dict[str, Any]]] = {"unresolved": [], "unsupported": []}
    for u in cqs["unresolved"]:
        records["unresolved"].append({
            "source_id": u["id"],
            "item": u["item"],
            "reason": u["reason"],
            "evidence_ids": u["evidence_ids"],
        })
    for d in plan["decisions"]:
        if d["disposition"] == "unresolved" and not d.get("unresolved_ids"):
            records["unresolved"].append({
                "source_id": d["id"],
                "item": d["claim"],
                "reason": d["rationale"],
                "evidence_ids": d["evidence_ids"],
            })
        if d["disposition"] == "unsupported":
            records["unsupported"].append({
                "source_id": d["id"],
                "requirement": d["claim"],
                "reason": d["rationale"],
                "evidence_ids": d["evidence_ids"],
                "target_action": d.get("target_action") or d.get("actionApiName"),
            })
    return records


# ---------------------------------------------------------------------------
# Stage 3: Evidence resolution, Ontology assembly & Plan alignment audit
# ---------------------------------------------------------------------------
def _normalize_provenance_node(node: dict[str, Any], doc: SourceDocument) -> None:
    """Convert shorthand ``evidenceIds`` into program-resolved ``evidenceItems``."""
    raw_ids = node.pop("evidenceIds", None)
    raw_items = node.get("evidenceItems")
    if raw_ids is not None:
        resolved = [ei.model_dump(mode="json", by_alias=True) for ei in resolve_evidence_items(raw_ids, doc)]
        existing = list(raw_items or [])
        node["evidenceItems"] = existing + resolved
    elif raw_items:
        fixed = []
        for ei in raw_items:
            eids = ei.get("evidenceIds") or ei.get("evidence_ids") or []
            check_evidence_ids(eids, doc, "evidenceItems")
            cq_id = ei.get("sourceCqId") or ei.get("source_cq_id") or ""
            for resolved_ei in resolve_evidence_items(eids, doc, source_cq_id=cq_id):
                fixed.append(resolved_ei.model_dump(mode="json", by_alias=True))
        node["evidenceItems"] = fixed


def assemble_ontology_data(
    raw_ontology: Any,
    plan: dict[str, Any],
    cqs: dict[str, Any],
    doc: SourceDocument,
) -> dict[str, Any]:
    _req(isinstance(raw_ontology, dict), "生成的本体必须是 JSON 对象")
    data = copy.deepcopy(raw_ontology)

    for ot in data.get("objectTypes", []):
        _normalize_provenance_node(ot, doc)
        for pdef in (ot.get("properties") or {}).values():
            _normalize_provenance_node(pdef, doc)
    for it in data.get("interfaceTypes", []):
        _normalize_provenance_node(it, doc)
        for pdef in (it.get("properties") or {}).values():
            _normalize_provenance_node(pdef, doc)
    for lt in data.get("linkTypes", []):
        _normalize_provenance_node(lt, doc)
    for r in data.get("roles", []):
        _normalize_provenance_node(r, doc)
    for at in data.get("actionTypes", []):
        _normalize_provenance_node(at, doc)
        for sc in at.get("submissionCriteria", []):
            _normalize_provenance_node(sc, doc)
        for uc in at.get("unformalizedCriteria", []):
            _normalize_provenance_node(uc, doc)

    # Inject CQ items from Stage 1
    data["competencyQuestions"] = [
        {
            "cqId": c.get("id") or c.get("cqId"),
            "question": c["question"],
            "kind": c["kind"],
            "evidenceItems": [
                ei.model_dump(mode="json", by_alias=True)
                for ei in resolve_evidence_items(c["evidence_ids"], doc, source_cq_id=c.get("id") or c.get("cqId"))
            ],
        }
        for c in cqs["cqs"]
    ]

    # Attach unsupported plan decisions onto their target action's unformalizedCriteria
    actions_by_name = {at.get("apiName") or at.get("api_name"): at for at in data.get("actionTypes", [])}
    for u in pending_records(plan, cqs)["unsupported"]:
        target_act = u.get("target_action")
        if target_act and target_act in actions_by_name:
            at_dict = actions_by_name[target_act]
            lst = at_dict.setdefault("unformalizedCriteria", [])
            if not any(item.get("text") == u["requirement"] for item in lst):
                lst.append({
                    "text": u["requirement"],
                    "reason": u["reason"],
                    "evidenceItems": [
                        ei.model_dump(mode="json", by_alias=True)
                        for ei in resolve_evidence_items(u["evidence_ids"], doc)
                    ],
                })
    return data


def audit_against_plan(ont: Ontology, plan: dict[str, Any], cqs: dict[str, Any]) -> dict[str, Any]:
    issues: list[str] = []
    for d in plan["decisions"]:
        if d["disposition"] != "emit":
            continue
        for chk in d["checks"]:
            kind = chk["kind"]
            if kind == "object_type":
                ot = ont.object_type(chk["api_name"])
                if ot is None:
                    issues.append(f"缺少计划声明的对象类型 {chk['api_name']}")
                elif ot.primary_key != chk["primary_key"]:
                    issues.append(
                        f"对象类型 {chk['api_name']} 主键应为 {chk['primary_key']}，实际为 {ot.primary_key}"
                    )
            elif kind == "interface_type":
                if ont.interface_type(chk["api_name"]) is None:
                    issues.append(f"缺少计划声明的接口 {chk['api_name']}")
            elif kind == "link_type":
                lt = ont.link_type(chk["api_name"])
                if lt is None:
                    issues.append(f"缺少计划声明的关系 {chk['api_name']}")
                elif (lt.source_object_type, lt.target_object_type, lt.cardinality) != (
                    chk["source"], chk["target"], chk["cardinality"]
                ):
                    issues.append(f"关系 {chk['api_name']} 端点或基数与计划不一致")
            elif kind == "action_type":
                if ont.action_type(chk["api_name"]) is None:
                    issues.append(f"缺少计划声明的动作 {chk['api_name']}")
            elif kind == "submission_criterion":
                at = ont.action_type(chk["action_api_name"])
                if at is None:
                    issues.append(f"动作 {chk['action_api_name']} 不存在，无法承载条件 {chk['criterion_id']}")
                elif not any(sc.criterion_id == chk["criterion_id"] for sc in at.submission_criteria):
                    issues.append(
                        f"动作 {chk['action_api_name']} 缺少计划声明的提交条件 {chk['criterion_id']}"
                    )
            elif kind == "role":
                if ont.role(chk["role_id"]) is None:
                    issues.append(f"缺少计划声明的角色 {chk['role_id']}")
            elif kind == "marking":
                if not any(m.marking_id == chk["marking_id"] for m in ont.markings):
                    issues.append(f"缺少计划声明的 Marking {chk['marking_id']}")

    pending = pending_records(plan, cqs)
    return {
        "issues": issues,
        "unresolved": pending["unresolved"],
        "unsupported": pending["unsupported"],
    }


def assemble_and_validate(
    raw_ontology: Any,
    plan: dict[str, Any],
    cqs: dict[str, Any],
    doc: SourceDocument,
) -> tuple[Ontology, dict[str, Any]]:
    assembled = assemble_ontology_data(raw_ontology, plan, cqs, doc)
    try:
        ont = ontology_from_data(assembled, check=True)
    except OntologyValidationError as e:
        raise ValueError(str(e)) from None
    report = audit_against_plan(ont, plan, cqs)
    return ont, report


# ---------------------------------------------------------------------------
# Stage 4: Monotonic repair guard (adapted from V2.0)
# ---------------------------------------------------------------------------
def ontology_items(ont: Ontology) -> dict[tuple[str, str], dict[str, Any]]:
    data = ontology_to_data(ont)
    items: dict[tuple[str, str], dict[str, Any]] = {}
    for ot in data.get("objectTypes", []):
        items[("object_type", ot["apiName"])] = ot
    for it in data.get("interfaceTypes", []):
        items[("interface_type", it["apiName"])] = it
    for lt in data.get("linkTypes", []):
        items[("link_type", lt["apiName"])] = lt
    for at in data.get("actionTypes", []):
        items[("action_type", at["apiName"])] = at
    for r in data.get("roles", []):
        items[("role", r["roleId"])] = r
    for m in data.get("markings", []):
        items[("marking", m["markingId"])] = m
    return items


def accept_monotonic_repair(
    old_ont: Ontology,
    old_issues: list[str],
    new_ont: Ontology,
    new_issues: list[str],
) -> tuple[bool, bool]:
    """Return ``(accepted, unaffected_preserved)``.

    A repair is accepted iff it strictly reduces the issue set (no new issues)
    and leaves every element not named in ``old_issues`` byte-identical.
    """
    old_set = set(old_issues)
    new_set = set(new_issues)
    old_items = ontology_items(old_ont)
    new_items = ontology_items(new_ont)
    affected = {
        key_tuple
        for key_tuple in old_items
        if any(key_tuple[1] in issue for issue in old_issues)
    }
    preserved = all(
        k in new_items and new_items[k] == v
        for k, v in old_items.items()
        if k not in affected
    )
    return (new_set < old_set and preserved), preserved


# ---------------------------------------------------------------------------
# Stage 5: DataSourceBinding mapper contract
# ---------------------------------------------------------------------------
def validate_mappings(
    payload: Any,
    ont: Ontology,
    tables: dict[str, dict[str, Any]],
) -> list[DataSourceBinding]:
    _req(isinstance(payload, dict) and "mappings" in payload and isinstance(payload["mappings"], list),
         "映射输出必须包含 mappings 列表")
    bindings: list[DataSourceBinding] = []
    mapped_tables: set[str] = set()
    for item in payload["mappings"]:
        _req(isinstance(item, dict), "每条映射必须是对象")
        try:
            binding = DataSourceBinding.from_v20(item)
        except KeyError as e:
            raise ValueError(f"映射缺少字段 {e}") from None
        ot = ont.object_type(binding.object_type)
        _req(ot is not None, f"映射引用了未知对象类型 {binding.object_type}")
        tbl = tables.get(binding.table)
        _req(tbl is not None, f"映射引用了未知数据表 {binding.table}")
        cols = set(tbl.get("columns", []))
        _req(binding.primary_key_column in cols,
             f"映射表 {binding.table} 缺少主键列 {binding.primary_key_column}")
        for prop_name, col_name in binding.property_mappings.items():
            _req(prop_name in ot.properties, f"映射属性 {ot.api_name}.{prop_name} 不存在")
            _req(col_name in cols, f"映射列 {binding.table}.{col_name} 不存在")
        missing_req = [
            p for p, pdef in ot.properties.items()
            if pdef.required and p not in binding.property_mappings
        ]
        _req(not missing_req, f"{ot.api_name} 映射遗漏必填属性 {missing_req}")
        bindings.append(binding)
        mapped_tables.add(binding.table)
    _req(mapped_tables == set(tables), f"存在未映射的数据表：{sorted(set(tables) - mapped_tables)}")
    return bindings
