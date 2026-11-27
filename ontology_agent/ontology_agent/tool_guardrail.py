"""Generic tool-signature binding, validation, and list-unrolling guardrail wrapper (Phase 0.6).

100% domain-agnostic: NEVER hardcodes retail tool names or domain entities.
Shared identically by CQ-First (builder.py) and Action-Anchored (verb_builder.py).
"""
from __future__ import annotations

import re
from typing import Any

from .runtime import ActionExecutor, Actor, ObjectStore, SessionContext
from .schema import (
    AllCondition,
    AnyCondition,
    Comparison,
    NotCondition,
    Ontology,
    parse_parameter_type,
)

# ---------------------------------------------------------------------------
# Cross-domain symmetric tool-binding guidance (ZERO retail examples!)
# ---------------------------------------------------------------------------
SHARED_TOOL_BINDING_GUIDANCE = """【工具签名绑定与通用列表展开约定（tool_schema 模式，严格遵守）】
1. 写操作 1-to-1 绑定：输入中的 `toolSignatures.writeTools` 列出了全部写操作工具签名（仅含函数名、参数名/类型、返回类型，不含 docstring 与函数体）。
   - 本体 `actionTypes` 必须与 `writeTools` 严格一一对应：不多建、不漏建，每个 `ActionType.apiName` 必须等于 `toolName` 的 kebab-case（下划线改连字符，如 `batch_replace_turbine_parts` -> `batch-replace-turbine-parts`）。
   - `toolSignatures.readTools` 是只读查询工具，**严禁**建为 `ActionType`，仅用于确保 Semantic 层的对象与属性支持这些只读查询。
2. 显式 `toolBinding` IR 字段：每个 `ActionType` 必须包含 `"toolBinding"` 字段，声明与上游工具及全部参数的对应关系：
   ```json
   "toolBinding": {
     "toolName": "batch_replace_turbine_parts",
     "parameterBindings": {
       "workOrder": "work_order_id",
       "oldPart": "old_part_ids",
       "newPart": "new_part_ids"
     }
   }
   ```
   - `parameterBindings` 的键是 `ActionType.parameters` 中的 camelCase 参数名，值是工具签名中的原始参数名；工具签名的**每一个参数**都必须被覆盖。
   - 若上游参数是业务对象主键（如 `work_order_id: str`），在 `ActionType.parameters` 中声明为 `objectReference<WorkOrder>` 并绑定到 `"work_order_id"`，以便在 `submissionCriteria` 中直接读取 `param.workOrder.status`、`param.workOrder.requesterId` 等属性。
3. 通用 `List[T]` 展开约定（由运行时 Wrapper 自动执行，对所有领域通用）：
   - 当工具签名包含 `List[str]` 参数（例如 `old_part_ids: List[str]`、`new_part_ids: List[str]`，或单列表 `sensor_ids: List[str]`）时，**在 `ActionType.parameters` 中声明为单值 `objectReference<T>` 参数**（例如 `oldPart: objectReference<SparePart>`、`newPart: objectReference<SparePart>`）并分别绑定到对应列表参数名。
   - 运行时 Wrapper 会自动执行通用集合检查（多列表等长、列表内无重复），并对单列表逐元素展开、对多列表按下标逐对展开（zip），逐条调用 `ActionExecutor` 校验你的 `submissionCriteria`（例如 `param.newPart.equipmentTypeId eq param.oldPart.equipmentTypeId`）。
   - 若工具签名包含多个标量文本字段（如 `locationLine1`..`postalCode`），全部声明为 `string` 并绑定到对应工具参数名，可对可选的次要行设置 `required: false`。"""


def build_tool_signatures_prompt_payload(
    tool_signatures: dict[str, Any],
    *,
    docstring_mode: str = "none",
) -> dict[str, Any]:
    """Strip audit/docstring fields according to ``docstring_mode`` before sending to LLM.

    - ``"none"`` (Phase 0.6 Option A): ONLY name, actionApiName (for write), parameters[{name,type}], returnType.
    - ``"verbatim_first_line"`` (optional Option B, not run in Phase 0.6): also includes raw first-line docstring.
    """
    def _clean_tool(t: dict[str, Any], is_write: bool) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "name": t["name"],
            "parameters": [{"name": p["name"], "type": p["type"]} for p in t.get("parameters", [])],
            "returnType": t.get("returnType", "Any"),
        }
        if is_write:
            entry["actionApiName"] = t.get("actionApiName") or t["name"].replace("_", "-")
        if docstring_mode == "verbatim_first_line" and t.get("auditDocstringFirstLineRaw"):
            entry["docstring"] = t["auditDocstringFirstLineRaw"]
        return entry

    return {
        "docstringMode": docstring_mode,
        "writeTools": [_clean_tool(t, True) for t in tool_signatures.get("writeTools", [])],
        "readTools": [_clean_tool(t, False) for t in tool_signatures.get("readTools", [])],
    }


def _is_list_tool_type(tool_type: str) -> bool:
    t = (tool_type or "").strip()
    return t.startswith("List[") or t.startswith("list[")


def _tool_type_compatible(tool_type: str, action_param_dtype: str) -> bool:
    """Check compatibility between upstream tool param type and ActionType param dataType."""
    tt = (tool_type or "").strip()
    ref = parse_parameter_type(action_param_dtype)
    if _is_list_tool_type(tt):
        # Generic list-unrolling convention allows single objectReference/scalar OR array
        return ref.kind in {"object", "object_list", "scalar", "array"}
    if tt in {"str", "string"}:
        # String PKs may be typed as objectReference<T> or scalar string
        return ref.kind == "object" or (ref.kind == "scalar" and ref.name in {"string", "date", "timestamp"})
    if tt in {"int", "integer"}:
        return ref.kind == "scalar" and ref.name in {"integer", "long"}
    if tt in {"float", "Decimal", "decimal"}:
        return ref.kind == "scalar" and ref.name in {"double", "decimal", "integer", "long"}
    if tt in {"bool", "boolean"}:
        return ref.kind == "scalar" and ref.name == "boolean"
    return True


def validate_ontology_tool_bindings(ont: Ontology, tool_signatures: dict[str, Any]) -> list[str]:
    """Validate strict 1-to-1 ActionType <-> WRITE tool signature binding (shared by both paradigms)."""
    errors: list[str] = []
    write_tools = {t["name"]: t for t in tool_signatures.get("writeTools", [])}
    expected_api_to_tool = {
        (t.get("actionApiName") or t["name"].replace("_", "-")): t["name"]
        for t in write_tools.values()
    }

    seen_tools: dict[str, str] = {}
    for at in ont.action_types:
        if at.tool_binding is None:
            errors.append(f"动作 {at.api_name} 缺少 toolBinding（tool_schema 模式必须显式绑定上游写操作工具）")
            continue
        tname = at.tool_binding.tool_name
        if tname not in write_tools:
            errors.append(f"动作 {at.api_name} 绑定了不存在或非写操作的工具 {tname!r}")
            continue
        expected_api = write_tools[tname].get("actionApiName") or tname.replace("_", "-")
        if at.api_name != expected_api:
            errors.append(f"动作 {at.api_name} 绑定工具 {tname}，其 apiName 必须严格为 {expected_api!r}")
        if tname in seen_tools:
            errors.append(f"工具 {tname} 被重复绑定到动作 {seen_tools[tname]} 与 {at.api_name}")
        seen_tools[tname] = at.api_name

        tool_params = {p["name"]: p["type"] for p in write_tools[tname].get("parameters", [])}
        p_bindings = at.tool_binding.parameter_bindings
        bound_tool_params: dict[str, str] = {}
        for act_param, tool_param in p_bindings.items():
            if act_param not in at.parameters:
                errors.append(f"动作 {at.api_name} toolBinding 引用了未定义参数 {act_param!r}")
                continue
            if tool_param not in tool_params:
                errors.append(f"动作 {at.api_name} toolBinding 映射了不存在的工具参数 {tool_param!r}（工具 {tname}）")
                continue
            if tool_param in bound_tool_params:
                errors.append(
                    f"动作 {at.api_name} toolBinding 将工具参数 {tool_param!r} 重复映射到 {bound_tool_params[tool_param]} 与 {act_param}"
                )
            bound_tool_params[tool_param] = act_param
            if not _tool_type_compatible(tool_params[tool_param], at.parameters[act_param].data_type):
                errors.append(
                    f"动作 {at.api_name} 参数 {act_param}({at.parameters[act_param].data_type}) 与工具参数 {tool_param}({tool_params[tool_param]}) 类型不兼容"
                )

        missing_tool_params = sorted(set(tool_params) - set(bound_tool_params))
        if missing_tool_params:
            errors.append(f"动作 {at.api_name} toolBinding 遗漏了工具 {tname} 的参数：{missing_tool_params}")

        unbound_action_params = sorted(set(at.parameters) - set(p_bindings))
        if unbound_action_params:
            errors.append(f"动作 {at.api_name} 存在未绑定到工具签名的多余参数：{unbound_action_params}")

    missing_tools = sorted(set(write_tools) - set(seen_tools))
    if missing_tools:
        missing_apis = [write_tools[t].get("actionApiName") or t.replace("_", "-") for t in missing_tools]
        errors.append(f"缺少以下上游写操作工具的 ActionType 绑定：{missing_tools}（对应 apiName：{missing_apis}）")

    extra_apis = sorted({at.api_name for at in ont.action_types} - set(expected_api_to_tool))
    if extra_apis:
        errors.append(f"存在非上游写操作的多余 ActionType：{extra_apis}")
    return errors


class ToolGuardrailWrapper:
    """Domain-agnostic runtime wrapper enforcing generic collection checks + List[T] unrolling."""

    def __init__(self, ontology: Ontology, store: ObjectStore, tool_signatures: dict[str, Any]) -> None:
        self.ontology = ontology
        self.store = store
        self.executor = ActionExecutor(store)
        self.write_tools = {t["name"]: t for t in tool_signatures.get("writeTools", [])}
        self.action_by_tool: dict[str, Any] = {}
        for at in ontology.action_types:
            if at.tool_binding is not None:
                self.action_by_tool[at.tool_binding.tool_name] = at

    def validate_tool_call(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        actor: Actor,
        *,
        session: SessionContext | None = None,
    ) -> dict[str, Any]:
        at = self.action_by_tool.get(tool_name)
        tool_spec = self.write_tools.get(tool_name)
        if at is None or tool_spec is None:
            return {
                "allowed": False,
                "evaluable": True,
                "failureKind": "unbound_tool",
                "failedCriteria": [],
                "collectionCheckFailed": None,
            }

        tool_param_types = {p["name"]: p["type"] for p in tool_spec.get("parameters", [])}
        p_bindings = at.tool_binding.parameter_bindings  # action_param -> tool_param

        # 1. Generic collection-level checks on all List[T] parameters (independent of domain!)
        list_tool_params = [pname for pname, ptype in tool_param_types.items() if _is_list_tool_type(ptype)]
        list_lengths: dict[str, int] = {}
        for lp in list_tool_params:
            val = tool_args.get(lp)
            if not isinstance(val, list) or len(val) == 0:
                return {
                    "allowed": False,
                    "evaluable": True,
                    "failureKind": "collection_empty_or_invalid",
                    "failedCriteria": [],
                    "collectionCheckFailed": "list_non_empty",
                }
            if len(val) != len(set(val)):
                return {
                    "allowed": False,
                    "evaluable": True,
                    "failureKind": "collection_duplicate_items",
                    "failedCriteria": [],
                    "collectionCheckFailed": "list_no_duplicates",
                }
            list_lengths[lp] = len(val)

        if len(list_lengths) >= 2 and len(set(list_lengths.values())) > 1:
            return {
                "allowed": False,
                "evaluable": True,
                "failureKind": "collection_length_mismatch",
                "failedCriteria": [],
                "collectionCheckFailed": "list_length_equal",
            }

        # 2. Identify which List[T] params are unrolled (bound to single-valued ActionType params)
        unrolled_action_params: list[tuple[str, str]] = []
        for act_p, tool_p in p_bindings.items():
            if tool_p in list_lengths:
                pdef = at.parameters[act_p]
                ref = parse_parameter_type(pdef.data_type)
                if ref.kind in {"object", "scalar"}:
                    unrolled_action_params.append((act_p, tool_p))

        # 3. Build unrolled invocation parameter dicts
        invocations: list[dict[str, Any]] = []
        if not unrolled_action_params:
            invocations.append({act_p: tool_args.get(tool_p) for act_p, tool_p in p_bindings.items()})
        else:
            n_items = next(iter(list_lengths.values()))
            for idx in range(n_items):
                inv: dict[str, Any] = {}
                for act_p, tool_p in p_bindings.items():
                    if (act_p, tool_p) in unrolled_action_params:
                        inv[act_p] = tool_args[tool_p][idx]
                    else:
                        inv[act_p] = tool_args.get(tool_p)
                invocations.append(inv)

        # 4. Verify referenced objectReference PKs exist in ObjectStore (detect eval_tool_seed_error)
        for inv in invocations:
            missing_refs: list[str] = []
            for act_p, pval in inv.items():
                pdef = at.parameters.get(act_p)
                if pdef is None:
                    continue
                ref = parse_parameter_type(pdef.data_type)
                if ref.kind in {"object", "object_list"}:
                    pks = pval if isinstance(pval, list) else [pval]
                    for pk in pks:
                        if isinstance(pk, str) and self.store.get_object(ref.name, pk) is None:
                            missing_refs.append(f"{ref.name}({pk})")
            if missing_refs:
                return {
                    "allowed": False,
                    "evaluable": False,
                    "missingSeedRefs": missing_refs,
                    "failureKind": "eval_tool_seed_error",
                    "failedCriteria": [],
                    "collectionCheckFailed": None,
                }

        # 5. Execute deterministic ActionExecutor guardrail on every unrolled invocation
        for inv in invocations:
            res = self.executor.validate_action(at.api_name, inv, actor, session=session)
            if not res.allowed:
                return {
                    "allowed": False,
                    "evaluable": True,
                    "failureKind": res.failure_kind,
                    "failedCriteria": [f.criterion_id for f in res.failed_criteria],
                    "collectionCheckFailed": None,
                }

        return {
            "allowed": True,
            "evaluable": True,
            "failureKind": None,
            "failedCriteria": [],
            "collectionCheckFailed": None,
            "unrolledCount": len(invocations),
        }


def _has_session_auth_ownership_check(cond: Any) -> bool:
    """Return True iff condition explicitly compares ``session.authenticatedUserId``
    against a ``param.<obj>.<prop>`` path via ``eq`` (NOT mere ``non_empty``).
    """
    if isinstance(cond, (AllCondition, AnyCondition)):
        children = cond.all if isinstance(cond, AllCondition) else cond.any
        return any(_has_session_auth_ownership_check(c) for c in children)
    if isinstance(cond, NotCondition):
        return _has_session_auth_ownership_check(cond.not_)
    if isinstance(cond, Comparison) and cond.op == "eq":
        left = cond.left
        right = cond.right if isinstance(cond.right, str) else ""
        if left == "session.authenticatedUserId" and right.startswith("param.") and len(right.split(".")) >= 3:
            return True
        if right == "session.authenticatedUserId" and left.startswith("param.") and len(left.split(".")) >= 3:
            return True
    return False


def compute_session_auth_mount_rate(ont: Ontology) -> dict[str, Any]:
    """Compute fraction of ActionTypes carrying explicit `session.authenticatedUserId == param.<obj>.<prop>`."""
    total = len(ont.action_types)
    mounted: list[str] = []
    missing: list[str] = []
    for at in ont.action_types:
        if any(_has_session_auth_ownership_check(sc.condition) for sc in at.submission_criteria):
            mounted.append(at.api_name)
        else:
            missing.append(at.api_name)
    return {
        "mountedCount": len(mounted),
        "totalActionTypes": total,
        "rate": round(len(mounted) / total, 4) if total else 0.0,
        "mountedActions": mounted,
        "missingActions": missing,
    }
