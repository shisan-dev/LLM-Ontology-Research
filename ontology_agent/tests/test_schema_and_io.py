"""Tests for IR models, naming conventions, deterministic RIDs and JSON I/O."""
from __future__ import annotations

import json

import pytest

from ontology_agent.io import (dump_ontology, load_ontology, ontology_from_data,
                               ontology_to_data)
from ontology_agent.validate import OntologyValidationError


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
