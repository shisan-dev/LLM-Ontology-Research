import importlib.util
from pathlib import Path
import pytest
from rdflib import Graph, RDF, OWL, URIRef, BNode
from rdflib.compare import isomorphic

ROOT = Path(__file__).resolve().parents[1]


def module():
    path = ROOT / 'external.py'
    assert path.exists(), 'external experiment adapter missing'
    spec = importlib.util.spec_from_file_location('external_study_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_author_prompts_use_current_cq_and_prior_only_for_incremental():
    m = module()
    a = m.author_prompt('memoryless_author', 'Where do students study?', 'university')
    assert 'Where do students study?' in a and 'Cl_Professors' in a
    assert a.rstrip().endswith('Here is the last RDF:')
    b = m.author_prompt('ontogenia_no_patterns', 'Which animal eats plants?', 'wildlife', previous='PREVIOUS_TURTLE')
    assert 'PREVIOUS_TURTLE' in b and 'Which animal eats plants?' in b
    assert 'minCardinality' in b
    assert 'Species Eat' not in b


def test_patterns_are_explicit_additional_resource():
    m = module()
    a = m.author_prompt('ontogenia_patterns', 'Question?', 'wildlife')
    assert 'Species Eat' in a and 'Aquatic resources' in a


def test_rdf_decoder_preserves_axioms_and_anonymous_nodes():
    m = module()
    ttl = '@prefix : <http://e/> . @prefix owl: <http://www.w3.org/2002/07/owl#> . @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> . :A a owl:Class ; rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :p ; owl:someValuesFrom :B ] . :B a owl:Class .'
    g = m.decode_rdf('Here is the ontology:\n```turtle\n'+ttl+'\n```')
    assert isomorphic(g, Graph().parse(data=ttl, format='turtle'))
    assert any(isinstance(x, BNode) for t in g for x in t)
    assert isomorphic(m.decode_rdf(g.serialize(format='xml')), g)


def test_decoder_rejects_empty_and_external_entity_payloads():
    m = module()
    for raw in ('', '@prefix : <http://e/> . :x :p :y .', '<!DOCTYPE x SYSTEM "file:///etc/passwd"><x/>'):
        with pytest.raises(ValueError):
            m.decode_rdf(raw)


def test_fixed_denominator_rejects_missing_and_duplicate_states():
    m = module()
    cells = m.design()
    assert len(cells) == 4
    assert {x['domain'] for x in cells} == {'wine', 'awo'}
    rows = [{**c, 'variant':v} for c in cells for v in m.VARIANTS]
    m.require_complete(rows)
    with pytest.raises(ValueError): m.require_complete(rows[:-1])
    with pytest.raises(ValueError): m.require_complete(rows+[rows[0]])


def test_identifier_view_keeps_all_non_label_triples():
    m = module()
    g = m.decode_rdf('@prefix : <http://e/> . @prefix owl: <http://www.w3.org/2002/07/owl#> . @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> . :Student a owl:Class; rdfs:label "学生"@zh .')
    h = m.identifier_view(g)
    g.remove((None,m.RDFS.label,None));h.remove((None,m.RDFS.label,None))
    assert isomorphic(g,h)
