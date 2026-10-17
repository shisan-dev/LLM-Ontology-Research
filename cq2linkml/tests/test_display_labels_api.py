import json
from pathlib import Path

from fastapi.testclient import TestClient
from cq2linkml import webapp, studio_service


def test_saved_history_can_be_localized_without_rewriting_original_files(tmp_path, monkeypatch):
    root = tmp_path / 'results'; folder = root / '20261017-test12345678-cq2linkml-web'
    (folder / 'stage_merge').mkdir(parents=True)
    original = {'classes': [{'id': 'Book', 'label': 'Book', 'definition': 'A publication.'}], 'object_properties': [], 'data_properties': []}
    model_file = folder / 'stage_merge/intermediate_model.json'; model_file.write_text(json.dumps(original))
    (folder / 'input.txt').write_text('图书是供阅读的出版物。')
    (folder / 'status.json').write_text('{"stages":{"stage_merge":"success"}}')
    (folder / 'studio.json').write_text('{"run_id":"test12345678"}')
    monkeypatch.setattr(webapp, 'RESULTS', root); monkeypatch.setattr(webapp, '_runs', {})
    class Translator:
        calls = 0
        def complete(self, *args, **kwargs):
            self.calls += 1
            return json.dumps({'terms': [{'key': '["class","","Book"]', 'zh': '图书', 'definition_zh': '供阅读的出版物。'}]}), {}
    translator = Translator()
    monkeypatch.setattr(studio_service, 'translation_client', lambda *args: translator)
    with TestClient(webapp.app) as client:
        result = client.get('/api/result/test12345678').json()
        assert result['display_labels']['missing_count'] == 1 and translator.calls == 0
        assert client.post('/api/localize/test12345678', json={}).status_code == 200
        assert translator.calls == 1
        repeated = client.post('/api/localize/test12345678', json={})
        assert repeated.status_code == 200 and translator.calls == 1
        stored = client.get('/api/result/test12345678').json()
        assert stored['display_labels']['missing_count'] == 0
        assert stored['display_labels']['terms']['["class","","Book"]']['zh'] == '图书'
        assert stored['intermediate_model'] == original
        assert json.loads(model_file.read_text()) == original


def test_localization_rejects_foreign_origin(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, 'RESULTS', tmp_path)
    with TestClient(webapp.app) as client:
        response = client.post('/api/localize/nonexistent', json={}, headers={'Origin': 'https://foreign.invalid'})
        assert response.status_code == 403
