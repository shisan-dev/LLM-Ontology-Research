"""MCP Server (FastMCP) & shared OntologyToolkit with server-injected Actor."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .executor import ActionExecutor
from .io import load_ontology
from .storage import Actor, ObjectStore, StorageError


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
