import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import second_stage as s
import web_server as w

LIST = 'Concepts: Model, Dataset\nRelationships: usesDataset\nDataProperties: name\nInverseProperties: isUsedBy\n'
XML = '''<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:owl="http://www.w3.org/2002/07/owl#" xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#">
<owl:Class rdf:about="https://example.org/Model"/><owl:Class rdf:about="https://example.org/Dataset"/>
<owl:ObjectProperty rdf:about="https://example.org/usesDataset"><rdfs:domain rdf:resource="https://example.org/Model"/><rdfs:range rdf:resource="https://example.org/Dataset"/><owl:inverseOf rdf:resource="https://example.org/isUsedBy"/></owl:ObjectProperty>
<owl:ObjectProperty rdf:about="https://example.org/isUsedBy"/>
</rdf:RDF>'''
class SecondStageTests(unittest.TestCase):
    def test_prompt_preserves_author_template(self):
        prompt, meta = s.prepare_prompt(LIST)
        self.assertIn('concepts : Model, Dataset',prompt)
        self.assertIn('##Model',prompt)
        self.assertIn('Entity',prompt)
        self.assertEqual(meta['template_modified'],False)
    def test_xml_and_turtle_and_no_inferred_reverse(self):
        g, fmt=s.parse_rdf('```xml\n'+XML+'\n```')
        self.assertEqual(fmt,'xml')
        r=s.inspect_graph(g, LIST)
        self.assertEqual(len(r['inverse_pairs']),1)
        self.assertEqual(r['self_inverse_properties'],[])
        self.assertEqual(r['object_properties_with_domain_range'],1)
        self.assertIn('name',r['missing_input_terms']['DataProperties'])
        s.parse_rdf(g.serialize(format='turtle'))
    def test_invalid_or_external_xml_rejected(self):
        for raw in ['I do not know', '<!DOCTYPE x SYSTEM "file:///etc/passwd">'+XML, '<rdf:RDF>']:
            with self.assertRaises(ValueError): s.parse_rdf(raw)
    def test_same_input_comparison_and_preservation(self):
        import run
        response={'choices':[{'finish_reason':'stop','message':{'content':XML}}]}
        with tempfile.TemporaryDirectory() as d, patch.object(w,'RESULTS',Path(d)), patch.object(w,'call_model',return_value=response) as call:
            base=Path(d)/'20260923-223435-076569';base.mkdir()
            (base/'concept_relation_data_inverse.txt').write_text(LIST)
            run.build(base/'concept_relation_data_inverse.txt',base)
            before=(base/w.FILES['ttl']).read_bytes()
            result=w.compare({'id':base.name,'key':'test-not-secret','model':w.MODELS[0]})
            self.assertEqual(call.call_count,1)
            self.assertEqual(result['status'],'parsed_pending_review')
            self.assertEqual(len(result['baseline']['self_inverse_properties']),1)
            self.assertEqual(result['candidate']['self_inverse_properties'],[])
            self.assertEqual((base/w.FILES['ttl']).read_bytes(),before)
            self.assertTrue((base/'comparisons'/result['id']/'candidate.ttl').exists())
            for f in base.rglob('*'):
                if f.is_file(): self.assertNotIn('test-not-secret',f.read_text())
    def test_truncation_keeps_failure_record(self):
        import run
        response={'choices':[{'finish_reason':'length','message':{'content':XML}}]}
        with tempfile.TemporaryDirectory() as d, patch.object(w,'RESULTS',Path(d)), patch.object(w,'call_model',return_value=response):
            base=Path(d)/'20260923-223435-076569';base.mkdir()
            (base/'concept_relation_data_inverse.txt').write_text(LIST)
            run.build(base/'concept_relation_data_inverse.txt',base)
            r=w.compare({'id':base.name,'key':'fake','model':w.MODELS[0]})
            self.assertEqual(r['status'],'failed')
            attempt=base/'comparisons'/r['id']
            self.assertTrue((attempt/'raw-response.txt').exists())
            self.assertFalse((attempt/'candidate.ttl').exists())
if __name__=='__main__': unittest.main()
