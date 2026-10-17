import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import web_server as w

class WebTests(unittest.TestCase):
    def test_legacy_home_redirects_to_the_only_studio(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        server = ThreadingHTTPServer(('127.0.0.1', 0), w.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            connection.request('GET', '/')
            response = connection.getresponse()
            self.assertEqual(response.status, 307)
            self.assertEqual(response.getheader('Location'), 'http://127.0.0.1:8766/studio#new')
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_validation_before_request(self):
        for payload in [{}, {'text':'hello','key':''}, {'text':' '*5,'key':'test'}, {'text':'x'*50001,'key':'test'}]:
            with self.assertRaises(ValueError): w.validate(payload)
    def test_path_traversal(self):
        with self.assertRaises(ValueError): w.result_dir('../outside')
        with self.assertRaises(ValueError): w.result_dir('/tmp')
    def test_mocked_generation_and_no_key_saved(self):
        import io,json
        raw='Concepts: Student, Course\nRelationships: studies\nDataProperties: name\nInverseProperties: isStudiedBy'
        response={'choices':[{'finish_reason':'stop','message':{'content':raw}}]}
        with tempfile.TemporaryDirectory() as d, patch.object(w,'RESULTS',Path(d)), patch.object(w,'call_model',return_value=response):
            result=w.generate({'text':'学生学习课程。课程有名称。','key':'test-secret-not-real','model':'deepseek-v4-flash-0910'})
            self.assertEqual(len(result['sections']['Concepts']),2)
            self.assertIn('owl:Class',result['ttl'])
            self.assertEqual(result['validation']['classes'],2)
            for p in Path(d).rglob('*'):
                if p.is_file(): self.assertNotIn('test-secret-not-real',p.read_text())

if __name__=='__main__': unittest.main()
