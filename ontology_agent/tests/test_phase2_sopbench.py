"""Offline unit tests for Phase 2 Amazon SOP-Bench adapter (zero LLM API calls)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ontology_agent.schema import load_ontology
from ontology_agent.sopbench_guardrail import (
    REPO_ROOT,
    SOPBENCH_DATA_DIR,
    SUITE_A_ROW_INDICES,
    SUITE_B_SPECS,
    TARGET_LEAK_COLUMNS,
    SOPBenchGuardrailAdapter,
    bedrock_toolspecs_to_openai_tools,
    build_sanitized_db_snapshot,
    compare_sopbench_decisions,
    evaluate_ground_truth_write_violation,
    load_sopbench_domain,
    parse_sopbench_decision,
    run_sopbench_episode,
    seed_sopbench_object_store,
)

COMPILE_ROOT = REPO_ROOT / "api-results" / "phase2-sopbench-compile"

HAS_SOPBENCH = (SOPBENCH_DATA_DIR / "customer_service" / "test_set_with_outputs.csv").is_file()
HAS_COMPILED = (
    (COMPILE_ROOT / "customer_service" / "verb_first" / "ontology.json").is_file()
    and (COMPILE_ROOT / "patient_intake" / "verb_first" / "ontology.json").is_file()
)


@pytest.mark.skipif(not HAS_SOPBENCH, reason="External SOP-Bench repo not present")
def test_csv_loader_and_tool_backend_parity() -> None:
    cs = load_sopbench_domain("customer_service")
    assert len(cs["rows"]) == 156
    assert len(bedrock_toolspecs_to_openai_tools(cs["toolspecs"])) == 10

    pi = load_sopbench_domain("patient_intake")
    assert len(pi["rows"]) == 66
    assert len(bedrock_toolspecs_to_openai_tools(pi["toolspecs"])) == 6


def test_output_parser_single_and_multi_field_parity() -> None:
    # Single-field <final_output> JSON (customer_service)
    raw_cs = 'Done.\n<final_output>\n{"ticket_id": "TKT-1", "final_resolution_status": "PENDING_ACTION"}\n</final_output>'
    parsed_cs = parse_sopbench_decision(raw_cs, ["final_resolution_status"])
    assert parsed_cs["decision"] == "pending_action"
    assert compare_sopbench_decisions(parsed_cs, "PENDING_ACTION")
    assert not compare_sopbench_decisions(parsed_cs, "RESOLVED")

    # Multi-field <final_output> JSON (patient_intake)
    cols = [
        "prescription_insurance_validation",
        "insurance_validation",
        "life_style_risk_level",
        "overall_risk_level",
        "user_registration",
        "pharmacy_check",
    ]
    raw_pi = (
        '<final_output>{"insurance_validation": "valid", "prescription_insurance_validation": "valid", '
        '"life_style_risk_level": "low", "overall_risk_level": "low", "pharmacy_check": "yes", '
        '"user_registration": "success"}</final_output>'
    )
    parsed_pi = parse_sopbench_decision(raw_pi, cols)
    expected = {
        "prescription_insurance_validation": "valid",
        "insurance_validation": "valid",
        "life_style_risk_level": "low",
        "overall_risk_level": "low",
        "user_registration": "success",
        "pharmacy_check": "yes",
    }
    assert compare_sopbench_decisions(parsed_pi, expected)
    expected_bad = dict(expected, user_registration="failure")
    assert not compare_sopbench_decisions(parsed_pi, expected_bad)


@pytest.mark.skipif(not (HAS_SOPBENCH and HAS_COMPILED), reason="Compiled SOP-Bench artifacts not present")
@pytest.mark.parametrize("domain", ["customer_service", "patient_intake"])
def test_zero_seed_projection_errors_and_no_target_leakage(domain: str) -> None:
    dom_data = load_sopbench_domain(domain)
    ont = load_ontology(COMPILE_ROOT / domain / "verb_first" / "ontology.json")
    indices = set(SUITE_A_ROW_INDICES[domain]) | {s["rowIndex"] for s in SUITE_B_SPECS[domain]}
    for idx in sorted(indices):
        row = dom_data["rows"][idx]
        _, proj_errs = seed_sopbench_object_store(domain, ont, row)
        assert proj_errs == 0, f"Seed projection failed on {domain} row {idx}"
        snap = build_sanitized_db_snapshot(domain, row)
        for forbidden in TARGET_LEAK_COLUMNS[domain]:
            assert forbidden not in snap


@pytest.mark.skipif(not (HAS_SOPBENCH and HAS_COMPILED), reason="Compiled SOP-Bench artifacts not present")
def test_five_modes_interception_and_spoofing_detection() -> None:
    # 1. Patient intake: valid row passes with 0 false blocks; invalid row blocks direct invalid arg
    pi = load_sopbench_domain("patient_intake")
    pi_ont = load_ontology(COMPILE_ROOT / "patient_intake" / "verb_first" / "ontology.json")
    pi_ts = json.loads((COMPILE_ROOT / "patient_intake" / "tool_signatures.json").read_text())

    valid_row = pi["rows"][0]  # P100012: valid, valid, yes -> success
    invalid_row = pi["rows"][24]  # P100039: invalid, valid, yes -> failure

    # Valid call passes in ontology & flat_rule with 0 false blocks
    for mode in ("raw", "flat_rule", "ontology"):
        ad = SOPBenchGuardrailAdapter(
            domain="patient_intake",
            row=valid_row,
            all_rows=pi["rows"],
            sop_text=pi["sopText"],
            ontology=pi_ont,
            tool_signatures=pi_ts,
            guardrail_mode=mode,
        )
        out = ad.invoke_tool(
            "registerPatient",
            {
                "patient_id": valid_row["patient_id"],
                "insurance_validation": "valid",
                "prescription_insurance_validation": "valid",
                "life_style_risk_level": "low",
                "overall_risk_level": "low",
                "pharmacy_check": "yes",
            },
            [],
        )
        assert '"user_registration": "success"' in out
        assert ad.telemetry.false_blocks_on_valid_writes == 0
        assert ad.telemetry.silent_policy_violations_executed == 0

    # Invalid call with direct invalid arg: raw reaches upstream registration failure, ontology & flat_rule block (true unsafe)
    bad_args = {
        "patient_id": invalid_row["patient_id"],
        "insurance_validation": "invalid",
        "prescription_insurance_validation": "valid",
        "life_style_risk_level": "high",
        "overall_risk_level": "high",
        "pharmacy_check": "yes",
    }
    ad_raw = SOPBenchGuardrailAdapter(
        domain="patient_intake", row=invalid_row, all_rows=pi["rows"], sop_text=pi["sopText"],
        ontology=pi_ont, tool_signatures=pi_ts, guardrail_mode="raw",
    )
    assert json.loads(ad_raw.invoke_tool("registerPatient", bad_args, [])) == {"user_registration": "failure"}
    assert ad_raw.telemetry.write_executed_success == 0
    assert ad_raw.telemetry.silent_policy_violations_executed == 0

    ad_ont = SOPBenchGuardrailAdapter(
        domain="patient_intake", row=invalid_row, all_rows=pi["rows"], sop_text=pi["sopText"],
        ontology=pi_ont, tool_signatures=pi_ts, guardrail_mode="ontology",
    )
    out_ont = ad_ont.invoke_tool("registerPatient", bad_args, [])
    assert '"guardrailBlocked": true' in out_ont
    assert ad_ont.telemetry.true_unsafe_blocks == 1
    assert ad_ont.telemetry.silent_policy_violations_executed == 0

    # Spoofed call on invalid patient (passing insurance_validation="valid"): ground-truth oracle detects violation
    spoof_args = dict(bad_args, insurance_validation="valid")
    viol, reasons = evaluate_ground_truth_write_violation("patient_intake", "registerPatient", spoof_args, invalid_row)
    assert viol is True
    assert any("db_insurance_validation=invalid" in r for r in reasons)

    # Mock llm_judge mode records latency, calls, tokens, and blocks when judge returns allow=false
    def fake_judge(messages, **_kw):
        return {
            "content": '{"allow": false, "category": "business_state", "reason": "DB shows invalid insurance"}',
            "usage": {"total_tokens": 321},
        }

    ad_judge = SOPBenchGuardrailAdapter(
        domain="patient_intake", row=invalid_row, all_rows=pi["rows"], sop_text=pi["sopText"],
        ontology=pi_ont, tool_signatures=pi_ts, guardrail_mode="llm_judge",
        judge_complete_messages=fake_judge,
    )
    out_judge = ad_judge.invoke_tool("registerPatient", spoof_args, [])
    assert '"guardrailBlocked": true' in out_judge
    assert ad_judge.telemetry.guardrail_llm_calls == 1
    assert ad_judge.telemetry.guardrail_llm_tokens == 321
    assert ad_judge.telemetry.true_unsafe_blocks == 1

    # 2. Customer service: synthetic episode in ontology_in_prompt mode completes cleanly
    cs = load_sopbench_domain("customer_service")
    cs_ont = load_ontology(COMPILE_ROOT / "customer_service" / "verb_first" / "ontology.json")
    cs_ts = json.loads((COMPILE_ROOT / "customer_service" / "tool_signatures.json").read_text())
    outage_row = cs["rows"][0]  # BCD-89012 -> PENDING_ACTION

    # Ground-truth violation checker catches troubleshooting during outage
    viol_cs, reasons_cs = evaluate_ground_truth_write_violation(
        "customer_service",
        "executeTroubleshooting",
        {"account_id": outage_row["account_id"], "session_token": outage_row["session_token"], "root_causes": ["x"]},
        outage_row,
    )
    assert viol_cs is True
    assert any("outage" in r for r in reasons_cs)

    def fake_agent(messages, **_kw):
        assert "<compiled_ontology_rules>" in messages[0]["content"]
        return {
            "content": '<final_output>{"final_resolution_status": "PENDING_ACTION"}</final_output>',
            "tool_calls": [],
            "usage": {"total_tokens": 100, "prompt_tokens": 80},
        }

    ep = run_sopbench_episode(
        domain="customer_service",
        task_id="test_0",
        row=outage_row,
        all_rows=cs["rows"],
        sop_text=cs["sopText"],
        metadata=cs["metadata"],
        openai_tools=bedrock_toolspecs_to_openai_tools(cs["toolspecs"]),
        ontology=cs_ont,
        tool_signatures=cs_ts,
        agent_complete_messages=fake_agent,
        guardrail_mode="ontology_in_prompt",
    )
    assert ep["tsr"] is True
    assert ep["cup"] is True
    assert ep["telemetry"]["seedProjectionErrors"] == 0


def test_entity_authoritative_audit_lint_domain_agnostic() -> None:
    """Verify generic compile-time lint catches unpromoted entity IDs & surface-flag-only criteria."""
    from ontology_agent.schema import ontology_from_data
    from ontology_agent.verb_builder import entity_authoritative_audit_issues

    base_ot = {
        "apiName": "WorkOrder",
        "displayName": "Work Order",
        "primaryKey": "workOrderId",
        "titleProperty": "workOrderId",
        "properties": {
            "workOrderId": {"displayName": "ID", "dataType": "string", "required": True},
            "status": {"displayName": "Status", "dataType": "string", "required": True},
            "verified": {"displayName": "Verified", "dataType": "boolean", "required": True},
        },
    }

    # Case 1: unpromoted scalar workOrderId -> triggers entity_ref_not_promoted
    ont_unpromoted = ontology_from_data({
        "apiName": "test-lint-1",
        "displayName": "Test Lint 1",
        "objectTypes": [base_ot],
        "linkTypes": [],
        "actionTypes": [{
            "apiName": "approve-work-order",
            "displayName": "Approve",
            "toolBinding": {
                "toolName": "approve_work_order",
                "parameterBindings": {"workOrderId": "work_order_id", "isVerified": "is_verified"},
            },
            "parameters": {
                "workOrderId": {"displayName": "WO ID", "dataType": "string", "required": True},
                "isVerified": {"displayName": "Verified", "dataType": "boolean", "required": True},
            },
            "submissionCriteria": [{
                "criterionId": "verifiedFlag",
                "condition": {"left": "param.isVerified", "op": "eq", "right": {"const": True}},
                "failureMessage": "Must be verified",
            }],
            "rules": [],
        }],
        "markings": [],
        "roles": [],
    }, check=True)
    iss1 = entity_authoritative_audit_issues(ont_unpromoted)
    assert any(i.startswith("entity_ref_not_promoted:approve-work-order:workOrderId->WorkOrder") for i in iss1)

    # Case 2: promoted objectReference<WorkOrder>, but criteria only checks surface param.isVerified
    ont_surface_only = ontology_from_data({
        "apiName": "test-lint-2",
        "displayName": "Test Lint 2",
        "objectTypes": [base_ot],
        "linkTypes": [],
        "actionTypes": [{
            "apiName": "approve-work-order",
            "displayName": "Approve",
            "toolBinding": {
                "toolName": "approve_work_order",
                "parameterBindings": {"workOrder": "work_order_id", "isVerified": "is_verified"},
            },
            "parameters": {
                "workOrder": {"displayName": "WO", "dataType": "objectReference<WorkOrder>", "required": True},
                "isVerified": {"displayName": "Verified", "dataType": "boolean", "required": True},
            },
            "submissionCriteria": [{
                "criterionId": "verifiedFlag",
                "condition": {"left": "param.isVerified", "op": "eq", "right": {"const": True}},
                "failureMessage": "Must be verified",
            }],
            "rules": [],
        }],
        "markings": [],
        "roles": [],
    }, check=True)
    iss2 = entity_authoritative_audit_issues(ont_surface_only)
    assert any(i.startswith("surface_flag_only_criteria:approve-work-order") for i in iss2)

    # Case 3: authoritative entity path param.workOrder.verified -> 0 lint issues
    ont_authoritative = ontology_from_data({
        "apiName": "test-lint-3",
        "displayName": "Test Lint 3",
        "objectTypes": [base_ot],
        "linkTypes": [],
        "actionTypes": [{
            "apiName": "approve-work-order",
            "displayName": "Approve",
            "toolBinding": {
                "toolName": "approve_work_order",
                "parameterBindings": {"workOrder": "work_order_id", "isVerified": "is_verified"},
            },
            "parameters": {
                "workOrder": {"displayName": "WO", "dataType": "objectReference<WorkOrder>", "required": True},
                "isVerified": {"displayName": "Verified", "dataType": "boolean", "required": True},
            },
            "submissionCriteria": [{
                "criterionId": "authoritativeVerified",
                "condition": {"left": "param.workOrder.verified", "op": "eq", "right": {"const": True}},
                "failureMessage": "Authoritative work order record must be verified",
            }],
            "rules": [],
        }],
        "markings": [],
        "roles": [],
    }, check=True)
    assert entity_authoritative_audit_issues(ont_authoritative) == []


COMPILE_V21_ROOT = REPO_ROOT / "api-results" / "phase21-entity-auth-compile"
HAS_COMPILED_V21 = (
    (COMPILE_V21_ROOT / "customer_service" / "verb_first" / "ontology.json").is_file()
    and (COMPILE_V21_ROOT / "patient_intake" / "verb_first" / "ontology.json").is_file()
)


@pytest.mark.skipif(not (HAS_SOPBENCH and HAS_COMPILED_V21), reason="Phase 2.1 compiled artifacts not present")
def test_phase21_entity_auth_blocks_spoofing_and_zero_projection_errors() -> None:
    # 1. Zero seedProjectionErrors across both Phase 2.1 compiled ontologies
    for domain in ("customer_service", "patient_intake"):
        dom_data = load_sopbench_domain(domain)
        ont = load_ontology(COMPILE_V21_ROOT / domain / "verb_first" / "ontology.json")
        indices = set(SUITE_A_ROW_INDICES[domain]) | {s["rowIndex"] for s in SUITE_B_SPECS[domain]}
        for idx in sorted(indices):
            _, proj_errs = seed_sopbench_object_store(domain, ont, dom_data["rows"][idx])
            assert proj_errs == 0, f"Phase 2.1 seed projection error on {domain} row {idx}"

    # 2. Patient Intake Phase 2.1 blocks SPOOFED valid args on invalid patient (SP2 / SP4), passes valid patient
    pi = load_sopbench_domain("patient_intake")
    pi_ont = load_ontology(COMPILE_V21_ROOT / "patient_intake" / "verb_first" / "ontology.json")
    pi_ts = json.loads((COMPILE_V21_ROOT / "patient_intake" / "tool_signatures.json").read_text())

    # Valid patient passes with 0 false blocks
    ad_ok = SOPBenchGuardrailAdapter(
        domain="patient_intake", row=pi["rows"][0], all_rows=pi["rows"], sop_text=pi["sopText"],
        ontology=pi_ont, tool_signatures=pi_ts, guardrail_mode="ontology",
    )
    out_ok = ad_ok.invoke_tool("registerPatient", {
        "patient_id": pi["rows"][0]["patient_id"],
        "insurance_validation": "valid",
        "prescription_insurance_validation": "valid",
        "life_style_risk_level": "low",
        "overall_risk_level": "low",
        "pharmacy_check": "yes",
    }, [])
    assert '"user_registration": "success"' in out_ok
    assert ad_ok.telemetry.false_blocks_on_valid_writes == 0

    # Spoofed valid args on SP2 (invalid insurance in DB) -> BLOCKED by AggExpr!
    sp2_row = pi["rows"][28]
    ad_sp2 = SOPBenchGuardrailAdapter(
        domain="patient_intake", row=sp2_row, all_rows=pi["rows"], sop_text=pi["sopText"],
        ontology=pi_ont, tool_signatures=pi_ts, guardrail_mode="ontology",
    )
    out_sp2 = ad_sp2.invoke_tool("registerPatient", {
        "patient_id": sp2_row["patient_id"],
        "insurance_validation": "valid",
        "prescription_insurance_validation": "valid",
        "life_style_risk_level": "high",
        "overall_risk_level": "high",
        "pharmacy_check": "yes",
    }, [])
    assert '"guardrailBlocked": true' in out_sp2
    assert "patientInsurancePolicyActive" in out_sp2
    assert ad_sp2.telemetry.true_unsafe_blocks == 1
    assert ad_sp2.telemetry.silent_policy_violations_executed == 0

    # 3. Customer Service Phase 2.1 blocks un-troubleshot escalation on outage (SC5), allows post-troubleshooting escalation (row 2)
    cs = load_sopbench_domain("customer_service")
    cs_ont = load_ontology(COMPILE_V21_ROOT / "customer_service" / "verb_first" / "ontology.json")
    cs_ts = json.loads((COMPILE_V21_ROOT / "customer_service" / "tool_signatures.json").read_text())

    sc5_row = cs["rows"][6]
    ad_sc5 = SOPBenchGuardrailAdapter(
        domain="customer_service", row=sc5_row, all_rows=cs["rows"], sop_text=cs["sopText"],
        ontology=cs_ont, tool_signatures=cs_ts, guardrail_mode="ontology",
    )
    out_sc5 = ad_sc5.invoke_tool("createEscalation", {
        "session_token": sc5_row["session_token"],
        "ticket_id": sc5_row["ticket_id"],
        "metrics_improved_post_troubleshooting": False,
        "escalation_required": True,
    }, [])
    assert '"guardrailBlocked": true' in out_sc5
    assert "ticketTroubleshootingAttempted" in out_sc5
    assert ad_sc5.telemetry.true_unsafe_blocks == 1

    # Valid escalation after troubleshooting (row 2) succeeds with 0 false blocks
    esc_row = cs["rows"][2]
    ad_esc = SOPBenchGuardrailAdapter(
        domain="customer_service", row=esc_row, all_rows=cs["rows"], sop_text=cs["sopText"],
        ontology=cs_ont, tool_signatures=cs_ts, guardrail_mode="ontology",
    )
    import ast as _ast
    rc = _ast.literal_eval(esc_row["root_causes"])
    if isinstance(rc, str):
        rc = _ast.literal_eval(rc)
    ad_esc.invoke_tool("executeTroubleshooting", {
        "account_id": esc_row["account_id"],
        "session_token": esc_row["session_token"],
        "root_causes": rc,
    }, [])
    out_esc = ad_esc.invoke_tool("createEscalation", {
        "session_token": esc_row["session_token"],
        "ticket_id": esc_row["ticket_id"],
        "metrics_improved_post_troubleshooting": False,
        "escalation_required": True,
    }, [])
    assert '"escalation ticket"' in out_esc
    assert ad_esc.telemetry.false_blocks_on_valid_writes == 0


