"""Task-scoped display translation never changes ontology or instance identity."""
import copy
import json

import pytest

from cq2linkml.localization import catalog_for, display_metadata, complete_display_labels, term_key


def sample():
    return {'input_text': '读者借阅图书。', 'intermediate_model': {
        'classes': [{'id': 'Book', 'label': 'Book', 'definition': 'A readable publication.'}, {'id': 'Reader', 'label': '读者'}],
        'object_properties': [{'id': 'owns', 'domain': 'Book', 'range': 'Reader'}],
        'data_properties': [{'id': 'name', 'domain': 'Book'}, {'id': 'name', 'domain': 'Reader'}]},
        'instances': {'entities': [{'entity_id': 'B1', 'class_name': 'Book', 'label': '一本书', 'attributes': [{'attr_name': 'name', 'value': '一本书'}]}], 'relations': []}}


def test_catalog_keeps_same_named_properties_scoped_and_input_unchanged():
    data = sample(); before = copy.deepcopy(data)
    catalog = catalog_for(data)
    assert term_key('data', 'Book', 'name') in {t['key'] for t in catalog}
    assert term_key('data', 'Reader', 'name') in {t['key'] for t in catalog}
    assert data == before
    assert display_metadata(data)['terms'][term_key('class', '', 'Reader')]['zh'] == '读者'


def test_translation_is_cached_without_more_model_calls_and_preserves_structure():
    data = sample(); before = copy.deepcopy(data)
    class Translator:
        calls = 0
        def complete(self, prompt, **kwargs):
            self.calls += 1
            entries = json.loads(prompt.split('\nCATALOG\n')[1])
            return json.dumps({'terms': [{'key': e['key'], 'zh': '图书' if e['id'] == 'Book' else '名称', 'definition_zh': '可供阅读的出版物。' if e['definition'] else ''} for e in entries]}, ensure_ascii=False), {}
    client = Translator()
    first = complete_display_labels(data, client)
    assert first['missing_count'] == 0 and client.calls == 1
    second = complete_display_labels(data, client, first)
    assert second['terms'] == first['terms'] and client.calls == 1
    assert data == before
    different = sample(); different['input_text'] = '另一个任务的不同原文。'
    assert display_metadata(different, first)['missing_count'] > 0


@pytest.mark.parametrize('bad', ['Terrain', '地形 Type', ''])
def test_translation_cannot_claim_english_is_chinese(bad):
    class Translator:
        def complete(self, prompt, **kwargs):
            entries = json.loads(prompt.split('\nCATALOG\n')[1])
            return json.dumps({'terms': [{'key': e['key'], 'zh': bad, 'definition_zh': '中文定义。'} for e in entries]}), {}
    with pytest.raises(ValueError):complete_display_labels(sample(), Translator())


def test_unknown_keys_are_rejected_instead_of_adding_structure():
    class Translator:
        def complete(self, *args, **kwargs):
            return '{"terms":[{"key":"invented","zh":"新概念"}]}', {}
    with pytest.raises(ValueError):complete_display_labels(sample(), Translator())


def test_new_fragment_chinese_names_survive_merge_without_renaming_ids():
    from cq2linkml.schema import TBoxFragment, ClassDef, AttributeDef
    from cq2linkml.merge import fragments_to_intermediate
    fragment = TBoxFragment(competency_question='图书有什么名称？', classes=[ClassDef(
        name='Book', label_zh='图书', description='供阅读的出版物。', attributes=[AttributeDef(
            name='title', label_zh='书名', range='string', description='图书的名称。')])])
    im, _, _ = fragments_to_intermediate([fragment])
    assert im.classes[0].id == 'Book' and im.classes[0].label == '图书'
    assert im.data_properties[0].id == 'title' and im.data_properties[0].label == '书名'
    assert im.data_properties[0].bilingual.definition_zh == '图书的名称。'


def test_translation_corrects_invalid_chinese_once_and_then_reuses_cache():
    class Translator:
        calls = 0
        def complete(self, prompt, **kwargs):
            self.calls += 1
            entries = json.loads(prompt.split('\nCATALOG\n')[1])
            if self.calls == 2:
                assert '上一轮未通过校验' in prompt
            return json.dumps({'terms': [
                {'key': e['key'], 'zh': 'Book' if self.calls == 1 else '中文术语',
                 'definition_zh': '供阅读的出版物。' if e['definition'] else ''}
                for e in entries]}, ensure_ascii=False), {}
    translator = Translator()
    translated = complete_display_labels(sample(), translator)
    assert translated['missing_count'] == 0 and translator.calls == 2
    assert translated['request_count'] == 2
    complete_display_labels(sample(), translator, translated)
    assert translator.calls == 2


def test_malformed_saved_term_is_treated_as_missing():
    data = sample()
    saved = display_metadata(data)
    saved['terms'][term_key('class', '', 'Book')] = 'broken'
    metadata = display_metadata(data, saved)
    assert term_key('class', '', 'Book') in metadata['missing_keys']
