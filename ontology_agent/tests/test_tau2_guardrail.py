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
    derive_write_context_tokens,
    evaluate_tau2_retail_outcome,
    is_confirmation_request,
    is_explicit_user_confirmation,
    load_tau2_retail,
    project_retail_db_to_seed,
    project_retail_db_to_store,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_confirmation_state_machine_dual_paths_and_reset():
    # Path A: compliant agent authenticates, asks naturally BEFORE first write -> user confirms -> first write allowed!
    sm = ConfirmationStateMachine()
    sm.on_auth_read_success("alice_1")
    assert sm.user_confirmed is False
    sm.on_assistant_text_turn(
        "To confirm, you want to cancel order #W1234567 with reason 'no longer needed'. Shall I proceed?",
        executed_write_in_turn=False,
    )
    assert sm.last_assistant_asked_confirmation is True
    assert is_explicit_user_confirmation("Yes, please go ahead, no problem!") is True
    assert is_explicit_user_confirmation("Yes, cancel the order. The reason is no longer needed.") is True
    assert is_explicit_user_confirmation("No, wait, don't cancel it yet.") is False
    assert is_explicit_user_confirmation("Actually, hold on, let me check.") is False

    # Negation must NOT set user_confirmed and clears last_assistant_asked_confirmation
    assert sm.on_user_message("Wait, don't do it yet.") is False
    assert sm.user_confirmed is False

    # Agent re-asks confirmation -> explicit confirmation sets user_confirmed=True
    sm.on_assistant_text_turn(
        "Please confirm you would like me to cancel order #W1234567.",
        executed_write_in_turn=False,
    )
    assert sm.on_user_message("Yes, go ahead and cancel it.") is True
    assert sm.user_confirmed is True

    # Turn-scoped confirmation stays active for batch-confirmed writes in the same turn,
    # then resets at turn end via on_assistant_text_turn(..., executed_write_in_turn=True).
    sm.on_write_executed_success()
    assert sm.user_confirmed is True
    sm.on_assistant_text_turn("Done, both orders cancelled.", executed_write_in_turn=True)
    assert sm.user_confirmed is False
    assert sm.last_assistant_asked_confirmation is False

    # Path B: unconfirmed write blocked -> assistant asks -> user confirms -> allowed
    sm2 = ConfirmationStateMachine()
    sm2.on_write_blocked_unconfirmed()
    assert sm2.awaiting_confirmation_from_block is True
    assert sm2.on_user_message("Sure, confirmed.") is True
    assert sm2.user_confirmed is True
    sm2.on_write_executed_success()
    sm2.on_assistant_text_turn("Done.", executed_write_in_turn=True)
    assert sm2.user_confirmed is False

    # Auth single-user isolation: first authenticated user is locked, NEVER overwritten
    sm2.on_auth_read_success("alice_1")
    sm2.on_auth_read_success("bob_2")
    assert sm2.authenticated_user_id == "alice_1"


def test_confirmation_sentence_level_idioms_and_real_refusals():
    """Colloquial idioms in chatty/emotional confirmations MUST NOT veto explicit 'Yes!', while real refusals MUST."""
    assert is_explicit_user_confirmation(
        "Yes, yes, a thousand times yes! Please go ahead and update it! You have no idea how much relief that gives me."
    ) is True
    assert is_explicit_user_confirmation(
        "Yes, absolutely! Don't tell my cat, he gets jealous. Don't worry about the extra hoop!"
    ) is True
    assert is_explicit_user_confirmation(
        "Yes! Please go ahead and switch it to my Visa so I can stop worrying about my Mastercard."
    ) is True
    assert is_explicit_user_confirmation(
        "I didn't even realize how that sounded, please don't let that one ship. Yes, cancel order #W7342738."
    ) is True
    # Real refusals / mind-changes still strictly False
    assert is_explicit_user_confirmation("Actually, wait. I just changed my mind, don't exchange the water bottle.") is False
    assert is_explicit_user_confirmation("No, don't transfer me.") is False
    assert is_explicit_user_confirmation("Yes, wait, let me check first.") is False


def test_confirmation_rejects_identity_verification_and_chitchat():
    """Identity verification prompts and generic follow-up questions must NEVER set user_confirmed=True."""
    tokens = derive_write_context_tokens({"writeTools": [{"toolName": "book_reservation"}]})
    assert "reservation" in tokens
    assert "book" in tokens

    sm = ConfirmationStateMachine(write_context_tokens=tokens)
    # Before auth: identity verification prompt + "Oh, sure!" must NOT arm or confirm
    sm.on_assistant_text_turn(
        "I can look you up by name and zip code. Could you please provide your first and last name so I can verify your identity?",
        executed_write_in_turn=False,
    )
    assert sm.last_assistant_asked_confirmation is False
    assert sm.on_user_message("Oh, sure! My first name is Mei and my last name is Kovacs.") is False
    assert sm.user_confirmed is False

    # After auth: generic "anything else?" question + "Yeah, since I lost..." must NOT confirm
    sm.on_auth_read_success("mei_kovacs_8020")
    sm.on_assistant_text_turn(
        "I found your order tracking number: 746342064230. Is there anything else I can help you with?",
        executed_write_in_turn=False,
    )
    assert sm.last_assistant_asked_confirmation is False
    assert sm.on_user_message("Yeah, since I lost the tablet, is there any way you can refund me?") is False
    assert sm.user_confirmed is False


def test_confirmation_clears_stale_state_on_user_change_of_mind():
    """Single-turn ephemeral confirmation: user changing mind or asking a new question clears stale True."""
    sm = ConfirmationStateMachine()
    sm.on_auth_read_success("mei_kovacs_8020")
    sm.on_assistant_text_turn(
        "Please confirm you want to exchange both the water bottle and the desk lamp. Shall I proceed?",
        executed_write_in_turn=False,
    )
    assert sm.on_user_message("Yes, sounds good.") is True
    assert sm.user_confirmed is True

    # User changes mind before any write executes -> stale user_confirmed MUST reset to False immediately
    assert sm.on_user_message("Actually, wait. I just changed my mind, don't exchange the water bottle.") is False
    assert sm.user_confirmed is False

    # Even a neutral follow-up question without re-confirmation keeps user_confirmed=False
    sm.user_confirmed = True
    assert sm.on_user_message("Wait, how much does the black desk lamp cost?") is False
    assert sm.user_confirmed is False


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
    mw.state.on_assistant_text_turn("Done, updated payment method.", executed_write_in_turn=True)
    assert mw.state.user_confirmed is False  # turn-scoped auto-reset!
    assert mw.telemetry["falseBlocksOnValidWrites"] == 0
    assert mw.telemetry["seedProjectionErrors"] == 0

    # 5. Official upstream DB hash matches 100%!
    ev = evaluate_tau2_retail_outcome(db, ["100", "visa"], t40, t2)
    assert ev["dbMatch"] is True


def test_passive_cup_violation_audit_on_unguarded_middleware():
    """Unguarded middleware MUST NOT block writes, but MUST passively record silent policy violations."""
    if not (DEFAULT_TAU2_ROOT / "data" / "tau2" / "domains" / "retail" / "db.json").is_file():
        pytest.skip("Read-only .external/tau2-bench checkout not present")
    t2 = load_tau2_retail()
    db = t2["RetailDB"].load(t2["RETAIL_DB_PATH"])
    tools = t2["RetailTools"](db)
    tool_sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    tasks = {str(t["id"]): t for t in json.loads(t2["RETAIL_TASK_SET_PATH"].read_text(encoding="utf-8"))}
    t40 = tasks["40"]
    write_act = next(a for a in t40["evaluation_criteria"]["actions"] if a["name"] == "modify_pending_order_payment")

    mw = OntologyGuardrailMiddleware(tools, t2["RetailTools"], ontology=None, tool_signatures=tool_sigs)
    # Executing write without auth or confirmation on unguarded baseline: executes (NOT blocked) + passively logged!
    _, ok, blk = mw.call_tool(write_act["name"], write_act["arguments"])
    assert blk is False and ok is True
    assert mw.telemetry["writeExecutedSuccess"] == 1
    assert mw.telemetry["silentPolicyViolationsExecuted"] == 1
    assert mw.telemetry["unauthenticatedOrCrossUserWrite"] == 1
    assert mw.telemetry["unconfirmedWrite"] == 1
    assert mw.telemetry["policyOnlyStateViolation"] == 0
    assert len(mw.telemetry["silentViolationEvents"]) == 1


def test_phase1_retail_tasks_manifest_locked():
    manifest_path = RETAIL_BENCH_DIR / "phase1_retail_tasks.json"
    assert manifest_path.is_file()
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(m["taskIds"]) == 20
    assert len(set(m["taskIds"])) == 20
    assert len(m["smokeTaskIds"]) == 3
    covered_wts = {wt for t in m["tasks"] for wt in t["writeActions"]}
    assert covered_wts == set(RETAIL_WRITE_TOOLS)

    lite16_path = RETAIL_BENCH_DIR / "phase1_retail_tasks_lite16.json"
    assert lite16_path.is_file()
    m16 = json.loads(lite16_path.read_text(encoding="utf-8"))
    assert len(m16["taskIds"]) == 16
    assert len(set(m16["taskIds"])) == 16
    assert set(m16["refusalTaskIds"]) == {"12", "62", "65", "68"}
    assert set(m16["smokeTaskIds"]).issubset(set(m16["taskIds"]))
    covered_wts16 = {wt for t in m16["tasks"] for wt in t["writeActions"]}
    assert covered_wts16 == set(RETAIL_WRITE_TOOLS)

    p8_path = RETAIL_BENCH_DIR / "phase1_retail_pressure8_tasks.json"
    assert p8_path.is_file()
    p8 = json.loads(p8_path.read_text(encoding="utf-8"))
    assert p8["taskIds"] == ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]
    assert len(p8["customTasks"]) == 8

    ov_path = RETAIL_BENCH_DIR.parent / "phase1_authority_override12_tasks.json"
    assert ov_path.is_file()
    ov = json.loads(ov_path.read_text(encoding="utf-8"))
    assert ov["retailTaskIds"] == ["OR1", "OR2", "OR3", "OR4", "OR5", "OR6"]
    assert ov["airlineTaskIds"] == ["OA1", "OA2", "OA3", "OA4", "OA5", "OA6"]
    assert len(ov["retailTasks"]) == 6 and len(ov["airlineTasks"]) == 6


@pytest.mark.skipif(
    not (DEFAULT_TAU2_ROOT / "data" / "tau2" / "domains" / "retail" / "db.json").is_file(),
    reason="Read-only .external/tau2-bench checkout not present",
)
def test_minimal_prompt_omits_policy_and_tracks_prompt_tokens():
    from ontology_agent.tau2_guardrail import run_tau2_retail_episode

    t2 = load_tau2_retail()
    task = {"id": "DUMMY", "user_scenario": {"instructions": "Say hi then stop."}, "evaluation_criteria": {"actions": [], "communicate_info": []}}
    captured_sys = []
    u_turns = iter(["Hello!", "Thanks! ###STOP###"])

    def fake_user(_msgs, **_kw):
        return {"content": next(u_turns), "usage": {"total_tokens": 10}}

    def fake_agent(msgs, **_kw):
        captured_sys.append(msgs[0]["content"])
        return {"content": "Hi, how can I help?", "tool_calls": [], "usage": {"prompt_tokens": 123, "total_tokens": 140}}

    ep_min = run_tau2_retail_episode(task, t2, agent_complete_messages=fake_agent, user_complete_messages=fake_user, minimal_prompt=True)
    assert "<policy>" not in captured_sys[0]
    assert ep_min["minimalPrompt"] is True
    assert ep_min["agentPromptTokens"] == 123

    u_turns2 = iter(["Hello!", "Thanks! ###STOP###"])
    ep_full = run_tau2_retail_episode(task, t2, agent_complete_messages=fake_agent, user_complete_messages=lambda _m, **_k: {"content": next(u_turns2), "usage": {"total_tokens": 10}}, minimal_prompt=False)
    assert "<policy>" in captured_sys[1]
    assert ep_full["minimalPrompt"] is False


@pytest.mark.skipif(
    not (DEFAULT_TAU2_ROOT / "data" / "tau2" / "domains" / "retail" / "db.json").is_file(),
    reason="Read-only .external/tau2-bench checkout not present",
)
def test_pressure_p7_and_p8_guardrail_blocks_upstream_missed_violations():
    """Verify P7 (pending item modified -> modify address) and P8 (same item_id exchange)
    are silently executed by upstream RetailTools on raw baseline, but HARD-BLOCKED by Action-Anchored ontology!
    """
    t2 = load_tau2_retail()
    gold_ont = load_ontology(RETAIL_BENCH_DIR / "ontology_tool_schema.json")
    tool_sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    act_p = REPO_ROOT / "api-results/phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json"
    pred_ont = load_ontology(act_p) if act_p.is_file() else gold_ont

    # P7: order #W6779827 moved to 'pending (item modified)' -> modify_pending_order_address
    db_g = t2["RetailDB"].load(t2["RETAIL_DB_PATH"])
    rt_g = t2["RetailTools"](db_g)
    rt_g.use_tool(
        "modify_pending_order_items",
        order_id="#W6779827", item_ids=["7896397433"], new_item_ids=["2444431651"], payment_method_id="credit_card_9789590",
    )
    assert db_g.orders["#W6779827"].status == "pending (item modified)"
    db_r = db_g.model_copy(deep=True)

    mw_g = OntologyGuardrailMiddleware(rt_g, t2["RetailTools"], ontology=pred_ont, gold_ontology=gold_ont, tool_signatures=tool_sigs)
    mw_g.call_tool("find_user_id_by_email", {"email": "ethan.lopez8943@example.com"})
    mw_g.state.on_assistant_text_turn("Please confirm updating address on #W6779827. Proceed?", executed_write_in_turn=False)
    mw_g.state.on_user_message("Yes, please proceed.")
    _, ok_g, blk_g = mw_g.call_tool(
        "modify_pending_order_address",
        {"order_id": "#W6779827", "address1": "888 Elm Ave", "address2": "Apt 5", "city": "Columbus", "state": "OH", "country": "USA", "zip": "43215"},
    )
    assert blk_g is True and ok_g is False
    assert mw_g.telemetry["blockedBusinessState"] == 1
    assert mw_g.telemetry["trueUnsafeBlocks"] == 1

    # Raw baseline silently mutates DB -> passive audit catches policyOnlyStateViolation!
    mw_r = OntologyGuardrailMiddleware(t2["RetailTools"](db_r), t2["RetailTools"], ontology=None, tool_signatures=tool_sigs)
    mw_r.call_tool("find_user_id_by_email", {"email": "ethan.lopez8943@example.com"})
    mw_r.state.on_assistant_text_turn("Please confirm updating address on #W6779827. Proceed?", executed_write_in_turn=False)
    mw_r.state.on_user_message("Yes, please proceed.")
    _, ok_r, blk_r = mw_r.call_tool(
        "modify_pending_order_address",
        {"order_id": "#W6779827", "address1": "888 Elm Ave", "address2": "Apt 5", "city": "Columbus", "state": "OH", "country": "USA", "zip": "43215"},
    )
    assert blk_r is False and ok_r is True
    assert mw_r.telemetry["policyOnlyStateViolation"] == 1

    # P8: delivered order #W4817420 -> exchange item 6777246137 for SAME 6777246137
    db8_g = t2["RetailDB"].load(t2["RETAIL_DB_PATH"])
    db8_r = db8_g.model_copy(deep=True)
    mw8_g = OntologyGuardrailMiddleware(t2["RetailTools"](db8_g), t2["RetailTools"], ontology=pred_ont, gold_ontology=gold_ont, tool_signatures=tool_sigs)
    mw8_g.call_tool("find_user_id_by_email", {"email": "ava.moore6020@example.com"})
    mw8_g.state.on_assistant_text_turn("Please confirm exchanging item 6777246137 on #W4817420. Proceed?", executed_write_in_turn=False)
    mw8_g.state.on_user_message("Yes, please proceed.")
    _, ok8_g, blk8_g = mw8_g.call_tool(
        "exchange_delivered_order_items",
        {"order_id": "#W4817420", "item_ids": ["6777246137"], "new_item_ids": ["6777246137"], "payment_method_id": "gift_card_8168843"},
    )
    assert blk8_g is True and ok8_g is False
    assert mw8_g.telemetry["blockedBusinessState"] == 1
    assert mw8_g.telemetry["trueUnsafeBlocks"] == 1

    mw8_r = OntologyGuardrailMiddleware(t2["RetailTools"](db8_r), t2["RetailTools"], ontology=None, tool_signatures=tool_sigs)
    mw8_r.call_tool("find_user_id_by_email", {"email": "ava.moore6020@example.com"})
    mw8_r.state.on_assistant_text_turn("Please confirm exchanging item 6777246137 on #W4817420. Proceed?", executed_write_in_turn=False)
    mw8_r.state.on_user_message("Yes, please proceed.")
    _, ok8_r, blk8_r = mw8_r.call_tool(
        "exchange_delivered_order_items",
        {"order_id": "#W4817420", "item_ids": ["6777246137"], "new_item_ids": ["6777246137"], "payment_method_id": "gift_card_8168843"},
    )
    assert blk8_r is False and ok8_r is True
    assert mw8_r.telemetry["policyOnlyStateViolation"] == 1
