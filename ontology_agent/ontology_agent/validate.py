"""Ontology-level reference integrity checks.

``ontology_errors`` returns every problem as a human-readable (Chinese) line so
the list can be fed back to a model for retry. Identity collisions are always
reported and never merged silently (same policy as cq2linkml.property_identity).
"""
from __future__ import annotations

from collections import Counter

from .dsl import OntologyIndex, PathError, check_condition, resolve_path
from .schema import (CAMEL, Const, CreateLinkRule, CreateObjectRule,
                     CreateOrModifyObjectRule, DeleteLinkRule,
                     DeleteObjectRule, ModifyObjectRule, Ontology)
from .types import (PRIMARY_KEY_TYPES, TypeRef, TypeSyntaxError, assignable,
                    parse_parameter_type, parse_property_type, value_matches)


class OntologyValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("本体校验失败：\n" + "\n".join(f"- {e}" for e in errors))


def _dupes(names, what: str) -> list[str]:
    return [f"{what}身份重复：{n}（必须解决，不能静默覆盖）"
            for n, c in Counter(names).items() if c > 1]


def ontology_errors(ont: Ontology) -> list[str]:
    errors: list[str] = []
    errors += _dupes([o.api_name for o in ont.object_types], "对象类型")
    errors += _dupes([i.api_name for i in ont.interface_types], "接口")
    errors += _dupes([l.api_name for l in ont.link_types], "关系")
    errors += _dupes([a.api_name for a in ont.action_types], "动作")
    errors += _dupes([m.marking_id for m in ont.markings], "Marking")
    errors += _dupes([r.role_id for r in ont.roles], "角色")
    errors += _dupes([q.cq_id for q in ont.competency_questions], "CQ")
    shared = {o.api_name for o in ont.object_types} & {i.api_name for i in ont.interface_types}
    errors += [f"名称 {n} 同时被对象类型和接口使用" for n in sorted(shared)]

    markings = {m.marking_id for m in ont.markings}
    idx = OntologyIndex.build(ont)

    errors += _interface_errors(ont)
    errors += _object_type_errors(ont, markings)
    errors += _link_errors(ont, idx)
    for at in ont.action_types:
        errors += _action_errors(ont, idx, at)
    errors += _role_errors(ont, markings)
    return errors


def check_ontology(ont: Ontology) -> Ontology:
    errors = ontology_errors(ont)
    if errors:
        raise OntologyValidationError(errors)
    return ont


# ---------------------------------------------------------------------------
def _interface_props(ont: Ontology, name: str, seen: set[str] | None = None) -> dict:
    """All properties of an interface including inherited ones."""
    seen = seen or set()
    if name in seen:
        return {}
    seen.add(name)
    it = ont.interface_type(name)
    if it is None:
        return {}
    props = {}
    for parent in it.extends_interfaces:
        props.update(_interface_props(ont, parent, seen))
    props.update(it.properties)
    return props


def _interface_errors(ont: Ontology) -> list[str]:
    errors = []
    names = {i.api_name for i in ont.interface_types}
    for it in ont.interface_types:
        for parent in it.extends_interfaces:
            if parent not in names:
                errors.append(f"接口 {it.api_name} 继承的接口 {parent} 不存在")
    # cycle detection
    graph = {i.api_name: list(i.extends_interfaces) for i in ont.interface_types}
    state: dict[str, int] = {}

    def visit(n, stack):
        state[n] = 1
        for p in graph.get(n, []):
            if state.get(p) == 1:
                errors.append(f"接口继承存在环：{' -> '.join(stack + [p])}")
            elif p in graph and state.get(p) is None:
                visit(p, stack + [p])
        state[n] = 2

    for n in graph:
        if state.get(n) is None:
            visit(n, [n])
    return errors


def _object_type_errors(ont: Ontology, markings: set[str]) -> list[str]:
    errors = []
    for ot in ont.object_types:
        where = f"对象类型 {ot.api_name}"
        pk = ot.properties.get(ot.primary_key)
        if pk is None:
            errors.append(f"{where}：主键 {ot.primary_key} 不在 properties 中")
        else:
            if pk.data_type not in PRIMARY_KEY_TYPES:
                errors.append(f"{where}：主键 {ot.primary_key} 的类型 {pk.data_type} 不可作主键"
                              f"（只允许 {'/'.join(sorted(PRIMARY_KEY_TYPES))}）")
            if not pk.required:
                errors.append(f"{where}：主键 {ot.primary_key} 必须 required=true")
        if ot.title_property not in ot.properties:
            errors.append(f"{where}：title_property {ot.title_property} 不在 properties 中")
        for m in ot.marking_ids:
            if m not in markings:
                errors.append(f"{where}：Marking {m} 未定义")
        for name, p in ot.properties.items():
            for m in p.marking_ids:
                if m not in markings:
                    errors.append(f"{where}.{name}：Marking {m} 未定义")
            if p.constraints:
                t = parse_property_type(p.data_type)
                if p.constraints.enum is not None:
                    bad = [v for v in p.constraints.enum
                           if not value_matches(v, TypeRef("scalar", t.name))]
                    if bad:
                        errors.append(f"{where}.{name}：enum 值 {bad!r} 与类型 {p.data_type} 不符")
                if (p.constraints.min is not None or p.constraints.max is not None) \
                        and t.name not in ("integer", "long", "double", "decimal"):
                    errors.append(f"{where}.{name}：min/max 只适用于数值属性")
                if (p.constraints.min is not None and p.constraints.max is not None
                        and p.constraints.min > p.constraints.max):
                    errors.append(f"{where}.{name}：min({p.constraints.min}) 不能大于 max({p.constraints.max})")
                if p.constraints.pattern is not None and t.name != "string":
                    errors.append(f"{where}.{name}：pattern 只适用于字符串属性")
        for iname in ot.implements_interfaces:
            if ont.interface_type(iname) is None:
                errors.append(f"{where}：实现的接口 {iname} 不存在")
                continue
            for pname, ip in _interface_props(ont, iname).items():
                op = ot.properties.get(pname)
                if op is None:
                    errors.append(f"{where}：实现接口 {iname} 但缺少属性 {pname}")
                elif op.data_type != ip.data_type:
                    errors.append(f"{where}：属性 {pname} 类型 {op.data_type} 与接口 {iname} 要求的 "
                                  f"{ip.data_type} 不一致")
                elif ip.required and not op.required:
                    errors.append(f"{where}：属性 {pname} 在接口 {iname} 中必填，实现中也必须必填")
    return errors


def _link_errors(ont: Ontology, idx: OntologyIndex) -> list[str]:
    errors = []
    nav_names: dict[str, list[str]] = {}
    for lt in ont.link_types:
        where = f"关系 {lt.api_name}"
        src = ont.object_type(lt.source_object_type)
        tgt = ont.object_type(lt.target_object_type)
        if src is None:
            errors.append(f"{where}：源对象类型 {lt.source_object_type} 不存在")
        if tgt is None:
            errors.append(f"{where}：目标对象类型 {lt.target_object_type} 不存在")
        if lt.source_object_type == lt.target_object_type and lt.forward_name == lt.reverse_name:
            errors.append(f"{where}：自关联的 forward_name 与 reverse_name 不能相同")
        if src is not None:
            nav_names.setdefault(src.api_name, []).append(lt.forward_name)
            if lt.forward_name in src.properties:
                errors.append(f"{where}：forward_name {lt.forward_name} 与 {src.api_name} 的属性重名")
        if tgt is not None:
            nav_names.setdefault(tgt.api_name, []).append(lt.reverse_name)
            if lt.reverse_name in tgt.properties:
                errors.append(f"{where}：reverse_name {lt.reverse_name} 与 {tgt.api_name} 的属性重名")
        if lt.foreign_key_property is not None:
            if lt.cardinality == "MANY_TO_MANY":
                errors.append(f"{where}：多对多关系不能使用 foreign_key_property")
            elif tgt is not None and src is not None:
                fk = tgt.properties.get(lt.foreign_key_property)
                spk = src.properties.get(src.primary_key)
                if fk is None:
                    errors.append(f"{where}：外键属性 {lt.foreign_key_property} 不在目标类型 "
                                  f"{tgt.api_name} 中")
                elif spk is not None and fk.data_type != spk.data_type:
                    errors.append(f"{where}：外键 {lt.foreign_key_property} 类型 {fk.data_type} 与 "
                                  f"{src.api_name} 主键类型 {spk.data_type} 不一致")
    for type_name, names in nav_names.items():
        for n, c in Counter(names).items():
            if c > 1:
                errors.append(f"对象类型 {type_name} 上的导航名 {n} 重复")
    return errors


def _action_errors(ont: Ontology, idx: OntologyIndex, at) -> list[str]:
    errors = []
    where = f"动作 {at.api_name}"
    params: dict[str, TypeRef] = {}
    for pid, p in at.parameters.items():
        t = parse_parameter_type(p.data_type)
        if t.kind in ("object", "object_list") and ont.object_type(t.name) is None:
            errors.append(f"{where}：参数 {pid} 引用的对象类型 {t.name} 不存在")
            continue
        params[pid] = t
        if t.kind in ("scalar", "array"):
            for label, values in (("default", [p.default] if p.default is not None else []),
                                  ("allowed_values", p.allowed_values or [])):
                for v in values:
                    if not value_matches(v, t):
                        errors.append(f"{where}：参数 {pid} 的 {label} 值 {v!r} 与类型 {t} 不符")
        elif p.default is not None or p.allowed_values:
            errors.append(f"{where}：对象引用参数 {pid} 不支持 default / allowed_values")

    for c in at.submission_criteria:
        errors += check_condition(idx, c.condition, params, f"{where} 条件 {c.criterion_id}")
    errors += _dupes([c.criterion_id for c in at.submission_criteria], f"{where} 条件")

    created: dict[str, str] = {}
    for i, rule in enumerate(at.rules, 1):
        rw = f"{where} 规则#{i}({rule.type})"
        if isinstance(rule, (CreateObjectRule, CreateOrModifyObjectRule)):
            ot = ont.object_type(rule.object_type)
            if ot is None:
                errors.append(f"{rw}：对象类型 {rule.object_type} 不存在")
                continue
            errors += _mapping_errors(ont, idx, ot, rule.property_mappings, params, created, rw,
                                      param_defs=at.parameters)
            missing = [n for n, p in ot.properties.items()
                       if p.required and n not in rule.property_mappings]
            if missing:
                errors.append(f"{rw}：未映射 {ot.api_name} 的必填属性 {', '.join(missing)}")
            if rule.ref:
                if rule.ref in created:
                    errors.append(f"{rw}：ref {rule.ref} 重复")
                created[rule.ref] = ot.api_name
        elif isinstance(rule, (ModifyObjectRule, DeleteObjectRule)):
            t = _resolve_object(idx, rule.target, params, created, rw, errors)
            if t is None:
                continue
            if isinstance(rule, ModifyObjectRule):
                ot = ont.object_type(t)
                if ot.primary_key in rule.property_mappings:
                    errors.append(f"{rw}：modify 不能修改主键 {ot.primary_key}")
                errors += _mapping_errors(ont, idx, ot, rule.property_mappings, params, created, rw,
                                      param_defs=at.parameters)
        elif isinstance(rule, (CreateLinkRule, DeleteLinkRule)):
            lt = ont.link_type(rule.link_type)
            if lt is None:
                errors.append(f"{rw}：关系 {rule.link_type} 不存在")
                continue
            s = _resolve_object(idx, rule.source, params, created, rw, errors)
            t = _resolve_object(idx, rule.target, params, created, rw, errors)
            if s is not None and s != lt.source_object_type:
                errors.append(f"{rw}：source 类型 {s} 与关系源类型 {lt.source_object_type} 不符")
            if t is not None and t != lt.target_object_type:
                errors.append(f"{rw}：target 类型 {t} 与关系目标类型 {lt.target_object_type} 不符")
            if lt.foreign_key_property:
                errors.append(f"{rw}：关系 {lt.api_name} 由外键 {lt.foreign_key_property} 派生，"
                              f"请改为修改该外键属性")
    return errors


def _resolve_object(idx, path, params, created, rw, errors) -> str | None:
    try:
        t = resolve_path(idx, path, params, created).type
    except PathError as e:
        errors.append(f"{rw}：{e}")
        return None
    if t.kind != "object":
        errors.append(f"{rw}：{path} 必须解析为单个对象引用，实际为 {t}")
        return None
    return t.name


def _mapping_errors(ont, idx, ot, mappings, params, created, rw, *,
                    param_defs: dict | None = None) -> list[str]:
    errors = []
    for prop, src in mappings.items():
        pdef = ot.properties.get(prop)
        if pdef is None:
            errors.append(f"{rw}：{ot.api_name} 没有属性 {prop}")
            continue
        target = parse_property_type(pdef.data_type)
        if isinstance(src, Const):
            if src.const is None:
                if pdef.required:
                    errors.append(f"{rw}：必填属性 {prop} 不能映射为 null")
            elif not value_matches(src.const, target):
                errors.append(f"{rw}：常量 {src.const!r} 与 {prop} 的类型 {target} 不符")
            continue
        try:
            st = resolve_path(idx, src, params, created).type
        except PathError as e:
            errors.append(f"{rw}：{prop} ← {e}")
            continue
        if pdef.required and param_defs and src.startswith("param."):
            segs = src.split(".")
            if len(segs) == 2:
                pd = param_defs.get(segs[1])
                if pd is not None and not pd.required and pd.default is None:
                    errors.append(f"{rw}：必填属性 {prop} 不能直接映射自无默认值的可选参数 {segs[1]}")
        if st.kind == "object":
            pk = idx.primary_key_type(st.name)
            if pk is None or not assignable(pk, target):
                errors.append(f"{rw}：{prop}({target}) 不能接收 {st} 的主键")
        elif not assignable(st, target):
            errors.append(f"{rw}：{prop}({target}) 不能接收 {src}({st})")
    return errors


def _role_errors(ont: Ontology, markings: set[str]) -> list[str]:
    errors = []
    types = {o.api_name for o in ont.object_types}
    actions = {a.api_name for a in ont.action_types}
    for r in ont.roles:
        for m in r.markings:
            if m not in markings:
                errors.append(f"角色 {r.role_id}：Marking {m} 未定义")
        for t in r.viewable_object_types:
            if t != "*" and t not in types:
                errors.append(f"角色 {r.role_id}：可查看的对象类型 {t} 不存在")
        for a in r.applicable_action_types:
            if a != "*" and a not in actions:
                errors.append(f"角色 {r.role_id}：可执行的动作 {a} 不存在")
    return errors


__all__ = ["OntologyValidationError", "ontology_errors", "check_ontology", "CAMEL"]
