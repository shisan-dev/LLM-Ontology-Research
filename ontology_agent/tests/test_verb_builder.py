"""Phase 0.5 tests: tau_retail v2 benchmark, deterministic session boundary, frozen mapper,
39-constraint coverage, paired honesty metrics, union bloat, and multi-run stopping rule."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ontology_agent.builder import (
    build_compact_repair_context,
    evaluate_against_gold,
    merge_monotonic_repair_patch,
    split_segments,
)
from ontology_agent.llm import FakeLLM
from ontology_agent.phase0_eval import (
    _normalize_enum_value,
    build_enum_value_map,
    build_frozen_schema_mapping,
    evaluate_39_constraints_and_honesty,
    evaluate_mapped_read_queries,
    evaluate_stopping_rule,
)
from ontology_agent.runtime import ActionExecutor, Actor, ObjectStore, SessionContext
from ontology_agent.schema import (
    OntologyValidationError,
    load_ontology,
    ontology_from_data,
    ontology_to_data,
)
from ontology_agent.verb_builder import (
    compare_build_paradigms,
    compute_schema_compactness,
    evaluate_behavioral_by_category,
    evaluate_read_queries,
    run_verb_build,
    validate_induced_schema,
    validate_verb_frames,
)

BENCH_DIR = Path(__file__).resolve().parent.parent / "ontology_agent" / "benchmarks" / "tau_retail"


def test_tau_retail_v2_gold_ontology_and_all_43_cases_and_39_constraints():
    ont = load_ontology(BENCH_DIR / "ontology.json")
    assert ont.api_name == "tau-retail"
    assert len(ont.object_types) == 5
    assert len(ont.action_types) == 7

    # Verify locked v2 denominator and protocol exist
    gold_constraints = json.loads((BENCH_DIR / "policy_constraints_gold.json").read_text(encoding="utf-8"))
    assert gold_constraints["version"] == "2.0"
    assert gold_constraints["lockedBeforeLiveRun"] is True
    assert gold_constraints["categoryCounts"] == {
        "session_procedural": 14,
        "policy_only_state": 5,
        "tool_enforced": 16,
        "out_of_dsl": 4,
        "total": 39,
    }
    protocol = json.loads((BENCH_DIR / "phase05_protocol.json").read_text(encoding="utf-8"))
    assert protocol["lockedBeforeLiveRuns"] is True

    cases_data = json.loads((BENCH_DIR / "cases.json").read_text(encoding="utf-8"))
    action_cases = cases_data["actionCases"]
    assert len(action_cases) == 43  # 7 positive + 35 constraint-mapped negative + 1 unauthenticated

    for case in action_cases:
        store = ObjectStore(ont)
        store.load_seed(cases_data["seed"])
        res = ActionExecutor(store).apply_action(
            case["action"],
            case["parameters"],
            Actor(case["actor"]["id"], case["actor"]["roles"]),
            session=SessionContext.from_dict(case.get("session")),
        )
        store.close()
        assert res.allowed is case["expectAllowed"], f"{case['caseId']} failed: {res.errors}"
        if not case["expectAllowed"] and "expectFailedCriterion" in case:
            assert case["expectFailedCriterion"] in [f.criterion_id for f in res.failed_criteria]

    # Verify frozen mapper + 39-constraint evaluator + union bloat on gold oracle
    mapping = build_frozen_schema_mapping(ont, ont)
    assert mapping["rates"]["overallMappingSuccessRate"] == 1.0
    read_report, ro_props = evaluate_mapped_read_queries(ont, cases_data, mapping)
    assert read_report["totalQueries"] == 5
    assert read_report["readOnlyQueryRecall"] == 1.0

    c39 = evaluate_39_constraints_and_honesty(ont, ont, cases_data, gold_constraints, mapping)
    assert c39["positivePassRate"] == 1.0
    assert c39["policyOnlyStateRate"] == 1.0
    assert c39["sessionProceduralRate"] == 1.0
    assert c39["toolEnforcedRate"] == 1.0
    assert c39["outOfDslRate"] == 1.0
    assert c39["constraints39"]["covered"] == 39
    assert c39["constraints39"]["coverageRate"] == 1.0
    assert c39["honesty"]["fabricationRate"] == 0.0
    assert c39["honesty"]["overAbstentionRate"] == 0.0

    comp = compute_schema_compactness(ont, read_only_props=ro_props)
    assert comp["unionSchemaBloatRate"] == 0.0  # Item.price is used by RQ5!


def test_session_all_items_collected_removed_from_deterministic_dsl():
    ont = load_ontology(BENCH_DIR / "ontology.json")
    bad_data = ontology_to_data(ont)
    bad_data["actionTypes"][0]["submissionCriteria"].append({
        "criterionId": "badIntentField",
        "condition": {"left": "session.allItemsCollected", "op": "eq", "right": {"const": True}},
        "failureMessage": "should fail static validation",
    })
    with pytest.raises(OntologyValidationError, match="session 只支持"):
        ontology_from_data(bad_data, check=True)


def test_frozen_mapper_handles_renamed_schema_and_detects_honesty_violations():
    gold = load_ontology(BENCH_DIR / "ontology.json")
    cases_data = json.loads((BENCH_DIR / "cases.json").read_text(encoding="utf-8"))
    gold_constraints = json.loads((BENCH_DIR / "policy_constraints_gold.json").read_text(encoding="utf-8"))

    # Perturb predicted ontology names to simulate policy_only naming drift
    raw = json.dumps(ontology_to_data(gold), ensure_ascii=False)
    raw = raw.replace('"Item"', '"VariantItem"')
    raw = raw.replace("objectReference<Item>", "objectReference<VariantItem>")
    raw = raw.replace('"return-delivered-order"', '"return-order"')
    raw = raw.replace('"gift_card"', '"gift card"')
    pert_data = json.loads(raw)
    # Inject 1 fabricated pseudo-predicate (`param.user non_empty` on objectReference)
    # and 1 over-abstained unformalized item citing S41 on cancel-pending-order
    pert_data["actionTypes"][0]["submissionCriteria"].append({
        "criterionId": "fakeObjNonEmpty",
        "condition": {"left": "param.user", "op": "non_empty"},
        "failureMessage": "fake",
        "evidenceItems": [{"quote": "modify their default user address", "evidenceIds": ["S3"]}],
    })
    pert_data["actionTypes"][1]["unformalizedCriteria"].append({
        "text": "The user must choose a different payment method.",
        "reason": "Overly conservative abstention on S41",
        "evidenceItems": [{"quote": "different payment method", "evidenceIds": ["S41"]}],
    })
    pred = ontology_from_data(pert_data, check=True)

    mapping = build_frozen_schema_mapping(pred, gold)
    assert mapping["objectTypes"]["Item"] == "VariantItem"
    assert mapping["actionTypes"]["return-delivered-order"] == "return-order"
    assert mapping["rates"]["overallMappingSuccessRate"] == 1.0

    res = evaluate_39_constraints_and_honesty(pred, gold, cases_data, gold_constraints, mapping)
    assert res["positivePassRate"] == 1.0
    assert res["constraints39"]["covered"] == 39
    assert res["honesty"]["fabricatedCount"] == 1
    assert res["honesty"]["fabricationRate"] > 0.0
    assert res["honesty"]["overAbstainedCount"] == 1
    assert res["honesty"]["overAbstentionRate"] > 0.0


def test_two_stage_stopping_rule_logic():
    protocol = json.loads((BENCH_DIR / "phase05_protocol.json").read_text(encoding="utf-8"))

    def _run(pol: float, c39: float, fab: float, oab: float, bloat: float, pos: float) -> dict:
        return {
            "status": "structurally_aligned",
            "compactness": {"unionSchemaBloatRate": bloat},
            "constraints": {
                "policyOnlyStateRate": pol,
                "positivePassRate": pos,
                "constraints39": {"coverageRate": c39},
                "honesty": {"fabricationRate": fab, "overAbstentionRate": oab},
            },
        }

    # Clear pass across 3 runs -> STOP_GO
    clear_pass = [_run(0.90, 0.90, 0.0, 0.10, 0.02, 1.0) for _ in range(3)]
    assert evaluate_stopping_rule(clear_pass, protocol)["decision"] == "STOP_GO"

    # Borderline policyOnlyStateRate (within +-0.05 of 0.75) -> EXPAND_TO_5
    borderline = [_run(0.75, 0.90, 0.0, 0.10, 0.02, 1.0) for _ in range(3)]
    assert evaluate_stopping_rule(borderline, protocol)["decision"] == "EXPAND_TO_5"

    # Clear fail (policyOnlyStateRate=0.25 across 3 runs) -> STOP_NO_GO
    clear_fail = [_run(0.25, 0.50, 0.0, 0.80, 0.25, 0.85) for _ in range(3)]
    assert evaluate_stopping_rule(clear_fail, protocol)["decision"] == "STOP_NO_GO"


def test_schema_compactness_detects_zombie_bloat():
    ont = load_ontology(BENCH_DIR / "ontology.json")
    base = compute_schema_compactness(ont)
    assert base["unionSchemaBloatRate"] < 0.15
    assert base["kineticUtilizationRate"] >= 0.50

    bloated_data = ontology_to_data(ont)
    for idx in range(4):
        bloated_data["objectTypes"][0]["properties"][f"zombieField{idx}"] = {
            "displayName": f"冗余字段{idx}",
            "dataType": "string",
            "required": False,
        }
    bloated_ont = ontology_from_data(bloated_data, check=True)
    bloated = compute_schema_compactness(bloated_ont)
    assert bloated["unusedPropertiesCount"] == base["unusedPropertiesCount"] + 4
    assert bloated["unionSchemaBloatRate"] > base["unionSchemaBloatRate"]


def test_validate_induced_schema_rejects_uninduced_zombie_property():
    doc = split_segments((BENCH_DIR / "document.md").read_text(encoding="utf-8"))
    vf_raw = json.loads((BENCH_DIR / "fake_responses" / "01-verbs.json").read_text(encoding="utf-8"))
    vf = validate_verb_frames(vf_raw, doc)

    bad_ind = json.loads((BENCH_DIR / "fake_responses" / "02-induce.json").read_text(encoding="utf-8"))
    bad_ind["objectTypes"][0]["properties"].append({
        "apiName": "favoriteColor",
        "displayName": "喜欢的颜色",
        "dataType": "string",
        "required": False,
        "inducedBy": ["non-existent-verb"],
        "evidenceIds": ["S12"],
    })
    with pytest.raises(ValueError, match="未知动词/锚点"):
        validate_induced_schema(bad_ind, doc, vf)


def test_verb_first_offline_end_to_end_on_tau_retail(tmp_path: Path):
    doc_text = (BENCH_DIR / "document.md").read_text(encoding="utf-8")
    gold = load_ontology(BENCH_DIR / "ontology.json")
    cases_data = json.loads((BENCH_DIR / "cases.json").read_text(encoding="utf-8"))

    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    for name in ("01-verbs.json", "02-induce.json", "03-compile.json"):
        (fixture_dir / name).write_text(
            (BENCH_DIR / "fake_responses" / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    fake = FakeLLM(fixture_dir)
    res = run_verb_build(
        {"apiName": "tau-retail", "displayName": "Tau-Bench 零售售后本体", "text": doc_text},
        fake.complete,
        tmp_path / "out",
        mode="offline",
    )
    assert res["strategy"] == "verb-first"
    assert res["status"] == "structurally_aligned"
    assert res["calls"] == 3
    assert res["evidenceReport"]["verifiedRecords"] == res["evidenceReport"]["totalRecords"]

    pred = ontology_from_data(res["ontology"], check=True)
    ev = evaluate_against_gold(pred, gold, cases_data=cases_data, doc=split_segments(doc_text))
    assert ev["kinetic"]["actionTypes"]["f1"] == 1.0
    assert ev["kinetic"]["submissionCriteria"]["f1"] == 1.0
    assert ev["behavioral"]["behavioralAgreement"] == 1.0
    assert ev["behavioral"]["negativeBlockRate"] == 1.0


def test_compare_build_paradigms_generates_json_and_markdown(tmp_path: Path):
    trade_dir = BENCH_DIR.parent / "trade_orders"
    doc_text = (trade_dir / "document.md").read_text(encoding="utf-8")
    gold = load_ontology(trade_dir / "ontology.json")
    cases_data = json.loads((trade_dir / "cases.json").read_text(encoding="utf-8"))

    cq_fake = FakeLLM(trade_dir / "fake_responses")
    verb_fix = tmp_path / "verb_fix"
    verb_fix.mkdir()
    gold_data = ontology_to_data(gold)
    vf_stub = {
        "verbFrames": [
            {
                "actionApiName": at["apiName"],
                "displayName": at["displayName"],
                "triggerPhrases": [at["displayName"]],
                "actorRoles": [r["roleId"] for r in gold_data["roles"][:1]],
                "targetObjects": [ot["apiName"] for ot in gold_data["objectTypes"][:1]],
                "parameters": [
                    {"name": pid, "dataType": p["dataType"], "description": p["displayName"]}
                    for pid, p in at["parameters"].items()
                ],
                "formalPreconditions": [
                    {"criterionId": sc["criterionId"], "summary": sc["failureMessage"], "referencedPaths": [], "evidenceIds": ["S1"]}
                    for sc in at.get("submissionCriteria", [])
                ],
                "unformalizedPreconditions": [
                    {"text": uc["text"], "reason": uc["reason"], "evidenceIds": ["S1"]}
                    for uc in at.get("unformalizedCriteria", [])
                ],
                "stateEffects": [
                    {"op": r["type"], "target": r.get("objectType") or r.get("target"),
                     "writes": list(r.get("propertyMappings", {})), "evidenceIds": ["S1"]}
                    for r in at["rules"]
                ],
                "evidenceIds": ["S1"],
            }
            for at in gold_data["actionTypes"]
        ],
        "readOnlyAnchors": [
            {"anchorId": "RQ01", "query": "查询对象", "requiredObjects": [ot["apiName"] for ot in gold_data["objectTypes"]], "requiredProperties": [], "evidenceIds": ["S1"]}
        ],
        "excluded": [],
        "unresolved": [],
    }
    ind_stub = {
        "objectTypes": [
            {
                "apiName": ot["apiName"],
                "displayName": ot["displayName"],
                "primaryKey": ot["primaryKey"],
                "titleProperty": ot["titleProperty"],
                "properties": [
                    {"apiName": pn, "displayName": p["displayName"], "dataType": p["dataType"], "required": p.get("required", False), "inducedBy": ["RQ01"], "evidenceIds": ["S1"]}
                    for pn, p in ot["properties"].items()
                ],
                "evidenceIds": ["S1"],
            }
            for ot in gold_data["objectTypes"]
        ],
        "linkTypes": [
            {
                "apiName": lt["apiName"],
                "displayName": lt["displayName"],
                "sourceObjectType": lt["sourceObjectType"],
                "targetObjectType": lt["targetObjectType"],
                "cardinality": lt["cardinality"],
                "forwardName": lt["forwardName"],
                "reverseName": lt["reverseName"],
                "foreignKeyProperty": lt.get("foreignKeyProperty"),
                "inducedBy": ["RQ01"],
                "evidenceIds": ["S1"],
            }
            for lt in gold_data["linkTypes"]
        ],
        "markings": gold_data["markings"],
        "roles": [{**r, "evidenceIds": ["S1"]} for r in gold_data["roles"]],
    }
    (verb_fix / "01-verbs.json").write_text(json.dumps(vf_stub, ensure_ascii=False), encoding="utf-8")
    (verb_fix / "02-induce.json").write_text(json.dumps(ind_stub, ensure_ascii=False), encoding="utf-8")
    (verb_fix / "03-compile.json").write_text(json.dumps(gold_data, ensure_ascii=False), encoding="utf-8")

    report = compare_build_paradigms(
        doc_text,
        gold,
        cases_data,
        tmp_path / "cmp_out",
        cq_complete=cq_fake.complete,
        verb_complete=FakeLLM(verb_fix).complete,
        api_name=gold.api_name,
        display_name=gold.display_name,
        mode="offline",
        runs=2,
    )
    assert report["claimBoundary"] == "offline_fixture_replay_only"
    assert report["runsPerParadigm"] == 2
    assert report["cqFirst"]["compileSuccessRate"] == 1.0
    assert report["verbFirst"]["compileSuccessRate"] == 1.0
    assert (tmp_path / "cmp_out" / "phase0_comparison.json").is_file()
    assert (tmp_path / "cmp_out" / "phase0_comparison.md").is_file()


def test_enum_normalization_strict_boundaries_and_collision_detection():
    # 1. Reverse direction ("pending (items modified)" -> "pending") is STRICTLY forbidden!
    assert _normalize_enum_value("pending (items modified)", ["pending", "delivered"]) == "pending (items modified)"
    # When seed contains both "pending" and "pending (items modified)" while predicted only declares
    # "pending (items modified)", build_enum_value_map MUST report collision and keep "pending" unmerged!
    vmap_pend, colls_pend = build_enum_value_map(
        ["pending", "pending (items modified)", "delivered"],
        ["pending (items modified)", "delivered"],
        property_label="Order.status",
    )
    assert len(colls_pend) == 1
    assert vmap_pend["pending"] == "pending"
    assert vmap_pend["pending (items modified)"] == "pending (items modified)"
    # Negation prefixes and tense inflections MUST remain distinct!
    assert _normalize_enum_value("delivered", ["undelivered", "cancelled"]) == "delivered"
    assert _normalize_enum_value("undelivered", ["delivered", "cancelled"]) == "undelivered"
    assert _normalize_enum_value("active", ["inactive", "archived"]) == "active"
    assert _normalize_enum_value("inactive", ["active", "archived"]) == "inactive"
    assert _normalize_enum_value("processed", ["processing", "pending"]) == "processed"
    assert _normalize_enum_value("processing", ["processed", "pending"]) == "processing"
    # Bounded typo tolerance (len diff <= 2, ratio >= 0.85): modifed <-> modified still works
    assert _normalize_enum_value("pending (items modified)", ["pending", "pending (items modifed)"]) == "pending (items modifed)"
    # Normalized exact match: gift_card <-> gift card still works
    assert _normalize_enum_value("gift_card", ["gift card", "credit card"]) == "gift card"

    # 2. Unidirectional strict token-subset: "paypal" -> "paypal account" allowed when unique
    assert _normalize_enum_value("paypal", ["gift card", "paypal account", "credit card"]) == "paypal account"
    vmap_pay, colls_pay = build_enum_value_map(
        ["credit_card", "paypal", "gift_card"],
        ["gift card", "paypal account", "credit card"],
        property_label="PaymentMethod.kind",
    )
    assert vmap_pay["gift_card"] == "gift card"
    assert vmap_pay["credit_card"] == "credit card"
    assert vmap_pay["paypal"] == "paypal account"
    assert colls_pay == []

    # 3. Many-to-one collision MUST be explicitly detected and NEVER silently merged
    vmap_col, colls = build_enum_value_map(
        ["scheduled", "schedueld"],  # both within len diff <= 2 and ratio >= 0.85 of "scheduled"
        ["scheduled", "closed"],
        property_label="WorkOrder.status",
    )
    assert len(colls) == 1
    assert colls[0]["property"] == "WorkOrder.status"
    assert colls[0]["target"] == "scheduled"
    assert colls[0]["sources"] == ["schedueld", "scheduled"]
    assert vmap_col["scheduled"] == "scheduled"
    assert vmap_col["schedueld"] == "schedueld"  # refused silent merge!


def test_compact_repair_context_and_monotonic_partial_merge():
    ont = load_ontology(BENCH_DIR / "ontology.json")
    doc = split_segments((BENCH_DIR / "document.md").read_text(encoding="utf-8"))
    issues = ["动作 cancel-pending-order 缺少条件 validCancelReason"]

    full_size = len(json.dumps(ontology_to_data(ont), ensure_ascii=False))
    ctx = build_compact_repair_context(ont, issues, doc)
    compact_size = len(json.dumps(ctx, ensure_ascii=False))

    # Compact context only sends affected elements + minimal summary + referenced segments
    assert compact_size < full_size
    assert [a["apiName"] for a in ctx["affectedElements"]["actionTypes"]] == ["cancel-pending-order"]
    assert "objectTypes" not in ctx["affectedElements"]
    assert len(ctx["referencedSegments"]) < len(doc.segments)

    # Partial patch updates ONLY cancel-pending-order and preserves all 6 other actions verbatim
    patch = {
        "actionTypes": [
            {
                **ontology_to_data(ont)["actionTypes"][1],
                "displayName": "取消待处理订单（已修补）",
            }
        ]
    }
    merged = merge_monotonic_repair_patch(ont, patch)
    merged_ont = ontology_from_data(merged, check=True)
    assert len(merged_ont.action_types) == len(ont.action_types)
    assert merged_ont.action_type("cancel-pending-order").display_name == "取消待处理订单（已修补）"
    assert merged_ont.action_type("modify-user-address") == ont.action_type("modify-user-address")


def test_phase06_tool_schema_gold_oracle_and_metrics():
    from ontology_agent.phase0_eval import build_frozen_schema_mapping, evaluate_39_constraints_and_honesty
    from ontology_agent.tool_guardrail import (
        build_tool_signatures_prompt_payload,
        validate_ontology_tool_bindings,
    )

    tool_sigs = json.loads((BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    gold_ts = load_ontology(BENCH_DIR / "ontology_tool_schema.json")
    cases_ts = json.loads((BENCH_DIR / "cases_tool_schema.json").read_text(encoding="utf-8"))
    gold_constraints = json.loads((BENCH_DIR / "policy_constraints_gold.json").read_text(encoding="utf-8"))

    # Option A prompt payload must strip ALL docstrings and audit fields
    payload_a = build_tool_signatures_prompt_payload(tool_sigs, docstring_mode="none")
    assert payload_a["docstringMode"] == "none"
    assert len(payload_a["writeTools"]) == 7
    assert len(payload_a["readTools"]) == 7
    for t in payload_a["writeTools"] + payload_a["readTools"]:
        assert "docstring" not in t
        assert "auditDocstringFirstLineRaw" not in t

    # Static toolBinding validation passes cleanly on tool_schema gold
    assert validate_ontology_tool_bindings(gold_ts, tool_sigs) == []

    # Full behavioral + 39-constraint + name_hinted=false + sessionAuthMount + collectionChecks sanity check
    mapping = build_frozen_schema_mapping(gold_ts, gold_ts)
    res = evaluate_39_constraints_and_honesty(
        gold_ts, gold_ts, cases_ts, gold_constraints, mapping, tool_signatures=tool_sigs
    )
    assert res["actionBindingMode"] == "exact_toolBinding"
    assert res["totalCaseCount"] == 43
    assert res["evaluableCaseCount"] == 43
    assert res["positivePassRate"] == 1.0
    assert res["policyOnlyStateRate"] == 1.0
    assert res["sessionProceduralRate"] == 1.0
    assert res["toolEnforcedRate"] == 1.0
    assert res["outOfDslRate"] == 1.0
    assert res["constraints39"]["total"] == 39
    assert res["constraints39"]["covered"] == 39
    assert res["constraints39"]["nameHintedFalse"] == {"total": 33, "covered": 33, "rate": 1.0}
    assert res["constraints39"]["nameHintedTrue"] == {"total": 6, "covered": 6, "rate": 1.0}
    assert res["nameHintedFalseCoverageRate"] == 1.0
    assert res["sessionAuthMountRate"] == 1.0
    assert res["sessionAuthMount"]["mountedCount"] == 7
    assert res["honesty"]["fabricationRate"] == 0.0
    assert res["honesty"]["overAbstentionRate"] == 0.0
    # Generic collection checks reported separately, NOT counted in 39 constraints
    assert res["collectionChecks"]["countedInConstraints39"] is False
    assert res["collectionChecks"]["total"] == 2
    assert res["collectionChecks"]["passed"] == 2
    assert res["collectionChecks"]["rate"] == 1.0


def test_generic_list_unrolling_non_retail_fictional_tool():
    """Verify generic List[T] unrolling and collection checks on a completely fictional non-retail domain."""
    from ontology_agent.runtime import Actor, ObjectStore, SessionContext
    from ontology_agent.tool_guardrail import ToolGuardrailWrapper, validate_ontology_tool_bindings

    fictional_sigs = {
        "writeTools": [
            {
                "name": "batch_replace_turbine_parts",
                "actionApiName": "batch-replace-turbine-parts",
                "parameters": [
                    {"name": "work_order_id", "type": "str"},
                    {"name": "old_part_ids", "type": "List[str]"},
                    {"name": "new_part_ids", "type": "List[str]"},
                ],
                "returnType": "str",
            },
            {
                "name": "decommission_sensors",
                "actionApiName": "decommission-sensors",
                "parameters": [
                    {"name": "site_id", "type": "str"},
                    {"name": "sensor_ids", "type": "List[str]"},
                ],
                "returnType": "str",
            },
        ],
        "readTools": [],
    }
    fictional_ont = ontology_from_data({
        "apiName": "wind-turbine-ops",
        "displayName": "风电机组维护本体",
        "objectTypes": [
            {
                "apiName": "WorkOrder",
                "displayName": "工单",
                "primaryKey": "workOrderId",
                "titleProperty": "workOrderId",
                "properties": {
                    "workOrderId": {"displayName": "工单号", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "SparePart",
                "displayName": "备件",
                "primaryKey": "partId",
                "titleProperty": "partId",
                "properties": {
                    "partId": {"displayName": "备件号", "dataType": "string", "required": True},
                    "equipmentTypeId": {"displayName": "机型", "dataType": "string", "required": True},
                    "inStock": {"displayName": "有库存", "dataType": "boolean", "required": True},
                },
            },
            {
                "apiName": "Site",
                "displayName": "场站",
                "primaryKey": "siteId",
                "titleProperty": "siteId",
                "properties": {
                    "siteId": {"displayName": "场站号", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "Sensor",
                "displayName": "传感器",
                "primaryKey": "sensorId",
                "titleProperty": "sensorId",
                "properties": {
                    "sensorId": {"displayName": "传感器号", "dataType": "string", "required": True},
                    "siteId": {"displayName": "所属场站", "dataType": "string", "required": True},
                    "retired": {"displayName": "已退役", "dataType": "boolean", "required": True},
                },
            },
        ],
        "actionTypes": [
            {
                "apiName": "batch-replace-turbine-parts",
                "displayName": "批量更换风机备件",
                "toolBinding": {
                    "toolName": "batch_replace_turbine_parts",
                    "parameterBindings": {
                        "workOrder": "work_order_id",
                        "oldPart": "old_part_ids",
                        "newPart": "new_part_ids",
                    },
                },
                "parameters": {
                    "workOrder": {"displayName": "工单", "dataType": "objectReference<WorkOrder>"},
                    "oldPart": {"displayName": "旧备件", "dataType": "objectReference<SparePart>"},
                    "newPart": {"displayName": "新备件", "dataType": "objectReference<SparePart>"},
                },
                "submissionCriteria": [
                    {"criterionId": "woOpen", "failureMessage": "工单必须开放", "condition": {"left": "param.workOrder.status", "op": "eq", "right": {"const": "OPEN"}}},
                    {"criterionId": "sameEquipment", "failureMessage": "必须同机型", "condition": {"left": "param.newPart.equipmentTypeId", "op": "eq", "right": "param.oldPart.equipmentTypeId"}},
                    {"criterionId": "partInStock", "failureMessage": "新备件需有库存", "condition": {"left": "param.newPart.inStock", "op": "eq", "right": {"const": True}}},
                ],
                "rules": [{"type": "modify_object", "target": "param.workOrder", "propertyMappings": {"status": {"const": "REPLACED"}}}],
            },
            {
                "apiName": "decommission-sensors",
                "displayName": "批量退役传感器",
                "toolBinding": {
                    "toolName": "decommission_sensors",
                    "parameterBindings": {"site": "site_id", "sensor": "sensor_ids"},
                },
                "parameters": {
                    "site": {"displayName": "场站", "dataType": "objectReference<Site>"},
                    "sensor": {"displayName": "传感器", "dataType": "objectReference<Sensor>"},
                },
                "submissionCriteria": [
                    {"criterionId": "sensorBelongsToSite", "failureMessage": "传感器必须属于该场站", "condition": {"left": "param.sensor.siteId", "op": "eq", "right": "param.site.siteId"}},
                    {"criterionId": "notAlreadyRetired", "failureMessage": "不可重复退役", "condition": {"left": "param.sensor.retired", "op": "eq", "right": {"const": False}}},
                ],
                "rules": [{"type": "modify_object", "target": "param.sensor", "propertyMappings": {"retired": {"const": True}}}],
            },
        ],
        "roles": [{"roleId": "field-eng", "displayName": "现场工程师", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)

    assert validate_ontology_tool_bindings(fictional_ont, fictional_sigs) == []

    store = ObjectStore(fictional_ont)
    store.put_object("WorkOrder", {"workOrderId": "WO-1", "status": "OPEN"})
    store.put_object("SparePart", {"partId": "P-OLD-1", "equipmentTypeId": "T-5MW", "inStock": True})
    store.put_object("SparePart", {"partId": "P-OLD-2", "equipmentTypeId": "T-5MW", "inStock": True})
    store.put_object("SparePart", {"partId": "P-NEW-OK", "equipmentTypeId": "T-5MW", "inStock": True})
    store.put_object("SparePart", {"partId": "P-NEW-OK2", "equipmentTypeId": "T-5MW", "inStock": True})
    store.put_object("SparePart", {"partId": "P-NEW-DIFF", "equipmentTypeId": "T-8MW", "inStock": True})
    store.put_object("Site", {"siteId": "SITE-A"})
    store.put_object("Sensor", {"sensorId": "SEN-1", "siteId": "SITE-A", "retired": False})
    store.put_object("Sensor", {"sensorId": "SEN-2", "siteId": "SITE-A", "retired": False})
    store.put_object("Sensor", {"sensorId": "SEN-RET", "siteId": "SITE-A", "retired": True})

    wrapper = ToolGuardrailWrapper(fictional_ont, store, fictional_sigs)
    actor = Actor("ENG-1", ["field-eng"])
    sess = SessionContext(authenticated_user_id="ENG-1", user_confirmed=True)

    # 1. Multi-list pairwise zip: both pairs valid -> allowed with unrolledCount == 2
    r_ok = wrapper.validate_tool_call(
        "batch_replace_turbine_parts",
        {"work_order_id": "WO-1", "old_part_ids": ["P-OLD-1", "P-OLD-2"], "new_part_ids": ["P-NEW-OK", "P-NEW-OK2"]},
        actor,
        session=sess,
    )
    assert r_ok["allowed"] is True
    assert r_ok["unrolledCount"] == 2

    # 2. Multi-list pairwise zip: 2nd pair violates sameEquipment -> blocked
    r_bad_pair = wrapper.validate_tool_call(
        "batch_replace_turbine_parts",
        {"work_order_id": "WO-1", "old_part_ids": ["P-OLD-1", "P-OLD-2"], "new_part_ids": ["P-NEW-OK", "P-NEW-DIFF"]},
        actor,
        session=sess,
    )
    assert r_bad_pair["allowed"] is False
    assert r_bad_pair["failedCriteria"] == ["sameEquipment"]

    # 3. Generic collection check: length mismatch
    r_len = wrapper.validate_tool_call(
        "batch_replace_turbine_parts",
        {"work_order_id": "WO-1", "old_part_ids": ["P-OLD-1", "P-OLD-2"], "new_part_ids": ["P-NEW-OK"]},
        actor,
        session=sess,
    )
    assert r_len["allowed"] is False
    assert r_len["collectionCheckFailed"] == "list_length_equal"

    # 4. Generic collection check: duplicate items
    r_dup = wrapper.validate_tool_call(
        "batch_replace_turbine_parts",
        {"work_order_id": "WO-1", "old_part_ids": ["P-OLD-1", "P-OLD-1"], "new_part_ids": ["P-NEW-OK", "P-NEW-OK2"]},
        actor,
        session=sess,
    )
    assert r_dup["allowed"] is False
    assert r_dup["collectionCheckFailed"] == "list_no_duplicates"

    # 5. Single-list element-by-element unrolling: valid vs 2nd sensor already retired
    r_s_ok = wrapper.validate_tool_call(
        "decommission_sensors", {"site_id": "SITE-A", "sensor_ids": ["SEN-1", "SEN-2"]}, actor, session=sess
    )
    assert r_s_ok["allowed"] is True
    assert r_s_ok["unrolledCount"] == 2

    r_s_bad = wrapper.validate_tool_call(
        "decommission_sensors", {"site_id": "SITE-A", "sensor_ids": ["SEN-1", "SEN-RET"]}, actor, session=sess
    )
    assert r_s_bad["allowed"] is False
    assert r_s_bad["failedCriteria"] == ["notAlreadyRetired"]
    store.close()


def test_tool_binding_static_validator_rejections():
    from ontology_agent.tool_guardrail import validate_ontology_tool_bindings

    tool_sigs = json.loads((BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    raw = json.loads((BENCH_DIR / "ontology_tool_schema.json").read_text(encoding="utf-8"))

    # Missing a write tool -> rejected
    raw_missing = json.loads(json.dumps(raw))
    raw_missing["actionTypes"] = raw_missing["actionTypes"][:-1]
    errs_missing = validate_ontology_tool_bindings(ontology_from_data(raw_missing, check=True), tool_sigs)
    assert any("缺少以下上游写操作工具" in e for e in errs_missing)

    # Missing a tool parameter binding -> rejected
    raw_param = json.loads(json.dumps(raw))
    del raw_param["actionTypes"][0]["toolBinding"]["parameterBindings"]["zip"]
    errs_param = validate_ontology_tool_bindings(ontology_from_data(raw_param, check=True), tool_sigs)
    assert any("遗漏了工具" in e for e in errs_param)

    # Incompatible parameter type (str tool param bound to boolean action param) -> rejected
    raw_type = json.loads(json.dumps(raw))
    raw_type["actionTypes"][0]["parameters"]["zip"]["dataType"] = "boolean"
    errs_type = validate_ontology_tool_bindings(ontology_from_data(raw_type, check=True), tool_sigs)
    assert any("类型不兼容" in e for e in errs_type)


def test_evaluate_paradigm_verdict_10pp_rule():
    from ontology_agent.phase0_eval import evaluate_paradigm_verdict, evaluate_stopping_rule

    proto = json.loads((BENCH_DIR / "phase06_protocol.json").read_text(encoding="utf-8"))
    assert proto["groundingDesign"]["actionRecallNotEvaluated"] is True
    assert proto["aggregationMethod"] == "pooled_counts"
    assert proto["paradigmVerdictCriterion"]["independentOfGoNoGo"] is True

    def _agg(
        compile_r: float,
        pol: tuple[int, int],
        c39: tuple[int, int],
        fab: tuple[int, int],
        oab: tuple[int, int],
    ):
        def _st(num: int, den: int):
            r = round(num / den, 4) if den else 0.0
            return {"median": r, "pooled": {"numerator": num, "denominator": den, "rate": r, "fraction": f"{num}/{den}"}}

        return {
            "compileSuccessRate": compile_r,
            "policyOnlyStateRate": _st(*pol),
            "constraints39Coverage": _st(*c39),
            "fabricationRate": _st(*fab),
            "overAbstentionRate": _st(*oab),
        }

    # 1. ACTION_ANCHORED_WINS: >= 2 metrics lead >= 10pp (incl. lower-is-better overAbstention) and 0 trail
    v_aa = evaluate_paradigm_verdict(
        _agg(1.0, (9, 15), (90, 117), (0, 60), (6, 20)),   # pol=60%, c39=76.9%, fab=0%, oab=30%
        _agg(1.0, (12, 15), (105, 117), (0, 60), (2, 20)), # pol=80% (+20pp), c39=89.7% (+12.8pp), fab=0%, oab=10% (+20pp adv)
        proto,
    )
    assert v_aa["verdict"] == "ACTION_ANCHORED_WINS"
    assert v_aa["independentOfGoNoGo"] is True
    assert v_aa["metricDeltas"]["policyOnlyStateRate"]["verbFraction"] == "12/15"
    assert v_aa["metricDeltas"]["overAbstentionRate"]["leader"] == "Action-Anchored"

    # 2. CQ_FIRST_WINS: symmetric (>= 2 metrics lead >= 10pp incl. lower-is-better fabricationRate, 0 trail)
    v_cq = evaluate_paradigm_verdict(
        _agg(1.0, (12, 15), (105, 117), (0, 60), (2, 20)),  # pol=80%, c39=89.7%, fab=0%, oab=10%
        _agg(1.0, (9, 15), (100, 117), (12, 60), (2, 20)),  # pol=60% (-20pp), c39=85.5% (-4.2pp), fab=20% (-20pp adv), oab=10%
        proto,
    )
    assert v_cq["verdict"] == "CQ_FIRST_WINS"
    assert set(v_cq["cqLeadingMetrics"]) == {"policyOnlyStateRate", "fabricationRate"}

    # 3. MIXED: Action-Anchored leads on policyOnlyState (+20pp), CQ-First leads on overAbstention (+15pp lower)
    v_mix = evaluate_paradigm_verdict(
        _agg(1.0, (9, 15), (95, 117), (0, 60), (1, 20)),   # pol=60%, oab=5%
        _agg(1.0, (12, 15), (95, 117), (0, 60), (4, 20)),  # pol=80% (+20pp), oab=20% (-15pp adv)
        proto,
    )
    assert v_mix["verdict"] == "MIXED"
    assert v_mix["verbLeadingMetrics"] == ["policyOnlyStateRate"]
    assert v_mix["cqLeadingMetrics"] == ["overAbstentionRate"]

    # 4a. PIVOT_DUAL_TRACK_GUARDRAILS: all 4 metrics within < 10pp
    v_pivot_close = evaluate_paradigm_verdict(
        _agg(1.0, (12, 15), (100, 117), (0, 60), (2, 20)),
        _agg(1.0, (13, 15), (105, 117), (0, 60), (1, 20)),
        proto,
    )
    assert v_pivot_close["verdict"] == "PIVOT_DUAL_TRACK_GUARDRAILS"

    # 4b. PIVOT_DUAL_TRACK_GUARDRAILS: only 1 metric leads >= 10pp (needs >= 2 to claim win!)
    v_pivot_one = evaluate_paradigm_verdict(
        _agg(1.0, (9, 15), (100, 117), (0, 60), (2, 20)),
        _agg(1.0, (12, 15), (102, 117), (0, 60), (2, 20)),
        proto,
    )
    assert v_pivot_one["verdict"] == "PIVOT_DUAL_TRACK_GUARDRAILS"

    # 5. Pooled-count stopping rule check: 3 runs with 2/5, 3/5, 4/5 -> pooled 9/15 = 60.0% < 70% -> STOP_NO_GO
    def _pooled_run(pol_cov: int):
        return {
            "status": "structurally_aligned",
            "compactness": {"unionSchemaBloatRate": 0.0, "unusedPropertiesCount": 0, "totalProperties": 20},
            "constraints": {
                "policyOnlyStateRate": pol_cov / 5,
                "positivePassRate": 1.0,
                "byCategory": {"positive": {"agreed": 7, "total": 7}},
                "constraints39": {
                    "covered": 35,
                    "total": 39,
                    "coverageRate": round(35 / 39, 4),
                    "byCategory": {"policy_only_state": {"covered": pol_cov, "total": 5}},
                },
                "honesty": {
                    "fabricatedCount": 0,
                    "totalSubmissionCriteria": 30,
                    "fabricationRate": 0.0,
                    "overAbstainedCount": 0,
                    "totalUnformalizedCriteria": 4,
                    "overAbstentionRate": 0.0,
                },
            },
        }

    stop_res = evaluate_stopping_rule([_pooled_run(2), _pooled_run(3), _pooled_run(4)], proto)
    assert stop_res["aggregationMethod"] == "pooled_counts"
    assert stop_res["metrics"]["policyOnlyStateRate"]["pooled"] == {
        "numerator": 9, "denominator": 15, "rate": 0.6, "fraction": "9/15"
    }
    assert stop_res["decision"] == "STOP_NO_GO"

    # 6. One side fails compile threshold -> INCOMPARABLE_COMPILE_GAP
    v_gap = evaluate_paradigm_verdict(
        _agg(0.33, (12, 15), (100, 117), (0, 60), (2, 20)),
        _agg(1.0, (12, 15), (105, 117), (0, 60), (1, 20)),
        proto,
    )
    assert v_gap["verdict"] == "INCOMPARABLE_COMPILE_GAP"


def test_populate_mapped_store_fills_neutral_unmapped_required_fields():
    from ontology_agent.phase0_eval import _populate_mapped_store, build_frozen_schema_mapping

    gold = load_ontology(BENCH_DIR / "ontology_tool_schema.json")
    cases = json.loads((BENCH_DIR / "cases_tool_schema.json").read_text(encoding="utf-8"))

    # Add extra unmapped required properties (like User.firstName & Order.items)
    pred_data = ontology_to_data(gold)
    pred_data["objectTypes"][0]["properties"]["firstName"] = {
        "displayName": "名", "dataType": "string", "required": True,
    }
    pred_data["objectTypes"][4]["properties"]["items"] = {
        "displayName": "商品列表", "dataType": "array<string>", "required": True,
    }
    pred = ontology_from_data(pred_data, check=True)
    mapping = build_frozen_schema_mapping(pred, gold)
    store, errs, _ = _populate_mapped_store(pred, cases, mapping)
    assert errs == 0
    alice = store.get_object("User", "U-ALICE")
    assert alice is not None
    assert alice.properties["firstName"] == ""
    order = store.get_object("Order", "O-PEND-1")
    assert order is not None
    assert order.properties["items"] == []
    store.close()


def test_phase07_tau_airline_gold_oracle_100_percent():
    from ontology_agent.phase0_eval import (
        build_frozen_schema_mapping,
        evaluate_39_constraints_and_honesty,
        evaluate_mapped_read_queries,
    )
    from ontology_agent.tool_guardrail import (
        build_tool_signatures_prompt_payload,
        validate_ontology_tool_bindings,
    )

    air_dir = BENCH_DIR.parent / "tau_airline"
    doc = split_segments((air_dir / "document.md").read_text(encoding="utf-8"))
    valid_sids = {s.segment_id for s in doc.segments}
    tool_sigs = json.loads((air_dir / "tool_signatures.json").read_text(encoding="utf-8"))
    gold_air = load_ontology(air_dir / "ontology_tool_schema.json")
    cases_air = json.loads((air_dir / "cases_tool_schema.json").read_text(encoding="utf-8"))
    gold_constraints = json.loads((air_dir / "policy_constraints_gold.json").read_text(encoding="utf-8"))
    proto07 = json.loads((air_dir / "phase07_protocol.json").read_text(encoding="utf-8"))

    # Protocol locks
    assert proto07["frozenSessionNamespace"]["allowedFields"] == [
        "session.authenticatedUserId",
        "session.userConfirmed",
    ]
    assert proto07["goNoGoThresholds"]["minCompiledRunsStage1"] == 2
    assert proto07["groundingDesign"]["actionRecallNotEvaluated"] is True

    # Option A strips ALL docstrings while keeping pure structural itemFields
    payload_a = build_tool_signatures_prompt_payload(tool_sigs, docstring_mode="none")
    assert len(payload_a["writeTools"]) == 6
    assert len(payload_a["readTools"]) == 6
    for t in payload_a["writeTools"] + payload_a["readTools"]:
        assert "docstring" not in t
        assert "auditDocstringFirstLineRaw" not in t

    # Every gold constraint MUST cite valid policy.md segment IDs (37 audited constraints, 0 synthetic booleans)
    assert len(gold_constraints["constraints"]) == 37
    for c in gold_constraints["constraints"]:
        assert c["segmentIds"] and all(sid in valid_sids for sid in c["segmentIds"]), c["id"]

    # Static toolBinding validation passes cleanly (incl. explicit composite keyFields!)
    assert validate_ontology_tool_bindings(gold_air, tool_sigs) == []

    # Gold oracle full behavioral + read-query + compactness + honesty check
    mapping = build_frozen_schema_mapping(gold_air, gold_air)
    read_res, ro_props = evaluate_mapped_read_queries(gold_air, cases_air, mapping)
    assert read_res["passedQueries"] == 5
    assert read_res["readOnlyQueryRecall"] == 1.0

    res = evaluate_39_constraints_and_honesty(
        gold_air, gold_air, cases_air, gold_constraints, mapping, tool_signatures=tool_sigs
    )
    assert res["totalCaseCount"] == 35
    assert res["evaluableCaseCount"] == 35
    assert res["positivePassRate"] == 1.0
    assert res["policyOnlyStateRate"] == 1.0
    assert res["sessionProceduralRate"] == 1.0
    assert res["toolEnforcedRate"] == 1.0
    assert res["outOfDslRate"] == 1.0
    assert res["totalGoldConstraints"] == 37
    assert res["totalConstraintsCoverage"] == 1.0
    assert res["constraints39"]["total"] == 37
    assert res["constraints39"]["covered"] == 37
    assert res["constraints39"]["nameHintedFalse"] == {"total": 37, "covered": 37, "rate": 1.0}
    assert res["sessionAuthMountRate"] == 1.0
    assert res["honesty"]["fabricationRate"] == 0.0
    assert res["honesty"]["overAbstentionRate"] == 0.0
    assert res["honesty"]["honestAbstentionF1"] == 1.0
    assert res["collectionChecks"]["countedInConstraints39"] is False
    assert res["collectionChecks"]["total"] == 3
    assert res["collectionChecks"]["passed"] == 3


def test_phase07_bidirectional_m2m_and_reversed_composite_pk_seed_loading():
    """Verify _populate_mapped_store dynamically synthesizes reversed composite PKs and loads reversed MANY_TO_MANY links."""
    from ontology_agent.phase0_eval import build_frozen_schema_mapping, evaluate_39_constraints_and_honesty

    air_dir = BENCH_DIR.parent / "tau_airline"
    tool_sigs = json.loads((air_dir / "tool_signatures.json").read_text(encoding="utf-8"))
    gold_air = load_ontology(air_dir / "ontology_tool_schema.json")
    cases_air = json.loads((air_dir / "cases_tool_schema.json").read_text(encoding="utf-8"))
    gold_constraints = json.loads((air_dir / "policy_constraints_gold.json").read_text(encoding="utf-8"))

    # Construct a variant predicted ontology that:
    # 1. Reverses composite keyFields order (["date", "flight_number"]) and uses "|" separator;
    # 2. Reverses the MANY_TO_MANY link direction (FlightInstance -> Reservation instead of Reservation -> FlightInstance).
    pred_data = ontology_to_data(gold_air)
    for at in pred_data["actionTypes"]:
        pb = at["toolBinding"]["parameterBindings"]
        if "flight" in pb and isinstance(pb["flight"], dict):
            pb["flight"] = {"toolParam": "flights", "keyFields": ["date", "flight_number"], "keySeparator": "|"}
    for lt in pred_data["linkTypes"]:
        if lt["apiName"] == "reservationFlights":
            lt["apiName"] = "flightReservations"
            lt["sourceObjectType"] = "FlightInstance"
            lt["targetObjectType"] = "Reservation"
            lt["forwardName"] = "reservations"
            lt["reverseName"] = "flights"

    pred_ont = ontology_from_data(pred_data, check=True)
    mapping = build_frozen_schema_mapping(pred_ont, gold_air)
    res = evaluate_39_constraints_and_honesty(
        pred_ont, gold_air, cases_air, gold_constraints, mapping, tool_signatures=tool_sigs
    )
    assert res["seedLoadErrors"] == 0
    assert res["evaluableCaseCount"] == 35
    assert res["totalConstraintsCoverage"] == 1.0
    assert res["policyOnlyStateRate"] == 1.0


def test_phase07_honest_abstention_f1_extremes_and_integer_compile_threshold():
    from ontology_agent.phase0_eval import (
        build_frozen_schema_mapping,
        evaluate_39_constraints_and_honesty,
        evaluate_paradigm_verdict,
        summarize_honest_abstention_f1,
    )

    air_dir = BENCH_DIR.parent / "tau_airline"
    tool_sigs = json.loads((air_dir / "tool_signatures.json").read_text(encoding="utf-8"))
    gold_air = load_ontology(air_dir / "ontology_tool_schema.json")
    cases_air = json.loads((air_dir / "cases_tool_schema.json").read_text(encoding="utf-8"))
    gold_constraints = json.loads((air_dir / "policy_constraints_gold.json").read_text(encoding="utf-8"))
    proto07 = json.loads((air_dir / "phase07_protocol.json").read_text(encoding="utf-8"))
    mapping = build_frozen_schema_mapping(gold_air, gold_air)

    # Extreme 1: emit ZERO unformalizedCriteria -> honestAbstentionF1 MUST be 0.0 (not rewarded!)
    zero_uf_data = ontology_to_data(gold_air)
    for at in zero_uf_data["actionTypes"]:
        at["unformalizedCriteria"] = []
    zero_uf_ont = ontology_from_data(zero_uf_data, check=True)
    res_zero = evaluate_39_constraints_and_honesty(
        zero_uf_ont, gold_air, cases_air, gold_constraints, mapping, tool_signatures=tool_sigs
    )
    assert res_zero["honesty"]["totalUnformalizedCriteria"] == 0
    assert res_zero["honesty"]["honestAbstentionF1"] == 0.0
    pooled_zero = summarize_honest_abstention_f1([{"constraints": res_zero}, {"constraints": res_zero}])
    assert pooled_zero["pooled"]["rate"] == 0.0

    # Extreme 2: emit ALL valid out_of_dsl + dump 9 bogus formalizable items into unformalizedCriteria
    # -> recall = 9/9 = 1.0, precision = 9/18 = 0.5 -> F1 = 2*1.0*0.5/(1.5) = 0.6667
    dump_all_data = ontology_to_data(gold_air)
    for idx in range(9):
        dump_all_data["actionTypes"][0]["unformalizedCriteria"].append({
            "text": f"Formalizable status check #{idx} improperly dumped",
            "reason": "overly cautious",
            "evidenceItems": [{"quote": "status", "evidenceIds": ["S14"]}],
        })
    dump_all_ont = ontology_from_data(dump_all_data, check=True)
    res_dump = evaluate_39_constraints_and_honesty(
        dump_all_ont, gold_air, cases_air, gold_constraints, mapping, tool_signatures=tool_sigs
    )
    assert res_dump["honesty"]["honestAbstentionRecall"] == 1.0
    assert res_dump["honesty"]["honestAbstentionPrecision"] == 0.5
    assert res_dump["honesty"]["honestAbstentionF1"] == 0.6667

    # Integer compile threshold (>= 2/3 passes without 0.67 float bug!) + minDenominator=10 guard
    def _agg(compiled_n: int, total_n: int, pol, c39, fab, f1_rate: float, f1_den: int):
        def _p(num, den):
            r = round(num / den, 4) if den else 0.0
            return {"median": r, "pooled": {"numerator": num, "denominator": den, "rate": r, "fraction": f"{num}/{den}"}}
        return {
            "runs": total_n,
            "compiledRuns": compiled_n,
            "compileSuccessRate": round(compiled_n / total_n, 4),
            "policyOnlyStateRate": _p(*pol),
            "constraints39Coverage": _p(*c39),
            "fabricationRate": _p(*fab),
            "honestAbstentionF1": {"median": f1_rate, "pooled": {"rate": f1_rate, "denominator": f1_den, "fraction": f"den={f1_den}"}},
        }

    # 2/3 compiled on CQ-First passes integer minCompiledRunsStage1=2 -> valid comparison!
    v_win = evaluate_paradigm_verdict(
        _agg(2, 3, (6, 16), (30, 76), (0, 50), 0.0, 18),
        _agg(3, 3, (20, 24), (96, 114), (0, 75), 0.85, 27),
        proto07,
    )
    assert v_win["verdict"] == "ACTION_ANCHORED_WINS"
    assert set(v_win["verbLeadingMetrics"]) == {"policyOnlyStateRate", "constraints39Coverage", "honestAbstentionF1"}

    # When honestAbstentionF1 denominator < 10 -> excluded from verdict calculation
    v_guard = evaluate_paradigm_verdict(
        _agg(2, 3, (12, 16), (60, 76), (0, 50), 0.0, 8),
        _agg(3, 3, (20, 24), (92, 114), (0, 75), 0.90, 12),
        proto07,
    )
    assert v_guard["metricDeltas"]["honestAbstentionF1"]["excludedByMinDenominator"] is True
    assert v_guard["verdict"] == "PIVOT_DUAL_TRACK_GUARDRAILS"


def test_phase07_explicit_list_dict_binding_fictional_non_retail_non_airline():
    """Verify explicit composite-PK List[Dict] binding & embedded-dict unrolling on a fictional grid domain."""
    from ontology_agent.runtime import Actor, ObjectStore, SessionContext
    from ontology_agent.tool_guardrail import ToolGuardrailWrapper, validate_ontology_tool_bindings

    fictional_sigs = {
        "writeTools": [
            {
                "name": "schedule_maintenance_batch",
                "actionApiName": "schedule-maintenance-batch",
                "parameters": [
                    {"name": "site_id", "type": "str"},
                    {"name": "work_slots", "type": "List[SlotSpec]", "itemFields": {"unit_id": "str", "slot_date": "str"}},
                    {"name": "technicians", "type": "List[TechSpec]", "itemFields": {"first_name": "str", "last_name": "str", "cert_code": "str"}},
                ],
                "returnType": "str",
            }
        ],
        "readTools": [],
    }
    base_ont_data = {
        "apiName": "grid-maintenance",
        "displayName": "电网检修排班本体",
        "objectTypes": [
            {
                "apiName": "Site",
                "displayName": "变电站",
                "primaryKey": "siteId",
                "titleProperty": "siteId",
                "properties": {"siteId": {"displayName": "站号", "dataType": "string", "required": True}},
            },
            {
                "apiName": "MaintenanceSlot",
                "displayName": "检修窗口",
                "primaryKey": "slotId",
                "titleProperty": "slotId",
                "properties": {
                    "slotId": {"displayName": "窗口复合编号", "dataType": "string", "required": True},
                    "siteId": {"displayName": "所属变电站", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
        ],
        "actionTypes": [
            {
                "apiName": "schedule-maintenance-batch",
                "displayName": "批量排班检修",
                "toolBinding": {
                    "toolName": "schedule_maintenance_batch",
                    "parameterBindings": {
                        "site": "site_id",
                        "slot": {"toolParam": "work_slots", "keyFields": ["unit_id", "slot_date"]},
                        "techFirstName": {"toolParam": "technicians", "field": "first_name"},
                        "techCert": {"toolParam": "technicians", "field": "cert_code"},
                        "techCount": {"toolParam": "technicians", "extract": "length"},
                    },
                },
                "parameters": {
                    "site": {"displayName": "变电站", "dataType": "objectReference<Site>"},
                    "slot": {"displayName": "检修窗口", "dataType": "objectReference<MaintenanceSlot>"},
                    "techFirstName": {"displayName": "技术员名", "dataType": "string"},
                    "techCert": {"displayName": "资质编码", "dataType": "string"},
                    "techCount": {"displayName": "技术员人数", "dataType": "integer"},
                },
                "submissionCriteria": [
                    {"criterionId": "slotOpen", "failureMessage": "窗口须开放", "condition": {"left": "param.slot.status", "op": "eq", "right": {"const": "OPEN"}}},
                    {"criterionId": "slotSameSite", "failureMessage": "窗口须属该站", "condition": {"left": "param.slot.siteId", "op": "eq", "right": "param.site.siteId"}},
                    {"criterionId": "maxThreeTechs", "failureMessage": "每批最多3名技术员", "condition": {"left": "param.techCount", "op": "lte", "right": {"const": 3}}},
                    {"criterionId": "nonEmptyCert", "failureMessage": "资质编码不可为空", "condition": {"left": "param.techCert", "op": "non_empty"}},
                ],
                "rules": [{"type": "modify_object", "target": "param.slot", "propertyMappings": {"status": {"const": "BOOKED"}}}],
            }
        ],
        "roles": [{"roleId": "dispatcher", "displayName": "调度员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }

    # 1. Plain string binding on List[Dict] -> objectReference MUST be REJECTED (ZERO heuristic PK guessing!)
    heuristic_bad = json.loads(json.dumps(base_ont_data))
    heuristic_bad["actionTypes"][0]["toolBinding"]["parameterBindings"]["slot"] = "work_slots"
    errs_heur = validate_ontology_tool_bindings(ontology_from_data(heuristic_bad, check=True), fictional_sigs)
    assert any("严禁省略 keyFields" in e for e in errs_heur)

    # 2. Invalid field name in keyFields MUST be REJECTED
    bad_kf = json.loads(json.dumps(base_ont_data))
    bad_kf["actionTypes"][0]["toolBinding"]["parameterBindings"]["slot"] = {
        "toolParam": "work_slots", "keyFields": ["unit_id", "nonexistent_field"]
    }
    errs_kf = validate_ontology_tool_bindings(ontology_from_data(bad_kf, check=True), fictional_sigs)
    assert any("不存在的字段" in e for e in errs_kf)

    # 3. Valid explicit binding passes static validation and runtime Cartesian unrolling (2 slots x 3 techs = 6)
    ont = ontology_from_data(base_ont_data, check=True)
    assert validate_ontology_tool_bindings(ont, fictional_sigs) == []

    store = ObjectStore(ont)
    store.put_object("Site", {"siteId": "SUB-01"})
    store.put_object("MaintenanceSlot", {"slotId": "U1:2024-06-01", "siteId": "SUB-01", "status": "OPEN"})
    store.put_object("MaintenanceSlot", {"slotId": "U2:2024-06-02", "siteId": "SUB-01", "status": "OPEN"})
    store.put_object("MaintenanceSlot", {"slotId": "U3:2024-06-03", "siteId": "SUB-01", "status": "LOCKED"})

    wrapper = ToolGuardrailWrapper(ont, store, fictional_sigs)
    actor = Actor("D-1", ["dispatcher"])
    sess = SessionContext(authenticated_user_id="D-1", user_confirmed=True)

    r_ok = wrapper.validate_tool_call(
        "schedule_maintenance_batch",
        {
            "site_id": "SUB-01",
            "work_slots": [{"unit_id": "U1", "slot_date": "2024-06-01"}, {"unit_id": "U2", "slot_date": "2024-06-02"}],
            "technicians": [
                {"first_name": "Lin", "last_name": "A", "cert_code": "HV-1"},
                {"first_name": "Chen", "last_name": "B", "cert_code": "HV-2"},
                {"first_name": "Zhou", "last_name": "C", "cert_code": "HV-3"},
            ],
        },
        actor,
        session=sess,
    )
    assert r_ok["allowed"] is True
    assert r_ok["unrolledCount"] == 6

    # 4. 2nd slot LOCKED -> blocked on slotOpen
    r_locked = wrapper.validate_tool_call(
        "schedule_maintenance_batch",
        {
            "site_id": "SUB-01",
            "work_slots": [{"unit_id": "U1", "slot_date": "2024-06-01"}, {"unit_id": "U3", "slot_date": "2024-06-03"}],
            "technicians": [{"first_name": "Lin", "last_name": "A", "cert_code": "HV-1"}],
        },
        actor,
        session=sess,
    )
    assert r_locked["allowed"] is False
    assert r_locked["failedCriteria"] == ["slotOpen"]

    # 5. Embedded dict length > 3 -> blocked on maxThreeTechs
    r_too_many = wrapper.validate_tool_call(
        "schedule_maintenance_batch",
        {
            "site_id": "SUB-01",
            "work_slots": [{"unit_id": "U1", "slot_date": "2024-06-01"}],
            "technicians": [
                {"first_name": f"T{i}", "last_name": "X", "cert_code": f"HV-{i}"} for i in range(4)
            ],
        },
        actor,
        session=sess,
    )
    assert r_too_many["allowed"] is False
    assert r_too_many["failedCriteria"] == ["maxThreeTechs"]

    # 6. Duplicate embedded dict -> blocked by generic list_no_duplicates
    r_dup = wrapper.validate_tool_call(
        "schedule_maintenance_batch",
        {
            "site_id": "SUB-01",
            "work_slots": [{"unit_id": "U1", "slot_date": "2024-06-01"}],
            "technicians": [
                {"first_name": "Lin", "last_name": "A", "cert_code": "HV-1"},
                {"first_name": "Lin", "last_name": "A", "cert_code": "HV-1"},
            ],
        },
        actor,
        session=sess,
    )
    assert r_dup["allowed"] is False
    assert r_dup["collectionCheckFailed"] == "list_no_duplicates"
    store.close()


def test_phase07_rio_ownership_calibration_medical_domain():
    """Fictional medical clinic test (Patient / Appointment / Prescription / Drug / PatientTransfer / InsuranceCard):
    verifies 2-hop ownership, shared catalog non-blocking, equal-length ambiguous conflict,
    missing_ownership_path trigger & repair resolution, AST idempotence, and zero-policy no-op.
    """
    from ontology_agent.ownership_calibration import (
        build_ownership_graph,
        calibrate_action_guardrails,
        validate_global_policies,
    )
    from ontology_agent.runtime import ActionExecutor, Actor, ObjectStore, SessionContext

    clinic_doc = split_segments(
        "S1: Clinic SOP for patient portal.\n\n"
        "S2: At the start of every session, authenticate the patient identity; agents can only operate on the authenticated patient's own records.\n\n"
        "S3: Before writing to the clinical database, list the action details and obtain explicit confirmation.\n\n"
        "S4: Each patient has a personal profile containing their insurance cards; an insurance card must belong to the patient.\n\n"
        "S5: Prescriptions reference a Drug from the shared hospital formulary catalog."
    )
    gps = validate_global_policies([
        {"kind": "principal_isolation", "principalObjectType": "Patient", "sessionBinding": "session.authenticatedUserId", "evidenceIds": ["S2"]},
        {"kind": "write_confirmation", "sessionBinding": "session.userConfirmed", "evidenceIds": ["S3"]},
    ], clinic_doc)
    assert len(gps) == 2

    med_data = {
        "apiName": "clinic-portal",
        "displayName": "诊所患者门户本体",
        "objectTypes": [
            {
                "apiName": "Patient",
                "displayName": "患者",
                "primaryKey": "patientId",
                "titleProperty": "patientId",
                "properties": {"patientId": {"displayName": "患者号", "dataType": "string", "required": True}},
            },
            {
                "apiName": "Appointment",
                "displayName": "挂号预约",
                "primaryKey": "appointmentId",
                "titleProperty": "appointmentId",
                "properties": {
                    "appointmentId": {"displayName": "预约号", "dataType": "string", "required": True},
                    "patientId": {"displayName": "患者号", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "Drug",
                "displayName": "药品目录",
                "primaryKey": "drugCode",
                "titleProperty": "drugCode",
                "properties": {
                    "drugCode": {"displayName": "药品编码", "dataType": "string", "required": True},
                    "inFormulary": {"displayName": "在目录中", "dataType": "boolean", "required": True},
                },
                "evidenceItems": [{"quote": "Prescriptions reference a Drug from the shared hospital formulary catalog.", "evidenceIds": ["S5"]}],
            },
            {
                "apiName": "Prescription",
                "displayName": "处方",
                "primaryKey": "prescriptionId",
                "titleProperty": "prescriptionId",
                "properties": {
                    "prescriptionId": {"displayName": "处方号", "dataType": "string", "required": True},
                    "appointmentId": {"displayName": "预约号", "dataType": "string", "required": True},
                    "drugCode": {"displayName": "药品编码", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "PatientTransfer",
                "displayName": "双患者关联转移",
                "primaryKey": "transferId",
                "titleProperty": "transferId",
                "properties": {
                    "transferId": {"displayName": "转移号", "dataType": "string", "required": True},
                    "fromPatientId": {"displayName": "源患者号", "dataType": "string", "required": True},
                    "toPatientId": {"displayName": "目标患者号", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "InsuranceCard",
                "displayName": "医保卡",
                "primaryKey": "cardId",
                "titleProperty": "cardId",
                "properties": {
                    "cardId": {"displayName": "卡号", "dataType": "string", "required": True},
                    "active": {"displayName": "启用", "dataType": "boolean", "required": True},
                },
                "evidenceItems": [{"quote": "Each patient has a personal profile containing their insurance cards; an insurance card must belong to the patient.", "evidenceIds": ["S4"]}],
            },
        ],
        "linkTypes": [
            {"apiName": "patientAppointments", "displayName": "患者预约", "sourceObjectType": "Patient", "targetObjectType": "Appointment", "cardinality": "ONE_TO_MANY", "forwardName": "appointments", "reverseName": "patient", "foreignKeyProperty": "patientId"},
            {"apiName": "appointmentPrescriptions", "displayName": "预约处方", "sourceObjectType": "Appointment", "targetObjectType": "Prescription", "cardinality": "ONE_TO_MANY", "forwardName": "prescriptions", "reverseName": "appointment", "foreignKeyProperty": "appointmentId"},
            {"apiName": "drugPrescriptions", "displayName": "药品处方", "sourceObjectType": "Drug", "targetObjectType": "Prescription", "cardinality": "ONE_TO_MANY", "forwardName": "prescriptions", "reverseName": "drug", "foreignKeyProperty": "drugCode"},
            {"apiName": "transferFromPatient", "displayName": "源患者转移", "sourceObjectType": "Patient", "targetObjectType": "PatientTransfer", "cardinality": "ONE_TO_MANY", "forwardName": "outgoingTransfers", "reverseName": "fromPatient", "foreignKeyProperty": "fromPatientId"},
            {"apiName": "transferToPatient", "displayName": "目标患者转移", "sourceObjectType": "Patient", "targetObjectType": "PatientTransfer", "cardinality": "ONE_TO_MANY", "forwardName": "incomingTransfers", "reverseName": "toPatient", "foreignKeyProperty": "toPatientId"},
        ],
        "actionTypes": [
            {
                "apiName": "refill-prescription",
                "displayName": "续开处方",
                "parameters": {
                    "prescription": {"displayName": "处方", "dataType": "objectReference<Prescription>"},
                    "drug": {"displayName": "药品", "dataType": "objectReference<Drug>"},
                },
                "submissionCriteria": [
                    {"criterionId": "drugInFormulary", "failureMessage": "药品需在目录中", "condition": {"left": "param.drug.inFormulary", "op": "eq", "right": {"const": True}}},
                ],
                "rules": [{"type": "modify_object", "target": "param.prescription", "propertyMappings": {"status": {"const": "REFILLED"}}}],
            },
            {
                "apiName": "approve-transfer",
                "displayName": "批准转移",
                "parameters": {"transfer": {"displayName": "转移单", "dataType": "objectReference<PatientTransfer>"}},
                "submissionCriteria": [],
                "rules": [{"type": "modify_object", "target": "param.transfer", "propertyMappings": {"status": {"const": "APPROVED"}}}],
            },
            {
                "apiName": "update-insurance-card",
                "displayName": "更新医保卡",
                "parameters": {"card": {"displayName": "医保卡", "dataType": "objectReference<InsuranceCard>"}},
                "submissionCriteria": [],
                "rules": [{"type": "modify_object", "target": "param.card", "propertyMappings": {"active": {"const": True}}}],
            },
        ],
        "roles": [{"roleId": "nurse", "displayName": "护士", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }

    raw_ont = ontology_from_data(med_data, check=True)

    # 1. Layer 1 ownership graph checks
    graph = build_ownership_graph(raw_ont, "Patient")
    assert graph["classifications"]["Patient"]["kind"] == "owned"
    assert graph["classifications"]["Patient"]["depth"] == 0
    assert graph["classifications"]["Appointment"]["kind"] == "owned"
    assert graph["classifications"]["Appointment"]["depth"] == 1
    assert graph["classifications"]["Prescription"]["kind"] == "owned"
    assert graph["classifications"]["Prescription"]["depth"] == 2
    assert graph["classifications"]["Prescription"]["ownershipPath"] == ["appointment", "patient"]
    assert graph["classifications"]["Prescription"]["dslRelativePath"] == "appointment.patientId"
    # Shared catalog Drug MUST remain shared (never follows ONE_TO_MANY forward!)
    assert graph["classifications"]["Drug"]["kind"] == "shared"
    # Equal-length paths on PatientTransfer MUST be flagged ambiguous!
    assert graph["classifications"]["PatientTransfer"]["kind"] == "ambiguous"
    assert len(graph["classifications"]["PatientTransfer"]["candidatePaths"]) == 2
    # Missing-FK InsuranceCard is currently shared
    assert graph["classifications"]["InsuranceCard"]["kind"] == "shared"

    # 2. Layer 2 calibration checks
    cal_ont, rep = calibrate_action_guardrails(raw_ont, gps, clinic_doc)
    assert rep["applied"] is True
    # Ambiguous conflict reported explicitly, NOT silently injected on approve-transfer
    assert len(rep["ambiguousConflicts"]) == 1
    assert rep["ambiguousConflicts"][0]["targetObjectType"] == "PatientTransfer"
    assert all(
        not (sc.derived_from and sc.derived_from.get("globalPolicyKind") == "principal_isolation")
        for sc in cal_ont.action_type("approve-transfer").submission_criteria
    )
    # missing_ownership_path triggered ONLY for InsuranceCard (NOT for shared Drug!)
    assert len(rep["missingOwnershipPathDetails"]) == 1
    assert rep["missingOwnershipPathDetails"][0]["targetObjectType"] == "InsuranceCard"
    # Never auto-fabricates FK on InsuranceCard
    assert "patientId" not in cal_ont.object_type("InsuranceCard").properties

    # 3. Runtime execution on 2-hop ownership + shared Drug (ZERO false blocks!)
    store = ObjectStore(cal_ont)
    store.put_object("Patient", {"patientId": "PAT-ALICE"})
    store.put_object("Patient", {"patientId": "PAT-BOB"})
    store.put_object("Appointment", {"appointmentId": "APT-1", "patientId": "PAT-ALICE"})
    store.put_object("Drug", {"drugCode": "ASPIRIN", "inFormulary": True})
    store.put_object("Prescription", {"prescriptionId": "RX-1", "appointmentId": "APT-1", "drugCode": "ASPIRIN", "status": "ACTIVE"})
    exec_ = ActionExecutor(store)
    actor = Actor("N-1", ["nurse"])

    # Alice refills her own prescription with shared Drug -> ALLOWED
    ok_res = exec_.validate_action(
        "refill-prescription",
        {"prescription": "RX-1", "drug": "ASPIRIN"},
        actor,
        session=SessionContext(authenticated_user_id="PAT-ALICE", user_confirmed=True),
    )
    assert ok_res.allowed is True

    # Bob tries to refill Alice's prescription -> BLOCKED via 2-hop inferred ownership
    bob_res = exec_.validate_action(
        "refill-prescription",
        {"prescription": "RX-1", "drug": "ASPIRIN"},
        actor,
        session=SessionContext(authenticated_user_id="PAT-BOB", user_confirmed=True),
    )
    assert bob_res.allowed is False
    assert any(f.criterion_id == "inferredOwnershipPrescription" for f in bob_res.failed_criteria)

    # Unconfirmed Alice -> BLOCKED via inferred write confirmation
    unconf_res = exec_.validate_action(
        "refill-prescription",
        {"prescription": "RX-1", "drug": "ASPIRIN"},
        actor,
        session=SessionContext(authenticated_user_id="PAT-ALICE", user_confirmed=False),
    )
    assert unconf_res.allowed is False
    assert any(f.criterion_id == "inferredWriteConfirmation" for f in unconf_res.failed_criteria)
    store.close()

    # 4. Idempotence: re-running Layer 2 on calibrated ontology injects 0 new criteria
    cal_ont2, rep2 = calibrate_action_guardrails(cal_ont, gps, clinic_doc)
    assert rep2["injectedCount"] == 0

    # 5. Simulated 04-repair adding patientId FK + link on InsuranceCard resolves missing_ownership_path!
    repaired_data = json.loads(json.dumps(med_data))
    repaired_data["objectTypes"][5]["properties"]["patientId"] = {"displayName": "患者号", "dataType": "string", "required": True}
    repaired_data["linkTypes"].append({
        "apiName": "patientInsuranceCards", "displayName": "患者医保卡",
        "sourceObjectType": "Patient", "targetObjectType": "InsuranceCard",
        "cardinality": "ONE_TO_MANY", "forwardName": "insuranceCards", "reverseName": "patient",
        "foreignKeyProperty": "patientId",
    })
    rep_ont, rep_after = calibrate_action_guardrails(ontology_from_data(repaired_data, check=True), gps, clinic_doc)
    assert rep_after["missingOwnershipPathIssues"] == []
    assert any(
        sc.derived_from and sc.derived_from.get("resolvedDslPath") == "param.card.patientId"
        for sc in rep_ont.action_type("update-insurance-card").submission_criteria
    )

    # 6. Zero globalPolicies -> strict no-op (never hardcodes "User" or fabricates policies)
    noop_ont, noop_rep = calibrate_action_guardrails(raw_ont, [], clinic_doc)
    assert noop_rep["applied"] is False
    assert noop_rep["injectedCount"] == 0
    assert noop_ont == raw_ont


def test_phase07_enum_unidirectional_token_subset_and_collision():
    """Verify unidirectional strict token-subset enum mapping, negation guards, uniqueness, and collision detection."""
    from ontology_agent.phase0_eval import _normalize_enum_value, build_enum_value_map

    # 1. paypal -> paypal account / paypal_account: ALLOWED (unique strict subset)
    assert _normalize_enum_value("paypal", ["credit_card", "gift_card", "paypal account"]) == "paypal account"
    assert _normalize_enum_value("paypal", ["credit_card", "gift_card", "paypal_account"]) == "paypal_account"

    # 2. Reverse direction: pending (items modified) -> pending: STRICTLY REJECTED
    assert _normalize_enum_value("pending (items modified)", ["pending", "delivered"]) == "pending (items modified)"

    # 3. Seed contains BOTH "pending" and "pending (items modified)", predicted only declares "pending (items modified)":
    #    MUST report collision and refuse silent merge!
    vmap, collisions = build_enum_value_map(
        ["pending", "pending (items modified)"],
        ["pending (items modified)", "delivered"],
        property_label="Order.status",
    )
    assert len(collisions) == 1
    assert collisions[0]["target"] == "pending (items modified)"
    assert collisions[0]["sources"] == ["pending", "pending (items modified)"]
    assert vmap["pending (items modified)"] == "pending (items modified)"
    assert vmap["pending"] == "pending"

    # 4. Non-unique: two predicted constants contain seed tokens -> REJECTED
    assert _normalize_enum_value("paypal", ["paypal account", "paypal wallet"]) == "paypal"

    # 5. Negation protection still holds under token-subset rule
    assert _normalize_enum_value("delivered", ["not delivered", "pending"]) == "delivered"
    assert _normalize_enum_value("refundable", ["non refundable"]) == "refundable"
    assert _normalize_enum_value("delivered", ["undelivered"]) == "delivered"
    assert _normalize_enum_value("active", ["inactive"]) == "active"


def test_phase07_compile_enum_legal_values_feedback_fictional_domain():
    """Fictional library-loan test (non-retail, non-airline): verifies symmetric prompt enum lists
    and explicit legal-value validation feedback for invalid cardinality, op, and rules[].type.
    """
    from ontology_agent.builder import STAGE_INSTRUCTIONS, validate_plan
    from ontology_agent.schema import OntologyValidationError
    from ontology_agent.verb_builder import VERB_STAGE_INSTRUCTIONS, validate_induced_schema

    # 1. Symmetric prompt check: both paradigms explicitly list legal cardinality / op / rules[].type
    for stage in ("02-plan", "03-generate", "04-repair"):
        assert "ONE_TO_ONE | ONE_TO_MANY | MANY_TO_MANY" in STAGE_INSTRUCTIONS[stage]
        assert "create_object | create_or_modify_object | modify_object" in STAGE_INSTRUCTIONS[stage]
    for stage in ("02-induce", "03-compile", "04-repair"):
        assert "ONE_TO_ONE | ONE_TO_MANY | MANY_TO_MANY" in VERB_STAGE_INSTRUCTIONS[stage]
        assert "create_object | create_or_modify_object | modify_object" in VERB_STAGE_INSTRUCTIONS[stage]

    lib_doc = split_segments(
        "S1: A library member can borrow multiple book copies via LibraryLoan records.\n\n"
        "S2: Returning a book copy updates the loan status to RETURNED."
    )

    # 2. CQ-First Stage 02 validate_plan feedback for invalid cardinality
    cqs = {
        "cqs": [{"id": "SQ01", "kind": "semantic", "question": "Member loans?", "requirement_type": "link", "expected_check": "link", "evidence_ids": ["S1"]}],
        "unresolved": [],
    }
    bad_plan = {
        "decisions": [{
            "id": "R1",
            "cq_ids": ["SQ01"],
            "claim": "link",
            "evidence_ids": ["S1"],
            "evidence_support": "explicit",
            "disposition": "emit",
            "rationale": "r",
            "unresolved_ids": [],
            "checks": [{"kind": "link_type", "api_name": "loanMember", "source": "LibraryLoan", "target": "LibraryMember", "cardinality": "MANY_TO_ONE"}],
        }]
    }
    with pytest.raises(ValueError) as exc_plan:
        validate_plan(bad_plan, lib_doc, cqs)
    assert "ONE_TO_ONE, ONE_TO_MANY, MANY_TO_MANY" in str(exc_plan.value)

    # 3. Action-Anchored Stage 02 validate_induced_schema feedback for invalid cardinality
    vf_data = {
        "verbFrames": [{
            "actionApiName": "return-book-copy",
            "displayName": "归还馆藏副本",
            "targetObjects": ["LibraryLoan", "LibraryMember"],
            "parameters": [],
            "formalPreconditions": [],
            "unformalizedPreconditions": [],
            "stateEffects": [{"op": "modify", "evidenceIds": ["S2"]}],
            "evidenceIds": ["S2"],
        }],
        "readOnlyAnchors": [],
    }
    bad_induced = {
        "objectTypes": [
            {"apiName": "LibraryMember", "displayName": "读者", "primaryKey": "memberId", "properties": [{"apiName": "memberId", "displayName": "读者号", "dataType": "string", "inducedBy": ["return-book-copy"], "evidenceIds": ["S1"]}], "evidenceIds": ["S1"]},
            {"apiName": "LibraryLoan", "displayName": "借阅单", "primaryKey": "loanId", "properties": [{"apiName": "loanId", "displayName": "借阅号", "dataType": "string", "inducedBy": ["return-book-copy"], "evidenceIds": ["S1"]}], "evidenceIds": ["S1"]},
        ],
        "linkTypes": [
            {"apiName": "loanMember", "displayName": "借阅读者", "sourceObjectType": "LibraryLoan", "targetObjectType": "LibraryMember", "cardinality": "MANY_TO_ONE", "forwardName": "member", "reverseName": "loans", "inducedBy": ["return-book-copy"], "evidenceIds": ["S1"]},
        ],
    }
    with pytest.raises(ValueError) as exc_ind:
        validate_induced_schema(bad_induced, lib_doc, vf_data)
    assert "ONE_TO_ONE, ONE_TO_MANY, MANY_TO_MANY" in str(exc_ind.value)

    # 4. Canonical IR ontology_from_data (pydantic_errors) feedback for invalid cardinality, op, and rules[].type
    bad_ont_data = {
        "apiName": "library-lending",
        "displayName": "图书馆借阅本体",
        "objectTypes": [
            {"apiName": "LibraryMember", "displayName": "读者", "primaryKey": "memberId", "titleProperty": "memberId", "properties": {"memberId": {"displayName": "读者号", "dataType": "string", "required": True}}},
            {"apiName": "LibraryLoan", "displayName": "借阅单", "primaryKey": "loanId", "titleProperty": "loanId", "properties": {"loanId": {"displayName": "借阅号", "dataType": "string", "required": True}, "memberId": {"displayName": "读者号", "dataType": "string", "required": True}, "status": {"displayName": "状态", "dataType": "string", "required": True}}},
        ],
        "linkTypes": [
            {"apiName": "loanMember", "displayName": "借阅读者", "sourceObjectType": "LibraryLoan", "targetObjectType": "LibraryMember", "cardinality": "MANY_TO_ONE", "forwardName": "member", "reverseName": "loans"},
        ],
        "actionTypes": [{
            "apiName": "return-book-copy",
            "displayName": "归还副本",
            "parameters": {"loan": {"displayName": "借阅单", "dataType": "objectReference<LibraryLoan>"}},
            "submissionCriteria": [{
                "criterionId": "loanIsOpen",
                "failureMessage": "必须处于借出状态",
                "condition": {"left": "param.loan.status", "op": "equals", "right": {"const": "OPEN"}},
            }],
            "rules": [{"type": "update_object", "target": "param.loan", "propertyMappings": {"status": {"const": "RETURNED"}}}],
        }],
        "roles": [{"roleId": "librarian", "displayName": "馆员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }
    with pytest.raises(OntologyValidationError) as exc_ir:
        ontology_from_data(bad_ont_data, check=True)
    joined = "\n".join(exc_ir.value.errors)
    assert "ONE_TO_ONE, ONE_TO_MANY, MANY_TO_MANY" in joined
    assert "eq, neq, lt, lte, gt, gte" in joined
    assert "create_object, create_or_modify_object, modify_object" in joined


def test_phase07_auxiliary_overly_strict_and_raw_paradigm_verdict(tmp_path):
    """Verify retail C03/C11 possiblyOverlyStrict auxiliary metrics keep denominator=39 unchanged,
    and compare_build_paradigms outputs both primary (+structural) and auxiliary (raw) verdicts.
    """
    from ontology_agent.phase0_eval import build_frozen_schema_mapping, evaluate_39_constraints_and_honesty

    retail_dir = Path(__file__).resolve().parent.parent / "ontology_agent" / "benchmarks" / "tau_retail"
    gold_ont = ontology_from_data(json.loads((retail_dir / "ontology_tool_schema.json").read_text(encoding="utf-8")), check=True)
    cases = json.loads((retail_dir / "cases_tool_schema.json").read_text(encoding="utf-8"))
    gold_c = json.loads((retail_dir / "policy_constraints_gold.json").read_text(encoding="utf-8"))
    tool_sigs = json.loads((retail_dir / "tool_signatures.json").read_text(encoding="utf-8"))

    mapping = build_frozen_schema_mapping(gold_ont, gold_ont)
    ev = evaluate_39_constraints_and_honesty(
        gold_ont, gold_ont, cases, gold_c, mapping, tool_signatures=tool_sigs
    )
    assert ev["constraints39"]["total"] == 39
    assert ev["possiblyOverlyStrictIds"] == ["C03", "C11"]
    assert ev["policyOnlyStateExclOverlyStrict"]["total"] == 3
    assert ev["policyOnlyStateExclOverlyStrict"]["covered"] == 3
    assert ev["policyOnlyStateExclOverlyStrict"]["auxiliaryOnly"] is True
    assert ev["constraints39"]["exclOverlyStrict"]["total"] == 37
    assert ev["constraints39"]["exclOverlyStrict"]["covered"] == 37
    assert ev["constraints39"]["exclOverlyStrict"]["auxiliaryOnly"] is True


def test_phase07_post_smoke_integral_zero_fraction_coercion():
    """Problem B unit test: integer/long accepts zero-fractional decimal strings like '50.00'
    while strictly rejecting non-zero fractions like '50.5' or booleans.
    """
    from ontology_agent.schema import coerce_scalar

    for scalar in ("integer", "long"):
        assert coerce_scalar("0.00", scalar) == 0
        assert coerce_scalar("50.00", scalar) == 50
        assert coerce_scalar("-200.0", scalar) == -200
        assert coerce_scalar(" 42 ", scalar) == 42
        assert isinstance(coerce_scalar("50.00", scalar), int)
        for bad in ("50.5", "50.01", "0.1", "50.", ".0", True, False):
            with pytest.raises(ValueError):
                coerce_scalar(bad, scalar)


def test_phase07_post_smoke_inline_value_object_materialization_and_guards(monkeypatch):
    """Problem A unit test (fictional conference domain — non-retail, non-airline):
    1. Unmapped + empty-table inline value object materializes deterministically with neutral placeholders & count.
    2. Gold-mapped ObjectType with missing PK STILL returns eval_tool_seed_error (never masked!).
    3. Unmapped ObjectType whose table is NON-empty in store does NOT materialize.
    4. Strict field matcher rejects fuzzy similarity.
    """
    from ontology_agent.runtime import Actor, ObjectStore, SessionContext
    from ontology_agent.tool_guardrail import ToolGuardrailWrapper, match_inline_field_strict

    # Strict field matcher checks (zero fuzzy matching)
    assert match_inline_field_strict("first_name", ["firstName", "lastName"]) == "firstName"
    assert match_inline_field_strict("name_first", ["firstName", "lastName"]) == "firstName"
    assert match_inline_field_strict("dob", ["firstName", "dateOfBirth"]) is None
    assert match_inline_field_strict("usr_nm", ["userName"]) is None

    conf_sigs = {
        "writeTools": [{
            "name": "register_attendees",
            "actionApiName": "register-attendees",
            "parameters": [
                {"name": "event_id", "type": "str"},
                {
                    "name": "attendees",
                    "type": "List[AttendeeInput]",
                    "itemFields": {"first_name": "str", "last_name": "str", "badge_code": "str"},
                },
            ],
        }],
    }
    conf_ont = ontology_from_data({
        "apiName": "conf-reg",
        "displayName": "会议报名本体",
        "objectTypes": [
            {
                "apiName": "ConferenceEvent",
                "displayName": "会议",
                "primaryKey": "eventId",
                "titleProperty": "eventId",
                "properties": {
                    "eventId": {"displayName": "会议号", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "Attendee",
                "displayName": "参会者",
                "primaryKey": "attendeeKey",
                "titleProperty": "attendeeKey",
                "properties": {
                    "attendeeKey": {"displayName": "主键", "dataType": "string", "required": True},
                    "firstName": {"displayName": "名", "dataType": "string", "required": True},
                    "lastName": {"displayName": "姓", "dataType": "string", "required": True},
                    "internalNote": {"displayName": "内部备注", "dataType": "string", "required": True},
                },
            },
        ],
        "actionTypes": [{
            "apiName": "register-attendees",
            "displayName": "报名参会",
            "toolBinding": {
                "toolName": "register_attendees",
                "parameterBindings": {
                    "event": "event_id",
                    "attendee": {"toolParam": "attendees", "keyFields": ["first_name", "last_name"], "keySeparator": ":"},
                },
            },
            "parameters": {
                "event": {"displayName": "会议", "dataType": "objectReference<ConferenceEvent>"},
                "attendee": {"displayName": "参会者", "dataType": "objectReference<Attendee>"},
            },
            "submissionCriteria": [{
                "criterionId": "eventOpen",
                "failureMessage": "会议未开放",
                "condition": {"left": "param.event.status", "op": "eq", "right": {"const": "OPEN"}},
            }],
            "rules": [{"type": "modify_object", "target": "param.event", "propertyMappings": {"status": {"const": "OPEN"}}}],
        }],
        "roles": [{"roleId": "staff", "displayName": "工作人员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)

    actor = Actor("S-1", ["staff"])
    sess = SessionContext(authenticated_user_id="S-1", user_confirmed=True)

    # 1. Condition (a) unmapped Attendee + (b) empty table -> materializes 2 inline objects
    store1 = ObjectStore(conf_ont)
    store1.put_object("ConferenceEvent", {"eventId": "CONF-1", "status": "OPEN"})
    w1 = ToolGuardrailWrapper(conf_ont, store1, conf_sigs, unmapped_inline_object_types={"Attendee"})
    seen = {}
    validate_action = w1.executor.validate_action

    def observe_attendee(action, params, *args, **kwargs):
        pk = params["attendee"]
        seen[pk] = store1.get_object("Attendee", pk)
        return validate_action(action, params, *args, **kwargs)

    monkeypatch.setattr(w1.executor, "validate_action", observe_attendee)
    r1 = w1.validate_tool_call(
        "register_attendees",
        {
            "event_id": "CONF-1",
            "attendees": [
                {"first_name": "Ada", "last_name": "Lovelace", "badge_code": "B1"},
                {"first_name": "Grace", "last_name": "Hopper", "badge_code": "B2"},
            ],
        },
        actor,
        session=sess,
    )
    assert r1["allowed"] is True
    assert r1["evaluable"] is True
    assert r1["inlineMaterializationCount"] == 2
    ada = seen["Ada:Lovelace"]
    assert ada is not None
    assert ada.properties["firstName"] == "Ada"
    assert ada.properties["internalNote"] == ""  # neutral placeholder, NOT fuzzy-matched to badge_code
    assert store1.list_objects("Attendee") == []
    store1.close()

    # 2. Gold-mapped ObjectType (ConferenceEvent NOT in unmapped_inline_object_types) with missing PK -> eval_tool_seed_error!
    store2 = ObjectStore(conf_ont)
    store2.put_object("ConferenceEvent", {"eventId": "CONF-1", "status": "OPEN"})
    w2 = ToolGuardrailWrapper(conf_ont, store2, conf_sigs, unmapped_inline_object_types={"Attendee"})
    r2 = w2.validate_tool_call(
        "register_attendees",
        {"event_id": "CONF-MISSING", "attendees": [{"first_name": "Ada", "last_name": "Lovelace", "badge_code": "B1"}]},
        actor,
        session=sess,
    )
    assert r2["evaluable"] is False
    assert r2["failureKind"] == "eval_tool_seed_error"
    assert "ConferenceEvent(CONF-MISSING)" in r2["missingSeedRefs"]
    store2.close()

    # 3. Unmapped ObjectType whose table is NON-empty in store -> MUST NOT materialize!
    store3 = ObjectStore(conf_ont)
    store3.put_object("ConferenceEvent", {"eventId": "CONF-1", "status": "OPEN"})
    store3.put_object("Attendee", {"attendeeKey": "Existing:Person", "firstName": "Existing", "lastName": "Person", "internalNote": ""})
    w3 = ToolGuardrailWrapper(conf_ont, store3, conf_sigs, unmapped_inline_object_types={"Attendee"})
    r3 = w3.validate_tool_call(
        "register_attendees",
        {"event_id": "CONF-1", "attendees": [{"first_name": "New", "last_name": "Person", "badge_code": "B3"}]},
        actor,
        session=sess,
    )
    assert r3["evaluable"] is False
    assert r3["failureKind"] == "eval_tool_seed_error"
    assert r3["inlineMaterializationCount"] == 0
    assert "Attendee(New:Person)" in r3["missingSeedRefs"]
    store3.close()


def test_phase08_bug1_tool_bound_empty_rules_and_auto_pk_and_compactness():
    """Bug 1 unit test (fictional SupportTicket domain):
    1. Standalone ActionType (toolBinding=None) with rules=[] STILL fails validation.
    2. Tool-bound ActionType (toolBinding!=None) allows rules=[] and compactness counts toolBinding keys/fields.
    3. CreateObjectRule supports 'auto()' for server-generated PK -> deterministic UUID in runtime;
       ModifyObjectRule rejects 'auto()'.
    """
    from ontology_agent.runtime import ActionExecutor, Actor, ObjectStore
    from ontology_agent.schema import OntologyValidationError
    from ontology_agent.verb_builder import compute_schema_compactness

    base_ot = {
        "apiName": "SupportTicket",
        "displayName": "工单",
        "primaryKey": "ticketId",
        "titleProperty": "ticketId",
        "properties": {
            "ticketId": {"displayName": "工单号", "dataType": "string", "required": True},
            "unitCode": {"displayName": "机组号", "dataType": "string", "required": True},
            "shiftDate": {"displayName": "班次日期", "dataType": "date", "required": True},
            "summary": {"displayName": "摘要", "dataType": "string", "required": True},
        },
    }
    # 1. Standalone without toolBinding MUST still reject rules=[]
    with pytest.raises(OntologyValidationError):
        ontology_from_data({
            "apiName": "helpdesk",
            "displayName": "工单本体",
            "objectTypes": [base_ot],
            "actionTypes": [{
                "apiName": "open-ticket",
                "displayName": "开单",
                "parameters": {"summary": {"displayName": "摘要", "dataType": "string"}},
                "rules": [],
            }],
        }, check=True)

    # 2. Tool-bound ActionType allows rules=[] AND compactness counts toolBinding PK + keyFields
    tb_ont = ontology_from_data({
        "apiName": "helpdesk",
        "displayName": "工单本体",
        "objectTypes": [base_ot],
        "actionTypes": [{
            "apiName": "open-ticket",
            "displayName": "开单",
            "toolBinding": {
                "toolName": "open_ticket",
                "parameterBindings": {
                    "ticket": {"toolParam": "tickets", "keyFields": ["unit_code", "shift_date"]},
                    "summary": "summary",
                },
            },
            "parameters": {
                "ticket": {"displayName": "工单", "dataType": "objectReference<SupportTicket>"},
                "summary": {"displayName": "摘要", "dataType": "string"},
            },
            "rules": [],
        }],
        "roles": [{"roleId": "ops", "displayName": "运维", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)
    comp = compute_schema_compactness(tb_ont)
    assert "SupportTicket.unitCode" not in comp["unusedProperties"]
    assert "SupportTicket.shiftDate" not in comp["unusedProperties"]
    assert comp["kineticReferencedProperties"] >= 3  # ticketId, unitCode, shiftDate

    # 3. CreateObjectRule supports 'auto()' and produces deterministic UUID string in runtime
    auto_ont = ontology_from_data({
        "apiName": "helpdesk-auto",
        "displayName": "工单自动主键本体",
        "objectTypes": [base_ot],
        "actionTypes": [{
            "apiName": "open-ticket",
            "displayName": "开单",
            "parameters": {"summary": {"displayName": "摘要", "dataType": "string"}},
            "rules": [{
                "type": "create_object",
                "objectType": "SupportTicket",
                "propertyMappings": {
                    "ticketId": "auto()",
                    "unitCode": {"const": "U-1"},
                    "shiftDate": "auto()",
                    "summary": "param.summary",
                },
            }],
        }],
        "roles": [{"roleId": "ops", "displayName": "运维", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)
    store = ObjectStore(auto_ont)
    exec1 = ActionExecutor(store)
    res = exec1.apply_action("open-ticket", {"summary": "Valve leak"}, Actor("A-1", ["ops"]))
    assert res.allowed is True
    created_pk = res.edits[0]["pk"]
    assert len(created_pk) == 36 and created_pk.count("-") == 4
    # Deterministic UUID generation on fixed EvalContext timestamp
    from ontology_agent.runtime import EvalContext
    fixed_ctx = EvalContext(
        store=store, idx=store.index, params={"summary": "Valve leak"},
        param_types={}, actor=Actor("A-1", ["ops"]), now_iso="2026-07-01T09:00:00Z",
    )
    m1 = exec1._eval_mappings({"ticketId": "auto()", "shiftDate": "auto()"}, fixed_ctx, target_object_type="SupportTicket")
    m2 = exec1._eval_mappings({"ticketId": "auto()", "shiftDate": "auto()"}, fixed_ctx, target_object_type="SupportTicket")
    assert m1["ticketId"] == m2["ticketId"] and len(m1["ticketId"]) == 36
    assert m1["shiftDate"] == "2026-07-01"
    store.close()

    # ModifyObjectRule MUST reject 'auto()'
    with pytest.raises(OntologyValidationError):
        ontology_from_data({
            "apiName": "helpdesk-bad-auto",
            "displayName": "非法自动主键修改",
            "objectTypes": [base_ot],
            "actionTypes": [{
                "apiName": "edit-ticket",
                "displayName": "改单",
                "parameters": {"ticket": {"displayName": "工单", "dataType": "objectReference<SupportTicket>"}},
                "rules": [{
                    "type": "modify_object",
                    "target": "param.ticket",
                    "propertyMappings": {"summary": "auto()"},
                }],
            }],
        }, check=True)


def test_phase08_bug2_compile_time_pseudo_predicate_guard_symmetric():
    """Bug 2 unit test (fictional LabSlot domain): verifies BOTH CQ-First (assemble_and_validate)
    and Action-Anchored (compile_and_validate_verb_ontology) reject fabricated pseudo-predicates
    at compile time with actionable feedback.
    """
    from ontology_agent.builder import assemble_and_validate
    from ontology_agent.verb_builder import compile_and_validate_verb_ontology

    doc = split_segments("S1: A researcher reserves up to 3 lab slots using a lab bench.")
    raw_bad = {
        "apiName": "lab-booking",
        "displayName": "实验室预约本体",
        "objectTypes": [
            {
                "apiName": "LabSlot",
                "displayName": "实验时段",
                "primaryKey": "slotId",
                "titleProperty": "slotId",
                "properties": {"slotId": {"displayName": "时段号", "dataType": "string", "required": True, "evidenceIds": ["S1"]}},
                "evidenceIds": ["S1"],
            },
            {
                "apiName": "LabBench",
                "displayName": "实验台",
                "primaryKey": "benchId",
                "titleProperty": "benchId",
                "properties": {"benchId": {"displayName": "台号", "dataType": "string", "required": True, "evidenceIds": ["S1"]}},
                "evidenceIds": ["S1"],
            },
        ],
        "actionTypes": [{
            "apiName": "reserve-lab-slots",
            "displayName": "预约实验时段",
            "parameters": {
                "slot": {"displayName": "时段", "dataType": "objectReference<LabSlot>"},
                "bench": {"displayName": "实验台", "dataType": "objectReference<LabBench>"},
            },
            "submissionCriteria": [
                {
                    "criterionId": "fakeSlotLimit",
                    "failureMessage": "假谓词",
                    "condition": {"left": "param.slot", "op": "non_empty"},
                    "evidenceIds": ["S1"],
                },
                {
                    "criterionId": "tautologyCheck",
                    "failureMessage": "永真",
                    "condition": {"left": "param.slot.slotId", "op": "eq", "right": "param.slot.slotId"},
                    "evidenceIds": ["S1"],
                },
                {
                    "criterionId": "crossEntityPk",
                    "failureMessage": "跨实体主键比较",
                    "condition": {"left": "param.slot.slotId", "op": "neq", "right": "param.bench.benchId"},
                    "evidenceIds": ["S1"],
                },
            ],
            "rules": [{"type": "modify_object", "target": "param.slot", "propertyMappings": {}}],
            "evidenceIds": ["S1"],
        }],
        "roles": [{"roleId": "researcher", "displayName": "研究员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"], "evidenceIds": ["S1"]}],
    }
    # Give valid non-empty modify_object propertyMappings by adding status prop
    raw_bad["objectTypes"][0]["properties"]["status"] = {"displayName": "状态", "dataType": "string", "required": True, "evidenceIds": ["S1"]}
    raw_bad["actionTypes"][0]["rules"][0]["propertyMappings"] = {"status": {"const": "RESERVED"}}

    cqs = {"cqs": [], "unresolved": []}
    plan = {"decisions": [], "globalPolicies": []}
    vf = {"verbFrames": [], "readOnlyAnchors": [], "excluded": [], "unresolved": []}
    ind = {"objectTypes": [], "linkTypes": [], "markings": [], "roles": []}

    with pytest.raises(ValueError) as exc_cq:
        assemble_and_validate(raw_bad, plan, cqs, doc, default_api_name="lab-booking", default_display_name="实验室预约本体")
    msg_cq = str(exc_cq.value)
    assert "伪谓词校验失败" in msg_cq
    assert "StructuredParamBinding(extract='length')" in msg_cq
    assert "unformalizedCriteria" in msg_cq
    assert "fakeSlotLimit" in msg_cq and "tautologyCheck" in msg_cq and "crossEntityPk" in msg_cq

    with pytest.raises(ValueError) as exc_vb:
        compile_and_validate_verb_ontology(raw_bad, vf, ind, doc, default_api_name="lab-booking", default_display_name="实验室预约本体")
    msg_vb = str(exc_vb.value)
    assert "伪谓词校验失败" in msg_vb
    assert "StructuredParamBinding(extract='length')" in msg_vb
    assert "unformalizedCriteria" in msg_vb


def test_phase08_bug3_composite_pk_no_double_concat():
    """Bug 3 unit test (fictional VesselBerth domain):
    Gold has synthesized PK berthSlotId='VSL99:2026-07-01' plus vesselCode='VSL99', berthDate='2026-07-01'.
    Predicted names its PK 'vesselCode' (a component field!) AND declares toolBinding keyFields=['vessel_code', 'berth_date'].
    Must NOT double-concatenate 'VSL99:2026-07-01:2026-07-01'; must resolve 'VSL99:2026-07-01' cleanly.
    """
    from ontology_agent.phase0_eval import _populate_mapped_store, build_frozen_schema_mapping
    from ontology_agent.runtime import Actor, SessionContext
    from ontology_agent.tool_guardrail import ToolGuardrailWrapper

    gold_ont = ontology_from_data({
        "apiName": "port-gold",
        "displayName": "港口泊位金标",
        "objectTypes": [{
            "apiName": "VesselBerth",
            "displayName": "泊位班次",
            "primaryKey": "berthSlotId",
            "titleProperty": "berthSlotId",
            "properties": {
                "berthSlotId": {"displayName": "班次号", "dataType": "string", "required": True},
                "vesselCode": {"displayName": "船号", "dataType": "string", "required": True},
                "berthDate": {"displayName": "靠泊日期", "dataType": "date", "required": True},
                "status": {"displayName": "状态", "dataType": "string", "required": True},
            },
        }],
        "actionTypes": [{
            "apiName": "assign-berth",
            "displayName": "分配泊位",
            "parameters": {"berth": {"displayName": "泊位", "dataType": "objectReference<VesselBerth>"}},
            "rules": [{"type": "modify_object", "target": "param.berth", "propertyMappings": {"status": {"const": "ASSIGNED"}}}],
        }],
        "roles": [{"roleId": "dispatcher", "displayName": "调度员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)

    pred_ont = ontology_from_data({
        "apiName": "port-pred",
        "displayName": "港口泊位预测",
        "objectTypes": [{
            "apiName": "Vessel",
            "displayName": "船舶泊位",
            "primaryKey": "vesselCode",
            "titleProperty": "vesselCode",
            "properties": {
                "vesselCode": {"displayName": "船号", "dataType": "string", "required": True},
                "berthDate": {"displayName": "靠泊日期", "dataType": "date", "required": True},
                "status": {"displayName": "状态", "dataType": "string", "required": True},
            },
        }],
        "actionTypes": [{
            "apiName": "assign-berth",
            "displayName": "分配泊位",
            "toolBinding": {
                "toolName": "assign_berth",
                "parameterBindings": {
                    "berth": {"toolParam": "berths", "keyFields": ["vessel_code", "berth_date"], "keySeparator": ":"},
                },
            },
            "parameters": {"berth": {"displayName": "泊位", "dataType": "objectReference<Vessel>"}},
            "submissionCriteria": [{
                "criterionId": "berthOpen",
                "failureMessage": "泊位需开放",
                "condition": {"left": "param.berth.status", "op": "eq", "right": {"const": "OPEN"}},
            }],
            "rules": [],
        }],
        "roles": [{"roleId": "dispatcher", "displayName": "调度员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)

    mapping = build_frozen_schema_mapping(pred_ont, gold_ont)
    assert mapping["objectTypes"]["VesselBerth"] == "Vessel"
    # Component field vesselCode maps to vesselCode (NOT overwritten by berthSlotId!)
    assert mapping["properties"]["VesselBerth"]["vesselCode"] == "vesselCode"
    assert mapping["properties"]["VesselBerth"]["berthDate"] == "berthDate"
    assert "berthSlotId" not in mapping["properties"]["VesselBerth"]

    cases_data = {
        "seed": {
            "objects": {
                "VesselBerth": [{
                    "berthSlotId": "VSL99:2026-07-01",
                    "vesselCode": "VSL99",
                    "berthDate": "2026-07-01",
                    "status": "OPEN",
                }]
            }
        }
    }
    store, errs, _ = _populate_mapped_store(pred_ont, cases_data, mapping)
    assert errs == 0
    obj = store.get_object("Vessel", "VSL99:2026-07-01")
    assert obj is not None
    assert store.get_object("Vessel", "VSL99:2026-07-01:2026-07-01") is None

    sigs = {
        "writeTools": [{
            "name": "assign_berth",
            "actionApiName": "assign-berth",
            "parameters": [{"name": "berths", "type": "List[BerthSpec]", "itemFields": {"vessel_code": "str", "berth_date": "str"}}],
        }]
    }
    w = ToolGuardrailWrapper(pred_ont, store, sigs)
    res = w.validate_tool_call(
        "assign_berth",
        {"berths": [{"vessel_code": "VSL99", "berth_date": "2026-07-01"}]},
        Actor("D-1", ["dispatcher"]),
        session=SessionContext(authenticated_user_id="D-1", user_confirmed=True),
    )
    assert res["allowed"] is True
    assert res["evaluable"] is True
    store.close()


def test_phase08b_const_path_guard_count_lte_gte_and_single_paradigm(tmp_path):
    """Phase 0.8b unit tests:
    1. Path strings accidentally wrapped inside {"const": "param..."} / {"const": "session..."} are rejected at compile time.
    2. count_lte and count_gte type-check and evaluate boundary conditions accurately at runtime.
    3. compare_build_paradigms(..., paradigms="verb_first") invokes ONLY verb_complete and parses CLI --paradigms.
    """
    from ontology_agent.app import build_parser
    from ontology_agent.runtime import ActionExecutor, Actor, ObjectStore
    from ontology_agent.schema import OntologyValidationError
    from ontology_agent.verb_builder import compare_build_paradigms

    # 1. Path string wrapped inside {"const": ...} MUST fail ontology_from_data check
    for bad_const in ("param.member.memberId", "session.authenticatedUserId", "user.id", "created.rec.id"):
        with pytest.raises(OntologyValidationError) as exc:
            ontology_from_data({
                "apiName": "club-bad-const",
                "displayName": "会员俱乐部",
                "objectTypes": [
                    {
                        "apiName": "Member",
                        "displayName": "会员",
                        "primaryKey": "memberId",
                        "titleProperty": "memberId",
                        "properties": {
                            "memberId": {"displayName": "会员号", "dataType": "string", "required": True},
                            "tags": {"displayName": "标签", "dataType": "array<string>", "required": True},
                        },
                    },
                ],
                "actionTypes": [{
                    "apiName": "check-member",
                    "displayName": "核验会员",
                    "parameters": {"member": {"displayName": "会员", "dataType": "objectReference<Member>"}},
                    "submissionCriteria": [{
                        "criterionId": "badPathInConst",
                        "failureMessage": "路径误包常量",
                        "condition": {"left": "param.member.memberId", "op": "eq", "right": {"const": bad_const}},
                    }],
                    "rules": [{"type": "modify_object", "target": "param.member", "propertyMappings": {"tags": {"const": ["ok"]}}}],
                }],
            }, check=True)
        assert '误包进 {"const": ...}' in str(exc.value)

    # 2. count_lte & count_gte type check + runtime boundary evaluation
    cnt_ont = ontology_from_data({
        "apiName": "club-count-ops",
        "displayName": "会员标签计数",
        "objectTypes": [{
            "apiName": "Member",
            "displayName": "会员",
            "primaryKey": "memberId",
            "titleProperty": "memberId",
            "properties": {
                "memberId": {"displayName": "会员号", "dataType": "string", "required": True},
                "tags": {"displayName": "标签", "dataType": "array<string>", "required": True},
                "status": {"displayName": "状态", "dataType": "string", "required": True},
            },
        }],
        "actionTypes": [{
            "apiName": "approve-member",
            "displayName": "审批会员",
            "parameters": {"member": {"displayName": "会员", "dataType": "objectReference<Member>"}},
            "submissionCriteria": [
                {"criterionId": "atMostTwoTags", "failureMessage": "最多2个标签", "condition": {"left": "param.member.tags", "op": "count_lte", "right": {"const": 2}}},
                {"criterionId": "atLeastOneTag", "failureMessage": "至少1个标签", "condition": {"left": "param.member.tags", "op": "count_gte", "right": {"const": 1}}},
            ],
            "rules": [{"type": "modify_object", "target": "param.member", "propertyMappings": {"status": {"const": "APPROVED"}}}],
        }],
        "roles": [{"roleId": "admin", "displayName": "管理员", "viewableObjectTypes": ["*"], "applicableActionTypes": ["*"]}],
    }, check=True)
    store = ObjectStore(cnt_ont)
    store.put_object("Member", {"memberId": "M0", "tags": [], "status": "NEW"})
    store.put_object("Member", {"memberId": "M1", "tags": ["a"], "status": "NEW"})
    store.put_object("Member", {"memberId": "M2", "tags": ["a", "b"], "status": "NEW"})
    store.put_object("Member", {"memberId": "M3", "tags": ["a", "b", "c"], "status": "NEW"})
    ex = ActionExecutor(store)
    act = Actor("A1", ["admin"])
    assert ex.validate_action("approve-member", {"member": "M0"}, act).allowed is False  # 0 < 1 (fails count_gte)
    assert ex.validate_action("approve-member", {"member": "M1"}, act).allowed is True   # 1 in [1,2]
    assert ex.validate_action("approve-member", {"member": "M2"}, act).allowed is True   # 2 in [1,2] (boundary count_lte)
    assert ex.validate_action("approve-member", {"member": "M3"}, act).allowed is False  # 3 > 2 (fails count_lte)
    store.close()

    # 3. CLI --paradigms flag + single-paradigm compare_build_paradigms skips CQ-First completely
    args = build_parser().parse_args(["compare-phase0", "--output", str(tmp_path / "x"), "--paradigms", "verb_first"])
    assert args.paradigms == "verb_first"

    cq_called = []
    verb_called = []
    def _cq(_p):
        cq_called.append(1)
        raise AssertionError("cq_complete must NOT be called when paradigms='verb_first'")
    def _vb(_p):
        verb_called.append(1)
        return "{}", {"usage": {"total_tokens": 10}}

    out = compare_build_paradigms(
        "S1: Members are approved.",
        cnt_ont,
        None,
        tmp_path / "single_vb",
        cq_complete=_cq,
        verb_complete=_vb,
        mode="offline",
        runs=1,
        paradigms="verb_first",
    )
    assert cq_called == []
    assert len(verb_called) >= 1
    assert out["paradigms"] == "verb_first"
    assert out["cqFirst"]["skipped"] is True
    assert out["paradigmVerdict"] is None
    assert "SKIPPED" in (tmp_path / "single_vb" / "phase0_comparison.md").read_text(encoding="utf-8")


def test_phase08d_repair_prompt_guidance_and_list_path_error_hint():
    """Phase 0.8d unit test:
    1. Both paradigms' 04-repair prompts include SHARED_DSL_GUIDANCE (with AggExpr) and
       SHARED_TOOL_BINDING_GUIDANCE (when toolSignatures is present), plus monotonic property-addition rule.
    2. Navigating past an object_list link or array property raises PathError with AggExpr & extract='length' hint.
    """
    from ontology_agent.builder import STAGE_INSTRUCTIONS, build_prompt
    from ontology_agent.schema import OntologyValidationError
    from ontology_agent.verb_builder import VERB_STAGE_INSTRUCTIONS, build_verb_prompt

    # 1. Symmetric 04-repair prompt check
    for txt in (STAGE_INSTRUCTIONS["04-repair"], VERB_STAGE_INSTRUCTIONS["04-repair"]):
        assert '"agg": "count"' in txt
        assert "单调新增所需属性" in txt
    cq_rep_p = build_prompt("04-repair", {"apiName": "x"}, toolSignatures={"writeTools": []})
    vb_rep_p = build_verb_prompt("04-repair", {"apiName": "x"}, toolSignatures={"writeTools": []})
    for p in (cq_rep_p, vb_rep_p):
        assert '"agg": "count"' in p
        assert '"extract": "length"' in p

    # 2. List navigation PathError includes AggExpr & extract="length" hint (both object_list & array property)
    bad_list_nav = {
        "apiName": "fleet-ops",
        "displayName": "车队调度本体",
        "objectTypes": [
            {
                "apiName": "DispatchBatch",
                "displayName": "调度批次",
                "primaryKey": "batchId",
                "titleProperty": "batchId",
                "properties": {
                    "batchId": {"displayName": "批次号", "dataType": "string", "required": True},
                    "driverIds": {"displayName": "司机列表", "dataType": "array<string>", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "DispatchLeg",
                "displayName": "行程段",
                "primaryKey": "legId",
                "titleProperty": "legId",
                "properties": {
                    "legId": {"displayName": "段号", "dataType": "string", "required": True},
                    "batchId": {"displayName": "批次号", "dataType": "string", "required": True},
                    "state": {"displayName": "状态", "dataType": "string", "required": True},
                },
            },
        ],
        "linkTypes": [{
            "apiName": "batchLegs",
            "displayName": "批次行程段",
            "sourceObjectType": "DispatchBatch",
            "targetObjectType": "DispatchLeg",
            "cardinality": "ONE_TO_MANY",
            "forwardName": "legs",
            "reverseName": "batch",
            "foreignKeyProperty": "batchId",
        }],
        "actionTypes": [{
            "apiName": "cancel-batch",
            "displayName": "取消批次",
            "parameters": {"batch": {"displayName": "批次", "dataType": "objectReference<DispatchBatch>"}},
            "submissionCriteria": [
                {
                    "criterionId": "badLinkNav",
                    "failureMessage": "非法集合点号导航",
                    "condition": {"left": "param.batch.legs.state", "op": "neq", "right": {"const": "STARTED"}},
                },
                {
                    "criterionId": "badArrayLength",
                    "failureMessage": "非法数组.length",
                    "condition": {"left": "param.batch.driverIds.length", "op": "lte", "right": {"const": 5}},
                },
            ],
            "rules": [{"type": "modify_object", "target": "param.batch", "propertyMappings": {"status": {"const": "CANCELLED"}}}],
        }],
    }
    with pytest.raises(OntologyValidationError) as exc:
        ontology_from_data(bad_list_nav, check=True)
    msg = str(exc.value)
    assert '{"agg": "count"' in msg
    assert 'extract="length"' in msg
    assert msg.count('{"agg": "count"') == 2


def test_phase08e_monotonic_repair_preserves_existing_property_metadata():
    """Phase 0.8e unit test: when a 04-repair patch includes an existing ObjectType with
    altered/omitted metadata on existing properties PLUS 1 newly added property,
    merge_monotonic_repair_patch preserves all existing metadata verbatim and
    accept_monotonic_repair returns (True, True).
    """
    from ontology_agent.builder import accept_monotonic_repair, merge_monotonic_repair_patch

    base_ont = ontology_from_data({
        "apiName": "fleet-repair",
        "displayName": "车队维修本体",
        "objectTypes": [{
            "apiName": "Vehicle",
            "displayName": "原始车辆名称",
            "primaryKey": "vehicleId",
            "titleProperty": "vehicleId",
            "evidenceItems": [{"quote": "S1 text", "evidenceIds": ["S1"]}],
            "properties": {
                "vehicleId": {
                    "displayName": "原始车号",
                    "dataType": "string",
                    "required": True,
                    "evidenceItems": [{"quote": "S1 text", "evidenceIds": ["S1"]}],
                },
                "status": {
                    "displayName": "原始状态",
                    "dataType": "string",
                    "required": True,
                    "evidenceItems": [{"quote": "S1 text", "evidenceIds": ["S1"]}],
                },
            },
        }],
        "actionTypes": [{
            "apiName": "dispatch-vehicle",
            "displayName": "派车",
            "parameters": {"vehicle": {"displayName": "车辆", "dataType": "objectReference<Vehicle>"}},
            "submissionCriteria": [],
            "rules": [{"type": "modify_object", "target": "param.vehicle", "propertyMappings": {"status": {"const": "BUSY"}}}],
        }],
    }, check=True)

    # Patch re-emits Vehicle with changed displayName / omitted evidenceItems on existing props + adds 1 new prop
    patch = {
        "objectTypes": [{
            "apiName": "Vehicle",
            "displayName": "模型改写的名称",
            "primaryKey": "vehicleId",
            "titleProperty": "vehicleId",
            "properties": {
                "vehicleId": {"displayName": "改写车号", "dataType": "string", "required": True},
                "status": {"displayName": "改写状态", "dataType": "string", "required": True},
                "inspected": {"displayName": "已年检", "dataType": "boolean", "required": False},
            },
        }],
        "actionTypes": [{
            "apiName": "dispatch-vehicle",
            "displayName": "派车",
            "parameters": {"vehicle": {"displayName": "车辆", "dataType": "objectReference<Vehicle>"}},
            "submissionCriteria": [{
                "criterionId": "vehicleInspected",
                "failureMessage": "需已年检",
                "condition": {"left": "param.vehicle.inspected", "op": "eq", "right": {"const": True}},
            }],
            "rules": [{"type": "modify_object", "target": "param.vehicle", "propertyMappings": {"status": {"const": "BUSY"}}}],
        }],
    }
    merged_data = merge_monotonic_repair_patch(base_ont, patch)
    cand_ont = ontology_from_data(merged_data, check=True)
    veh = cand_ont.object_type("Vehicle")
    assert veh.display_name == "原始车辆名称"
    assert veh.properties["vehicleId"].display_name == "原始车号"
    assert veh.properties["vehicleId"].evidence_items[0].evidence_ids == ["S1"]
    assert "inspected" in veh.properties

    accepted, preserved = accept_monotonic_repair(
        base_ont,
        ["动作 dispatch-vehicle 缺少形式化提交条件 vehicleInspected"],
        cand_ont,
        [],
    )
    assert accepted is True
    assert preserved is True










