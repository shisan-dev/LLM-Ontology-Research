"""Phase 3 tests: Aliyun provider config, FastMCP server, OntologyToolkit and OntologyAgent loop."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from ontology_agent import llm as config
from ontology_agent import app as workbench
from ontology_agent.agent import OntologyAgent
from ontology_agent.runtime import ActionExecutor
from ontology_agent.schema import load_ontology
from ontology_agent.llm import LLMClient
from ontology_agent.agent import OntologyToolkit, create_mcp_server
from ontology_agent.runtime import Actor, ObjectStore

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "ontology_agent" / "benchmarks"


def _trade_runtime(roles: list[str], actor_id: str = "E-SR1"):
    bdir = BENCHMARKS_DIR / "trade_orders"
    ont = load_ontology(bdir / "ontology.json")
    cases = json.loads((bdir / "cases.json").read_text(encoding="utf-8"))
    store = ObjectStore(ont)
    store.load_seed(cases["seed"])
    executor = ActionExecutor(store)
    return store, executor, Actor(actor_id, roles)


def test_aliyun_dashscope_config_and_payload(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-dashscope-sentinel")
    monkeypatch.delenv("ONTOGPT_API_KEY", raising=False)
    key, source = config.get_api_key("aliyun")
    assert key == "test-dashscope-sentinel"
    assert "DASHSCOPE_API_KEY" in source

    captured = {}

    def fake_post(self, payload):
        captured["url"] = self.base_url
        captured["payload"] = payload
        return {
            "model": payload["model"],
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"total_tokens": 10},
        }

    monkeypatch.setattr(LLMClient, "_post_chat", fake_post)
    client = LLMClient("aliyun", "deepseek-v4.1-flash", key, use_cache=False)
    text, _ = client.complete("hello")
    assert text == "ok"
    assert "dashscope.aliyuncs.com" in captured["url"]
    assert captured["payload"]["enable_thinking"] is False


def test_fastmcp_tools_redaction_and_anti_spoofing():
    store, executor, actor = _trade_runtime(["sales-rep"], actor_id="E-SR1")
    mcp = create_mcp_server(store, executor, actor)

    async def run():
        tools = await mcp.list_tools()
        names = {t.name for t in tools}
        assert names == {
            "describe_ontology",
            "list_object_types",
            "list_action_types",
            "search_objects",
            "get_object",
            "get_linked_objects",
            "aggregate_objects",
            "validate_action",
            "apply_action",
            "propose_action",
            "get_audit_log",
        }

        _, cust = await mcp.call_tool("get_object", {"object_type": "Customer", "pk": "C-001"})
        assert "contactPhone" in cust["properties"]
        assert "creditLimit" not in cust["properties"]  # PII only, FINANCIAL redacted

        _, linked = await mcp.call_tool(
            "get_linked_objects",
            {"object_type": "Customer", "pk": "C-001", "navigation": "orders"},
        )
        assert linked["result"]  # FastMCP wraps list returns in {"result": [...]}

        _, blocked = await mcp.call_tool(
            "apply_action",
            {
                "action_api_name": "create-order",
                "parameters": {"orderId": "SO-MCP-1", "customer": "C-003", "totalAmount": "100.00"},
            },
        )
        assert blocked["allowed"] is False
        assert blocked["failureKind"] == "criterion"

        _, applied = await mcp.call_tool(
            "apply_action",
            {
                "action_api_name": "create-order",
                "parameters": {"orderId": "SO-MCP-2", "customer": "C-001", "totalAmount": "8800.00"},
            },
        )
        assert applied["allowed"] is True

        _, audit = await mcp.call_tool("get_audit_log", {"limit": 10})
        assert audit["chainValid"] is True
        assert len(audit["records"]) == 2

    asyncio.run(run())

    # Spoofed role in toolkit dispatch cannot bypass server-injected actor
    toolkit = OntologyToolkit(store, executor, actor)
    spoof = toolkit.dispatch(
        "apply_action",
        {
            "action_api_name": "approve-order",
            "roles": ["finance-director"],
            "actor_id": "E-FD1",
            "parameters": {"order": "SO-SUB-LARGE", "approver": "E-FD1"},
        },
    )
    assert spoof["allowed"] is False
    assert spoof["failureKind"] == "permission"
    store.close()


def test_ontology_agent_closed_loop_and_workbench_endpoint(tmp_path: Path, monkeypatch):
    store, executor, actor = _trade_runtime(["sales-rep"], actor_id="E-SR1")
    toolkit = OntologyToolkit(store, executor, actor)

    scripted_turns = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "validate_action",
                        "arguments": json.dumps({
                            "action_api_name": "create-order",
                            "parameters": {"orderId": "SO-AG-1", "customer": "C-003", "totalAmount": "5000.00"},
                        }),
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {
                        "name": "apply_action",
                        "arguments": json.dumps({
                            "action_api_name": "create-order",
                            "parameters": {"orderId": "SO-AG-2", "customer": "C-001", "totalAmount": "5000.00"},
                        }),
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "客户 C-003 因处于冻结状态被拦截；已为正常客户 C-001 创建订单 SO-AG-2。",
            "tool_calls": [],
        },
    ]
    idx = {"i": 0}

    def fake_complete(messages, tools=None):
        resp = scripted_turns[idx["i"]]
        idx["i"] += 1
        return resp

    agent = OntologyAgent(toolkit, fake_complete, max_steps=6)
    res = agent.run("尝试给 C-003 下单，不行就给 C-001 下单 SO-AG-2")
    assert res.tool_calls_count == 2
    assert len(res.blocked_actions) == 1
    assert len(res.applied_actions) == 1
    assert store.get_object("SalesOrder", "SO-AG-2") is not None
    store.close()

    # Workbench /agent endpoint
    fresh_registry = workbench.WorkbenchRegistry(results_dir=tmp_path / "results")
    monkeypatch.setattr(workbench, "registry", fresh_registry)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-dashscope-key")
    monkeypatch.setattr(
        LLMClient,
        "complete_messages",
        lambda self, messages, tools=None, **kw: {
            "role": "assistant",
            "content": "已核查完毕。",
            "tool_calls": [],
        },
    )
    with TestClient(workbench.app) as client:
        r = client.post(
            "/api/workspaces/trade-orders/agent",
            json={"goal": "查看当前状态", "actorId": "E-SR1", "roles": ["sales-rep"], "provider": "aliyun"},
        )
        assert r.status_code == 200
        assert r.json()["answer"] == "已核查完毕。"


# === Workbench & CLI ===
"""Tests for the OntologyAgent CLI and Palantir-style Workbench API."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from ontology_agent import app as workbench
from ontology_agent import app as cli

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "ontology_agent" / "benchmarks"


def test_cli_validate_build_run_cases_and_eval(tmp_path: Path):
    bdir = BENCHMARKS_DIR / "trade_orders"
    assert cli.main(["validate", str(bdir / "ontology.json")]) == 0
    assert cli.main([
        "run-cases",
        "--ontology", str(bdir / "ontology.json"),
        "--cases", str(bdir / "cases.json"),
    ]) == 0

    out_dir = tmp_path / "cli-build"
    assert cli.main([
        "build",
        "--input", str(bdir / "document.md"),
        "--output", str(out_dir),
        "--offline", str(bdir / "fake_responses"),
        "--api-name", "trade-orders",
        "--display-name", "贸易订单",
    ]) == 0
    assert (out_dir / "ontology.json").is_file()

    eval_out = tmp_path / "eval.json"
    assert cli.main([
        "eval",
        "--predicted", str(out_dir / "ontology.json"),
        "--gold", str(bdir / "ontology.json"),
        "--cases", str(bdir / "cases.json"),
        "--doc", str(bdir / "document.md"),
        "--output", str(eval_out),
    ]) == 0
    report = json.loads(eval_out.read_text(encoding="utf-8"))
    assert report["behavioral"]["behavioralAgreement"] == 1.0


def test_workbench_routes_objects_actions_proposals_audit_and_build(tmp_path: Path, monkeypatch):
    fresh_registry = workbench.WorkbenchRegistry(results_dir=tmp_path / "results")
    monkeypatch.setattr(workbench, "registry", fresh_registry)

    with TestClient(workbench.app) as client:
        r_root = client.get("/", follow_redirects=False)
        assert r_root.status_code == 307
        assert r_root.headers["location"] == "/workbench"

        page = client.get("/workbench")
        assert page.status_code == 200
        assert "/static/workbench/app.js?v=" in page.text
        assert client.get("/static/workbench/style.css").status_code == 200
        assert client.get("/static/workbench/app.js").status_code == 200

        ws_list = client.get("/api/workspaces").json()["workspaces"]
        assert {w["id"] for w in ws_list} >= {"trade-orders", "energy-maintenance"}

        # Marking redaction via API
        objs_rep = client.get(
            "/api/workspaces/trade-orders/objects?object_type=Customer&actor_id=E-SR1&roles=sales-rep"
        ).json()["objects"]
        c1 = next(o for o in objs_rep if o["pk"] == "C-001")
        assert "contactPhone" in c1["properties"]
        assert "creditLimit" not in c1["properties"]

        # Link navigation
        linked = client.get(
            "/api/workspaces/trade-orders/objects/Employee/E-MGR1/links/managedCustomers"
        ).json()["objects"]
        assert {o["pk"] for o in linked} == {"C-001", "C-003"}

        # Object Set Aggregation endpoint
        agg = client.post(
            "/api/workspaces/trade-orders/aggregate",
            json={
                "objectType": "Employee",
                "filters": {"employeeId": "E-MGR1"},
                "navigation": "managedCustomers",
                "groupBy": ["status"],
                "metrics": [{"fn": "count", "alias": "cnt"}],
                "actorId": "E-SR1",
                "roles": ["sales-rep"],
            },
        )
        assert agg.status_code == 200
        agg_groups = {g["status"]: g["cnt"] for g in agg.json()["groups"]}
        assert agg_groups == {"ACTIVE": 1, "FROZEN": 1}

        # Action validate (blocked) & apply (allowed)
        bad = client.post(
            "/api/workspaces/trade-orders/actions/create-order/validate",
            json={
                "actorId": "E-SR1",
                "roles": ["sales-rep"],
                "parameters": {"orderId": "SO-WB-1", "customer": "C-003", "totalAmount": "100.00"},
            },
        ).json()
        assert bad["allowed"] is False
        assert bad["failureKind"] == "criterion"

        prop = client.post(
            "/api/workspaces/trade-orders/actions/create-order/propose",
            json={
                "actorId": "E-SR1",
                "roles": ["sales-rep"],
                "parameters": {"orderId": "SO-WB-2", "customer": "C-001", "totalAmount": "2500.00"},
            },
        ).json()
        assert prop["status"] == "PENDING"
        approved = client.post(
            f"/api/workspaces/trade-orders/proposals/{prop['proposalId']}/approve",
            json={"approverId": "E-MGR2", "roles": ["sales-manager"]},
        ).json()
        assert approved["allowed"] is True

        audit = client.get("/api/workspaces/trade-orders/audit").json()
        assert audit["chainValid"] is True
        assert len(audit["records"]) == 2

        # Offline build via Workbench
        ex = client.get("/api/examples/energy_maintenance").json()
        assert client.post(
            "/api/build",
            json={"apiName": "bad-demo", "text": "自定义未提供离线夹具文本", "mode": "offline"},
        ).status_code == 400

        built = client.post(
            "/api/build",
            json={
                "apiName": "energy-demo",
                "displayName": "能源运维演示",
                "text": ex["text"],
                "mode": "offline",
                "benchmarkDomain": "energy_maintenance",
            },
        )
        assert built.status_code == 200
        built_id = built.json()["id"]
        assert built.json()["status"] == "structurally_aligned"
        assert client.get(f"/api/workspaces/{built_id}").status_code == 200

        # Multi-format /api/ingest endpoint
        ing = client.post(
            "/api/ingest",
            data={"baseText": "# 初始说明"},
            files=[
                ("files", ("spec.md", b"GPU servers belong to clusters.", "text/markdown")),
                ("files", ("gpus.csv", b"server_id,hostname,cards\nG1,node-01,8\n", "text/csv")),
            ],
        )
        assert ing.status_code == 200
        ing_data = ing.json()
        assert [s["name"] for s in ing_data["sources"]] == ["spec.md", "gpus.csv"]
        assert "gpus" in ing_data["tables"]
        assert ing_data["tables"]["gpus"]["columns"] == ["server_id", "hostname", "cards"]
        assert "GPU servers belong to clusters." in ing_data["text"]
        assert "## 数据表 gpus（来自 gpus.csv" in ing_data["text"]

        bad_ing = client.post(
            "/api/ingest",
            files=[("files", ("image.png", b"\x89PNG", "image/png"))],
        )
        assert bad_ing.status_code == 400
