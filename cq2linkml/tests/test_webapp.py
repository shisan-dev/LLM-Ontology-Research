"""Exercise browser API against the real offline pipeline, without model calls."""
import time
import os
import re

from fastapi.testclient import TestClient
from cq2linkml import webapp


def test_home_opens_the_integrated_studio_instead_of_a_second_ui():
    with TestClient(webapp.app) as client:
        response = client.get('/', follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/studio#new'
        studio = client.get('/studio')
        assert studio.status_code == 200
        assert '/static/studio/app.js' in studio.text
        assert client.get('/static/studio/app.js').status_code == 200


def test_studio_revalidates_html_and_versions_each_asset(tmp_path, monkeypatch):
    (tmp_path / 'index.html').write_text('<script src="/static/studio/graph.js"></script><link href="/static/studio/style.css">')
    (tmp_path / 'graph.js').write_text('old graph')
    (tmp_path / 'style.css').write_text('old styles')
    monkeypatch.setattr(webapp, 'STATIC_STUDIO', tmp_path)
    with TestClient(webapp.app) as client:
        first = client.get('/studio')
        assert 'no-cache' in first.headers.get('cache-control', '')
        old_graph = re.search(r'/static/studio/graph.js\?v=[a-f0-9]+', first.text).group()
        old_css = re.search(r'/static/studio/style.css\?v=[a-f0-9]+', first.text).group()
        (tmp_path / 'graph.js').write_text('new localized graph')
        second = client.get('/studio')
        assert old_graph not in second.text
        assert old_css in second.text


def test_offline_web_pipeline_returns_current_artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, 'RESULTS', tmp_path / 'results')
    monkeypatch.setenv('ONTOGPT_API_KEY', 'test-sentinel-not-a-real-key')
    with TestClient(webapp.app) as client:
        text = client.get('/api/example').text
        assert '读者' in text and 'L003' in text
        r = client.post('/api/run', json={'text': text, 'smoke': True, 'n_cqs': 7})
        assert r.status_code == 200
        run_id = r.json()['run_id']
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = client.get('/api/status/' + run_id).json()
            if status['state'] != 'running':
                break
            time.sleep(.02)
        assert status['state'] == 'done', status
        result = client.get('/api/result/' + run_id).json()
        assert len(result['cqs']) == 7
        assert set(result['validation']['layer_4_cq_coverage']) == {q['cq_id'] for q in result['cqs']}
        assert all('question' in item for item in result['validation']['layer_4_cq_coverage'].values())
        assert 'A+B 图书馆小样本' not in result['report']
        assert result['summary']['classes'] == 3
        assert result['validation']['unresolved']
        assert 'inverseOf' in result['ontology']
        assert 'test-sentinel' not in str(result)
        assert os.environ['ONTOGPT_API_KEY'] == 'test-sentinel-not-a-real-key'
        history = client.get('/api/history').json()['runs']
        assert history[0]['classes'] == 3 and history[0]['status'] == 'partial'


def test_smoke_does_not_pretend_to_process_arbitrary_text():
    with TestClient(webapp.app) as client:
        response = client.post('/api/run', json={'text': '这是用户自己的新文本。', 'smoke': True})
        assert response.status_code == 400
