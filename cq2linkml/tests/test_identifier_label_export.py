from rdflib import Graph, Namespace, RDF, RDFS, OWL, Literal
from rdflib.compare import isomorphic
from cq2linkml.schema import IntermediateModel, IClass, IObjectProperty, IDataProperty
from cq2linkml.export import export_owl, export_owl_rdfxml
import pytest


def sample():
    return IntermediateModel(classes=[IClass(id='Student',label='学生'),IClass(id='Teacher',label='教师')],
        object_properties=[IObjectProperty(id='advisor',label='导师',domain='Student',range='Teacher')],
        data_properties=[IDataProperty(id='name',label='姓名',domain='Student',datatype='string')])


def test_identifier_labels_change_only_display_and_keep_preferred_default():
    im=sample();ns=Namespace('http://example.test/')
    before=im.model_dump()
    old=Graph().parse(data=export_owl(im,base_iri=str(ns),language='en'),format='turtle')
    new=Graph().parse(data=export_owl(im,base_iri=str(ns),language='en',label_mode='identifier'),format='turtle')
    assert (ns.Student,RDFS.label,Literal('学生',lang='zh')) in old
    assert (ns.Student,RDFS.label,Literal('Student',lang='en')) in new
    assert (ns.advisor,RDFS.label,Literal('advisor',lang='en')) in new
    assert (ns.name,RDFS.label,Literal('name',lang='en')) in new
    assert {t for t in old if t[1]!=RDFS.label}=={t for t in new if t[1]!=RDFS.label}
    assert im.model_dump()==before


def test_identifier_mode_roundtrips_rdfxml_without_collapsing_properties():
    im=sample();im.data_properties.append(IDataProperty(id='name',label='名称',domain='Teacher',datatype='string'))
    ttl=Graph().parse(data=export_owl(im,language='en',label_mode='identifier'),format='turtle')
    xml=Graph().parse(data=export_owl_rdfxml(im,language='en',label_mode='identifier'),format='xml')
    assert isomorphic(ttl,xml)
    assert len(set(ttl.subjects(RDF.type,OWL.DatatypeProperty)))==2


def test_identifier_mode_rejects_ambiguous_language_or_unknown_mode():
    with pytest.raises(ValueError): export_owl(sample(),language='zh',label_mode='identifier')
    with pytest.raises(ValueError): export_owl(sample(),language='en',label_mode='unknown')
