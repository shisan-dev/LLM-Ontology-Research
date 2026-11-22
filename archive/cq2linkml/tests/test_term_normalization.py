"""Distinct identifiers must not be merged by domain guesses or name casing."""
import pytest

from cq2linkml.merge import normalize_terms
from cq2linkml.schema import (IntermediateModel, IClass, IDataProperty,
                              IObjectProperty, IConstraint, IUnresolved)


@pytest.mark.parametrize('other', ['Borrower', 'Borrowers', 'Readers'])
def test_no_default_domain_equivalence(other):
    im = IntermediateModel(
        classes=[IClass(id=other, definition='银行贷款的借款人'), IClass(id='Reader')],
        data_properties=[IDataProperty(id='loanAmount', domain=other),
                         IDataProperty(id='cardNumber', domain='Reader')])
    before = im.model_dump()
    normalized, _ = normalize_terms(im, {}, [])
    assert normalized.model_dump() == before


@pytest.mark.parametrize('original,canonical', [('reader', 'Reader'), ('borrowing_record', 'BorrowingRecord')])
def test_format_candidate_keeps_all_structure_and_provenance(original, canonical):
    im = IntermediateModel(
        classes=[IClass(id=original, aliases=['原称'], source_cq_ids=['CQ-1'], evidence_ids=['S1']),
                 IClass(id=canonical, evidence_ids=['S2'])],
        object_properties=[IObjectProperty(id='related', domain=original, range=canonical)],
        data_properties=[IDataProperty(id='name', domain=original)],
        constraints=[IConstraint(element=original + '.name', constraint='required')],
        unresolved=[IUnresolved(element=original + '.name', reason='待确认')])
    before = im.model_dump()
    normalized, mapping = normalize_terms(im, {}, [])
    assert normalized.model_dump() == before
    assert mapping[0]['canonical_id'] == original
    assert mapping[0]['rewrite'] == {}
    assert mapping[0]['evidence_ids'] == ['S1']
    assert canonical in mapping[0]['decision_reason']

