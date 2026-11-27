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
                "stateEffects": [{"op": r["type"], "target": "param.order", "writes": ["status"], "evidenceIds": ["S1"]} for r in at["rules"]],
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
    # 1. "pending" vs "pending (items modified)" MUST remain distinct (no substring collapse!)
    assert _normalize_enum_value("pending (items modified)", ["pending", "delivered"]) == "pending (items modified)"
    assert _normalize_enum_value("pending", ["pending (items modified)", "delivered"]) == "pending"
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

    # 2. "paypal" vs "paypal account" (len diff = 8 > 2) does NOT auto-merge under strict rules
    assert _normalize_enum_value("paypal", ["gift card", "paypal account", "credit card"]) == "paypal"
    vmap_pay, colls_pay = build_enum_value_map(
        ["credit_card", "paypal", "gift_card"],
        ["gift card", "paypal account", "credit card"],
        property_label="PaymentMethod.kind",
    )
    assert vmap_pay["gift_card"] == "gift card"
    assert vmap_pay["credit_card"] == "credit card"
    assert vmap_pay["paypal"] == "paypal"  # deliberately unmerged, zero substring hack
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

