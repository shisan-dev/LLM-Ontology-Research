import importlib.util
from pathlib import Path
import pytest
import sys
from rdflib.compare import isomorphic

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def module():
    p=ROOT/'parser_compat.py'
    assert p.exists(), 'parser compatibility recovery missing'
    spec=importlib.util.spec_from_file_location('parser_compat_test',p)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m


def test_author_requested_preamble_is_removed_without_changing_rdf():
    m=module()
    ttl='@prefix : <http://e/> . @prefix owl: <http://www.w3.org/2002/07/owl#> . :Student a owl:Class .'
    g,info=m.decode_compat('is this competency question answerable by the previous version? No.\n\n'+ttl)
    assert info['preamble_removed']
    assert isomorphic(g,m.e.decode_rdf(ttl))


def test_recovery_cannot_invent_statements_for_non_rdf_or_truncated_output():
    m=module()
    for raw in ('This is a class called Student.', '@prefix : <http://e/> . :Student a ['):
        with pytest.raises(ValueError):m.decode_compat(raw)
