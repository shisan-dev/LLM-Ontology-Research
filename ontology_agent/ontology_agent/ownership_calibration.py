"""Phase 0.7 RIO-Style 3-Layer Ownership Calibration (100% Domain-Agnostic, Zero LLM).

Implements the three-layer "ladder" mechanism shared identically by CQ-First and Action-Anchored:
- Layer 0 (Global Policy Contract): Validates LLM-extracted ``globalPolicies`` (``principal_isolation``
  and ``write_confirmation`` bound strictly to the frozen 2-field ``session.*`` namespace).
  NEVER hardcodes ``"User"`` and NEVER fabricates a global policy if the LLM did not extract one.
- Layer 1 (Deterministic Ownership Graph): Pure graph traversal along MANY-TO-ONE edges ONLY
  (``ONE_TO_MANY`` target -> source via ``reverse_name``, ``ONE_TO_ONE`` with FK on target, or direct
  FK property matching ``principal.primary_key``), depth <= 3. Classifies every ObjectType into:
  ``owned(path)``, ``shared``, or ``ambiguous`` (explicit conflict on equal-length shortest paths).
- Layer 2 (Guardrail Calibration + Missing-FK Feedback):
  1. Deterministically injects missing principal-ownership predicates on owned ``objectReference<T>``
     parameters (annotated ``decisionType="inferred"``, ``derivedFrom={...}``, inheriting global evidence).
  2. Deterministically injects missing ``session.userConfirmed == true`` when ``write_confirmation`` was extracted.
  3. Emits ``missing_ownership_path`` audit issues when a ``shared`` ObjectType parameter exhibits
     domain-agnostic ownership cues in source evidence — NEVER auto-fabricates FKs; feeds back to
     shared ``04-repair`` so the LLM adds the FK/link, then re-runs Layer 1-2.
"""
from __future__ import annotations

import copy
import re
from collections import deque
from typing import Any

from .schema import (
    PASCAL,
    AllCondition,
    AnyCondition,
    Comparison,
    Const,
    NotCondition,
    Ontology,
    OntologyIndex,
    PathError,
    ontology_from_data,
    ontology_to_data,
    parse_parameter_type,
    resolve_path,
)

# ---------------------------------------------------------------------------
# Layer 0: Symmetric Cross-Domain Global Policy Prompt Guidance
# (STRICTLY non-retail, non-airline examples: medical clinic / equipment ops!)
# ---------------------------------------------------------------------------
SHARED_GLOBAL_POLICY_GUIDANCE = """【全局治理总则抽取（globalPolicies，严格遵守）】
除局部动作规则外，若文档开篇或总则明确规定了适用于全局写操作的治理前置条件，请在顶层输出 `"globalPolicies"` 列表（若文档未声明对应总则，请保持 `[]`，严禁凭空编造）：
仅允许以下 2 种通用 `kind`（严格绑定已冻结的 2 个 `session.*` 运行时字段）：
1. `principal_isolation`（单主体资源隔离：先核验主体身份，且仅允许操作当前认证主体名下的资源）：
   ```json
   {
     "kind": "principal_isolation",
     "principalObjectType": "Patient",
     "sessionBinding": "session.authenticatedUserId",
     "evidenceIds": ["S2"]
   }
   ```
   其中 `principalObjectType` 必须由原文主体实体的 PascalCase 名称决定（例如医疗场景为 `Patient`、工单运维场景为 `Requester`），且与本体中声明的对象类型一致。
2. `write_confirmation`（写前显式确认：执行更新数据库写操作前须列出详情并获明确确认）：
   ```json
   {
     "kind": "write_confirmation",
     "sessionBinding": "session.userConfirmed",
     "evidenceIds": ["S4"]
   }
   ```
注意：每条 `globalPolicies` 必须附真实原文段落 `evidenceIds`；若某附属对象（如病人的 `InsuranceCard` 或请求人的 `FundingAccount`）在原文中属于主体的个人资料/名下资源，请在该对象上显式建模指向主体的外键属性或 `ONE_TO_MANY` 关系。"""


VALID_GLOBAL_POLICY_KINDS = frozenset({"principal_isolation", "write_confirmation"})


def validate_global_policies(raw_policies: Any, doc: Any) -> list[dict[str, Any]]:
    """Validate optional ``globalPolicies`` list extracted in Layer 0 (shared by both paradigms)."""
    if raw_policies is None:
        return []
    if not isinstance(raw_policies, list):
        raise ValueError("globalPolicies 必须是列表")
    valid_sids = {s.segment_id for s in doc.segments}
    seen_kinds: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_policies):
        if not isinstance(item, dict):
            raise ValueError(f"globalPolicies[{idx}] 必须是对象")
        kind = item.get("kind")
        if kind not in VALID_GLOBAL_POLICY_KINDS:
            raise ValueError(f"globalPolicies[{idx}] 未知 kind：{kind!r}（仅允许 {sorted(VALID_GLOBAL_POLICY_KINDS)}）")
        if kind in seen_kinds:
            raise ValueError(f"globalPolicies 存在重复 kind：{kind}")
        seen_kinds.add(kind)

        eids = item.get("evidenceIds") if "evidenceIds" in item else item.get("evidence_ids")
        if not isinstance(eids, list) or not eids or not all(isinstance(s, str) and s in valid_sids for s in eids):
            raise ValueError(f"globalPolicies.{kind}：evidenceIds 必须引用存在的段落 ID，实际为 {eids!r}")
        if len(eids) != len(set(eids)):
            raise ValueError(f"globalPolicies.{kind}：evidenceIds 不能重复")

        sb = item.get("sessionBinding") or item.get("session_binding")
        if kind == "principal_isolation":
            pot = str(item.get("principalObjectType") or item.get("principal_object_type") or "")
            if re.fullmatch(PASCAL, pot) is None:
                raise ValueError(f"globalPolicies.principal_isolation：principalObjectType 非 PascalCase：{pot!r}")
            if sb != "session.authenticatedUserId":
                raise ValueError("globalPolicies.principal_isolation：sessionBinding 必须为 'session.authenticatedUserId'")
            cleaned.append({
                "kind": "principal_isolation",
                "principalObjectType": pot,
                "sessionBinding": "session.authenticatedUserId",
                "evidenceIds": list(eids),
            })
        else:
            if sb != "session.userConfirmed":
                raise ValueError("globalPolicies.write_confirmation：sessionBinding 必须为 'session.userConfirmed'")
            cleaned.append({
                "kind": "write_confirmation",
                "sessionBinding": "session.userConfirmed",
                "evidenceIds": list(eids),
            })
    return cleaned


# ---------------------------------------------------------------------------
# Layer 1: Deterministic Many-to-One Ownership Graph (Pure Code, Zero LLM)
# ---------------------------------------------------------------------------
def build_ownership_graph(
    ont: Ontology,
    principal_object_type: str,
    *,
    max_depth: int = 3,
) -> dict[str, Any]:
    """Deterministically classify every ObjectType into ``owned``, ``shared``, or ``ambiguous``.

    Strictly traverses MANY-TO-ONE edges ONLY (Child -> Parent):
    - ``ONE_TO_MANY`` link: ``target_object_type`` (many) -> ``source_object_type`` (one) via ``reverse_name``.
    - ``ONE_TO_ONE`` link WITH ``foreign_key_property``: ``target_object_type`` -> ``source_object_type`` via ``reverse_name``.
    - Direct FK property on Child matching ``Parent.primary_key`` (if not already represented by a LinkType
      with that exact ``foreign_key_property`` between the same pair).
    NEVER traverses one-to-many forward edges or ``MANY_TO_MANY`` links.
    """
    principal_ot = ont.object_type(principal_object_type)
    if principal_ot is None:
        return {
            "principalObjectType": principal_object_type,
            "principalFound": False,
            "classifications": {ot.api_name: {"kind": "shared", "reason": "principal_not_found"} for ot in ont.object_types},
            "ambiguousObjectTypes": [],
        }

    # Build directed many-to-one adjacency: parent -> list of (child, step_info)
    # Each step_info = {"nav": str | None, "fkProp": str | None, "linkApiName": str | None, "label": str}
    reverse_edges: dict[str, list[tuple[str, dict[str, Any]]]] = {ot.api_name: [] for ot in ont.object_types}
    covered_fk_pairs: set[tuple[str, str, str]] = set()  # (child, parent, fk_prop)

    for lt in ont.link_types:
        if lt.cardinality == "ONE_TO_MANY" or (lt.cardinality == "ONE_TO_ONE" and lt.foreign_key_property):
            parent = lt.source_object_type
            child = lt.target_object_type
            if parent in reverse_edges and child in reverse_edges and child != parent:
                reverse_edges[parent].append((
                    child,
                    {
                        "nav": lt.reverse_name,
                        "fkProp": lt.foreign_key_property,
                        "linkApiName": lt.api_name,
                        "label": lt.reverse_name,
                    },
                ))
                if lt.foreign_key_property:
                    covered_fk_pairs.add((child, parent, lt.foreign_key_property))

    # Direct FK property edges (when a child declares a property matching another OT's primary_key without LinkType)
    pk_to_parents: dict[str, list[tuple[str, str]]] = {}
    for ot in ont.object_types:
        pk_def = ot.properties.get(ot.primary_key)
        if pk_def is not None:
            pk_to_parents.setdefault(ot.primary_key, []).append((ot.api_name, pk_def.data_type))

    for child_ot in ont.object_types:
        for prop_name, pdef in child_ot.properties.items():
            if prop_name == child_ot.primary_key:
                continue
            for parent_name, parent_pk_dtype in pk_to_parents.get(prop_name, []):
                if parent_name == child_ot.api_name or pdef.data_type != parent_pk_dtype:
                    continue
                if (child_ot.api_name, parent_name, prop_name) in covered_fk_pairs:
                    continue
                # Direct property FK without a LinkType can ONLY terminate directly at principal_object_type
                # (multi-hop traversal without a LinkType cannot navigate via OntologyIndex)
                if parent_name == principal_object_type:
                    reverse_edges[parent_name].append((
                        child_ot.api_name,
                        {
                            "nav": None,
                            "fkProp": prop_name,
                            "linkApiName": None,
                            "label": f"fk:{prop_name}",
                        },
                    ))
                    covered_fk_pairs.add((child_ot.api_name, parent_name, prop_name))

    # BFS backwards from principal_object_type up to max_depth, collecting ALL shortest paths per node
    best_depth: dict[str, int] = {principal_object_type: 0}
    shortest_paths: dict[str, list[list[dict[str, Any]]]] = {principal_object_type: [[]]}
    queue: deque[str] = deque([principal_object_type])

    while queue:
        cur = queue.popleft()
        cur_d = best_depth[cur]
        if cur_d >= max_depth:
            continue
        for child, step in reverse_edges.get(cur, []):
            # A hop without nav (direct FK only) is only valid as the final hop directly into principal
            if step["nav"] is None and cur != principal_object_type:
                continue
            next_d = cur_d + 1
            if child in best_depth and best_depth[child] < next_d:
                continue
            new_paths = [[step] + p for p in shortest_paths[cur]]
            if child not in best_depth:
                best_depth[child] = next_d
                shortest_paths[child] = new_paths
                queue.append(child)
            elif best_depth[child] == next_d:
                # Deduplicate identical label sequences
                existing_keys = {tuple(s["label"] for s in p) for p in shortest_paths[child]}
                for np in new_paths:
                    k = tuple(s["label"] for s in np)
                    if k not in existing_keys:
                        shortest_paths[child].append(np)
                        existing_keys.add(k)

    classifications: dict[str, dict[str, Any]] = {}
    ambiguous_ots: list[str] = []
    for ot in ont.object_types:
        name = ot.api_name
        if name not in shortest_paths:
            classifications[name] = {"kind": "shared", "depth": None, "ownershipPath": []}
            continue
        paths = shortest_paths[name]
        if len(paths) == 1:
            path = paths[0]
            # Build canonical relative DSL segments from an instance of `name` to principal PK:
            # - Depth 0 (principal itself): [principal.primary_key]
            # - Depth >= 1: if last hop has fkProp, stop at parent-of-principal + fkProp (1 fewer hop);
            #   otherwise follow all navs + principal.primary_key.
            if not path:
                dsl_segs = [principal_ot.primary_key]
                nav_variant_segs: list[list[str]] = [[principal_ot.primary_key]]
            else:
                nav_variant_segs = []
                if all(s["nav"] is not None for s in path):
                    full_nav = [s["nav"] for s in path] + [principal_ot.primary_key]
                    nav_variant_segs.append(full_nav)
                if path[-1]["fkProp"] is not None and all(s["nav"] is not None for s in path[:-1]):
                    fk_short = [s["nav"] for s in path[:-1]] + [path[-1]["fkProp"]]
                    dsl_segs = fk_short
                    if fk_short not in nav_variant_segs:
                        nav_variant_segs.append(fk_short)
                else:
                    dsl_segs = nav_variant_segs[0]
            classifications[name] = {
                "kind": "owned",
                "depth": len(path),
                "ownershipPath": [s["label"] for s in path],
                "dslRelativePath": ".".join(dsl_segs),
                "equivalentDslRelativePaths": [".".join(v) for v in nav_variant_segs],
            }
        else:
            ambiguous_ots.append(name)
            classifications[name] = {
                "kind": "ambiguous",
                "depth": best_depth[name],
                "candidatePaths": [[s["label"] for s in p] for p in paths],
            }

    return {
        "principalObjectType": principal_object_type,
        "principalPrimaryKey": principal_ot.primary_key,
        "principalFound": True,
        "maxDepth": max_depth,
        "classifications": classifications,
        "ambiguousObjectTypes": sorted(ambiguous_ots),
    }


# ---------------------------------------------------------------------------
# Layer 2: Normalized AST Check, Guardrail Calibration & Missing-FK Feedback
# ---------------------------------------------------------------------------
def _cond_contains_eq(cond: Any, target_a: str, target_b_options: set[str] | None = None, const_val: Any = None) -> bool:
    """Check normalized AST (left/right order-insensitive) for an ``eq`` comparison."""
    if isinstance(cond, AllCondition):
        return any(_cond_contains_eq(c, target_a, target_b_options, const_val) for c in cond.all)
    if isinstance(cond, AnyCondition):
        return bool(cond.any) and all(_cond_contains_eq(c, target_a, target_b_options, const_val) for c in cond.any)
    if isinstance(cond, NotCondition):
        return False
    if isinstance(cond, Comparison) and cond.op == "eq":
        if target_b_options is not None:
            left = cond.left if isinstance(cond.left, str) else ""
            right = cond.right if isinstance(cond.right, str) else ""
            if left == target_a and right in target_b_options:
                return True
            if right == target_a and left in target_b_options:
                return True
        elif const_val is not None:
            if isinstance(cond.left, str) and cond.left == target_a and isinstance(cond.right, Const) and cond.right.const == const_val:
                return True
    return False


_OWNERSHIP_CUE_RE = re.compile(
    r"(?:\b(?:own|owned|belongs?\s+to|belonging\s+to|in\s+(?:the\s+)?(?:user|customer|patient|member|passenger|requester)?\s*profile|"
    r"their|his|her|personal|requester'?s|customer'?s|user'?s|patient'?s|member'?s|passenger'?s|owner'?s|holder'?s)\b|"
    r"本人|所属|名下|归属|个人资料|账户下|资料中)",
    re.IGNORECASE,
)


def _camel_tokens(name: str) -> set[str]:
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+", name or "")
    return {p.lower() for p in parts if len(p) > 2}


def _collect_ownership_cue_text(ot: Any, at: Any, pid: str) -> str:
    """Gather ONLY evidence/descriptions directly attached to ``ot`` or mentioning ``pid``/``ot``."""
    snippets: list[str] = []
    for ei in ot.evidence_items:
        if ei.quote:
            snippets.append(ei.quote)
    for pdef in ot.properties.values():
        for ei in pdef.evidence_items:
            if ei.quote:
                snippets.append(ei.quote)
    param_def = at.parameters.get(pid)
    if param_def is not None:
        if param_def.display_name:
            snippets.append(param_def.display_name)
        if param_def.description:
            snippets.append(param_def.description)
    # Also scan action-level evidence sentences that specifically mention this object/param tokens
    ot_toks = _camel_tokens(ot.api_name) | _camel_tokens(pid)
    for item_list in (at.evidence_items, *(sc.evidence_items for sc in at.submission_criteria), *(uc.evidence_items for uc in at.unformalized_criteria)):
        for ei in item_list:
            if not ei.quote:
                continue
            for sent in re.split(r"[.!?\n。！？]+", ei.quote):
                s_lc = sent.lower()
                if any(tok in s_lc for tok in ot_toks):
                    snippets.append(sent)
    return "\n".join(snippets)


def _has_ownership_cue(text: str, principal_ot_name: str) -> bool:
    if not text:
        return False
    if _OWNERSHIP_CUE_RE.search(text):
        return True
    p_toks = _camel_tokens(principal_ot_name)
    t_lc = text.lower()
    # Explicitly mentioning principal's profile/account alongside the target object
    if any(pt in t_lc for pt in p_toks) and any(w in t_lc for w in ("profile", "account", "has a", "containing", "资料", "名下")):
        return True
    return False


def _unique_criterion_id(base: str, existing: set[str]) -> str:
    cand = base
    n = 2
    while cand in existing:
        cand = f"{base}{n}"
        n += 1
    existing.add(cand)
    return cand


def _resolve_policy_evidence(policy: dict[str, Any], doc: Any | None) -> list[dict[str, Any]]:
    eids = list(policy.get("evidenceIds", []))
    if not eids:
        return []
    if doc is None:
        return [{"quote": "", "evidenceIds": eids, "sourceCqId": ""}]
    items = []
    for sid in eids:
        seg = doc.get_segment(sid)
        items.append({
            "quote": seg.content if seg is not None else "",
            "evidenceIds": [sid],
            "sourceCqId": "",
        })
    return items


def calibrate_action_guardrails(
    ont: Ontology,
    global_policies: list[dict[str, Any]],
    doc: Any | None = None,
    *,
    max_depth: int = 3,
) -> tuple[Ontology, dict[str, Any]]:
    """Run Layer 1 (Ownership Graph) + Layer 2 (Deterministic Guardrail Calibration & Missing-FK Audit).

    Returns ``(calibrated_ont, report)`` WITHOUT mutating ``ont`` so both ``raw`` and ``+structural``
    can be evaluated side-by-side at zero extra LLM cost.
    """
    if not global_policies:
        return ont, {
            "applied": False,
            "globalPolicies": [],
            "ownershipGraph": None,
            "injectedCriteria": [],
            "injectedCount": 0,
            "ambiguousConflicts": [],
            "missingOwnershipPathIssues": [],
            "missingOwnershipPathDetails": [],
        }

    by_kind = {p["kind"]: p for p in global_policies}
    iso_policy = by_kind.get("principal_isolation")
    conf_policy = by_kind.get("write_confirmation")

    ownership_graph: dict[str, Any] | None = None
    if iso_policy is not None:
        ownership_graph = build_ownership_graph(
            ont, iso_policy["principalObjectType"], max_depth=max_depth
        )

    idx = OntologyIndex.build(ont)
    data = ontology_to_data(ont)
    actions_by_api = {at_d["apiName"]: at_d for at_d in data.get("actionTypes", [])}

    injected: list[dict[str, Any]] = []
    ambiguous_conflicts: list[dict[str, Any]] = []
    missing_fk_issues: list[str] = []
    missing_fk_details: list[dict[str, Any]] = []
    seen_missing_ot: set[tuple[str, str]] = set()

    for at in ont.action_types:
        at_dict = actions_by_api[at.api_name]
        existing_cids = {sc.criterion_id for sc in at.submission_criteria}
        params_types = {pid: parse_parameter_type(p.data_type) for pid, p in at.parameters.items()}

        # 1. Principal isolation calibration via Layer 1 ownership graph
        if iso_policy is not None and ownership_graph is not None and ownership_graph.get("principalFound"):
            principal_ot = ownership_graph["principalObjectType"]
            principal_pk = ownership_graph["principalPrimaryKey"]
            iso_ev = _resolve_policy_evidence(iso_policy, doc)

            for pid, pdef in at.parameters.items():
                ref = params_types[pid]
                if ref.kind not in {"object", "object_list"}:
                    continue
                tgt_ot_name = ref.name
                cls_info = ownership_graph["classifications"].get(tgt_ot_name, {"kind": "shared"})

                if ref.kind == "object_list" and cls_info["kind"] == "owned":
                    # A scalar equality cannot establish ownership for every list member.
                    missing_fk_issues.append(
                        f"missing_ownership_path: 动作 {at.api_name} 参数 {pid} 缺少对集合中每个 {tgt_ot_name} 的归属校验"
                        f"（主体 {principal_ot}）"
                    )
                    missing_fk_details.append({
                        "action": at.api_name, "parameter": pid, "targetObjectType": tgt_ot_name,
                        "principalObjectType": principal_ot, "reason": "unverified_list_ownership",
                    })
                elif cls_info["kind"] == "owned":
                    equiv_paths = {f"param.{pid}.{rp}" for rp in cls_info["equivalentDslRelativePaths"]}
                    already_has = any(
                        _cond_contains_eq(sc.condition, "session.authenticatedUserId", target_b_options=equiv_paths)
                        for sc in at.submission_criteria
                    )
                    if not already_has:
                        canonical_rhs = f"param.{pid}.{cls_info['dslRelativePath']}"
                        # Static path check before injecting!
                        try:
                            resolve_path(idx, canonical_rhs, params_types)
                        except PathError:
                            continue
                        cid = _unique_criterion_id(
                            f"inferredOwnership{pid[0].upper()}{pid[1:]}", existing_cids
                        )
                        new_sc = {
                            "criterionId": cid,
                            "condition": {
                                "left": "session.authenticatedUserId",
                                "op": "eq",
                                "right": canonical_rhs,
                            },
                            "failureMessage": f"当前认证主体无权操作他人名下的 {tgt_ot_name}({pid})",
                            "decisionType": "inferred",
                            "derivedFrom": {
                                "globalPolicyKind": "principal_isolation",
                                "principalObjectType": principal_ot,
                                "parameter": pid,
                                "targetObjectType": tgt_ot_name,
                                "ownershipPath": cls_info["ownershipPath"],
                                "resolvedDslPath": canonical_rhs,
                            },
                            "evidenceItems": iso_ev,
                        }
                        at_dict.setdefault("submissionCriteria", []).append(new_sc)
                        injected.append({
                            "action": at.api_name,
                            "criterionId": cid,
                            "kind": "principal_isolation",
                            "parameter": pid,
                            "targetObjectType": tgt_ot_name,
                            "resolvedDslPath": canonical_rhs,
                        })
                elif cls_info["kind"] == "ambiguous":
                    ambiguous_conflicts.append({
                        "action": at.api_name,
                        "parameter": pid,
                        "targetObjectType": tgt_ot_name,
                        "candidatePaths": cls_info["candidatePaths"],
                    })
                elif cls_info["kind"] == "shared":
                    tgt_ot = ont.object_type(tgt_ot_name)
                    if tgt_ot is not None and (tgt_ot_name, principal_ot) not in seen_missing_ot:
                        cue_text = _collect_ownership_cue_text(tgt_ot, at, pid)
                        if _has_ownership_cue(cue_text, principal_ot):
                            seen_missing_ot.add((tgt_ot_name, principal_ot))
                            issue = (
                                f"missing_ownership_path: 对象类型 {tgt_ot_name}（动作 {at.api_name} 参数 {pid}）"
                                f"在原文证据中存在归属语义，但未发现指向主体 {principal_ot} 的多对一外键或关系路径；"
                                f"请核实并在 {tgt_ot_name} 上补充外键属性 {principal_pk} 及 {principal_ot}->{tgt_ot_name} ONE_TO_MANY 关系。"
                            )
                            missing_fk_issues.append(issue)
                            missing_fk_details.append({
                                "action": at.api_name,
                                "parameter": pid,
                                "targetObjectType": tgt_ot_name,
                                "principalObjectType": principal_ot,
                                "expectedFk": principal_pk,
                            })

        # 2. Write confirmation calibration
        if conf_policy is not None:
            already_conf = any(
                _cond_contains_eq(sc.condition, "session.userConfirmed", const_val=True)
                for sc in at.submission_criteria
            )
            if not already_conf:
                conf_ev = _resolve_policy_evidence(conf_policy, doc)
                cid = _unique_criterion_id("inferredWriteConfirmation", existing_cids)
                new_sc = {
                    "criterionId": cid,
                    "condition": {
                        "left": "session.userConfirmed",
                        "op": "eq",
                        "right": {"const": True},
                    },
                    "failureMessage": "更新数据库前必须先向用户列出详情并获明确确认",
                    "decisionType": "inferred",
                    "derivedFrom": {
                        "globalPolicyKind": "write_confirmation",
                    },
                    "evidenceItems": conf_ev,
                }
                at_dict.setdefault("submissionCriteria", []).append(new_sc)
                injected.append({
                    "action": at.api_name,
                    "criterionId": cid,
                    "kind": "write_confirmation",
                })

    calibrated_ont = ontology_from_data(data, check=True)
    return calibrated_ont, {
        "applied": True,
        "globalPolicies": list(global_policies),
        "ownershipGraph": ownership_graph,
        "injectedCriteria": injected,
        "injectedCount": len(injected),
        "ambiguousConflicts": ambiguous_conflicts,
        "missingOwnershipPathIssues": missing_fk_issues,
        "missingOwnershipPathDetails": missing_fk_details,
    }
