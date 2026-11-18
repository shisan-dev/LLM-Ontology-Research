"""Phase 2 tests: V2.0-style build pipeline, offline replay, monotonic repair and evaluation."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from ontology_agent.builder import (
    accept_monotonic_repair,
    assemble_ontology_data,
    evaluate_against_gold,
    ingest_file_bytes,
    merge_ingested_inputs,
    run_build,
    split_segments,
)
from ontology_agent.schema import load_ontology, ontology_from_data, ontology_to_data
from ontology_agent.llm import FakeLLM

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "ontology_agent" / "benchmarks"

TABLES_BY_DOMAIN = {
    "trade_orders": {
        "warehouses": {"columns": ["wh_code", "wh_name", "wh_area"]}
    },
    "energy_maintenance": {
        "stations": {"columns": ["station_code", "station_name", "region", "voltage", "status"]}
    },
}


@pytest.mark.parametrize("domain", ["trade_orders", "energy_maintenance"])
def test_offline_end_to_end_build_and_eval(domain: str, tmp_path: Path):
    bdir = BENCHMARKS_DIR / domain
    doc_text = (bdir / "document.md").read_text(encoding="utf-8")
    gold = load_ontology(bdir / "ontology.json")
    cases_data = json.loads((bdir / "cases.json").read_text(encoding="utf-8"))

    out_dir = tmp_path / f"build-{domain}"
    stages_seen: list[str] = []
    fake = FakeLLM(bdir / "fake_responses")
    result = run_build(
        {
            "apiName": gold.api_name,
            "displayName": gold.display_name,
            "goal": f"构建 {gold.display_name} 可执行本体",
            "text": doc_text,
            "tables": TABLES_BY_DOMAIN[domain],
        },
        fake.complete,
        out_dir,
        mode="offline",
        on_stage=lambda s, _m: stages_seen.append(s),
    )

    assert result["status"] == "structurally_aligned"
    assert result["semanticCorrectness"] == "not_verified"
    assert result["repairs"] == 0
    assert stages_seen == ["cq", "plan", "generate", "map", "done"]
    assert (out_dir / "ontology.json").is_file()
    assert (out_dir / "evidence_report.json").is_file()
    assert (out_dir / "unformalized_report.json").is_file()
    assert (out_dir / "mappings.json").is_file()

    ev_report = json.loads((out_dir / "evidence_report.json").read_text(encoding="utf-8"))
    assert ev_report["verifiedRecords"] == ev_report["totalRecords"] > 0

    unf_report = json.loads((out_dir / "unformalized_report.json").read_text(encoding="utf-8"))
    assert len(unf_report["actionUnformalizedCriteria"]) == 2
    assert len(unf_report["planUnsupported"]) == 2

    predicted = load_ontology(out_dir / "ontology.json")
    metrics = evaluate_against_gold(
        predicted, gold, cases_data=cases_data, doc=split_segments(doc_text)
    )
    assert metrics["semantic"]["objectTypes"]["f1"] == 1.0
    assert metrics["semantic"]["linkTypes"]["f1"] == 1.0
    assert metrics["semantic"]["primaryKeyAccuracy"] == 1.0
    assert metrics["semantic"]["cardinalityAccuracy"] == 1.0
    assert metrics["kinetic"]["actionTypes"]["f1"] == 1.0
    assert metrics["kinetic"]["submissionCriteria"]["f1"] == 1.0
    assert metrics["evidence"]["validityRate"] == 1.0
    assert metrics["behavioral"]["behavioralAgreement"] == 1.0
    assert metrics["cqCoverage"]["f1"] == 1.0


def test_format_retry_monotonic_repair_and_secret_redaction(tmp_path: Path):
    bdir = BENCHMARKS_DIR / "trade_orders"
    fdir = tmp_path / "fixtures"
    shutil.copytree(bdir / "fake_responses", fdir)

    full_gen = json.loads((fdir / "03-generate.json").read_text(encoding="utf-8"))
    # Attempt 1: invalid schema (missing primaryKey) + echoes secret sentinel
    bad_attempt1 = copy.deepcopy(full_gen)
    bad_attempt1["objectTypes"][0]["primaryKey"] = "nonExistentKey"
    bad_attempt1["description"] = "leaked-secret-xyz"
    (fdir / "03-generate_attempt1.json").write_text(
        json.dumps(bad_attempt1, ensure_ascii=False), encoding="utf-8"
    )

    # Attempt 2: structurally valid, but missing one planned submission criterion ("validTrackingNumber")
    partial_attempt2 = copy.deepcopy(full_gen)
    for act in partial_attempt2["actionTypes"]:
        if act["apiName"] == "ship-order":
            act["submissionCriteria"] = [
                sc for sc in act["submissionCriteria"] if sc["criterionId"] != "validTrackingNumber"
            ]
    (fdir / "03-generate_attempt2.json").write_text(
        json.dumps(partial_attempt2, ensure_ascii=False), encoding="utf-8"
    )
    # Repair round 1 restores the full valid ontology
    (fdir / "04-repair-1.json").write_text(
        json.dumps(full_gen, ensure_ascii=False), encoding="utf-8"
    )
    (fdir / "03-generate.json").unlink()

    doc_text = (bdir / "document.md").read_text(encoding="utf-8")
    out_dir = tmp_path / "build-repair"
    res = run_build(
        {"apiName": "trade-orders", "displayName": "贸易订单", "text": doc_text},
        FakeLLM(fdir).complete,
        out_dir,
        max_repairs=2,
        format_retries=1,
        api_key_to_redact="leaked-secret-xyz",
    )

    assert res["status"] == "structurally_aligned"
    assert res["repairs"] == 1
    assert res["calls"] == 5  # 01-cq(1) + 02-plan(1) + 03-generate(2) + 04-repair-1(1)
    assert (out_dir / "audit-0.json").is_file()
    audit1 = json.loads((out_dir / "audit-1.json").read_text(encoding="utf-8"))
    assert audit1["accepted"] is True
    assert audit1["unaffectedPreserved"] is True

    # Ensure secret was redacted from saved attempt artifact
    raw1 = (out_dir / "03-generate" / "attempt-1" / "raw.txt").read_text(encoding="utf-8")
    assert "leaked-secret-xyz" not in raw1
    assert "[REDACTED]" in raw1


def test_monotonic_repair_rejects_unaffected_mutation_and_eval_drops():
    bdir = BENCHMARKS_DIR / "trade_orders"
    gold = load_ontology(bdir / "ontology.json")
    cases_data = json.loads((bdir / "cases.json").read_text(encoding="utf-8"))

    # Simulate a repair that fixes missing criterion on ship-order but sneakily changes Customer.displayName
    raw_bad_repair = copy.deepcopy(ontology_to_data(gold))
    raw_bad_repair["objectTypes"][0]["displayName"] = "篡改客户名"
    cand_bad = ontology_from_data(raw_bad_repair)

    raw_old = copy.deepcopy(ontology_to_data(gold))
    for act in raw_old["actionTypes"]:
        if act["apiName"] == "ship-order":
            act["submissionCriteria"] = [
                sc for sc in act["submissionCriteria"] if sc["criterionId"] != "validTrackingNumber"
            ]
    old_ont = ontology_from_data(raw_old)

    accepted, preserved = accept_monotonic_repair(
        old_ont, ["动作 ship-order 缺少计划声明的提交条件 validTrackingNumber"], cand_bad, []
    )
    assert preserved is False
    assert accepted is False

    # Eval drops cleanly on perturbed ontology (missing stock-product everywhere)
    raw_drop = copy.deepcopy(ontology_to_data(gold))
    raw_drop["actionTypes"] = [a for a in raw_drop["actionTypes"] if a["apiName"] != "stock-product"]
    for r in raw_drop["roles"]:
        r["applicableActionTypes"] = [x for x in r["applicableActionTypes"] if x != "stock-product"]
    dropped_ont = ontology_from_data(raw_drop)
    metrics = evaluate_against_gold(dropped_ont, gold, cases_data=cases_data)
    assert metrics["kinetic"]["actionTypes"]["recall"] < 1.0
    assert metrics["behavioral"]["behavioralAgreement"] < 1.0


def test_ingest_multi_format_and_merge():
    import io
    import docx

    txt_item = ingest_file_bytes("sop.md", "每台服务器有唯一编号。\n".encode("utf-8"))
    csv_item = ingest_file_bytes("servers.csv", "server_id,gpu_count\nGPU-01,8\n".encode("utf-8"))
    json_item = ingest_file_bytes("rules.json", json.dumps([{"rule": "max_cards", "limit": 4}]).encode("utf-8"))

    buf = io.BytesIO()
    d = docx.Document()
    d.add_paragraph("借用单需课题组长审批。")
    d.save(buf)
    docx_item = ingest_file_bytes("policy.docx", buf.getvalue())

    assert txt_item["kind"] == "text"
    assert csv_item["kind"] == "table"
    assert csv_item["tables"]["servers"]["columns"] == ["server_id", "gpu_count"]
    assert csv_item["tables"]["servers"]["rows"] == [{"server_id": "GPU-01", "gpu_count": "8"}]
    assert json_item["kind"] == "json"
    assert "借用单需课题组长审批" in docx_item["text"]

    merged = merge_ingested_inputs([txt_item, csv_item, docx_item], base_text="# 基础规范")
    assert [s["name"] for s in merged["sources"]] == ["sop.md", "servers.csv", "policy.docx"]
    assert "servers" in merged["tables"]
    assert "## 数据表 servers（来自 servers.csv" in merged["text"]
    assert "借用单需课题组长审批。" in merged["text"]


def test_assemble_normalizes_defaults_cmp_and_dsl_shorthand():
    bdir = BENCHMARKS_DIR / "trade_orders"
    doc = split_segments((bdir / "document.md").read_text(encoding="utf-8"))
    fdir = bdir / "fake_responses"
    raw = json.loads((fdir / "03-generate.json").read_text(encoding="utf-8"))
    plan = json.loads((fdir / "02-plan.json").read_text(encoding="utf-8"))
    cqs_raw = json.loads((fdir / "01-cq.json").read_text(encoding="utf-8"))

    # Simulate common live-LLM quirks: missing root apiName/displayName, cmp wrapper, bare params/constants, $now/$currentUser
    raw.pop("apiName", None)
    raw.pop("displayName", None)
    approve = next(a for a in raw["actionTypes"] if a["apiName"] == "approve-order")
    approve["submissionCriteria"][0]["condition"] = {
        "not": {"cmp": {"left": "order.status", "op": "neq", "right": "SUBMITTED"}}
    }
    approve["rules"][0]["target"] = "order"
    approve["rules"][0]["propertyMappings"]["status"] = "APPROVED"
    approve["rules"][0]["propertyMappings"]["approvedBy"] = "$currentUser"
    approve["rules"][0]["propertyMappings"]["approvedAt"] = "$now"

    assembled = assemble_ontology_data(
        raw,
        plan,
        cqs_raw,
        doc,
        default_api_name="trade-orders",
        default_display_name="贸易订单",
    )
    assert assembled["apiName"] == "trade-orders"
    assert assembled["displayName"] == "贸易订单"
    norm_approve = next(a for a in assembled["actionTypes"] if a["apiName"] == "approve-order")
    cond = norm_approve["submissionCriteria"][0]["condition"]
    assert cond == {"not": {"left": "param.order.status", "op": "neq", "right": {"const": "SUBMITTED"}}}
    pm = norm_approve["rules"][0]["propertyMappings"]
    assert pm["status"] == {"const": "APPROVED"}
    assert pm["approvedBy"] == "user.id"
    assert pm["approvedAt"] == "now()"
    assert norm_approve["rules"][0]["target"] == "param.order"
    ont = ontology_from_data(assembled)
    assert ont.api_name == "trade-orders"
