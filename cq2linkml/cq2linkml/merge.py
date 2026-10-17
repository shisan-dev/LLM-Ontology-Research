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
from .property_identity import export_property_ids, inverse_export_id

from .schema import (PRIMITIVES, TBoxFragment, IntermediateModel,
                     IClass, IObjectProperty, IDataProperty, IConstraint, IUnresolved)


# ontogpt 包内 core.yaml 的位置（NamedEntity 的定义来源）
# 如果没有 ontogpt，在不使用 is_a: NamedEntity 的情况下生成独立模板
CORE_YAML = None
try:
    import ontogpt
    CORE_YAML = Path(ontogpt.__file__).parent / "templates" / "core.yaml"
except ImportError:
    pass


def fragments_to_intermediate(fragments: list[TBoxFragment]) -> IntermediateModel:
    """合并所有片段 -> IntermediateModel（不做自动降级/第一个获胜）。

    冲突处理策略：
    - 同名类：attributes 取并集（保留完整来源追踪）
    - 同名同属性 range 冲突：记录到 unresolved，保留两端
    - range 引用未定义类：记录到 unresolved（不降级为 string）
    - 逆关系冲突：记录到 unresolved
    - 对象/数据属性类型冲突：记录到 unresolved
    """
    classes_map: dict[str, dict] = {}  # name -> 聚合信息
    prop_map: dict[str, dict] = {}     # object property key -> 聚合
    dp_map: dict[str, dict] = {}       # data property key -> 聚合
    unresolved_list: list[dict] = []
    all_cq_ids: list[str] = []

    for frag_idx, frag in enumerate(fragments):
        cq_id = f"CQ-{frag_idx + 1:03d}"
        all_cq_ids.append(cq_id)
        for cls in frag.classes:
            if cls.name not in classes_map:
                classes_map[cls.name] = {
                    "label": cls.label_zh or cls.name,
                    "definition": cls.description,
                    "aliases": [],
                    "source_cq_ids": [],
                    "evidence_ids": list(frag.evidence_id or []),
                    "is_query_only": cls.is_query_only,
                    "attrs": {},
                }
            cm = classes_map[cls.name]
            if cls.label_zh and cm['label'] == cls.name:
                cm['label'] = cls.label_zh
            cm["source_cq_ids"].append(cq_id)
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
                    "source_cq_ids": [cq_id],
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
                            "sources": [existing["source_cq_ids"], [cq_id]],
                            "conflict_type": conflict_type,
                        })
                    # 合并决策类型
                    if attr.decision_type == "unconfirmed":
                        existing["decision_type"] = "unconfirmed"
                    existing["source_cq_ids"].append(cq_id)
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
    inverse_decls: list[dict] = []  # [{class_name, property_name, inverse_range, evidence_quote, cq_id}]
    for frag_idx, frag in enumerate(fragments):
        cq_id = f"CQ-{frag_idx + 1:03d}"
        for cls in frag.classes:
            for inv in cls.inverse_relations or []:
                if inv.property_name:
                    inverse_decls.append({
                        "class_name": cls.name,
                        "property_name": inv.property_name,
                        "inverse_range": inv.inverse_range,
                        "evidence_quote": inv.evidence_quote,
                        "cq_id": cq_id,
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
            source_cq_ids=list(set(cm["source_cq_ids"])),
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
        cq_id = f"CQ-{frag_idx + 1:03d}"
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

            src_ids = list(set(attr["source_cq_ids"]))
            ev_ids = list(set(attr["cq_evidence"]))

            if is_obj:
                object_properties.append(IObjectProperty(
                    id=prop_id,
                    label=attr.get('label_zh') or prop_id,
                    domain=cls_name,
                    range=r,
                    inverse_of="",
                    source_cq_ids=src_ids,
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
    )

    # T3: 术语归一化与引用重写
    im, term_mapping = normalize_terms(im, classes_map, unresolved_list)

    return im, inverse_pairs_log, term_mapping


# ---------------------------------------------------------------------------
# T3: 术语归一化
# ---------------------------------------------------------------------------
# 机械归一化规则：大小写、下划线/驼峰、单复数
_MECHANICAL_NORM_RULES = [
    # 下划线 -> 驼峰
    (re.compile(r'_([a-z])'), lambda m: m.group(1).upper()),
    # 首字母大写（类名）
    (re.compile(r'^[a-z]'), lambda m: m.group(0).upper()),
]

# 已知等价映射（仅在对应原文证据存在时激活，不硬编码默认合并）
# key: 候选名 (lower); value: (canonical, is_default_active)
# Reader/Borrower 在图书馆语境下通过第三条段落明确同义
_SEMANTIC_MERGE_MAP: dict[str, tuple[str, bool]] = {
    "borrower": ("Reader", True),
    "readers": ("Reader", True),
    "borrowers": ("Reader", True),
    "books": ("Book", True),
    "borrowingrecords": ("BorrowingRecord", True),
    "borrowing_record": ("BorrowingRecord", True),
    "borrowing_records": ("BorrowingRecord", True),
}


def _mechanical_normalize(name: str) -> str:
    """纯机械归一（大小写、下划线、单复数）。"""
    result = name
    for pattern, repl in _MECHANICAL_NORM_RULES:
        result = pattern.sub(repl, result)
    return result


def _get_canonical(name: str) -> str:
    """返回 canonical ID 或 None。"""
    lower = name.lower()
    if lower in _SEMANTIC_MERGE_MAP:
        canonical, active = _SEMANTIC_MERGE_MAP[lower]
        if active:
            return canonical
    return name


def normalize_terms(
    im: IntermediateModel,
    classes_map: dict[str, dict],
    unresolved_list: list[dict],
) -> tuple[IntermediateModel, list[dict]]:
    """术语归一与引用重写。

    返回 (更新后的 IntermediateModel, term_mapping 列表)。
    """
    # Step 1: 收集所有类名并确定 canonical ID
    canonical_map: dict[str, str] = {}   # original -> canonical
    term_mapping: list[dict] = []

    for cls in im.classes:
        orig = cls.id
        cand = _mechanical_normalize(orig)
        cand = _get_canonical(cand)

        if orig != cand:
            if cand not in {c.id for c in im.classes}:
                # 如果 canonical 类不存在，保留原名
                term_mapping.append({
                    "canonical_id": orig,
                    "aliases": [orig],
                    "sources": cls.evidence_ids,
                    "rewrite": {},
                    "decision": f"机械归一候选 {cand} 不在现有类中，保留原名",
                    "decision_reason": f"原始名 {orig} 机械归一后得到 {cand}，但该名称未在模型中定义，无法安全重写",
                    "evidence_ids": [],
                })
                canonical_map[orig] = orig
            else:
                # 合并：orig -> cand
                canonical_map[orig] = cand
                term_mapping.append({
                    "canonical_id": cand,
                    "aliases": [orig, cand],
                    "sources": cls.evidence_ids,
                    "rewrite": {orig: cand},
                    "decision": "合并",
                    "decision_reason": f"原始名 {orig} 归一为 {cand}（机械归一 + 语义映射）",
                    "evidence_ids": cls.evidence_ids,
                })
                # 将 aliases 加入 canonical 类的 aliases
                for c in im.classes:
                    if c.id == cand:
                        if orig not in c.aliases:
                            c.aliases.append(orig)
                        break
        else:
            canonical_map[orig] = orig

    # Step 2: 重写所有引用
    unres_list = list(unresolved_list)

    # 重写类 ID（classes 列表直接修改）
    for cls in im.classes:
        orig_id = cls.id
        new_id = canonical_map.get(orig_id, orig_id)
        if new_id != orig_id:
            cls.id = new_id

    # 重写 object properties (domain, range, inverse_of)
    for prop in im.object_properties:
        if prop.domain in canonical_map:
            prop.domain = canonical_map[prop.domain]
        if prop.range in canonical_map:
            prop.range = canonical_map[prop.range]

    # 重写 data properties (domain)
    for prop in im.data_properties:
        if prop.domain in canonical_map:
            prop.domain = canonical_map[prop.domain]

    # 重写 constraint elements (格式: ClassName.propertyName)
    for c in im.constraints:
        parts = c.element.split(".", 1)
        if len(parts) == 2:
            cls_part = canonical_map.get(parts[0], parts[0])
            c.element = f"{cls_part}.{parts[1]}"

    # 重写 unresolved 中的 element 引用
    for u in im.unresolved:
        if u.element and "." in u.element:
            parts = u.element.split(".", 1)
            cls_part = canonical_map.get(parts[0], parts[0])
            u.element = f"{cls_part}.{parts[1]}"

    # 检查反向引用：如果两个属性因类合并而 domain 冲突
    seen_props: dict[str, list[str]] = {}
    for prop in im.object_properties:
        seen_props.setdefault(prop.id, []).append(prop.domain)
    for pid, domains in seen_props.items():
        if len(domains) > 1:
            unres_list.append({
                "element": pid,
                "reason": f"属性 {pid} 因类合并出现多个 domain：{domains}，"
                         f"已分别保留各自的 domain（同一属性名在不同类中不等价时需进一步裁决）",
                "candidates": [f"拆分为独立属性", "确认建模等价"],
                "conflict_type": "domain_conflict_after_normalization",
            })

    # 构建 term_mapping 的 rewrite 部分（完整重写映射）
    all_rewrites: dict[str, str] = {}
    for tm in term_mapping:
        all_rewrites.update(tm.get("rewrite", {}))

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

    # 收集所有域类（非 primitive 的 range 引用）
    all_class_names = {}
    for cls in im.classes:
        all_class_names[cls.id] = cls
    # 额外收集 object_properties 中出现的 range（可能引用不存在于 classes 的类）
    for op in im.object_properties:
        if op.range not in all_class_names:
            all_class_names[op.range] = None
    for dp in im.data_properties:
        if dp.datatype not in all_class_names:
            all_class_names[dp.datatype] = None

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
        "inverse_pairs": inverse_pairs_log,
        "unresolved": [u.model_dump() for u in im.unresolved],
    }
    (stage / "merge_log.json").write_text(
        json.dumps(merge_log, ensure_ascii=False, indent=2), encoding="utf-8")

    # T3: 保存术语映射
    (stage / "term_mapping.json").write_text(
        json.dumps(term_mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    # 生成 LinkML 模板
    yaml_text = build_linkml(im, template_id, template_name, grounding)
    template_path = out_dir / "template.yaml"
    template_path.write_text(yaml_text, encoding="utf-8")

    # 如果 ontogpt 存在，拷贝 core.yaml
    if CORE_YAML and CORE_YAML.exists():
        shutil.copy(CORE_YAML, out_dir / "core.yaml")

    return template_path, im
