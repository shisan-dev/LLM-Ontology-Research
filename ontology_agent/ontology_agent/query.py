"""Chainable OntologyQuery for object search, filtering and multi-hop navigation."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from .storage import Actor, ObjectInstance, ObjectStore, PermissionDeniedError, StorageError


def _num(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _matches_op(left: Any, op: str, right: Any) -> bool:
    if op == "is_null":
        return left is None
    if op == "non_empty":
        if left is None:
            return False
        if isinstance(left, str):
            return bool(left.strip())
        if isinstance(left, (list, dict)):
            return len(left) > 0
        return True
    if left is None:
        return False
    if op in ("eq", "neq"):
        ln, rn = _num(left), _num(right)
        equal = (ln == rn) if (ln is not None and rn is not None) else (left == right)
        return equal if op == "eq" else not equal
    if op in ("lt", "lte", "gt", "gte"):
        ln, rn = _num(left), _num(right)
        if ln is not None and rn is not None:
            a, b = ln, rn
        elif isinstance(left, str) and isinstance(right, str):
            a, b = left, right
        else:
            return False
        return {"lt": a < b, "lte": a <= b, "gt": a > b, "gte": a >= b}[op]
    if op in ("in", "not_in"):
        if not isinstance(right, (list, tuple, set)):
            return False
        hit = any(_matches_op(left, "eq", item) for item in right)
        return hit if op == "in" else not hit
    if op == "contains":
        if isinstance(left, list):
            return any(_matches_op(item, "eq", right) for item in left)
        if isinstance(left, str) and isinstance(right, str):
            return right in left
        return False
    if op == "regex":
        return isinstance(left, str) and isinstance(right, str) and bool(re.fullmatch(right, left))
    raise StorageError(f"不支持的查询操作符 {op!r}")


class OntologyQuery:
    """Lazy, chainable query over ObjectStore respecting Role/Marking rules."""

    def __init__(
        self,
        store: ObjectStore,
        object_type: str,
        *,
        actor: Actor | None = None,
        _instances: list[ObjectInstance] | None = None,
        _limit: int | None = None,
    ):
        if store.ontology.object_type(object_type) is None:
            raise StorageError(f"未知对象类型 {object_type}")
        self._store = store
        self._object_type = object_type
        self._actor = actor
        self._predicates: list[tuple[str, str, Any]] = []
        self._search_term: str | None = None
        self._instances = _instances
        self._limit = _limit

    def _clone(self, **updates) -> "OntologyQuery":
        q = OntologyQuery(
            self._store,
            updates.get("object_type", self._object_type),
            actor=self._actor,
            _instances=updates.get("instances", self._instances),
            _limit=updates.get("limit", self._limit),
        )
        if "predicates" in updates:
            q._predicates = list(updates["predicates"])
        else:
            q._predicates = list(self._predicates)
        q._search_term = updates.get("search_term", self._search_term)
        return q

    def filter(self, **exact_matches: Any) -> "OntologyQuery":
        preds = list(self._predicates)
        for prop, val in exact_matches.items():
            self._check_readable_prop(prop)
            preds.append((prop, "eq", val))
        return self._clone(predicates=preds)

    def where(self, prop: str, op: str, value: Any = None) -> "OntologyQuery":
        self._check_readable_prop(prop)
        preds = list(self._predicates)
        preds.append((prop, op, value))
        return self._clone(predicates=preds)

    def search(self, keyword: str) -> "OntologyQuery":
        return self._clone(search_term=(keyword or "").strip().lower())

    def limit(self, n: int) -> "OntologyQuery":
        if n < 0:
            raise ValueError("limit 不能为负数")
        return self._clone(limit=n)

    def _check_readable_prop(self, prop: str) -> None:
        ot = self._store.ontology.object_type(self._object_type)
        assert ot is not None
        if prop not in ot.properties:
            raise StorageError(f"{self._object_type} 没有属性 {prop}")
        if self._actor is not None and not self._store.can_view_property(self._actor, self._object_type, prop):
            raise PermissionDeniedError(f"当前身份无权按受限属性 {self._object_type}.{prop} 过滤")

    def _resolve_current(self) -> list[ObjectInstance]:
        if self._instances is None:
            items = self._store.list_objects(self._object_type, actor=self._actor)
        else:
            items = list(self._instances)

        if self._predicates:
            items = [
                inst
                for inst in items
                if all(_matches_op(inst.properties.get(p), op, val) for p, op, val in self._predicates)
            ]

        if self._search_term:
            term = self._search_term
            matched = []
            for inst in items:
                if term in inst.pk.lower() or any(
                    term in str(v).lower() for v in inst.properties.values() if v is not None
                ):
                    matched.append(inst)
            items = matched
        return items

    def navigate(self, navigation_name: str) -> "OntologyQuery":
        nav = self._store.index.navigations.get(self._object_type, {}).get(navigation_name)
        if nav is None:
            raise StorageError(f"{self._object_type} 没有关系导航 {navigation_name}")
        current = self._resolve_current()
        seen_pks: set[str] = set()
        next_items: list[ObjectInstance] = []
        for inst in current:
            for tgt in self._store.get_linked_objects(
                self._object_type, inst.pk, navigation_name, actor=self._actor
            ):
                if tgt.pk not in seen_pks:
                    seen_pks.add(tgt.pk)
                    next_items.append(tgt)
        return OntologyQuery(
            self._store,
            nav.target_type,
            actor=self._actor,
            _instances=next_items,
        )

    def all(self) -> list[ObjectInstance]:
        items = self._resolve_current()
        if self._limit is not None:
            items = items[: self._limit]
        return items

    def first(self) -> ObjectInstance | None:
        items = self.limit(1).all()
        return items[0] if items else None

    def count(self) -> int:
        return len(self.all())

    def pks(self) -> list[str]:
        return [inst.pk for inst in self.all()]
