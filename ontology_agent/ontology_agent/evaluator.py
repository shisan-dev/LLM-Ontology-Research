"""Declarative RuleEvaluator for SubmissionCriteria and action property mappings (zero eval)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from .dsl import OntologyIndex
from .schema import (AllCondition, AnyCondition, Comparison, Condition, Const,
                     NotCondition)
from .storage import Actor, ObjectInstance, ObjectStore, StorageError
from .types import TypeRef


@dataclass
class EvalContext:
    store: ObjectStore
    idx: OntologyIndex
    params: dict[str, Any]         # resolved ObjectInstance / list[ObjectInstance] / coerced scalars
    param_types: dict[str, TypeRef]
    actor: Actor
    now_iso: str
    created: dict[str, ObjectInstance] = field(default_factory=dict)


@dataclass
class EvaluationNode:
    passed: bool
    kind: str
    summary: str
    left_path: str | None = None
    left_value: Any = None
    op: str | None = None
    right_value: Any = None
    children: list["EvaluationNode"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "passed": self.passed,
            "kind": self.kind,
            "summary": self.summary,
        }
        if self.left_path is not None:
            d["leftPath"] = self.left_path
            d["leftValue"] = _serialize_value(self.left_value)
        if self.op is not None:
            d["op"] = self.op
        if self.right_value is not None:
            d["rightValue"] = _serialize_value(self.right_value)
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        return d


def _serialize_value(val: Any) -> Any:
    if isinstance(val, ObjectInstance):
        return f"{val.object_type}({val.pk})"
    if isinstance(val, list):
        return [_serialize_value(v) for v in val]
    return val


def eval_path(path: str, ctx: EvalContext) -> Any:
    """Resolve a validated DSL path against runtime objects and parameters."""
    if path == "now()":
        return ctx.now_iso
    segs = path.split(".")
    root = segs[0]
    if root == "user":
        if segs[1:] == ["id"]:
            return ctx.actor.id
        if segs[1:] == ["roles"]:
            return list(ctx.actor.roles)
        raise StorageError(f"不支持的 user 路径 {path!r}")
    if root == "param":
        if segs[1] not in ctx.params:
            return None
        current: Any = ctx.params[segs[1]]
        rest = segs[2:]
    elif root == "created":
        if segs[1] not in ctx.created:
            raise StorageError(f"created 引用 {segs[1]} 尚未创建")
        current = ctx.created[segs[1]]
        rest = segs[2:]
    else:
        raise StorageError(f"不支持的路径根 {path!r}")

    for seg in rest:
        if current is None:
            return None
        if not isinstance(current, ObjectInstance):
            raise StorageError(f"路径 {path!r} 在 {seg!r} 处遇到非对象值 {current!r}")
        ot = ctx.store.ontology.object_type(current.object_type)
        if ot is None:
            return None
        if seg in ot.properties:
            current = current.properties.get(seg)
            continue
        nav = ctx.idx.navigations.get(current.object_type, {}).get(seg)
        if nav is None:
            raise StorageError(f"{current.object_type} 没有属性或导航 {seg!r}")
        linked = ctx.store.get_linked_objects(current.object_type, current.pk, seg, actor=None)
        if nav.many:
            current = linked
        else:
            current = linked[0] if linked else None
    return current


def resolve_operand(operand: Any, ctx: EvalContext) -> Any:
    if isinstance(operand, Const):
        return operand.const
    if isinstance(operand, dict) and "const" in operand:
        return operand["const"]
    return eval_path(operand, ctx)


def _to_decimal(val: Any) -> Decimal | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val))
    if isinstance(val, str):
        try:
            return Decimal(val.strip())
        except InvalidOperation:
            return None
    return None


def _to_temporal(val: Any) -> datetime | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    try:
        if "T" in s or " " in s:
            return datetime.fromisoformat(s)
        return datetime.combine(date.fromisoformat(s), datetime.min.time())
    except ValueError:
        return None


def _equal_values(a: Any, b: Any) -> bool:
    if isinstance(a, ObjectInstance) and isinstance(b, ObjectInstance):
        return a.object_type == b.object_type and a.pk == b.pk
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    da, db = _to_decimal(a), _to_decimal(b)
    if da is not None and db is not None:
        return da == db
    ta, tb = _to_temporal(a), _to_temporal(b)
    if ta is not None and tb is not None:
        return ta == tb
    return a == b


def _compare_ordered(a: Any, b: Any) -> int:
    da, db = _to_decimal(a), _to_decimal(b)
    if da is not None and db is not None:
        return -1 if da < db else (1 if da > db else 0)
    ta, tb = _to_temporal(a), _to_temporal(b)
    if ta is not None and tb is not None:
        if ta.tzinfo != tb.tzinfo:
            ta, tb = ta.replace(tzinfo=None), tb.replace(tzinfo=None)
        return -1 if ta < tb else (1 if ta > tb else 0)
    raise StorageError(f"无法进行大小比较：{a!r} vs {b!r}")


def evaluate_condition(cond: Condition, ctx: EvalContext) -> EvaluationNode:
    if isinstance(cond, AllCondition):
        children = [evaluate_condition(c, ctx) for c in cond.all]
        passed = all(c.passed for c in children)
        return EvaluationNode(
            passed=passed,
            kind="all",
            summary="全部条件满足" if passed else "存在不满足的子条件",
            children=children,
        )
    if isinstance(cond, AnyCondition):
        children = [evaluate_condition(c, ctx) for c in cond.any]
        passed = any(c.passed for c in children)
        return EvaluationNode(
            passed=passed,
            kind="any",
            summary="至少一个条件满足" if passed else "所有备选条件均不满足",
            children=children,
        )
    if isinstance(cond, NotCondition):
        child = evaluate_condition(cond.not_, ctx)
        passed = not child.passed
        return EvaluationNode(
            passed=passed,
            kind="not",
            summary="取反条件满足" if passed else "取反条件不满足",
            children=[child],
        )

    assert isinstance(cond, Comparison)
    left_val = eval_path(cond.left, ctx)
    right_val = None if cond.right is None else resolve_operand(cond.right, ctx)
    op = cond.op

    if op == "is_null":
        passed = left_val is None
        return EvaluationNode(
            passed, "comparison", f"{cond.left} {'为空' if passed else '不为空'}",
            cond.left, left_val, op, None,
        )
    if op == "non_empty":
        if left_val is None:
            passed = False
        elif isinstance(left_val, str):
            passed = bool(left_val.strip())
        elif isinstance(left_val, (list, dict)):
            passed = len(left_val) > 0
        else:
            passed = True
        return EvaluationNode(
            passed, "comparison", f"{cond.left} {'非空' if passed else '为空或缺失'}",
            cond.left, left_val, op, None,
        )

    if left_val is None or right_val is None:
        return EvaluationNode(
            False, "comparison", f"值缺失：{cond.left}={_serialize_value(left_val)!r}",
            cond.left, left_val, op, right_val,
        )

    if op in ("count_eq", "count_gt", "count_lt"):
        n = len(left_val) if isinstance(left_val, list) else 0
        target = int(right_val)
        passed = {"count_eq": n == target, "count_gt": n > target, "count_lt": n < target}[op]
        return EvaluationNode(
            passed, "comparison", f"{cond.left} 数量={n} ({op} {target}) -> {passed}",
            cond.left, n, op, target,
        )
    if op == "eq":
        passed = _equal_values(left_val, right_val)
    elif op == "neq":
        passed = not _equal_values(left_val, right_val)
    elif op in ("lt", "lte", "gt", "gte"):
        cmp = _compare_ordered(left_val, right_val)
        passed = {"lt": cmp < 0, "lte": cmp <= 0, "gt": cmp > 0, "gte": cmp >= 0}[op]
    elif op == "in":
        passed = isinstance(right_val, list) and any(_equal_values(left_val, item) for item in right_val)
    elif op == "not_in":
        passed = isinstance(right_val, list) and not any(_equal_values(left_val, item) for item in right_val)
    elif op == "contains":
        passed = isinstance(left_val, list) and any(_equal_values(item, right_val) for item in left_val)
    elif op == "regex":
        passed = isinstance(left_val, str) and isinstance(right_val, str) and bool(
            re.fullmatch(right_val, left_val)
        )
    else:
        raise StorageError(f"未知操作符 {op!r}")

    return EvaluationNode(
        passed,
        "comparison",
        f"{cond.left}({_serialize_value(left_val)!r}) {op} {_serialize_value(right_val)!r} -> {passed}",
        cond.left,
        left_val,
        op,
        right_val,
    )
