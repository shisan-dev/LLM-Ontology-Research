"""V2 uses typed requirements, conservative transactions, and budgeted feedback."""
import importlib.util
import json

import pytest

from cq2linkml.schema import AttributeDef, CQItem, TBoxFragment
from cq2linkml.merge import fragments_to_intermediate
from cq2linkml.property_identity import export_property_ids


def api():
    assert importlib.util.find_spec('cq2linkml.coverage_v2'), 'coverage_v2 is not implemented'
    from cq2linkml import coverage_v2
    return coverage_v2


CQS = [CQItem(cq_id='CQ-X', question='Which actors use resources and their values?', evidence_ids=['S1'])]
SOURCE = 'Actors use resources. Resources have values.'


def concept(name='Actor', **kw):
    return {'kind': 'concept', 'name': name, 'definition': name + ' definition',
            'representation': 'class', 'reason': 'Required to distinguish the subject.', **kw}


def plan(*items):
    return api().load_plan({'requirements': [{'cq_id': 'CQ-X', **item} for item in items]}, CQS)


def draft(*classes, **kw):
    return TBoxFragment(competency_question=CQS[0].question, classes=list(classes), **kw)


def base():
    return draft({'name': 'Actor', 'description': 'Retain definition', 'label_zh': '主体',
                  'attributes': [{'name': 'uses', 'range': 'Resource', 'description': 'Original',
                                  'evidence_items': [{'source_cq_id': 'CQ-X'}], 'multivalued': True}],
                  'constraints': [{'element': 'Actor.uses', 'constraint': 'at least one'}]},
                 {'name': 'Resource', 'description': 'Resource definition'})


class Client:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def complete(self, prompt, **kw):
        self.prompts.append((prompt, kw))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return (response if isinstance(response, str) else json.dumps(response)), {
            'usage': {'prompt_tokens': 20, 'completion_tokens': 30}, 'finish_reason': 'stop'}


def test_legacy_conversion_does_not_invent_relations_and_assigns_stable_ids():
    v = api()
    legacy = {'requirements': [{'cq_id': 'CQ-X', 'concepts': [
        {k: val for k, val in concept().items() if k != 'kind'}]}]}
    p = v.load_plan(legacy, CQS)
    assert [r.kind for r in p.requirements] == ['concept']
    assert p.requirements[0].requirement_id == 'CQ-X:concept:001'
    assert v.load_plan(legacy, CQS) == p
    assert p.requirements[0].subject == ''


def test_typed_requirements_keep_endpoints_paths_taxonomy_evidence_and_ignore_model_ids():
    p = plan(concept(requirement_id='LLM-unstable'),
             {'kind': 'object_property', 'subject': 'Actor', 'predicate': 'uses', 'object': 'Resource',
              'direction': 'forward', 'reason': 'CQ connection', 'evidence_ids': ['S1']},
             {'kind': 'data_property', 'subject': 'Resource', 'predicate': 'value', 'datatype': 'integer'},
             {'kind': 'path', 'path': [{'subject': 'Actor', 'predicate': 'uses', 'object': 'Resource'},
                                       {'subject': 'Resource', 'predicate': 'value', 'datatype': 'integer'}]},
             {'kind': 'subclass', 'child': 'Actor', 'parent': 'Agent', 'uncertainty': 'candidate'})
    assert len(p.requirements) == 5
    assert p.requirements[0].requirement_id == 'CQ-X:concept:001'
    assert p.requirements[1].evidence_ids == ['S1']
    assert p.requirements[3].path[1].datatype == 'integer'
    assert p.requirements[4].uncertainty == 'candidate'


def test_audit_structural_direction_kind_path_and_five_statuses():
    v = api()
    p = plan(concept(), concept('Missing'), concept('Literal', representation='literal_value'),
             concept('Individual', representation='instance'), concept('Maybe', representation='uncertain'),
             {'kind': 'object_property', 'subject': 'Resource', 'predicate': 'uses', 'object': 'Actor'},
             {'kind': 'object_property', 'subject': 'Resource', 'predicate': 'uses', 'object': 'Actor', 'direction': 'inverse'},
             {'kind': 'data_property', 'subject': 'Actor', 'predicate': 'uses', 'datatype': 'string'},
             {'kind': 'path', 'path': [{'subject': 'Actor', 'predicate': 'uses', 'object': 'Resource'}]})
    report = v.audit_requirements(p, [base()])
    assert [r.status for r in report.mappings] == [
        'covered', 'missing', 'alternative_representation', 'unsupported', 'uncertain',
        'missing', 'covered', 'missing', 'covered']
    assert report.mappings[5].issue == 'endpoint_direction_or_kind_mismatch'
    assert report.mappings[6].actual_ids == ['object:Actor.uses']
    assert not report.semantic_verified


def test_audit_model_cannot_override_missing_structure_as_covered():
    v = api()
    p = plan(concept('Missing'))
    rid = p.requirements[0].requirement_id
    report = v.audit_requirements(p, [base()], decisions=[{
        'requirement_id': rid, 'status': 'covered', 'reason': 'Trust model'}])
    assert report.mappings[0].status == 'missing'
    alternative = v.audit_requirements(p, [base()], decisions=[{
        'requirement_id': rid, 'status': 'alternative_representation', 'reason': 'A literal may suffice'}])
    assert alternative.mappings[0].status == 'alternative_representation'
    assert alternative.mappings[0].review_required


def test_reopen_admission_is_cq_bound_nonduplicate_and_immutable():
    v = api()
    p = plan(concept('Missing'))
    proposals = [{'cq_id': 'CQ-X', **concept('Resource'), 'necessity': 'CQ object role',
                  'distinct_from_existing': 'Separate object role'},
                 {'cq_id': 'NOT-ALLOWED', **concept('Foreign'), 'necessity': 'x', 'distinct_from_existing': 'x'},
                 {'cq_id': 'CQ-X', **concept('Missing'), 'necessity': 'x', 'distinct_from_existing': 'x'},
                 {'cq_id': 'CQ-X', **concept('Invented'), 'necessity': 'x', 'distinct_from_existing': 'x',
                  'evidence_quote': 'not in input'}]
    new, log = v.adopt_candidates(p, proposals, CQS, SOURCE, ['CQ-X'])
    assert p.version == 1 and len(p.requirements) == 1
    assert new.version == 2 and len(new.requirements) == 2
    assert new.requirements[-1].requirement_id == 'CQ-X:concept:002'
    assert len(log['accepted']) == 1 and len(log['rejected']) == 3
    assert new.parent_version == 1


def test_patch_transaction_preserves_all_old_fields_and_export_ids():
    v = api()
    original = base()
    p = plan(concept(), concept('Resource'), concept('Agent'),
             {'kind': 'data_property', 'subject': 'Resource', 'predicate': 'value', 'datatype': 'integer'},
             {'kind': 'subclass', 'child': 'Actor', 'parent': 'Agent'})
    ops = [{'op': 'add_class', 'requirement_id': p.requirements[2].requirement_id,
            'class_def': {'name': 'Agent', 'description': 'A justified general role'}},
           {'op': 'add_property', 'requirement_id': p.requirements[3].requirement_id, 'domain': 'Resource',
            'property': {'name': 'value', 'range': 'integer', 'description': 'CQ value',
                         'evidence_items': [{'source_cq_id': 'CQ-X'}]}},
           {'op': 'add_subclass', 'requirement_id': p.requirements[4].requirement_id,
            'subclass': {'child': 'Actor', 'parent': 'Agent', 'source_cq_ids': ['CQ-X']}}]
    result, log = v.apply_patch([original], {'operations': ops}, p)
    assert log['applied'] and not log['no_op']
    assert result[0] == original
    im = fragments_to_intermediate(result)[0]
    assert im.subclasses[0].parent == 'Agent'
    old_ids = export_property_ids(fragments_to_intermediate([original])[0])
    assert all(export_property_ids(im)[k] == val for k, val in old_ids.items())


@pytest.mark.parametrize('bad', [
    {'op': 'add_property', 'domain': 'Actor', 'property': {'name': 'uses', 'range': 'Actor', 'description': 'rewrite'}},
    {'op': 'add_property', 'domain': 'Resource', 'property': {'name': 'uses', 'range': 'Actor', 'description': 'collision'}},
    {'op': 'add_subclass', 'subclass': {'child': 'Actor', 'parent': 'Actor'}},
    {'op': 'add_subclass', 'subclass': {'child': 'Actor', 'parent': 'Absent'}},
])
def test_patch_rejection_rolls_back_entire_transaction(bad):
    v = api()
    p = plan(concept('Agent'), {'kind': 'object_property', 'subject': 'Resource', 'predicate': 'uses', 'object': 'Actor'},
             {'kind': 'subclass', 'child': 'Actor', 'parent': 'Actor'})
    # Invalid identity/taxonomy must reject even when a valid class precedes it.
    bad = {**bad, 'requirement_id': p.requirements[-1].requirement_id}
    result, log = v.apply_patch([base()], {'operations': [
        {'op': 'add_class', 'requirement_id': p.requirements[0].requirement_id,
         'class_def': {'name': 'Agent', 'description': 'General role'}}, bad]}, p)
    assert result == [base()]
    assert not log['applied'] and log['rejected']


def test_destructive_operations_are_migration_proposals_not_edits():
    v = api()
    result, log = v.apply_patch([base()], {'operations': [
        {'op': 'remove_class', 'target': 'Actor', 'reason': 'proposal only'}]}, plan(concept()))
    assert result == [base()] and log['no_op']
    assert log['migration_proposals'][0]['op'] == 'remove_class'


def test_taxonomy_off_forbids_initial_and_patch_edges_and_audits_unsupported(tmp_path):
    v = api()
    p = plan({'kind': 'subclass', 'child': 'Actor', 'parent': 'Resource'})
    assert v.audit_requirements(p, [base()], taxonomy=False).mappings[0].status == 'unsupported'
    result, log = v.apply_patch([base()], {'operations': [{'op': 'add_subclass',
        'requirement_id': p.requirements[0].requirement_id,
        'subclass': {'child': 'Actor', 'parent': 'Resource'}}]}, p, taxonomy=False)
    assert result == [base()] and log['rejected']
    f = base().model_dump()
    f['subclasses'] = [{'child': 'Actor', 'parent': 'Resource'}]
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept()}]}, {'fragments': [f]}, {'fragments': [base().model_dump()]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config(taxonomy=False))
    assert not result.fragments[0].subclasses
    assert len(client.prompts) == 3


def test_budget_accounts_unknown_usage_and_refuses_attempt_before_call():
    from importlib import import_module
    v = api()
    Budget = import_module('cq2linkml.coverage_v2.budget').Budget
    b = Budget(v.CoverageV2Config(max_attempts=1, total_token_budget=100))
    reservation = b.reserve('é', 50)
    assert reservation == 52
    b.charge(reservation, {})
    assert b.summary()['tokens_charged'] == 52
    assert b.summary()['unknown_usage_attempts'] == 1
    with pytest.raises(ValueError, match='attempt_budget'):
        b.reserve('', 1)


def test_satisfied_controller_stops_without_forced_calls_and_persists(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept()}]}, {'fragments': [base().model_dump()]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'success' and result.stop_reason == 'covered'
    assert result.usage['attempts'] == 2
    assert len(client.prompts) == 2
    assert all(kw['max_tokens'] == 12288 for _, kw in client.prompts)
    assert (tmp_path / 'requirements_v1.json').exists()
    assert (tmp_path / 'last_valid_fragments.json').exists()
    assert json.loads((tmp_path / 'result.json').read_text())['state'] == 'success'


def test_failed_repair_keeps_raw_and_last_valid_partial(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]}, {'fragments': [base().model_dump()]},
                    'invalid JSON', 'invalid JSON')
    config = v.CoverageV2Config(decision_audit=False, candidate_reopen=False)
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, config)
    assert result.state == 'partial' and result.stop_reason == 'stage_failed'
    assert result.fragments == [base()]
    assert len(list(tmp_path.glob('calls/*.raw.txt'))) == 4
    assert (tmp_path / 'last_valid_fragments.json').exists()


@pytest.mark.parametrize('flag', ['relation_requirements', 'decision_audit', 'candidate_reopen', 'targeted_repair'])
def test_switches_control_calls_or_adoption(tmp_path, flag):
    v = api()
    config = v.CoverageV2Config(**{flag: False})
    assert getattr(config, flag) is False
    if flag == 'relation_requirements':
        client = Client({'requirements': [{'cq_id': 'CQ-X', **concept()}, {
            'cq_id': 'CQ-X', 'kind': 'object_property', 'subject': 'Actor', 'predicate': 'absent', 'object': 'Resource'}]},
            {'fragments': [base().model_dump()]})
        result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, config)
        assert [r.kind for r in result.plan.requirements] == ['concept']
        assert len(client.prompts) == 2
    elif flag == 'targeted_repair':
        client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]}, {'fragments': [base().model_dump()]},
                        {'decisions': []}, {'candidates': []})
        result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, config)
        assert result.fragments == [base()] and result.stop_reason == 'repair_disabled'
        assert not any('STAGE: patch' in p for p, _ in client.prompts)
    else:
        responses = [{'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]}, {'fragments': [base().model_dump()]}]
        if flag != 'decision_audit':
            responses.append({'decisions': []})
        if flag != 'candidate_reopen':
            responses.append({'candidates': []})
        responses.append({'operations': []})
        client = Client(*responses)
        result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, config)
        assert result.stop_reason == 'no_op'
        stage = 'audit' if flag == 'decision_audit' else 'reopen'
        assert not any(f'STAGE: {stage}\n' in p for p, _ in client.prompts)


def test_budget_or_draft_failure_is_not_success(tmp_path):
    v = api()
    client = Client()
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config(total_token_budget=10))
    assert result.state == 'failed' and result.stop_reason == 'token_budget'
    assert not client.prompts


def test_config_caps_rounds_and_prepared_ablations():
    v = api()
    with pytest.raises(ValueError):
        v.CoverageV2Config(repair_rounds=3)
    configs = v.ablation_configs()
    assert len(configs) == 6
    assert configs['full'].taxonomy
    assert not configs['without_taxonomy'].taxonomy


def test_cli_explicit_opt_in_and_budget_flags_preserve_default(monkeypatch):
    from cq2linkml import cli
    captured = []
    monkeypatch.setattr(cli, 'run', captured.append)
    cli.main(['input.txt'])
    assert captured[-1].tbox_strategy == 'per-cq'
    cli.main(['input.txt', '--tbox-strategy', 'coverage-v2-full', '--coverage-v2-no-taxonomy',
              '--coverage-v2-no-decision-audit', '--coverage-v2-repair-rounds', '1',
              '--coverage-v2-max-attempts', '8', '--coverage-v2-token-budget', '100000'])
    args = captured[-1]
    assert args.coverage_v2_taxonomy is False and args.coverage_v2_decision_audit is False
    assert args.coverage_v2_repair_rounds == 1 and args.coverage_v2_max_attempts == 8
    assert args.coverage_v2_token_budget == 100000


def test_empty_plan_skips_generation(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', 'concepts': []}]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'success' and result.stop_reason == 'no_requirements'
    assert len(client.prompts) == 1


def test_initial_generation_decisions_are_persisted_but_not_oracle(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]},
                    {'fragments': [base().model_dump()], 'decisions': [
                        {'requirement_id': 'CQ-X:concept:001', 'status': 'covered', 'reason': 'Trust generator'}]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config(repair_rounds=0))
    assert result.state == 'partial' and result.audit.mappings[0].status == 'missing'
    assert json.loads((tmp_path / 'generation_decisions.json').read_text())[0]['status'] == 'covered'


def test_path_cannot_continue_after_terminal_data_value():
    v = api()
    f = base().model_copy(deep=True)
    f.classes[1].attributes.append(AttributeDef(name='value', range='string'))
    # Construct through validation so real nested schema objects are present.
    f = TBoxFragment.model_validate(f.model_dump())
    p = plan({'kind': 'path', 'path': [
        {'subject': 'Resource', 'predicate': 'value', 'datatype': 'string'},
        {'subject': 'Actor', 'predicate': 'uses', 'object': 'Resource'}]})
    assert v.audit_requirements(p, [f]).mappings[0].status == 'missing'


def test_reopen_distinction_does_not_admit_duplicate_name_with_new_definition():
    v = api()
    p = plan(concept())
    new, log = v.adopt_candidates(p, [{**concept(definition='A rephrased duplicate'), 'cq_id': 'CQ-X',
                                     'necessity': 'same', 'distinct_from_existing': 'same'}], CQS, SOURCE, ['CQ-X'])
    assert new == p and log['rejected']


def test_invalid_initial_draft_persists_raw_and_no_valid_snapshot(tmp_path):
    v = api()
    bad = base().model_dump()
    bad['subclasses'] = [{'child': 'Actor', 'parent': 'Actor'}]
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept()}]}, {'fragments': [bad]}, {'fragments': [bad]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'failed' and result.fragments == []
    assert len(list(tmp_path.glob('calls/*.raw.txt'))) == 3
    assert not (tmp_path / 'last_valid_fragments.json').exists()


def test_every_retry_counts_and_attempt_cap_returns_last_valid_draft(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]}, {'fragments': [base().model_dump()]}, 'bad')
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path,
                             v.CoverageV2Config(max_attempts=3, decision_audit=False, candidate_reopen=False))
    assert result.state == 'partial' and result.stop_reason == 'attempt_budget'
    assert result.usage['attempts'] == 3 and len(client.prompts) == 3


def test_two_repair_rounds_can_adopt_and_close_new_requirements(tmp_path):
    v = api()
    p = {'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}, {'cq_id': 'CQ-X', **concept('Other')}]}
    client = Client(p, {'fragments': [base().model_dump()]}, {'decisions': []},
                    {'candidates': [{**concept('Agent'), 'cq_id': 'CQ-X', 'necessity': 'CQ role distinction',
                                     'distinct_from_existing': 'Separate general role'}]},
                    {'operations': [{'op': 'add_class', 'requirement_id': 'CQ-X:concept:003',
                                     'class_def': {'name': 'Agent', 'description': 'General role'}},
                                    {'op': 'add_class', 'requirement_id': 'CQ-X:concept:001',
                                     'class_def': {'name': 'Missing', 'description': 'Distinguished role'}}]},
                    {'decisions': []}, {'decisions': []}, {'candidates': []},
                    {'operations': [{'op': 'add_class', 'requirement_id': 'CQ-X:concept:002',
                                     'class_def': {'name': 'Other', 'description': 'Distinguished input role'}}]})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'success' and result.stop_reason == 'covered'
    assert result.plan.version == 2
    assert result.usage['attempts'] == 9
    assert (tmp_path / 'requirements_v1.json').exists() and (tmp_path / 'requirements_v2.json').exists()
    assert len(result.fragments) == 3


def test_same_name_new_domain_migration_rejection_has_specific_reason():
    v = api()
    p = plan({'kind': 'object_property', 'subject': 'Resource', 'predicate': 'uses', 'object': 'Actor'})
    _, log = v.apply_patch([base()], {'operations': [{'op': 'add_property',
        'requirement_id': p.requirements[0].requirement_id, 'domain': 'Resource',
        'property': {'name': 'uses', 'range': 'Actor', 'description': 'CQ connection',
                     'evidence_items': [{'source_cq_id': 'CQ-X'}]}}]}, p)
    assert 'export_identity_migration' in log['rejected'][0]['reason']


def test_existing_class_rewrite_is_rejected():
    v = api()
    f = draft({'name': 'Actor', 'description': 'A', 'attributes': [
        {'name': 'value', 'range': 'string', 'description': 'Original'}]})
    before = f.model_dump()
    result, log = v.apply_patch([f], {'operations': [{'op': 'add_class', 'requirement_id': 'CQ-X:concept:001',
                                                   'class_def': {'name': 'Actor', 'description': 'rewrite'}}]}, plan(concept()))
    assert result[0].model_dump() == before and log['rejected']


@pytest.mark.parametrize('result_state', ['partial', 'failed'])
def test_pipeline_v2_delegates_and_preserves_stage_state(tmp_path, monkeypatch, result_state):
    from types import SimpleNamespace
    from cq2linkml import pipeline
    v = api()
    source = tmp_path / 'input.txt'
    source.write_text(SOURCE)
    args = SimpleNamespace(input=str(source), output=str(tmp_path / 'run'), offline_response='unused',
        max_input_chars=50000, no_cache=True, n_cqs=1, retries=0, grounding=None,
        template_id=None, template_name=None, tbox_strategy='coverage-v2-full', coverage_v2_taxonomy=False)
    monkeypatch.setattr(pipeline, 'FakeLLM', lambda path: object())
    monkeypatch.setattr(pipeline, 'generate_cqs', lambda *a, **kw: CQS)
    received = []
    def run_v2(client, cqs, source_text, out_dir, config):
        received.append((source_text, config))
        return v.CoverageV2Result(state=result_state, stop_reason='stage_failed',
                                  fragments=[base()] if result_state == 'partial' else [], errors=['test repair failure'])
    monkeypatch.setattr(pipeline, 'run_coverage_v2', run_v2, raising=False)
    if result_state == 'failed':
        with pytest.raises(Exception, match='stage_failed'):
            pipeline.run(args, progress=lambda *a: None)
    else:
        pipeline.run(args, progress=lambda *a: None)
    state = json.loads((tmp_path / 'run/status.json').read_text())
    assert state['stages']['stage_tbox'] == result_state
    assert len(received) == 1 and received[0][1].taxonomy is False


def test_repeated_gaps_stop_after_ineffective_but_valid_addition(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}]}, {'fragments': [base().model_dump()]},
                    {'decisions': []}, {'candidates': [{**concept('Agent'), 'cq_id': 'CQ-X',
                        'necessity': 'Separate role', 'distinct_from_existing': 'Distinct role'}]},
                    {'operations': [{'op': 'add_class', 'requirement_id': 'CQ-X:concept:002',
                                     'class_def': {'name': 'Agent', 'description': 'General role'}}]}, {'decisions': []})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'partial' and result.stop_reason == 'repeated_gaps'
    assert len(client.prompts) == 6


def test_cyclic_patch_rolls_back_and_preserves_explicit_failure_findings():
    v = api()
    f = base().model_copy(deep=True)
    from cq2linkml.schema import SubclassDef
    f.subclasses.append(SubclassDef(child='Actor', parent='Resource'))
    p = plan({'kind': 'subclass', 'child': 'Resource', 'parent': 'Actor'})
    result, log = v.apply_patch([f], {'operations': [{'op': 'add_subclass',
        'requirement_id': p.requirements[0].requirement_id, 'subclass': {'child': 'Resource', 'parent': 'Actor'}}]}, p)
    assert result == [f] and not log['applied']
    assert any(i['code'] == 'taxonomy_cycle' for i in log['taxonomy_findings'])


def test_review_failure_preserves_successfully_patched_last_valid_snapshot(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}, {'cq_id': 'CQ-X', **concept('Agent')}]},
                    {'fragments': [base().model_dump()]}, {'decisions': []}, {'candidates': []},
                    {'operations': [{'op': 'add_class', 'requirement_id': 'CQ-X:concept:002',
                                     'class_def': {'name': 'Agent', 'description': 'General role'}}]}, 'bad', 'bad')
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'partial' and result.stop_reason == 'stage_failed'
    assert len(result.fragments) == 2
    saved = json.loads((tmp_path / 'last_valid_fragments.json').read_text())
    assert saved[-1]['classes'][0]['name'] == 'Agent'


def test_unknown_usage_is_charged_and_retries_cannot_bypass_token_limit(tmp_path):
    v = api()
    class NoUsage(Client):
        def complete(self, prompt, **kw):
            raw, meta = super().complete(prompt, **kw)
            return raw, {}
    client = NoUsage('invalid', 'invalid')
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path,
                             v.CoverageV2Config(total_token_budget=22000))
    assert result.state == 'failed' and result.stop_reason == 'token_budget'
    assert result.usage['unknown_usage_attempts'] == 1
    assert result.usage['tokens_charged'] > 12288
    assert len(client.prompts) == 1


@pytest.mark.parametrize('item', [
    {'kind': 'data_property', 'subject': 'Actor', 'predicate': 'uses', 'datatype': 'Resource'},
    {'kind': 'object_property', 'subject': 'Actor', 'predicate': 'uses', 'object': 'string'},
    {'kind': 'path', 'path': [{'subject': 'Actor', 'predicate': 'uses', 'datatype': 'Resource'}]},
])
def test_requirement_kind_cannot_mislabel_object_ranges_as_datatypes(item):
    with pytest.raises(ValueError):
        plan(item)


def test_actual_usage_overrun_cannot_return_success(tmp_path):
    v = api()
    class Overrun(Client):
        def complete(self, prompt, **kw):
            raw, meta = super().complete(prompt, **kw)
            return raw, {'usage': {'total_tokens': 200001 if len(self.prompts) == 2 else 50}}
    result = v.run_coverage_v2(Overrun({'requirements': [{'cq_id': 'CQ-X', **concept()}]}, {'fragments': [base().model_dump()]}),
                               CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.state == 'failed' and result.stop_reason == 'token_budget'
    assert result.usage['over_budget']


def test_model_alternative_proposals_remain_after_candidate_reopening(tmp_path):
    v = api()
    client = Client({'requirements': [{'cq_id': 'CQ-X', **concept('Missing')}, {'cq_id': 'CQ-X', **concept('Other')}]},
                    {'fragments': [base().model_dump()]}, {'decisions': [{'requirement_id': 'CQ-X:concept:001',
                        'status': 'alternative_representation', 'reason': 'Potential scalar interpretation'}]},
                    {'candidates': []}, {'operations': []})
    result = v.run_coverage_v2(client, CQS, SOURCE, tmp_path, v.CoverageV2Config())
    assert result.audit.mappings[0].status == 'alternative_representation'
    assert result.audit.mappings[0].review_required and result.state == 'partial'
