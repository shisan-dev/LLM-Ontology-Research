"""Phase 1 runtime tests: ObjectStore, OntologyQuery, RuleEvaluator, ActionExecutor, Governance."""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest

from ontology_agent.runtime import ActionExecutor
from ontology_agent.schema import load_ontology, ontology_from_data, ontology_to_data
from ontology_agent.runtime import (Actor, ConflictError, DataSourceBinding,
                                    ObjectStore, PermissionDeniedError,
                                    SchemaEvolutionError)

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "ontology_agent" / "benchmarks"


def _load_cases(domain: str):
    ont = load_ontology(BENCHMARKS_DIR / domain / "ontology.json")
    cases = json.loads((BENCHMARKS_DIR / domain / "cases.json").read_text(encoding="utf-8"))
    return ont, cases


def _collect_all_action_cases():
    items = []
    for domain in ("trade_orders", "energy_maintenance"):
        _, data = _load_cases(domain)
        for case in data["actionCases"]:
            items.append(pytest.param(domain, case, id=f"{domain}:{case['caseId']}"))
    return items


@pytest.mark.parametrize("domain,case", _collect_all_action_cases())
def test_all_benchmark_action_cases(domain: str, case: dict):
    ont, data = _load_cases(domain)
    store = ObjectStore(ont)
    store.load_seed(data["seed"])
    executor = ActionExecutor(store)

    def snapshot():
        objs = [
            (r["object_type"], r["pk"], r["properties_json"], r["version"])
            for r in store.conn.execute(
                "SELECT object_type, pk, properties_json, version FROM objects ORDER BY object_type, pk"
            ).fetchall()
        ]
        lnks = [
            (r["link_type"], r["source_pk"], r["target_pk"])
            for r in store.conn.execute(
                "SELECT link_type, source_pk, target_pk FROM links ORDER BY link_type, source_pk, target_pk"
            ).fetchall()
        ]
        return objs, lnks

    before = snapshot()
    actor = Actor(case["actor"]["id"], case["actor"]["roles"])
    res = executor.apply_action(case["action"], case["parameters"], actor)

    assert res.allowed is case["expectAllowed"], (
        f"{case['caseId']} 期望 allowed={case['expectAllowed']}，实际 errors={res.errors}"
    )
    if case["expectAllowed"]:
        assert res.edits, f"{case['caseId']} 允许执行但无状态变更"
    else:
        assert res.failure_kind == case.get("expectFailureKind"), res
        if "expectFailedCriterion" in case:
            failed_ids = [f.criterion_id for f in res.failed_criteria]
            assert case["expectFailedCriterion"] in failed_ids, (
                f"{case['caseId']} 期望失败条件 {case['expectFailedCriterion']}，实际 {failed_ids}"
            )
        # Zero dirty writes on failure
        assert snapshot() == before

    ok_chain, chain_errs = executor.verify_audit_chain()
    assert ok_chain, chain_errs
    assert len(executor.get_audit_log()) == 1
    store.close()


def test_multihop_query_and_filtering():
    ont, data = _load_cases("trade_orders")
    store = ObjectStore(ont)
    store.load_seed(data["seed"])

    # Employee(E-MGR1) -> managedCustomers -> orders -> lines
    mgr_lines = (
        store.query("Employee")
        .filter(employeeId="E-MGR1")
        .navigate("managedCustomers")
        .navigate("orders")
        .navigate("lines")
        .all()
    )
    assert {l.pk for l in mgr_lines} == {"OL-1", "OL-2", "OL-3"}

    # Numeric decimal comparison (not lexicographical!)
    big_orders = (
        store.query("SalesOrder")
        .where("totalAmount", "gt", "90000")
        .where("status", "eq", "SUBMITTED")
        .pks()
    )
    assert set(big_orders) == {"SO-SUB-SMALL", "SO-SUB-LARGE"}

    assert store.query("Customer").search("盛达").first().pk == "C-002"
    assert store.query("SalesOrder").limit(3).count() == 3

    # Energy domain multi-hop: PowerStation(ST-01) -> assets -> alerts
    e_ont, e_data = _load_cases("energy_maintenance")
    e_store = ObjectStore(e_ont)
    e_store.load_seed(e_data["seed"])
    crit_alerts = (
        e_store.query("PowerStation")
        .filter(stationId="ST-01")
        .navigate("assets")
        .navigate("alerts")
        .where("severity", "eq", "CRITICAL")
        .pks()
    )
    assert crit_alerts == ["ALT-OPEN-1"]
    store.close()
    e_store.close()


def test_role_and_marking_redaction():
    ont, data = _load_cases("trade_orders")
    store = ObjectStore(ont)
    store.load_seed(data["seed"])

    sales_rep = Actor("E-SR1", ["sales-rep"])          # holds PII only
    finance_clerk = Actor("E-FC1", ["finance-clerk"])  # holds FINANCIAL only
    keeper = Actor("E-WH1", ["warehouse-keeper"])      # holds no markings, cannot view Employee

    c_rep = store.get_object("Customer", "C-001", actor=sales_rep)
    assert c_rep is not None
    assert "contactPhone" in c_rep.properties
    assert "creditLimit" not in c_rep.properties
    assert "outstandingBalance" not in c_rep.properties

    c_fin = store.get_object("Customer", "C-001", actor=finance_clerk)
    assert c_fin is not None
    assert "creditLimit" in c_fin.properties
    assert "contactPhone" not in c_fin.properties

    c_wh = store.get_object("Customer", "C-001", actor=keeper)
    assert c_wh is not None
    assert "contactPhone" not in c_wh.properties
    assert "creditLimit" not in c_wh.properties
    assert store.get_object("Employee", "E-MGR1", actor=keeper) is None

    with pytest.raises(PermissionDeniedError):
        store.query("Customer", actor=sales_rep).where("creditLimit", "gt", 1000).all()
    store.close()


def test_csv_datasource_binding_import(tmp_path: Path):
    ont, _ = _load_cases("trade_orders")
    store = ObjectStore(ont)

    csv_file = tmp_path / "warehouses.csv"
    with csv_file.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["wh_code", "wh_name", "wh_area"])
        w.writeheader()
        w.writerow({"wh_code": "WH-GZ", "wh_name": "广州南沙仓", "wh_area": "华南"})
        w.writerow({"wh_code": "", "wh_name": "无效仓", "wh_area": "华南"})

    binding = DataSourceBinding.from_v20({
        "class_id": "Warehouse",
        "table": "warehouses",
        "key": "wh_code",
        "fields": {"warehouseId": "wh_code", "name": "wh_name", "region": "wh_area"},
    })
    report = store.import_csv(binding, csv_file)
    assert report["imported"] == 1
    assert len(report["errors"]) == 1
    assert report["errors"][0]["row"] == 2
    assert store.get_object("Warehouse", "WH-GZ").properties["name"] == "广州南沙仓"
    store.close()


def test_idempotency_proposals_locking_evolution_and_audit_tamper(tmp_path: Path):
    ont, data = _load_cases("trade_orders")
    db_file = tmp_path / "runtime.sqlite"
    store = ObjectStore(ont, db_file)
    store.load_seed(data["seed"])
    executor = ActionExecutor(store)

    rep = Actor("E-SR1", ["sales-rep"])
    params = {"orderId": "SO-IDEM-1", "customer": "C-001", "totalAmount": "5000.00"}
    r1 = executor.apply_action("create-order", params, rep, request_id="req-001")
    r2 = executor.apply_action("create-order", params, rep, request_id="req-001")
    assert r1.allowed and r2.allowed
    assert not r1.idempotent_replay and r2.idempotent_replay
    assert len(executor.get_audit_log()) == 1

    r_conflict = executor.apply_action(
        "create-order",
        {"orderId": "SO-IDEM-1", "customer": "C-001", "totalAmount": "9999.00"},
        rep,
        request_id="req-001",
    )
    assert not r_conflict.allowed and r_conflict.failure_kind == "parameter"

    # Human-in-the-loop proposal & approval (e.g. action with unformalized criteria)
    wh = Actor("E-WH1", ["warehouse-keeper"])
    mgr = Actor("E-MGR2", ["sales-manager"])
    blocked = executor.apply_action(
        "ship-order",
        {
            "shipmentId": "SHP-UNF-1",
            "order": "SO-APP-PAID",
            "warehouse": "WH-SH",
            "carrier": "SF",
            "trackingNumber": "SF77889900",
        },
        wh,
        require_unformalized_approval=True,
    )
    assert not blocked.allowed and blocked.failure_kind == "unformalized"

    prop = executor.propose_action(
        "ship-order",
        {
            "shipmentId": "SHP-UNF-1",
            "order": "SO-APP-PAID",
            "warehouse": "WH-SH",
            "carrier": "SF",
            "trackingNumber": "SF77889900",
        },
        wh,
    )
    assert prop["status"] == "PENDING"
    assert store.get_object("Shipment", "SHP-UNF-1") is None
    approved_res = executor.approve_proposal(prop["proposalId"], mgr)
    assert approved_res.allowed
    assert store.get_object("Shipment", "SHP-UNF-1") is not None

    # Optimistic locking conflict
    order = store.get_object("SalesOrder", "SO-DRAFT-EMPTY")
    store.modify_object("SalesOrder", "SO-DRAFT-EMPTY", {"totalAmount": "11000.00"}, expected_version=order.version)
    with pytest.raises(ConflictError):
        store.modify_object("SalesOrder", "SO-DRAFT-EMPTY", {"totalAmount": "12000.00"}, expected_version=order.version)

    # Audit tamper detection
    ok, errs = executor.verify_audit_chain()
    assert ok and not errs
    store.conn.execute("UPDATE audit_log SET prev_hash = 'TAMPERED' WHERE seq = 1")
    ok_after, errs_after = executor.verify_audit_chain()
    assert not ok_after and errs_after
    store.close()

    # Schema evolution: non-breaking addition allowed; breaking removal/change rejected
    raw_ok = copy.deepcopy(ontology_to_data(ont))
    raw_ok["version"] = 2
    raw_ok["objectTypes"][0]["properties"]["remark"] = {"displayName": "备注", "dataType": "string"}
    ont_v2 = ontology_from_data(raw_ok)
    store2 = ObjectStore(ont_v2, db_file)
    store2.close()

    raw_bad = copy.deepcopy(raw_ok)
    del raw_bad["objectTypes"][0]["properties"]["remark"]
    ont_bad = ontology_from_data(raw_bad)
    with pytest.raises(SchemaEvolutionError):
        ObjectStore(ont_bad, db_file)

    raw_bad_req = copy.deepcopy(raw_ok)
    raw_bad_req["objectTypes"][0]["properties"]["taxId"] = {
        "displayName": "税号", "dataType": "string", "required": True
    }
    raw_bad_req["objectTypes"][0]["properties"]["remark"] = {"displayName": "备注", "dataType": "string"}
    ont_bad_req = ontology_from_data(raw_bad_req)
    with pytest.raises(SchemaEvolutionError):
        ObjectStore(ont_bad_req, db_file)


def test_aggregations_declarative_agg_dsl_and_functions_on_objects():
    from decimal import Decimal

    ont, data = _load_cases("trade_orders")
    raw = copy.deepcopy(ontology_to_data(ont))
    # Add an action that uses declarative {"agg": "sum"} in submissionCriteria and {"fn": ...} in propertyMappings
    raw["actionTypes"].append(
        {
            "apiName": "upgrade-customer-vip",
            "displayName": "客户升级 VIP",
            "parameters": {
                "customer": {"displayName": "客户", "dataType": "objectReference<Customer>", "required": True},
            },
            "submissionCriteria": [
                {
                    "criterionId": "approvedOrdersSumAtLeast1000",
                    "condition": {
                        "left": {
                            "agg": "sum",
                            "path": "param.customer.orders",
                            "property": "totalAmount",
                            "where": {"status": "APPROVED"},
                        },
                        "op": "gte",
                        "right": {"const": "1000"},
                    },
                    "failureMessage": "客户已批准订单累计金额不足 1000 元，无法升级 VIP",
                }
            ],
            "rules": [
                {
                    "type": "modify_object",
                    "target": "param.customer",
                    "propertyMappings": {
                        "level": {
                            "fn": "computeNextLevel",
                            "args": ["param.customer.level"],
                            "returnType": "string",
                        }
                    },
                }
            ],
        }
    )
    for r in raw["roles"]:
        if r["roleId"] == "sales-manager":
            r["applicableActionTypes"].append("upgrade-customer-vip")

    upgraded_ont = ontology_from_data(raw)
    store = ObjectStore(upgraded_ont)
    store.load_seed(data["seed"])
    store.register_function("computeNextLevel", lambda _cur: "VIP")
    executor = ActionExecutor(store)

    # 1. Object Set Service-style aggregation (with group_by & Marking redaction check)
    mgr = Actor("E-MGR1", ["sales-manager"])
    rep = Actor("E-SR1", ["sales-rep"])
    agg_res = store.query("SalesOrder", actor=mgr).aggregate(
        group_by=["status"],
        metrics=[
            {"fn": "count", "alias": "orderCount"},
            {"fn": "sum", "property": "totalAmount", "alias": "amountSum"},
        ],
    )
    by_status = {g["status"]: g for g in agg_res["groups"]}
    assert by_status["APPROVED"]["orderCount"] >= 1
    assert Decimal(by_status["APPROVED"]["amountSum"]) > 0

    # sales-rep does not hold FINANCIAL marking -> aggregating Customer.creditLimit is denied
    with pytest.raises(PermissionDeniedError):
        store.query("Customer", actor=rep).aggregate(
            metrics=[{"fn": "sum", "property": "creditLimit"}]
        )

    # 2. Declarative AggExpr + FnCallExpr execution
    # C-001 has an APPROVED order >= 1000 and starts as NORMAL
    assert store.get_object("Customer", "C-001").properties["level"] == "NORMAL"
    res_ok = executor.apply_action("upgrade-customer-vip", {"customer": "C-001"}, mgr)
    assert res_ok.allowed is True
    assert store.get_object("Customer", "C-001").properties["level"] == "VIP"

    # C-003 has no APPROVED orders -> sum is 0 < 1000 -> blocked by AggExpr criterion
    res_blocked = executor.validate_action("upgrade-customer-vip", {"customer": "C-003"}, mgr)
    assert res_blocked.allowed is False
    assert res_blocked.failure_kind == "criterion"
