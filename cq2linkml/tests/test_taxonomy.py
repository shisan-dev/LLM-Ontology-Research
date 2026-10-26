"""Taxonomy support: explicit provenance, deterministic checks, lossless OWL."""
import json

import pytest
import yaml
from rdflib import Graph, Namespace, RDFS

from cq2linkml import schema
from cq2linkml.export import export_owl, export_owl_rdfxml, save_schema_mapping
from cq2linkml.merge import assemble, build_linkml, fragments_to_intermediate
from cq2linkml.schema import IClass, IDataProperty, IObjectProperty, IntermediateModel, TBoxFragment


def model(edges=(), classes=("Child", "Parent", "Other"), **kwargs):
    return IntermediateModel(classes=[IClass(id=c) for c in classes],
                             subclasses=[dict(child=c, parent=p) for c, p in edges], **kwargs)


def issues(im):
    from cq2linkml import taxonomy
    return taxonomy.validate_taxonomy(im)


def test_old_models_have_independent_empty_taxonomy_defaults():
    frag = TBoxFragment(competency_question="q", classes=[dict(name="Child", description="")])
    assert getattr(frag, "subclasses", None) == []
    assert getattr(IntermediateModel(), "subclasses", None) == []
    assert hasattr(schema, "SubclassDef")


def test_fragment_parse_and_merge_preserve_edges_evidence_and_distinct_ids():
    fragments = [TBoxFragment(competency_question="q", evidence_id=[f"S{i}"],
        classes=[dict(name=n, description="") for n in ("Child", "Parent", "Parents")],
        subclasses=[dict(child="Child", parent="Parent", source_cq_ids=["CQ-explicit"],
            evidence_items=[dict(quote=f"quote {i}", evidence_ids=[f"S{i}"])])]) for i in (1, 2)]
    im, _, _ = fragments_to_intermediate(fragments)
    assert len(getattr(im, "subclasses", [])) == 1
    edge = im.subclasses[0]
    assert (edge.child, edge.parent) == ("Child", "Parent")
    assert edge.source_cq_ids == ["CQ-explicit"]
    assert edge.source_fragment_indexes == [1, 2]
    assert [e.quote for e in edge.evidence_items] == ["quote 1", "quote 2"]
    assert {c.id for c in im.classes} == {"Child", "Parent", "Parents"}
    assert IntermediateModel.model_validate_json(im.model_dump_json()) == im


def test_owl_formats_emit_all_multi_parent_edges_isomorphically():
    im = model([("Child", "Parent"), ("Child", "Other")])
    ns = Namespace("http://taxonomy.example/")
    ttl = Graph().parse(data=export_owl(im, str(ns)), format="turtle")
    xml = Graph().parse(data=export_owl_rdfxml(im, str(ns)), format="xml")
    assert set(ttl.objects(ns.Child, RDFS.subClassOf)) == {ns.Parent, ns.Other}
    assert ttl.isomorphic(xml)
    assert len(im.subclasses) == 2


def test_schema_mapping_includes_taxonomy_provenance(tmp_path):
    im = model([("Child", "Parent")])
    save_schema_mapping(im, tmp_path)
    mapping = json.loads((tmp_path / "schema_mapping.json").read_text())
    assert mapping.get("subclasses") == [e.model_dump() for e in im.subclasses]


def test_single_parent_linkml_is_a_preserves_domain_scoped_properties(tmp_path):
    im = model([("Child", "Parent")], data_properties=[
        IDataProperty(id="name", domain="Child"), IDataProperty(id="name", domain="Parent")])
    text = build_linkml(im, "test", "taxonomy")
    classes = yaml.safe_load(text)["classes"]
    assert classes["Child"].get("is_a") == "Parent"
    assert set(classes["Child"]["attributes"]) != set(classes["Parent"]["attributes"])
    from cq2linkml.validate import validate_template
    path = tmp_path / "template.yaml"
    path.write_text(text)
    assert validate_template(path) == []


def test_multi_parent_linkml_explicit_failure_keeps_internal_edges():
    im = model([("Child", "Parent"), ("Child", "Other")])
    before = im.model_dump()
    with pytest.raises(ValueError, match="multiple parents") as caught:
        build_linkml(im, "test", "taxonomy")
    assert caught.value.report["issues"][0]["code"] == "linkml_multiple_parents_unsupported"
    assert im.model_dump() == before


def test_assemble_saves_linkml_loss_report_and_im_before_failure(tmp_path):
    fragment = TBoxFragment(competency_question="q", classes=[dict(name=n, description="")
        for n in ("Child", "Parent", "Other")], subclasses=[dict(child="Child", parent=n)
        for n in ("Parent", "Other")])
    with pytest.raises(ValueError, match="multiple parents"):
        assemble([fragment], tmp_path, "test", "taxonomy")
    saved = json.loads((tmp_path / "stage_merge/intermediate_model.json").read_text())
    assert len(saved["subclasses"]) == 2
    report = json.loads((tmp_path / "stage_merge/linkml_export_report.json").read_text())
    assert report["supported"] is False
    assert not (tmp_path / "template.yaml").exists()


def test_taxonomy_endpoint_errors_are_structured_and_deterministic():
    im = model([("Missing", "Parent"), ("Child", "Absent")])
    found = issues(im)
    assert {i["code"] for i in found} == {"taxonomy_dangling_child", "taxonomy_dangling_parent"}
    assert all(i["severity"] == "error" and i["element"] for i in found)
    reverse = im.model_copy(update={"subclasses": list(reversed(im.subclasses))})
    assert issues(reverse) == found


@pytest.mark.parametrize("edges,code", [([("Child", "Child")], "taxonomy_self_reference"),
    ([("Child", "Parent"), ("Parent", "Other"), ("Other", "Child")], "taxonomy_cycle")])
def test_cycles_are_policy_unresolved_not_claimed_logically_inconsistent(edges, code):
    found = issues(model(edges))
    item = next(i for i in found if i["code"] == code)
    assert item["severity"] == "unresolved"
    assert item["logical_consistency"] == "not_evaluated"
    assert "policy" in item["reason"]
    with pytest.raises(ValueError, match="taxonomy"):
        export_owl(model(edges))
    with pytest.raises(ValueError, match="taxonomy"):
        build_linkml(model(edges), "test", "taxonomy")


def test_inherited_data_range_conflict_transitive_and_multiple_parents():
    im = model([("Child", "Parent"), ("Child", "Other")], data_properties=[
        IDataProperty(id="value", domain="Parent", datatype="integer"),
        IDataProperty(id="value", domain="Other", datatype="string")])
    found = issues(im)
    conflict = next(i for i in found if i["code"] == "inherited_property_range_conflict")
    assert conflict["element"] == "Child.value"
    assert conflict["severity"] == "unresolved"
    assert conflict["property_identities"] == [["data", "Other", "value"], ["data", "Parent", "value"]]
    assert conflict["logical_consistency"] == "not_evaluated"
    assert not issues(model([], data_properties=im.data_properties))


def test_inherited_object_range_and_property_kind_conflicts_are_reviewed():
    im = model([("Child", "Parent"), ("Parent", "Other")],
        data_properties=[IDataProperty(id="value", domain="Other")],
        object_properties=[IObjectProperty(id="value", domain="Child", range="Parent")])
    conflict = next(i for i in issues(im) if i["code"] == "inherited_property_kind_conflict")
    assert conflict["element"] == "Child.value"
    im = model([("Child", "Parent")], object_properties=[
        IObjectProperty(id="value", domain="Parent", range="Other"),
        IObjectProperty(id="value", domain="Child", range="Parent")])
    assert any(i["code"] == "inherited_property_range_conflict" for i in issues(im))


def test_equal_ranges_and_diamond_inheritance_do_not_create_false_conflicts():
    im = model([("Child", "Parent"), ("Child", "Other"), ("Parent", "Root"), ("Other", "Root")],
        classes=("Child", "Parent", "Other", "Root"), data_properties=[
            IDataProperty(id="value", domain="Root"), IDataProperty(id="value", domain="Parent")])
    assert issues(im) == []


def test_fragment_parser_preserves_taxonomy_and_rejects_empty_endpoint():
    from cq2linkml.schema import parse_fragment
    payload = dict(competency_question="q", classes=[dict(name="Child", description="")],
                   subclasses=[dict(child="Child", parent="Parent")])
    fragment, errors = parse_fragment(json.dumps(payload))
    assert not errors and fragment.subclasses[0].parent == "Parent"
    payload["subclasses"][0]["parent"] = ""
    fragment, errors = parse_fragment(json.dumps(payload))
    assert fragment is None and errors


def test_dangling_taxonomy_cannot_export_or_write_partial_artifact(tmp_path):
    im = model([("Child", "Missing")])
    for exporter in (export_owl, export_owl_rdfxml):
        path = tmp_path / exporter.__name__
        with pytest.raises(ValueError, match="taxonomy_dangling_parent") as caught:
            exporter(im, file_path=path)
        assert caught.value.issues[0]["severity"] == "error"
        assert not path.exists()
    with pytest.raises(ValueError, match="taxonomy_dangling_parent"):
        build_linkml(im, "test", "taxonomy")


def test_duplicate_edges_are_single_parent_and_helpers_never_mutate():
    from cq2linkml.taxonomy import taxonomy_parents, linkml_parent_map
    im = model([("Child", "Parent"), ("Child", "Parent")])
    before = im.model_dump()
    assert taxonomy_parents(im) == {"Child": ["Parent"]}
    assert linkml_parent_map(im) == {"Child": "Parent"}
    assert issues(im) == []
    assert im.model_dump() == before


def test_inherited_constraints_are_flagged_for_review_without_invented_reasoning():
    from cq2linkml.schema import IConstraint
    im = model([("Child", "Parent")], constraints=[
        IConstraint(element="Parent.value", constraint="max_cardinality=1")])
    found = issues(im)
    item = next(i for i in found if i["code"] == "inherited_constraint_review_required")
    assert item["element"] == "Child"
    assert item["severity"] == "unresolved"
    assert item["logical_consistency"] == "not_evaluated"
    assert item["inherited_constraints"][0]["element"] == "Parent.value"
    assert im.constraints[0].element == "Parent.value"
