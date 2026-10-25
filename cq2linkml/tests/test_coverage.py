"""Coverage repair preserves identities and quarantines unsupported proposals."""
import json
from types import SimpleNamespace

import pytest

from cq2linkml import cli, pipeline
from cq2linkml.generation import GenerationFailed
from cq2linkml.merge import fragments_to_intermediate
from cq2linkml.property_identity import export_property_ids
from cq2linkml.schema import CQItem, TBoxFragment
from cq2linkml.sources import split_segments


def coverage():
    # An explicit assertion also makes the initial missing-module RED unambiguous.
    import importlib.util
    assert importlib.util.find_spec('cq2linkml.coverage'), 'coverage strategy is not implemented'
    from cq2linkml import coverage as module
    return module


CQS = [{'id': 'CQ-1', 'value': 'Which readers borrow books and when?'}]


def requirements(*names):
    return {'requirements': [{'cq_id': 'CQ-1', 'concepts': [
        {'name': name, 'definition': name + ' concept', 'representation': 'class',
         'support': 'explicit', 'reason': 'Needed for the reader borrowing question.'}
        for name in names]}]}


def attr(name, range='string', **kw):
    return {'name': name, 'range': range, 'description': 'Needed to answer CQ-1.',
            'evidence_items': [{'source_cq_id': 'CQ-1'}], **kw}


def fragment(*classes, **kw):
    return TBoxFragment(competency_question='Which readers borrow books and when?',
                        classes=list(classes), **kw)


def original():
    return fragment(
        {'name': 'Reader', 'description': 'Original reader definition', 'label_zh': '读者',
         'attributes': [attr('borrows', 'Book', label_zh='借阅', multivalued=True,
                             evidence_quote='The reader borrows books.')],
         'constraints': [{'element': 'Reader.borrows', 'constraint': 'at least one',
                          'evidence_quote': 'at least one book'}],
         'inverse_relations': [{'property_name': 'borrows', 'inverse_range': 'Reader',
                                'evidence_quote': 'Books are borrowed by readers.'}]},
        {'name': 'Book', 'description': 'A book', 'attributes': [attr('borrowedBy', 'Reader')]},
        evidence_id=['S1'], unresolved=[{'element': 'Reader', 'reason': 'Original note'}])


@pytest.mark.parametrize('mutation', ['unknown', 'duplicate', 'missing', 'invalid_representation'])
def test_requirement_ids_and_modeling_decisions_are_validated(mutation):
    value = requirements('Reader')
    if mutation == 'unknown':
        value['requirements'][0]['cq_id'] = 'CQ-invented'
    elif mutation == 'duplicate':
        value['requirements'] *= 2
    elif mutation == 'missing':
        value['requirements'] = []
    else:
        value['requirements'][0]['concepts'][0]['representation'] = 'everything_is_class'
    parsed, errors = coverage().parse_requirements(json.dumps(value), CQS)
    assert parsed is None and errors


def test_requirement_contract_accepts_nonclass_candidates_and_cqitem_shape():
    value = requirements('Reader', 'Book')
    value['requirements'][0]['concepts'][1]['representation'] = 'literal_value'
    parsed, errors = coverage().parse_requirements(json.dumps(value), [
        {'cq_id': 'CQ-1', 'question': CQS[0]['value']}])
    assert parsed == value and errors == []


def test_original_metadata_preserved_and_existing_class_stub_is_stripped():
    before = original()
    snapshot = before.model_dump()
    patch = fragment({'name': 'Reader', 'description': 'replacement', 'label_zh': '改名',
        'is_query_only': True, 'attributes': [attr('age', 'integer')],
        'constraints': [{'element': 'Reader.age', 'constraint': 'always 20'}],
        'inverse_relations': [{'property_name': 'age', 'inverse_range': 'Reader'}]})
    output, audit = coverage().apply_additions([before], patch, requirements('Reader'))
    assert before.model_dump() == snapshot == output[0].model_dump()
    assert output[0] is not before and len(output) == 2
    stub = output[1].classes[0]
    assert (stub.description, stub.label_zh, stub.is_query_only) == ('', '', False)
    assert stub.constraints == stub.inverse_relations == []
    assert [a.name for a in stub.attributes] == ['age']
    merged, _, _ = fragments_to_intermediate(output)
    reader = next(c for c in merged.classes if c.id == 'Reader')
    assert (reader.label, reader.definition) == ('读者', 'Original reader definition')
    assert audit['semantic_verified'] is False


@pytest.mark.parametrize('changed', [attr('borrows', 'string'), attr('borrows', 'Book', label_zh='替换')])
def test_existing_properties_never_overwritten(changed):
    before = original()
    output, audit = coverage().apply_additions([before], fragment(
        {'name': 'Reader', 'description': '', 'attributes': [changed]}), requirements('Reader'))
    assert [f.model_dump() for f in output] == [before.model_dump()]
    assert any(r['element'] == 'Reader.borrows' for r in audit['rejected'])


def test_unproposed_classes_and_dangling_ranges_quarantined():
    patch = fragment({'name': 'Reader', 'description': '', 'attributes': [attr('livesIn', 'City')]},
                     {'name': 'City', 'description': 'Unsupported city'})
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader'))
    assert len(output) == 1
    assert {r['reason'] for r in audit['rejected']} >= {'unproposed_class', 'dangling_range'}


def test_literal_requirement_does_not_authorize_a_class():
    plan = requirements('Red')
    plan['requirements'][0]['concepts'][0]['representation'] = 'literal_value'
    output, audit = coverage().apply_additions([original()], fragment(
        {'name': 'Red', 'description': 'A red value'}), plan)
    assert len(output) == 1 and audit['no_op']


def test_planned_new_class_and_property_are_added_together():
    patch = fragment({'name': 'Reader', 'description': '', 'attributes': [attr('visits', 'Library')]},
                     {'name': 'Library', 'description': 'A lending institution'})
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader', 'Library'))
    assert len(output) == 2 and not audit['no_op']
    assert {c.name for c in output[-1].classes} == {'Reader', 'Library'}
    assert {a['element'] for a in audit['accepted']} == {'Library', 'Reader.visits'}


@pytest.mark.parametrize('evidence', [[], [{'source_cq_id': 'invented'}]])
def test_property_requires_cq_relevance_proposal(evidence):
    patch = fragment({'name': 'Reader', 'description': '',
                      'attributes': [attr('age', 'integer', evidence_items=evidence)]})
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader'))
    assert len(output) == 1
    assert audit['rejected'][0]['reason'] == 'missing_cq_relevance'


def test_cross_domain_property_cannot_migrate_existing_export_id():
    before = fragment({'name': 'Reader', 'description': '', 'attributes': [attr('name')]},
                      {'name': 'Book', 'description': ''})
    patch = fragment({'name': 'Book', 'description': '', 'attributes': [attr('name')]})
    output, audit = coverage().apply_additions([before], patch, requirements('Book'))
    assert len(output) == 1
    merged, _, _ = fragments_to_intermediate(output)
    assert export_property_ids(merged) == {('data', 'Reader', 'name'): 'name'}
    assert any(r['reason'] == 'export_identity_migration' for r in audit['rejected'])


def test_new_reverse_candidate_cannot_break_existing_inverse_pair():
    patch = fragment({'name': 'Book', 'description': '', 'attributes': [attr('heldBy', 'Reader')]})
    output, audit = coverage().apply_additions([original()], patch, requirements('Book'))
    assert len(output) == 1
    assert any(r['reason'] == 'existing_semantics_changed' for r in audit['rejected'])


def test_duplicate_candidate_ranges_are_all_quarantined():
    patch = fragment({'name': 'Reader', 'description': '',
                      'attributes': [attr('age', 'integer'), attr('age', 'string')]})
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader'))
    assert len(output) == 1 and len(audit['rejected']) == 2


def test_empty_patch_valid_noop_without_weakening_base_schema():
    raw = json.dumps({'competency_question': 'No supported additions.', 'classes': [],
                      'unresolved': [{'element': 'Book', 'reason': 'Hierarchy is not expressible.'}]})
    patch, errors = coverage().parse_patch(raw)
    assert patch is not None and errors == []
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader'))
    assert len(output) == 1 and audit['no_op'] and audit['semantic_verified'] is False
    assert audit['unresolved'][0]['reason'] == 'Hierarchy is not expressible.'
    with pytest.raises(ValueError):
        TBoxFragment.model_validate_json(raw)


@pytest.mark.parametrize('raw', ['not json', '{broken}', '{"classes": []}',
                              '{"competency_question":"q","classes":[],"is_a":"Book"}'])
def test_malformed_or_unknown_patch_operations_rejected(raw):
    parsed, errors = coverage().parse_patch(raw)
    assert parsed is None and errors


@pytest.mark.parametrize('parser', ['patch', 'requirements'])
def test_duplicate_json_keys_are_rejected_instead_of_last_value_winning(parser):
    if parser == 'patch':
        parsed, errors = coverage().parse_patch(
            '{"competency_question":"q","classes":[{"name":"Unplanned","description":"x"}],"classes":[]}')
    else:
        raw = json.dumps(requirements('Reader')).replace('"cq_id": "CQ-1"',
            '"cq_id": "unknown", "cq_id": "CQ-1"')
        parsed, errors = coverage().parse_requirements(raw, CQS)
    assert parsed is None and errors


def test_property_does_not_smuggle_unknown_cq_alongside_valid_reference():
    patch = fragment({'name': 'Reader', 'description': '', 'attributes': [attr('age', 'integer',
        evidence_items=[{'source_cq_id': 'CQ-1'}, {'source_cq_id': 'Invented'}])]})
    output, audit = coverage().apply_additions([original()], patch, requirements('Reader'))
    assert len(output) == 1
    assert audit['rejected'][0]['reason'] == 'invalid_cq_reference'


class ReplayClient:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return next(self.replies), {'cache_hit': False, 'served_model': 'offline-test'}


def test_generation_records_plan_draft_and_empty_repair_without_retry(tmp_path):
    client = ReplayClient([json.dumps(requirements('Reader')), original().model_dump_json(),
                           '{"competency_question":"q","classes":[]}'])
    output = coverage().generate_coverage_fragments(client,
        [CQItem(cq_id='CQ-1', question=CQS[0]['value'])], split_segments('Readers borrow books.'),
        tmp_path, retries=1)
    assert len(client.prompts) == 3 and len(output) == 1
    assert 'Original reader definition' not in client.prompts[0]
    assert json.loads((tmp_path / 'patch_audit.json').read_text())['no_op']
    assert (tmp_path / 'requirements_ok.json').is_file()
    assert (tmp_path / 'coverage_tbox_ok.json').is_file()
    assert not (tmp_path / 'coverage_patch_response_2.txt').exists()


def test_failed_plan_exhausts_bound_without_silent_baseline(tmp_path):
    client = ReplayClient(['not json', 'not json'])
    with pytest.raises(GenerationFailed):
        coverage().generate_coverage_fragments(client,
            [CQItem(cq_id='CQ-1', question='Which readers?')], split_segments('Readers borrow books.'),
            tmp_path, retries=1)
    assert len(client.prompts) == 2
    assert not (tmp_path / 'coverage_tbox_ok.json').exists()


@pytest.mark.parametrize('strategy', ['per-cq', 'coverage', 'coverage-no-repair'])
def test_cli_routes_only_explicit_strategy(monkeypatch, strategy):
    seen = []
    monkeypatch.setattr(cli, 'run', lambda args: seen.append(args.tbox_strategy))
    cli.main(['input.txt', '--tbox-strategy', strategy])
    assert seen == [strategy]


def test_cli_default_preserves_per_cq(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, 'run', lambda args: seen.append(args.tbox_strategy))
    cli.main(['input.txt'])
    assert seen == ['per-cq']


@pytest.mark.parametrize('strategy,repair_calls', [('coverage', 1), ('coverage-no-repair', 0)])
def test_pipeline_runs_selected_coverage_strategy_and_persists_output(tmp_path, monkeypatch,
                                                                     strategy, repair_calls):
    source = tmp_path / 'input.txt'
    source.write_text('Readers borrow books and return them to a library.')
    args = SimpleNamespace(input=str(source), output=str(tmp_path / 'run'),
        offline_response='unused', max_input_chars=50000, no_cache=True,
        n_cqs=1, retries=0, grounding=None, template_id=None, template_name=None,
        tbox_strategy=strategy)
    replies = [json.dumps([{'cq_id': 'CQ-001', 'question': CQS[0]['value']}]),
               json.dumps(requirements('Reader')).replace('CQ-1', 'CQ-001'),
               original().model_dump_json()]
    if repair_calls:
        replies.append('{"competency_question":"q","classes":[]}')
    client = ReplayClient(replies)
    monkeypatch.setattr(pipeline, 'FakeLLM', lambda path: client)
    result = pipeline.run(args, progress=lambda *a: None)
    assert len(client.prompts) == 3 + repair_calls
    assert (result / 'ontology.ttl').is_file()
    assert (result / 'stage_tbox/coverage_fragments.json').is_file()
    assert (result / 'stage_tbox/patch_audit.json').exists() is bool(repair_calls)
    assert json.loads((result / 'status.json').read_text())['stages']['stage_tbox'] == 'success'


def test_pipeline_coverage_failure_marks_stage_failed_without_baseline(tmp_path, monkeypatch):
    source = tmp_path / 'input.txt'
    source.write_text('Readers borrow books and return them to a library.')
    args = SimpleNamespace(input=str(source), output=str(tmp_path / 'run'),
        offline_response='unused', max_input_chars=50000, no_cache=True,
        n_cqs=1, retries=0, grounding=None, template_id=None, template_name=None,
        tbox_strategy='coverage')
    client = ReplayClient([json.dumps([{'question': 'Which readers borrow books?'}]), 'not json'])
    monkeypatch.setattr(pipeline, 'FakeLLM', lambda path: client)
    with pytest.raises(GenerationFailed):
        pipeline.run(args, progress=lambda *a: None)
    state = json.loads((tmp_path / 'run/status.json').read_text())
    assert state['stages']['stage_tbox'] == 'failed'
    assert len(client.prompts) == 2
    assert not (tmp_path / 'run/ontology.ttl').exists()
