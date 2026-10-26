"""本体/Turtle/OWL 导出：从统一中间模型生成 ontology.ttl 和 ontology.owl。

使用 RDFLib 导出 OWL/Turtle 和 RDF/XML 格式。
在同等语义并行的情况下优先复用 RDFLib。
"""
from __future__ import annotations

import json
from pathlib import Path

from rdflib import Graph, Namespace, RDF, RDFS, OWL, Literal, XSD

from .schema import IntermediateModel
from .taxonomy import require_exportable_taxonomy
from .property_identity import export_property_ids, inverse_export_id

# 基础 IRI（实际使用中可配置）
DEFAULT_BASE = "http://example.org/library/"


def export_owl(im: IntermediateModel, base_iri: str = DEFAULT_BASE,
               file_path: Path | None = None,
               language: str = "zh", *, label_mode: str = "preferred") -> str:
    """中间模型 -> OWL/Turtle 字符串，可选落盘。

    显式区分类、对象属性、数据属性。
    不强行继承自 PROV Entity。
    domain/range 与中间模型保持一致。

    支持双语标签：
      - language="zh"（默认）：使用 label/definition/aliases（中文）
      - language="en"：使用 bilingual.label_en/bilingual.definition_en（英文标签）
      - 当请求语言的标签为空时，fallback 到主 label/definition
      - 显式 label_mode="identifier"：英文视图使用原始类/属性局部ID作标签，
        用于技术标识显示和表示诊断，不翻译、不修改身份或关系端点。
    """
    if label_mode not in {'preferred', 'identifier'}:
        raise ValueError(f'Unknown label mode: {label_mode}')
    if label_mode == 'identifier' and language != 'en':
        raise ValueError('Identifier labels require language="en".')
    require_exportable_taxonomy(im, format="owl")
    g = Graph()
    ns = Namespace(base_iri)
    SKOS = Namespace("http://www.w3.org/2004/02/skos/core#")
    g.bind("lib", ns)
    g.bind("owl", OWL)
    g.bind("rdfs", RDFS)
    g.bind("xsd", XSD)
    g.bind("skos", SKOS)

    export_ids = export_property_ids(im)

    is_en = language == "en"

    # ---------- 类 ----------
    for cls in im.classes:
        uri = ns[cls.id]
        g.add((uri, RDF.type, OWL.Class))
        if label_mode == 'identifier':
            g.add((uri, RDFS.label, Literal(cls.id, lang="en")))
        elif is_en and cls.bilingual.label_en:
            g.add((uri, RDFS.label, Literal(cls.bilingual.label_en, lang="en")))
        elif cls.label:
            g.add((uri, RDFS.label, Literal(cls.label, lang="zh")))
        if is_en and cls.bilingual.definition_en:
            g.add((uri, RDFS.comment, Literal(cls.bilingual.definition_en, lang="en")))
        elif cls.definition:
            g.add((uri, RDFS.comment, Literal(cls.definition, lang="zh")))
        # aliases: only emit for zh mode (bilingual aliases not yet in schema)
        if not is_en:
            for alias in cls.aliases:
                g.add((uri, SKOS.altLabel, Literal(alias, lang="zh")))

    for edge in im.subclasses:
        g.add((ns[edge.child], RDFS.subClassOf, ns[edge.parent]))

    # ---------- 对象属性 ----------
    for prop in im.object_properties:
        uri = ns[export_ids[("object", prop.domain, prop.id)]]
        g.add((uri, RDF.type, OWL.ObjectProperty))
        if label_mode == 'identifier':
            g.add((uri, RDFS.label, Literal(prop.id, lang="en")))
        elif is_en and prop.bilingual.label_en:
            g.add((uri, RDFS.label, Literal(prop.bilingual.label_en, lang="en")))
        elif prop.label:
            g.add((uri, RDFS.label, Literal(prop.label, lang="zh")))
        if prop.domain:
            g.add((uri, RDFS.domain, ns[prop.domain]))
        if prop.range:
            g.add((uri, RDFS.range, ns[prop.range]))
        if prop.inverse_of:
            inv_uri = ns[inverse_export_id(prop, export_ids)]
            g.add((uri, OWL.inverseOf, inv_uri))

    # ---------- 数据属性 ----------
    for prop in im.data_properties:
        uri = ns[export_ids[("data", prop.domain, prop.id)]]
        g.add((uri, RDF.type, OWL.DatatypeProperty))
        if label_mode == 'identifier':
            g.add((uri, RDFS.label, Literal(prop.id, lang="en")))
        elif is_en and prop.bilingual.label_en:
            g.add((uri, RDFS.label, Literal(prop.bilingual.label_en, lang="en")))
        elif prop.label:
            g.add((uri, RDFS.label, Literal(prop.label, lang="zh")))
        if prop.domain:
            g.add((uri, RDFS.domain, ns[prop.domain]))
        # datatype 映射
        dt_map = {
            "string": XSD.string,
            "integer": XSD.integer,
            "float": XSD.float,
            "boolean": XSD.boolean,
            "date": XSD.date,
            "double": XSD.double,
        }
        dt = dt_map.get(prop.datatype, XSD.string)
        g.add((uri, RDFS.range, dt))

    # 序列化
    ttl = g.serialize(format="turtle")
    if file_path:
        file_path.write_text(ttl, encoding="utf-8")
    return ttl


def export_owl_rdfxml(im: IntermediateModel, base_iri: str = DEFAULT_BASE,
                      file_path: Path | None = None,
                      language: str = "zh", *, label_mode: str = "preferred") -> str:
    """中间模型 -> OWL/RDF-XML 字符串，可选落盘。

    与 export_owl() 语义相同，仅序列化格式不同。
    用于需要 RDF/XML 格式的场景（如 ontology.owl 文件）。
    """
    # 先通过 turtle 构建图，再序列化为 RDF/XML，
    # 确保从同一中间模型生成的图与 TTL 版本 RDF 同构。
    ttl_str = export_owl(im, base_iri, language=language, label_mode=label_mode)
    g = Graph()
    g.parse(data=ttl_str, format="turtle")
    xml = g.serialize(format="pretty-xml")
    if file_path:
        file_path.write_text(xml, encoding="utf-8")
    return xml


def export_instances(data: list[dict], base_iri: str = DEFAULT_BASE,
                     file_path: Path | None = None) -> str:
    """规范化事实 -> 实例 Turtle 文件。

    data: 规范化事实列表，每项包含 type, id, 属性等。
    用于从 OntoGPT 抽取结果输出实例 RDF。
    """
    g = Graph()
    ns = Namespace(base_iri)
    g.bind("lib", ns)
    g.bind("xsd", XSD)

    for item in data:
        inst_type = item.get("type", "")
        inst_id = item.get("id", "")
        if not inst_id:
            continue
        uri = ns[inst_id]
        if inst_type:
            g.add((uri, RDF.type, ns[inst_type]))
        for key, value in item.items():
            if key in ("type", "id"):
                continue
            if isinstance(value, list):
                for v in value:
                    g.add((uri, ns[key], ns[str(v)] if not _is_literal(v) else Literal(v)))
            elif isinstance(value, dict):
                # 嵌套对象
                for k2, v2 in value.items():
                    if isinstance(v2, str):
                        g.add((uri, ns[f"{key}_{k2}"], Literal(v2)))
            else:
                if _is_literal(value):
                    g.add((uri, ns[key], Literal(str(value))))
                else:
                    g.add((uri, ns[key], ns[str(value)]))

    ttl = g.serialize(format="turtle")
    if file_path:
        file_path.write_text(ttl, encoding="utf-8")
    return ttl


def _is_literal(value) -> bool:
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str) and not value.startswith(("http://", "https://")):
        return True
    return False


def save_schema_mapping(im: IntermediateModel, out_dir: Path):
    """保存中间模型到本体的映射文件。"""
    export_ids = export_property_ids(im)
    mapping = {
        "namespace": DEFAULT_BASE,
        "classes": {c.id: {"label": c.label, "aliases": list(c.aliases),
                           "evidence": c.evidence_ids,
                           "source_cqs": c.source_cq_ids,
                           "source_fragments": c.source_fragment_indexes} for c in im.classes},
        "object_properties": {export_ids[("object", p.domain, p.id)]: {"local_id": p.id, "label": p.label, "domain": p.domain,
                                      "range": p.range,
                                      "inverse_of": inverse_export_id(p, export_ids),
                                      "source_cqs": p.source_cq_ids,
                                      "source_fragments": p.source_fragment_indexes,
                                      "evidence": p.evidence_ids}
                              for p in im.object_properties},
        "data_properties": {export_ids[("data", p.domain, p.id)]: {"local_id": p.id, "label": p.label, "domain": p.domain,
                                    "datatype": p.datatype,
                                    "source_cqs": p.source_cq_ids,
                                    "source_fragments": p.source_fragment_indexes,
                                    "evidence": p.evidence_ids}
                            for p in im.data_properties},
        "constraints": [{"element": c.element, "constraint": c.constraint,
                         "evidence_ids": c.evidence_ids,
                         "support_status": c.support_status}
                        for c in im.constraints],
        "subclasses": [edge.model_dump() for edge in im.subclasses],
        "unresolved": [u.model_dump() for u in im.unresolved],
    }
    (out_dir / "schema_mapping.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
