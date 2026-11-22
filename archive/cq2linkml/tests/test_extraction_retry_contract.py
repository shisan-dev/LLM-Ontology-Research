import json
import pytest

from cq2linkml.extraction import extract_instances_direct_llm
from cq2linkml.generation import GenerationFailed
from cq2linkml.schema import IntermediateModel, IClass


class Responses:
    def __init__(self, values):
        self.values = values
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.values[min(len(self.prompts)-1, len(self.values)-1)]), {'cache_hit': False}


def extraction(entity_id):
    return {'entities': [{'entity_id': entity_id, 'class_name': 'University',
                          'label': 'A College', 'attributes': [], 'evidence_quote': 'A College'}], 'relations': []}


def model():
    return IntermediateModel(classes=[IClass(id='University', label='University')])


def test_invalid_entity_id_reaches_bounded_retry_instead_of_escaping(tmp_path):
    client = Responses([extraction('A College'), extraction('E001')])
    result = extract_instances_direct_llm(client, 'A College is a university.', model(), tmp_path, retries=1)
    assert result.entities[0].entity_id == 'E001'
    assert result.entities[0].label == 'A College'
    assert len(client.prompts) == 2
    assert (tmp_path / 'extract_response_1.txt').exists()
    assert (tmp_path / 'extract_response_2.txt').exists()


def test_retry_retains_extraction_schema_and_original_ontology(tmp_path):
    client = Responses([{'entities': []}, extraction('E001')])
    extract_instances_direct_llm(client, 'A College is a university.', model(), tmp_path, retries=1)
    retry = client.prompts[1]
    assert retry.startswith('你是一位知识抽取专家。')
    assert 'University' in retry
    assert 'A College is a university.' in retry
    assert 'entities' in retry and 'relations' in retry


def test_exhausted_schema_errors_raise_generation_failed_with_raw_evidence(tmp_path):
    client = Responses([extraction('invalid_id')])
    with pytest.raises(GenerationFailed):
        extract_instances_direct_llm(client, 'A College is a university.', model(), tmp_path, retries=1)
    assert len(client.prompts) == 2
    assert (tmp_path / 'extract_response_1.txt').exists()


@pytest.mark.parametrize('obj', [[], {'entities': {}}, {'entities': [1]}, {'entities': [{'entity_id': 'E001', 'attributes': {}}], 'relations': 'bad'}])
def test_nonobject_or_malformed_containers_fail_as_bounded_validation(obj, tmp_path):
    client = Responses([obj])
    with pytest.raises(GenerationFailed):
        extract_instances_direct_llm(client, 'A College is a university.', model(), tmp_path, retries=0)
