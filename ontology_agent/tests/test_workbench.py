"""Tests for the OntologyAgent CLI and Palantir-style Workbench API."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from ontology_agent import cli, workbench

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
