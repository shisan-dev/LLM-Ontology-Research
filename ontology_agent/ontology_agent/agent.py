"""Layer 5 — Shared OntologyToolkit, Official FastMCP Server, and Closed-Loop OntologyAgent."""
from __future__ import annotations

from .runtime import ActionExecutor, Actor, ObjectStore, StorageError
from .schema import load_ontology

# === Shared OntologyToolkit & FastMCP Server ===
import json
from pathlib import Path
from typing import Any



class OntologyToolkit:
    """Bounded, governance-enforced tool surface shared by MCP and OntologyAgent.

    ``actor`` is injected from the server/session configuration and is never
    accepted as a tool parameter from the caller or model.
    """

    def __init__(self, store: ObjectStore, executor: ActionExecutor, actor: Actor):
        self.store = store
        self.executor = executor
        self.actor = actor

    def describe_ontology(self) -> dict[str, Any]:
        ont = self.store.ontology
        return {
            "apiName": ont.api_name,
            "displayName": ont.display_name,
            "description": ont.description,
            "version": ont.version,
            "actor": {"id": self.actor.id, "roles": list(self.actor.roles)},
            "objectTypes": [
                {
                    "apiName": o.api_name,
                    "displayName": o.display_name,
                    "primaryKey": o.primary_key,
                    "viewable": self.store.can_view_object_type(self.actor, o.api_name),
                }
                for o in ont.object_types
            ],
            "linkTypes": [
                {
                    "apiName": l.api_name,
                    "source": l.source_object_type,
                    "target": l.target_object_type,
                    "cardinality": l.cardinality,
                    "forwardName": l.forward_name,
                    "reverseName": l.reverse_name,
                }
                for l in ont.link_types
            ],
            "actionTypes": [
                {
                    "apiName": a.api_name,
                    "displayName": a.display_name,
                    "applicable": self.store.can_apply_action(self.actor, a.api_name),
                }
                for a in ont.action_types
            ],
        }

    def list_object_types(self) -> list[dict[str, Any]]:
        out = []
        for ot in self.store.ontology.object_types:
            if not self.store.can_view_object_type(self.actor, ot.api_name):
                continue
            out.append({
                "apiName": ot.api_name,
                "displayName": ot.display_name,
                "primaryKey": ot.primary_key,
                "titleProperty": ot.title_property,
                "properties": {
                    k: {
                        "displayName": p.display_name,
                        "dataType": p.data_type,
                        "required": p.required,
                        "readable": self.store.can_view_property(self.actor, ot.api_name, k),
                    }
                    for k, p in ot.properties.items()
                },
                "navigations": list(self.store.index.navigations.get(ot.api_name, {}).keys()),
            })
        return out

    def list_action_types(self) -> list[dict[str, Any]]:
        out = []
        for at in self.store.ontology.action_types:
            out.append({
                "apiName": at.api_name,
                "displayName": at.display_name,
                "description": at.description,
                "applicable": self.store.can_apply_action(self.actor, at.api_name),
                "parameters": {
                    pid: {
                        "displayName": p.display_name,
                        "dataType": p.data_type,
                        "required": p.required,
                        "allowedValues": p.allowed_values,
                    }
                    for pid, p in at.parameters.items()
                },
                "submissionCriteria": [
                    {"criterionId": sc.criterion_id, "failureMessage": sc.failure_message}
                    for sc in at.submission_criteria
                ],
                "unformalizedCriteria": [u.text for u in at.unformalized_criteria],
            })
        return out

    def search_objects(
        self,
        object_type: str,
        keyword: str = "",
        filters: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        try:
            q = self.store.query(object_type, actor=self.actor)
            if filters:
                q = q.filter(**filters)
            if keyword:
                q = q.search(keyword)
            return [inst.to_dict() for inst in q.limit(max(1, min(limit, 100))).all()]
        except (StorageError, PermissionError) as e:
            return [{"error": str(e)}]

    def get_object(self, object_type: str, pk: str) -> dict[str, Any]:
        try:
            inst = self.store.get_object(object_type, pk, actor=self.actor)
        except StorageError as e:
            return {"error": str(e)}
        if inst is None:
            return {"error": f"未找到 {object_type}({pk}) 或当前角色无权查看"}
        return inst.to_dict()

    def get_linked_objects(
        self, object_type: str, pk: str, navigation: str
    ) -> list[dict[str, Any]]:
        try:
            items = self.store.get_linked_objects(object_type, pk, navigation, actor=self.actor)
            return [inst.to_dict() for inst in items]
        except StorageError as e:
            return [{"error": str(e)}]

    def aggregate_objects(
        self,
        object_type: str,
        *,
        metrics: list[dict[str, Any]] | None = None,
        group_by: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        navigation: str | None = None,
    ) -> dict[str, Any]:
        try:
            q = self.store.query(object_type, actor=self.actor)
            if filters:
                q = q.filter(**filters)
            if navigation:
                q = q.navigate(navigation)
            return q.aggregate(metrics=metrics, group_by=group_by)
        except (StorageError, PermissionError) as e:
            return {"error": str(e)}

    def validate_action(
        self, action_api_name: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        return self.executor.validate_action(action_api_name, parameters, self.actor).to_dict()

    def apply_action(
        self,
        action_api_name: str,
        parameters: dict[str, Any],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        return self.executor.apply_action(
            action_api_name, parameters, self.actor, request_id=request_id
        ).to_dict()

    def propose_action(
        self, action_api_name: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        return self.executor.propose_action(action_api_name, parameters, self.actor)

    def get_audit_log(self, limit: int = 20) -> dict[str, Any]:
        ok, errs = self.executor.verify_audit_chain()
        records = [r.to_dict() for r in self.executor.get_audit_log(limit=max(1, min(limit, 100)))]
        return {"chainValid": ok, "chainErrors": errs, "records": records}

    # ------------------------------------------------------------------
    # OpenAI tool-calling schema & dispatcher (for OntologyAgent)
    # ------------------------------------------------------------------
    def openai_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "describe_ontology",
                    "description": "获取当前三层本体概览（对象类型、关系、可执行动作及当前用户角色）。",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_object_types",
                    "description": "查看当前角色可访问的 ObjectType、属性与关系导航名。",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_action_types",
                    "description": "查看所有 ActionType 的参数定义、提交条件与未形式化规则。",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "search_objects",
                    "description": "按对象类型、关键字或精确字段过滤查询对象实例（受 Marking 权限脱敏保护）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "object_type": {"type": "string", "description": "ObjectType apiName"},
                            "keyword": {"type": "string", "description": "可选搜索关键字"},
                            "filters": {"type": "object", "description": "可选精确过滤 {属性: 值}"},
                            "limit": {"type": "integer", "description": "最大返回条数，默认 20"},
                        },
                        "required": ["object_type"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_object",
                    "description": "按主键读取单个对象详情（受 Marking 权限脱敏保护）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "object_type": {"type": "string"},
                            "pk": {"type": "string"},
                        },
                        "required": ["object_type", "pk"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_linked_objects",
                    "description": "沿 LinkType 导航名查询关联对象。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "object_type": {"type": "string"},
                            "pk": {"type": "string"},
                            "navigation": {"type": "string"},
                        },
                        "required": ["object_type", "pk", "navigation"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "aggregate_objects",
                    "description": "对 ObjectType（或经 navigation 关联跳转后的对象集）执行 count/sum/avg/min/max 与 group_by 聚合分析（受 Marking 权限保护）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "object_type": {"type": "string"},
                            "filters": {"type": "object", "description": "可选精确过滤 {属性: 值}"},
                            "navigation": {"type": "string", "description": "可选先沿该关系导航到关联对象集再聚合"},
                            "group_by": {"type": "array", "items": {"type": "string"}},
                            "metrics": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "fn": {"type": "string", "enum": ["count", "sum", "avg", "min", "max"]},
                                        "property": {"type": "string"},
                                        "alias": {"type": "string"},
                                    },
                                },
                            },
                        },
                        "required": ["object_type"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "validate_action",
                    "description": "Dry-Run 预检某个 Action，返回参数校验与每条提交条件的通过/拦截原因，不改数据库。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action_api_name": {"type": "string"},
                            "parameters": {"type": "object"},
                        },
                        "required": ["action_api_name", "parameters"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "apply_action",
                    "description": "执行 Action 写回状态（受角色权限、提交条件与事务原子性保护，并写入审计链）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action_api_name": {"type": "string"},
                            "parameters": {"type": "object"},
                            "request_id": {"type": "string"},
                        },
                        "required": ["action_api_name", "parameters"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "propose_action",
                    "description": "创建一个待人工审批的 Action 提议（不直接改写状态，供工作台人工批准后执行）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action_api_name": {"type": "string"},
                            "parameters": {"type": "object"},
                        },
                        "required": ["action_api_name", "parameters"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_audit_log",
                    "description": "查看审计日志及 SHA-256 哈希链校验结果。",
                    "parameters": {
                        "type": "object",
                        "properties": {"limit": {"type": "integer"}},
                        "required": [],
                    },
                },
            },
        ]

    def dispatch(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        args = dict(arguments or {})
        # Strip any spoofed actor/roles if an adversarial caller attempts to pass them
        args.pop("actor", None)
        args.pop("actor_id", None)
        args.pop("roles", None)
        handlers = {
            "describe_ontology": lambda: self.describe_ontology(),
            "list_object_types": lambda: self.list_object_types(),
            "list_action_types": lambda: self.list_action_types(),
            "search_objects": lambda: self.search_objects(
                args["object_type"],
                keyword=args.get("keyword", ""),
                filters=args.get("filters"),
                limit=args.get("limit", 20),
            ),
            "get_object": lambda: self.get_object(args["object_type"], str(args["pk"])),
            "get_linked_objects": lambda: self.get_linked_objects(
                args["object_type"], str(args["pk"]), args["navigation"]
            ),
            "aggregate_objects": lambda: self.aggregate_objects(
                args["object_type"],
                metrics=args.get("metrics"),
                group_by=args.get("group_by"),
                filters=args.get("filters"),
                navigation=args.get("navigation"),
            ),
            "validate_action": lambda: self.validate_action(
                args["action_api_name"], args.get("parameters") or {}
            ),
            "apply_action": lambda: self.apply_action(
                args["action_api_name"],
                args.get("parameters") or {},
                request_id=args.get("request_id"),
            ),
            "propose_action": lambda: self.propose_action(
                args["action_api_name"], args.get("parameters") or {}
            ),
            "get_audit_log": lambda: self.get_audit_log(limit=args.get("limit", 20)),
        }
        if name not in handlers:
            return {"error": f"未知工具 {name}"}
        return handlers[name]()


def create_mcp_server(
    store: ObjectStore,
    executor: ActionExecutor,
    actor: Actor,
    *,
    name: str | None = None,
):
    """Build an official FastMCP server exposing the 10 OntologyAgent tools."""
    from mcp.server.fastmcp import FastMCP

    toolkit = OntologyToolkit(store, executor, actor)
    mcp = FastMCP(name or f"ontology-agent-{store.ontology.api_name}")

    @mcp.tool()
    def describe_ontology() -> dict[str, Any]:
        """Describe the loaded three-layer ontology and current caller identity."""
        return toolkit.describe_ontology()

    @mcp.tool()
    def list_object_types() -> list[dict[str, Any]]:
        """List ObjectTypes, properties and navigations visible to the current role."""
        return toolkit.list_object_types()

    @mcp.tool()
    def list_action_types() -> list[dict[str, Any]]:
        """List ActionTypes with parameters, submission criteria and unformalized rules."""
        return toolkit.list_action_types()

    @mcp.tool()
    def search_objects(
        object_type: str,
        keyword: str = "",
        filters: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search ObjectInstances with Role/Marking redaction."""
        return toolkit.search_objects(object_type, keyword=keyword, filters=filters, limit=limit)

    @mcp.tool()
    def get_object(object_type: str, pk: str) -> dict[str, Any]:
        """Get a single ObjectInstance by primary key with Role/Marking redaction."""
        return toolkit.get_object(object_type, pk)

    @mcp.tool()
    def get_linked_objects(object_type: str, pk: str, navigation: str) -> list[dict[str, Any]]:
        """Navigate along a LinkType from an ObjectInstance."""
        return toolkit.get_linked_objects(object_type, pk, navigation)

    @mcp.tool()
    def aggregate_objects(
        object_type: str,
        metrics: list[dict[str, Any]] | None = None,
        group_by: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        navigation: str | None = None,
    ) -> dict[str, Any]:
        """Compute count/sum/avg/min/max and groupBy over an ObjectSet (with optional Search Around navigation)."""
        return toolkit.aggregate_objects(
            object_type,
            metrics=metrics,
            group_by=group_by,
            filters=filters,
            navigation=navigation,
        )

    @mcp.tool()
    def validate_action(action_api_name: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Dry-run an ActionType against submission criteria without mutating state."""
        return toolkit.validate_action(action_api_name, parameters)

    @mcp.tool()
    def apply_action(
        action_api_name: str,
        parameters: dict[str, Any],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute an ActionType atomically if role and submission criteria pass."""
        return toolkit.apply_action(action_api_name, parameters, request_id=request_id)

    @mcp.tool()
    def propose_action(action_api_name: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Create a human-approval proposal without mutating state yet."""
        return toolkit.propose_action(action_api_name, parameters)

    @mcp.tool()
    def get_audit_log(limit: int = 20) -> dict[str, Any]:
        """Return recent audit log records and SHA-256 chain verification."""
        return toolkit.get_audit_log(limit=limit)

    return mcp


def run_stdio_server(
    ontology_path: Path,
    *,
    db_path: str | Path = ":memory:",
    seed_path: Path | None = None,
    actor_id: str = "agent",
    roles: list[str] | None = None,
) -> None:
    ont = load_ontology(ontology_path)
    store = ObjectStore(ont, db_path)
    if seed_path is not None:
        data = json.loads(Path(seed_path).read_text(encoding="utf-8"))
        store.load_seed(data.get("seed", data))
    executor = ActionExecutor(store)
    actor = Actor(actor_id, roles or [])
    mcp = create_mcp_server(store, executor, actor)
    mcp.run(transport="stdio")


# === Multi-Step Tool-Calling OntologyAgent ===
import json
from dataclasses import dataclass, field
from typing import Any, Callable



@dataclass
class AgentRunResult:
    answer: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    tool_calls_count: int = 0
    applied_actions: list[dict[str, Any]] = field(default_factory=list)
    blocked_actions: list[dict[str, Any]] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    reached_max_steps: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "steps": list(self.steps),
            "toolCallsCount": self.tool_calls_count,
            "appliedActions": list(self.applied_actions),
            "blockedActions": list(self.blocked_actions),
            "proposals": list(self.proposals),
            "reachedMaxSteps": self.reached_max_steps,
        }


class OntologyAgent:
    """Autonomous tool-using agent operating exclusively through OntologyToolkit."""

    def __init__(
        self,
        toolkit: OntologyToolkit,
        complete_messages_fn: Callable[..., dict[str, Any]],
        *,
        max_steps: int = 8,
    ):
        self.toolkit = toolkit
        self.complete_messages = complete_messages_fn
        self.max_steps = max_steps

    def run(self, user_goal: str) -> AgentRunResult:
        overview = self.toolkit.describe_ontology()
        system_prompt = (
            "你是运行在 Palantir 风格三层本体上的 OntologyAgent。\n"
            "规则：\n"
            "1. 只能通过提供的工具读取对象、沿关系导航、预检或执行 Action，绝不编造数据或跳过规则。\n"
            "2. 修改状态前先查询相关对象并用 validate_action 预检；如果被角色权限或提交条件拦截，如实向用户解释具体拦截原因。\n"
            "3. 若目标 Action 存在需要人工审批的未形式化规则（unformalizedCriteria），优先使用 propose_action 提交审批提议。\n"
            f"当前本体概览：{json.dumps(overview, ensure_ascii=False)}"
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_goal},
        ]
        tools = self.toolkit.openai_tools()
        steps: list[dict[str, Any]] = []
        applied: list[dict[str, Any]] = []
        blocked: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        tool_calls_count = 0

        for step_idx in range(1, self.max_steps + 1):
            assistant = self.complete_messages(messages, tools=tools)
            tcalls = assistant.get("tool_calls") or []
            content = assistant.get("content") or ""

            if not tcalls:
                steps.append({"step": step_idx, "assistant": content, "toolCalls": []})
                return AgentRunResult(
                    answer=content,
                    steps=steps,
                    tool_calls_count=tool_calls_count,
                    applied_actions=applied,
                    blocked_actions=blocked,
                    proposals=proposals,
                )

            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": tcalls,
            })
            step_records: list[dict[str, Any]] = []
            for tc in tcalls:
                tool_calls_count += 1
                fn = tc.get("function") or {}
                name = fn.get("name", "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    args = {}
                result = self.toolkit.dispatch(name, args)

                if name == "apply_action" and isinstance(result, dict):
                    if result.get("allowed"):
                        applied.append(result)
                    else:
                        blocked.append(result)
                elif name == "validate_action" and isinstance(result, dict) and not result.get("allowed"):
                    blocked.append(result)
                elif name == "propose_action" and isinstance(result, dict) and result.get("proposalId"):
                    proposals.append(result)

                step_records.append({"name": name, "arguments": args, "result": result})
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id", f"call_{tool_calls_count}"),
                    "content": json.dumps(result, ensure_ascii=False),
                })

            steps.append({"step": step_idx, "assistant": content, "toolCalls": step_records})

        return AgentRunResult(
            answer="达到最大推理步数限制，已停止执行。",
            steps=steps,
            tool_calls_count=tool_calls_count,
            applied_actions=applied,
            blocked_actions=blocked,
            proposals=proposals,
            reached_max_steps=True,
        )
