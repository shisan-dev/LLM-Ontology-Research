"""Execution state describes actual attempts, independently of semantic quality."""
import json
from types import SimpleNamespace

import pytest

from cq2linkml import pipeline
from cq2linkml.config import get_paths
from cq2linkml.offline import FakeLLM
from cq2linkml.schema import ExtractionResult, ExtractedInstance, ExtractedAttribute


def arguments(tmp_path, offline=False):
    library = get_paths().library_data
    return SimpleNamespace(input=str(library / 'input.txt'), output=str(tmp_path / 'run'),
        offline_response=str(library / 'fake-responses') if offline else None,
        max_input_chars=50000, provider='deepseek', model='unit-test',
        api_key='test-sentinel-not-a-real-key', no_cache=True, n_cqs=7, retries=0,
        grounding=None, template_id=None, template_name=None)


def read(path, filename):
    return json.loads((path / filename).read_text())


def test_offline_report_does_not_claim_extraction_executed(tmp_path):
    path = pipeline.run(arguments(tmp_path, offline=True), progress=lambda *a: None)
    layer = read(path, 'validation_report.json')['layer_5_extraction']
    assert layer['executed'] is False
    assert layer['state'] == 'skipped'
    assert layer['backend'] is None
    assert '离线' in layer['reason']
    assert read(path, 'status.json')['stages']['stage_instances'] == 'skipped'
    assert 'direct_llm）：已跳过' in (path / 'report.md').read_text()


@pytest.mark.parametrize('case,extract_state,instance_state', [
    ('success', 'success', 'success'), ('empty', 'success', 'success'),
    ('failed', 'failed', 'skipped'), ('bad_quote', 'success', 'partial')])
def test_reports_agree_with_actual_extraction_attempt(tmp_path, monkeypatch, case, extract_state, instance_state):
    library = get_paths().library_data
    monkeypatch.setattr(pipeline, 'LLMClient', lambda *a, **kw: FakeLLM(library / 'fake-responses'))
    observed = []

    def extract(client, text, im, out_dir, retries):
        observed.append((read(out_dir.parent, 'status.json')['stages']['stage_extract'],
                         read(out_dir.parent, 'validation_report.json')['layer_5_extraction']))
        if case == 'failed':
            raise RuntimeError('测试抽取失败')
        entities = [] if case == 'empty' else [ExtractedInstance(entity_id='R1', class_name='Reader',
            attributes=[ExtractedAttribute(attr_name='name', value='读者',
                evidence_quote='这段引文不在输入中' if case == 'bad_quote' else text[:20])])]
        return ExtractionResult(entities=entities, relations=[])

    monkeypatch.setattr(pipeline, 'extract_instances_direct_llm', extract)
    path = pipeline.run(arguments(tmp_path), progress=lambda *a: None)
    stages = read(path, 'status.json')['stages']
    layer = read(path, 'validation_report.json')['layer_5_extraction']
    assert stages['stage_extract'] == layer['state'] == extract_state
    assert stages['stage_instances'] == instance_state
    assert layer['executed'] is True and layer['backend'] == 'direct_llm'
    assert observed[0][0] == observed[0][1]['state'] == 'running'
    assert observed[0][1]['executed'] is True
    report = (path / 'report.md').read_text()
    assert ('direct_llm）：' + ('失败' if case == 'failed' else '已完成')) in report
    assert 'OntoGPT/SPIRES：未执行' in report
    assert 'test-sentinel' not in report
    if case == 'failed':
        assert (path / 'ontology.ttl').is_file()
        assert not (path / 'stage_instances/instances.json').exists()
