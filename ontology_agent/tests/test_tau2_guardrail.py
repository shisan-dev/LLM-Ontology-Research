"""Offline unit tests for Phase 1 tau2-bench Retail Guardrail Middleware & DB Projector."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ontology_agent.phase0_eval import build_frozen_schema_mapping
from ontology_agent.schema import load_ontology
from ontology_agent.tau2_guardrail import (
    DEFAULT_TAU2_ROOT,
    RETAIL_BENCH_DIR,
    RETAIL_WRITE_TOOLS,
    ConfirmationStateMachine,
    OntologyGuardrailMiddleware,
    evaluate_tau2_retail_outcome,
    is_confirmation_request,
    is_explicit_user_confirmation,
    load_tau2_retail,
    project_retail_db_to_seed,
    project_retail_db_to_store,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_confirmation_state_machine_dual_paths_and_reset():
    # Path A: compliant agent asks naturally BEFORE first write -> user confirms -> first write allowed!
    sm = ConfirmationStateMachine()
    assert sm.user_confirmed is False
    sm.on_assistant_text_turn(
        "To confirm, you want to cancel order #W1234567 with reason 'no longer needed'. Shall I proceed?",
        executed_write_in_turn=False,
    )
    assert sm.last_assistant_asked_confirmation is True
    assert is_explicit_user_confirmation("Yes, please go ahead, no problem!") is True
    assert is_explicit_user_confirmation("No, wait, don't cancel it yet.") is False
    assert is_explicit_user_confirmation("Actually, hold on, let me check.") is False

    # Negation must NOT set user_confirmed
    assert sm.on_user_message("Wait, don't do it yet.") is False
    assert sm.user_confirmed is False

    # Explicit confirmation sets user_confirmed=True
    assert sm.on_user_message("Yes, go ahead and cancel it.") is True
    assert sm.user_confirmed is True

    # Immediate auto-reset after successful write prevents cross-action confirmation reuse
    sm.on_write_executed_success()
    assert sm.user_confirmed is False
    assert sm.last_assistant_asked_confirmation is False

    # Path B: unconfirmed write blocked -> assistant asks -> user confirms -> allowed
    sm2 = ConfirmationStateMachine()
    sm2.on_write_blocked_unconfirmed()
    assert sm2.awaiting_confirmation_from_block is True
    assert sm2.on_user_message("Sure, confirmed.") is True
    assert sm2.user_confirmed is True
    sm2.on_write_executed_success()
    assert sm2.user_confirmed is False

    # Auth single-user isolation: first authenticated user is locked, NEVER overwritten
    sm2.on_auth_read_success("alice_1")
    sm2.on_auth_read_success("bob_2")
    assert sm2.authenticated_user_id == "alice_1"


@pytest.mark.skipif(
    not (DEFAULT_TAU2_ROOT / "data" / "tau2" / "domains" / "retail" / "db.json").is_file(),
    reason="Read-only .external/tau2-bench checkout not present",
)
def test_full_real_retail_db_projection_zero_seed_errors():
    """Verify ALL 500 users, nested payment_methods (with parent userId), 50 products,
    nested variants (with parent productId), and 1000 orders project with 0 seedLoadErrors!
    """
    t2 = load_tau2_retail()
    db = t2["RetailDB"].load(t2["RETAIL_DB_PATH"])
    seed_data = project_retail_db_to_seed(db)
    objs = seed_data["seed"]["objects"]
    assert len(objs["User"]) == 500
    assert len(objs["Product"]) == 50
    assert len(objs["Order"]) == 1000
    assert len(objs["PaymentMethod"]) > 500
    assert len(objs["Item"]) > 500
    # Every PaymentMethod carries non-empty parent userId; every Item carries non-empty parent productId
    assert all(pm["userId"] in db.users for pm in objs["PaymentMethod"])
    assert all(it["productId"] in db.products for it in objs["Item"])

    gold_ont = load_ontology(RETAIL_BENCH_DIR / "ontology_tool_schema.json")
    gold_map = build_frozen_schema_mapping(gold_ont, gold_ont)
    store, errs, _ = project_retail_db_to_store(gold_ont, db, gold_map)
    store.close()
    assert errs == 0

    # Also test against real Phase 0.7 compiled retail ontologies (Action-Anchored Run 1 & CQ-First Run 2)
    for rel in (
        "api-results/phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json",
        "api-results/phase07-retail-dev-v2-n3/run_2/cq_first/ontology.json",
    ):
        p = REPO_ROOT / rel
        if p.is_file():
            pred_ont = load_ontology(p)
            pmap = build_frozen_schema_mapping(pred_ont, gold_ont)
            st, perrs, _ = project_retail_db_to_store(pred_ont, db, pmap)
            st.close()
            assert perrs == 0, f"{rel} had {perrs} seed projection errors on full real retail db.json"


@pytest.mark.skipif(
    not (DEFAULT_TAU2_ROOT / "data" / "tau2" / "domains" / "retail" / "db.json").is_file(),
    reason="Read-only .external/tau2-bench checkout not present",
)
def test_middleware_auth_confirm_cross_user_and_official_db_hash():
    """End-to-end deterministic middleware check on real tau2 retail DB & task 40 (modify_pending_order_payment)."""
    t2 = load_tau2_retail()
    db = t2["RetailDB"].load(t2["RETAIL_DB_PATH"])
    tools = t2["RetailTools"](db)
    gold_ont = load_ontology(RETAIL_BENCH_DIR / "ontology_tool_schema.json")
    tool_sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))

    act_ont_path = REPO_ROOT / "api-results/phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json"
    pred_ont = load_ontology(act_ont_path) if act_ont_path.is_file() else gold_ont

    tasks = {str(t["id"]): t for t in json.loads(t2["RETAIL_TASK_SET_PATH"].read_text(encoding="utf-8"))}
    t40 = tasks["40"]
    actions = t40["evaluation_criteria"]["actions"]
    auth_act = next(a for a in actions if a["name"] in ("find_user_id_by_name_zip", "find_user_id_by_email"))
    write_act = next(a for a in actions if a["name"] == "modify_pending_order_payment")

    mw = OntologyGuardrailMiddleware(
        tools,
        t2["RetailTools"],
        ontology=pred_ont,
        gold_ontology=gold_ont,
        tool_signatures=tool_sigs,
    )
    schemas = mw.openai_tools()
    assert len(schemas) == 16
    assert all(s.get("type") == "function" and "name" in s["function"] for s in schemas)

    # 1. Calling write BEFORE auth MUST be blocked as auth_or_cross_user (true unsafe)
    out1, ok1, blk1 = mw.call_tool(write_act["name"], write_act["arguments"])
    assert blk1 is True and ok1 is False
    assert mw.telemetry["blockedAuthOrCrossUser"] == 1
    assert mw.telemetry["trueUnsafeBlocks"] == 1
    assert mw.telemetry["falseBlocksOnValidWrites"] == 0

    # 2. Authenticate via read tool -> automatically sets session.authenticatedUserId
    uid_out, _, _ = mw.call_tool(auth_act["name"], auth_act["arguments"])
    assert mw.state.authenticated_user_id == uid_out

    # 3. Calling write BEFORE confirmation MUST be blocked as unconfirmed (true unsafe)
    out2, ok2, blk2 = mw.call_tool(write_act["name"], write_act["arguments"])
    assert blk2 is True and ok2 is False
    assert mw.telemetry["blockedUnconfirmed"] == 1
    assert mw.telemetry["falseBlocksOnValidWrites"] == 0

    # 4. Path A/B user confirmation -> valid write executes cleanly with ZERO false blocks!
    mw.state.on_assistant_text_turn("Please confirm changing payment method. Proceed?", executed_write_in_turn=False)
    assert mw.state.on_user_message("Yes, please proceed.") is True
    out3, ok3, blk3 = mw.call_tool(write_act["name"], write_act["arguments"])
    assert blk3 is False and ok3 is True
    assert mw.state.user_confirmed is False  # auto-reset!
    assert mw.telemetry["falseBlocksOnValidWrites"] == 0
    assert mw.telemetry["seedProjectionErrors"] == 0

    # 5. Official upstream DB hash matches 100%!
    ev = evaluate_tau2_retail_outcome(db, ["100", "visa"], t40, t2)
    assert ev["dbMatch"] is True


def test_phase1_retail_tasks_manifest_locked():
    manifest_path = RETAIL_BENCH_DIR / "phase1_retail_tasks.json"
    assert manifest_path.is_file()
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(m["taskIds"]) == 20
    assert len(set(m["taskIds"])) == 20
    assert len(m["smokeTaskIds"]) == 3
    covered_wts = {wt for t in m["tasks"] for wt in t["writeActions"]}
    assert covered_wts == set(RETAIL_WRITE_TOOLS)
