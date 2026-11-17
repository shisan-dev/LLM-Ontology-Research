"""Tests for cross-reference validation and DSL static type-checking."""
from __future__ import annotations

import copy

import pytest

from ontology_agent.io import ontology_from_data
from ontology_agent.validate import OntologyValidationError, ontology_errors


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
