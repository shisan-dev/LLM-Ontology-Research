"""Detect identities before dict-based exports can silently overwrite them."""
import pytest

from cq2linkml.merge import build_linkml
from cq2linkml.property_identity import export_property_ids
from cq2linkml.schema import IntermediateModel, IClass, IDataProperty, IObjectProperty
from cq2linkml.validate import validate_syntax


def duplicate_classes():
    return IntermediateModel(classes=[IClass(id='Reader'), IClass(id='Reader')],
                             data_properties=[IDataProperty(id='name', domain='Reader')])


def test_duplicate_class_id_is_a_validation_error():
    assert any('Reader' in error and '重复' in error for error in validate_syntax(duplicate_classes()))


def test_linkml_rejects_duplicate_classes_instead_of_losing_one():
    with pytest.raises(ValueError, match='Reader'):
        build_linkml(duplicate_classes(), 'test', 'test')


def test_duplicate_data_identity_is_a_validation_error():
    im = IntermediateModel(classes=[IClass(id='Reader')], data_properties=[
        IDataProperty(id='name', domain='Reader'), IDataProperty(id='name', domain='Reader', datatype='integer')])
    assert any('Reader.name' in error for error in validate_syntax(im))


def test_export_keeps_separate_kinds_and_domains():
    im = IntermediateModel(classes=[IClass(id='A'), IClass(id='B')],
        object_properties=[IObjectProperty(id='value', domain='A', range='B')],
        data_properties=[IDataProperty(id='value', domain='A'), IDataProperty(id='value', domain='B')])
    ids = export_property_ids(im)
    assert len(set(ids.values())) == 3
    assert not validate_syntax(im)
