"""Persistent Studio history and reversible deletion; all data lives in tmp_path."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from cq2linkml import webapp


@pytest.fixture
def studio(tmp_path, monkeypatch):
    root = tmp_path / 'results'
    root.mkdir()
    monkeypatch.setattr(webapp, 'RESULTS', root)
    monkeypatch.setattr(webapp, '_runs', {})
    directory = root / '20261017-010000-abc123456789-cq2linkml-web'
    directory.mkdir()
    (directory / 'input.txt').write_text('二叉树 T9 包含节点 N11 和 N22。', encoding='utf-8')
    (directory / 'status.json').write_text(json.dumps({'stages': {'stage_extract': 'success'}}))
    (directory / 'stage_extract').mkdir()
    (directory / 'stage_extract/extraction_result.json').write_text(json.dumps({'entities': [{'entity_id': 'N11', 'class_name': 'Node'}], 'relations': []}))
    with TestClient(webapp.app) as client:
        yield client, directory


def test_history_opens_after_memory_is_lost(studio):
    client, directory = studio
    row = client.get('/api/history').json()['runs'][0]
    assert row['title'].startswith('二叉树 T9')
    response = client.get('/api/result/abc123456789')
    assert response.status_code == 200
    result = response.json()
    assert result['input_text'].startswith('二叉树 T9')
    assert result['extraction']['entities'][0]['entity_id'] == 'N11'


def test_delete_history_is_reversible_and_remains_deleted(studio):
    client, directory = studio
    response = client.delete('/api/history/' + directory.name)
    assert response.status_code == 200
    assert not directory.exists()
    archived = list((directory.parent / '.trash').iterdir())
    assert len(archived) == 1 and (archived[0] / 'input.txt').exists()
    assert client.get('/api/history').json()['runs'] == []
    assert client.get('/api/result/abc123456789').status_code == 404


def test_cannot_delete_a_running_task(studio):
    client, directory = studio
    webapp._runs['abc123456789'] = {'state': 'running', 'output_dir': str(directory)}
    assert client.delete('/api/history/' + directory.name).status_code == 409
    assert directory.exists()


def test_delete_rejects_foreign_origin_and_non_run_directory(studio):
    client, directory = studio
    assert client.delete('/api/history/' + directory.name, headers={'Origin': 'https://example.invalid'}).status_code == 403
    assert directory.exists()
    foreign = directory.parent / 'unrelated'
    foreign.mkdir()
    assert client.delete('/api/history/unrelated').status_code in (400, 404)
    assert foreign.exists()


def test_fonts_and_runtime_config_expose_no_credentials(studio, monkeypatch):
    client, _ = studio
    monkeypatch.setattr(webapp, '_read_prefs', lambda: {'provider': 'deepseek', 'model': 'unit-model', 'api_key': 'sentinel-private'})
    response = client.get('/api/ui-config')
    assert response.status_code == 200
    assert response.json()['model'] == 'unit-model'
    assert 'sentinel' not in response.text
    css = client.get('/studio-fonts.css')
    assert css.status_code == 200
    assert 'font' in css.headers['content-type'] or 'css' in css.headers['content-type']


def test_live_worker_leaves_output_creation_to_pipeline(tmp_path, monkeypatch):
    """Offline fixtures allow existing output dirs; live CLI deliberately does not."""
    import time
    monkeypatch.setattr(webapp, 'RESULTS', tmp_path / 'results')
    monkeypatch.setattr(webapp, '_runs', {})

    def pipeline(args, progress):
        output = Path(args.output)
        assert not output.exists(), 'Web worker must not precreate live CLI output'
        output.mkdir(parents=True)
        (output / 'input.txt').write_text(Path(args.input).read_text())
        (output / 'status.json').write_text(json.dumps({'stages': {'stage_extract': 'success'}}))
        progress('[6/7] 抽取实例')

    monkeypatch.setattr(webapp, 'cli_run', pipeline)
    with TestClient(webapp.app) as client:
        run_id = client.post('/api/run', json={'text': '进程 P1 处于运行态。', 'smoke': False}).json()['run_id']
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = client.get('/api/status/' + run_id).json()
            if status['state'] != 'running':
                break
            time.sleep(.01)
        assert status['state'] == 'done', status
        result = client.get('/api/result/' + run_id).json()
        assert result['input_text'] == '进程 P1 处于运行态。'


def test_request_key_never_replaces_process_environment(tmp_path, monkeypatch):
    import os
    import time
    monkeypatch.setattr(webapp, 'RESULTS', tmp_path / 'results')
    monkeypatch.setattr(webapp, '_runs', {})
    monkeypatch.setenv('ONTOGPT_API_KEY', 'existing-environment-key')
    observed = []

    def pipeline(args, progress):
        observed.append((getattr(args, 'api_key', None), os.environ['ONTOGPT_API_KEY']))
        output = Path(args.output)
        output.mkdir(parents=True)
        (output / 'input.txt').write_text(Path(args.input).read_text())

    monkeypatch.setattr(webapp, 'cli_run', pipeline)
    with TestClient(webapp.app) as client:
        run_id = client.post('/api/run', json={'text': '进程当前正在运行。', 'api_key': 'request-only-key'}).json()['run_id']
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and client.get('/api/status/' + run_id).json()['state'] == 'running':
            time.sleep(.01)
        assert observed == [('request-only-key', 'existing-environment-key')]
        assert os.environ['ONTOGPT_API_KEY'] == 'existing-environment-key'
        for path in (tmp_path / 'results').rglob('*'):
            if path.is_file():
                assert 'request-only-key' not in path.read_text()


def test_recent_history_uses_activity_time_not_directory_name(studio):
    import os
    client, directory = studio
    os.utime(directory, (1000, 1000))
    newer = directory.parent / '20000101-000000-newer-cq2linkml-web'
    newer.mkdir()
    (newer / 'status.json').write_text(json.dumps({'stages': {'stage_extract': 'success'}}))
    (newer / 'input.txt').write_text('最近更新的任务。', encoding='utf-8')
    os.utime(newer, (2000, 2000))
    assert client.get('/api/history').json()['runs'][0]['dir'] == newer.name
