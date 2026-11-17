"""Data-type grammar shared by the IR, validators and runtime.

Types are written as short strings so that they stay compact in ``ontology.json``
and easy for a model to emit:

* scalars: ``string integer long double decimal boolean date timestamp``
* ``array<scalar>`` for multi-valued properties
* parameters additionally accept ``objectReference<ObjectType>`` and
  ``array<objectReference<ObjectType>>``
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

SCALARS = frozenset({"string", "integer", "long", "double", "decimal",
                     "boolean", "date", "timestamp"})
NUMERIC = frozenset({"integer", "long", "double", "decimal"})
INTEGRAL = frozenset({"integer", "long"})
ORDERED = NUMERIC | {"date", "timestamp"}
PRIMARY_KEY_TYPES = frozenset({"string", "integer", "long"})

_ARRAY = re.compile(r"^array<(.+)>$")
_OBJREF = re.compile(r"^objectReference<([A-Z][A-Za-z0-9]*)>$")


class TypeSyntaxError(ValueError):
    pass


@dataclass(frozen=True)
class TypeRef:
    """Resolved type.

    kind: ``scalar`` (name = scalar), ``array`` (name = element scalar),
    ``object`` (name = ObjectType apiName), ``object_list`` (many objects).
    """
    kind: Literal["scalar", "array", "object", "object_list"]
    name: str

    def __str__(self) -> str:
        return {
            "scalar": self.name,
            "array": f"array<{self.name}>",
            "object": f"objectReference<{self.name}>",
            "object_list": f"array<objectReference<{self.name}>>",
        }[self.kind]

    @property
    def many(self) -> bool:
        return self.kind in ("array", "object_list")


def parse_property_type(text: str) -> TypeRef:
    text = (text or "").strip()
    if text in SCALARS:
        return TypeRef("scalar", text)
    m = _ARRAY.match(text)
    if m and m.group(1) in SCALARS:
        return TypeRef("array", m.group(1))
    raise TypeSyntaxError(
        f"非法属性类型 {text!r}；可用：{', '.join(sorted(SCALARS))} 或 array<标量>。")


def parse_parameter_type(text: str) -> TypeRef:
    text = (text or "").strip()
    m = _OBJREF.match(text)
    if m:
        return TypeRef("object", m.group(1))
    m = _ARRAY.match(text)
    if m:
        inner = _OBJREF.match(m.group(1))
        if inner:
            return TypeRef("object_list", inner.group(1))
    try:
        return parse_property_type(text)
    except TypeSyntaxError:
        raise TypeSyntaxError(
            f"非法参数类型 {text!r}；可用：标量、array<标量>、"
            "objectReference<对象类型> 或 array<objectReference<对象类型>>。") from None


# ---------------------------------------------------------------------------
# Value checks and coercion (used for constants, data import and parameters)
# ---------------------------------------------------------------------------
def coerce_scalar(value: Any, scalar: str) -> Any:
    """Return the canonical Python value for ``scalar`` or raise ValueError.

    Canonical forms: int, float, str (decimal kept as str to stay exact in
    JSON), bool, ISO ``YYYY-MM-DD`` for date, ISO datetime string for timestamp.
    """
    if value is None:
        raise ValueError("值为空")
    if scalar == "string":
        if isinstance(value, str):
            return value
        raise ValueError(f"期望字符串，得到 {type(value).__name__}")
    if scalar in INTEGRAL:
        if isinstance(value, bool):
            raise ValueError("期望整数，得到布尔值")
        if isinstance(value, int):
            return value
        if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
            return int(value.strip())
        if isinstance(value, float) and value.is_integer():
            return int(value)
        raise ValueError(f"期望整数，得到 {value!r}")
    if scalar == "double":
        if isinstance(value, bool):
            raise ValueError("期望数值，得到布尔值")
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.strip())
            except ValueError:
                pass
        raise ValueError(f"期望数值，得到 {value!r}")
    if scalar == "decimal":
        if isinstance(value, bool):
            raise ValueError("期望十进制数，得到布尔值")
        try:
            d = Decimal(str(value).strip())
        except InvalidOperation:
            raise ValueError(f"期望十进制数，得到 {value!r}") from None
        if not d.is_finite():
            raise ValueError("十进制数必须有限")
        return format(d, "f")
    if scalar == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError(f"期望布尔值，得到 {value!r}")
    if scalar == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip()).isoformat()
            except ValueError:
                pass
        raise ValueError(f"期望日期 YYYY-MM-DD，得到 {value!r}")
    if scalar == "timestamp":
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.strip()).isoformat()
            except ValueError:
                pass
        raise ValueError(f"期望 ISO 时间戳，得到 {value!r}")
    raise ValueError(f"未知标量类型 {scalar}")


def coerce_value(value: Any, t: TypeRef) -> Any:
    if t.kind == "scalar":
        return coerce_scalar(value, t.name)
    if t.kind == "array":
        if not isinstance(value, list):
            raise ValueError(f"期望数组，得到 {type(value).__name__}")
        return [coerce_scalar(v, t.name) for v in value]
    raise ValueError(f"{t} 不是可直接存储的值类型")


def value_matches(value: Any, t: TypeRef) -> bool:
    try:
        coerce_value(value, t)
        return True
    except ValueError:
        return False


def comparable(a: TypeRef, b: TypeRef) -> bool:
    """Whether two single-valued types may be compared with eq/neq."""
    if a.kind != b.kind:
        return False
    if a.kind == "object":
        return a.name == b.name
    if a.kind == "scalar":
        if a.name in NUMERIC and b.name in NUMERIC:
            return True
        return a.name == b.name
    return False


def assignable(source: TypeRef, target: TypeRef) -> bool:
    """Whether a value of ``source`` type may be written into ``target``."""
    if source == target:
        return True
    if source.kind == "scalar" and target.kind == "scalar":
        if source.name in INTEGRAL and target.name in NUMERIC:
            return True
        if source.name == "timestamp" and target.name == "date":
            return True
        if source.name in NUMERIC and target.name == "decimal":
            return True
    return False
