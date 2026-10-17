"""Behavioral regressions for inverse adjudication, validation and exports."""
import json
from itertools import permutations

import pytest
import yaml
from rdflib import Graph, Namespace, OWL, RDF, RDFS

from cq2linkml.schema import (TBoxFragment, ClassDef, AttributeDef, InverseDef,
                             IntermediateModel, IClass, IObjectProperty)
from cq2linkml.merge import fragments_to_intermediate, build_linkml
from cq2linkml.validate import validate_consistency
from cq2linkml.export import export_owl, save_schema_mapping


def fragment(owner, attrs=(), declarations=(), evidence="E1"):
    return TBoxFragment(competency_question=owner, evidence_id=[evidence], classes=[
        ClassDef(name=owner, description=owner, attributes=[AttributeDef(name=n, range=r) for n, r in attrs],
                 inverse_relations=[InverseDef(property_name=n, inverse_range=r,
                                               evidence_quote="explicit inverse declaration")
                                    for n, r in declarations])])


def merge(*fragments):
    return fragments_to_intermediate(list(fragments))[0]


def pairs(im):
    return {(p.domain, p.id): p.inverse_of for p in im.object_properties}


def test_correct_pair():
    im = merge(fragment("Alpha", [("forward", "Beta")], [("forward", "Alpha")]),
               fragment("Beta", [("back", "Alpha")]))
    assert pairs(im) == {("Alpha", "forward"): "back", ("Beta", "back"): "forward"}
    assert not im.unresolved
    assert not validate_consistency(im)


def test_wrong_endpoint_rejected_with_provenance():
    im = merge(fragment("Alpha", [("forward", "Beta")], [("forward", "Gamma")], "S-wrong"),
               fragment("Beta", [("back", "Gamma")]), fragment("Gamma"))
    assert not any(p.inverse_of for p in im.object_properties)
    u = next(u for u in im.unresolved if u.element == "Alpha.forward")
    assert u.evidence_ids == ["S-wrong"] and u.sources


def test_ambiguity_not_resolved_by_first_candidate():
    fs = [fragment("Alpha", [("forward", "Beta")], [("forward", "Alpha")]),
          fragment("Beta", [("backOne", "Alpha"), ("backTwo", "Alpha")])]
    for order in permutations(fs):
        im = merge(*order)
        assert not any(p.inverse_of for p in im.object_properties)
        u = next(u for u in im.unresolved if u.element == "Alpha.forward")
        assert set(u.candidates) == {"Beta.backOne", "Beta.backTwo"}


def test_self_inverse_without_symmetry_is_unresolved():
    im = merge(fragment("Alpha", [("peers", "Alpha")], [("peers", "Alpha")]))
    assert pairs(im) == {("Alpha", "peers"): ""}
    assert im.unresolved


def test_same_name_different_domains_pair_independently():
    im = merge(fragment("Alpha", [("ref", "Beta")], [("ref", "Alpha")]),
               fragment("Beta", [("back", "Alpha")]),
               fragment("Gamma", [("ref", "Delta")], [("ref", "Gamma")]),
               fragment("Delta", [("back", "Gamma")]))
    assert pairs(im) == {("Alpha", "ref"): "back", ("Beta", "back"): "ref",
                         ("Gamma", "ref"): "back", ("Delta", "back"): "ref"}
    assert not validate_consistency(im)


def test_conflicting_proposals_are_order_independent():
    fs = [fragment("Alpha", [("first", "Beta"), ("second", "Beta")],
                   [("first", "Alpha"), ("second", "Alpha")]),
          fragment("Beta", [("back", "Alpha")])]
    for order in permutations(fs):
        im = merge(*order)
        assert not any(p.inverse_of for p in im.object_properties)
        assert any(u.conflict_type == "inverse_conflict" for u in im.unresolved)


def test_invalid_declaration_survives_independent_valid_pair():
    im = merge(fragment("Alpha", [("forward", "Beta")], [("forward", "Gamma")]),
               fragment("Beta", [("back", "Alpha")], [("back", "Beta")]), fragment("Gamma"))
    assert pairs(im)[("Alpha", "forward")] == "back"
    assert any(u.element == "Alpha.forward" for u in im.unresolved)


def test_conflicting_forward_ranges_never_yield_confirmed_inverse():
    fs = [fragment("Alpha", [("ref", "Beta")], [("ref", "Alpha")]),
          fragment("Alpha", [("ref", "Gamma")], [("ref", "Alpha")]),
          fragment("Beta", [("back", "Alpha")]), fragment("Gamma", [("back", "Alpha")])]
    for order in (fs, list(reversed(fs))):
        im = merge(*order)
        assert not any(p.inverse_of for p in im.object_properties)
        assert any(u.element == "Alpha.ref" and u.conflict_type.startswith("inverse")
                   for u in im.unresolved)


@pytest.mark.parametrize("props", [
    [("forward", "Alpha", "Beta", "back"), ("back", "Beta", "Gamma", "forward")],
    [("forward", "Alpha", "Beta", "back"), ("back", "Beta", "Alpha", "")],
    [("forward", "Alpha", "Beta", "missing")],
    [("peers", "Alpha", "Alpha", "peers")],
    [("forward", "Alpha", "Beta", "back"), ("back", "Beta", "Alpha", "forward"),
     ("back", "Beta", "Gamma", "forward")],
])
def test_validator_rejects_manually_corrupted_models(props):
    im = IntermediateModel(classes=[IClass(id=n) for n in ("Alpha", "Beta", "Gamma")],
        object_properties=[IObjectProperty(id=n, domain=d, range=r, inverse_of=i)
                           for n, d, r, i in props])
    assert validate_consistency(im)


def test_exports_preserve_distinct_same_named_properties(tmp_path):
    im = merge(fragment("Alpha", [("ref", "Beta")], [("ref", "Alpha")]),
               fragment("Beta", [("back", "Alpha")]),
               fragment("Gamma", [("ref", "Delta")], [("ref", "Gamma")]),
               fragment("Delta", [("back", "Gamma")]))
    save_schema_mapping(im, tmp_path)
    mapping = json.loads((tmp_path / "schema_mapping.json").read_text())["object_properties"]
    assert len(mapping) == 4
    g = Graph().parse(data=export_owl(im), format="turtle")
    ns = Namespace("http://example.org/library/")
    assert len(set(g.subjects(RDF.type, OWL.ObjectProperty))) == 4
    template = yaml.safe_load(build_linkml(im, "test", "test"))
    for domain, target in [("Alpha", "Beta"), ("Gamma", "Delta")]:
        uri, = g.subjects(RDFS.domain, ns[domain])
        inverse, = g.objects(uri, OWL.inverseOf)
        assert (inverse, RDFS.domain, ns[target]) in g
        assert (inverse, RDFS.range, ns[domain]) in g
        attrs = template["classes"][domain]["attributes"]
        key, = attrs
        inv_key = attrs[key]["inverse"]
        assert template["classes"][target]["attributes"][inv_key]["inverse"] == key
        assert mapping[key]["domain"] == domain
        assert mapping[key]["inverse_of"] == inv_key


def test_reciprocal_declaration_does_not_hide_ambiguity():
    fs = [fragment("Alpha", [("forward", "Beta")], [("forward", "Alpha")]),
          fragment("Beta", [("backOne", "Alpha"), ("backTwo", "Alpha")],
                   [("backOne", "Beta")])]
    for order in permutations(fs):
        im = merge(*order)
        assert not any(p.inverse_of for p in im.object_properties)
        assert any(u.conflict_type == "inverse_ambiguous" for u in im.unresolved)
        graph = Graph().parse(data=export_owl(im), format="turtle")
        assert not list(graph.triples((None, OWL.inverseOf, None)))
        template = yaml.safe_load(build_linkml(im, "test", "test"))
        assert not any(a.get("inverse") for c in template["classes"].values()
                       for a in c.get("attributes", {}).values())


def test_same_local_name_across_two_classes_is_not_self_inverse(tmp_path):
    im = merge(fragment("Alpha", [("related", "Beta")], [("related", "Alpha")]),
               fragment("Beta", [("related", "Alpha")], [("related", "Beta")]))
    assert pairs(im) == {("Alpha", "related"): "related", ("Beta", "related"): "related"}
    assert not validate_consistency(im)
    graph = Graph().parse(data=export_owl(im), format="turtle")
    edges = list(graph.triples((None, OWL.inverseOf, None)))
    assert len(edges) == 2 and all(a != b for a, _, b in edges)
    path = tmp_path / "template.yaml"
    path.write_text(build_linkml(im, "test", "test"))
    from cq2linkml.validate import validate_template
    assert validate_template(path) == []


def test_missing_declared_property_is_traced():
    im = merge(fragment("Alpha", [], [("missing", "Alpha")], "S-missing"))
    assert not im.object_properties
    assert len(im.unresolved) == 1
    assert im.unresolved[0].element == "Alpha.missing"
    assert im.unresolved[0].evidence_ids == ["S-missing"]
