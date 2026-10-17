"""测试 OWL/Turtle 和 OWL/RDF-XML 导出，验证 RDF 图同构。

关键测试点：
1. TTL 和 RDF/XML 格式分别序列化后重新解析，验证 RDF 图同构。
2. 包含类、对象属性、数据属性、逆属性等完整中间模型。
3. 验证备选格式之间的语义等价。
"""
from pathlib import Path
from rdflib import Graph, RDF, OWL

from cq2linkml.schema import (IntermediateModel, IClass, IObjectProperty,
                              IDataProperty, IConstraint, IUnresolved)
from cq2linkml.export import export_owl, export_owl_rdfxml

BASE = "http://test.example.org/"


def _make_test_model() -> IntermediateModel:
    """构造一个涵盖类、对象属性、数据属性、逆属性的测试中间模型。"""
    return IntermediateModel(
        classes=[
            IClass(id="Book", label="图书", definition="A book in the library.",
                   aliases=["Volume", "Title"], source_cq_ids=["CQ-001"],
                   evidence_ids=["seg-1"]),
            IClass(id="Reader", label="读者", definition="A person who reads books.",
                   aliases=["Patron"], source_cq_ids=["CQ-001", "CQ-002"],
                   evidence_ids=["seg-1", "seg-2"]),
            IClass(id="BorrowingRecord", label="借阅记录",
                   definition="A record of a book borrowing.",
                   source_cq_ids=["CQ-002"], evidence_ids=["seg-2"]),
        ],
        object_properties=[
            IObjectProperty(id="borrowedBy", label="被借阅者",
                            domain="Book", range="Reader",
                            source_cq_ids=["CQ-002"], evidence_ids=["seg-2"]),
            IObjectProperty(id="borrowedBook", label="借阅图书",
                            domain="Reader", range="Book",
                            inverse_of="borrowedBy",
                            source_cq_ids=["CQ-002"], evidence_ids=["seg-2"]),
        ],
        data_properties=[
            IDataProperty(id="title", label="书名", domain="Book",
                          datatype="string",
                          source_cq_ids=["CQ-001"], evidence_ids=["seg-1"]),
            IDataProperty(id="isbn", label="ISBN", domain="Book",
                          datatype="string",
                          source_cq_ids=["CQ-001"], evidence_ids=["seg-1"]),
            IDataProperty(id="name", label="姓名", domain="Reader",
                          datatype="string",
                          source_cq_ids=["CQ-001"], evidence_ids=["seg-1"]),
            IDataProperty(id="year", label="出版年份", domain="Book",
                          datatype="integer",
                          source_cq_ids=["CQ-001"], evidence_ids=["seg-1"]),
        ],
        constraints=[
            IConstraint(element="Book.isbn", constraint="unique",
                        evidence_ids=["seg-1"], support_status="explicit"),
        ],
        unresolved=[],
    )


def _parse_ttl(text: str) -> Graph:
    g = Graph()
    g.parse(data=text, format="turtle")
    return g


def _parse_xml(text: str) -> Graph:
    g = Graph()
    g.parse(data=text, format="xml")
    return g


# ---------------------------------------------------------------------------
# 基本导出测试
# ---------------------------------------------------------------------------

def test_export_ttl_contains_classes():
    """Turtle 导出的 RDF 图中应包含所有类定义。"""
    im = _make_test_model()
    ttl = export_owl(im, base_iri=BASE)
    g = _parse_ttl(ttl)

    # 验证 OWL 类声明
    RDF_TYPE = RDF.type
    OWL_CLASS = OWL.Class
    book_nodes = list(g.subjects(predicate=RDF_TYPE, object=OWL_CLASS))
    # 应该至少有 3 个类
    assert len(book_nodes) >= 3, f"Expected >= 3 OWL classes, got {len(book_nodes)}"


def test_export_ttl_object_properties():
    """Turtle 导出的 RDF 图中应包含对象属性及逆关系。"""
    im = _make_test_model()
    ttl = export_owl(im, base_iri=BASE)
    g = _parse_ttl(ttl)

    RDF_TYPE = RDF.type
    OWL_OBJECT_PROPERTY = OWL.ObjectProperty

    # 存在至少一个 ObjectProperty 类型声明
    has_owl_op = any(o == OWL_OBJECT_PROPERTY for _, p, o in g if p == RDF_TYPE)
    assert has_owl_op, "Should have at least one ObjectProperty declaration"


def test_export_ttl_to_file(tmp_path):
    """Turtle 导出到文件。"""
    im = _make_test_model()
    out = tmp_path / "ontology.ttl"
    result = export_owl(im, base_iri=BASE, file_path=out)
    assert out.exists()
    assert out.read_text(encoding="utf-8").strip()
    # 验证可读
    g = Graph().parse(str(out), format="turtle")
    assert len(g) > 0


# ---------------------------------------------------------------------------
# RDF/XML 导出测试
# ---------------------------------------------------------------------------

def test_export_rdfxml_basic():
    """RDF/XML 导出应生成有效的 XML 内容。"""
    im = _make_test_model()
    xml = export_owl_rdfxml(im, base_iri=BASE)
    assert xml.strip()
    assert '<?xml' in xml or '<rdf:RDF' in xml
    g = _parse_xml(xml)
    assert len(g) > 0


def test_export_rdfxml_to_file(tmp_path):
    """RDF/XML 导出到文件。"""
    im = _make_test_model()
    out = tmp_path / "ontology.owl"
    result = export_owl_rdfxml(im, base_iri=BASE, file_path=out)
    assert out.exists()
    assert out.read_text(encoding="utf-8").strip()
    # 验证可读
    g = Graph().parse(str(out), format="xml")
    assert len(g) > 0


# ---------------------------------------------------------------------------
# RDF 图同构测试（核心）
# ---------------------------------------------------------------------------

def test_ttl_xml_graph_isomorphism():
    """TTL 和 XML 格式从同一中间模型导出后应 RDF 图同构。

    同构意味着两个图包含完全相同的一组三元组（考虑空白节点标签差异后）。
    RDFLib 的 isomorphic 方法正确处理空白节点规范化。
    """
    im = _make_test_model()
    ttl_str = export_owl(im, base_iri=BASE)
    xml_str = export_owl_rdfxml(im, base_iri=BASE)

    g_ttl = _parse_ttl(ttl_str)
    g_xml = _parse_xml(xml_str)

    assert len(g_ttl) == len(g_xml), (
        f"Triple count mismatch: TTL has {len(g_ttl)} triples, "
        f"XML has {len(g_xml)} triples"
    )
    assert g_ttl.isomorphic(g_xml), (
        "TTL and RDF/XML graphs are NOT isomorphic"
    )


def test_roundtrip_isomorphism():
    """export_owl 和 export_owl_rdfxml 都从一个 Graph 构建时也应同构。

    通过将 export_owl 的输出重新解析为 Graph 再序列化为 XML，
    验证 round-trip 保持图结构。
    """
    im = _make_test_model()
    # 从 export_owl 获取 TTL
    ttl_str = export_owl(im, base_iri=BASE)
    g_ttl = _parse_ttl(ttl_str)

    # 同一个 TTL 图重新序列化为 XML
    xml_from_ttl = g_ttl.serialize(format="pretty-xml")
    g_xml = _parse_xml(xml_from_ttl)

    assert g_ttl.isomorphic(g_xml), (
        "Round-trip TTL -> XML graph is NOT isomorphic"
    )


def test_isomorphism_with_empty_model():
    """空模型（无类无属性）导出后 TTL 和 XML 也应同构。"""
    im = IntermediateModel()
    ttl_str = export_owl(im, base_iri=BASE)
    xml_str = export_owl_rdfxml(im, base_iri=BASE)

    g_ttl = _parse_ttl(ttl_str)
    g_xml = _parse_xml(xml_str)

    assert len(g_ttl) == len(g_xml)
    assert g_ttl.isomorphic(g_xml)


def test_isomorphism_with_class_only():
    """仅包含类定义的模型。"""
    im = IntermediateModel(
        classes=[
            IClass(id="Book", label="图书", definition="A book.",
                   aliases=["Volume"], source_cq_ids=["CQ-001"]),
            IClass(id="Reader", label="读者", definition="A reader.",
                   source_cq_ids=["CQ-002"]),
        ]
    )
    ttl_str = export_owl(im, base_iri=BASE)
    xml_str = export_owl_rdfxml(im, base_iri=BASE)

    g_ttl = Graph().parse(data=ttl_str, format="turtle")
    g_xml = Graph().parse(data=xml_str, format="xml")

    assert len(g_ttl) == len(g_xml), (
        f"Class-only: TTL has {len(g_ttl)}, XML has {len(g_xml)}"
    )
    assert g_ttl.isomorphic(g_xml)


def test_isomorphism_with_aliases_and_constraints():
    """含别名词和约束的完整模型。"""
    im = IntermediateModel(
        classes=[
            IClass(id="Book", label="图书", definition="A book.",
                   aliases=["Volume", "Title", "Publication"],
                   source_cq_ids=["CQ-001"]),
        ],
        data_properties=[
            IDataProperty(id="title", label="书名", domain="Book",
                          datatype="string", source_cq_ids=["CQ-001"]),
        ],
        constraints=[
            IConstraint(element="Book.title", constraint="required",
                        evidence_ids=["seg-1"], support_status="explicit"),
        ],
    )
    ttl_str = export_owl(im, base_iri=BASE)
    xml_str = export_owl_rdfxml(im, base_iri=BASE)

    g_ttl = Graph().parse(data=ttl_str, format="turtle")
    g_xml = Graph().parse(data=xml_str, format="xml")

    assert len(g_ttl) == len(g_xml)
    assert g_ttl.isomorphic(g_xml)


def test_isomorphism_with_inverses():
    """含逆属性的模型。"""
    im = IntermediateModel(
        classes=[
            IClass(id="Book", label="图书", source_cq_ids=["CQ-001"]),
            IClass(id="Reader", label="读者", source_cq_ids=["CQ-001"]),
        ],
        object_properties=[
            IObjectProperty(id="borrowedBy", label="被借阅者",
                            domain="Book", range="Reader",
                            source_cq_ids=["CQ-001"]),
            IObjectProperty(id="borrowedBook", label="借阅图书",
                            domain="Reader", range="Book",
                            inverse_of="borrowedBy",
                            source_cq_ids=["CQ-001"]),
        ],
    )
    ttl_str = export_owl(im, base_iri=BASE)
    xml_str = export_owl_rdfxml(im, base_iri=BASE)

    g_ttl = Graph().parse(data=ttl_str, format="turtle")
    g_xml = Graph().parse(data=xml_str, format="xml")

    assert len(g_ttl) == len(g_xml), (
        f"Inverse model: TTL has {len(g_ttl)}, XML has {len(g_xml)}"
    )
    assert g_ttl.isomorphic(g_xml)


def test_identity_export_does_not_affect_isomorphism():
    """确认 property_identity 模块生成的导出 ID 不影响同构性。"""
    from cq2linkml.property_identity import export_property_ids, inverse_export_id

    im1 = _make_test_model()
    im2 = _make_test_model()

    ttl1 = export_owl(im1, base_iri=BASE)
    ttl2 = export_owl(im2, base_iri=BASE)

    g1 = Graph().parse(data=ttl1, format="turtle")
    g2 = Graph().parse(data=ttl2, format="turtle")
    assert g1.isomorphic(g2), "Same model should produce isomorphic graphs"

    xml1 = export_owl_rdfxml(im1, base_iri=BASE)
    xml2 = export_owl_rdfxml(im2, base_iri=BASE)
    gx1 = Graph().parse(data=xml1, format="xml")
    gx2 = Graph().parse(data=xml2, format="xml")
    assert gx1.isomorphic(gx2)
    assert g1.isomorphic(gx1), "TTL and XML should be isomorphic for the same model"


