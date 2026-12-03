"""Phase 0 — Verb-First (Action-Driven) Executable Ontology Induction & Paradigm Comparator.

Unlike traditional noun-first or CQ-first pipelines that start by cataloging every static entity
and attribute in a document, Verb-First induction anchors on state-transition verbs (Actions):

  Stage 01-verbs   : Extract state-mutating verb frames (parameters, formal/unformalized
                     preconditions, state effects, roles) + minimal read-only query anchors.
  Stage 02-induce  : Backward-induce the minimal sufficient Semantic layer (ObjectTypes,
                     Properties, LinkTypes) and Dynamic layer (Markings, Roles) strictly
                     traceable to V1 verb frames or read anchors.
  Stage 03-compile : Compile V1 + V2 into the canonical Palantir Ontology IR, backfill exact
                     verbatim evidence from SourceDocument, audit verb/guardrail coverage &
                     schema compactness, and run bounded monotonic repair if needed.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from .builder import (
    CARDINALITIES,
    POLICY,
    _REDUNDANT_OBJECT_PREFIX,
    SourceDocument,
    _build_evidence_report,
    _normalize_case,
    _nonempty_str,
    _req,
    _save_json,
    accept_monotonic_repair,
    build_compact_repair_context,
    check_evidence_ids,
    decode_json_response,
    evaluate_against_gold,
    merge_monotonic_repair_patch,
    resolve_evidence_items,
    run_build,
    split_segments,
)
from .llm import redact_secrets
from .ownership_calibration import (
    SHARED_GLOBAL_POLICY_GUIDANCE,
    calibrate_action_guardrails,
    validate_global_policies,
)
from .phase0_eval import (
    SHARED_DSL_GUIDANCE,
    _extract_run_count_pair,
    build_frozen_schema_mapping,
    build_tool_schema_grounding_hint,
    evaluate_39_constraints_and_honesty,
    evaluate_mapped_read_queries,
    evaluate_paradigm_verdict,
    evaluate_stopping_rule,
    summarize_honest_abstention_f1,
    summarize_metric,
    summarize_pooled_metric,
)
from .tool_guardrail import (
    SHARED_TOOL_BINDING_GUIDANCE,
    ToolGuardrailWrapper,
    _operand_paths,
    _condition_operands,
    _resolve_path_to_props,
    build_tool_signatures_prompt_payload,
    match_inline_field_strict,
    validate_ontology_tool_bindings,
)
from .runtime import ActionExecutor, Actor, ObjectStore, OntologyQuery, SessionContext, StorageError
from .schema import (
    CAMEL,
    KEBAB,
    LEGAL_CARDINALITIES,
    PASCAL,
    SCALARS,
    SHARED_ENUM_SCHEMA_GUIDANCE,
    UPPER,
    ActionTypeDef,
    AggExpr,
    CreateLinkRule,
    CreateObjectRule,
    CreateOrModifyObjectRule,
    DeleteLinkRule,
    DeleteObjectRule,
    StructuredParamBinding,
    SubmissionCriterion,
    UnformalizedCriterion,
    TypeSyntaxError,
    parse_property_type,
    parse_parameter_type,
    resolve_path,
    OntologyIndex,
    pseudo_predicate_errors,
    ModifyObjectRule,
    Ontology,
    OntologyValidationError,
    dump_ontology,
    ontology_from_data,
    ontology_to_data,
)

# ---------------------------------------------------------------------------
# Stage prompts for Verb-First (Action-Driven) Induction
# ---------------------------------------------------------------------------
VERB_STAGE_INSTRUCTIONS: dict[str, str] = {
    "01-verbs": """[STAGE:01-verbs]
采用“动作为锚（Action-Anchored / Verb-First）”范式，从业务 SOP 文档中提取全部**状态跃迁动词框架（Verb Frames）**与最小只读查询锚点。
输出严格 JSON：
{
  "verbFrames": [
    {
      "actionApiName": "kebab-case 动作标识（如 close-work-order）",
      "displayName": "简短动作名称",
      "triggerPhrases": ["原文触发动词或名词化状态跃迁词"],
      "actorRoles": ["kebab-case 角色标识"],
      "targetObjects": ["PascalCase 目标对象名"],
      "parameters": [
        {"name": "camelCase 参数名", "dataType": "标量或 objectReference<PascalCase>", "description": "简短说明"}
      ],
      "formalPreconditions": [
        {"criterionId": "camelCase", "summary": "可用确定性 DSL 校验的前置条件", "referencedPaths": ["param.workOrder.status"], "evidenceIds": ["S1"]}
      ],
      "unformalizedPreconditions": [
        {"text": "原文规则", "reason": "为何超出声明式 DSL 表达力（如跨属性减法、意图完备性检查）", "evidenceIds": ["S1"]}
      ],
      "stateEffects": [
        {"op": "create_object|modify_object|delete_object|create_link|delete_link", "target": "PascalCase 或 param.xxx", "writes": ["status"], "evidenceIds": ["S1"]}
      ],
      "evidenceIds": ["S1"]
    }
  ],
  "readOnlyAnchors": [
    {
      "anchorId": "RQ01",
      "query": "仅读不写的静态查询或拓扑导航需求（如有）",
      "requiredObjects": ["PascalCase"],
      "requiredProperties": ["Object.prop"],
      "evidenceIds": ["S1"]
    }
  ],
  "excluded": [
    {"id": "EX1", "item": "不修改业务对象状态的流程或转接（如人工升级/对话规范）", "reason": "无对象状态修改", "evidenceIds": ["S1"]}
  ],
  "unresolved": [
    {"id": "U1", "item": "文档中的歧义或缺失", "reason": "原因", "evidenceIds": ["S1"]}
  ],
  "globalPolicies": []
}
规则：
1. 必须覆盖文档中每一个会修改系统状态的动作（包括隐式/名词化表达）；纯只读查询放入 readOnlyAnchors，无状态修改的流程放入 excluded，不要放入 verbFrames。若某个参数代表业务实体的主键/标识且 SOP 对该实体或其关联实体存在状态、资格、前置核验或关系约束，参数名应为对象语义名（如 workOrder）且 dataType 声明为 objectReference<WorkOrder>（不要声明为标量 workOrderId: string）；即使工具入参中同时带有调用方透传的布尔/枚举状态标志，formalPreconditions 的 referencedPaths 也必须锚定在权威对象属性或关联路径（如 param.workOrder.status、param.site.activeBlockers）而非仅依赖表面标量标志。
2. 所有 evidenceIds 必须引用输入段落中的真实段落 ID。
3. 按步骤局部性提取前置条件，禁止把下游分流挂到上游登记动作。多用途动作须标出禁令的分支作用域；跨前后状态对比无法单步表达，或多分支析取（OR）中任一分支超出单步无算术 AST 表达力时，必须整条归入 unformalizedPreconditions（勿拆半放入 formalPreconditions）。

""" + SHARED_DSL_GUIDANCE + "\n\n" + SHARED_GLOBAL_POLICY_GUIDANCE,

    "02-induce": """[STAGE:02-induce]
严格依据 Stage 01 抽出的 verbFrames 与 readOnlyAnchors，**反向诱导**最小充分的 Semantic 层与 Dynamic 治理层。
禁止臆造从未被任何动词框架或只读锚点引用的“僵尸字段”！输出严格 JSON：
{
  "objectTypes": [
    {
      "apiName": "PascalCase",
      "displayName": "对象名称",
      "primaryKey": "camelCase",
      "titleProperty": "camelCase",
      "properties": [
        {
          "apiName": "camelCase",
          "displayName": "属性名称",
          "dataType": "string|integer|long|double|decimal|boolean|date|timestamp|array<T>",
          "required": true,
          "inducedBy": ["动作 apiName 或只读锚点 anchorId，例如 close-work-order"],
          "markingIds": ["可选 UPPER_SNAKE"],
          "evidenceIds": ["S1"]
        }
      ],
      "evidenceIds": ["S1"]
    }
  ],
  "linkTypes": [
    {
      "apiName": "camelCase",
      "displayName": "关系名称",
      "sourceObjectType": "PascalCase（ONE_TO_MANY 时为一端）",
      "targetObjectType": "PascalCase（ONE_TO_MANY 时为多端）",
      "cardinality": "ONE_TO_ONE|ONE_TO_MANY|MANY_TO_MANY",
      "forwardName": "camelCase",
      "reverseName": "camelCase",
      "foreignKeyProperty": "可选 camelCase（位于 targetObjectType）",
      "inducedBy": ["动作 apiName 或只读锚点 anchorId"],
      "evidenceIds": ["S1"]
    }
  ],
  "markings": [
    {"markingId": "UPPER_SNAKE", "displayName": "标签名称", "category": "privacy|finance|security", "description": "简短说明"}
  ],
  "roles": [
    {"roleId": "kebab-case", "displayName": "角色名称", "markings": ["UPPER_SNAKE"], "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"], "evidenceIds": ["S1"]}
  ]
}
规则：
1. 每条 property 和 linkType 的 inducedBy 必须非空，且只引用 verbFrames 中的 actionApiName 或 readOnlyAnchors 中的 anchorId。
2. 禁止同义实体分裂（不要把同一实体拆成两个重复 ObjectType），也不要把无动作引用的嵌套明细强行拆成多余对象；每个对象类型须显式给出主键。

""" + SHARED_ENUM_SCHEMA_GUIDANCE,

    "03-compile": """[STAGE:03-compile]
将已校验通过的 verbFrames（动作框架）与 inducedSchema（反向诱导的最小对象与治理层）编译为标准 Palantir 三层可执行本体 JSON（Foundry camelCase 风格）。
根节点必须包含 apiName(kebab-case)、displayName、objectTypes、interfaceTypes、linkTypes、actionTypes、markings、roles。

关键格式约束与标准示例（必须严格遵守，禁止套用额外包装字段）：
1. linkTypes：ONE_TO_MANY 时 sourceObjectType 是“一”的一端、targetObjectType 是“多”的一端，外键 foreignKeyProperty 位于 targetObjectType；MANY_TO_MANY 禁止设置 foreignKeyProperty。
2. submissionCriteria[].condition：直接写条件对象，禁止包在 {"cmp": ...} 中！路径必须以 param.<参数名> / user.id / user.roles / session.authenticatedUserId / session.userConfirmed / now() 开头；常量必须写成 {"const": 值}！
   - 比较示例：{"left": "param.workOrder.status", "op": "eq", "right": {"const": "APPROVED"}}
   - 会话时序示例：{"left": "session.authenticatedUserId", "op": "eq", "right": "param.workOrder.requesterId"}、{"left": "session.userConfirmed", "op": "eq", "right": {"const": true}}
   - 否定示例：{"not": {"left": "param.server.runStatus", "op": "eq", "right": {"const": "故障停机"}}}
   - 组合示例：{"any": [{"left": "param.funding.kind", "op": "neq", "right": {"const": "voucher"}}, {"left": "param.funding.balance", "op": "gte", "right": "param.workOrder.totalCost"}]}
   - 判空示例：{"left": "param.reason", "op": "non_empty"}
   - 关联聚合示例（AggExpr，原生支持沿多端关系过滤计数）：{"left": {"agg": "count", "path": "param.workOrder.tasks", "where": {"status": "RUNNING"}}, "op": "eq", "right": {"const": 0}}
   - 禁止使用 $now、$currentUser 或省略 param. 前缀。
3. rules 中的 target 和 propertyMappings 值也必须使用 "param.<参数名>"、"user.id"、"now()" 或 {"const": 值}：
   - 创建示例：{"type": "create_object", "objectType": "BorrowOrder", "propertyMappings": {"borrowOrderId": "param.borrowOrderId", "applicantId": "param.applicant", "status": {"const": "待审批"}, "createdAt": "now()"}}
   - 修改示例：{"type": "modify_object", "target": "param.borrowOrder", "propertyMappings": {"status": {"const": "已批准"}}}
4. 字段清单（注意 properties 与 parameters 必须是 JSON 对象字典，不是数组！）：
- objectTypes: [{apiName(PascalCase), displayName, primaryKey, titleProperty, properties:{camelCase:{displayName,dataType,required,constraints,markingIds,evidenceIds}}, implementsInterfaces, markingIds, evidenceIds}]
- interfaceTypes: [{apiName(PascalCase), displayName, properties, evidenceIds}]
- linkTypes: [{apiName(camelCase), displayName, sourceObjectType, targetObjectType, cardinality, forwardName, reverseName, foreignKeyProperty, evidenceIds}]
- actionTypes: [{apiName(kebab-case), displayName, toolBinding(可选，tool_schema模式必填):{toolName,parameterBindings}, parameters:{paramId:{displayName,dataType(支持 objectReference<T>),required,default,allowedValues}}, submissionCriteria:[{criterionId,condition,failureMessage,evidenceIds}], unformalizedCriteria:[{text,reason,evidenceIds}], rules, evidenceIds}]
- markings: [{markingId(UPPER_SNAKE), displayName, category, description}]
- roles: [{roleId(kebab-case), displayName, markings, viewableObjectTypes, applicableActionTypes, evidenceIds}]
5. 独立模式下每个 actionType 必须至少包含 1 条非空 rules（`tool_schema` 绑定外部工具的护栏模式下 `rules` 可写 `[]`，或对 `create_object` 的服务端生成主键映射 `"auto()"`）；只读查询或无对象修改的动作不要建为 actionType；若在 condition 或 rules.target 中引用 param.<x>.<prop>，对应参数 dataType 必须声明为 objectReference<T>（禁止声明为标量 string）；modify_object 的 propertyMappings 必须与目标属性类型严格一致（array<T> 属性只能接收 array<T> 参数，不能接收标量 string；无需覆盖数组属性时仅映射标量属性如 status）。
6. 在步骤局部性与分支作用域内编译每个 verbFrame 及其 formalPreconditions，unformalizedPreconditions 诚实写入 actionTypes[].unformalizedCriteria；禁止凭空新增 inducedSchema 中未声明的冗余对象或属性。
7. 只编译调用当下的准入条件，禁止将下游核查前移。多用途动作以 any 表达“未触发该分支或满足分支条件”；跨前后状态对比无法单步表达时写入 unformalizedCriteria。严禁对多端集合导航直接继续点取属性（如 `param.workOrder.tasks.status` 非法，集合存在/过滤检查必须用 `{"agg": "count", "path": "param.workOrder.tasks", "where": {"status": ...}}`）；若某条 V1 formalPrecondition 依赖的对象属性未在 inducedSchema 中声明且无法用 AggExpr 等价表达，先将其暂放入 unformalizedCriteria 确保 IR 合法通过校验（交由后续 04-repair 按需单调补齐属性），严禁硬写未声明属性或非法集合点号路径。

""" + SHARED_DSL_GUIDANCE + "\n\n" + SHARED_ENUM_SCHEMA_GUIDANCE,

    "04-repair": """[STAGE:04-repair]
仅修补 issues 中列出的动词覆盖或结构缺陷，输出**局部补丁 JSON**（只包含需要新增或修改的元素，未受影响的对象类型、关系、动作、角色与 Marking 严禁删除或改写，无需重复输出）。
输出格式（可仅包含有变动的顶层键）：
{
  "removeObjectTypes": [仅放 issues 明确点名为冗余对象类型的 apiName],
  "objectTypes": [仅放新增或修改后的完整 ObjectType 对象],
  "interfaceTypes": [可选],
  "linkTypes": [可选],
  "actionTypes": [仅放新增或修改后的完整 ActionType 对象],
  "markings": [可选],
  "roles": [可选]
}
注意：
- 证据字段只写 evidenceIds 列表，勿手抄引句；保持与 schemaSummary 中既有类型和属性名严格一致。
- 若修补某条 submissionCriterion 需要在某个既有 ObjectType 上补充缺失的状态属性，允许在补丁 objectTypes 中输出该 ObjectType（完整保留其 schemaSummary 中全部既有属性不删改，仅单调新增所需属性）。

""" + SHARED_DSL_GUIDANCE + "\n\n" + SHARED_ENUM_SCHEMA_GUIDANCE,
}

# This stage takes a single action as context, outside the full-build case prompt.
_CRITERION_PATCH_INSTRUCTIONS = """[STAGE:05-counterexample-patch]
仅针对 failedCriterionIds 中的一个 (actionApiName, criterionId)，依据对应 SOP 段落及合法反例给出最小修补。
输出 JSON 对象，必填 actionApiName、criterionId、operation、patchRationale。按以下操作填写其余字段：
- replaceCondition：仅增加 condition，修正或收窄禁令的分支作用域，保持 criterionId。
- demote：跨前后状态差值或多分支对比超出单步 AST 表达力，移入 unformalizedCriteria。
- removeDownstream：仅用于下游核查被错误前移的情形，在 patchRationale 中引用原文段号并解释正确步骤。
原 evidenceIds 由程序保留。禁止修改其他准入条件、动作、参数绑定、对象类型或关系类型。"""


def build_verb_prompt(stage: str, case: dict[str, Any], **context: Any) -> str:
    if stage not in VERB_STAGE_INSTRUCTIONS:
        raise ValueError(f"未知 Verb-First 阶段 {stage!r}")
    instruction = VERB_STAGE_INSTRUCTIONS[stage]
    if context.get("toolSignatures") is not None:
        instruction = instruction + "\n\n" + SHARED_TOOL_BINDING_GUIDANCE
    payload = {"case": case, **context}
    return (
        POLICY
        + "\n\n"
        + instruction
        + "\n\n[DATA]\n"
        + json.dumps(payload, ensure_ascii=False)
    )


def _criterion_evidence(criterion: SubmissionCriterion, doc: SourceDocument) -> list[dict[str, Any]]:
    """Resolve each original citation without dropping its source CQ attribution."""
    evidence = [
        item.model_dump(mode="json", by_alias=True)
        for citation in criterion.evidence_items
        for item in resolve_evidence_items(citation.evidence_ids, doc, citation.source_cq_id)
    ]
    _req(bool(evidence), f"{criterion.criterion_id} has no source paragraph IDs")
    return evidence


def _criterion_patch_data(
    ont: Ontology, patch: dict[str, Any], doc: SourceDocument,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Splice exactly one typed criterion edit into an independent IR serialization."""
    fields = {"actionApiName", "criterionId", "operation", "patchRationale"}
    _req(isinstance(patch, dict), "Expected a criterion patch object")
    operation = patch.get("operation")
    if operation == "replaceCondition":
        fields.add("condition")
    _req(set(patch) == fields, f"Expected patch fields {sorted(fields)}")
    _req(_nonempty_str(patch["patchRationale"]), "Missing patchRationale")
    action = ont.action_type(patch["actionApiName"])
    _req(action is not None, "Unknown target action")
    index = next((i for i, c in enumerate(action.submission_criteria)
                  if c.criterion_id == patch["criterionId"]), None)
    _req(index is not None, "Unknown target criterion")
    criterion = action.submission_criteria[index]
    evidence = _criterion_evidence(criterion, doc)
    data = ontology_to_data(ont)
    target = next(a for a in data["actionTypes"] if a["apiName"] == action.api_name)
    criteria = target["submissionCriteria"]
    old = criteria[index]
    new = None
    destination = None
    if operation == "replaceCondition":
        replacement = SubmissionCriterion.model_validate({
            **old, "condition": patch["condition"], "evidenceItems": evidence,
        })
        _req(replacement.condition.model_dump_json() != criterion.condition.model_dump_json(),
             "The patch did not change the condition")
        new = replacement.model_dump(mode="json", by_alias=True, exclude_none=True)
        criteria[index] = new
        destination = "submissionCriteria"
    elif operation == "demote":
        entry = UnformalizedCriterion(
            text="\n\n".join(item["quote"] for item in evidence),
            reason=patch["patchRationale"], evidence_items=evidence, decision_type=criterion.decision_type,
        )
        new = entry.model_dump(mode="json", by_alias=True, exclude_none=True)
        target["unformalizedCriteria"].append(new)
        del criteria[index]
        destination = "unformalizedCriteria"
    elif operation == "removeDownstream":
        cited = set(re.findall(r"(?<![A-Za-z0-9_])S\d+(?![A-Za-z0-9_])", patch["patchRationale"]))
        _req(any(item["evidenceIds"][0] in cited for item in evidence),
             "Removal rationale must cite a source paragraph of this criterion")
        del criteria[index]
    else:
        raise ValueError(f"Unknown criterion patch operation {operation!r}")
    return data, {"actionApiName": action.api_name, "criterionId": criterion.criterion_id,
                  "from": "submissionCriteria", "to": destination, "before": old, "after": new}


def _checked_patch_data(data: dict[str, Any]) -> Ontology:
    ont = ontology_from_data(data, check=True)
    errors = pseudo_predicate_errors(ont)
    if errors:
        raise OntologyValidationError(errors)
    return ont


def apply_single_action_criterion_patch(ont: Ontology, patch: dict[str, Any], doc: SourceDocument) -> Ontology:
    """Apply one replaceCondition, demote or removeDownstream edit to a detached, validated IR."""
    data, _ = _criterion_patch_data(ont, patch, doc)
    return _checked_patch_data(data)


def _replay_criterion_calls(
    ont: Ontology, calls: list[dict[str, Any]], store: ObjectStore, signatures: dict[str, Any] | None,
) -> list[bool]:
    """Validate calls against this ontology and an isolated snapshot of the supplied rows."""
    with closing(ObjectStore(ont)) as replay:
        _req(not store.conn.in_transaction, "Commit the replay snapshot before validating calls")
        store.conn.backup(replay.conn)
        replay.functions.update(store.functions)
        executor = ActionExecutor(replay)
        wrapper = ToolGuardrailWrapper(ont, replay, signatures) if signatures is not None else None
        decisions = []
        for call in calls:
            actor = Actor(**call["actor"])
            session = SessionContext.from_dict(call.get("session"))
            if "toolName" in call:
                _req(wrapper is not None, "Tool calls require tool_signatures")
                result = wrapper.validate_tool_call(call["toolName"], call["toolArgs"], actor, session=session)
                _req(result["evaluable"] and result["failureKind"] != "unbound_tool", "Unevaluable tool call")
                decisions.append(result["allowed"])
            else:
                _req(ont.action_type(call["action"]) is not None, "Unknown replay action")
                result = executor.validate_action(call["action"], call["parameters"], actor, session=session)
                decisions.append(result.allowed)
        return decisions


def accept_counterexample_criterion_patch(
    ont: Ontology, patch: dict[str, Any], doc: SourceDocument, *,
    action_api_name: str, target_criterion_ids: list[str],
    candidate: Ontology | None = None, tool_signatures: dict[str, Any] | None = None,
    positive_tool_calls: list[dict[str, Any]] | None = None,
    negative_tool_calls: list[dict[str, Any]] | None = None, store: ObjectStore | None = None,
    validate_call: Callable[[Ontology, dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Check a proposed edit against caller-owned targets and return an audit and accepted IR.

    An independently supplied candidate must match the entire permitted edit byte for byte.
    Replay records use toolName/toolArgs or action/parameters, actor and optional session.
    A validate_call callback can instead supply a per-trace snapshot and must return a bool.
    Only an accepted result contains an ontology. Hashes cover the standard dump_ontology bytes.
    """
    report: dict[str, Any] = {
        "accepted": False, "beforeSha256": hashlib.sha256(dump_ontology(ont).encode()).hexdigest(),
        "afterSha256": None, "blastRadiusPassed": False, "regression": {"status": "skipped"},
    }
    try:
        _req(isinstance(patch, dict) and patch.get("actionApiName") == action_api_name
             and patch.get("criterionId") in target_criterion_ids, "Patch target is outside the requested scope")
        expected, diff = _criterion_patch_data(ont, patch, doc)
        proposed = _checked_patch_data(expected if candidate is None else ontology_to_data(candidate))
        serialized = dump_ontology(proposed)
        report.update(afterSha256=hashlib.sha256(serialized.encode()).hexdigest(),
                      criterionDiff=diff, patchRationale=patch["patchRationale"], operation=patch["operation"])
        # Expected starts from the original ordered IR, with only the named slot spliced.
        _req(serialized == json.dumps(expected, ensure_ascii=False, indent=2) + "\n",
             "Candidate differs outside the permitted criterion edit")
        report["blastRadiusPassed"] = True
        if tool_signatures is not None:
            errors = validate_ontology_tool_bindings(proposed, tool_signatures)
            _req(not errors, "\n".join(errors))
        positives, negatives = positive_tool_calls or [], negative_tool_calls or []
        if positives or negatives:
            gate = report["regression"] = {
                "status": "failed", "positiveCount": len(positives), "negativeCount": len(negatives),
            }
            calls = positives + negatives
            if validate_call is None:
                _req(store is not None, "Regression calls require an ObjectStore or validate_call")
                decisions = _replay_criterion_calls(proposed, calls, store, tool_signatures)
            else:
                decisions = [validate_call(proposed, call) for call in calls]
                _req(all(type(value) is bool for value in decisions), "validate_call must return a boolean")
            gate.update(falseBlocks=decisions[:len(positives)].count(False),
                        newlyLeakedViolations=decisions[len(positives):].count(True))
            _req(not gate["falseBlocks"] and not gate["newlyLeakedViolations"], "Regression gate failed")
            gate["status"] = "passed"
    except (ValueError, KeyError, TypeError) as exc:
        return {**report, "error": str(exc)}
    return {**report, "accepted": True, "ontology": proposed}


def run_counterexample_local_repair(
    ont: Ontology, doc: SourceDocument, *, action_api_name: str, target_criterion_ids: list[str],
    counterexamples: list[dict[str, Any]] | None = None, explicit_patch: dict[str, Any] | None = None,
    complete: Callable[[str], tuple[str, dict[str, Any]]] | None = None, max_attempts: int = 2,
    tool_signatures: dict[str, Any] | None = None, positive_tool_calls: list[dict[str, Any]] | None = None,
    negative_tool_calls: list[dict[str, Any]] | None = None, store: ObjectStore | None = None,
    validate_call: Callable[[Ontology, dict[str, Any]], bool] | None = None, output_dir: Path | None = None,
) -> dict[str, Any]:
    """Try an explicit patch once, or request at most two single-node proposals from complete.

    The model sees just the target action, failed IDs, their SOP excerpts, counterexamples
    and the bound tool signature. Each proposal is applied to the original ontology.
    Return the final acceptance result plus attempts. Persist the audit and only an accepted IR.
    """
    _req((complete is None) != (explicit_patch is None), "Supply exactly one of complete or explicit_patch")
    _req(1 <= max_attempts <= 2, "max_attempts must be 1 or 2")
    action = ont.action_type(action_api_name)
    _req(action is not None, "Unknown target action")
    criteria = {c.criterion_id: c for c in action.submission_criteria}
    _req(bool(target_criterion_ids) and set(target_criterion_ids) <= criteria.keys(), "Unknown or empty target IDs")
    if complete is not None:
        examples = counterexamples or positive_tool_calls
        _req(bool(examples), "Model repair requires at least one false-block counterexample")
        segments = {sid: item["quote"] for cid in target_criterion_ids
                    for item in _criterion_evidence(criteria[cid], doc) for sid in item["evidenceIds"]}
        payload = {"actionType": action.model_dump(mode="json", by_alias=True, exclude_none=True),
                   "failedCriterionIds": target_criterion_ids, "sourceSegments": segments, "counterexamples": examples}
        if tool_signatures is not None:
            signatures = build_tool_signatures_prompt_payload(tool_signatures)["writeTools"]
            payload["toolSignatures"] = [s for s in signatures if action.tool_binding and
                                         s["name"] == action.tool_binding.tool_name]
        prompt = POLICY + "\n\n" + _CRITERION_PATCH_INSTRUCTIONS + "\n\n[DATA]\n" + json.dumps(payload, ensure_ascii=False)

    attempts = []
    for _ in range(1 if complete is None else max_attempts):
        patch = explicit_patch
        if complete is not None:
            raw, _meta = complete(prompt)
            try:
                patch = decode_json_response(raw)
            except ValueError as exc:
                attempts.append({"accepted": False, "error": str(exc)})
                continue
        result = accept_counterexample_criterion_patch(
            ont, patch, doc, action_api_name=action_api_name, target_criterion_ids=target_criterion_ids,
            tool_signatures=tool_signatures, positive_tool_calls=positive_tool_calls,
            negative_tool_calls=negative_tool_calls, store=store, validate_call=validate_call,
        )
        attempts.append({k: v for k, v in result.items() if k != "ontology"})
        if result["accepted"]:
            break
    audit = {**attempts[-1], "attempts": attempts}
    if output_dir is not None:
        out = Path(output_dir)
        if audit["accepted"]:
            _save_json(out / "patched_ontology.json", ontology_to_data(result["ontology"]))
        else:
            (out / "patched_ontology.json").unlink(missing_ok=True)
        _save_json(out / "patch_audit_report.json", audit)
    return {**audit, "ontology": result["ontology"]} if audit["accepted"] else audit


# ---------------------------------------------------------------------------
# Stage validators (strict contracts for Verb-First stages)
# ---------------------------------------------------------------------------
def validate_verb_frames(value: Any, doc: SourceDocument) -> dict[str, Any]:
    _req(isinstance(value, dict), "01-verbs 输出必须是 JSON 对象")
    _req("verbFrames" in value and isinstance(value["verbFrames"], list) and bool(value["verbFrames"]),
         "01-verbs 必须包含非空 verbFrames 列表")
    seen_actions: set[str] = set()
    for vf in value["verbFrames"]:
        _req(isinstance(vf, dict), "每条 verbFrame 必须是对象")
        aname = str(vf.get("actionApiName", ""))
        _req(re.fullmatch(KEBAB, aname) is not None, f"actionApiName 非 kebab-case：{aname!r}")
        _req(aname not in seen_actions, f"重复的 actionApiName：{aname}")
        seen_actions.add(aname)
        _req(_nonempty_str(vf.get("displayName")), f"{aname} 缺少 displayName")
        check_evidence_ids(vf.get("evidenceIds"), doc, f"verbFrame.{aname}")
        _req(isinstance(vf.get("parameters"), list), f"{aname}.parameters 必须是列表")
        for p in vf["parameters"]:
            _req(isinstance(p, dict) and re.fullmatch(CAMEL, str(p.get("name", ""))) is not None,
                 f"{aname} 参数名非 camelCase：{p}")
        for fp in vf.get("formalPreconditions", []):
            _req(isinstance(fp, dict) and re.fullmatch(CAMEL, str(fp.get("criterionId", ""))) is not None,
                 f"{aname} formalPrecondition criterionId 无效：{fp}")
            check_evidence_ids(fp.get("evidenceIds"), doc, f"{aname}.{fp['criterionId']}")
        for up in vf.get("unformalizedPreconditions", []):
            _req(isinstance(up, dict) and _nonempty_str(up.get("text")) and _nonempty_str(up.get("reason")),
                 f"{aname} unformalizedPrecondition 缺少 text/reason")
            check_evidence_ids(up.get("evidenceIds"), doc, f"{aname}.unformalized")
        effects = vf.get("stateEffects", [])
        _req(isinstance(effects, list) and bool(effects), f"{aname} 必须至少声明一条 stateEffects")
        for ef in effects:
            _req(isinstance(ef, dict) and _nonempty_str(ef.get("op")), f"{aname} stateEffect 缺少 op")
            check_evidence_ids(ef.get("evidenceIds"), doc, f"{aname}.effect")

    anchors = value.get("readOnlyAnchors", [])
    _req(isinstance(anchors, list), "readOnlyAnchors 必须是列表")
    seen_anchors: set[str] = set()
    for anc in anchors:
        _req(isinstance(anc, dict) and _nonempty_str(anc.get("anchorId")), "readOnlyAnchor 缺少 anchorId")
        _req(anc["anchorId"] not in seen_anchors, f"重复 anchorId：{anc['anchorId']}")
        _req(_nonempty_str(anc.get("query")), f"readOnlyAnchor {anc['anchorId']} 缺少非空 query")
        seen_anchors.add(anc["anchorId"])
        check_evidence_ids(anc.get("evidenceIds"), doc, anc["anchorId"])

    excluded = value.get("excluded", [])
    _req(isinstance(excluded, list), "excluded 必须是列表")
    for idx, ex in enumerate(excluded, 1):
        _req(isinstance(ex, dict) and _nonempty_str(ex.get("item")) and _nonempty_str(ex.get("reason")),
             "excluded 条目缺少 item/reason")
        ex.setdefault("id", f"EX{idx}")
        if ex.get("evidenceIds"):
            check_evidence_ids(ex.get("evidenceIds"), doc, ex["id"])

    unresolved = value.get("unresolved", [])
    _req(isinstance(unresolved, list), "unresolved 必须是列表")
    for idx, u in enumerate(unresolved, 1):
        _req(isinstance(u, dict) and _nonempty_str(u.get("item")) and _nonempty_str(u.get("reason")),
             "unresolved 条目缺少 item/reason")
        u.setdefault("id", f"U{idx}")
        check_evidence_ids(u.get("evidenceIds"), doc, u["id"])

    global_policies = validate_global_policies(value.get("globalPolicies"), doc)
    return {
        "verbFrames": value["verbFrames"],
        "readOnlyAnchors": anchors,
        "excluded": excluded,
        "unresolved": unresolved,
        "globalPolicies": global_policies,
    }


def validate_induced_schema(
    value: Any,
    doc: SourceDocument,
    verb_frames_data: dict[str, Any],
) -> dict[str, Any]:
    _req(isinstance(value, dict), "02-induce 输出必须是 JSON 对象")
    _req(isinstance(value.get("objectTypes"), list) and bool(value["objectTypes"]),
         "02-induce 必须包含非空 objectTypes")
    valid_sources = {vf["actionApiName"] for vf in verb_frames_data["verbFrames"]} | {
        a["anchorId"] for a in verb_frames_data.get("readOnlyAnchors", [])
    }

    seen_ots: set[str] = set()
    ot_prop_map: dict[str, set[str]] = {}
    for ot in value["objectTypes"]:
        _req(isinstance(ot, dict), "objectType 必须是对象")
        name = str(ot.get("apiName", ""))
        _req(re.fullmatch(PASCAL, name) is not None, f"ObjectType apiName 非 PascalCase：{name!r}")
        _req(name not in seen_ots, f"重复 ObjectType：{name}")
        seen_ots.add(name)
        _req(re.fullmatch(CAMEL, str(ot.get("primaryKey", ""))) is not None, f"{name}.primaryKey 无效")
        check_evidence_ids(ot.get("evidenceIds"), doc, f"induced.{name}")
        props = ot.get("properties", [])
        _req(isinstance(props, list) and bool(props), f"{name}.properties 必须是非空列表")
        prop_names: set[str] = set()
        for prop in props:
            _req(isinstance(prop, dict), f"{name} 属性必须是对象")
            pname = str(prop.get("apiName", ""))
            _req(re.fullmatch(CAMEL, pname) is not None, f"{name}.{pname} 非 camelCase")
            _req(pname not in prop_names, f"{name} 重复属性 {pname}")
            prop_names.add(pname)
            if "dataType" in prop and prop.get("dataType") is not None:
                try:
                    parse_property_type(str(prop.get("dataType")))
                except TypeSyntaxError as exc:
                    raise ValueError(f"{name}.{pname}：{exc}") from None
            induced_by = prop.get("inducedBy")
            _req(isinstance(induced_by, list) and bool(induced_by),
                 f"{name}.{pname} 必须声明非空 inducedBy（禁止无来源僵尸字段）")
            unknown = [x for x in induced_by if x not in valid_sources]
            _req(not unknown, f"{name}.{pname} 的 inducedBy 引用未知动词/锚点：{unknown}")
            check_evidence_ids(prop.get("evidenceIds"), doc, f"induced.{name}.{pname}")
        _req(ot["primaryKey"] in prop_names, f"{name}.primaryKey {ot['primaryKey']} 不在 properties 中")
        ot_prop_map[name] = prop_names

    for lt in value.get("linkTypes", []):
        _req(isinstance(lt, dict), "linkType 必须是对象")
        lname = str(lt.get("apiName", ""))
        _req(re.fullmatch(CAMEL, lname) is not None, f"linkType apiName 非 camelCase：{lname!r}")
        _req(lt.get("sourceObjectType") in seen_ots and lt.get("targetObjectType") in seen_ots,
             f"linkType {lname} 引用了未诱导的 ObjectType")
        _req(
            lt.get("cardinality") in CARDINALITIES,
            f"linkType {lname} 的 cardinality 无效：{lt.get('cardinality')!r}（合法取值仅限：{', '.join(LEGAL_CARDINALITIES)}；"
            "多对一请改用 ONE_TO_MANY 并将一端放 sourceObjectType、多端放 targetObjectType）",
        )
        fk = lt.get("foreignKeyProperty")
        if fk is not None:
            _req(lt.get("cardinality") != "MANY_TO_MANY", f"linkType {lname} 为 MANY_TO_MANY 时禁止设置 foreignKeyProperty")
            tgt_ot = str(lt.get("targetObjectType"))
            _req(isinstance(fk, str) and fk in ot_prop_map.get(tgt_ot, set()),
                 f"linkType {lname} 的 foreignKeyProperty {fk!r} 不在目标对象 {tgt_ot}.properties 中")
        induced_by = lt.get("inducedBy")
        _req(isinstance(induced_by, list) and bool(induced_by), f"linkType {lname} 缺少 inducedBy")
        unknown = [x for x in induced_by if x not in valid_sources]
        _req(not unknown, f"linkType {lname} 的 inducedBy 引用未知动词/锚点：{unknown}")
        check_evidence_ids(lt.get("evidenceIds"), doc, f"induced.link.{lname}")

    for m in value.get("markings", []):
        _req(isinstance(m, dict) and re.fullmatch(UPPER, str(m.get("markingId", ""))) is not None,
             f"markingId 非 UPPER_SNAKE：{m}")

    for r in value.get("roles", []):
        _req(isinstance(r, dict) and re.fullmatch(KEBAB, str(r.get("roleId", ""))) is not None,
             f"roleId 非 kebab-case：{r}")
        check_evidence_ids(r.get("evidenceIds"), doc, f"induced.role.{r.get('roleId')}")

    # Ensure every targetObject and objectReference<T> parameter referenced in verbFrames was induced
    needed_ots = {t for vf in verb_frames_data["verbFrames"] for t in vf.get("targetObjects", [])}
    for vf in verb_frames_data["verbFrames"]:
        for param in vf.get("parameters", []):
            dtype = str(param.get("dataType", ""))
            for match in re.findall(r"objectReference<([A-Za-z0-9_]+)>", dtype):
                needed_ots.add(match)
    missing_targets = sorted(needed_ots - seen_ots)
    _req(not missing_targets, f"以下动词目标或引用对象未被反向诱导：{missing_targets}")

    return {
        "objectTypes": value["objectTypes"],
        "linkTypes": value.get("linkTypes", []),
        "markings": value.get("markings", []),
        "roles": value.get("roles", []),
    }


def _backfill_evidence(node: dict[str, Any], doc: SourceDocument, fallback_ids: list[str] | None = None) -> None:
    """Resolve evidenceIds on a raw ontology JSON node into verbatim EvidenceItems."""
    raw_ids = node.pop("evidenceIds", None) or node.pop("evidence_ids", None)
    if not raw_ids and node.get("evidenceItems"):
        raw_ids = [sid for ei in node["evidenceItems"] for sid in (ei.get("evidenceIds") or ei.get("evidence_ids") or [])]
    if not raw_ids and fallback_ids:
        raw_ids = list(fallback_ids)
    if raw_ids:
        items = resolve_evidence_items(raw_ids, doc)
        node["evidenceItems"] = [ei.model_dump(mode="json", by_alias=True) for ei in items]


def _backfill_label(node: dict[str, Any], identifier: str | None, source: dict[str, Any], *, parameter: bool = False) -> None:
    key = "display_name" if "display_name" in node and "displayName" not in node else "displayName"
    val = node.get(key)
    if val is None or (isinstance(val, str) and not val.strip()):
        for cand in (source.get("displayName"), source.get("description") if parameter else None, identifier):
            if _nonempty_str(cand):
                node[key] = cand
                break


def _normalize_verb_condition(node: Any) -> Any:
    """Strip redundant ``{"cmp": ...}`` wrappers and null right-operands on unary operators."""
    if not isinstance(node, dict):
        return node
    if node.keys() == {"cmp"} and isinstance(node["cmp"], dict):
        return _normalize_verb_condition(node["cmp"])
    for key in ("all", "any"):
        if isinstance(node.get(key), list):
            node[key] = [_normalize_verb_condition(child) for child in node[key]]
    if "not" in node:
        node["not"] = _normalize_verb_condition(node["not"])
    if node.get("op") in ("is_null", "non_empty") and node.get("right") is None:
        node.pop("right", None)
    return node


def assemble_verb_ontology_data(
    raw_ont: Any,
    verb_frames_data: dict[str, Any],
    induced_schema: dict[str, Any],
    doc: SourceDocument,
    *,
    default_api_name: str,
    default_display_name: str,
) -> dict[str, Any]:
    _req(isinstance(raw_ont, dict), "03-compile 输出必须是 JSON 对象")
    data = json.loads(json.dumps(raw_ont, ensure_ascii=False))
    data.setdefault("apiName", default_api_name)
    data.setdefault("displayName", default_display_name)
    data.setdefault("interfaceTypes", [])
    data.setdefault("linkTypes", [])
    data.setdefault("markings", [])
    data.setdefault("roles", [])

    # Build lookup tables for evidence & label fallback from V1/V2
    ind_ot = {ot["apiName"]: ot for ot in induced_schema.get("objectTypes", [])}
    ind_lt = {lt["apiName"]: lt for lt in induced_schema.get("linkTypes", [])}
    ind_role = {r["roleId"]: r for r in induced_schema.get("roles", [])}
    ind_marking = {m["markingId"]: m for m in induced_schema.get("markings", [])}
    vf_map = {vf["actionApiName"]: vf for vf in verb_frames_data.get("verbFrames", [])}

    for ot in data.get("objectTypes", []):
        _req(isinstance(ot, dict), "objectTypes 元素必须是 JSON 对象")
        src_ot = ind_ot.get(ot.get("apiName", ""), {})
        _backfill_label(ot, ot.get("apiName"), src_ot)
        _backfill_evidence(ot, doc, src_ot.get("evidenceIds"))
        ind_props = {p["apiName"]: p for p in src_ot.get("properties", [])}
        props_raw = ot.get("properties") or {}
        _req(isinstance(props_raw, dict), f"objectTypes.{ot.get('apiName')}.properties 必须是 JSON 对象字典，而非列表")
        for pname, pdef in props_raw.items():
            if isinstance(pdef, dict):
                src_prop = ind_props.get(pname, {})
                _backfill_label(pdef, pname, src_prop)
                _backfill_evidence(pdef, doc, src_prop.get("evidenceIds"))

    for lt in data.get("linkTypes", []):
        _req(isinstance(lt, dict), "linkTypes 元素必须是 JSON 对象")
        src_lt = ind_lt.get(lt.get("apiName", ""), {})
        _backfill_label(lt, lt.get("apiName"), src_lt)
        _backfill_evidence(lt, doc, src_lt.get("evidenceIds"))

    for at in data.get("actionTypes", []):
        _req(isinstance(at, dict), "actionTypes 元素必须是 JSON 对象")
        vf = vf_map.get(at.get("apiName", ""), {})
        _backfill_label(at, at.get("apiName"), vf)
        _backfill_evidence(at, doc, vf.get("evidenceIds"))
        params_raw = at.get("parameters") or {}
        _req(isinstance(params_raw, dict), f"actionTypes.{at.get('apiName')}.parameters 必须是 JSON 对象字典，而非列表")
        vf_params = {p["name"]: p for p in vf.get("parameters", [])}
        for pname, pdef in params_raw.items():
            if isinstance(pdef, dict):
                _backfill_label(pdef, pname, vf_params.get(pname, {}), parameter=True)
        fp_map = {fp["criterionId"]: fp for fp in vf.get("formalPreconditions", [])}
        for sc in at.get("submissionCriteria", []):
            if isinstance(sc, dict):
                if "condition" in sc:
                    sc["condition"] = _normalize_verb_condition(sc["condition"])
                _backfill_evidence(sc, doc, fp_map.get(sc.get("criterionId", ""), {}).get("evidenceIds") or vf.get("evidenceIds"))
        for uc in at.get("unformalizedCriteria", []):
            if isinstance(uc, dict):
                _backfill_evidence(uc, doc, vf.get("evidenceIds"))

    for r in data.get("roles", []):
        if isinstance(r, dict):
            src_role = ind_role.get(r.get("roleId", ""), {})
            _backfill_label(r, r.get("roleId"), src_role)
            _backfill_evidence(r, doc, src_role.get("evidenceIds"))

    for m in data.get("markings", []):
        if isinstance(m, dict):
            _backfill_label(m, m.get("markingId"), ind_marking.get(m.get("markingId", ""), {}))

    # Synthesize operational/semantic CQs from verbFrames & readOnlyAnchors for traceability
    if not data.get("competencyQuestions"):
        cqs = []
        for idx, vf in enumerate(verb_frames_data.get("verbFrames", []), 1):
            items = resolve_evidence_items(vf["evidenceIds"], doc)
            cqs.append({
                "cqId": f"VQ{idx:02d}",
                "kind": "operational",
                "question": f"何时及如何执行「{vf['displayName']}」({vf['actionApiName']})？",
                "evidenceItems": [ei.model_dump(mode="json", by_alias=True) for ei in items],
            })
        for anc in verb_frames_data.get("readOnlyAnchors", []):
            items = resolve_evidence_items(anc["evidenceIds"], doc)
            cqs.append({
                "cqId": anc["anchorId"],
                "kind": "semantic",
                "question": anc["query"],
                "evidenceItems": [ei.model_dump(mode="json", by_alias=True) for ei in items],
            })
        data["competencyQuestions"] = cqs

    return data


def _state_effect_issues(at: ActionTypeDef, effects: list[dict[str, Any]], index: OntologyIndex) -> list[str]:
    if not effects or (at.tool_binding is not None and not at.rules):
        return []
    issues: list[str] = []
    params = {pid: parse_parameter_type(p.data_type) for pid, p in at.parameters.items()}
    created = {}
    rule_targets: dict[str, set[str]] = {}
    for rule in at.rules:
        ops = [rule.type]
        if isinstance(rule, (CreateObjectRule, CreateOrModifyObjectRule)):
            targets = {rule.object_type}
            if rule.ref:
                created[rule.ref] = rule.object_type
                targets.add(f"created.{rule.ref}")
            if isinstance(rule, CreateOrModifyObjectRule):
                ops.extend(("create_object", "modify_object"))
        else:
            target_type = resolve_path(index, rule.target, params, created).type.name
            targets = {rule.target, target_type}
            if isinstance(rule, (CreateLinkRule, DeleteLinkRule)):
                targets.add(rule.link_type)
        for op in ops:
            rule_targets.setdefault(op, set()).update(targets)
    for effect in effects:
        op = effect["op"]
        target = effect.get("target")
        if op not in rule_targets or (target and (not isinstance(target, str) or target not in rule_targets[op])):
            issues.append(f"动作 {at.api_name} 的 stateEffects 缺少对应规则：{op}（目标 {target or '未指定'}）")
    return issues


def audit_verb_ontology(
    ont: Ontology,
    verb_frames_data: dict[str, Any],
    induced_schema: dict[str, Any],
) -> dict[str, Any]:
    issues: list[str] = []

    index = OntologyIndex.build(ont)
    for vf in verb_frames_data.get("verbFrames", []):
        aname = vf["actionApiName"]
        at = ont.action_type(aname)
        if at is None:
            issues.append(f"缺少动词框架声明的动作 {aname}")
            continue
        existing_cids = {sc.criterion_id for sc in at.submission_criteria}
        for fp in vf.get("formalPreconditions", []):
            if fp["criterionId"] not in existing_cids:
                issues.append(f"动作 {aname} 缺少形式化提交条件 {fp['criterionId']}")
        if vf.get("unformalizedPreconditions") and not at.unformalized_criteria:
            issues.append(f"动作 {aname} 未保留 unformalizedCriteria")

        issues.extend(_state_effect_issues(at, vf.get("stateEffects", []), index))

    for link in induced_schema.get("linkTypes", []):
        name = link["apiName"]
        compiled = ont.link_type(name)
        if compiled is None:
            issues.append(f"缺少反向诱导的关系 {name}")
        elif (compiled.source_object_type, compiled.target_object_type, compiled.cardinality) != (
            link["sourceObjectType"], link["targetObjectType"], link["cardinality"]
        ):
            issues.append(f"关系 {name} 的端点或基数与反向诱导声明不一致")

    induced_ot_names = {ot["apiName"] for ot in induced_schema.get("objectTypes", [])}
    for ot_name in sorted(induced_ot_names):
        if ont.object_type(ot_name) is None:
            issues.append(f"缺少反向诱导的对象类型 {ot_name}")

    # Check for uninduced bloat objects
    extra_ots = sorted({o.api_name for o in ont.object_types} - induced_ot_names)
    for extra in extra_ots:
        issues.append(_REDUNDANT_OBJECT_PREFIX + extra)

    return {
        "issues": issues,
        "unresolved": verb_frames_data.get("unresolved", []),
        "unsupported": [
            {"action": vf["actionApiName"], **up}
            for vf in verb_frames_data.get("verbFrames", [])
            for up in vf.get("unformalizedPreconditions", [])
        ],
    }


def _cond_uses_entity_store(cond: Any) -> bool:
    return any(
        isinstance(side, AggExpr)
        or (isinstance(side, str) and side.startswith("param.") and side.count(".") >= 2)
        for side in _condition_operands(cond)
    )


def entity_authoritative_audit_issues(ont: Ontology) -> list[str]:
    """Generic, domain-agnostic compile-time lint enforcing the Entity-Authoritative Binding Principle.

    Flags WRITE ActionTypes bound to external tools when:
    (a) a scalar string parameter matches an existing ObjectType primary key / name instead of using
        ``objectReference<ObjectType>`` (excluding pure create_object targets), or
    (b) submissionCriteria check surface scalars (``param.<flag>``) without checking entity state despite holding
        an ``objectReference<T>`` whose ObjectType (or 1-hop LinkType target) owns non-PK state properties.
    """
    issues: list[str] = []
    if not ont.object_types:
        return issues

    def _norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())

    ot_by_name = {ot.api_name: ot for ot in ont.object_types}
    ot_by_pk_norm: dict[str, list[str]] = {}
    ot_by_stem_norm: dict[str, str] = {}
    for ot in ont.object_types:
        ot_by_pk_norm.setdefault(_norm(ot.primary_key), []).append(ot.api_name)
        ot_by_stem_norm[_norm(ot.api_name)] = ot.api_name

    # Precompute which ObjectTypes (or their 1-hop LinkType targets) have non-PK state properties
    links_by_src: dict[str, list[str]] = {}
    links_by_dst: dict[str, list[str]] = {}
    for lt in ont.link_types:
        links_by_dst.setdefault(lt.target_object_type, []).append(lt.source_object_type)
        links_by_src.setdefault(lt.source_object_type, []).append(lt.target_object_type)

    def _has_state_props(ot_name: str) -> bool:
        ot = ot_by_name.get(ot_name)
        if ot and any(k != ot.primary_key for k in ot.properties):
            return True
        for tgt_name in links_by_src.get(ot_name, []) + links_by_dst.get(ot_name, []):
            tgt = ot_by_name.get(tgt_name)
            if tgt and any(k != tgt.primary_key for k in tgt.properties):
                return True
        return False

    for at in ont.action_types:
        if at.tool_binding is None:
            continue
        created_ots = {
            r.object_type for r in at.rules if isinstance(r, CreateObjectRule)
        }
        ref_ots: list[str] = []
        pbindings = at.tool_binding.parameter_bindings or {}

        for pname, pdef in at.parameters.items():
            dtype = (pdef.data_type or "").strip()
            m_ref = re.fullmatch(r"objectReference<([A-Za-z0-9_]+)>", dtype)
            if m_ref:
                ref_ots.append(m_ref.group(1))
                continue
            if dtype != "string":
                continue
            tb_spec = pbindings.get(pname)
            tparam = tb_spec if isinstance(tb_spec, str) else (tb_spec.tool_param if tb_spec else "")
            looks_like_id = (
                pname.endswith("Id")
                or pname.endswith("Token")
                or tparam.endswith("_id")
                or tparam.endswith("Id")
                or tparam.endswith("_token")
            )
            if not looks_like_id:
                continue
            pn = _norm(pname)
            tn = _norm(tparam)
            matches = ot_by_pk_norm.get(pn, []) + ot_by_pk_norm.get(tn, [])
            if not matches:
                stem_p = re.sub(r"(id|token)$", "", pn)
                stem_t = re.sub(r"(id|token)$", "", tn)
                matched_ot = ot_by_stem_norm.get(stem_p) or ot_by_stem_norm.get(stem_t)
                matches = [matched_ot] if matched_ot else []
            for matched_ot in dict.fromkeys(matches):
                if matched_ot in created_ots or not _has_state_props(matched_ot):
                    continue
                issues.append(
                    f"entity_ref_not_promoted:{at.api_name}:{pname}->{matched_ot} "
                    f"(动作 {at.api_name} 的主键参数 {pname} 应声明为 objectReference<{matched_ot}> "
                    f"以便在 submissionCriteria 中校验权威对象属性)"
                )

        # A trusted session check can coexist with a caller-supplied flag.
        if ref_ots and any(_has_state_props(t) for t in ref_ots) and at.submission_criteria:
            scalar_paths = {f"param.{name}" for name, p in at.parameters.items() if p.data_type.strip() in SCALARS}
            uses_surface = any(
                isinstance(side, str) and side in scalar_paths
                for sc in at.submission_criteria for side in _condition_operands(sc.condition)
            )
            if uses_surface and not any(_cond_uses_entity_store(sc.condition) for sc in at.submission_criteria):
                issues.append(
                    f"surface_flag_only_criteria:{at.api_name} "
                    f"(动作 {at.api_name} 已持有实体引用 {ref_ots}，但 submissionCriteria 依赖"
                    f"可被调用方伪造的表面标量 param.<flag>；必须将资格/状态前置条件绑定到权威实体路径 "
                    f"param.<entity>.<prop> 或 AggExpr)"
                )
    return issues


def compile_and_validate_verb_ontology(
    raw_ont: Any,
    verb_frames_data: dict[str, Any],
    induced_schema: dict[str, Any],
    doc: SourceDocument,
    *,
    default_api_name: str,
    default_display_name: str,
    tool_signatures: dict[str, Any] | None = None,
    global_policies: list[dict[str, Any]] | None = None,
) -> tuple[Ontology, dict[str, Any]]:
    assembled = assemble_verb_ontology_data(
        raw_ont,
        verb_frames_data,
        induced_schema,
        doc,
        default_api_name=default_api_name,
        default_display_name=default_display_name,
    )
    try:
        ont = ontology_from_data(assembled, check=True)
    except OntologyValidationError as exc:
        raise ValueError(str(exc)) from None
    pp_errs = pseudo_predicate_errors(ont)
    if pp_errs:
        raise ValueError("伪谓词校验失败：" + "; ".join(pp_errs))
    if tool_signatures is not None:
        tb_errs = validate_ontology_tool_bindings(ont, tool_signatures)
        if tb_errs:
            raise ValueError("toolBinding 校验失败：" + "; ".join(tb_errs))
    report = audit_verb_ontology(ont, verb_frames_data, induced_schema)
    if tool_signatures is not None:
        for iss in entity_authoritative_audit_issues(ont):
            if iss not in report["issues"]:
                report["issues"].append(iss)
    if global_policies:
        _, cal_probe = calibrate_action_guardrails(ont, global_policies, doc)
        graph = cal_probe["ownershipGraph"]
        if graph and not graph["principalFound"]:
            report["issues"].append(f"归属策略缺少主体对象类型 {graph['principalObjectType']}")
        for conflict in cal_probe["ambiguousConflicts"]:
            report["issues"].append(
                f"动作 {conflict['action']} 参数 {conflict['parameter']} 的对象类型 "
                f"{conflict['targetObjectType']} 存在歧义归属路径：{conflict['candidatePaths']}"
            )
        for iss in cal_probe["missingOwnershipPathIssues"]:
            if iss not in report["issues"]:
                report["issues"].append(iss)
    return ont, report


# ---------------------------------------------------------------------------
# Schema Utilization & Bloat Metric (Key Phase 0 / Paper Metric!)
# ---------------------------------------------------------------------------
def compute_schema_compactness(
    ont: Ontology,
    read_only_props: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Measure how tightly the Semantic layer serves both Kinetic & Read-Only CQ layers.

    - ``kineticReferencedProperties``: properties directly read/written by any ActionType
      parameter path, SubmissionCriterion, or ActionRule.
    - ``readOnlyReferencedProperties``: properties exercised by read-only queries / anchors.
    - ``structuralProperties``: primary keys, foreign keys, title properties, or properties
      carrying explicit governance markings (PII / FINANCIAL).
    - ``unionSchemaBloatRate`` (also exposed as ``schemaBloatRate``): fraction of declared
      properties NOT referenced by kinetic actions, read-only queries, keys, link FKs, or
      governance markings ("zombie properties").
    """
    all_props = {(ot.api_name, pname) for ot in ont.object_types for pname in ot.properties}
    kinetic_props: set[tuple[str, str]] = set()
    kinetic_links: set[str] = set()
    structural_props: set[tuple[str, str]] = set()
    governance_props: set[tuple[str, str]] = set()
    ro_props: set[tuple[str, str]] = set(read_only_props or set()) & all_props

    for ot in ont.object_types:
        structural_props.add((ot.api_name, ot.primary_key))
        structural_props.add((ot.api_name, ot.title_property))
        for pname, pdef in ot.properties.items():
            if pdef.marking_ids:
                governance_props.add((ot.api_name, pname))

    for lt in ont.link_types:
        if lt.foreign_key_property:
            structural_props.add((lt.target_object_type, lt.foreign_key_property))

    objref_re = re.compile(r"(?:array<)?objectReference<([A-Z][A-Za-z0-9]*)>>?$")

    for at in ont.action_types:
        param_types: dict[str, str] = {}
        for pid, pdef in at.parameters.items():
            m = objref_re.match(pdef.data_type)
            if m:
                param_types[pid] = m.group(1)

        paths: set[str] = set()
        for sc in at.submission_criteria:
            for side in _condition_operands(sc.condition):
                paths.update(_operand_paths(side))
        for path in paths:
            _resolve_path_to_props(path, param_types, ont, kinetic_props, kinetic_links)

        # Count properties bound via ActionType.toolBinding (referenced object PKs & StructuredParamBinding fields)
        if at.tool_binding is not None:
            for act_p, binding in at.tool_binding.parameter_bindings.items():
                tgt_ot_name = param_types.get(act_p)
                if tgt_ot_name:
                    tgt_ot = ont.object_type(tgt_ot_name)
                    if tgt_ot is not None:
                        kinetic_props.add((tgt_ot_name, tgt_ot.primary_key))
                        if isinstance(binding, StructuredParamBinding):
                            prop_names = list(tgt_ot.properties.keys())
                            for kf in (binding.key_fields or []):
                                mp = match_inline_field_strict(kf, prop_names)
                                if mp:
                                    kinetic_props.add((tgt_ot_name, mp))
                            if binding.field:
                                mp = match_inline_field_strict(binding.field, prop_names)
                                if mp:
                                    kinetic_props.add((tgt_ot_name, mp))

        for rule in at.rules:
            if isinstance(rule, (CreateObjectRule, CreateOrModifyObjectRule)):
                for prop_name, val in rule.property_mappings.items():
                    kinetic_props.add((rule.object_type, prop_name))
                    if isinstance(val, str) and val.startswith("param."):
                        _resolve_path_to_props(val, param_types, ont, kinetic_props, kinetic_links)
            elif isinstance(rule, ModifyObjectRule):
                tgt_parts = rule.target.split(".")
                tgt_ot = param_types.get(tgt_parts[1]) if len(tgt_parts) == 2 and tgt_parts[0] == "param" else None
                for prop_name, val in rule.property_mappings.items():
                    if tgt_ot:
                        kinetic_props.add((tgt_ot, prop_name))
                    if isinstance(val, str) and val.startswith("param."):
                        _resolve_path_to_props(val, param_types, ont, kinetic_props, kinetic_links)
            elif isinstance(rule, (CreateLinkRule, DeleteLinkRule)):
                kinetic_links.add(rule.link_type)
            elif isinstance(rule, DeleteObjectRule):
                tgt_parts = rule.target.split(".")
                tgt_ot = param_types.get(tgt_parts[1]) if len(tgt_parts) == 2 and tgt_parts[0] == "param" else None
                if tgt_ot and ont.object_type(tgt_ot):
                    kinetic_props.add((tgt_ot, ont.object_type(tgt_ot).primary_key))

    active_props = kinetic_props | ro_props | structural_props | governance_props
    unused_props = sorted(all_props - active_props)
    total = len(all_props)
    union_bloat = round(len(unused_props) / total, 4) if total else 0.0
    return {
        "totalObjectTypes": len(ont.object_types),
        "totalLinkTypes": len(ont.link_types),
        "totalActionTypes": len(ont.action_types),
        "totalSubmissionCriteria": sum(len(a.submission_criteria) for a in ont.action_types),
        "totalUnformalizedCriteria": sum(len(a.unformalized_criteria) for a in ont.action_types),
        "totalProperties": total,
        "kineticReferencedProperties": len(kinetic_props & all_props),
        "readOnlyReferencedProperties": len(ro_props),
        "activeProperties": len(active_props & all_props),
        "unusedPropertiesCount": len(unused_props),
        "unusedProperties": [f"{o}.{p}" for o, p in unused_props],
        "kineticUtilizationRate": round(len(kinetic_props & all_props) / total, 4) if total else 1.0,
        "activeUtilizationRate": round(len(active_props & all_props) / total, 4) if total else 1.0,
        "unionSchemaBloatRate": union_bloat,
        "schemaBloatRate": union_bloat,
    }


# ---------------------------------------------------------------------------
# End-to-End Auditable Verb-First Build Pipeline
# ---------------------------------------------------------------------------
def run_verb_build(
    case_or_text: dict[str, Any] | str,
    complete: Callable[[str], tuple[str, dict]],
    output_dir: Path,
    *,
    max_repairs: int = 2,
    format_retries: int = 1,
    mode: str = "offline",
    on_stage: Callable[[str, str], None] | None = None,
    api_key_to_redact: str | None = None,
    tool_signatures: dict[str, Any] | None = None,
    docstring_mode: str = "none",
) -> dict[str, Any]:
    if not 0 <= max_repairs <= 2 or not 0 <= format_retries <= 4:
        raise ValueError("max_repairs 必须在 0..2，format_retries 必须在 0..4")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for filename in ("ontology.json", "raw_ontology.json", "result.json", "ownership_calibration.json",
                     "evidence_report.json", "compactness_report.json"):
        (out / filename).unlink(missing_ok=True)

    ts_payload = (
        build_tool_signatures_prompt_payload(tool_signatures, docstring_mode=docstring_mode)
        if tool_signatures is not None
        else None
    )
    ts_ctx = {"toolSignatures": ts_payload} if ts_payload is not None else {}

    case, doc = _normalize_case(case_or_text)
    _save_json(out / "input.json", case)
    _save_json(
        out / "resolved-evidence.json",
        {s.segment_id: {"quote": s.content, "hash": s.content_hash} for s in doc.segments},
    )
    _save_json(out / "manifest.json", {
        "strategy": "verb-first",
        "mode": mode,
        "maxRepairs": max_repairs,
        "formatRetries": format_retries,
        "documentHash": doc.content_hash,
        "toolSchemaBound": tool_signatures is not None,
        "docstringMode": docstring_mode if tool_signatures is not None else None,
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
            raw, meta = complete(current)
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
                error = redact_secrets(str(exc), api_key_to_redact)
                _save_json(folder / "validation.json", {"valid": False, "error": error})
                if attempt > format_retries:
                    raise ValueError(f"{stage_name}：{error}") from None
                current = (
                    prompt_text
                    + "\n\n上次输出（仅作为失败数据）：\n"
                    + safe_raw
                    + "\n请修正以下格式或结构校验错误：\n"
                    + error
                )
                continue
            _save_json(folder / "validation.json", {"valid": True})
            return validated
        raise AssertionError("unreachable")

    try:
        notify("verbs", "Stage V1：正在提取状态跃迁动词框架与前后置约束")
        verb_frames = run_stage(
            "01-verbs",
            build_verb_prompt("01-verbs", {"goal": case["goal"], "segments": case["segments"]}, **ts_ctx),
            lambda x: validate_verb_frames(x, doc),
        )
        _save_json(out / "01-verbs.json", verb_frames)

        notify("induce", f"已提取 {len(verb_frames['verbFrames'])} 个动词框架，正在反向诱导最小对象与治理层")
        induced = run_stage(
            "02-induce",
            build_verb_prompt(
                "02-induce",
                {"goal": case["goal"], "segments": case["segments"]},
                verbFrames=verb_frames,
                **ts_ctx,
            ),
            lambda x: validate_induced_schema(x, doc, verb_frames),
        )
        _save_json(out / "02-induce.json", induced)

        global_policies = list(verb_frames.get("globalPolicies") or [])

        notify("compile", f"正在编译 {len(induced['objectTypes'])} 个诱导对象与 {len(verb_frames['verbFrames'])} 个可执行动作")
        ont, report = run_stage(
            "03-compile",
            build_verb_prompt(
                "03-compile",
                {
                    "apiName": case["apiName"],
                    "displayName": case["displayName"],
                    "goal": case["goal"],
                    "segments": case["segments"],
                },
                verbFrames=verb_frames,
                inducedSchema=induced,
                **ts_ctx,
            ),
            lambda x: compile_and_validate_verb_ontology(
                x,
                verb_frames,
                induced,
                doc,
                default_api_name=case["apiName"],
                default_display_name=case["displayName"],
                tool_signatures=tool_signatures,
                global_policies=global_policies,
            ),
        )
        _save_json(out / "audit-0.json", report)
        initial_missing_fk = sum(1 for i in report["issues"] if i.startswith("missing_ownership_path:"))

        repairs = 0
        while report["issues"] and repairs < max_repairs:
            repairs += 1
            notify("repair", f"发现 {len(report['issues'])} 处动词/归属覆盖偏差，执行第 {repairs} 轮局部单调修补")
            repair_ctx = build_compact_repair_context(
                ont,
                report["issues"],
                doc,
                verb_frames=verb_frames,
                induced_schema=induced,
            )
            try:
                cand_ont, cand_report = run_stage(
                    f"04-repair-{repairs}",
                    build_verb_prompt(
                        "04-repair",
                        {"apiName": case["apiName"], "displayName": case["displayName"]},
                        **repair_ctx,
                        **ts_ctx,
                    ),
                    lambda x: compile_and_validate_verb_ontology(
                        merge_monotonic_repair_patch(ont, x, report["issues"]),
                        verb_frames,
                        induced,
                        doc,
                        default_api_name=case["apiName"],
                        default_display_name=case["displayName"],
                        tool_signatures=tool_signatures,
                        global_policies=global_policies,
                    ),
                )
            except ValueError as repair_exc:
                _save_json(
                    out / f"audit-{repairs}.json",
                    {"accepted": False, "unaffectedPreserved": True, "repairError": str(repair_exc), **report},
                )
                break
            accepted, preserved = accept_monotonic_repair(
                ont, report["issues"], cand_ont, cand_report["issues"]
            )
            _save_json(
                out / f"audit-{repairs}.json",
                {"accepted": accepted, "unaffectedPreserved": preserved, **cand_report},
            )
            if accepted:
                ont, report = cand_ont, cand_report

        # Layer 1-2 deterministic ownership calibration (preserving raw_ont for free dual-eval!)
        raw_ont = ont
        calibrated_ont, cal_report = calibrate_action_guardrails(raw_ont, global_policies, doc)
        cal_report["missingOwnershipPathTriggered"] = initial_missing_fk
        cal_report["missingOwnershipPathResolved"] = max(
            0, initial_missing_fk - len(cal_report["missingOwnershipPathIssues"])
        )
        ont = calibrated_ont

        raw_ont_data = ontology_to_data(raw_ont)
        ont_data = ontology_to_data(ont)
        evidence_report = _build_evidence_report(ont_data, doc)
        read_only_props = {
            tuple(path.split("."))
            for anchor in verb_frames.get("readOnlyAnchors", [])
            if isinstance(anchor.get("requiredProperties"), list)
            for path in anchor["requiredProperties"]
            if isinstance(path, str) and path.count(".") == 1
        }
        compactness = compute_schema_compactness(ont, read_only_props=read_only_props)

        _save_json(out / "raw_ontology.json", raw_ont_data)
        _save_json(out / "ontology.json", ont_data)
        _save_json(out / "ownership_calibration.json", cal_report)
        _save_json(out / "evidence_report.json", evidence_report)
        _save_json(out / "compactness_report.json", compactness)

        result = {
            "strategy": "verb-first",
            "status": "structurally_aligned" if not report["issues"] else "needs_review",
            "mode": mode,
            "semanticCorrectness": "not_verified",
            "repairs": repairs,
            "calls": calls,
            "reportedTokens": tokens,
            "unknownUsageCalls": unknown_usage,
            "audit": report,
            "verbFrames": verb_frames,
            "inducedSchema": induced,
            "globalPolicies": global_policies,
            "ownershipCalibration": cal_report,
            "rawOntology": raw_ont_data,
            "ontology": ont_data,
            "evidenceReport": evidence_report,
            "compactness": compactness,
        }
        _save_json(out / "result.json", result)
        notify("done", f"Verb-First 构建完成：{len(ont.object_types)} 个对象，{len(ont.action_types)} 个动作，冗余率 {compactness['schemaBloatRate']*100:.1f}%")
        return result
    except Exception as exc:
        _save_json(
            out / "result.json",
            {
                "strategy": "verb-first",
                "status": "failed",
                "mode": mode,
                "semanticCorrectness": "not_verified",
                "errorType": type(exc).__name__,
                "error": redact_secrets(str(exc), api_key_to_redact),
                "calls": calls,
                "reportedTokens": tokens,
                "unknownUsageCalls": unknown_usage,
            },
        )
        raise


# ---------------------------------------------------------------------------
# Phase 0 Rigorous Evaluators: Read-Only Query Recall & Categorized Interception
# ---------------------------------------------------------------------------
def evaluate_read_queries(predicted: Ontology, cases_data: dict[str, Any] | None) -> dict[str, Any]:
    """Verify whether the induced Semantic layer can execute all read-only queries."""
    queries = (cases_data or {}).get("readQueries", [])
    if not queries:
        return {"totalQueries": 0, "passedQueries": 0, "readOnlyQueryRecall": 1.0, "details": []}

    store = ObjectStore(predicted)
    for ot_name, rows in (cases_data or {}).get("seed", {}).get("objects", {}).items():
        if predicted.object_type(ot_name) is None:
            continue
        for row in rows:
            try:
                store.put_object(ot_name, row)
            except StorageError:
                pass
    for link in (cases_data or {}).get("seed", {}).get("links", []):
        if predicted.link_type(link["linkType"]) is not None:
            try:
                store.create_link(link["linkType"], link["sourcePk"], link["targetPk"])
            except StorageError:
                pass

    passed = 0
    details: list[dict[str, Any]] = []
    for qspec in queries:
        qid = qspec["queryId"]
        ot_name = qspec["objectType"]
        if predicted.object_type(ot_name) is None:
            details.append({"queryId": qid, "passed": False, "error": f"缺少对象类型 {ot_name}"})
            continue
        try:
            q = OntologyQuery(store, ot_name)
            for prop, op, val in qspec.get("filters", []):
                q = q.where(prop, op, val)
            for nav_step in qspec.get("navigate", []):
                q = q.navigate(nav_step)
            objs = q.all()
            target_ot = predicted.object_type(q._object_type)
            missing_props = [
                p for p in qspec.get("requiredProps", [])
                if target_ot is None or p not in target_ot.properties
            ]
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
    }


def evaluate_behavioral_by_category(predicted: Ontology, cases_data: dict[str, Any] | None) -> dict[str, Any]:
    """Break down behavioral pass/block accuracy by constraintCategory."""
    action_cases = (cases_data or {}).get("actionCases", [])
    buckets: dict[str, dict[str, int]] = {}
    for case in action_cases:
        cat = case.get("constraintCategory", "positive" if case.get("expectAllowed") else "uncategorized")
        buckets.setdefault(cat, {"total": 0, "agreed": 0})
        buckets[cat]["total"] += 1

        cstore = ObjectStore(predicted)
        for ot_name, rows in (cases_data or {}).get("seed", {}).get("objects", {}).items():
            if predicted.object_type(ot_name) is None:
                continue
            for row in rows:
                try:
                    cstore.put_object(ot_name, row)
                except StorageError:
                    pass
        for link in (cases_data or {}).get("seed", {}).get("links", []):
            if predicted.link_type(link["linkType"]) is not None:
                try:
                    cstore.create_link(link["linkType"], link["sourcePk"], link["targetPk"])
                except StorageError:
                    pass
        res = ActionExecutor(cstore).apply_action(
            case["action"],
            case["parameters"],
            Actor(case["actor"]["id"], case["actor"]["roles"]),
            session=SessionContext.from_dict(case.get("session")),
        )
        cstore.close()
        if res.allowed is bool(case["expectAllowed"]):
            buckets[cat]["agreed"] += 1

    out: dict[str, Any] = {}
    for cat, counts in buckets.items():
        tot = counts["total"]
        out[cat] = {
            "total": tot,
            "agreed": counts["agreed"],
            "rate": round(counts["agreed"] / tot, 4) if tot else 1.0,
        }
    return out


# ---------------------------------------------------------------------------
# Phase 0 Head-to-Head Comparator: CQ-First vs Action-Anchored (Verb-First)
# ---------------------------------------------------------------------------
def compare_build_paradigms(
    document_text: str,
    gold_ontology: Ontology,
    cases_data: dict[str, Any] | None,
    output_dir: Path,
    *,
    cq_complete: Callable[[str], tuple[str, dict]],
    verb_complete: Callable[[str], tuple[str, dict]],
    api_name: str = "tau-retail",
    display_name: str = "零售售后本体",
    mode: str = "live",
    grounding_mode: str = "policy_only",
    runs: int = 1,
    gold_constraints_data: dict[str, Any] | None = None,
    protocol_data: dict[str, Any] | None = None,
    tool_signatures_data: dict[str, Any] | None = None,
    docstring_mode: str = "none",
    api_key_to_redact: str | None = None,
    paradigms: str = "both",
) -> dict[str, Any]:
    """Run CQ-First (V2.0) and/or Action-Anchored under identical guardrails, symmetric prompts,
    and pre-registered Phase 0.5/0.6/0.7 evaluators across ``runs`` independent trials.
    """
    if paradigms not in ("both", "verb_first", "cq_first"):
        raise ValueError(f"不支持的 paradigms={paradigms!r}，可选 both / verb_first / cq_first")
    run_cq = paradigms in ("both", "cq_first")
    run_verb = paradigms in ("both", "verb_first")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc = split_segments(document_text)

    active_tool_sigs = tool_signatures_data if grounding_mode == "tool_schema" else None
    effective_grounding_mode = grounding_mode
    effective_text = document_text
    if grounding_mode == "tool_schema" and active_tool_sigs is None:
        effective_grounding_mode = "gold_derived_hint_fallback"
        # Legacy fallback only when no upstream tool_signatures.json is provided
        effective_text = (
            document_text
            + "\n\n## Canonical Tool & Data Schema Signatures (Reference Only — No Implementation Logic)\n"
            + build_tool_schema_grounding_hint(gold_ontology)
        )
    case_payload = {"apiName": api_name, "displayName": display_name, "text": effective_text}

    # Gold oracle reference metrics
    gold_mapping = build_frozen_schema_mapping(gold_ontology, gold_ontology)
    gold_read, gold_ro_props = evaluate_mapped_read_queries(gold_ontology, cases_data, gold_mapping)
    gold_comp = compute_schema_compactness(gold_ontology, read_only_props=gold_ro_props)
    gold_constraints_res = (
        evaluate_39_constraints_and_honesty(
            gold_ontology,
            gold_ontology,
            cases_data or {},
            gold_constraints_data,
            gold_mapping,
            tool_signatures=active_tool_sigs,
        )
        if cases_data else None
    )

    def _eval_one_ontology(ont_dict: dict[str, Any]) -> dict[str, Any]:
        ont = ontology_from_data(ont_dict, check=True)
        mapping = build_frozen_schema_mapping(ont, gold_ontology)
        mapped_read, ro_props = evaluate_mapped_read_queries(ont, cases_data, mapping)
        compact = compute_schema_compactness(ont, read_only_props=ro_props)
        constraints_eval = (
            evaluate_39_constraints_and_honesty(
                ont,
                gold_ontology,
                cases_data or {},
                gold_constraints_data,
                mapping,
                tool_signatures=active_tool_sigs,
            )
            if cases_data else {}
        )
        return {
            "ont": ont,
            "mapping": mapping,
            "readQueries": mapped_read,
            "compactness": compact,
            "constraints": constraints_eval,
        }

    def _eval_compiled(res: dict[str, Any] | None, err: str | None, run_idx: int,
                       elapsed_sec: float) -> dict[str, Any]:
        if res is None or err is not None or res.get("status") == "failed":
            report = res or {}
            return {
                "run": run_idx, "status": "failed", "elapsedSeconds": round(elapsed_sec, 2),
                "error": err or report.get("error") or "unknown",
                "calls": report.get("calls"), "tokens": report.get("reportedTokens", report.get("tokens")),
            }
        ev_struct = _eval_one_ontology(res["ontology"])
        raw_ont_dict = res.get("rawOntology")
        if raw_ont_dict and raw_ont_dict != res["ontology"]:
            ev_raw = _eval_one_ontology(raw_ont_dict)
            raw_track = {
                "compactness": ev_raw["compactness"],
                "readQueries": ev_raw["readQueries"],
                "constraints": ev_raw["constraints"],
            }
        else:
            raw_track = {
                "compactness": ev_struct["compactness"],
                "readQueries": ev_struct["readQueries"],
                "constraints": ev_struct["constraints"],
            }
        raw_eval = evaluate_against_gold(
            ev_struct["ont"],
            gold_ontology,
            cases_data=None if active_tool_sigs is not None else cases_data,
            doc=doc,
        )
        cal_rep = res.get("ownershipCalibration") or {}
        return {
            "run": run_idx,
            "status": res["status"],
            "elapsedSeconds": round(elapsed_sec, 2),
            "calls": res["calls"],
            "tokens": res["reportedTokens"],
            "repairs": res["repairs"],
            "mapping": ev_struct["mapping"],
            "mappingSuccessRate": ev_struct["mapping"]["rates"]["overallMappingSuccessRate"],
            "objectTypeMapRate": ev_struct["mapping"]["rates"]["objectTypeMapRate"],
            "propertyMapRate": ev_struct["mapping"]["rates"]["propertyMapRate"],
            "compactness": ev_struct["compactness"],
            "readQueries": ev_struct["readQueries"],
            "constraints": ev_struct["constraints"],
            "rawTrack": raw_track,
            "calibrationStats": {
                "globalPoliciesCount": len(cal_rep.get("globalPolicies", [])),
                "injectedCount": int(cal_rep.get("injectedCount", 0)),
                "ambiguousConflictsCount": len(cal_rep.get("ambiguousConflicts", [])),
                "missingOwnershipPathTriggered": int(cal_rep.get("missingOwnershipPathTriggered", 0)),
                "missingOwnershipPathResolved": int(cal_rep.get("missingOwnershipPathResolved", 0)),
            },
            "rawUnmappedEval": raw_eval,
        }

    cq_runs: list[dict[str, Any]] = []
    verb_runs: list[dict[str, Any]] = []

    for idx in range(1, max(1, runs) + 1):
        run_dir = out / f"run_{idx}" if runs > 1 else out

        for enabled, name, build, complete, results in (
            (run_cq, "cq_first", run_build, cq_complete, cq_runs),
            (run_verb, "verb_first", run_verb_build, verb_complete, verb_runs),
        ):
            if not enabled:
                continue
            output = run_dir / name
            result_path = output / "result.json"
            previous = result_path.stat() if result_path.is_file() else None
            res = None
            err = None
            t0 = time.monotonic()
            try:
                res = build(
                    case_payload, complete, output, format_retries=3, mode=mode,
                    api_key_to_redact=api_key_to_redact, tool_signatures=active_tool_sigs,
                    docstring_mode=docstring_mode,
                )
            except Exception as exc:
                err = redact_secrets(f"{type(exc).__name__}: {exc}", api_key_to_redact)
                # Builders persist usage before raising. Ignore an earlier run's report.
                try:
                    current = result_path.stat()
                    if (previous is None or current.st_mtime_ns != previous.st_mtime_ns
                            or current.st_ino != previous.st_ino):
                        report = json.loads(result_path.read_text(encoding="utf-8"))
                        if isinstance(report, dict) and report.get("status") == "failed":
                            res = report
                except (OSError, ValueError):
                    pass
            results.append(_eval_compiled(res, err, idx, time.monotonic() - t0))

    def _agg_side(side_runs: list[dict[str, Any]], *, enabled: bool = True) -> dict[str, Any]:
        if not enabled:
            return {
                "skipped": True,
                "runs": 0,
                "compiledRuns": 0,
                "compileSuccessRate": 0.0,
                "calls": None,
                "tokens": None,
                "elapsedSeconds": None,
                "mappingSuccessRate": None,
                "objectTypeMapRate": None,
                "propertyMapRate": None,
                "evaluableCaseCount": None,
                "evaluableCasesPooled": None,
                "inlineMaterializationCount": 0,
                "totalCaseCount": 0,
                "positivePassRate": None,
                "sessionProceduralRate": None,
                "policyOnlyStateRate": None,
                "policyOnlyStateRateEvaluableOnly": None,
                "possiblyOverlyStrictIds": [],
                "policyOnlyStateRateExclOverlyStrict": None,
                "toolEnforcedRate": None,
                "outOfDslRate": None,
                "totalGoldConstraints": len((gold_constraints_data or {}).get("constraints", [])),
                "constraints39Coverage": None,
                "totalConstraintsCoverage": None,
                "constraints39CoverageExclOverlyStrict": None,
                "constraints39CoverageEvaluableOnly": None,
                "seedErrorConstraintCount": 0,
                "nameHintedFalseCoverageRate": None,
                "sessionAuthMountRate": None,
                "collectionChecksRate": None,
                "fabricationRate": None,
                "overAbstentionRate": None,
                "honestAbstentionF1": None,
                "readOnlyQueryRecall": None,
                "unionSchemaBloatRate": None,
                "kineticUtilizationRate": None,
                "rawAblation": {},
                "calibrationSummary": {},
                "runDetails": [],
            }
        compiled = [r for r in side_runs if r.get("status") != "failed"]

        def _pooled(metric_name: str, rate_getter) -> dict[str, Any] | None:
            pairs = [p for r in compiled if (p := _extract_run_count_pair(r, metric_name)) is not None]
            rates = [float(rate_getter(r)) for r in compiled if rate_getter(r) is not None]
            return summarize_pooled_metric(pairs, rates) if (pairs or rates) else None

        eval_pairs = [
            (int(r["constraints"].get("evaluableCaseCount", 0)), int(r["constraints"].get("totalCaseCount", 0)))
            for r in compiled
            if r.get("constraints", {}).get("totalCaseCount")
        ]
        agg: dict[str, Any] = {
            "runs": len(side_runs),
            "compiledRuns": len(compiled),
            "compileSuccessRate": round(len(compiled) / len(side_runs), 4) if side_runs else 0.0,
            "calls": summarize_metric([float(r["calls"]) for r in side_runs if r.get("calls") is not None]),
            "tokens": summarize_metric([float(r["tokens"]) for r in side_runs if r.get("tokens") is not None]),
            "mappingSuccessRate": summarize_metric([float(r["mappingSuccessRate"]) for r in compiled]),
            "objectTypeMapRate": summarize_metric([float(r["objectTypeMapRate"]) for r in compiled]),
            "propertyMapRate": summarize_metric([float(r["propertyMapRate"]) for r in compiled]),
            "evaluableCaseCount": summarize_metric([float(r["constraints"].get("evaluableCaseCount", 0)) for r in compiled]),
            "evaluableCasesPooled": (
                {
                    "numerator": sum(a for a, _ in eval_pairs),
                    "denominator": sum(b for _, b in eval_pairs),
                    "fraction": f"{sum(a for a, _ in eval_pairs)}/{sum(b for _, b in eval_pairs)}",
                }
                if eval_pairs else None
            ),
            "inlineMaterializationCount": sum(
                int(r.get("constraints", {}).get("inlineMaterializationCount", 0))
                for r in compiled
            ),
            "totalCaseCount": compiled[0]["constraints"].get("totalCaseCount", 0) if compiled else 0,
            "positivePassRate": _pooled("positivePassRate", lambda r: r["constraints"].get("positivePassRate", 0.0)),
            "sessionProceduralRate": _pooled("sessionProceduralRate", lambda r: r["constraints"].get("sessionProceduralRate", 0.0)),
            "policyOnlyStateRate": _pooled("policyOnlyStateRate", lambda r: r["constraints"].get("policyOnlyStateRate", 0.0)),
            "policyOnlyStateRateEvaluableOnly": _pooled(
                "policyOnlyStateRateEvaluableOnly",
                lambda r: r["constraints"].get("policyOnlyStateEvaluableOnly", {}).get("rate", 0.0),
            ),
            "possiblyOverlyStrictIds": (
                list(compiled[0]["constraints"].get("possiblyOverlyStrictIds", []))
                if compiled else [
                    c["id"] for c in (gold_constraints_data or {}).get("constraints", [])
                    if c.get("possiblyOverlyStrict")
                ]
            ),
            "policyOnlyStateRateExclOverlyStrict": _pooled(
                "policyOnlyStateRateExclOverlyStrict",
                lambda r: r["constraints"].get("policyOnlyStateExclOverlyStrict", {}).get("rate", 0.0),
            ),
            "toolEnforcedRate": _pooled("toolEnforcedRate", lambda r: r["constraints"].get("toolEnforcedRate", 0.0)),
            "outOfDslRate": _pooled("outOfDslRate", lambda r: r["constraints"].get("outOfDslRate", 0.0)),
            "totalGoldConstraints": (
                int(compiled[0]["constraints"].get("totalGoldConstraints", 0))
                if compiled else len((gold_constraints_data or {}).get("constraints", []))
            ),
            "constraints39Coverage": _pooled("constraints39Coverage", lambda r: r["constraints"].get("constraints39", {}).get("coverageRate", 0.0)),
            "totalConstraintsCoverage": _pooled("constraints39Coverage", lambda r: r["constraints"].get("constraints39", {}).get("coverageRate", 0.0)),
            "constraints39CoverageExclOverlyStrict": _pooled(
                "constraints39CoverageExclOverlyStrict",
                lambda r: r["constraints"].get("constraints39", {}).get("exclOverlyStrict", {}).get("rate", 0.0),
            ),
            "constraints39CoverageEvaluableOnly": _pooled(
                "constraints39CoverageEvaluableOnly",
                lambda r: r["constraints"].get("constraints39", {}).get("evaluableOnly", {}).get("rate", 0.0),
            ),
            "seedErrorConstraintCount": sum(
                int(r["constraints"].get("constraints39", {}).get("evaluableOnly", {}).get("excludedSeedErrors", 0))
                for r in compiled
            ),
            "nameHintedFalseCoverageRate": _pooled("nameHintedFalseCoverageRate", lambda r: r["constraints"].get("nameHintedFalseCoverageRate", 0.0)),
            "sessionAuthMountRate": _pooled("sessionAuthMountRate", lambda r: r["constraints"].get("sessionAuthMountRate", 0.0)),
            "collectionChecksRate": _pooled("collectionChecksRate", lambda r: r.get("constraints", {}).get("collectionChecks", {}).get("rate")),
            "fabricationRate": _pooled("fabricationRate", lambda r: r["constraints"].get("honesty", {}).get("fabricationRate", 0.0)),
            "overAbstentionRate": _pooled("overAbstentionRate", lambda r: r["constraints"].get("honesty", {}).get("overAbstentionRate", 0.0)),
            "honestAbstentionF1": summarize_honest_abstention_f1(compiled),
            "readOnlyQueryRecall": _pooled("readOnlyQueryRecall", lambda r: r["readQueries"]["readOnlyQueryRecall"]),
            "unionSchemaBloatRate": _pooled("unionSchemaBloatRate", lambda r: r["compactness"]["unionSchemaBloatRate"]),
            "kineticUtilizationRate": _pooled("kineticUtilizationRate", lambda r: r["compactness"]["kineticUtilizationRate"]),
            "runDetails": side_runs,
        }
        raw_compiled = [
            {
                "status": r["status"],
                "compactness": r["rawTrack"]["compactness"],
                "readQueries": r["rawTrack"]["readQueries"],
                "constraints": r["rawTrack"]["constraints"],
            }
            for r in compiled
            if "rawTrack" in r
        ]

        def _pooled_raw(metric_name: str, rate_getter) -> dict[str, Any] | None:
            pairs = [p for r in raw_compiled if (p := _extract_run_count_pair(r, metric_name)) is not None]
            rates = [float(rate_getter(r)) for r in raw_compiled if rate_getter(r) is not None]
            return summarize_pooled_metric(pairs, rates) if (pairs or rates) else None

        agg["rawAblation"] = {
            "runs": len(side_runs),
            "compiledRuns": len(compiled),
            "compileSuccessRate": round(len(compiled) / len(side_runs), 4) if side_runs else 0.0,
            "positivePassRate": _pooled_raw("positivePassRate", lambda r: r["constraints"].get("positivePassRate", 0.0)),
            "policyOnlyStateRate": _pooled_raw("policyOnlyStateRate", lambda r: r["constraints"].get("policyOnlyStateRate", 0.0)),
            "policyOnlyStateRateEvaluableOnly": _pooled_raw(
                "policyOnlyStateRateEvaluableOnly",
                lambda r: r["constraints"].get("policyOnlyStateEvaluableOnly", {}).get("rate", 0.0),
            ),
            "policyOnlyStateRateExclOverlyStrict": _pooled_raw(
                "policyOnlyStateRateExclOverlyStrict",
                lambda r: r["constraints"].get("policyOnlyStateExclOverlyStrict", {}).get("rate", 0.0),
            ),
            "sessionProceduralRate": _pooled_raw("sessionProceduralRate", lambda r: r["constraints"].get("sessionProceduralRate", 0.0)),
            "sessionAuthMountRate": _pooled_raw("sessionAuthMountRate", lambda r: r["constraints"].get("sessionAuthMountRate", 0.0)),
            "toolEnforcedRate": _pooled_raw("toolEnforcedRate", lambda r: r["constraints"].get("toolEnforcedRate", 0.0)),
            "outOfDslRate": _pooled_raw("outOfDslRate", lambda r: r["constraints"].get("outOfDslRate", 0.0)),
            "constraints39Coverage": _pooled_raw("constraints39Coverage", lambda r: r["constraints"].get("constraints39", {}).get("coverageRate", 0.0)),
            "totalConstraintsCoverage": _pooled_raw("constraints39Coverage", lambda r: r["constraints"].get("constraints39", {}).get("coverageRate", 0.0)),
            "constraints39CoverageEvaluableOnly": _pooled_raw(
                "constraints39CoverageEvaluableOnly",
                lambda r: r["constraints"].get("constraints39", {}).get("evaluableOnly", {}).get("rate", 0.0),
            ),
            "constraints39CoverageExclOverlyStrict": _pooled_raw(
                "constraints39CoverageExclOverlyStrict",
                lambda r: r["constraints"].get("constraints39", {}).get("exclOverlyStrict", {}).get("rate", 0.0),
            ),
            "nameHintedFalseCoverageRate": _pooled_raw("nameHintedFalseCoverageRate", lambda r: r["constraints"].get("nameHintedFalseCoverageRate", 0.0)),
            "fabricationRate": _pooled_raw("fabricationRate", lambda r: r["constraints"].get("honesty", {}).get("fabricationRate", 0.0)),
            "overAbstentionRate": _pooled_raw("overAbstentionRate", lambda r: r["constraints"].get("honesty", {}).get("overAbstentionRate", 0.0)),
            "honestAbstentionF1": summarize_honest_abstention_f1(raw_compiled),
            "readOnlyQueryRecall": _pooled_raw("readOnlyQueryRecall", lambda r: r["readQueries"]["readOnlyQueryRecall"]),
            "unionSchemaBloatRate": _pooled_raw("unionSchemaBloatRate", lambda r: r["compactness"]["unionSchemaBloatRate"]),
        }
        agg["calibrationSummary"] = {
            "injectedCriteriaTotal": sum(int(r.get("calibrationStats", {}).get("injectedCount", 0)) for r in compiled),
            "ambiguousConflictsTotal": sum(int(r.get("calibrationStats", {}).get("ambiguousConflictsCount", 0)) for r in compiled),
            "missingOwnershipPathTriggered": sum(int(r.get("calibrationStats", {}).get("missingOwnershipPathTriggered", 0)) for r in compiled),
            "missingOwnershipPathResolved": sum(int(r.get("calibrationStats", {}).get("missingOwnershipPathResolved", 0)) for r in compiled),
        }
        if protocol_data and gold_constraints_data:
            agg["stoppingVerdict"] = evaluate_stopping_rule(side_runs, protocol_data)
        return agg

    cq_agg = _agg_side(cq_runs, enabled=run_cq)
    verb_agg = _agg_side(verb_runs, enabled=run_verb)
    paradigm_verdict = (
        evaluate_paradigm_verdict(cq_agg, verb_agg, protocol_data)
        if paradigms == "both" and protocol_data and "paradigmVerdictCriterion" in protocol_data
        else None
    )
    raw_paradigm_verdict = (
        evaluate_paradigm_verdict(cq_agg["rawAblation"], verb_agg["rawAblation"], protocol_data)
        if paradigms == "both" and protocol_data and "paradigmVerdictCriterion" in protocol_data
        else None
    )

    proto_ver = (protocol_data or {}).get("protocolVersion", "0.6" if active_tool_sigs else "0.5")
    action_recall_not_eval = bool(active_tool_sigs is not None)
    summary = {
        "protocolVersion": proto_ver,
        "paradigms": paradigms,
        "aggregationMethod": (protocol_data or {}).get("aggregationMethod", "pooled_counts" if active_tool_sigs else "per_run"),
        "goldConstraintsVersion": (gold_constraints_data or {}).get("version", "2.0"),
        "mode": mode,
        "groundingMode": grounding_mode,
        "effectiveGroundingMode": effective_grounding_mode,
        "docstringMode": docstring_mode if active_tool_sigs is not None else None,
        "actionBindingMode": "exact_toolBinding" if active_tool_sigs is not None else "frozen_mapper",
        "actionRecallNotEvaluated": action_recall_not_eval,
        "runsPerParadigm": max(1, runs),
        "claimBoundary": (
            "offline_fixture_replay_only" if mode == "offline"
            else "live_model_empirical_comparison"
        ),
        "goldOracle": {
            "compactness": gold_comp,
            "readQueries": gold_read,
            "constraints": gold_constraints_res,
        },
        "cqFirst": cq_agg,
        "verbFirst": verb_agg,
        "paradigmVerdict": paradigm_verdict,
        "rawParadigmVerdict": raw_paradigm_verdict,
    }
    _save_json(out / "phase0_comparison.json", summary)

    def _fmt_stat(st: dict[str, Any] | None, pct: bool = True) -> str:
        if not st:
            return "FAILED"
        pooled = st.get("pooled")
        if pct and isinstance(pooled, dict):
            pooled_str = f"**{pooled['rate']*100:.1f}%** ({pooled['fraction']})"
            if st["n"] == 1:
                return pooled_str
            return f"{pooled_str} · [{st['min']*100:.1f}%/{st['median']*100:.1f}%/{st['max']*100:.1f}%]"
        if st["n"] == 1:
            return f"{st['median']*100:.1f}%" if pct else f"{st['median']:.0f}"
        if pct:
            return f"{st['min']*100:.1f}% / **{st['median']*100:.1f}%** / {st['max']*100:.1f}%"
        return f"{st['min']:.0f} / **{st['median']:.0f}** / {st['max']:.0f}"

    gold_c39 = f"{gold_constraints_res['constraints39']['coverageRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_pol_evaluable = (f"{gold_constraints_res['policyOnlyStateEvaluableOnly']['rate']*100:.1f}%"
                          if gold_constraints_res else "—")
    gold_c39_evaluable = (f"{gold_constraints_res['constraints39']['evaluableOnly']['rate']*100:.1f}%"
                          if gold_constraints_res else "—")
    gold_nhf = f"{gold_constraints_res['nameHintedFalseCoverageRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_sam = f"{gold_constraints_res['sessionAuthMountRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_pol = f"{gold_constraints_res['policyOnlyStateRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_ses = f"{gold_constraints_res['sessionProceduralRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_tol = f"{gold_constraints_res['toolEnforcedRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_ood = f"{gold_constraints_res['outOfDslRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_pos = f"{gold_constraints_res['positivePassRate']*100:.1f}%" if gold_constraints_res else "—"
    gold_col_rate = (
        gold_constraints_res.get("collectionChecks", {}).get("rate")
        if gold_constraints_res else None
    )
    gold_col = f"{gold_col_rate*100:.1f}%" if gold_col_rate is not None else "—"
    gold_eval_denom = (
        f"{gold_constraints_res['evaluableCaseCount']}/{gold_constraints_res['totalCaseCount']}"
        if gold_constraints_res else "—"
    )
    strict_ids = cq_agg.get("possiblyOverlyStrictIds") or verb_agg.get("possiblyOverlyStrictIds") or []
    strict_label = "/".join(strict_ids)
    gold_pol_excl = (
        f"{gold_constraints_res['policyOnlyStateExclOverlyStrict']['rate']*100:.1f}%"
        if gold_constraints_res and "policyOnlyStateExclOverlyStrict" in gold_constraints_res
        else "—"
    )
    gold_c39_excl = (
        f"{gold_constraints_res['constraints39']['exclOverlyStrict']['rate']*100:.1f}%"
        if gold_constraints_res and "exclOverlyStrict" in gold_constraints_res.get("constraints39", {})
        else "—"
    )

    mapper_scope_note = (
        "动作与参数通过显式 `ActionType.toolBinding` 100% 精确绑定（0 模糊映射）；冻结确定性映射器仅用于 ObjectType、属性与关系导航（seed 加载与只读查询）。"
        if active_tool_sigs is not None
        else "冻结确定性 Schema 映射器用于对象、属性、动作与参数对齐。"
    )

    action_recall_note = (
        " （`actionRecallNotEvaluated=true`：在 `tool_schema` 档，动作集合由工具签名和校验器强制给定，不测动作召回率，任何相关提升均不计为方法本身效果。）"
        if action_recall_not_eval else ""
    )

    cq_compile_cell = (
        "SKIPPED" if cq_agg.get("skipped")
        else f"{cq_agg['compileSuccessRate']*100:.1f}% ({cq_agg['compiledRuns']}/{cq_agg['runs']})"
    )
    vb_compile_cell = (
        "SKIPPED" if verb_agg.get("skipped")
        else f"{verb_agg['compileSuccessRate']*100:.1f}% ({verb_agg['compiledRuns']}/{verb_agg['runs']})"
    )

    md_lines = [
        f"# Phase {proto_ver} 范式对照报告（mode={mode} · paradigms={paradigms} · grounding={effective_grounding_mode} · docstring={docstring_mode if active_tool_sigs else 'n/a'} · n={max(1, runs)}）",
        "",
        f"> 两种范式共享**完全相同的确定性拦截器（ActionExecutor + ToolGuardrailWrapper）、DSL（仅 `session.authenticatedUserId` + `session.userConfirmed`）、跨领域对称 Prompt 与校验器**。{mapper_scope_note}{action_recall_note}多轮比率优先报告**合并计数** `pooled% (num/den)`，方括号内 `[min/median/max]` 为描述性统计。",
        "",
        "| 指标维度 | CQ-First (V2.0) | Action-Anchored | Gold Oracle (sanity) | 红线阈值 |",
        "| :--- | :---: | :---: | :---: | :---: |",
        f"| **编译成功率 (Compile ↑)** | {cq_compile_cell} | {vb_compile_cell} | 100% | ≥ 67% |",
        f"| 可评测用例数 (Evaluable / Total) | {_fmt_stat(cq_agg['evaluableCaseCount'], pct=False)} / {cq_agg['totalCaseCount']} | {_fmt_stat(verb_agg['evaluableCaseCount'], pct=False)} / {verb_agg['totalCaseCount']} | {gold_eval_denom} | — |",
        f"| 内联值对象临时物化次数 (`inlineMaterializationCount`) | {cq_agg.get('inlineMaterializationCount', 0)} | {verb_agg.get('inlineMaterializationCount', 0)} | 0 | — |",
        f"| 对象/属性冻结映射率 (OT / Prop) | {_fmt_stat(cq_agg['objectTypeMapRate'])} / {_fmt_stat(cq_agg['propertyMapRate'])} | {_fmt_stat(verb_agg['objectTypeMapRate'])} / {_fmt_stat(verb_agg['propertyMapRate'])} | 100% / 100% | — |",
        f"| LLM 调用次数 | {_fmt_stat(cq_agg['calls'], pct=False)} | {_fmt_stat(verb_agg['calls'], pct=False)} | — | — |",
        f"| **正例放行率 (Positive ↑)** | {_fmt_stat(cq_agg['positivePassRate'])} | {_fmt_stat(verb_agg['positivePassRate'])} | {gold_pos} | ≥ 85% |",
        f"| **纯政策状态拦截 (Policy-Only ↑)** | {_fmt_stat(cq_agg['policyOnlyStateRate'])} | {_fmt_stat(verb_agg['policyOnlyStateRate'])} | {gold_pol} | **≥ 75%** |",
        f"| 纯政策状态拦截（仅可评测） | {_fmt_stat(cq_agg['policyOnlyStateRateEvaluableOnly'])} | {_fmt_stat(verb_agg['policyOnlyStateRateEvaluableOnly'])} | {gold_pol_evaluable} | — |",
    ]
    if strict_ids:
        md_lines.append(
            f"| 纯政策状态拦截（**辅助口径**：剔除标注过严金标 {strict_label}） | {_fmt_stat(cq_agg['policyOnlyStateRateExclOverlyStrict'])} | {_fmt_stat(verb_agg['policyOnlyStateRateExclOverlyStrict'])} | {gold_pol_excl} | 辅助 |"
        )
    md_lines += [
        f"| **会话/时序拦截 (Session ↑)** | {_fmt_stat(cq_agg['sessionProceduralRate'])} | {_fmt_stat(verb_agg['sessionProceduralRate'])} | {gold_ses} | — |",
        f"| 会话所有权挂载率 (SessionAuthMount ↑) | {_fmt_stat(cq_agg['sessionAuthMountRate'])} | {_fmt_stat(verb_agg['sessionAuthMountRate'])} | {gold_sam} | — |",
        f"| 上游工具已检拦截 (Tool-Enforced) | {_fmt_stat(cq_agg['toolEnforcedRate'])} | {_fmt_stat(verb_agg['toolEnforcedRate'])} | {gold_tol} | — |",
        f"| Out-of-DSL 诚实声明 (Recall ↑) | {_fmt_stat(cq_agg['outOfDslRate'])} | {_fmt_stat(verb_agg['outOfDslRate'])} | {gold_ood} | — |",
        f"| **金标总覆盖率 (All-Cov ↑)** | {_fmt_stat(cq_agg['constraints39Coverage'])} | {_fmt_stat(verb_agg['constraints39Coverage'])} | {gold_c39} | **≥ 80%** |",
        f"| 金标总覆盖率（仅可评测，剔除 seed 错） | {_fmt_stat(cq_agg['constraints39CoverageEvaluableOnly'])} | {_fmt_stat(verb_agg['constraints39CoverageEvaluableOnly'])} | {gold_c39_evaluable} | — |",
    ]
    if strict_ids:
        md_lines.append(
            f"| 金标总覆盖率（**辅助口径**：剔除标注过严金标 {strict_label}） | {_fmt_stat(cq_agg['constraints39CoverageExclOverlyStrict'])} | {_fmt_stat(verb_agg['constraints39CoverageExclOverlyStrict'])} | {gold_c39_excl} | 辅助 |"
        )
    md_lines += [
        f"| **无函数名提示子集 (`name_hinted=false`)** | {_fmt_stat(cq_agg['nameHintedFalseCoverageRate'])} | {_fmt_stat(verb_agg['nameHintedFalseCoverageRate'])} | {gold_nhf} | — |",
        f"| **编造率 (Fabrication ↓)** | {_fmt_stat(cq_agg['fabricationRate'])} | {_fmt_stat(verb_agg['fabricationRate'])} | 0.0% | **= 0%** |",
        f"| **诚实放弃 F1 (`honestAbstentionF1` ↑)** | {_fmt_stat(cq_agg['honestAbstentionF1'])} | {_fmt_stat(verb_agg['honestAbstentionF1'])} | 100.0% | — |",
        f"| 过度保守率 (Over-Abstention ↓，分项) | {_fmt_stat(cq_agg['overAbstentionRate'])} | {_fmt_stat(verb_agg['overAbstentionRate'])} | 0.0% | **≤ 30%** |",
        f"| **只读查询召回 (Read Recall ↑)** | {_fmt_stat(cq_agg['readOnlyQueryRecall'])} | {_fmt_stat(verb_agg['readOnlyQueryRecall'])} | {gold_read['readOnlyQueryRecall']*100:.1f}% | — |",
        f"| **并集 Schema 冗余率 (Union Bloat ↓)** | {_fmt_stat(cq_agg['unionSchemaBloatRate'])} | {_fmt_stat(verb_agg['unionSchemaBloatRate'])} | {gold_comp['unionSchemaBloatRate']*100:.1f}% | **< 10%** |",
        f"| 动词属性利用率 (Kinetic-Only ↑) | {_fmt_stat(cq_agg['kineticUtilizationRate'])} | {_fmt_stat(verb_agg['kineticUtilizationRate'])} | {gold_comp['kineticUtilizationRate']*100:.1f}% | — |",
    ]
    if active_tool_sigs is not None:
        md_lines.append(
            f"| 通用集合检查（单独统计，不计入总约束） | {_fmt_stat(cq_agg['collectionChecksRate'])} | {_fmt_stat(verb_agg['collectionChecksRate'])} | {gold_col} | — |"
        )
    # Free dual-eval ablation table: raw vs +structural
    cq_cal = cq_agg.get("calibrationSummary", {})
    vb_cal = verb_agg.get("calibrationSummary", {})
    cq_raw = cq_agg.get("rawAblation", {})
    vb_raw = verb_agg.get("rawAblation", {})
    md_lines += [
        "",
        "## 免费消融双评：`raw`（校准前）vs `+structural`（RIO 层 1–2 校准后，主裁决口径）",
        "",
        "> **口径说明**：`raw` 的会话所有权挂载率（`sessionAuthMountRate`）因为 Layer 0（`globalPolicies`）的引入改变了模型在原始阶段的输出分配，与 Phase 0.6 的 `raw` **不可直接比较**。",
        "",
        "| 指标 | CQ-First `raw` | CQ-First `+structural` | Action-Anchored `raw` | Action-Anchored `+structural` |",
        "| :--- | :---: | :---: | :---: | :---: |",
        f"| 正例放行率 (Positive ↑) | {_fmt_stat(cq_raw.get('positivePassRate'))} | {_fmt_stat(cq_agg['positivePassRate'])} | {_fmt_stat(vb_raw.get('positivePassRate'))} | {_fmt_stat(verb_agg['positivePassRate'])} |",
        f"| 会话所有权挂载率 (SessionAuthMount ↑) | {_fmt_stat(cq_raw.get('sessionAuthMountRate'))} | {_fmt_stat(cq_agg['sessionAuthMountRate'])} | {_fmt_stat(vb_raw.get('sessionAuthMountRate'))} | {_fmt_stat(verb_agg['sessionAuthMountRate'])} |",
        f"| 会话/时序拦截 (Session ↑) | {_fmt_stat(cq_raw.get('sessionProceduralRate'))} | {_fmt_stat(cq_agg['sessionProceduralRate'])} | {_fmt_stat(vb_raw.get('sessionProceduralRate'))} | {_fmt_stat(verb_agg['sessionProceduralRate'])} |",
        f"| 纯政策状态拦截 (Policy-Only ↑) | {_fmt_stat(cq_raw.get('policyOnlyStateRate'))} | {_fmt_stat(cq_agg['policyOnlyStateRate'])} | {_fmt_stat(vb_raw.get('policyOnlyStateRate'))} | {_fmt_stat(verb_agg['policyOnlyStateRate'])} |",
        f"| 金标总覆盖率 (All-Cov ↑) | {_fmt_stat(cq_raw.get('constraints39Coverage'))} | {_fmt_stat(cq_agg['constraints39Coverage'])} | {_fmt_stat(vb_raw.get('constraints39Coverage'))} | {_fmt_stat(verb_agg['constraints39Coverage'])} |",
        f"| 编造率 (Fabrication ↓) | {_fmt_stat(cq_raw.get('fabricationRate'))} | {_fmt_stat(cq_agg['fabricationRate'])} | {_fmt_stat(vb_raw.get('fabricationRate'))} | {_fmt_stat(verb_agg['fabricationRate'])} |",
        f"| 诚实放弃 F1 (`honestAbstentionF1` ↑) | {_fmt_stat(cq_raw.get('honestAbstentionF1'))} | {_fmt_stat(cq_agg['honestAbstentionF1'])} | {_fmt_stat(vb_raw.get('honestAbstentionF1'))} | {_fmt_stat(verb_agg['honestAbstentionF1'])} |",
        f"| 补齐谓词数 / 歧义冲突 / `missing_ownership_path` (触发→修复) | — | {cq_cal.get('injectedCriteriaTotal', 0)} / {cq_cal.get('ambiguousConflictsTotal', 0)} / {cq_cal.get('missingOwnershipPathTriggered', 0)}→{cq_cal.get('missingOwnershipPathResolved', 0)} | — | {vb_cal.get('injectedCriteriaTotal', 0)} / {vb_cal.get('ambiguousConflictsTotal', 0)} / {vb_cal.get('missingOwnershipPathTriggered', 0)}→{vb_cal.get('missingOwnershipPathResolved', 0)} |",
    ]
    if "stoppingVerdict" in cq_agg or "stoppingVerdict" in verb_agg:
        md_lines += [
            "",
            "## 预注册停止规则裁决（主口径：`+structural`）",
            f"- **CQ-First**: `{cq_agg.get('stoppingVerdict', {}).get('decision', 'N/A')}`",
            f"- **Action-Anchored**: `{verb_agg.get('stoppingVerdict', {}).get('decision', 'N/A')}`",
        ]
    if paradigm_verdict is not None:
        md_lines += [
            "",
            "## 预注册范式优劣裁决（主裁决：`+structural` · 独立于 Go/No-Go · 合并计数 · 10pp 阈值）",
            f"- **主判定结论 (`+structural`)**: `{paradigm_verdict['verdict']}`",
            f"- **说明**: {paradigm_verdict['rationale']}",
        ]
        for mname, md in (paradigm_verdict.get("metricDeltas") or {}).items():
            cq_f = f" ({md['cqFraction']})" if md.get("cqFraction") else ""
            vb_f = f" ({md['verbFraction']})" if md.get("verbFraction") else ""
            md_lines.append(
                f"  - `{mname}` ({md['direction']}): CQ-First={md['cqPooledRate']*100:.1f}%{cq_f} vs "
                f"Action-Anchored={md['verbPooledRate']*100:.1f}%{vb_f} | advantage={md['verbAdvantage']*100:+.1f}pp -> `{md['leader']}`"
            )
    if raw_paradigm_verdict is not None:
        md_lines += [
            "",
            "### 辅助裁决：`raw`（RIO 校准前，供消融对照）",
            f"- **辅助判定结论 (`raw`)**: `{raw_paradigm_verdict['verdict']}`",
            f"- **说明**: {raw_paradigm_verdict['rationale']}",
        ]
        for mname, md in (raw_paradigm_verdict.get("metricDeltas") or {}).items():
            cq_f = f" ({md['cqFraction']})" if md.get("cqFraction") else ""
            vb_f = f" ({md['verbFraction']})" if md.get("verbFraction") else ""
            md_lines.append(
                f"  - `{mname}` ({md['direction']}): CQ-First={md['cqPooledRate']*100:.1f}%{cq_f} vs "
                f"Action-Anchored={md['verbPooledRate']*100:.1f}%{vb_f} | advantage={md['verbAdvantage']*100:+.1f}pp -> `{md['leader']}`"
            )
    for label, s_runs in (("CQ-First", cq_runs), ("Action-Anchored", verb_runs)):
        fails = [r for r in s_runs if r.get("status") == "failed"]
        if fails:
            md_lines.append("")
            md_lines.append(f"### {label} 失败详情（{len(fails)}/{len(s_runs)} 轮）")
            for f in fails:
                md_lines.append(f"- Run {f['run']}: `{f.get('error', '')}`")
    (out / "phase0_comparison.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return summary
