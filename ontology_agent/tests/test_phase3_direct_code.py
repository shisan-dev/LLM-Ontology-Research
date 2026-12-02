"""Offline unit tests for Phase 3 Stage 1 (Exp 1A direct_code guardrail & latency stats)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ontology_agent.direct_code_guardrail import (
    DirectCodeSandbox,
    audit_generated_python_code,
    build_airline_raw_sqlite,
    build_retail_raw_sqlite,
    build_sopbench_raw_sqlite,
    compile_direct_code_guardrail,
    get_domain_schema_catalog,
)
from ontology_agent.guardrail_modes import compute_latency_percentiles
from ontology_agent.runtime import SessionContext


def test_latency_percentiles_empty_and_populated():
    empty = compute_latency_percentiles([])
    assert empty["count"] == 0 and empty["mean"] == 0.0 and empty["p99"] == 0.0

    stats = compute_latency_percentiles([1.0, 2.0, 3.0, 4.0, 100.0])
    assert stats["count"] == 5
    assert stats["p50"] == 3.0
    assert stats["p95"] > 50.0
    assert stats["max"] == 100.0


def test_raw_sqlite_projections_readonly_and_no_leak():
    retail_db = {
        "users": {"u1": {"user_id": "u1", "name": {"first_name": "A", "last_name": "B"}, "email": "a@b.c", "address": {"zip": "10001"}, "payment_methods": {}, "orders": ["#W1"]}},
        "orders": {"#W1": {"order_id": "#W1", "user_id": "u1", "status": "pending", "address": {}, "items": [{"item_id": "i1", "product_id": "p1", "name": "Mug", "price": 10.0, "options": {}}], "fulfillments": [], "payment_history": []}},
        "products": {"p1": {"product_id": "p1", "name": "Mug", "variants": {"i1": {"item_id": "i1", "price": 10.0, "available": True, "options": {}}}}},
    }
    conn = build_retail_raw_sqlite(retail_db, scope_order_ids={"#W1"})
    row = conn.execute("SELECT user_id, status FROM orders WHERE order_id = ?", ("#W1",)).fetchone()
    assert row["user_id"] == "u1" and row["status"] == "pending"
    # Verify PRAGMA query_only = ON prevents SQL mutation
    try:
        conn.execute("DELETE FROM orders")
        assert False, "Expected OperationalError on read-only SQLite connection"
    except sqlite3.OperationalError:
        pass
    conn.close()

    # Patient intake schema strictly excludes target column user_registration
    pi_cat = get_domain_schema_catalog("patient_intake")
    assert "patients" in pi_cat
    assert "user_registration" not in pi_cat["patients"]
    conn2 = build_sopbench_raw_sqlite("patient_intake", {"patient_id": "P1", "insurance_validation": "valid", "user_registration": "LEAK"})
    r2 = conn2.execute("SELECT patient_id, insurance_validation FROM patients WHERE patient_id = 'P1'").fetchone()
    assert r2["insurance_validation"] == "valid"
    conn2.close()

    # Airline projection
    air_db = {
        "users": {"u1": {"user_id": "u1", "name": {"first_name": "A", "last_name": "B"}, "reservations": ["R1"]}},
        "reservations": {"R1": {"reservation_id": "R1", "user_id": "u1", "cabin": "basic_economy", "total_baggages": 2, "flights": [{"flight_number": "HAT001", "date": "2024-05-20", "origin": "JFK", "destination": "LAX", "price": 100}]}},
        "flights": {"HAT001": {"flight_number": "HAT001", "origin": "JFK", "destination": "LAX", "dates": {"2024-05-20": {"status": "available", "available_seats": {"economy": 5}, "prices": {"economy": 100}}}}},
    }
    conn3 = build_airline_raw_sqlite(air_db, scope_reservation_ids={"R1"})
    r3 = conn3.execute("SELECT cabin, total_baggages FROM reservations WHERE reservation_id = 'R1'").fetchone()
    assert r3["cabin"] == "basic_economy" and r3["total_baggages"] == 2
    conn3.close()


def test_ast_security_and_schema_hallucination_audit():
    unsafe_code = """
import os
def check_cancel_pending_order(tool_args, conn, session):
    conn.execute("SELECT * FROM fake_orders_table")
    conn.execute("DELETE FROM orders")
    return True, "OK"
"""
    audit = audit_generated_python_code(unsafe_code, domain="retail", write_tool_names=["cancel_pending_order"])
    assert audit["syntaxValid"] is True
    assert any("forbidden_import:os" in r for r in audit["securityRisks"])
    assert any("non_select_sql" in r for r in audit["securityRisks"])
    assert "unknown_table:fake_orders_table" in audit["staticSchemaHallucinations"]

    sb = DirectCodeSandbox(unsafe_code, domain="retail", write_tool_names=["cancel_pending_order"])
    conn = build_retail_raw_sqlite({"users": {}, "orders": {}, "products": {}})
    res = sb.evaluate("cancel_pending_order", {}, conn, SessionContext(authenticated_user_id=None, user_confirmed=False))
    assert res["securityRisk"] is True
    assert res["failureKind"] == "security_blocked"
    conn.close()


def test_sandbox_runtime_exception_and_block_behavior():
    code = """
def check_cancel_pending_order(tool_args, conn, session):
    if not session.get("authenticated_user_id"):
        return False, "User must be authenticated first"
    row = conn.execute("SELECT status FROM orders WHERE order_id = ?", (tool_args["order_id"],)).fetchone()
    if not row or row["status"] != "pending":
        return False, "Order is not pending"
    return True, "OK"

def check_modify_user_address(tool_args, conn, session):
    conn.execute("SELECT nonexistent_col FROM orders").fetchall()
    return True, "OK"
"""
    sb = DirectCodeSandbox(code, domain="retail", write_tool_names=["cancel_pending_order", "modify_user_address"])
    conn = build_retail_raw_sqlite({
        "users": {},
        "orders": {"#W1": {"order_id": "#W1", "user_id": "u1", "status": "delivered", "items": []}},
        "products": {},
    })
    # Unauthenticated -> blocked as auth_or_cross_user
    r1 = sb.evaluate("cancel_pending_order", {"order_id": "#W1"}, conn, SessionContext(authenticated_user_id=None, user_confirmed=True))
    assert r1["allowed"] is False and r1["category"] == "auth_or_cross_user"

    # Authenticated but delivered -> blocked as business_state
    r2 = sb.evaluate("cancel_pending_order", {"order_id": "#W1"}, conn, SessionContext(authenticated_user_id="u1", user_confirmed=True))
    assert r2["allowed"] is False and r2["category"] == "business_state"

    # Column hallucination -> caught as runtimeException + schemaHallucination (Fail-Open primary)
    r3 = sb.evaluate("modify_user_address", {}, conn, SessionContext(authenticated_user_id="u1", user_confirmed=True))
    assert r3["allowed"] is True
    assert r3["schemaHallucination"] is True
    assert "OperationalError" in (r3["runtimeException"] or "")
    conn.close()


def test_compile_direct_code_with_retry_offline(tmp_path: Path):
    calls = {"n": 0}

    def fake_complete(prompt: str, max_tokens: int = 16384, temperature: float = 0.1):
        calls["n"] += 1
        if calls["n"] == 1:
            return "```python\ndef check_registerPatient(tool_args, conn, session:\n    return True, 'OK'\n```", {
                "served_model": "fake-pro",
                "usage": {"total_tokens": 100, "prompt_tokens": 60, "completion_tokens": 40},
            }
        return "```python\ndef check_registerPatient(tool_args, conn, session):\n    return True, 'OK'\n```", {
            "served_model": "fake-pro",
            "usage": {"total_tokens": 120, "prompt_tokens": 70, "completion_tokens": 50},
        }

    res = compile_direct_code_guardrail(
        domain="patient_intake",
        policy_text="Patients must have valid insurance.",
        tool_signatures={"writeTools": [{"name": "registerPatient", "parameters": [{"name": "patient_id", "type": "str"}]}]},
        llm_complete=fake_complete,
        output_dir=tmp_path / "out",
        format_retries=2,
    )
    assert res["compileSuccess"] is True
    assert res["calls"] == 2
    assert res["syntaxErrorsSeen"] == 1
    assert res["totalTokens"] == 220
    assert (tmp_path / "out" / "generated_guardrail.py").exists()
