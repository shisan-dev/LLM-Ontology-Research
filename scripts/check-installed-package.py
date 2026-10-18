"""Exercise wheel resources and offline pipeline outside the source checkout."""
import json
import os
from pathlib import Path
import tempfile
import time


def main():
    # Imports intentionally happen after chdir, in an isolated installed Python.
    with tempfile.TemporaryDirectory(prefix='studio-wheel-') as directory:
        os.chdir(directory)
        from cq2linkml.config import get_paths
        from cq2linkml.webapp import app
        from fastapi.testclient import TestClient

        paths = get_paths()
        assert paths.results == Path(directory).resolve() / 'api-results'
        assert paths.library_data.joinpath('input.txt').is_file()
        with TestClient(app) as client:
            assert client.get('/studio').status_code == 200
            for resource in ['app.js', 'api.js', 'preferences.js', 'language.js', 'graph.js', 'style.css']:
                assert client.get('/static/studio/' + resource).status_code == 200
            text = client.get('/api/example').text
            response = client.post('/api/run', json={'text': text, 'smoke': True, 'n_cqs': 7})
            assert response.status_code == 200, response.text
            run_id = response.json()['run_id']
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                status = client.get('/api/status/' + run_id).json()
                if status['state'] != 'running':
                    break
                time.sleep(.05)
            assert status['state'] == 'done', status
            result = client.get('/api/result/' + run_id).json()
            assert len(result['cqs']) == 7
            assert result['status']['stages']['stage_extract'] == 'skipped'
            assert 'NonExistentClass' in json.dumps(result['validation'])
            assert result['ontology'] and result['template']
            assert client.get(f'/api/download/{run_id}/ontology.owl').status_code == 200
        print('PASS installed wheel: Studio resources, 7 CQs, OWL download, explicit negative-case partial')


if __name__ == '__main__':
    main()
