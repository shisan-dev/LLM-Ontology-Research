"""Tests for Layer 1 (Schema, Types, DSL, Validator, JSON I/O, and Gold Benchmarks)."""
from __future__ import annotations

# === test_types.py ===
"""Tests for data-type grammar, coercion, comparability and assignability."""

from datetime import date, datetime

import pytest

from ontology_agent.schema import (TypeRef, TypeSyntaxError, assignable,
                                  coerce_scalar, coerce_value, comparable,
                                  parse_parameter_type, parse_property_type,
                                  value_matches)


def test_parse_property_and_parameter_types():
    assert parse_property_type("string") == TypeRef("scalar", "string")
    assert parse_property_type("array<integer>") == TypeRef("array", "integer")
    with pytest.raises(TypeSyntaxError):
        parse_property_type("objectReference<Order>")
    with pytest.raises(TypeSyntaxError):
        parse_property_type("unknown")

    assert parse_parameter_type("objectReference<Order>") == TypeRef("object", "Order")
    assert parse_parameter_type("array<objectReference<Order>>") == TypeRef("object_list", "Order")
    assert str(parse_parameter_type("array<objectReference<Order>>")) == "array<objectReference<Order>>"
    with pytest.raises(TypeSyntaxError):
        parse_parameter_type("objectReference<badName>")


def test_coerce_scalar_variants_and_rejections():
    assert coerce_scalar("hello", "string") == "hello"
    assert coerce_scalar("42", "integer") == 42
    assert coerce_scalar(3.0, "long") == 3
    assert coerce_scalar("12.50", "decimal") == "12.50"
    assert coerce_scalar("true", "boolean") is True
    assert coerce_scalar("2026-11-17", "date") == "2026-11-17"
    assert coerce_scalar(datetime(2026, 11, 17, 9, 30), "date") == "2026-11-17"
    assert coerce_scalar(date(2026, 11, 17), "date") == "2026-11-17"
    assert coerce_scalar("2026-11-17T09:30:00", "timestamp") == "2026-11-17T09:30:00"

    for bad, scalar in [
        (True, "integer"),
        (3.5, "integer"),
        (False, "double"),
        (True, "decimal"),
        ("NaN", "decimal"),
        ("yes", "boolean"),
        ("not-a-date", "date"),
        (123, "string"),
        (None, "string"),
    ]:
        with pytest.raises(ValueError):
            coerce_scalar(bad, scalar)


def test_coerce_array_and_compatibility():
    t = parse_property_type("array<integer>")
    assert coerce_value(["1", 2], t) == [1, 2]
    assert value_matches(["1", 2], t) is True
    assert value_matches("1", t) is False

    assert comparable(TypeRef("scalar", "integer"), TypeRef("scalar", "decimal")) is True
    assert comparable(TypeRef("scalar", "string"), TypeRef("scalar", "integer")) is False
    assert comparable(TypeRef("object", "Order"), TypeRef("object", "Order")) is True
    assert comparable(TypeRef("object", "Order"), TypeRef("object", "Customer")) is False

    assert assignable(TypeRef("scalar", "integer"), TypeRef("scalar", "decimal")) is True
    assert assignable(TypeRef("scalar", "timestamp"), TypeRef("scalar", "date")) is True
    assert assignable(TypeRef("scalar", "decimal"), TypeRef("scalar", "integer")) is False


# === test_schema_and_io.py ===
"""Tests for IR models, naming conventions, deterministic RIDs and JSON I/O."""

import json

import pytest

from ontology_agent.schema import (dump_ontology, load_ontology, ontology_from_data,
                               ontology_to_data)
from ontology_agent.schema import OntologyValidationError


def _minimal_raw() -> dict:
    return {
        "apiName": "mini-demo",
        "displayName": "最小示例",
        "objectTypes": [
            {
                "apiName": "Item",
                "displayName": "物料",
                "primaryKey": "itemId",
                "titleProperty": "name",
                "properties": {
                    "itemId": {"displayName": "编号", "dataType": "string", "required": True},
                    "name": {"displayName": "名称", "dataType": "string", "required": True},
                },
            }
        ],
        "actionTypes": [
            {
                "apiName": "create-item",
                "displayName": "创建物料",
                "parameters": {
                    "itemId": {"displayName": "编号", "dataType": "string"},
                    "name": {"displayName": "名称", "dataType": "string"},
                },
                "rules": [
                    {
                        "type": "create_object",
                        "objectType": "Item",
                        "propertyMappings": {"itemId": "param.itemId", "name": "param.name"},
                    }
                ],
            }
        ],
    }


def test_roundtrip_and_deterministic_rids():
    ont1 = ontology_from_data(_minimal_raw())
    ont2 = load_ontology(dump_ontology(ont1))
    assert ont1 == ont2
    assert ont1.rid.startswith("ri.ontology.main.ontology.")
    assert ont1.object_types[0].rid.startswith("ri.ontology.main.object-type.")
    assert ont1.action_types[0].rid.startswith("ri.ontology.main.action-type.")

    dumped = ontology_to_data(ont1)
    assert "objectTypes" in dumped
    assert dumped["objectTypes"][0]["primaryKey"] == "itemId"


def test_duplicate_json_keys_rejected():
    bad_json = '{"apiName": "a", "apiName": "b", "displayName": "x"}'
    with pytest.raises(OntologyValidationError, match="重复"):
        load_ontology(bad_json)


def test_naming_and_const_null_rejected():
    bad = _minimal_raw()
    bad["objectTypes"][0]["apiName"] = "item_lower"
    with pytest.raises(OntologyValidationError):
        ontology_from_data(bad)

    bad2 = _minimal_raw()
    bad2["actionTypes"][0]["apiName"] = "CreateItem"
    with pytest.raises(OntologyValidationError):
        ontology_from_data(bad2)

    bad3 = _minimal_raw()
    bad3["actionTypes"][0]["submissionCriteria"] = [
        {
            "criterionId": "notNullCheck",
            "failureMessage": "bad",
            "condition": {"left": "param.name", "op": "eq", "right": {"const": None}},
        }
    ]
    with pytest.raises(OntologyValidationError):
        ontology_from_data(bad3)


def test_extra_fields_rejected():
    bad = _minimal_raw()
    bad["unexpectedField"] = 123
    with pytest.raises(OntologyValidationError):
        ontology_from_data(bad)


# === test_validate_and_dsl.py ===
"""Tests for cross-reference validation and DSL static type-checking."""

import copy

import pytest

from ontology_agent.schema import ontology_from_data
from ontology_agent.schema import OntologyValidationError, ontology_errors


def _base_ontology() -> dict:
    return {
        "apiName": "validation-demo",
        "displayName": "校验演示",
        "markings": [{"markingId": "CONFIDENTIAL", "displayName": "机密"}],
        "interfaceTypes": [
            {
                "apiName": "Trackable",
                "displayName": "可追踪",
                "properties": {
                    "status": {"displayName": "状态", "dataType": "string", "required": True}
                },
            }
        ],
        "objectTypes": [
            {
                "apiName": "Owner",
                "displayName": "负责人",
                "primaryKey": "ownerId",
                "titleProperty": "name",
                "properties": {
                    "ownerId": {"displayName": "编号", "dataType": "string", "required": True},
                    "name": {"displayName": "姓名", "dataType": "string", "required": True},
                },
            },
            {
                "apiName": "Task",
                "displayName": "任务",
                "primaryKey": "taskId",
                "titleProperty": "title",
                "implementsInterfaces": ["Trackable"],
                "properties": {
                    "taskId": {"displayName": "任务号", "dataType": "string", "required": True},
                    "title": {"displayName": "标题", "dataType": "string", "required": True},
                    "ownerId": {"displayName": "负责人号", "dataType": "string", "required": True},
                    "status": {"displayName": "状态", "dataType": "string", "required": True},
                    "priority": {"displayName": "优先级", "dataType": "integer", "required": True,
                                 "constraints": {"min": 1, "max": 5}},
                    "tags": {"displayName": "标签", "dataType": "array<string>"},
                },
            },
        ],
        "linkTypes": [
            {
                "apiName": "ownerTasks",
                "displayName": "负责人任务",
                "sourceObjectType": "Owner",
                "targetObjectType": "Task",
                "cardinality": "ONE_TO_MANY",
                "forwardName": "tasks",
                "reverseName": "owner",
                "foreignKeyProperty": "ownerId",
            }
        ],
        "actionTypes": [
            {
                "apiName": "create-task",
                "displayName": "创建任务",
                "parameters": {
                    "taskId": {"displayName": "任务号", "dataType": "string"},
                    "title": {"displayName": "标题", "dataType": "string"},
                    "owner": {"displayName": "负责人", "dataType": "objectReference<Owner>"},
                    "priority": {"displayName": "优先级", "dataType": "integer"},
                },
                "submissionCriteria": [
                    {
                        "criterionId": "validPriority",
                        "failureMessage": "优先级需大于0",
                        "condition": {"left": "param.priority", "op": "gt", "right": {"const": 0}},
                    }
                ],
                "rules": [
                    {
                        "type": "create_object",
                        "objectType": "Task",
                        "propertyMappings": {
                            "taskId": "param.taskId",
                            "title": "param.title",
                            "ownerId": "param.owner",
                            "status": {"const": "OPEN"},
                            "priority": "param.priority",
                        },
                    }
                ],
            }
        ],
        "roles": [
            {
                "roleId": "admin",
                "displayName": "管理员",
                "markings": ["CONFIDENTIAL"],
                "viewableObjectTypes": ["*"],
                "applicableActionTypes": ["*"],
            }
        ],
    }


def _errors(mutator) -> list[str]:
    raw = copy.deepcopy(_base_ontology())
    mutator(raw)
    ont = ontology_from_data(raw, check=False)
    return ontology_errors(ont)


def test_base_ontology_valid():
    ont = ontology_from_data(_base_ontology())
    assert ont.object_type("Task") is not None


def test_primary_key_and_title_checks():
    assert any("主键" in e for e in _errors(lambda d: d["objectTypes"][1].update({"primaryKey": "missing"})))
    assert any("required=true" in e for e in _errors(
        lambda d: d["objectTypes"][1]["properties"]["taskId"].update({"required": False})))
    assert any("不可作主键" in e for e in _errors(
        lambda d: d["objectTypes"][1]["properties"]["taskId"].update({"dataType": "double"})))
    assert any("title_property" in e for e in _errors(
        lambda d: d["objectTypes"][1].update({"titleProperty": "missing"})))


def test_min_gt_max_and_constraint_type_checks():
    assert any("不能大于 max" in e for e in _errors(
        lambda d: d["objectTypes"][1]["properties"]["priority"]["constraints"].update({"min": 10})))
    assert any("min/max 只适用于数值" in e for e in _errors(
        lambda d: d["objectTypes"][1]["properties"]["title"].update({"constraints": {"min": 1}})))


def test_interface_checks():
    def drop_status(d):
        del d["objectTypes"][1]["properties"]["status"]
        d["actionTypes"][0]["rules"][0]["propertyMappings"].pop("status")

    assert any("缺少属性 status" in e for e in _errors(drop_status))
    assert any("不一致" in e for e in _errors(
        lambda d: d["objectTypes"][1]["properties"]["status"].update({"dataType": "integer"})))
    assert any("环" in e for e in _errors(
        lambda d: d["interfaceTypes"][0].update({"extendsInterfaces": ["Trackable"]})))


def test_link_and_identity_collision_checks():
    def dup_obj(d):
        d["objectTypes"].append(copy.deepcopy(d["objectTypes"][0]))

    assert any("身份重复" in e for e in _errors(dup_obj))

    assert any("外键属性" in e for e in _errors(
        lambda d: d["linkTypes"][0].update({"foreignKeyProperty": "missing"})))
    assert any("多对多关系" in e for e in _errors(
        lambda d: d["linkTypes"][0].update({"cardinality": "MANY_TO_MANY"})))
    assert any("属性重名" in e for e in _errors(
        lambda d: d["linkTypes"][0].update({"forwardName": "name"})))

    def create_link_on_fk(d):
        d["actionTypes"][0]["rules"].append(
            {"type": "create_link", "linkType": "ownerTasks", "source": "param.owner", "target": "param.owner"}
        )

    assert any("外键" in e for e in _errors(create_link_on_fk))


def test_action_mapping_and_dsl_checks():
    def missing_req(d):
        del d["actionTypes"][0]["rules"][0]["propertyMappings"]["title"]

    assert any("必填属性 title" in e for e in _errors(missing_req))

    def opt_param_to_req(d):
        d["actionTypes"][0]["parameters"]["title"]["required"] = False

    assert any("无默认值的可选参数" in e for e in _errors(opt_param_to_req))

    def bad_dsl_type(d):
        d["actionTypes"][0]["submissionCriteria"][0]["condition"] = {
            "left": "param.title", "op": "gt", "right": {"const": "abc"}
        }

    assert any("不支持大小比较" in e for e in _errors(bad_dsl_type))

    def created_in_criteria(d):
        d["actionTypes"][0]["submissionCriteria"][0]["condition"] = {
            "left": "created.t.title", "op": "non_empty"
        }

    assert any("created" in e for e in _errors(created_in_criteria))

    def nav_after_many(d):
        d["actionTypes"][0]["parameters"]["t"] = {"displayName": "任务", "dataType": "objectReference<Task>"}
        d["actionTypes"][0]["submissionCriteria"][0]["condition"] = {
            "left": "param.t.owner.tasks.title", "op": "non_empty"
        }

    assert any("不是单个对象" in e for e in _errors(nav_after_many))

    def too_many_hops(d):
        d["objectTypes"][1]["properties"]["parentId"] = {
            "displayName": "父任务", "dataType": "string", "required": False
        }
        d["linkTypes"].append({
            "apiName": "taskParent", "displayName": "父任务", "sourceObjectType": "Task",
            "targetObjectType": "Task", "cardinality": "ONE_TO_MANY",
            "forwardName": "subtasks", "reverseName": "parent", "foreignKeyProperty": "parentId",
        })
        d["actionTypes"][0]["parameters"]["t"] = {"displayName": "任务", "dataType": "objectReference<Task>"}
        d["actionTypes"][0]["submissionCriteria"][0]["condition"] = {
            "left": "param.t.parent.parent.parent.parent.title", "op": "non_empty"
        }

    assert any("超过 3 跳" in e for e in _errors(too_many_hops))


def test_missing_marking_and_role_refs():
    assert any("Marking" in e for e in _errors(
        lambda d: d["objectTypes"][0].update({"markingIds": ["NO_SUCH"]})))
    assert any("不存在" in e for e in _errors(
        lambda d: d["roles"][0].update({"applicableActionTypes": ["no-such-action"]})))


# === test_benchmarks.py ===
"""Validation of the two Phase 0 benchmark domains (document, gold ontology, cases)."""

import json
from pathlib import Path

import pytest

from ontology_agent.schema import dump_ontology, load_ontology
from ontology_agent.builder import split_segments, verify_segment
from ontology_agent.schema import parse_parameter_type, parse_property_type, value_matches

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
