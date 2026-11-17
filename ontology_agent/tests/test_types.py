"""Tests for data-type grammar, coercion, comparability and assignability."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from ontology_agent.types import (TypeRef, TypeSyntaxError, assignable,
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
