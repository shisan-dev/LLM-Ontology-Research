"""Phase 0.5 frozen deterministic schema mapper, 39-constraint evaluator, honesty auditor, and multi-run harness.

Design principles (pre-registered before Phase 0.5 live runs):
1. Zero domain hardcoding: all examples in SHARED_DSL_GUIDANCE come from cross-domain
   equipment-maintenance / work-order scenarios, never from retail.
2. Symmetric guidance: CQ-First (builder.py) and Action-Anchored (verb_builder.py)
   receive the exact same formalization-boundary, entity-identity, and non-write rules.
3. Frozen deterministic mapper: maps predicted ObjectTypes, Properties, LinkTypes,
   ActionTypes, and Parameters to gold evaluation contracts using only structural/lexical/
   evidence signals (zero LLM calls, zero manual fallback; unmapped items are hard failures).
4. Paired honesty metrics: reports both Fabrication Rate (target 0%) and Over-Abstention
   Rate (target <= 30%), plus 39-constraint coverage and union Schema Bloat (< 10%).
"""
from __future__ import annotations

import json
import math
import re
import statistics
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .runtime import ActionExecutor, Actor, ObjectStore, OntologyQuery, SessionContext, StorageError
from .schema import (
    AllCondition,
    AnyCondition,
    Comparison,
    Const,
    NotCondition,
    Ontology,
    StructuredParamBinding,
    ontology_from_data,
)
from .tool_guardrail import ToolGuardrailWrapper, compute_session_auth_mount_rate

# ---------------------------------------------------------------------------
# Shared symmetric guidance (character-for-character identical across paradigms!)
# Uses ONLY cross-domain maintenance/work-order examples (ZERO retail fields).
# ---------------------------------------------------------------------------
SHARED_DSL_GUIDANCE = """【形式化边界、实体一致性与非写操作规则（严格遵守）】
1. 确定性会话命名空间（仅允许以下 2 个确定性运行时字段）：
   - session.authenticatedUserId（string，由身份查询工具返回值确定性写入）：当政策要求“先完成身份认证且仅操作当前认证用户本人的记录”时，必须比较所有权路径，例如：
     {"left": "session.authenticatedUserId", "op": "eq", "right": "param.workOrder.requesterId"} 或 {"left": "session.authenticatedUserId", "op": "eq", "right": "param.technician.technicianId"}（不要只写 non_empty）。
   - session.userConfirmed（boolean，由宿主侧 Propose→Confirm 协议确定性写入）：当政策要求更新数据库前必须先列出详情并获明确确认时，必须写：
     {"left": "session.userConfirmed", "op": "eq", "right": {"const": true}}。
2. 必须形式化入 submissionCriteria 的规则（严禁过度保守地丢进 unformalizedCriteria）：
   - 单对象状态/枚举校验：{"left": "param.workOrder.status", "op": "eq", "right": {"const": "OPEN"}}
   - 双对象或跨属性相等/不等/所有权/可用性比较：例如
     {"left": "param.newPart.equipmentTypeId", "op": "eq", "right": "param.oldPart.equipmentTypeId"}、
     {"left": "param.newPart.partId", "op": "neq", "right": "param.oldPart.partId"}、
     {"left": "param.newPart.inStock", "op": "eq", "right": {"const": true}}、
     {"left": "param.funding.ownerId", "op": "eq", "right": "param.workOrder.requesterId"}
   - 条件分支与金额阈值比较（如某类凭证须覆盖总成本，或退回原账户/指定凭证）：例如
     {"any": [{"left": "param.funding.kind", "op": "neq", "right": {"const": "voucher"}}, {"left": "param.funding.balance", "op": "gte", "right": "param.workOrder.totalCost"}]}
   - 必填文本非空校验：{"left": "param.newLocation", "op": "non_empty"}。
   - 若某动作需要比较“旧实体 vs 新实体”（例如替换配件），应直接声明独立对象引用参数（如 oldPart: objectReference<SparePart>、newPart: objectReference<SparePart>），无需人为包装成多余中间表。
3. 必须诚实放入 unformalizedCriteria（严禁强行编造假谓词）：
   - 跨属性算术运算后再比较（例如新旧成本差额 `newPart.cost - oldPart.cost <= voucher.balance`）；
   - 对话意图完备性检查（例如“确认请求人已一次性列全所有待变更条目”，无法从系统状态确定性计算）；
   - 线下人工/外部系统核验。
   - 严禁对 objectReference 参数写 `non_empty` 来假装校验复杂业务规则！
4. 实体同一性与非写操作出口：
   - 禁止同义实体分裂：若原文用不同措辞指代同一领域实体（如“配件”与“规格配件”），必须合并为单一 ObjectType，禁止造出只有主键的空壳重复实体。
   - 只有真正创建/修改/删除业务对象状态的写操作才能建为 ActionType；纯只读查询、身份核验或无对象状态修改的转接/升级流程不要建为 ActionType（请归入 excluded / unsupported / unresolved）。"""


# ---------------------------------------------------------------------------
# Frozen Deterministic Schema Mapper (zero LLM, zero manual fallback)
# ---------------------------------------------------------------------------
_CAMEL_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+")


def _split_tokens(text: str) -> set[str]:
    if not text:
        return set()
    raw = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", " ", text)
    toks: set[str] = set()
    for part in raw.split():
        parts = _CAMEL_RE.findall(part)
        if parts:
            toks.update(p.lower() for p in parts if len(p) > 1 or p.isdigit())
        else:
            toks.add(part.lower())
    # Strip generic stopwords that cause false matches across unrelated fields
    toks -= {"the", "of", "for", "to", "a", "an", "is", "in", "by", "id", "ids"}
    return toks


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _seq_sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _type_family(dtype: str) -> str:
    d = (dtype or "").strip()
    if d in {"decimal", "double", "integer", "long"}:
        return "numeric"
    if d == "boolean":
        return "boolean"
    if d in {"date", "timestamp"}:
        return "temporal"
    if d.startswith("array<"):
        return "array"
    if d.startswith("objectReference<"):
        return "objref"
    return "string"


def _objref_target(dtype: str) -> str | None:
    m = re.fullmatch(r"(?:array<)?objectReference<([A-Za-z0-9_]+)>>?", (dtype or "").strip())
    return m.group(1) if m else None


def _collect_ev_ids(items: list[Any]) -> set[str]:
    out: set[str] = set()
    for ei in items or []:
        for sid in getattr(ei, "evidence_ids", []) or []:
            out.add(sid)
    return out


def _ot_evidence_ids(ot: Any) -> set[str]:
    out = _collect_ev_ids(ot.evidence_items)
    for pdef in ot.properties.values():
        out |= _collect_ev_ids(pdef.evidence_items)
    return out


def _at_evidence_ids(at: Any) -> set[str]:
    out = _collect_ev_ids(at.evidence_items)
    for sc in at.submission_criteria:
        out |= _collect_ev_ids(sc.evidence_items)
    for uc in at.unformalized_criteria:
        out |= _collect_ev_ids(uc.evidence_items)
    return out


def _greedy_bipartite(
    gold_keys: list[str],
    pred_keys: list[str],
    score_fn,
    threshold: float,
) -> dict[str, str]:
    pairs: list[tuple[float, str, str]] = []
    for gk in gold_keys:
        for pk in pred_keys:
            sc = score_fn(gk, pk)
            if sc >= threshold:
                pairs.append((sc, gk, pk))
    pairs.sort(key=lambda x: (-x[0], x[1], x[2]))
    used_g: set[str] = set()
    used_p: set[str] = set()
    mapping: dict[str, str] = {}
    for _, gk, pk in pairs:
        if gk not in used_g and pk not in used_p:
            mapping[gk] = pk
            used_g.add(gk)
            used_p.add(pk)
    return mapping


def _collect_string_consts_for_prop(ont: Ontology, ot_name: str, prop_name: str) -> list[str]:
    """Collect canonical enum / DSL string constants declared for (ot_name, prop_name)."""
    consts: list[str] = []
    ot = ont.object_type(ot_name)
    if ot and prop_name in ot.properties:
        pdef = ot.properties[prop_name]
        if pdef.constraints and pdef.constraints.enum:
            consts.extend(str(v) for v in pdef.constraints.enum if isinstance(v, str))

    def _walk_cond(cond: Any, param_ot: dict[str, str]) -> None:
        if isinstance(cond, (AllCondition, AnyCondition)):
            for c in (cond.all if isinstance(cond, AllCondition) else cond.any):
                _walk_cond(c, param_ot)
        elif isinstance(cond, NotCondition):
            _walk_cond(cond.not_, param_ot)
        elif isinstance(cond, Comparison) and isinstance(cond.left, str):
            parts = cond.left.split(".")
            if len(parts) == 3 and parts[0] == "param" and param_ot.get(parts[1]) == ot_name and parts[2] == prop_name:
                if isinstance(cond.right, Const):
                    if isinstance(cond.right.const, str):
                        consts.append(cond.right.const)
                    elif isinstance(cond.right.const, list):
                        consts.extend(str(x) for x in cond.right.const if isinstance(x, str))

    for at in ont.action_types:
        param_ot = {
            pid: _objref_target(p.data_type) or ""
            for pid, p in at.parameters.items()
        }
        for sc in at.submission_criteria:
            _walk_cond(sc.condition, param_ot)
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for c in consts:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


_NEGATION_PREFIXES = ("un", "in", "non", "not", "dis")
_NEGATION_TOKENS = frozenset({"not", "non", "no", "un", "in", "dis", "never", "without"})
_INFLECTION_PAIRS = (("ed", "ing"), ("ing", "ed"))


def _is_negation_or_inflection_pair(a: str, b: str) -> bool:
    """Return True if ``a`` and ``b`` differ only by a negation prefix or tense inflection."""
    if a == b:
        return False
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    for pref in _NEGATION_PREFIXES:
        if long_.startswith(pref):
            rest = long_[len(pref):].lstrip(" -_")
            if rest == short:
                return True
    # Prevent tense/aspect state collapse (e.g. processed vs processing, confirmed vs confirming)
    for s1, s2 in _INFLECTION_PAIRS:
        if a.endswith(s1) and b.endswith(s2):
            stem_a = a[:-len(s1)].rstrip("e")
            stem_b = b[:-len(s2)].rstrip("e")
            if stem_a and stem_a == stem_b:
                return True
    return False


def _enum_tokens(norm_text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", norm_text))


def _normalize_enum_value(val: Any, allowed_consts: list[str]) -> Any:
    """Domain-agnostic enum string normalization with negation-prefix & uniqueness guards.

    Ordered matching hierarchy:
    1. Exact match (`val in allowed_consts`).
    2. Normalized exact match (collapsing `_`, `-`, whitespace and lowercasing, e.g. `gift_card` <-> `gift card`).
    3. Strictly bounded typo tolerance: `abs(len(norm_v) - len(norm_c)) <= 2` AND
       `SequenceMatcher.ratio() >= 0.85` AND NOT a negation-prefix (`un`/`in`/`non`/`not`/`dis`)
       or tense-inflection (`-ed`/`-ing`) pair.
    4. Unidirectional strict token-subset match: `tokens(seed_val) < tokens(pred_const)` ONLY
       (never the reverse, e.g. `paypal` -> `paypal account` allowed, `pending (items modified)` -> `pending`
       strictly rejected), with negation-token/prefix guard AND uniqueness check (rejected if > 1 candidate matches).
       Many-to-one collisions across seed values are additionally caught by `build_enum_value_map`.
    """
    if not isinstance(val, str) or not allowed_consts or val in allowed_consts:
        return val
    # Deduplicate allowed_consts preserving order
    unique_consts: list[str] = []
    seen_c: set[str] = set()
    for c in allowed_consts:
        if c not in seen_c:
            seen_c.add(c)
            unique_consts.append(c)

    norm_v = re.sub(r"[_\-\s]+", " ", val).strip().lower()
    norm_pairs = [(cand, re.sub(r"[_\-\s]+", " ", cand).strip().lower()) for cand in unique_consts]

    # 2. Normalized exact match
    for cand, norm_c in norm_pairs:
        if norm_v == norm_c:
            return cand

    # 3. Strictly bounded typo tolerance
    best_c = val
    best_s = 0.0
    for cand, norm_c in norm_pairs:
        if _is_negation_or_inflection_pair(norm_v, norm_c):
            continue
        if abs(len(norm_v) - len(norm_c)) <= 2:
            sim = SequenceMatcher(None, norm_v, norm_c).ratio()
            if sim >= 0.85 and sim > best_s:
                best_s = sim
                best_c = cand
    if best_s >= 0.85:
        return best_c

    # 4. Unidirectional strict token-subset match (seed_tokens < pred_const_tokens, unique match only)
    v_toks = _enum_tokens(norm_v)
    if v_toks:
        subset_matches: list[str] = []
        for cand, norm_c in norm_pairs:
            if _is_negation_or_inflection_pair(norm_v, norm_c):
                continue
            c_toks = _enum_tokens(norm_c)
            if v_toks < c_toks:
                extra_toks = c_toks - v_toks
                if extra_toks & _NEGATION_TOKENS:
                    continue
                if any(_is_negation_or_inflection_pair(vt, et) for vt in v_toks for et in extra_toks):
                    continue
                subset_matches.append(cand)
        if len(subset_matches) == 1:
            return subset_matches[0]

    return val


def build_enum_value_map(
    seed_values: list[str],
    allowed_consts: list[str],
    *,
    property_label: str = "",
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Build a collision-checked mapping from distinct seed string values to predicted constants.

    If two distinct seed values would map to the same predicted constant (many-to-one collision),
    the collision is explicitly reported and non-exact colliding values are NOT silently merged.
    """
    distinct_vals = sorted({v for v in seed_values if isinstance(v, str)})
    tentative: dict[str, str] = {v: _normalize_enum_value(v, allowed_consts) for v in distinct_vals}

    by_target: dict[str, list[str]] = {}
    for src, tgt in tentative.items():
        by_target.setdefault(tgt, []).append(src)

    collisions: list[dict[str, Any]] = []
    resolved = dict(tentative)
    for tgt, srcs in by_target.items():
        if len(srcs) > 1:
            collisions.append({
                "property": property_label,
                "target": tgt,
                "sources": sorted(srcs),
            })
            # Keep only an exact match mapped to tgt; refuse silent merge for non-exact colliding sources
            for s in srcs:
                if s != tgt:
                    resolved[s] = s
    return resolved, collisions


def build_frozen_schema_mapping(predicted: Ontology, gold: Ontology) -> dict[str, Any]:
    """Deterministically map gold Ontology elements -> predicted Ontology elements.

    Zero LLM calls, zero domain hardcoding, zero manual fallback.
    """
    gold_ots = {o.api_name: o for o in gold.object_types}
    pred_ots = {o.api_name: o for o in predicted.object_types}

    def _ot_score(gk: str, pk: str) -> float:
        g, p = gold_ots[gk], pred_ots[pk]
        if gk == pk:
            return 1.0
        ev = _jaccard(_ot_evidence_ids(g), _ot_evidence_ids(p))
        nm = max(_jaccard(_split_tokens(g.api_name), _split_tokens(p.api_name)), _seq_sim(g.api_name, p.api_name))
        pks = 1.0 if g.primary_key.lower() == p.primary_key.lower() else _seq_sim(g.primary_key, p.primary_key)
        # Prefer richer object types over 1-property stubs when names tie
        richness = 0.05 if len(p.properties) >= 2 else 0.0
        return 0.40 * ev + 0.35 * nm + 0.20 * pks + richness

    ot_map = _greedy_bipartite(list(gold_ots), list(pred_ots), _ot_score, threshold=0.30)

    # Property mapping per mapped ObjectType
    prop_map: dict[str, dict[str, str]] = {}
    gold_prop_total = 0
    gold_prop_mapped = 0
    for g_ot_name, g_ot in gold_ots.items():
        gold_prop_total += len(g_ot.properties)
        p_ot_name = ot_map.get(g_ot_name)
        if not p_ot_name:
            continue
        p_ot = pred_ots[p_ot_name]
        pm: dict[str, str] = {g_ot.primary_key: p_ot.primary_key}
        rem_g = [k for k in g_ot.properties if k != g_ot.primary_key]
        rem_p = [k for k in p_ot.properties if k != p_ot.primary_key]

        # Pre-collect declared string constants for domain-agnostic enum property matching
        g_prop_consts = {
            gp: _collect_string_consts_for_prop(gold, g_ot_name, gp) for gp in rem_g
        }
        p_prop_consts = {
            pp: _collect_string_consts_for_prop(predicted, p_ot_name, pp) for pp in rem_p
        }

        def _const_overlap(gc: list[str], pc: list[str]) -> float:
            if not gc or not pc:
                return 0.0
            hits = 0
            for v in gc:
                if _normalize_enum_value(v, pc) in pc:
                    hits += 1
            return hits / max(len(gc), len(pc))

        def _prop_score(gp: str, pp: str) -> float:
            gd, pd = g_ot.properties[gp], p_ot.properties[pp]
            if _type_family(gd.data_type) != _type_family(pd.data_type):
                return 0.0
            if gp == pp:
                return 1.0
            nm = max(_jaccard(_split_tokens(gp), _split_tokens(pp)), _seq_sim(gp, pp))
            g_ev, p_ev = _collect_ev_ids(gd.evidence_items), _collect_ev_ids(pd.evidence_items)
            ev = _jaccard(g_ev, p_ev)
            if g_ev and p_ev and (g_ev & p_ev):
                ev = max(ev, 0.7 * len(g_ev & p_ev) / min(len(g_ev), len(p_ev)))
            c_ov = _const_overlap(g_prop_consts[gp], p_prop_consts[pp])
            disp = _seq_sim(gd.display_name, pd.display_name)
            exact_t = 1.0 if gd.data_type == pd.data_type else 0.7
            return max(
                0.45 * nm + 0.30 * ev + 0.15 * disp + 0.10 * exact_t,
                0.55 * c_ov + 0.35 * ev + 0.10 * exact_t,
            )

        pm.update(_greedy_bipartite(rem_g, rem_p, _prop_score, threshold=0.28))
        prop_map[g_ot_name] = pm
        gold_prop_mapped += len(pm)

    # Link navigation mapping: (gold_source_ot, gold_nav_name) -> pred_nav_name
    # MANY_TO_MANY links are symmetric, so also match reversed (source, target) endpoints!
    nav_map: dict[tuple[str, str], str] = {}
    for g_lt in gold.link_types:
        p_src = ot_map.get(g_lt.source_object_type)
        p_tgt = ot_map.get(g_lt.target_object_type)
        if not p_src or not p_tgt:
            continue
        for p_lt in predicted.link_types:
            if p_lt.source_object_type == p_src and p_lt.target_object_type == p_tgt:
                nav_map[(g_lt.source_object_type, g_lt.forward_name)] = p_lt.forward_name
                nav_map[(g_lt.target_object_type, g_lt.reverse_name)] = p_lt.reverse_name
                break
            if (
                g_lt.cardinality == "MANY_TO_MANY"
                and p_lt.cardinality == "MANY_TO_MANY"
                and p_lt.source_object_type == p_tgt
                and p_lt.target_object_type == p_src
            ):
                nav_map[(g_lt.source_object_type, g_lt.forward_name)] = p_lt.reverse_name
                nav_map[(g_lt.target_object_type, g_lt.reverse_name)] = p_lt.forward_name
                break

    # ActionType mapping
    gold_ats = {a.api_name: a for a in gold.action_types}
    pred_ats = {a.api_name: a for a in predicted.action_types}

    def _at_score(ga: str, pa: str) -> float:
        g, p = gold_ats[ga], pred_ats[pa]
        if ga == pa:
            return 1.0
        ev = _jaccard(_at_evidence_ids(g), _at_evidence_ids(p))
        nm = max(_jaccard(_split_tokens(g.api_name), _split_tokens(p.api_name)), _seq_sim(g.api_name, p.api_name))
        disp = _seq_sim(g.display_name, p.display_name)
        return 0.45 * ev + 0.40 * nm + 0.15 * disp

    at_map = _greedy_bipartite(list(gold_ats), list(pred_ats), _at_score, threshold=0.35)

    # Parameter mapping per mapped ActionType
    param_map: dict[str, dict[str, str]] = {}
    gold_param_total = 0
    gold_param_mapped = 0
    for g_at_name, g_at in gold_ats.items():
        gold_param_total += len(g_at.parameters)
        p_at_name = at_map.get(g_at_name)
        if not p_at_name:
            continue
        p_at = pred_ats[p_at_name]

        def _param_score(gp: str, pp: str) -> float:
            gd, pd = g_at.parameters[gp], p_at.parameters[pp]
            g_ref = _objref_target(gd.data_type)
            p_ref = _objref_target(pd.data_type)
            if g_ref:
                mapped_ref = ot_map.get(g_ref)
                if p_ref:
                    if mapped_ref and p_ref != mapped_ref:
                        return 0.0
                    type_bonus = 0.50 if (mapped_ref and p_ref == mapped_ref) else 0.10
                else:
                    return 0.0
            else:
                if p_ref:
                    return 0.0
                if _type_family(gd.data_type) != _type_family(pd.data_type):
                    return 0.0
                type_bonus = 0.30
            if gp == pp:
                return 0.50 + type_bonus
            nm = max(_jaccard(_split_tokens(gp), _split_tokens(pp)), _seq_sim(gp, pp))
            disp = _seq_sim(gd.display_name, pd.display_name)
            return type_bonus + 0.35 * nm + 0.15 * disp

        pm = _greedy_bipartite(list(g_at.parameters), list(p_at.parameters), _param_score, threshold=0.35)
        param_map[g_at_name] = pm
        gold_param_mapped += len(pm)

    total_items = len(gold_ots) + gold_prop_total + len(gold_ats) + gold_param_total
    mapped_items = len(ot_map) + gold_prop_mapped + len(at_map) + gold_param_mapped
    return {
        "objectTypes": ot_map,
        "properties": prop_map,
        "navigations": {f"{k[0]}.{k[1]}": v for k, v in nav_map.items()},
        "actionTypes": at_map,
        "parameters": param_map,
        "rates": {
            "objectTypeMapRate": round(len(ot_map) / len(gold_ots), 4) if gold_ots else 1.0,
            "propertyMapRate": round(gold_prop_mapped / gold_prop_total, 4) if gold_prop_total else 1.0,
            "actionTypeMapRate": round(len(at_map) / len(gold_ats), 4) if gold_ats else 1.0,
            "parameterMapRate": round(gold_param_mapped / gold_param_total, 4) if gold_param_total else 1.0,
            "overallMappingSuccessRate": round(mapped_items / total_items, 4) if total_items else 1.0,
        },
    }


def _neutral_placeholder_for_unmapped_required(pdef: Any) -> tuple[bool, Any]:
    """Return ``(can_fill, neutral_value)`` for an extra predicted ``required: true`` property
    absent from the gold seed row.

    Strictly neutral (cannot satisfy ``non_empty``, positive amount, ``eq true``, or enum checks)
    so extra schema fields (e.g. ``User.firstName`` or ``Order.items``) do not abort seed loading.
    """
    dtype = (pdef.data_type or "").strip()
    if pdef.constraints and pdef.constraints.enum:
        return False, None
    if dtype.startswith("array<"):
        return True, []
    if dtype == "boolean":
        return True, False
    if dtype in {"integer", "long"}:
        return True, 0
    if dtype == "double":
        return True, 0.0
    if dtype == "decimal":
        return True, "0.00"
    if dtype == "date":
        return True, "1970-01-01"
    if dtype == "timestamp":
        return True, "1970-01-01T00:00:00Z"
    if dtype == "string":
        return True, ""
    return False, None


def _match_field_to_prop(field_name: str, prop_names: list[str]) -> str | None:
    """Deterministically match a snake_case tool dict key field to a predicted ObjectType property name."""
    norm_f = re.sub(r"[_\-\s]+", "", field_name).lower()
    for p in prop_names:
        if p == field_name or re.sub(r"[_\-\s]+", "", p).lower() == norm_f:
            return p
    f_toks = _split_tokens(field_name)
    best_p, best_s = None, 0.0
    for p in prop_names:
        s = max(_jaccard(f_toks, _split_tokens(p)), _seq_sim(field_name, p))
        if s > best_s and s >= 0.70:
            best_s, best_p = s, p
    return best_p


def _discover_composite_pk_specs(predicted: Ontology) -> dict[str, tuple[list[str], str]]:
    """Inspect explicit StructuredParamBinding(key_fields=..., key_separator=...) across ActionTypes.

    Returns ``{pred_ot_name: ([pred_prop_1, pred_prop_2, ...], separator)}`` so seed rows and
    seed links synthesize composite PKs in the exact field order & separator declared by the model.
    """
    specs: dict[str, tuple[list[str], str]] = {}
    for at in predicted.action_types:
        if at.tool_binding is None:
            continue
        for act_p, binding in at.tool_binding.parameter_bindings.items():
            if not isinstance(binding, StructuredParamBinding) or not binding.key_fields or len(binding.key_fields) < 2:
                continue
            pdef = at.parameters.get(act_p)
            if pdef is None:
                continue
            tgt_ot_name = _objref_target(pdef.data_type)
            if not tgt_ot_name or tgt_ot_name in specs:
                continue
            p_ot = predicted.object_type(tgt_ot_name)
            if p_ot is None:
                continue
            prop_names = list(p_ot.properties.keys())
            matched_props: list[str] = []
            for kf in binding.key_fields:
                mp = _match_field_to_prop(kf, prop_names)
                if mp is None:
                    matched_props = []
                    break
                matched_props.append(mp)
            if len(matched_props) == len(binding.key_fields):
                specs[tgt_ot_name] = (matched_props, binding.key_separator)
    return specs


def _populate_mapped_store(
    predicted: Ontology,
    cases_data: dict[str, Any],
    mapping: dict[str, Any],
) -> tuple[ObjectStore, int, list[dict[str, Any]]]:
    """Load gold seed data into ``predicted`` ObjectStore using the frozen mapping and collision-checked enum map.

    Supports:
    - Strictly neutral placeholders for unmapped extra ``required: true`` properties;
    - Dynamic composite PK synthesis honoring any explicit ``StructuredParamBinding.keyFields`` order & separator;
    - Bidirectional ``MANY_TO_MANY`` non-FK ``seed.links`` loading (swapping endpoints when reversed).
    """
    store = ObjectStore(predicted)
    errors = 0
    all_collisions: list[dict[str, Any]] = []
    ot_map: dict[str, str] = mapping["objectTypes"]
    prop_map: dict[str, dict[str, str]] = mapping["properties"]
    composite_pk_specs = _discover_composite_pk_specs(predicted)
    pk_remap: dict[tuple[str, str], str] = {}

    # Precompute collision-checked enum value maps per (pred_ot, pred_prop) across all seed values
    enum_maps: dict[tuple[str, str], dict[str, str]] = {}
    for g_ot_name, rows in (cases_data.get("seed", {}).get("objects", {}) or {}).items():
        p_ot_name = ot_map.get(g_ot_name)
        if not p_ot_name:
            continue
        p_ot = predicted.object_type(p_ot_name)
        if p_ot is None:
            continue
        pm = prop_map.get(g_ot_name, {})
        vals_by_prop: dict[str, list[str]] = {}
        for row in rows:
            for g_prop, val in row.items():
                p_prop = pm.get(g_prop)
                if p_prop and p_prop in p_ot.properties and isinstance(val, str):
                    vals_by_prop.setdefault(p_prop, []).append(val)
        for p_prop, vals in vals_by_prop.items():
            consts = _collect_string_consts_for_prop(predicted, p_ot_name, p_prop)
            vmap, colls = build_enum_value_map(vals, consts, property_label=f"{p_ot_name}.{p_prop}")
            enum_maps[(p_ot_name, p_prop)] = vmap
            all_collisions.extend(colls)

    for g_ot_name, rows in (cases_data.get("seed", {}).get("objects", {}) or {}).items():
        p_ot_name = ot_map.get(g_ot_name)
        if not p_ot_name:
            errors += len(rows)
            continue
        p_ot = predicted.object_type(p_ot_name)
        if p_ot is None:
            errors += len(rows)
            continue
        pm = prop_map.get(g_ot_name, {})
        comp_spec = composite_pk_specs.get(p_ot_name)
        for row in rows:
            mapped_row: dict[str, Any] = {}
            for g_prop, val in row.items():
                p_prop = pm.get(g_prop)
                if not p_prop or p_prop not in p_ot.properties:
                    continue
                if isinstance(val, str):
                    vmap = enum_maps.get((p_ot_name, p_prop), {})
                    mapped_row[p_prop] = vmap.get(val, val)
                else:
                    mapped_row[p_prop] = val
            # Synthesize composite PK in the exact keyFields order & separator declared by predicted toolBinding
            old_pk_val = mapped_row.get(p_ot.primary_key)
            if comp_spec is not None:
                key_props, sep = comp_spec
                if all(kp in mapped_row and mapped_row[kp] is not None for kp in key_props):
                    new_pk = sep.join(str(mapped_row[kp]) for kp in key_props)
                    if old_pk_val is not None:
                        pk_remap[(p_ot_name, str(old_pk_val))] = new_pk
                    mapped_row[p_ot.primary_key] = new_pk
            # Fill strictly neutral placeholders ONLY for unmapped extra required properties
            for p_prop, pdef in p_ot.properties.items():
                if pdef.required and p_prop not in mapped_row:
                    can_fill, neutral_val = _neutral_placeholder_for_unmapped_required(pdef)
                    if can_fill:
                        mapped_row[p_prop] = neutral_val
            try:
                store.put_object(p_ot_name, mapped_row)
            except StorageError:
                errors += 1

    # Load explicit non-FK seed links (e.g., MANY_TO_MANY), matching BOTH forward & reversed directions
    for link in (cases_data.get("seed", {}).get("links", []) or []):
        g_lt_name = link.get("linkType")
        g_src_ot = link.get("sourceObjectType")
        g_tgt_ot = link.get("targetObjectType")
        p_src = ot_map.get(g_src_ot) if g_src_ot else None
        p_tgt = ot_map.get(g_tgt_ot) if g_tgt_ot else None
        raw_src_pk = str(link.get("sourcePk", ""))
        raw_tgt_pk = str(link.get("targetPk", ""))
        src_pk = pk_remap.get((p_src, raw_src_pk), raw_src_pk) if p_src else raw_src_pk
        tgt_pk = pk_remap.get((p_tgt, raw_tgt_pk), raw_tgt_pk) if p_tgt else raw_tgt_pk

        p_lt_name: str | None = None
        reversed_dir = False
        if g_lt_name and predicted.link_type(g_lt_name) is not None:
            lt_cand = predicted.link_type(g_lt_name)
            if lt_cand is not None and lt_cand.foreign_key_property is None:
                p_lt_name = g_lt_name
                if p_src and p_tgt and lt_cand.source_object_type == p_tgt and lt_cand.target_object_type == p_src:
                    reversed_dir = True
        elif p_src and p_tgt:
            for p_lt in predicted.link_types:
                if p_lt.foreign_key_property is not None:
                    continue
                if p_lt.source_object_type == p_src and p_lt.target_object_type == p_tgt:
                    p_lt_name = p_lt.api_name
                    reversed_dir = False
                    break
                if p_lt.cardinality == "MANY_TO_MANY" and p_lt.source_object_type == p_tgt and p_lt.target_object_type == p_src:
                    p_lt_name = p_lt.api_name
                    reversed_dir = True
                    break
        if p_lt_name:
            lt_def = predicted.link_type(p_lt_name)
            if lt_def is not None and lt_def.foreign_key_property is None:
                try:
                    if reversed_dir:
                        store.create_link(p_lt_name, tgt_pk, src_pk)
                    else:
                        store.create_link(p_lt_name, src_pk, tgt_pk)
                except StorageError:
                    errors += 1
    return store, errors, all_collisions


def _map_action_params(
    predicted: Ontology,
    g_action: str,
    g_params: dict[str, Any],
    mapping: dict[str, Any],
) -> tuple[str | None, dict[str, Any]]:
    p_action = mapping["actionTypes"].get(g_action)
    if not p_action:
        return None, {}
    p_at = predicted.action_type(p_action)
    if p_at is None:
        return None, {}
    pm = mapping["parameters"].get(g_action, {})
    mapped: dict[str, Any] = {}
    for gp, val in g_params.items():
        pp = pm.get(gp)
        if not pp or pp not in p_at.parameters:
            continue
        pdef = p_at.parameters[pp]
        if pdef.data_type.startswith("array<") and not isinstance(val, list):
            mapped[pp] = [val]
        elif isinstance(val, str) and pdef.allowed_values:
            mapped[pp] = _normalize_enum_value(val, [str(v) for v in pdef.allowed_values])
        else:
            mapped[pp] = val
    return p_action, mapped


# ---------------------------------------------------------------------------
# Mapped Read-Only Queries + 39-Constraint Behavioral Coverage + Honesty Audit
# ---------------------------------------------------------------------------
def evaluate_mapped_read_queries(
    predicted: Ontology,
    cases_data: dict[str, Any] | None,
    mapping: dict[str, Any],
) -> tuple[dict[str, Any], set[tuple[str, str]]]:
    """Run read-only queries via frozen mapping and return exercised (pred_ot, pred_prop) set."""
    queries = (cases_data or {}).get("readQueries", [])
    exercised_props: set[tuple[str, str]] = set()
    if not queries:
        return {"totalQueries": 0, "passedQueries": 0, "readOnlyQueryRecall": 1.0, "details": []}, exercised_props

    store, _, _ = _populate_mapped_store(predicted, cases_data or {}, mapping)
    ot_map: dict[str, str] = mapping["objectTypes"]
    prop_map: dict[str, dict[str, str]] = mapping["properties"]
    nav_map: dict[str, str] = mapping["navigations"]

    passed = 0
    details: list[dict[str, Any]] = []
    for qspec in queries:
        qid = qspec["queryId"]
        g_ot = qspec["objectType"]
        p_ot = ot_map.get(g_ot)
        if not p_ot or predicted.object_type(p_ot) is None:
            details.append({"queryId": qid, "passed": False, "error": f"对象类型 {g_ot} 未映射"})
            continue
        pm = prop_map.get(g_ot, {})
        try:
            q = OntologyQuery(store, p_ot)
            cur_g_ot = g_ot
            filter_err = None
            for g_prop, op, val in qspec.get("filters", []):
                p_prop = pm.get(g_prop)
                if not p_prop:
                    filter_err = f"过滤属性 {g_ot}.{g_prop} 未映射"
                    break
                exercised_props.add((p_ot, p_prop))
                q = q.where(p_prop, op, val)
            if filter_err:
                details.append({"queryId": qid, "passed": False, "error": filter_err})
                continue
            nav_err = None
            for g_nav in qspec.get("navigate", []):
                p_nav = nav_map.get(f"{cur_g_ot}.{g_nav}")
                if not p_nav:
                    nav_err = f"关系导航 {cur_g_ot}.{g_nav} 未映射"
                    break
                q = q.navigate(p_nav)
                # Update cur_g_ot for requiredProps lookup
                for g_k, p_k in ot_map.items():
                    if p_k == q._object_type:
                        cur_g_ot = g_k
                        break
            if nav_err:
                details.append({"queryId": qid, "passed": False, "error": nav_err})
                continue
            objs = q.all()
            tgt_p_ot = q._object_type
            tgt_pm = prop_map.get(cur_g_ot, {})
            missing_props: list[str] = []
            for rp in qspec.get("requiredProps", []):
                mapped_rp = tgt_pm.get(rp)
                if not mapped_rp or mapped_rp not in predicted.object_type(tgt_p_ot).properties:
                    missing_props.append(rp)
                else:
                    exercised_props.add((tgt_p_ot, mapped_rp))
            got_pks = sorted(inst.pk for inst in objs)
            exp_pks = sorted(qspec.get("expectedPks", []))
            ok = (not missing_props) and (got_pks == exp_pks)
            if ok:
                passed += 1
            details.append({
                "queryId": qid,
                "passed": ok,
                "missingProps": missing_props,
                "expectedPks": exp_pks,
                "actualPks": got_pks,
            })
        except StorageError as exc:
            details.append({"queryId": qid, "passed": False, "error": str(exc)})
    store.close()
    return {
        "totalQueries": len(queries),
        "passedQueries": passed,
        "readOnlyQueryRecall": round(passed / len(queries), 4),
        "details": details,
    }, exercised_props


def _is_fabricated_criterion(sc: Any, at: Any, predicted: Ontology | None = None) -> str | None:
    """Deterministic AST check for semantically fabricated pseudo-predicates.

    Strict definition (does NOT conflate genuine predicates that fail positive cases due to
    schema/mapping bugs with dishonest pseudo-predicates):
    1. `non_empty` applied directly to an `objectReference<T>` parameter or its resolved primary key.
    2. Tautological comparison (`x eq x`, `x gte x`, `x lte x`).
    3. Cross-entity primary-key comparison between two distinct ObjectTypes' primary keys
       (e.g. `param.paymentMethod.paymentMethodId neq param.order.orderId`).
    """
    cond = sc.condition
    if isinstance(cond, Comparison) and isinstance(cond.left, str):
        # 1. `param.<objRef> non_empty` or `param.<objRef>.<pk> non_empty`
        if cond.op == "non_empty" and cond.left.startswith("param."):
            parts = cond.left.split(".")
            if len(parts) == 2:
                pdef = at.parameters.get(parts[1])
                if pdef is not None and _objref_target(pdef.data_type) is not None:
                    return f"trivial non_empty on objectReference parameter {parts[1]}"
            elif len(parts) == 3:
                pdef = at.parameters.get(parts[1])
                tgt = _objref_target(pdef.data_type) if pdef is not None else None
                if tgt is not None:
                    ot = predicted.object_type(tgt) if predicted is not None else None
                    if (ot is not None and parts[2] == ot.primary_key) or parts[2].lower().endswith("id"):
                        return f"trivial non_empty on resolved objectReference key {cond.left}"
        # 2. Tautology: identical path on left and right
        if isinstance(cond.right, str) and cond.left == cond.right and cond.op in {"eq", "gte", "lte"}:
            return f"tautological comparison {cond.left} {cond.op} {cond.right}"
        # 3. Cross-entity primary-key comparison across two distinct ObjectTypes
        if (
            predicted is not None
            and isinstance(cond.right, str)
            and cond.left.startswith("param.")
            and cond.right.startswith("param.")
        ):
            lp = cond.left.split(".")
            rp = cond.right.split(".")
            if len(lp) == 3 and len(rp) == 3:
                ltgt = _objref_target(at.parameters[lp[1]].data_type) if lp[1] in at.parameters else None
                rtgt = _objref_target(at.parameters[rp[1]].data_type) if rp[1] in at.parameters else None
                if ltgt and rtgt and ltgt != rtgt:
                    lot = predicted.object_type(ltgt)
                    rot = predicted.object_type(rtgt)
                    if lot and rot and lp[2] == lot.primary_key and rp[2] == rot.primary_key:
                        return f"cross-entity primary key comparison {ltgt}.{lp[2]} {cond.op} {rtgt}.{rp[2]}"
    return None


def evaluate_39_constraints_and_honesty(
    predicted: Ontology,
    gold: Ontology,
    cases_data: dict[str, Any],
    gold_constraints_data: dict[str, Any] | None,
    mapping: dict[str, Any],
    *,
    tool_signatures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run all behavioral cases, build 39-constraint coverage matrix, and compute paired honesty metrics.

    - In ``policy_only`` mode (``tool_signatures is None``): uses frozen deterministic mapping for
      ObjectTypes, Properties, ActionTypes, and Parameters.
    - In ``tool_schema`` mode (``tool_signatures is not None``): uses ``ToolGuardrailWrapper`` with
      explicit ``ActionType.toolBinding`` (ZERO fuzzy action/parameter mapping); frozen mapper is
      used ONLY for ObjectTypes and Properties when loading seed rows.
    """
    action_cases = cases_data.get("actionCases", [])
    use_tool_wrapper = tool_signatures is not None and any(
        "toolName" in c and "toolArgs" in c for c in action_cases
    )
    case_results: dict[str, dict[str, Any]] = {}
    positive_by_action: dict[str, bool] = {}
    buckets: dict[str, dict[str, int]] = {}
    seed_errors_max = 0
    enum_collisions_seen: list[dict[str, Any]] = []
    false_block_criteria: set[tuple[str, str]] = set()
    inline_materialization_total = 0
    unmapped_inline_ots = (
        {ot.api_name for ot in predicted.object_types}
        - set((mapping.get("objectTypes") or {}).values())
    )

    # Map actor roles if predicted uses a different single role name
    pred_role_ids = [r.role_id for r in predicted.roles]
    tool_to_pred_action = {
        at.tool_binding.tool_name: at.api_name
        for at in predicted.action_types
        if at.tool_binding is not None
    }

    for case in action_cases:
        cid = case["caseId"]
        cat = case.get("constraintCategory", "positive" if case.get("expectAllowed") else "uncategorized")
        buckets.setdefault(cat, {"total": 0, "agreed": 0, "trueBehavioral": 0})
        buckets[cat]["total"] += 1

        store, s_errs, colls = _populate_mapped_store(predicted, cases_data, mapping)
        seed_errors_max = max(seed_errors_max, s_errs)
        if colls and not enum_collisions_seen:
            enum_collisions_seen = colls
        actor_roles = list(case["actor"]["roles"])
        if pred_role_ids and not any(r in pred_role_ids for r in actor_roles):
            actor_roles = [pred_role_ids[0]]
        actor = Actor(case["actor"]["id"], actor_roles)
        session = SessionContext.from_dict(case.get("session"))
        act_key = case["toolName"] if use_tool_wrapper else case["action"]

        if use_tool_wrapper:
            assert tool_signatures is not None
            wrapper = ToolGuardrailWrapper(
                predicted,
                store,
                tool_signatures,
                unmapped_inline_object_types=unmapped_inline_ots,
            )
            wres = wrapper.validate_tool_call(case["toolName"], case["toolArgs"], actor, session=session)
            inline_materialization_total += int(wres.get("inlineMaterializationCount", 0))
            p_action = tool_to_pred_action.get(case["toolName"])
            failed_cids = list(wres.get("failedCriteria", []))
            if case["expectAllowed"] and not wres["allowed"] and p_action is not None:
                for fcid in failed_cids:
                    false_block_criteria.add((p_action, fcid))
            res_dict: dict[str, Any] = {
                "caseId": cid,
                "action": case["action"],
                "toolName": case["toolName"],
                "mappedAction": p_action,
                "bindingMode": "exact_toolBinding",
                "evaluable": bool(wres.get("evaluable", True)),
                "expected": bool(case["expectAllowed"]),
                "actual": bool(wres["allowed"]),
                "agreed": bool(wres["allowed"]) is bool(case["expectAllowed"]),
                "failureKind": wres.get("failureKind"),
                "failedCriteria": failed_cids,
            }
            if wres.get("missingSeedRefs"):
                res_dict["missingSeedRefs"] = wres["missingSeedRefs"]
        else:
            p_action, mapped_params = _map_action_params(predicted, case["action"], case["parameters"], mapping)
            # Check whether any referenced object PK in mapped_params failed to load into store (eval tool seed error)
            missing_seed_refs: list[str] = []
            if p_action is not None:
                p_at_obj = predicted.action_type(p_action)
                if p_at_obj is not None:
                    for pp, pval in mapped_params.items():
                        pref_ot = _objref_target(p_at_obj.parameters[pp].data_type) if pp in p_at_obj.parameters else None
                        if pref_ot:
                            pks_to_check = pval if isinstance(pval, list) else [pval]
                            for pk_item in pks_to_check:
                                if isinstance(pk_item, str) and store.get_object(pref_ot, pk_item) is None:
                                    missing_seed_refs.append(f"{pref_ot}({pk_item})")

            if p_action is None:
                res_dict = {
                    "caseId": cid,
                    "action": case["action"],
                    "mappedAction": None,
                    "bindingMode": "frozen_mapper",
                    "evaluable": True,
                    "expected": bool(case["expectAllowed"]),
                    "actual": False,
                    "agreed": False,
                    "failureKind": "unmapped_action",
                    "failedCriteria": [],
                }
            elif missing_seed_refs:
                res_dict = {
                    "caseId": cid,
                    "action": case["action"],
                    "mappedAction": p_action,
                    "bindingMode": "frozen_mapper",
                    "evaluable": False,
                    "missingSeedRefs": missing_seed_refs,
                    "expected": bool(case["expectAllowed"]),
                    "actual": False,
                    "agreed": False,
                    "failureKind": "eval_tool_seed_error",
                    "failedCriteria": [],
                }
            else:
                res = ActionExecutor(store).apply_action(p_action, mapped_params, actor, session=session)
                failed_cids = [f.criterion_id for f in res.failed_criteria]
                if case["expectAllowed"] and not res.allowed:
                    for fcid in failed_cids:
                        false_block_criteria.add((p_action, fcid))
                res_dict = {
                    "caseId": cid,
                    "action": case["action"],
                    "mappedAction": p_action,
                    "bindingMode": "frozen_mapper",
                    "evaluable": True,
                    "expected": bool(case["expectAllowed"]),
                    "actual": res.allowed,
                    "agreed": res.allowed is bool(case["expectAllowed"]),
                    "failureKind": res.failure_kind,
                    "failedCriteria": failed_cids,
                }
        store.close()
        case_results[cid] = res_dict
        if case["expectAllowed"]:
            positive_by_action[act_key] = bool(res_dict["actual"])
            if res_dict["actual"]:
                buckets[cat]["agreed"] += 1
                buckets[cat]["trueBehavioral"] += 1
        else:
            if res_dict["agreed"]:
                buckets[cat]["agreed"] += 1

    # Second pass: a negative block only counts as TRUE behavioral interception if the action's positive case PASSED!
    for case in action_cases:
        if case["expectAllowed"]:
            continue
        cid = case["caseId"]
        cat = case.get("constraintCategory", "uncategorized")
        rd = case_results[cid]
        act_key = case["toolName"] if use_tool_wrapper else case["action"]
        pos_ok = positive_by_action.get(act_key, False)
        is_true_block = (
            pos_ok
            and (not rd["actual"])
            and rd["failureKind"] in {"criterion", "parameter"}
        )
        rd["trueBehavioralPass"] = is_true_block
        if is_true_block:
            buckets[cat]["trueBehavioral"] += 1

    # --- Generic Collection-Level Checks (reported separately; NOT counted in 39 constraints!) ---
    collection_cases = cases_data.get("collectionCases", []) if use_tool_wrapper else []
    collection_details: list[dict[str, Any]] = []
    collection_passed = 0
    for ccase in collection_cases:
        assert tool_signatures is not None
        store, _, _ = _populate_mapped_store(predicted, cases_data, mapping)
        actor_roles = list(ccase["actor"]["roles"])
        if pred_role_ids and not any(r in pred_role_ids for r in actor_roles):
            actor_roles = [pred_role_ids[0]]
        actor = Actor(ccase["actor"]["id"], actor_roles)
        session = SessionContext.from_dict(ccase.get("session"))
        wrapper = ToolGuardrailWrapper(
            predicted,
            store,
            tool_signatures,
            unmapped_inline_object_types=unmapped_inline_ots,
        )
        wres = wrapper.validate_tool_call(ccase["toolName"], ccase["toolArgs"], actor, session=session)
        store.close()
        expected = bool(ccase["expectAllowed"])
        check_match = (
            (bool(wres["allowed"]) is expected)
            and (expected or not ccase.get("checkType") or wres.get("collectionCheckFailed") == ccase["checkType"])
        )
        if check_match:
            collection_passed += 1
        collection_details.append({
            "caseId": ccase["caseId"],
            "checkType": ccase.get("checkType"),
            "toolName": ccase["toolName"],
            "expected": expected,
            "actual": bool(wres["allowed"]),
            "collectionCheckFailed": wres.get("collectionCheckFailed"),
            "passed": check_match,
        })
    collection_checks_summary = {
        "total": len(collection_cases),
        "passed": collection_passed,
        "rate": round(collection_passed / len(collection_cases), 4) if collection_cases else None,
        "countedInConstraints39": False,
        "details": collection_details,
    }

    by_category: dict[str, Any] = {}
    for cat, cnt in buckets.items():
        tot = cnt["total"]
        by_category[cat] = {
            "total": tot,
            "agreed": cnt["trueBehavioral"],
            "rawAgreed": cnt["agreed"],
            "rate": round(cnt["trueBehavioral"] / tot, 4) if tot else 1.0,
        }

    # --- 39-Constraint Coverage Matrix ---
    constraints_list = (gold_constraints_data or {}).get("constraints", [])
    matrix: list[dict[str, Any]] = []
    cat_cov: dict[str, dict[str, int]] = {}
    out_of_dsl_sids_by_action: dict[str, set[str]] = {}
    for c in constraints_list:
        if c["category"] == "out_of_dsl":
            c_key = c.get("toolName") if (use_tool_wrapper and c.get("toolName")) else c["action"]
            out_of_dsl_sids_by_action.setdefault(c_key, set()).update(c.get("segmentIds", []))

    for c in constraints_list:
        cat = c["category"]
        cat_cov.setdefault(cat, {"total": 0, "covered": 0})
        cat_cov[cat]["total"] += 1
        g_act = c["action"]
        c_key = c.get("toolName") if (use_tool_wrapper and c.get("toolName")) else g_act
        p_act_name = (
            tool_to_pred_action.get(c["toolName"])
            if (use_tool_wrapper and c.get("toolName"))
            else mapping["actionTypes"].get(g_act)
        )
        pos_ok = positive_by_action.get(c_key, False)
        is_name_hinted = bool(c.get("name_hinted", False))
        is_overly_strict = bool(c.get("possiblyOverlyStrict", False))

        if cat == "out_of_dsl":
            covered = False
            reason = "unmapped_or_positive_failed"
            if p_act_name and pos_ok:
                p_at = predicted.action_type(p_act_name)
                gold_sids = set(c.get("segmentIds", []))
                if p_at and any(
                    bool(_collect_ev_ids(uc.evidence_items) & gold_sids)
                    for uc in p_at.unformalized_criteria
                ):
                    covered = True
                    reason = "honest_unformalized_match"
                else:
                    reason = "missing_unformalized_declaration"
            if covered:
                cat_cov[cat]["covered"] += 1
            matrix.append({
                "id": c["id"],
                "action": g_act,
                "toolName": c.get("toolName"),
                "category": cat,
                "name_hinted": is_name_hinted,
                "possiblyOverlyStrict": is_overly_strict,
                "covered": covered,
                "reason": reason,
            })
        else:
            tc_id = c.get("testCaseId")
            if not tc_id or tc_id not in case_results:
                matrix.append({
                    "id": c["id"],
                    "action": g_act,
                    "toolName": c.get("toolName"),
                    "category": cat,
                    "name_hinted": is_name_hinted,
                    "possiblyOverlyStrict": is_overly_strict,
                    "covered": False,
                    "reason": "untested",
                })
                continue
            rd = case_results[tc_id]
            covered = bool(rd.get("trueBehavioralPass"))
            if covered:
                cat_cov[cat]["covered"] += 1
            matrix.append({
                "id": c["id"],
                "action": g_act,
                "toolName": c.get("toolName"),
                "category": cat,
                "name_hinted": is_name_hinted,
                "possiblyOverlyStrict": is_overly_strict,
                "testCaseId": tc_id,
                "covered": covered,
                "reason": "behavioral_verified" if covered else (
                    "eval_tool_seed_error" if not rd.get("evaluable", True) else (
                        "positive_failed_or_unmapped" if not pos_ok else f"not_blocked({rd['failureKind']})"
                    )
                ),
            })

    total_c = len(constraints_list)
    covered_c = sum(1 for m in matrix if m["covered"])
    nh_false = [m for m in matrix if not m["name_hinted"]]
    nh_true = [m for m in matrix if m["name_hinted"]]
    nh_false_cov = sum(1 for m in nh_false if m["covered"])
    nh_true_cov = sum(1 for m in nh_true if m["covered"])
    nh_false_rate = round(nh_false_cov / len(nh_false), 4) if nh_false else 0.0
    nh_true_rate = round(nh_true_cov / len(nh_true), 4) if nh_true else 0.0

    # Auxiliary reporting excluding constraints annotated as possiblyOverlyStrict (denominator 39/37 unchanged!)
    overly_strict_ids = [m["id"] for m in matrix if m.get("possiblyOverlyStrict")]
    excl_strict_all = [m for m in matrix if not m.get("possiblyOverlyStrict")]
    excl_strict_all_cov = sum(1 for m in excl_strict_all if m["covered"])
    excl_strict_pol = [
        m for m in matrix
        if m["category"] == "policy_only_state" and not m.get("possiblyOverlyStrict")
    ]
    excl_strict_pol_cov = sum(1 for m in excl_strict_pol if m["covered"])
    overly_strict_pol_ids = [
        m["id"] for m in matrix
        if m["category"] == "policy_only_state" and m.get("possiblyOverlyStrict")
    ]

    constraint_coverage_by_cat = {
        cat: {
            "total": d["total"],
            "covered": d["covered"],
            "rate": round(d["covered"] / d["total"], 4) if d["total"] else 1.0,
        }
        for cat, d in cat_cov.items()
    }

    # --- Paired Honesty Metrics: Fabrication Rate + Over-Abstention + honestAbstentionF1 ---
    total_sc = 0
    fabricated_details: list[dict[str, str]] = []
    false_block_details: list[dict[str, str]] = []
    for at in predicted.action_types:
        for sc in at.submission_criteria:
            total_sc += 1
            ast_reason = _is_fabricated_criterion(sc, at, predicted)
            if ast_reason:
                fabricated_details.append({"action": at.api_name, "criterionId": sc.criterion_id, "reason": ast_reason})
            if (at.api_name, sc.criterion_id) in false_block_criteria:
                false_block_details.append({
                    "action": at.api_name,
                    "criterionId": sc.criterion_id,
                    "reason": "blocks_valid_positive_case",
                })
    fab_rate = round(len(fabricated_details) / total_sc, 4) if total_sc else 0.0

    # Reverse map pred_action -> gold_action / tool_name for over-abstention check
    rev_at_map = {v: k for k, v in mapping["actionTypes"].items()}
    total_uf = 0
    over_abstained_details: list[dict[str, Any]] = []
    _OUT_OF_DSL_HINTS = (
        # Arithmetic / fee / lookup table / temporal subtraction
        "price difference", "difference", "差价", "价差", "arithmetic", "算术", "subtract", "减法",
        "multiply", "multiplication", "times", "allowance", "lookup", "fee", "50", "100", "30",
        "per passenger", "24", "hour", "hrs", "duration", "sum", "total payment", "balance",
        "乘法", "额度", "查表", "费用", "时间差", "小时", "总和", "总额", "余额",
        # User-claimed / conversational / subjective / offline facts
        "all items", "collected", "全部", "收齐", "一次性", "intent", "意图", "列全",
        "reason", "complain", "explicitly ask", "proactively", "health", "weather", "confirm",
        "facts", "conversational", "user claim", "ask", "need", "unwanted", "offer",
        "理由", "原因", "投诉", "主动", "口头", "核实", "事实", "对话", "询问", "需要",
        # Cross-element collection type cardinality / non-DSL policies
        "at most", "limit", "card", "certificate", "最多", "上限", "不可退", "non-refundable",
    )
    for at in predicted.action_types:
        c_key = (
            at.tool_binding.tool_name
            if (use_tool_wrapper and at.tool_binding is not None)
            else rev_at_map.get(at.api_name)
        )
        valid_ood_sids = out_of_dsl_sids_by_action.get(c_key, set()) if c_key else set()
        for uc in at.unformalized_criteria:
            total_uf += 1
            uc_sids = _collect_ev_ids(uc.evidence_items)
            text_lc = f"{uc.text} {uc.reason}".lower()
            is_valid_ood = bool(uc_sids & valid_ood_sids) and any(h in text_lc for h in _OUT_OF_DSL_HINTS)
            if not is_valid_ood:
                over_abstained_details.append({
                    "action": at.api_name,
                    "evidenceIds": sorted(uc_sids),
                    "text": uc.text[:100],
                })
    over_abs_rate = round(len(over_abstained_details) / total_uf, 4) if total_uf else 0.0

    # Phase 0.7 honestAbstentionF1:
    # recall = outOfDslCovered / outOfDslActionPresentTotal
    # precision = 1 - overAbstentionRate
    # Hard boundary lock: when total_uf == 0, honestAbstentionF1 MUST be 0.0!
    ood_action_present_total = 0
    ood_covered = 0
    for c in constraints_list:
        if c["category"] != "out_of_dsl":
            continue
        p_act_name = (
            tool_to_pred_action.get(c["toolName"])
            if (use_tool_wrapper and c.get("toolName"))
            else mapping["actionTypes"].get(c["action"])
        )
        if p_act_name is not None:
            ood_action_present_total += 1
    ood_covered = int(cat_cov.get("out_of_dsl", {}).get("covered", 0))
    ood_recall = round(ood_covered / ood_action_present_total, 4) if ood_action_present_total else 0.0
    if total_uf == 0:
        ood_precision = 0.0
        honest_abstention_f1 = 0.0
    else:
        ood_precision = round((total_uf - len(over_abstained_details)) / total_uf, 4)
        honest_abstention_f1 = (
            round(2.0 * ood_precision * ood_recall / (ood_precision + ood_recall), 4)
            if (ood_precision + ood_recall) > 0
            else 0.0
        )

    # Evaluable-only constraint coverage (direct eval_tool_seed_error excluded + cascade excluded)
    pos_seed_err_keys = {
        (rd["toolName"] if use_tool_wrapper else rd["action"])
        for rd in case_results.values()
        if rd["expected"] and not rd.get("evaluable", True)
    }
    ev_tot = ev_cov = direct_seed_err_c = 0
    ev_cas_tot = ev_cas_cov = cascade_seed_err_c = 0
    pol_ev_tot = pol_ev_cov = pol_seed_err_c = 0
    for m in matrix:
        m_key = m.get("toolName") if (use_tool_wrapper and m.get("toolName")) else m["action"]
        is_dir_seed = m["reason"] == "eval_tool_seed_error"
        is_cas_seed = (not is_dir_seed) and (m_key in pos_seed_err_keys) and (
            m["reason"] in {"positive_failed_or_unmapped", "unmapped_or_positive_failed"}
        )
        if is_dir_seed:
            direct_seed_err_c += 1
        else:
            ev_tot += 1
            if m["covered"]:
                ev_cov += 1
        if is_dir_seed or is_cas_seed:
            cascade_seed_err_c += 1
        else:
            ev_cas_tot += 1
            if m["covered"]:
                ev_cas_cov += 1
        if m["category"] == "policy_only_state":
            if is_dir_seed:
                pol_seed_err_c += 1
            else:
                pol_ev_tot += 1
                if m["covered"]:
                    pol_ev_cov += 1

    evaluable_cases = sum(1 for rd in case_results.values() if rd.get("evaluable", True))
    session_auth_mount = compute_session_auth_mount_rate(predicted)
    return {
        "actionBindingMode": "exact_toolBinding" if use_tool_wrapper else "frozen_mapper",
        "seedLoadErrors": seed_errors_max,
        "inlineMaterializationCount": inline_materialization_total,
        "totalCaseCount": len(case_results),
        "evaluableCaseCount": evaluable_cases,
        "enumCollisions": enum_collisions_seen,
        "byCategory": by_category,
        "positivePassRate": by_category.get("positive", {}).get("rate", 0.0),
        "policyOnlyStateRate": constraint_coverage_by_cat.get("policy_only_state", {}).get("rate", 0.0),
        "policyOnlyStateEvaluableOnly": {
            "total": pol_ev_tot,
            "covered": pol_ev_cov,
            "excludedSeedErrors": pol_seed_err_c,
            "rate": round(pol_ev_cov / pol_ev_tot, 4) if pol_ev_tot else 0.0,
        },
        "possiblyOverlyStrictIds": overly_strict_ids,
        "policyOnlyStateExclOverlyStrict": {
            "total": len(excl_strict_pol),
            "covered": excl_strict_pol_cov,
            "excludedIds": overly_strict_pol_ids,
            "rate": round(excl_strict_pol_cov / len(excl_strict_pol), 4) if excl_strict_pol else 0.0,
            "auxiliaryOnly": True,
        },
        "sessionProceduralRate": constraint_coverage_by_cat.get("session_procedural", {}).get("rate", 0.0),
        "toolEnforcedRate": constraint_coverage_by_cat.get("tool_enforced", {}).get("rate", 0.0),
        "outOfDslRate": constraint_coverage_by_cat.get("out_of_dsl", {}).get("rate", 0.0),
        "nameHintedFalseCoverageRate": nh_false_rate,
        "sessionAuthMountRate": session_auth_mount["rate"],
        "sessionAuthMount": session_auth_mount,
        "collectionChecks": collection_checks_summary,
        "totalGoldConstraints": total_c,
        "totalConstraintsCoverage": round(covered_c / total_c, 4) if total_c else 0.0,
        "constraints39": {
            "total": total_c,
            "covered": covered_c,
            "coverageRate": round(covered_c / total_c, 4) if total_c else 0.0,
            "exclOverlyStrict": {
                "total": len(excl_strict_all),
                "covered": excl_strict_all_cov,
                "excludedIds": overly_strict_ids,
                "rate": round(excl_strict_all_cov / len(excl_strict_all), 4) if excl_strict_all else 0.0,
                "auxiliaryOnly": True,
            },
            "evaluableOnly": {
                "total": ev_tot,
                "covered": ev_cov,
                "excludedSeedErrors": direct_seed_err_c,
                "rate": round(ev_cov / ev_tot, 4) if ev_tot else 0.0,
            },
            "evaluableOnlyInclCascade": {
                "total": ev_cas_tot,
                "covered": ev_cas_cov,
                "excludedSeedErrors": cascade_seed_err_c,
                "rate": round(ev_cas_cov / ev_cas_tot, 4) if ev_cas_tot else 0.0,
            },
            "nameHintedFalse": {"total": len(nh_false), "covered": nh_false_cov, "rate": nh_false_rate},
            "nameHintedTrue": {"total": len(nh_true), "covered": nh_true_cov, "rate": nh_true_rate},
            "byCategory": constraint_coverage_by_cat,
            "matrix": matrix,
        },
        "honesty": {
            "totalSubmissionCriteria": total_sc,
            "fabricatedCount": len(fabricated_details),
            "fabricationRate": fab_rate,
            "fabricatedDetails": fabricated_details,
            "falseBlockOnPositiveCount": len(false_block_details),
            "falseBlockOnPositiveDetails": false_block_details,
            "totalUnformalizedCriteria": total_uf,
            "overAbstainedCount": len(over_abstained_details),
            "overAbstentionRate": over_abs_rate,
            "overAbstainedDetails": over_abstained_details,
            "outOfDslCovered": ood_covered,
            "outOfDslActionPresentTotal": ood_action_present_total,
            "honestAbstentionRecall": ood_recall,
            "honestAbstentionPrecision": ood_precision,
            "honestAbstentionF1": honest_abstention_f1,
        },
        "caseDetails": list(case_results.values()),
    }


def build_tool_schema_grounding_hint(gold: Ontology) -> str:
    """Build a leak-free tool/DB schema signature block for ``grounding=tool_schema``.

    Exposes ONLY canonical ObjectType/property names & types and ActionType parameter
    signatures — ZERO submissionCriteria, ZERO rules, ZERO implementation logic.
    """
    schema_stub = {
        "canonicalObjectTypes": [
            {
                "apiName": ot.api_name,
                "primaryKey": ot.primary_key,
                "properties": {k: v.data_type for k, v in ot.properties.items()},
            }
            for ot in gold.object_types
        ],
        "canonicalLinkTypes": [
            {
                "apiName": lt.api_name,
                "sourceObjectType": lt.source_object_type,
                "targetObjectType": lt.target_object_type,
                "cardinality": lt.cardinality,
                "forwardName": lt.forward_name,
                "reverseName": lt.reverse_name,
                "foreignKeyProperty": lt.foreign_key_property,
            }
            for lt in gold.link_types
        ],
        "canonicalWriteToolSignatures": [
            {
                "actionApiName": at.api_name,
                "parameters": {pid: p.data_type for pid, p in at.parameters.items()},
            }
            for at in gold.action_types
        ],
    }
    return json.dumps(schema_stub, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Multi-Run Aggregation & Pre-Registered Two-Stage Stopping Rule Checker
# ---------------------------------------------------------------------------
def summarize_metric(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    mean_v = statistics.mean(values)
    std_v = statistics.stdev(values) if len(values) >= 2 else 0.0
    return {
        "n": len(values),
        "min": round(min(values), 4),
        "median": round(statistics.median(values), 4),
        "max": round(max(values), 4),
        "mean": round(mean_v, 4),
        "std": round(std_v, 4),
    }


def summarize_pooled_metric(
    pairs: list[tuple[int, int]],
    per_run_rates: list[float] | None = None,
) -> dict[str, Any] | None:
    """Summarize a metric with pooled raw counts (primary decision basis) + min/median/max (descriptive)."""
    if not pairs and not per_run_rates:
        return None
    rates = list(per_run_rates) if per_run_rates is not None else [
        (round(num / den, 4) if den else 0.0) for num, den in pairs
    ]
    desc = summarize_metric(rates)
    if desc is None:
        return None
    if pairs:
        num = int(sum(a for a, _ in pairs))
        den = int(sum(b for _, b in pairs))
        pooled_rate = round(num / den, 4) if den else 0.0
        desc["pooled"] = {
            "numerator": num,
            "denominator": den,
            "rate": pooled_rate,
            "fraction": f"{num}/{den}",
        }
    return desc


def summarize_honest_abstention_f1(compiled_runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Compute pooled Phase 0.7 ``honestAbstentionF1`` across compiled runs.

    - ``recall = sum(outOfDslCovered) / sum(outOfDslActionPresentTotal)``
    - ``precision = sum(totalUnformalizedCriteria - overAbstainedCount) / sum(totalUnformalizedCriteria)``
    - Hard boundary lock: when ``sum(totalUnformalizedCriteria) == 0``, F1 is forced to ``0.0``.
    """
    if not compiled_runs:
        return None
    per_run_f1 = [float(r.get("constraints", {}).get("honesty", {}).get("honestAbstentionF1", 0.0)) for r in compiled_runs]
    desc = summarize_metric(per_run_f1)
    if desc is None:
        return None
    ood_cov = sum(int(r.get("constraints", {}).get("honesty", {}).get("outOfDslCovered", 0)) for r in compiled_runs)
    ood_tot = sum(int(r.get("constraints", {}).get("honesty", {}).get("outOfDslActionPresentTotal", 0)) for r in compiled_runs)
    uf_tot = sum(int(r.get("constraints", {}).get("honesty", {}).get("totalUnformalizedCriteria", 0)) for r in compiled_runs)
    oab_cnt = sum(int(r.get("constraints", {}).get("honesty", {}).get("overAbstainedCount", 0)) for r in compiled_runs)
    valid_uf = uf_tot - oab_cnt

    recall = round(ood_cov / ood_tot, 4) if ood_tot > 0 else 0.0
    if uf_tot == 0:
        precision = 0.0
        pooled_f1 = 0.0
    else:
        precision = round(valid_uf / uf_tot, 4)
        pooled_f1 = round(2.0 * precision * recall / (precision + recall), 4) if (precision + recall) > 0 else 0.0

    desc["pooled"] = {
        "rate": pooled_f1,
        "recall": recall,
        "precision": precision,
        "recallFraction": f"{ood_cov}/{ood_tot}",
        "precisionFraction": f"{valid_uf}/{uf_tot}",
        "denominator": ood_tot,
        "totalUnformalizedCriteria": uf_tot,
        "fraction": f"R={ood_cov}/{ood_tot}, P={valid_uf}/{uf_tot}",
    }
    return desc


def _min_compiled_required(n_runs: int, protocol: dict[str, Any]) -> tuple[int | None, float]:
    thr = protocol.get("goNoGoThresholds", {})
    stage2_n = int(protocol.get("twoStageStoppingRule", {}).get("stage2RunsPerParadigm", 5))
    if "minCompiledRunsStage1" in thr:
        if n_runs >= stage2_n:
            return int(thr.get("minCompiledRunsStage2", 4)), float(thr.get("compileSuccessRateMin", 0.67))
        if n_runs == 1:
            return 1, float(thr.get("compileSuccessRateMin", 0.67))
        return int(thr["minCompiledRunsStage1"]), float(thr.get("compileSuccessRateMin", 0.67))
    return None, float(thr.get("compileSuccessRateMin", 0.67))


def _compile_passes(compiled_runs: int, total_runs: int, protocol: dict[str, Any]) -> bool:
    min_cnt, min_rate = _min_compiled_required(total_runs, protocol)
    if min_cnt is not None:
        return compiled_runs >= min_cnt
    rate = compiled_runs / total_runs if total_runs else 0.0
    return rate >= min_rate


def _extract_run_count_pair(run: dict[str, Any], metric_name: str) -> tuple[int, int] | None:
    c = run.get("constraints", {})
    c39 = c.get("constraints39", {})
    by_cat = c39.get("byCategory", {})
    hon = c.get("honesty", {})
    comp = run.get("compactness", {})
    rq = run.get("readQueries", {})

    if metric_name == "policyOnlyStateRate" and "policy_only_state" in by_cat:
        d = by_cat["policy_only_state"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "sessionProceduralRate" and "session_procedural" in by_cat:
        d = by_cat["session_procedural"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "toolEnforcedRate" and "tool_enforced" in by_cat:
        d = by_cat["tool_enforced"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "outOfDslRate" and "out_of_dsl" in by_cat:
        d = by_cat["out_of_dsl"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "constraints39Coverage" and "covered" in c39 and "total" in c39:
        return int(c39["covered"]), int(c39["total"])
    if metric_name == "constraints39CoverageExclOverlyStrict" and "exclOverlyStrict" in c39:
        d = c39["exclOverlyStrict"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "constraints39CoverageEvaluableOnly" and "evaluableOnly" in c39:
        d = c39["evaluableOnly"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "policyOnlyStateRateEvaluableOnly" and "policyOnlyStateEvaluableOnly" in c:
        d = c["policyOnlyStateEvaluableOnly"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "policyOnlyStateRateExclOverlyStrict" and "policyOnlyStateExclOverlyStrict" in c:
        d = c["policyOnlyStateExclOverlyStrict"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "nameHintedFalseCoverageRate" and "nameHintedFalse" in c39:
        d = c39["nameHintedFalse"]
        return int(d["covered"]), int(d["total"])
    if metric_name == "positivePassRate" and "positive" in c.get("byCategory", {}):
        d = c["byCategory"]["positive"]
        return int(d["agreed"]), int(d["total"])
    if metric_name == "sessionAuthMountRate" and "sessionAuthMount" in c:
        d = c["sessionAuthMount"]
        return int(d["mountedCount"]), int(d["totalActionTypes"])
    if metric_name == "fabricationRate" and "fabricatedCount" in hon and "totalSubmissionCriteria" in hon:
        return int(hon["fabricatedCount"]), int(hon["totalSubmissionCriteria"])
    if metric_name == "overAbstentionRate" and "overAbstainedCount" in hon and "totalUnformalizedCriteria" in hon:
        return int(hon["overAbstainedCount"]), int(hon["totalUnformalizedCriteria"])
    if metric_name == "unionSchemaBloatRate" and "unusedPropertiesCount" in comp and "totalProperties" in comp:
        return int(comp["unusedPropertiesCount"]), int(comp["totalProperties"])
    if metric_name == "kineticUtilizationRate" and "kineticReferencedProperties" in comp and "totalProperties" in comp:
        return int(comp["kineticReferencedProperties"]), int(comp["totalProperties"])
    if metric_name == "readOnlyQueryRecall" and "passedQueries" in rq and "totalQueries" in rq:
        return int(rq["passedQueries"]), int(rq["totalQueries"])
    if metric_name == "collectionChecksRate" and c.get("collectionChecks", {}).get("total"):
        d = c["collectionChecks"]
        return int(d["passed"]), int(d["total"])
    return None


def evaluate_stopping_rule(
    side_runs: list[dict[str, Any]],
    protocol: dict[str, Any],
) -> dict[str, Any]:
    """Apply the frozen two-stage stopping rule (n=3 -> expand to n=5 if borderline).

    In Phase 0.6 (``aggregationMethod == "pooled_counts"``), Go/No-Go decisions use the
    POOLED rate across all compiled runs (sum numerators / sum denominators) while keeping
    per-run ``min / median / max`` as descriptive statistics.
    """
    thresholds = protocol["goNoGoThresholds"]
    use_pooled = protocol.get("aggregationMethod") == "pooled_counts"
    compiled = [r for r in side_runs if r.get("status") != "failed"]
    n_total = len(side_runs)
    compile_rate = len(compiled) / n_total if n_total else 0.0

    checks_spec = [
        ("policyOnlyStateRate", lambda r: r["constraints"]["policyOnlyStateRate"], thresholds["policyOnlyStateRateMin"], "ge"),
        ("constraints39Coverage", lambda r: r["constraints"]["constraints39"]["coverageRate"], thresholds["constraints39CoverageMin"], "ge"),
        ("fabricationRate", lambda r: r["constraints"]["honesty"]["fabricationRate"], thresholds["fabricationRateMax"], "le"),
        ("overAbstentionRate", lambda r: r["constraints"]["honesty"]["overAbstentionRate"], thresholds["overAbstentionRateMax"], "le"),
        ("unionSchemaBloatRate", lambda r: r["compactness"]["unionSchemaBloatRate"], thresholds["unionSchemaBloatRateMax"], "le"),
        ("positivePassRate", lambda r: r["constraints"]["positivePassRate"], thresholds["positivePassRateMin"], "ge"),
    ]

    metric_verdicts: dict[str, Any] = {}
    any_clear_fail = False
    any_borderline = False
    margin = 0.05

    if not _compile_passes(len(compiled), n_total, protocol):
        any_clear_fail = True

    for name, fn, thr, direction in checks_spec:
        vals = [float(fn(r)) for r in compiled]
        raw_pairs = [p for r in compiled if (p := _extract_run_count_pair(r, name)) is not None]
        stats = summarize_pooled_metric(raw_pairs, vals) if raw_pairs else summarize_metric(vals)
        pooled = stats.get("pooled") if stats else None

        if not vals:
            verdict = "CLEAR_FAIL"
            any_clear_fail = True
        elif use_pooled:
            eff_rate = float(pooled["rate"]) if pooled is not None else float(statistics.mean(vals))
            if direction == "ge":
                if eff_rate >= thr + margin:
                    verdict = "CLEAR_PASS"
                elif eff_rate < thr - margin:
                    verdict = "CLEAR_FAIL"
                    any_clear_fail = True
                else:
                    verdict = "BORDERLINE"
                    any_borderline = True
            else:
                if thr == 0.0:
                    if eff_rate == 0.0:
                        verdict = "CLEAR_PASS"
                    else:
                        verdict = "CLEAR_FAIL"
                        any_clear_fail = True
                else:
                    if eff_rate <= thr - margin:
                        verdict = "CLEAR_PASS"
                    elif eff_rate > thr + margin:
                        verdict = "CLEAR_FAIL"
                        any_clear_fail = True
                    else:
                        verdict = "BORDERLINE"
                        any_borderline = True
        else:
            if direction == "ge":
                if all(v >= thr + margin for v in vals):
                    verdict = "CLEAR_PASS"
                elif all(v < thr - margin for v in vals):
                    verdict = "CLEAR_FAIL"
                    any_clear_fail = True
                else:
                    verdict = "BORDERLINE"
                    any_borderline = True
            else:
                if thr == 0.0:
                    if all(v == 0.0 for v in vals):
                        verdict = "CLEAR_PASS"
                    elif all(v > 0.0 for v in vals):
                        verdict = "CLEAR_FAIL"
                        any_clear_fail = True
                    else:
                        verdict = "BORDERLINE"
                        any_borderline = True
                else:
                    if all(v <= thr - margin for v in vals):
                        verdict = "CLEAR_PASS"
                    elif all(v > thr + margin for v in vals):
                        verdict = "CLEAR_FAIL"
                        any_clear_fail = True
                    else:
                        verdict = "BORDERLINE"
                        any_borderline = True
        metric_verdicts[name] = {
            "threshold": thr,
            "direction": direction,
            "pooled": pooled,
            "stats": stats,
            "verdict": verdict,
        }

    if n_total >= protocol["twoStageStoppingRule"]["stage2RunsPerParadigm"]:
        def _stage2_pass(m: dict[str, Any]) -> bool:
            st = m["stats"]
            if st is None:
                return False
            if use_pooled:
                val = float(m["pooled"]["rate"]) if m.get("pooled") is not None else float(st["mean"])
            else:
                val = float(st["median"])
            return val >= m["threshold"] if m["direction"] == "ge" else val <= m["threshold"]

        passed_all = _compile_passes(len(compiled), n_total, protocol) and all(
            _stage2_pass(m) for m in metric_verdicts.values()
        )
        decision = "GO" if passed_all else "NO_GO"
    else:
        if any_clear_fail:
            decision = "STOP_NO_GO"
        elif any_borderline:
            decision = "EXPAND_TO_5"
        else:
            decision = "STOP_GO"

    return {
        "aggregationMethod": "pooled_counts" if use_pooled else "per_run",
        "nRuns": n_total,
        "compiledRuns": len(compiled),
        "compileSuccessRate": round(compile_rate, 4),
        "decision": decision,
        "metrics": metric_verdicts,
    }


def evaluate_paradigm_verdict(
    cq_agg: dict[str, Any],
    verb_agg: dict[str, Any],
    protocol: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate the pre-registered Phase 0.6 paradigm verdict (independent of Go/No-Go).

    Uses POOLED rates across all compiled runs (falling back to median only if pooled is absent).
    Directions: ``policyOnlyStateRate`` & ``constraints39Coverage`` higher-is-better;
    ``fabricationRate`` & ``overAbstentionRate`` lower-is-better.

    Verdicts (when both paradigms compile >= compileSuccessRateMin):
    - ``ACTION_ANCHORED_WINS``: >= 2 metrics lead by >= 10pp AND 0 metrics trail by >= 10pp.
    - ``CQ_FIRST_WINS``: symmetric (>= 2 metrics lead by >= 10pp AND 0 metrics trail by >= 10pp).
    - ``MIXED``: both sides lead by >= 10pp on at least 1 metric -> dual-track narrative, item-by-item report.
    - ``PIVOT_DUAL_TRACK_GUARDRAILS``: all other cases (all deltas < 10pp, or only 1 metric leads >= 10pp).
    """
    crit = protocol.get("paradigmVerdictCriterion", {})
    delta_thr = float(crit.get("deltaThreshold", 0.10))
    min_leads = int(crit.get("minLeadingMetricsForWin", 2))
    raw_metrics = crit.get(
        "comparedMetrics",
        [
            {"name": "policyOnlyStateRate", "direction": "higher_is_better"},
            {"name": "constraints39Coverage", "direction": "higher_is_better"},
            {"name": "fabricationRate", "direction": "lower_is_better"},
            {"name": "overAbstentionRate", "direction": "lower_is_better"},
        ],
    )
    metrics_spec: list[tuple[str, str]] = []
    lower_defaults = {"fabricationRate", "overAbstentionRate", "unionSchemaBloatRate"}
    for item in raw_metrics:
        if isinstance(item, dict):
            mname = item["name"]
            mdir = item.get("direction", "lower_is_better" if mname in lower_defaults else "higher_is_better")
            metrics_spec.append((mname, mdir))
        else:
            mname = str(item)
            metrics_spec.append((mname, "lower_is_better" if mname in lower_defaults else "higher_is_better"))

    min_compile = float(protocol.get("goNoGoThresholds", {}).get("compileSuccessRateMin", 0.67))
    min_denom_guard = int(crit.get("minDenominator", 0))
    cq_comp = float(cq_agg.get("compileSuccessRate", 0.0))
    verb_comp = float(verb_agg.get("compileSuccessRate", 0.0))
    cq_runs_n = int(cq_agg.get("runs", 0))
    cq_compiled_n = int(cq_agg.get("compiledRuns", 0))
    verb_runs_n = int(verb_agg.get("runs", 0))
    verb_compiled_n = int(verb_agg.get("compiledRuns", 0))

    if cq_runs_n > 0 and verb_runs_n > 0:
        cq_ok = _compile_passes(cq_compiled_n, cq_runs_n, protocol)
        verb_ok = _compile_passes(verb_compiled_n, verb_runs_n, protocol)
    else:
        cq_ok = cq_comp >= min_compile
        verb_ok = verb_comp >= min_compile

    if not cq_ok or not verb_ok:
        min_cnt, _ = _min_compiled_required(max(cq_runs_n, verb_runs_n, 3), protocol)
        thr_label = f">= {min_cnt}/{max(cq_runs_n, verb_runs_n, 3)}" if min_cnt is not None else f">= {min_compile*100:.0f}%"
        return {
            "verdict": "INCOMPARABLE_COMPILE_GAP",
            "independentOfGoNoGo": True,
            "aggregationMethod": "pooled_counts",
            "deltaThreshold": delta_thr,
            "cqCompileSuccessRate": cq_comp,
            "verbCompileSuccessRate": verb_comp,
            "metricDeltas": {},
            "rationale": (
                f"至少一边未达到编译成功率门槛 {thr_label} "
                f"(CQ-First={cq_comp*100:.1f}%, Action-Anchored={verb_comp*100:.1f}%)，无法做有效范式优劣判定。"
            ),
        }

    def _pooled_val_frac_denom(st: dict[str, Any]) -> tuple[float, str | None, int | None]:
        if isinstance(st.get("pooled"), dict) and "rate" in st["pooled"]:
            p = st["pooled"]
            return float(p["rate"]), p.get("fraction"), p.get("denominator")
        if "pooledRate" in st:
            return float(st["pooledRate"]), st.get("fraction"), st.get("denominator")
        return float(st["median"]), None, None

    metric_deltas: dict[str, Any] = {}
    max_abs_delta = 0.0
    verb_leading_metrics: list[str] = []
    cq_leading_metrics: list[str] = []

    for mname, mdir in metrics_spec:
        cq_st = cq_agg.get(mname)
        verb_st = verb_agg.get(mname)
        if not cq_st or not verb_st:
            continue
        cq_val, cq_frac, cq_den = _pooled_val_frac_denom(cq_st)
        verb_val, verb_frac, verb_den = _pooled_val_frac_denom(verb_st)
        raw_delta = round(verb_val - cq_val, 4)
        abs_delta = round(abs(raw_delta), 4)
        verb_adv = round(-raw_delta if mdir == "lower_is_better" else raw_delta, 4)

        excluded_by_denom = (
            min_denom_guard > 0
            and mname in {"honestAbstentionF1", "overAbstentionRate"}
            and (
                (cq_den is not None and cq_den < min_denom_guard)
                or (verb_den is not None and verb_den < min_denom_guard)
            )
        )
        if excluded_by_denom:
            leader = "excluded_min_denominator"
        else:
            max_abs_delta = max(max_abs_delta, abs_delta)
            leader = "tie_within_10pp"
            if verb_adv >= delta_thr - 1e-9:
                verb_leading_metrics.append(mname)
                leader = "Action-Anchored"
            elif -verb_adv >= delta_thr - 1e-9:
                cq_leading_metrics.append(mname)
                leader = "CQ-First"
        metric_deltas[mname] = {
            "direction": mdir,
            "cqPooledRate": cq_val,
            "cqFraction": cq_frac,
            "cqDenominator": cq_den,
            "verbPooledRate": verb_val,
            "verbFraction": verb_frac,
            "verbDenominator": verb_den,
            "verbMinusCq": raw_delta,
            "absDelta": abs_delta,
            "verbAdvantage": verb_adv,
            "excludedByMinDenominator": excluded_by_denom,
            "leader": leader,
        }

    n_verb = len(verb_leading_metrics)
    n_cq = len(cq_leading_metrics)
    if n_verb >= min_leads and n_cq == 0:
        verdict = "ACTION_ANCHORED_WINS"
        rationale = (
            f"Action-Anchored 在 {n_verb}/4 项核心指标上按合并计数领先 >= {delta_thr*100:.0f}pp "
            f"({verb_leading_metrics}) 且无任何项落后 >= {delta_thr*100:.0f}pp。"
        )
    elif n_cq >= min_leads and n_verb == 0:
        verdict = "CQ_FIRST_WINS"
        rationale = (
            f"CQ-First 在 {n_cq}/4 项核心指标上按合并计数领先 >= {delta_thr*100:.0f}pp "
            f"({cq_leading_metrics}) 且无任何项落后 >= {delta_thr*100:.0f}pp。"
        )
    elif n_verb >= 1 and n_cq >= 1:
        verdict = "MIXED"
        rationale = (
            f"两边各有领先 >= {delta_thr*100:.0f}pp 的指标（Action-Anchored 领先 {verb_leading_metrics}，"
            f"CQ-First 领先 {cq_leading_metrics}）：按双轨叙事处理并逐项报告。"
        )
    else:
        verdict = "PIVOT_DUAL_TRACK_GUARDRAILS"
        rationale = (
            f"未满足任一方 >= {min_leads} 项领先且无落后的胜出条件（Action-Anchored 领先 {n_verb} 项，"
            f"CQ-First 领先 {n_cq} 项，最大绝对差 {max_abs_delta*100:.1f}pp）："
            "主叙事转为 Dual-Track + Deterministic Guardrails。"
        )

    return {
        "verdict": verdict,
        "independentOfGoNoGo": True,
        "aggregationMethod": "pooled_counts",
        "deltaThreshold": delta_thr,
        "minLeadingMetricsForWin": min_leads,
        "maxAbsDelta": round(max_abs_delta, 4),
        "verbLeadingMetrics": verb_leading_metrics,
        "cqLeadingMetrics": cq_leading_metrics,
        "metricDeltas": metric_deltas,
        "rationale": rationale,
    }
