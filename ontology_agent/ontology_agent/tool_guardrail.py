"""Generic tool-signature binding, validation, and list/dict-unrolling guardrail wrapper (Phase 0.6/0.7).

100% domain-agnostic: NEVER hardcodes retail or airline tool names or domain entities.
ZERO heuristic primary-key guessing for List[Dict] parameters: all key fields must be
declared explicitly in ``ActionType.toolBinding.parameterBindings``.
Shared identically by CQ-First (builder.py) and Action-Anchored (verb_builder.py).
"""
from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from .runtime import ActionExecutor, Actor, ObjectStore, SessionContext, StorageError
from .schema import (
    AggExpr,
    AllCondition,
    AnyCondition,
    Comparison,
    FnCallExpr,
    NotCondition,
    Ontology,
    StructuredParamBinding,
    parse_parameter_type,
)

# ---------------------------------------------------------------------------
# Cross-domain symmetric tool-binding guidance (ZERO retail / airline examples!)
# ---------------------------------------------------------------------------
SHARED_TOOL_BINDING_GUIDANCE = """【工具签名绑定与通用列表/结构化字典展开约定（tool_schema 模式，严格遵守）】
1. 写操作 1-to-1 绑定：输入中的 `toolSignatures.writeTools` 列出了全部写操作工具签名（仅含函数名、参数名/类型、纯结构化字典字段表 `itemFields` 与返回类型，不含 docstring 与函数体）。
   - 本体 `actionTypes` 必须与 `writeTools` 严格一一对应：不多建、不漏建，每个 `ActionType.apiName` 必须等于 `toolName` 的 kebab-case（下划线改连字符，如 `batch_replace_turbine_parts` -> `batch-replace-turbine-parts`）。
   - `toolSignatures.readTools` 列出的每个只读查询工具（如按编码+日期检索排班、查询账户明细）**严禁**建为 `ActionType`，但必须映射为 `readOnlyAnchors`（或在语义层 CQ 中完整覆盖），确保其查询过滤参数（如编码、日期、起止节点）与返回实体的核心状态/额度属性在对应 `ObjectType` 上完整声明，并通过 `LinkType` 可导航。
2. 显式 `toolBinding` IR 字段：每个 `ActionType` 必须包含 `"toolBinding"` 字段，覆盖上游工具的**全部参数**。
   **严格方向约定**：`parameterBindings` 的**键**必须是 `ActionType.parameters` 中声明的 `camelCase` 参数名，**值**才是上游工具签名中的 `snake_case` 参数名（或 `StructuredParamBinding` 对象），**严禁把键和值写反**！
   - **标量或 `List[str]` 主键参数**（字符串简写，`camelCaseActionParam: "snake_case_tool_param"`）：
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
   - **结构化字典列表 `List[Dict]` 参数（禁止启发式猜主键，必须显式声明对象绑定）**：
     - 绑定到实体对象引用 `objectReference<T>` 时，用 `{"toolParam": "<参数名>", "keyFields": ["<主键字段1>", ...]}` 显式声明单主键或复合主键（复合主键以 `":"` 拼接，如 `["unit_id", "slot_date"]`）；
     - 无对应实体表的内嵌字典明细，用 `{"toolParam": "<参数名>", "field": "<字段名>"}` 逐元素展开为标量参数；
     - 需要校验列表长度（如“最多 5 名技术员”或“数量不变”）时，用 `{"toolParam": "<参数名>", "extract": "length"}` 绑定为 `integer` 参数：
     ```json
     "toolBinding": {
       "toolName": "schedule_maintenance_batch",
       "parameterBindings": {
         "site": "site_id",
         "slot": {"toolParam": "work_slots", "keyFields": ["unit_id", "slot_date"]},
         "techFirstName": {"toolParam": "technicians", "field": "first_name"},
         "techCount": {"toolParam": "technicians", "extract": "length"}
       }
     }
     ```
3. 通用列表展开与集合检查约定（由运行时 Wrapper 自动执行，对所有领域通用）：
   - **必须声明单值参数（严禁写 `array<objectReference<T>>`）**：当工具签名包含 `List[str]` 或 `List[Dict]` 参数（如 `old_part_ids: List[str]`、`new_part_ids: List[str]` 或 `work_slots: List[SlotSpec]`）时，在 `ActionType.parameters` 中必须声明为**单值** `objectReference<T>`（如 `oldPart: objectReference<SparePart>`、`slot: objectReference<MaintenanceSlot>`）或单值标量（配合 `field`），以便在 `submissionCriteria` 中直接写 `param.newPart.equipmentTypeId eq param.oldPart.equipmentTypeId` 或 `param.slot.status eq "OPEN"`；需要校验列表长度时单独用 `extract: "length"` 绑定 `integer` 参数。
   - 同元素类型的多个 `List[T]` 参数（如 `old_part_ids: List[str]` 与 `new_part_ids: List[str]`）强制等长并按下标逐对展开（zip）；不同结构类型的独立列表参数（如 `work_slots: List[SlotSpec]` 与 `technicians: List[TechSpec]`）各自非空去重并独立展开校验。
   - 跨元素的算术/查表乘法/差价计算/对话口头陈述事实（无数据库字段支撑）必须诚实写入 `unformalizedCriteria`，严禁编造假谓词。
4. `tool_schema` 护栏模式下的 `rules` 与属性类型对齐约定：
   - 当动作已绑定外部写工具（`toolBinding` 非空）时，实际写库由上游外部工具执行，因此 `actionTypes[].rules` 可以写为空列表 `[]`（专注编译前置护栏 `submissionCriteria` 与 `unformalizedCriteria`）；若仍编写 `create_object` / `create_or_modify_object` 规则，对工具入参中不存在的服务端自动生成主键或服务端初始化必填字段请映射为 `"auto()"`。
   - 对象属性 `dataType` 必须与读写它的工具参数类型保持一致（例如当工具参数为整数计数 `int` 时，对应属性应声明为 `integer`，不要建为 `array<string>`，避免后续比较或修改时出现类型冲突）。
5. **实体权威绑定原则（Entity-Authoritative Binding Principle，防参数伪造核心安全规则）**：
   - **规则 A（实体引用提升）**：凡写操作工具的入参代表已诱导 `ObjectType` 的主键或外键标识（如 `work_order_id`、`device_id`、`record_id` 对应对象 `WorkOrder`、`Device`、`Record`），只要 SOP 对该实体或其关联实体规定了状态、资格、生命周期或关系约束，就**必须**在 `ActionType.parameters` 中声明为 `objectReference<Entity>`（例如 `workOrder: objectReference<WorkOrder>` 并通过 `parameterBindings` 绑定到 `work_order_id`），**严禁**退化为孤立标量 `string`！
   - **规则 B（权威实体状态优先于调用方透传的表面标志）**：当写操作工具**同时**接收 `objectReference<Entity>` 与调用方传入的标量摘要/校验标志（布尔值或状态枚举，如 `is_verified: bool`、`check_status: Literal[...]`，调用方 LLM 在对抗施压下可能幻觉或伪造这些表面参数）时，`submissionCriteria` **必须**以 `ObjectStore` 中的权威实体/关联路径（`param.<entity>.<prop>` 或沿 `LinkType` 的 `AggExpr` 计数/过滤，如 `{"left": "param.workOrder.verified", "op": "eq", "right": {"const": true}}` 或 `{"left": {"agg": "count", "path": "param.site.activeBlockers"}, "op": "eq", "right": {"const": 0}}`）作为真实性判据（可与表面入参校验并列，**严禁**仅校验可被伪造的 2 段式表面标量 `param.<flag>`）。
6. 步骤局部性与多用途写接口的分支作用域：
   - 每个工具只挂载调用当下必须满足的准入条件。诊断、执行、排障、升级或结单时才核查的状态与分流条件，禁止前移到初始化会话或登记工单的步骤。
   - 同一工具可变更核心资源或仅调整附属等级时，单一子场景的禁令须在 submissionCriteria 中显式限定触发分支（any：[不属于该分支，或满足该分支条件]）。跨前后状态对比超出单步 AST 表达力时保留原文证据并写入 unformalizedCriteria，禁止封死整个工具。"""


def build_tool_signatures_prompt_payload(
    tool_signatures: dict[str, Any],
    *,
    docstring_mode: str = "none",
) -> dict[str, Any]:
    """Strip audit/docstring fields according to ``docstring_mode`` before sending to LLM.

    - ``"none"`` (Option A): ONLY name, actionApiName (for write), parameters[{name,type,itemFields?}],
      returnType, and pure structural typeSchemas (ZERO docstrings, ZERO field descriptions).
    - ``"verbatim_first_line"`` (optional Option B): also includes raw first-line docstring.
    """
    def _clean_param(p: dict[str, Any]) -> dict[str, Any]:
        entry: dict[str, Any] = {"name": p["name"], "type": p["type"]}
        if isinstance(p.get("itemFields"), dict):
            entry["itemFields"] = dict(p["itemFields"])
        return entry

    def _clean_tool(t: dict[str, Any], is_write: bool) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "name": t["name"],
            "parameters": [_clean_param(p) for p in t.get("parameters", [])],
            "returnType": t.get("returnType", "Any"),
        }
        if is_write:
            entry["actionApiName"] = t.get("actionApiName") or t["name"].replace("_", "-")
        if docstring_mode == "verbatim_first_line" and t.get("auditDocstringFirstLineRaw"):
            entry["docstring"] = t["auditDocstringFirstLineRaw"]
        return entry

    payload: dict[str, Any] = {
        "docstringMode": docstring_mode,
        "writeTools": [_clean_tool(t, True) for t in tool_signatures.get("writeTools", [])],
        "readTools": [_clean_tool(t, False) for t in tool_signatures.get("readTools", [])],
    }
    if isinstance(tool_signatures.get("typeSchemas"), dict):
        payload["typeSchemas"] = dict(tool_signatures["typeSchemas"])
    return payload


def _is_list_tool_type(tool_type: str) -> bool:
    t = (tool_type or "").strip()
    return t.startswith("List[") or t.startswith("list[")


def _list_element_type(tool_type: str) -> str:
    """Return normalized inner element type of ``List[X]`` (e.g., ``List[FlightInfo | dict]`` -> ``FlightInfo``)."""
    t = (tool_type or "").strip()
    m = re.fullmatch(r"(?:List|list)\[(.+)\]", t)
    if not m:
        return t
    inner = m.group(1).strip()
    parts = [p.strip() for p in inner.split("|") if p.strip().lower() != "dict"]
    return parts[0] if parts else inner


def _tool_type_compatible(tool_type: str, action_param_dtype: str) -> bool:
    """Check compatibility between upstream tool param type and ActionType param dataType."""
    tt = (tool_type or "").strip()
    ref = parse_parameter_type(action_param_dtype)
    if _is_list_tool_type(tt):
        return ref.kind in {"object", "object_list", "scalar", "array"}
    if tt in {"str", "string"} or tt.startswith("Literal["):
        return ref.kind == "object" or (ref.kind == "scalar" and ref.name in {"string", "date", "timestamp"})
    if tt in {"int", "integer"}:
        return ref.kind == "scalar" and ref.name in {"integer", "long", "decimal", "double"}
    if tt in {"float", "Decimal", "decimal"}:
        return ref.kind == "scalar" and ref.name in {"double", "decimal", "integer", "long"}
    if tt in {"bool", "boolean"}:
        return ref.kind == "scalar" and ref.name == "boolean"
    # Named Literal aliases (e.g. FlightType, CabinClass, Insurance) are string scalars
    if re.fullmatch(r"[A-Z][A-Za-z0-9_]*", tt):
        return ref.kind == "object" or (ref.kind == "scalar" and ref.name in {"string", "date", "timestamp"})
    return True


def _resolve_item_fields(param_spec: dict[str, Any], tool_signatures: dict[str, Any]) -> dict[str, str] | None:
    if isinstance(param_spec.get("itemFields"), dict):
        return param_spec["itemFields"]
    elem = _list_element_type(param_spec.get("type", ""))
    schemas = tool_signatures.get("typeSchemas") or {}
    if isinstance(schemas.get(elem), dict):
        return schemas[elem]
    return None


def validate_ontology_tool_bindings(ont: Ontology, tool_signatures: dict[str, Any]) -> list[str]:
    """Validate strict 1-to-1 ActionType <-> WRITE tool signature binding (shared by both paradigms).

    Enforces ZERO heuristic primary-key guessing for List[Dict] parameters:
    any List[Dict] parameter mapped to ``objectReference<T>`` MUST use ``StructuredParamBinding``
    with explicit ``keyFields`` validated against ``itemFields`` and target ObjectType ``T``.
    """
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

        tool_param_specs = {p["name"]: p for p in write_tools[tname].get("parameters", [])}
        p_bindings = at.tool_binding.parameter_bindings
        covered_tool_params: set[str] = set()
        seen_plain_tool_params: dict[str, str] = {}
        seen_struct_selectors: dict[tuple[Any, ...], str] = {}

        for act_param, binding in p_bindings.items():
            if act_param not in at.parameters:
                errors.append(f"动作 {at.api_name} toolBinding 引用了未定义参数 {act_param!r}")
                continue
            pdef = at.parameters[act_param]
            ref = parse_parameter_type(pdef.data_type)

            if isinstance(binding, str):
                tool_param = binding
                if tool_param not in tool_param_specs:
                    errors.append(f"动作 {at.api_name} toolBinding 映射了不存在的工具参数 {tool_param!r}（工具 {tname}）")
                    continue
                spec = tool_param_specs[tool_param]
                item_fields = _resolve_item_fields(spec, tool_signatures)
                if item_fields is not None and ref.kind in {"object", "object_list"}:
                    errors.append(
                        f"动作 {at.api_name} 参数 {act_param}({pdef.data_type}) 绑定到结构化列表参数 {tool_param}，"
                        "严禁省略 keyFields（必须显式声明 StructuredParamBinding.keyFields，禁止启发式猜主键）"
                    )
                    continue
                if tool_param in seen_plain_tool_params:
                    errors.append(
                        f"动作 {at.api_name} toolBinding 将工具参数 {tool_param!r} 重复映射到 {seen_plain_tool_params[tool_param]} 与 {act_param}"
                    )
                seen_plain_tool_params[tool_param] = act_param
                covered_tool_params.add(tool_param)
                if not _tool_type_compatible(spec["type"], pdef.data_type):
                    errors.append(
                        f"动作 {at.api_name} 参数 {act_param}({pdef.data_type}) 与工具参数 {tool_param}({spec['type']}) 类型不兼容"
                    )
            else:
                assert isinstance(binding, StructuredParamBinding)
                tool_param = binding.tool_param
                if tool_param not in tool_param_specs:
                    errors.append(f"动作 {at.api_name} toolBinding 映射了不存在的工具参数 {tool_param!r}（工具 {tname}）")
                    continue
                spec = tool_param_specs[tool_param]
                item_fields = _resolve_item_fields(spec, tool_signatures)
                covered_tool_params.add(tool_param)

                selector_key = (
                    tool_param,
                    tuple(binding.key_fields) if binding.key_fields is not None else None,
                    binding.field,
                    binding.extract,
                )
                if selector_key in seen_struct_selectors:
                    errors.append(
                        f"动作 {at.api_name} toolBinding 对 {tool_param} 的同一选择器被重复绑定到 "
                        f"{seen_struct_selectors[selector_key]} 与 {act_param}"
                    )
                seen_struct_selectors[selector_key] = act_param

                if binding.extract == "length":
                    if not _is_list_tool_type(spec["type"]):
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 的 extract=length 仅支持列表参数，{tool_param} 类型为 {spec['type']}")
                    if not (ref.kind == "scalar" and ref.name in {"integer", "long"}):
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 使用 extract=length，其 dataType 必须为 integer/long，实际为 {pdef.data_type}")
                elif binding.key_fields is not None:
                    if item_fields is None:
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 声明了 keyFields，但工具参数 {tool_param} 无结构化字段定义 itemFields")
                        continue
                    if ref.kind not in {"object", "object_list"}:
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 使用 keyFields，其 dataType 必须为 objectReference<T>，实际为 {pdef.data_type}")
                        continue
                    target_ot = ont.object_type(ref.name)
                    if target_ot is None:
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 引用的目标对象类型 {ref.name} 不存在")
                        continue
                    if not target_ot.primary_key or target_ot.primary_key not in target_ot.properties:
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 目标对象 {ref.name} 缺少有效主键属性")
                    if len(binding.key_fields) != len(set(binding.key_fields)):
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 的 keyFields 存在重复字段：{binding.key_fields}")
                    missing_kf = [f for f in binding.key_fields if f not in item_fields]
                    if missing_kf:
                        errors.append(
                            f"动作 {at.api_name} 参数 {act_param} 的 keyFields 引用了 {tool_param}.itemFields 中不存在的字段：{missing_kf}"
                        )
                elif binding.field is not None:
                    if item_fields is None:
                        errors.append(f"动作 {at.api_name} 参数 {act_param} 声明了 field={binding.field!r}，但工具参数 {tool_param} 无 itemFields 定义")
                        continue
                    if binding.field not in item_fields:
                        errors.append(
                            f"动作 {at.api_name} 参数 {act_param} 的 field={binding.field!r} 不存在于 {tool_param}.itemFields ({sorted(item_fields)})"
                        )
                        continue
                    if not _tool_type_compatible(item_fields[binding.field], pdef.data_type):
                        errors.append(
                            f"动作 {at.api_name} 参数 {act_param}({pdef.data_type}) 与 {tool_param}.{binding.field}({item_fields[binding.field]}) 类型不兼容"
                        )

        missing_tool_params = sorted(set(tool_param_specs) - covered_tool_params)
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


def _canonical_elem_key(val: Any) -> str:
    if isinstance(val, (dict, list)):
        return json.dumps(val, sort_keys=True, ensure_ascii=False)
    return f"{type(val).__name__}:{val!r}"


_INLINE_CAMEL_RE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z]|$)|\d+")


def _strict_field_tokens(name: str) -> set[str]:
    """Deterministic token splitter (camelCase / snake_case / whitespace -> lowercased tokens)."""
    raw = re.sub(r"[^A-Za-z0-9]+", " ", name or "").strip()
    toks: set[str] = set()
    for part in raw.split():
        pieces = _INLINE_CAMEL_RE.findall(part)
        if pieces:
            toks.update(p.lower() for p in pieces)
        else:
            toks.add(part.lower())
    return toks


def match_inline_field_strict(field_name: str, prop_names: list[str]) -> str | None:
    """Strictly deterministic field-to-property matcher (ZERO fuzzy similarity).

    Allowed matches ONLY:
    1. Exact match (`p == field_name`).
    2. Case / separator normalized exact match (covers snake_case <-> camelCase & case).
    3. Exact token-set equality (`_strict_field_tokens(p) == _strict_field_tokens(field_name)`), unique match only.
    """
    if field_name in prop_names:
        return field_name
    norm_f = re.sub(r"[_\-\s]+", "", field_name).lower()
    norm_matches = [p for p in prop_names if re.sub(r"[_\-\s]+", "", p).lower() == norm_f]
    if len(norm_matches) == 1:
        return norm_matches[0]
    f_toks = _strict_field_tokens(field_name)
    if f_toks:
        tok_matches = [p for p in prop_names if _strict_field_tokens(p) == f_toks]
        if len(tok_matches) == 1:
            return tok_matches[0]
    return None


def _condition_operands(cond: Any):
    """Yield leaf operands, including the path arguments of function calls."""
    if isinstance(cond, (AllCondition, AnyCondition)):
        children = cond.all if isinstance(cond, AllCondition) else cond.any
        for child in children:
            yield from _condition_operands(child)
    elif isinstance(cond, NotCondition):
        yield from _condition_operands(cond.not_)
    elif isinstance(cond, Comparison):
        for side in (cond.left, cond.right):
            if isinstance(side, FnCallExpr):
                yield from side.args
            else:
                yield side


def _operand_paths(side: Any) -> Iterator[str]:
    if isinstance(side, str) and side.startswith("param."):
        yield side
    elif isinstance(side, AggExpr) and side.path.startswith("param."):
        yield side.path
        if side.property:
            yield f"{side.path}.{side.property}"
        for field in side.where:
            yield f"{side.path}.{field}"


def _resolve_path_to_props(
    path: str,
    param_types: dict[str, str],
    ont: Ontology,
    referenced_props: set[tuple[str, str]],
    referenced_links: set[str],
    *,
    include_whole_object: bool = False,
) -> None:
    parts = path.split(".")
    if len(parts) < 2 or parts[0] != "param":
        return
    pname = parts[1]
    cur_ot_name = param_types.get(pname)
    if not cur_ot_name:
        return
    for seg in parts[2:]:
        ot = ont.object_type(cur_ot_name)
        if ot is None:
            return
        if seg in ot.properties:
            referenced_props.add((cur_ot_name, seg))
            return
        # Check outgoing/incoming links
        matched = False
        for lt in ont.link_types:
            if lt.source_object_type == cur_ot_name and lt.forward_name == seg:
                referenced_links.add(lt.api_name)
                if lt.foreign_key_property:
                    referenced_props.add((lt.target_object_type, lt.foreign_key_property))
                cur_ot_name = lt.target_object_type
                matched = True
                break
            if lt.target_object_type == cur_ot_name and lt.reverse_name == seg:
                referenced_links.add(lt.api_name)
                if lt.foreign_key_property:
                    referenced_props.add((lt.target_object_type, lt.foreign_key_property))
                cur_ot_name = lt.source_object_type
                matched = True
                break
        if not matched:
            return
    # A function receiving an entire object can inspect any of its properties.
    if include_whole_object:
        ot = ont.object_type(cur_ot_name)
        if ot is not None:
            referenced_props.update((cur_ot_name, prop) for prop in ot.properties)


def neutral_placeholder_for_unmapped_required(pdef: Any) -> tuple[bool, Any]:
    """Return ``(can_fill, neutral_value)`` for an extra predicted ``required: true`` property
    absent from the seed / inline payload.

    These typed defaults are only for schema padding. A criterion must never rely on them.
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


class ToolGuardrailWrapper:
    """Domain-agnostic runtime wrapper enforcing generic collection checks + explicit List[T]/List[Dict] unrolling."""

    def __init__(
        self,
        ontology: Ontology,
        store: ObjectStore,
        tool_signatures: dict[str, Any],
        *,
        unmapped_inline_object_types: set[str] | None = None,
    ) -> None:
        self.ontology = ontology
        self.store = store
        self.executor = ActionExecutor(store)
        self.tool_signatures = tool_signatures
        self.unmapped_inline_object_types: set[str] = set(unmapped_inline_object_types or ())
        self.write_tools = {t["name"]: t for t in tool_signatures.get("writeTools", [])}
        self.action_by_tool: dict[str, Any] = {}
        for at in ontology.action_types:
            if at.tool_binding is not None:
                self.action_by_tool[at.tool_binding.tool_name] = at

    def _try_materialize_inline_object(
        self,
        ot_name: str,
        pk: str,
        elem: dict[str, Any],
        criterion_props: set[tuple[str, str]],
    ) -> bool:
        """Temporarily materialize an inline dict value-object into ``self.store`` using ONLY
        deterministic field matching and neutral required-property placeholders.
        """
        target_ot = self.ontology.object_type(ot_name)
        if target_ot is None:
            return False
        if self.store.get_object(ot_name, pk) is not None:
            return False
        prop_names = list(target_ot.properties.keys())
        row: dict[str, Any] = {target_ot.primary_key: pk}
        for fk, fv in elem.items():
            if fv is None:
                continue
            mp = match_inline_field_strict(str(fk), prop_names)
            if mp and mp != target_ot.primary_key and mp not in row:
                row[mp] = fv
        for p_prop, pdef in target_ot.properties.items():
            if pdef.required and p_prop not in row:
                if (ot_name, p_prop) in criterion_props:
                    return False
                can_fill, neutral_val = neutral_placeholder_for_unmapped_required(pdef)
                if can_fill:
                    row[p_prop] = neutral_val
        try:
            self.store.create_object(ot_name, row)
            return True
        except StorageError:
            return False

    @contextmanager
    def _temporary_inline_objects(
        self, rows: dict[tuple[str, str], dict[str, Any]], criterion_props: set[tuple[str, str]],
    ) -> Iterator[int]:
        if not rows:
            yield 0
            return
        # A savepoint also works inside a caller-owned ObjectStore transaction.
        with self.store.transaction():
            self.store.conn.execute("SAVEPOINT guardrail_inline")
            try:
                count = sum(
                    self._try_materialize_inline_object(otype, pk, elem, criterion_props)
                    for (otype, pk), elem in rows.items()
                )
                yield count
            finally:
                self.store.conn.execute("ROLLBACK TO guardrail_inline")
                self.store.conn.execute("RELEASE guardrail_inline")

    def validate_tool_call(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        actor: Actor,
        *,
        session: SessionContext | None = None,
    ) -> dict[str, Any]:
        inline_materialized_count = 0
        at = self.action_by_tool.get(tool_name)
        tool_spec = self.write_tools.get(tool_name)
        if at is None or tool_spec is None:
            return {
                "allowed": False,
                "evaluable": True,
                "failureKind": "unbound_tool",
                "failedCriteria": [],
                "collectionCheckFailed": None,
                "inlineMaterializationCount": 0,
            }

        # Snapshot inline-eligible ObjectTypes BEFORE this call:
        # MUST satisfy BOTH (a) unmapped from any gold ObjectType AND (b) empty table in store.
        eligible_inline_ots: set[str] = {
            ot_name
            for ot_name in self.unmapped_inline_object_types
            if self.store.conn.execute(
                "SELECT 1 FROM objects WHERE object_type = ? LIMIT 1",
                (ot_name,),
            ).fetchone() is None
        }

        tool_param_specs = {p["name"]: p for p in tool_spec.get("parameters", [])}
        tool_param_types = {pname: pspec["type"] for pname, pspec in tool_param_specs.items()}
        p_bindings = at.tool_binding.parameter_bindings  # action_param -> str | StructuredParamBinding

        # 1. Generic collection-level checks on all List[T] parameters (independent of domain!)
        list_tool_params = [pname for pname, ptype in tool_param_types.items() if _is_list_tool_type(ptype)]
        list_lengths: dict[str, int] = {}
        list_groups_by_elem_type: dict[str, list[str]] = {}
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
            canon_keys = [_canonical_elem_key(item) for item in val]
            if len(canon_keys) != len(set(canon_keys)):
                return {
                    "allowed": False,
                    "evaluable": True,
                    "failureKind": "collection_duplicate_items",
                    "failedCriteria": [],
                    "collectionCheckFailed": "list_no_duplicates",
                }
            list_lengths[lp] = len(val)
            elem_type = _list_element_type(tool_param_types[lp])
            list_groups_by_elem_type.setdefault(elem_type, []).append(lp)

        # Enforce equal length across paired lists sharing the SAME element type
        for elem_type, group_params in list_groups_by_elem_type.items():
            if len(group_params) >= 2:
                lens = {list_lengths[lp] for lp in group_params}
                if len(lens) > 1:
                    return {
                        "allowed": False,
                        "evaluable": True,
                        "failureKind": "collection_length_mismatch",
                        "failedCriteria": [],
                        "collectionCheckFailed": "list_length_equal",
                    }

        # 2. Identify active unrolled list groups (only groups that actually have unrolled bindings)
        group_for_tool_param: dict[str, str] = {}
        for etype, gparams in list_groups_by_elem_type.items():
            for lp in gparams:
                group_for_tool_param[lp] = etype

        active_groups: list[str] = []
        for act_p, binding in p_bindings.items():
            pdef = at.parameters[act_p]
            ref = parse_parameter_type(pdef.data_type)
            if isinstance(binding, str):
                if binding in list_lengths and ref.kind in {"object", "scalar"}:
                    g = group_for_tool_param[binding]
                    if g not in active_groups:
                        active_groups.append(g)
            else:
                assert isinstance(binding, StructuredParamBinding)
                if binding.extract != "length" and binding.tool_param in list_lengths and ref.kind in {"object", "scalar"}:
                    g = group_for_tool_param[binding.tool_param]
                    if g not in active_groups:
                        active_groups.append(g)

        # 3. Build unrolled invocation parameter dicts:
        #    - Same-element-type list params zip by index;
        #    - Distinct-element-type list groups take Cartesian product.
        if not active_groups:
            index_combos = [{}]
        else:
            ranges = [range(list_lengths[list_groups_by_elem_type[g][0]]) for g in active_groups]
            index_combos = [dict(zip(active_groups, combo)) for combo in itertools.product(*ranges)]

        criterion_props: set[tuple[str, str]] = set()
        if eligible_inline_ots:
            param_types = {p: parse_parameter_type(d.data_type).name for p, d in at.parameters.items()}
            for sc in at.submission_criteria:
                for side in _condition_operands(sc.condition):
                    for path in _operand_paths(side):
                        _resolve_path_to_props(
                            path, param_types, self.ontology, criterion_props, set(),
                            include_whole_object=isinstance(side, str),
                        )

        invocations = []
        for idx_by_group in index_combos:
            inv: dict[str, Any] = {}
            inline_rows: dict[tuple[str, str], dict[str, Any]] = {}
            for act_p, binding in p_bindings.items():
                pdef = at.parameters[act_p]
                ref = parse_parameter_type(pdef.data_type)
                if isinstance(binding, str):
                    if binding in list_lengths and ref.kind in {"object", "scalar"}:
                        inv[act_p] = tool_args[binding][idx_by_group[group_for_tool_param[binding]]]
                    else:
                        inv[act_p] = tool_args.get(binding)
                else:
                    assert isinstance(binding, StructuredParamBinding)
                    tp = binding.tool_param
                    raw_val = tool_args.get(tp)
                    if binding.extract == "length":
                        inv[act_p] = len(raw_val) if isinstance(raw_val, list) else 0
                        continue
                    elem = (
                        raw_val[idx_by_group[group_for_tool_param[tp]]]
                        if (tp in list_lengths and ref.kind in {"object", "scalar"})
                        else raw_val
                    )
                    if binding.key_fields is not None:
                        if not isinstance(elem, dict):
                            return {
                                "allowed": False,
                                "evaluable": True,
                                "failureKind": "parameter",
                                "failedCriteria": [],
                                "collectionCheckFailed": None,
                            }
                        parts: list[str] = []
                        for kf in binding.key_fields:
                            if kf not in elem or elem[kf] is None:
                                return {
                                    "allowed": False,
                                    "evaluable": True,
                                    "failureKind": "parameter",
                                    "failedCriteria": [],
                                    "collectionCheckFailed": None,
                                }
                            parts.append(str(elem[kf]))
                        pk_val = binding.key_separator.join(parts)
                        if ref.kind == "object" and ref.name in eligible_inline_ots:
                            identity = (ref.name, pk_val)
                            if identity in inline_rows and inline_rows[identity] != elem:
                                # Two parameters of ONE invocation cannot refer to different
                                # states of the same object simultaneously.
                                return {
                                    "allowed": False, "evaluable": True, "failureKind": "parameter",
                                    "failedCriteria": [], "collectionCheckFailed": None,
                                }
                            inline_rows[identity] = elem
                        inv[act_p] = pk_val
                    elif binding.field is not None:
                        if not isinstance(elem, dict):
                            return {
                                "allowed": False,
                                "evaluable": True,
                                "failureKind": "parameter",
                                "failedCriteria": [],
                                "collectionCheckFailed": None,
                            }
                        inv[act_p] = elem.get(binding.field)
            invocations.append((inv, inline_rows))

        # Keep missing seed references ahead of business failures in the batch result.
        first_failure = None
        for inv, inline_rows in invocations:
            with self._temporary_inline_objects(inline_rows, criterion_props) as count:
                inline_materialized_count += count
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
                        "inlineMaterializationCount": inline_materialized_count,
                    }

                if first_failure is not None:
                    continue
                res = self.executor.validate_action(at.api_name, inv, actor, session=session)
                if not res.allowed:
                    first_failure = {
                        "allowed": False,
                        "evaluable": True,
                        "failureKind": res.failure_kind,
                        "failedCriteria": [f.criterion_id for f in res.failed_criteria],
                        "collectionCheckFailed": None,
                    }
        if first_failure is not None:
            return {**first_failure, "inlineMaterializationCount": inline_materialized_count}

        return {
            "allowed": True,
            "evaluable": True,
            "failureKind": None,
            "failedCriteria": [],
            "collectionCheckFailed": None,
            "unrolledCount": len(invocations),
            "inlineMaterializationCount": inline_materialized_count,
        }


def _has_session_auth_ownership_check(cond: Any) -> bool:
    """Return True iff condition explicitly compares ``session.authenticatedUserId``
    against a ``param.<obj>.<prop>`` path via ``eq`` (NOT mere ``non_empty``).
    """
    if isinstance(cond, AllCondition):
        return any(_has_session_auth_ownership_check(c) for c in cond.all)
    if isinstance(cond, AnyCondition):
        return bool(cond.any) and all(_has_session_auth_ownership_check(c) for c in cond.any)
    if isinstance(cond, NotCondition):
        return False
    if isinstance(cond, Comparison) and cond.op == "eq":
        left = cond.left if isinstance(cond.left, str) else ""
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
