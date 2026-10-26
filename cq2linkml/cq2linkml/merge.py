"""阶段 3：片段合并 -> 统一中间模型 + LinkML 模板组装。

升级（相对旧版本）：
  - 不自动降级悬空 range 为 string
  - 不再 range 冲突保留第一个
  - 所有冲突记录为 unresolved
  - 输出统一中间模型给 OWL 导出和 LinkML 导出共同使用
  - T1: 逆关系配对被实现，从 InverseDef 配对 domain/range 互换的属性
  - T2: 约束收集从 ConstraintDef 映射到 IConstraint
  - T3: 术语归一化（合并 Reader/Borrower 等）及全引用重写
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import yaml

from .inverses import pair_inverses
from .taxonomy import linkml_parent_map, TaxonomyValidationError, validate_taxonomy
from .property_identity import export_property_ids, inverse_export_id

from .schema import (PRIMITIVES, TBoxFragment, IntermediateModel,
                     IClass, IObjectProperty, IDataProperty, IConstraint, IUnresolved, SubclassDef)


# ontogpt 包内 core.yaml 的位置（NamedEntity 的定义来源）
# 如果没有 ontogpt，在不使用 is_a: NamedEntity 的情况下生成独立模板
CORE_YAML = None
try:
    import ontogpt
    CORE_YAML = Path(ontogpt.__file__).parent / "templates" / "core.yaml"
except ImportError:
    pass


def fragments_to_intermediate(fragments: list[TBoxFragment]) -> tuple[IntermediateModel, list[dict], list[dict]]:
    """合并所有片段 -> IntermediateModel（不做自动降级/第一个获胜）。

    冲突处理策略：
    - 同名类：attributes 取并集（保留完整来源追踪）
    - 同名同属性 range 冲突：记录到 unresolved，保留两端
    - range 引用未定义类：记录到 unresolved（不降级为 string）
    - 逆关系冲突：记录到 unresolved
    - 对象/数据属性类型冲突：记录到 unresolved
    """
    classes_map: dict[str, dict] = {}  # name -> 聚合信息
    unresolved_list: list[dict] = []
    subclass_map: dict[tuple[str, str], SubclassDef] = {}

    for frag_idx, frag in enumerate(fragments):
        frag_index = frag_idx + 1
        cq_ids = [frag.source_cq_id] if frag.source_cq_id else []
        for edge in frag.subclasses:
            key = (edge.child, edge.parent)
            merged = subclass_map.setdefault(key, SubclassDef(child=edge.child, parent=edge.parent))
            merged.source_cq_ids = sorted(set(merged.source_cq_ids + edge.source_cq_ids + cq_ids))
            merged.source_fragment_indexes = sorted(set(merged.source_fragment_indexes + [frag_index]))
            for evidence in edge.evidence_items:
                if evidence not in merged.evidence_items:
                    merged.evidence_items.append(evidence.model_copy(deep=True))
        for cls in frag.classes:
            if cls.name not in classes_map:
                classes_map[cls.name] = {
                    "label": cls.label_zh or cls.name,
                    "definition": cls.description,
                    "aliases": [],
                    "source_cq_ids": [],
                    "source_fragment_indexes": [],
                    "evidence_ids": list(frag.evidence_id or []),
                    "is_query_only": cls.is_query_only,
                    "attrs": {},
                }
            cm = classes_map[cls.name]
            if cls.label_zh and cm['label'] == cls.name:
                cm['label'] = cls.label_zh
            cm["source_cq_ids"].extend(cq_ids)
            if frag_index not in cm["source_fragment_indexes"]:
                cm["source_fragment_indexes"].append(frag_index)
            if not cm["definition"] and cls.description:
                cm["definition"] = cls.description
            # 收集证据
            for eid in (frag.evidence_id or []):
                if eid not in cm["evidence_ids"]:
                    cm["evidence_ids"].append(eid)

            for attr in cls.attributes:
                key = f"{cls.name}.{attr.name}"
                attr_info = {
                    "name": attr.name, "range": attr.range, "label_zh": attr.label_zh,
                    "description": attr.description,
                    "multivalued": attr.multivalued,
                    "evidence_quote": attr.evidence_quote,
                    "decision_type": attr.decision_type,
                    "source_cq_ids": list(cq_ids),
                    "source_fragment_indexes": [frag_index],
                    "cq_evidence": list(frag.evidence_id or []),
                    "evidence_items": [e.model_dump() for e in (attr.evidence_items or [])],
                }
                if key in cm["attrs"]:
                    existing = cm["attrs"][key]
                    if attr.label_zh and not existing.get('label_zh'):
                        existing['label_zh'] = attr.label_zh
                    if existing["range"] != attr.range:
                        # range 冲突
                        is_obj = (existing["range"] not in PRIMITIVES
                                  and attr.range not in PRIMITIVES)
                        conflict_type = "object_property_range_conflict" if is_obj else "data_property_range_conflict"
                        unresolved_list.append({
                            "element": key,
                            "reason": f"range 冲突：'{existing['range']}' vs '{attr.range}'",
                            "candidates": [existing["range"], attr.range],
                            "sources": [existing["source_cq_ids"], list(cq_ids)],
                            "fragment_indexes": sorted(set(existing["source_fragment_indexes"] + [frag_index])),
                            "conflict_type": conflict_type,
                        })
                    # 合并决策类型
                    if attr.decision_type == "unconfirmed":
                        existing["decision_type"] = "unconfirmed"
                    existing["source_cq_ids"].extend(cq_ids)
                    if frag_index not in existing["source_fragment_indexes"]:
                        existing["source_fragment_indexes"].append(frag_index)
                    # 合并 evidence_quote（追加而非覆盖）
                    if attr.evidence_quote and attr.evidence_quote not in existing["evidence_quote"]:
                        existing["evidence_quote"] = (existing["evidence_quote"] + " | " + attr.evidence_quote
                                                       if existing["evidence_quote"] else attr.evidence_quote)
                    # 合并 evidence_items
                    for ei in (attr.evidence_items or []):
                        dumped = ei.model_dump()
                        if dumped not in existing["evidence_items"]:
                            existing["evidence_items"].append(dumped)
                else:
                    cm["attrs"][key] = attr_info

            # 收集逆关系声明（T1）
    inverse_decls: list[dict] = []  # [{class_name, property_name, inverse_range, evidence_quote, cq_ids, fragment_index}]
    for frag_idx, frag in enumerate(fragments):
        for cls in frag.classes:
            for inv in cls.inverse_relations or []:
                if inv.property_name:
                    inverse_decls.append({
                        "class_name": cls.name,
                        "property_name": inv.property_name,
                        "inverse_range": inv.inverse_range,
                        "evidence_quote": inv.evidence_quote,
                        "cq_ids": [frag.source_cq_id] if frag.source_cq_id else [],
                        "fragment_index": frag_idx + 1,
                        "evidence_ids": list(frag.evidence_id or []),
                    })

    # 检查悬空 range 引用
    all_class_names = set(classes_map.keys())
    for cls_name, cm in classes_map.items():
        for key, attr in cm["attrs"].items():
            r = attr["range"]
            if r not in PRIMITIVES and r not in all_class_names:
                unresolved_list.append({
                    "element": key,
                    "reason": f"range '{r}' 引用了未定义的类 {r}",
                    "candidates": [r, "string", "请补充或修正"],
                    "conflict_type": "dangling_range",
                })

    # 构建 IntermediateModel
    classes = []
    for name, cm in classes_map.items():
        classes.append(IClass(
            id=name,
            label=cm['label'],
            definition=cm["definition"],
            aliases=cm["aliases"],
            source_cq_ids=sorted(set(cm["source_cq_ids"])),
            source_fragment_indexes=sorted(set(cm["source_fragment_indexes"])),
            evidence_ids=cm["evidence_ids"],
            is_query_only=cm["is_query_only"],
            bilingual={'label_zh': cm['label'] if cm['label'] != name else '',
                       'definition_zh': cm['definition']},
        ))

    # 拆分 attributes 为 object 和 data properties
    object_properties: list[IObjectProperty] = []
    data_properties: list[IDataProperty] = []
    constraints: list[IConstraint] = []
    inverse_pairs_log: list[dict] = []

    # -----------------------------------------------------------------------
    # T2: 收集约束 (T2)
    # -----------------------------------------------------------------------
    for frag_idx, frag in enumerate(fragments):
        for cls in frag.classes:
            for c in cls.constraints or []:
                if c.element and c.constraint:
                    constraint = IConstraint(
                        element=c.element,
                        constraint=c.constraint,
                        evidence_ids=list(frag.evidence_id or []),
                        evidence_quote=c.evidence_quote,
                        support_status=c.support_status,
                    )
                    # 合并同一元素约束（跨片段去重）
                    existing = None
                    for ec in constraints:
                        if ec.element == c.element and ec.constraint == c.constraint:
                            existing = ec
                            break
                    if existing is not None:
                        for eid in (frag.evidence_id or []):
                            if eid not in existing.evidence_ids:
                                existing.evidence_ids.append(eid)
                        # 保留约束级别证据
                        if c.evidence_quote and c.evidence_quote not in existing.evidence_quote:
                            existing.evidence_quote = (existing.evidence_quote + " | " + c.evidence_quote
                                                       if existing.evidence_quote else c.evidence_quote)
                        # support_status: 永不自动升级。有分歧时标记待确认并报告
                        if existing.support_status != c.support_status:
                            unresolved_list.append({
                                "element": c.element,
                                "reason": f"约束支持状态分歧：'{existing.support_status}' vs '{c.support_status}' — "
                                         f"没有新增可核验证据与明确裁决，聚合结果保守标为待确认",
                                "candidates": [existing.support_status, c.support_status],
                                "conflict_type": "constraint_support_status_conflict",
                            })
                            existing.support_status = "unconfirmed"
                    else:
                        constraints.append(constraint)

    for cls_name, cm in classes_map.items():
        for key, attr in cm["attrs"].items():
            r = attr["range"]
            prop_id = attr["name"]
            is_obj = r not in PRIMITIVES

            src_ids = sorted(set(attr["source_cq_ids"]))
            frag_indexes = sorted(set(attr["source_fragment_indexes"]))
            ev_ids = list(set(attr["cq_evidence"]))

            if is_obj:
                object_properties.append(IObjectProperty(
                    id=prop_id,
                    label=attr.get('label_zh') or prop_id,
                    domain=cls_name,
                    range=r,
                    inverse_of="",
                    source_cq_ids=src_ids,
                    source_fragment_indexes=frag_indexes,
                    evidence_ids=ev_ids,
                    decision_type=attr["decision_type"],
                    bilingual={'label_zh': attr.get('label_zh', ''), 'definition_zh': attr.get('description', '')},
                ))
            else:
                data_properties.append(IDataProperty(
                    id=prop_id,
                    label=attr.get('label_zh') or prop_id,
                    domain=cls_name,
                    datatype=r,
                    source_cq_ids=src_ids,
                    source_fragment_indexes=frag_indexes,
                    evidence_ids=ev_ids,
                    decision_type=attr["decision_type"],
                    bilingual={'label_zh': attr.get('label_zh', ''), 'definition_zh': attr.get('description', '')},
                ))

    # -----------------------------------------------------------------------
    # T1: 有依据的逆关系配对
    # -----------------------------------------------------------------------
    inverse_pairs_log = pair_inverses(
        object_properties, inverse_decls, all_class_names, unresolved_list)

    unresolved = [IUnresolved(**u) for u in unresolved_list]

    im = IntermediateModel(
        classes=classes,
        object_properties=object_properties,
        data_properties=data_properties,
        constraints=constraints,
        unresolved=unresolved,
        subclasses=[subclass_map[key] for key in sorted(subclass_map)],
    )

    # T3: 术语归一化与引用重写
    im, term_mapping = normalize_terms(im, classes_map, unresolved_list)

    return im, inverse_pairs_log, term_mapping


# ---------------------------------------------------------------------------
# T3: 术语归一化
# ---------------------------------------------------------------------------
# 拼写候选规则：首字母大小写、下划线/驼峰；不改写身份
_MECHANICAL_NORM_RULES = [
    # 下划线 -> 驼峰
    (re.compile(r'_([a-z])'), lambda m: m.group(1).upper()),
    # 首字母大写（类名）
    (re.compile(r'^[a-z]'), lambda m: m.group(0).upper()),
]

def _mechanical_normalize(name: str) -> str:
    """生成机械拼写候选（不据此认定同义）。"""
    result = name
    for pattern, repl in _MECHANICAL_NORM_RULES:
        result = pattern.sub(repl, result)
    return result


def normalize_terms(
    im: IntermediateModel,
    classes_map: dict[str, dict],
    unresolved_list: list[dict],
) -> tuple[IntermediateModel, list[dict]]:
    """Record spelling candidates without rewriting distinct identities.

    The two legacy context arguments remain for caller compatibility. Neither
    spelling similarity nor a domain-specific word list establishes equivalence.
    An approved semantic merge is intentionally outside this automatic step.
    """
    term_mapping = []
    for cls in im.classes:
        candidate = _mechanical_normalize(cls.id)
        if candidate == cls.id:
            continue
        term_mapping.append({
            "canonical_id": cls.id,
            "aliases": [cls.id],
            "sources": list(cls.evidence_ids),
            "rewrite": {},
            "decision": "保留原名",
            "decision_reason": f"格式归一候选 {candidate} 尚未确认等价，保留原身份 {cls.id}",
            "evidence_ids": list(cls.evidence_ids),
        })
    return im, term_mapping


_PLURAL_SPECIAL = {}


def _pluralize(name: str) -> str:
    """类名 -> Document 上的复数槽位名（保持 camelCase）。"""
    if name.endswith("y") and not name.endswith("ay") and not name.endswith("oy"):
        return name[:-1] + "ies"
    if name.endswith(("s", "x", "ch", "sh")):
        return name + "es"
    return name + "s"


def build_linkml(im: IntermediateModel,
                  template_id: str, template_name: str,
                  grounding: dict[str, str] | None = None) -> str:
    """中间模型 -> LinkML 模板 YAML 字符串。

    构建符合 LinkML 规范的 schema，包含：
    - Document 根类（tree_root），含所有实体类的复数槽位
    - 每个类作为独立的 LinkML 类，含 attributes
    - 对象属性（range 为非 primitive）和数据属性（range 为 primitive）
    - 已有的逆关系引用
    - 约束由中间模型和 schema_mapping 保留，本函数不生成约束公理
    """
    import collections

    # 如果没有 provided grounding，使用默认
    if grounding is None:
        grounding = {}

    parents = linkml_parent_map(im)
    export_ids = export_property_ids(im)

    # 按类聚合属性
    class_attrs: dict[str, list[dict]] = collections.defaultdict(list)
    for op in im.object_properties:
        class_attrs[op.domain].append({
            "name": export_ids[("object", op.domain, op.id)],
            "range": op.range,
            "multivalued": True,
            "description": "",
            "inverse_of": inverse_export_id(op, export_ids),
        })
    for dp in im.data_properties:
        class_attrs[dp.domain].append({
            "name": export_ids[("data", dp.domain, dp.id)],
            "range": dp.datatype,
            "multivalued": False,
            "description": "",
        })

    # 构建 LinkML schema 字典
    schema = {
        "id": f"https://example.com/{template_name.replace(' ', '-')}_template",
        "name": template_name.replace(" ", "-"),
        "version": "0.1.0",
        "description": f"LinkML template generated by cq2linkml for {template_name}",
        "license": "https://creativecommons.org/publicdomain/zero/1.0/",
        "prefixes": {
            "ex": {"prefix_prefix": "ex", "prefix_reference": "https://example.com/"},
            "linkml": {"prefix_prefix": "linkml", "prefix_reference": "https://w3id.org/linkml/"},
        },
        "imports": ["linkml:types"],
        "default_prefix": "ex",
        "default_range": "string",
    }

    # 构建 classes
    classes = {}
    for cls in im.classes:
        # 收集此类的属性
        attrs = class_attrs.get(cls.id, [])
        attr_defs = {}
        for attr in attrs:
            a = {
                "range": attr["range"],
                "multivalued": attr.get("multivalued", False),
            }
            if attr.get("description"):
                a["description"] = attr["description"]
            # 保留逆关系引用（正向属性上的 inverse 指向反向属性名）
            if attr.get("inverse_of"):
                a["inverse"] = attr["inverse_of"]
            attr_defs[attr["name"]] = a

        class_def = {
            "attributes": attr_defs,
        }
        if cls.id in parents:
            class_def["is_a"] = parents[cls.id]
        if cls.definition:
            class_def["description"] = cls.definition
        classes[cls.id] = class_def

    # Note: 不自动为悬空 range 添加桩类。缺失 range 保留原名称，
    # 不加入 classes，不降级 string。验证时通过 validate_template
    # 检测 attributes 中的悬空引用。

    schema["classes"] = classes

    # 构建 Document 树根
    doc_slots = {}
    for cls in im.classes:
        slot_name = _pluralize(cls.id)
        doc_slots[slot_name] = {
            "range": cls.id,
            "multivalued": True,
            "inlined": True,
            "inlined_as_list": True,
        }

    # 如果还没有 Document 类，创建它
    if "Document" not in classes:
        classes["Document"] = {
            "tree_root": True,
            "description": "Root container for all entities in this domain.",
            "attributes": doc_slots,
        }

    schema["classes"] = classes

    return yaml.dump(schema, default_flow_style=False, allow_unicode=True, sort_keys=False)


def assemble(fragments: list[TBoxFragment], out_dir: Path,
             template_id: str, template_name: str,
             grounding: dict[str, str] | None = None) -> tuple[Path, IntermediateModel]:
    """入口：片段 -> 中间模型 -> merge_log + template.yaml + core.yaml。"""
    stage = out_dir / "stage_merge"
    stage.mkdir(parents=True, exist_ok=True)

    im, inverse_pairs_log, term_mapping = fragments_to_intermediate(fragments)

    # 保存中间模型
    (stage / "intermediate_model.json").write_text(
        im.model_dump_json(indent=2, exclude_none=True), encoding="utf-8")

    # 保存合并日志
    merge_log = {
        "classes": len(im.classes),
        "object_properties": len(im.object_properties),
        "data_properties": len(im.data_properties),
        "constraints": len(im.constraints),
        "subclasses": len(im.subclasses),
        "taxonomy_issues": validate_taxonomy(im),
        "inverse_pairs": inverse_pairs_log,
        "unresolved": [u.model_dump() for u in im.unresolved],
    }
    (stage / "merge_log.json").write_text(
        json.dumps(merge_log, ensure_ascii=False, indent=2), encoding="utf-8")

    # T3: 保存术语映射
    (stage / "term_mapping.json").write_text(
        json.dumps(term_mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    # 生成 LinkML 模板
    try:
        yaml_text = build_linkml(im, template_id, template_name, grounding)
    except TaxonomyValidationError as exc:
        (stage / "linkml_export_report.json").write_text(
            json.dumps(exc.report, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    template_path = out_dir / "template.yaml"
    template_path.write_text(yaml_text, encoding="utf-8")

    # 如果 ontogpt 存在，拷贝 core.yaml
    if CORE_YAML and CORE_YAML.exists():
        shutil.copy(CORE_YAML, out_dir / "core.yaml")

    return template_path, im
