"""Validation of the two Phase 0 benchmark domains (document, gold ontology, cases)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ontology_agent.io import dump_ontology, load_ontology
from ontology_agent.sources import split_segments, verify_segment
from ontology_agent.types import parse_parameter_type, parse_property_type, value_matches

BENCHMARKS_DIR = Path(__file__).resolve().parents[1] / "ontology_agent" / "benchmarks"
DOMAINS = ["trade_orders", "energy_maintenance"]


@pytest.mark.parametrize("domain", DOMAINS)
def test_benchmark_ontology_and_evidence(domain: str):
    base = BENCHMARKS_DIR / domain
    doc_text = (base / "document.md").read_text(encoding="utf-8")
    doc = split_segments(doc_text)
    for seg in doc.segments:
        assert verify_segment(seg, doc.full_text) == []
    valid_seg_ids = {s.segment_id for s in doc.segments}

    ont = load_ontology(base / "ontology.json")
    assert load_ontology(dump_ontology(ont)) == ont

    # Scale check (medium benchmark target from aligned spec)
    assert 6 <= len(ont.object_types) <= 8
    assert 6 <= len(ont.link_types) <= 10
    assert 5 <= len(ont.action_types) <= 8
    total_criteria = sum(len(a.submission_criteria) for a in ont.action_types)
    assert 15 <= total_criteria <= 30
    assert len(ont.competency_questions) == 20

    # Every evidence item points to real segments and its quote appears in the segment
    def check_evidence(items, label: str):
        for ei in items:
            assert ei.evidence_ids, f"{domain}/{label} 缺少 evidence_ids"
            for sid in ei.evidence_ids:
                assert sid in valid_seg_ids, f"{domain}/{label} 引用不存在段落 {sid}"
                if ei.quote:
                    seg = doc.get_segment(sid)
                    if len(ei.evidence_ids) == 1:
                        assert ei.quote in seg.content, (
                            f"{domain}/{label} 引用文本 {ei.quote!r} 不在 {sid} 中"
                        )

    for ot in ont.object_types:
        check_evidence(ot.evidence_items, ot.api_name)
        for pname, prop in ot.properties.items():
            check_evidence(prop.evidence_items, f"{ot.api_name}.{pname}")
    for lt in ont.link_types:
        check_evidence(lt.evidence_items, lt.api_name)
    for it in ont.interface_types:
        check_evidence(it.evidence_items, it.api_name)
    for at in ont.action_types:
        check_evidence(at.evidence_items, at.api_name)
        for sc in at.submission_criteria:
            check_evidence(sc.evidence_items, f"{at.api_name}.{sc.criterion_id}")
        for uc in at.unformalized_criteria:
            check_evidence(uc.evidence_items, f"{at.api_name}.unformalized")


@pytest.mark.parametrize("domain", DOMAINS)
def test_benchmark_cases_match_ontology(domain: str):
    base = BENCHMARKS_DIR / domain
    ont = load_ontology(base / "ontology.json")
    cases = json.loads((base / "cases.json").read_text(encoding="utf-8"))
    assert cases["ontology"] == ont.api_name

    # Seed objects match ObjectType schemas and PKs
    pks_by_type: dict[str, set] = {}
    for type_name, rows in cases["seed"]["objects"].items():
        ot = ont.object_type(type_name)
        assert ot is not None, f"未知种子对象类型 {type_name}"
        seen_pks = set()
        for row in rows:
            pk = row[ot.primary_key]
            assert pk not in seen_pks, f"{type_name} 主键重复 {pk}"
            seen_pks.add(pk)
            for pname, pdef in ot.properties.items():
                if pdef.required:
                    assert pname in row, f"{type_name}({pk}) 缺少必填属性 {pname}"
            for k, v in row.items():
                pdef = ot.properties.get(k)
                assert pdef is not None, f"{type_name}({pk}) 有未知属性 {k}"
                assert value_matches(v, parse_property_type(pdef.data_type)), (
                    f"{type_name}({pk}).{k}={v!r} 类型不符 {pdef.data_type}"
                )
        pks_by_type[type_name] = seen_pks

    for link in cases["seed"].get("links", []):
        lt = ont.link_type(link["linkType"])
        assert lt is not None
        assert link["sourcePk"] in pks_by_type[lt.source_object_type]
        assert link["targetPk"] in pks_by_type[lt.target_object_type]

    # Action test cases reference valid actions, roles, parameters and criteria
    role_ids = {r.role_id for r in ont.roles}
    for case in cases["actionCases"]:
        at = ont.action_type(case["action"])
        assert at is not None, f"未知动作 {case['action']}"
        assert set(case["actor"]["roles"]) <= role_ids
        for pid, pdef in at.parameters.items():
            if pdef.required:
                assert pid in case["parameters"], f"用例 {case['caseId']} 缺少参数 {pid}"
        for pid, val in case["parameters"].items():
            pdef = at.parameters.get(pid)
            assert pdef is not None, f"用例 {case['caseId']} 有未知参数 {pid}"
            t = parse_parameter_type(pdef.data_type)
            if t.kind != "object":
                assert value_matches(val, t)
        if not case["expectAllowed"] and "expectFailedCriterion" in case:
            crit_ids = {c.criterion_id for c in at.submission_criteria}
            assert case["expectFailedCriterion"] in crit_ids
