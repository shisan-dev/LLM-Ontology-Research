"""Tests for bilingual label export.

Tests:
1. Backward compatibility — export with default language="zh" uses label/definition
2. English export uses bilingual.label_en / bilingual.definition_en
3. Bilingual TTL and RDF/XML remain graph-isomorphic for each language
4. Fallback when requested language has empty bilingual fields
5. Object and data property bilingual labels
6. Round-trip isomorphism for bilingual mode
"""
from pathlib import Path
from rdflib import Graph, Literal, RDFS

from cq2linkml.schema import (IntermediateModel, IClass, IObjectProperty,
                              IDataProperty, BilingualLabels)
from cq2linkml.export import export_owl, export_owl_rdfxml

BASE = "http://test.example.org/"


def _make_bilingual_model() -> IntermediateModel:
    return IntermediateModel(
        classes=[
            IClass(
                id="Book", label="图书", definition="图书馆中的一本书。",
                bilingual=BilingualLabels(
                    label_en="Book",
                    definition_en="A book in the library.",
                ),
            ),
            IClass(
                id="Reader", label="读者", definition="阅读图书的人。",
                bilingual=BilingualLabels(
                    label_en="Reader",
                    definition_en="A person who reads books.",
                ),
            ),
        ],
        object_properties=[
            IObjectProperty(
                id="borrowedBy", label="被借阅者",
                domain="Book", range="Reader",
                bilingual=BilingualLabels(
                    label_en="borrowed by",
                ),
            ),
        ],
        data_properties=[
            IDataProperty(
                id="title", label="书名", domain="Book", datatype="string",
                bilingual=BilingualLabels(
                    label_en="title",
                ),
            ),
        ],
    )


def _make_partial_bilingual_model() -> IntermediateModel:
    """Some bilingual fields empty — tests fallback to primary label/definition."""
    return IntermediateModel(
        classes=[
            IClass(
                id="Book",
                label="图书",
                definition="图书馆中的一本书。",
                bilingual=BilingualLabels(
                    label_en="Book",
                    # definition_en intentionally empty
                ),
            ),
            IClass(
                id="Reader",
                label="读者",
                definition="阅读图书的人。",
                bilingual=BilingualLabels(
                    label_en="",
                    definition_en="A person who reads books.",
                ),
            ),
        ],
    )


def test_bilingual_fields_on_schema():
    """Verify BilingualLabels fields exist and default to empty."""
    bl = BilingualLabels()
    assert bl.label_en == ""
    assert bl.definition_en == ""
    assert bl.label_zh == ""
    assert bl.definition_zh == ""

    bl2 = BilingualLabels(label_en="Foo", definition_en="Bar")
    assert bl2.label_en == "Foo"
    assert bl2.definition_en == "Bar"


def test_zh_default_backward_compatible():
    """Default language=zh produces Chinese labels only."""
    im = _make_bilingual_model()
    ttl = export_owl(im, base_iri=BASE)
    g = Graph().parse(data=ttl, format="turtle")

    labels = list(g.objects(predicate=RDFS.label))
    zh_labels = [str(lbl) for lbl in labels
                 if isinstance(lbl, Literal) and lbl.language == "zh"]
    assert "图书" in zh_labels
    assert "读者" in zh_labels

    # English labels should NOT appear in zh mode
    en_labels = [str(lbl) for lbl in labels
                 if isinstance(lbl, Literal) and lbl.language == "en"]
    assert "Book" not in en_labels


def test_en_export_uses_bilingual():
    """language="en" should emit bilingual.label_en / .definition_en."""
    im = _make_bilingual_model()
    ttl = export_owl(im, base_iri=BASE, language="en")
    g = Graph().parse(data=ttl, format="turtle")

    labels = list(g.objects(predicate=RDFS.label))
    en_labels = [str(lbl) for lbl in labels
                 if isinstance(lbl, Literal) and lbl.language == "en"]
    assert "Book" in en_labels
    assert "Reader" in en_labels
    assert "borrowed by" in en_labels
    assert "title" in en_labels

    # Chinese labels should NOT appear in en mode
    zh_labels = [str(lbl) for lbl in labels
                 if isinstance(lbl, Literal) and lbl.language == "zh"]
    assert "图书" not in zh_labels
    assert "读者" not in zh_labels


def test_en_export_definitions():
    """English export should include bilingual definition_en as rdfs:comment."""
    im = _make_bilingual_model()
    ttl = export_owl(im, base_iri=BASE, language="en")
    g = Graph().parse(data=ttl, format="turtle")

    comments = list(g.objects(predicate=RDFS.comment))
    en_comments = [str(c) for c in comments
                   if isinstance(c, Literal) and c.language == "en"]
    assert "A book in the library." in en_comments
    assert "A person who reads books." in en_comments


def test_fallback_to_primary_when_bilingual_empty():
    """When bilingual fields are empty, fall back to primary label/definition."""
    im = _make_partial_bilingual_model()
    ttl = export_owl(im, base_iri=BASE, language="en")
    g = Graph().parse(data=ttl, format="turtle")

    labels = list(g.objects(predicate=RDFS.label))
    en_labels = [str(lbl) for lbl in labels
                 if isinstance(lbl, Literal) and lbl.language == "en"]
    # Book has label_en, so "Book" appears
    assert "Book" in en_labels
    # Reader has empty label_en -> fallback to cls.label="读者" with lang="zh"
    # So no English label for Reader. That's correct fallback behavior.

    comments = list(g.objects(predicate=RDFS.comment))
    en_comments = [str(c) for c in comments
                   if isinstance(c, Literal) and c.language == "en"]
    # Reader has definition_en, so it should appear
    assert "A person who reads books." in en_comments


def test_bilingual_ttl_xml_isomorphic():
    """Bilingual TTL and RDF/XML should be isomorphic for same language."""
    im = _make_bilingual_model()
    ttl_en = export_owl(im, base_iri=BASE, language="en")
    xml_en = export_owl_rdfxml(im, base_iri=BASE, language="en")

    g_ttl = Graph().parse(data=ttl_en, format="turtle")
    g_xml = Graph().parse(data=xml_en, format="xml")

    assert len(g_ttl) == len(g_xml), (
        f"Bilingual EN: triple count mismatch: "
        f"TTL {len(g_ttl)} vs XML {len(g_xml)}"
    )
    assert g_ttl.isomorphic(g_xml), "Bilingual EN graphs are NOT isomorphic"


def test_bilingual_zh_ttl_xml_isomorphic():
    """Chinese mode TTL and RDF/XML should be isomorphic."""
    im = _make_bilingual_model()
    ttl_zh = export_owl(im, base_iri=BASE, language="zh")
    xml_zh = export_owl_rdfxml(im, base_iri=BASE, language="zh")

    g_ttl = Graph().parse(data=ttl_zh, format="turtle")
    g_xml = Graph().parse(data=xml_zh, format="xml")

    assert len(g_ttl) == len(g_xml)
    assert g_ttl.isomorphic(g_xml)


def test_object_property_bilingual_label():
    """Object property bilingual labels export correctly."""
    im = _make_bilingual_model()
    ttl = export_owl(im, base_iri=BASE, language="en")
    g = Graph().parse(data=ttl, format="turtle")

    has_borrowed_by = any(
        str(o) == "borrowed by" and isinstance(o, Literal) and o.language == "en"
        for s, p, o in g
        if p == RDFS.label
    )
    assert has_borrowed_by


def test_data_property_bilingual_label():
    """Data property bilingual labels export correctly."""
    im = _make_bilingual_model()
    ttl = export_owl(im, base_iri=BASE, language="en")
    g = Graph().parse(data=ttl, format="turtle")

    has_title = any(
        str(o) == "title" and isinstance(o, Literal) and o.language == "en"
        for s, p, o in g
        if p == RDFS.label
    )
    assert has_title


def test_bilingual_export_to_file(tmp_path):
    """Bilingual export to files works for both languages."""
    im = _make_bilingual_model()
    en_ttl = tmp_path / "ontology_en.ttl"
    zh_ttl = tmp_path / "ontology_zh.ttl"

    export_owl(im, base_iri=BASE, file_path=en_ttl, language="en")
    export_owl(im, base_iri=BASE, file_path=zh_ttl, language="zh")

    assert en_ttl.exists()
    assert zh_ttl.exists()

    g_en = Graph().parse(str(en_ttl), format="turtle")
    g_zh = Graph().parse(str(zh_ttl), format="turtle")

    # Both should be valid and non-empty
    assert len(g_en) > 0
    assert len(g_zh) > 0
    # They should NOT be isomorphic (different labels)
    assert not g_en.isomorphic(g_zh), (
        "EN and ZH graphs should differ (different labels/definitions)"
    )


def test_bilingual_rdfxml_to_file(tmp_path):
    """Bilingual RDF/XML to file works."""
    im = _make_bilingual_model()
    out = tmp_path / "ontology.owl"
    result = export_owl_rdfxml(im, base_iri=BASE, file_path=out, language="en")
    assert out.exists()
    g = Graph().parse(str(out), format="xml")
    assert len(g) > 0

    labels = list(g.objects(predicate=RDFS.label))
    en_labels = [str(o) for o in labels
                 if isinstance(o, Literal) and o.language == "en"]
    assert "Book" in en_labels, "RDF/XML file should contain English bilingual labels"


def test_empty_model_bilingual():
    """Empty model with bilingual export should not crash."""
    im = IntermediateModel()
    ttl = export_owl(im, base_iri=BASE, language="en")
    xml = export_owl_rdfxml(im, base_iri=BASE, language="en")
    g_ttl = Graph().parse(data=ttl, format="turtle")
    g_xml = Graph().parse(data=xml, format="xml")
    assert len(g_ttl) == 0
    assert g_ttl.isomorphic(g_xml)


def test_cross_domain_same_name_keeps_distinct_domains_and_datatypes():
    from rdflib import Namespace, RDF, OWL, XSD
    ex = Namespace(BASE)
    im = IntermediateModel(classes=[IClass(id='Student'), IClass(id='Teacher')],
        data_properties=[IDataProperty(id='name', domain='Student', datatype='string'),
                         IDataProperty(id='name', domain='Teacher', datatype='integer')])
    ttl = Graph().parse(data=export_owl(im, base_iri=BASE), format='turtle')
    xml = Graph().parse(data=export_owl_rdfxml(im, base_iri=BASE), format='xml')
    assert ttl.isomorphic(xml)
    properties = set(ttl.subjects(RDF.type, OWL.DatatypeProperty))
    assert len(properties) == 2
    student = set(ttl.subjects(RDFS.domain, ex.Student))
    teacher = set(ttl.subjects(RDFS.domain, ex.Teacher))
    assert len(student) == len(teacher) == 1 and student.isdisjoint(teacher)
    assert (next(iter(student)), RDFS.range, XSD.string) in ttl
    assert (next(iter(teacher)), RDFS.range, XSD.integer) in ttl
