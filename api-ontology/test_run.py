import unittest
from run import normalize, answer, make_opener, prepare_input

class ValidationTests(unittest.TestCase):
    def test_text_input_is_preserved(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'text.txt'
            p.write_text('学生选修课程。课程有名称。',encoding='utf-8')
            prompt, meta, source=prepare_input(p)
            self.assertIn(source,prompt)
            self.assertEqual(meta['input_mode'],'text')
            self.assertNotIn('cq_count',meta)
            p.write_text('   ')
            with self.assertRaises(ValueError): prepare_input(p)
    def test_empty_property_lists(self):
        text='Concepts: Dataset\nRelationships:\nDataProperties:\nInverseProperties:'
        self.assertIn('Relationships: \n',normalize(text))

    def test_maas_bypasses_environment_proxy(self):
        from unittest.mock import patch
        import urllib.request
        with patch.dict("os.environ", {"https_proxy":"http://127.0.0.1:1", "HTTPS_PROXY":"http://127.0.0.1:1"}):
            opener=make_opener()
            self.assertFalse(any(isinstance(h,urllib.request.ProxyHandler) and h.proxies for h in opener.handlers))

    def test_fenced_response(self):
        s='Concepts: Dataset, Model\nRelationships: hasDataset\nDataProperties: modelName\nInverseProperties: isDatasetOf'
        self.assertEqual(normalize('```text\n'+s+'\n```'),s+'\n')
    def test_reject_missing_or_invented_sections(self):
        for s in ['Concepts: Dataset', 'Explanation: invented text']:
            with self.assertRaises(ValueError): normalize(s)
    def test_reject_truncated_generation(self):
        with self.assertRaises(ValueError):
            answer({'choices':[{'finish_reason':'length','message':{'content':'partial'}}]})
    def test_no_reasoning_as_answer(self):
        with self.assertRaises(ValueError):
            answer({'choices':[{'finish_reason':'stop','message':{'content':None,'reasoning_content':'private reasoning'}}]})

if __name__=='__main__': unittest.main()
