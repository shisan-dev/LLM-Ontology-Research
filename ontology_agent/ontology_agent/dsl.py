"""Static resolution of DSL paths and type checking of conditions.

Path grammar (segments separated by ``.``):

* ``param.<id>[.<property>|.<navigation>]*`` – parameter, then hops through
  object properties or link navigation names (at most ``MAX_HOPS`` link hops;
  a many-valued hop must be the last segment, and a property ends the path)
* ``user.id`` (string) and ``user.roles`` (array<string>)
* ``now()`` (timestamp)
* ``created.<ref>`` – an object created earlier in the same action
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .schema import (AllCondition, AnyCondition, Comparison, Const,
                     NotCondition, Ontology)
from .types import (NUMERIC, ORDERED, TypeRef, TypeSyntaxError, comparable,
                    parse_property_type, value_matches)

MAX_HOPS = 3
MAX_REGEX = 200


class PathError(ValueError):
    pass


@dataclass(frozen=True)
class Navigation:
    link_api_name: str
    target_type: str
    many: bool
    forward: bool        # True: source -> target


@dataclass
class OntologyIndex:
    """Name lookups built once per ontology (first definition wins)."""
    ontology: Ontology
    properties: dict[str, dict[str, TypeRef]] = field(default_factory=dict)
    navigations: dict[str, dict[str, Navigation]] = field(default_factory=dict)

    @classmethod
    def build(cls, ont: Ontology) -> "OntologyIndex":
        idx = cls(ont)
        for ot in ont.object_types:
            if ot.api_name in idx.properties:
                continue
            props = {}
            for name, p in ot.properties.items():
                try:
                    props[name] = parse_property_type(p.data_type)
                except TypeSyntaxError:
                    pass
            idx.properties[ot.api_name] = props
            idx.navigations[ot.api_name] = {}
        for lt in ont.link_types:
            src, tgt = lt.source_object_type, lt.target_object_type
            if src in idx.navigations:
                idx.navigations[src].setdefault(lt.forward_name, Navigation(
                    lt.api_name, tgt, lt.cardinality in ("ONE_TO_MANY", "MANY_TO_MANY"), True))
            if tgt in idx.navigations:
                idx.navigations[tgt].setdefault(lt.reverse_name, Navigation(
                    lt.api_name, src, lt.cardinality == "MANY_TO_MANY", False))
        return idx

    def primary_key_type(self, object_type: str) -> TypeRef | None:
        ot = self.ontology.object_type(object_type)
        if ot is None:
            return None
        return self.properties.get(object_type, {}).get(ot.primary_key)


@dataclass(frozen=True)
class ResolvedPath:
    type: TypeRef
    root: str                 # param / user / now / created
    segments: tuple[str, ...]


def resolve_path(idx: OntologyIndex, path: str, params: dict[str, TypeRef],
                 created: dict[str, str] | None = None) -> ResolvedPath:
    if not isinstance(path, str) or not path:
        raise PathError("路径必须是非空字符串")
    if path == "now()":
        return ResolvedPath(TypeRef("scalar", "timestamp"), "now", ())
    segs = path.split(".")
    if any(not s for s in segs):
        raise PathError(f"路径 {path!r} 含空段")
    root = segs[0]
    if root == "user":
        if segs[1:] == ["id"]:
            return ResolvedPath(TypeRef("scalar", "string"), "user", ("id",))
        if segs[1:] == ["roles"]:
            return ResolvedPath(TypeRef("array", "string"), "user", ("roles",))
        raise PathError(f"路径 {path!r}：user 只支持 user.id / user.roles")
    if root == "param":
        if len(segs) < 2:
            raise PathError(f"路径 {path!r} 缺少参数名")
        if segs[1] not in params:
            raise PathError(f"路径 {path!r}：参数 {segs[1]} 未定义")
        current = params[segs[1]]
        rest = segs[2:]
    elif root == "created":
        created = created or {}
        if len(segs) < 2 or segs[1] not in created:
            raise PathError(f"路径 {path!r}：created 引用未在之前的规则中定义")
        current = TypeRef("object", created[segs[1]])
        rest = segs[2:]
    else:
        raise PathError(f"路径 {path!r}：根必须是 param / user / now() / created")

    hops = 0
    for i, seg in enumerate(rest):
        if current.kind != "object":
            raise PathError(f"路径 {path!r}：{seg!r} 之前的值不是单个对象（{current}），不能继续导航")
        props = idx.properties.get(current.name)
        if props is None:
            raise PathError(f"路径 {path!r}：对象类型 {current.name} 不存在")
        if seg in props:
            current = props[seg]
            if i != len(rest) - 1:
                raise PathError(f"路径 {path!r}：属性 {seg} 之后不能再有路径段")
            continue
        nav = idx.navigations.get(current.name, {}).get(seg)
        if nav is None:
            raise PathError(f"路径 {path!r}：{current.name} 没有属性或导航 {seg!r}")
        hops += 1
        if hops > MAX_HOPS:
            raise PathError(f"路径 {path!r}：关系导航超过 {MAX_HOPS} 跳")
        current = TypeRef("object_list" if nav.many else "object", nav.target_type)
    return ResolvedPath(current, root, tuple(segs[1:]))


def _const_type_ok(value, t: TypeRef) -> bool:
    if t.kind in ("scalar", "array"):
        return value_matches(value, t)
    return False


def check_condition(idx: OntologyIndex, cond, params: dict[str, TypeRef],
                    where: str) -> list[str]:
    """Return type errors for a condition tree (empty if well-typed)."""
    if isinstance(cond, AllCondition):
        return [e for c in cond.all for e in check_condition(idx, c, params, where)]
    if isinstance(cond, AnyCondition):
        return [e for c in cond.any for e in check_condition(idx, c, params, where)]
    if isinstance(cond, NotCondition):
        return check_condition(idx, cond.not_, params, where)
    assert isinstance(cond, Comparison)
    try:
        left = resolve_path(idx, cond.left, params).type
    except PathError as e:
        return [f"{where}：{e}"]
    right_t: TypeRef | None = None
    right_const = None
    is_const = isinstance(cond.right, Const)
    if is_const:
        right_const = cond.right.const
    elif isinstance(cond.right, str):
        try:
            right_t = resolve_path(idx, cond.right, params).type
        except PathError as e:
            return [f"{where}：{e}"]
    op = cond.op
    err = f"{where}：{cond.left} {op}"

    if op in ("is_null", "non_empty"):
        return []
    if op in ("count_eq", "count_gt", "count_lt"):
        if left.kind not in ("object_list", "array"):
            return [f"{err} 需要多值路径（沿“多”端关系或数组属性），实际为 {left}"]
        if not (is_const and isinstance(right_const, int) and not isinstance(right_const, bool)
                and right_const >= 0):
            return [f"{err} 的 right 必须是非负整数常量"]
        return []
    if left.many:
        return [f"{err}：左侧是多值类型 {left}，只能用 count_* / contains / non_empty / is_null"] \
            if op != "contains" else _check_contains(left, right_t, right_const, is_const, err)
    if op == "contains":
        return [f"{err}：contains 的左侧必须是数组，实际为 {left}"]
    if op in ("eq", "neq"):
        if is_const:
            if left.kind == "object":
                return [f"{err}：对象引用不能与常量比较，请比较其属性"]
            return [] if _const_type_ok(right_const, left) else \
                [f"{err}：常量 {right_const!r} 与类型 {left} 不兼容"]
        return [] if comparable(left, right_t) else \
            [f"{err}：{left} 与 {right_t} 类型不可比较"]
    if op in ("lt", "lte", "gt", "gte"):
        if left.kind != "scalar" or left.name not in ORDERED:
            return [f"{err}：{left} 不支持大小比较"]
        if is_const:
            return [] if _const_type_ok(right_const, left) else \
                [f"{err}：常量 {right_const!r} 与类型 {left} 不兼容"]
        ok = right_t.kind == "scalar" and (
            right_t.name == left.name or (left.name in NUMERIC and right_t.name in NUMERIC))
        return [] if ok else [f"{err}：{left} 与 {right_t} 不能比较大小"]
    if op in ("in", "not_in"):
        if left.kind != "scalar":
            return [f"{err}：in 的左侧必须是标量，实际为 {left}"]
        if is_const:
            if not isinstance(right_const, list) or not right_const:
                return [f"{err}：right 必须是非空常量列表"]
            bad = [v for v in right_const if not _const_type_ok(v, left)]
            return [f"{err}：列表元素 {bad!r} 与类型 {left} 不兼容"] if bad else []
        ok = right_t.kind == "array" and comparable(left, TypeRef("scalar", right_t.name))
        return [] if ok else [f"{err}：right 必须是与 {left} 同类型的数组"]
    if op == "regex":
        if left != TypeRef("scalar", "string"):
            return [f"{err}：regex 只用于字符串，实际为 {left}"]
        if not (is_const and isinstance(right_const, str)):
            return [f"{err}：regex 的 right 必须是字符串常量"]
        if len(right_const) > MAX_REGEX:
            return [f"{err}：正则过长（>{MAX_REGEX}）"]
        try:
            re.compile(right_const)
        except re.error as e:
            return [f"{err}：正则无效（{e}）"]
        return []
    return [f"{err}：未知操作符"]


def _check_contains(left, right_t, right_const, is_const, err) -> list[str]:
    if left.kind == "array":
        elem = TypeRef("scalar", left.name)
        if is_const:
            return [] if _const_type_ok(right_const, elem) else \
                [f"{err}：常量 {right_const!r} 与元素类型 {left.name} 不兼容"]
        return [] if comparable(elem, right_t) else [f"{err}：{right_t} 与元素类型 {left.name} 不兼容"]
    # object_list contains object
    if is_const:
        return [f"{err}：对象列表只能与对象引用比较"]
    return [] if right_t == TypeRef("object", left.name) else \
        [f"{err}：{right_t} 不是 {left.name} 对象引用"]
