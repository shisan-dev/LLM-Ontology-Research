"""Repair only derived legacy validation reports, keeping originals and run facts."""
import json
from pathlib import Path
from cq2linkml.schema import CQItem, IClass, IntermediateModel


def save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def make_run(root, name, class_name, question):
    run = root / name
    run.mkdir()
    im = IntermediateModel(classes=[IClass(id=class_name, source_cq_ids=['CQ-001'])])
    save(run / 'stage_merge/intermediate_model.json', im.model_dump())
    save(run / 'stage_cq/cqs.json', [CQItem(cq_id='CQ-001', question=question).model_dump()])
    save(run / 'validation_report.json', {'layer_4_cq_coverage': {'FQ-01_读者借阅图书': {'supported': False}}, 'layer_2_consistency': {'passed': False, 'errors': ['保留原有错误']}})
    save(run / 'cq_evaluation.json', {'fixture': '/test/library-test-data/evaluation_cqs.md', 'structural_support': {'FQ-01_读者借阅图书': {'supported': False}}, 'answer_details': '固定图书馆验收'})
    save(run / 'report.json', {'概览': '保留概览', '分层验收': '4 固定 CQ 结构可表达性：见下节', '固定 CQ 结构覆盖': '错误的固定问题', '待确认项': '保留问题'})
    (run / 'report.md').write_text('# cq2linkml 运行报告（A+B 图书馆小样本）\n\n## 固定 CQ 结构覆盖\n\n错误的固定问题\n', encoding='utf-8')
    (run / 'input.txt').write_text(question, encoding='utf-8')
    (run / 'ontology.ttl').write_text(':Original :unchanged :facts .', encoding='utf-8')
    save(run / 'status.json', {'stages': {'stage_validate': 'partial'}})
    return run


def test_legacy_history_repair_is_scoped_backed_up_and_idempotent(tmp_path):
    from cq2linkml.repair_validation import repair_legacy_cq_evaluation
    library = make_run(tmp_path, 'library', 'Book', '图书的书名是什么？')
    geography = make_run(tmp_path, 'geography', 'River', '长江注入哪个海？')
    backup = tmp_path / 'backup'
    protected = {name: (geography / name).read_bytes() for name in ['input.txt', 'ontology.ttl', 'status.json']}
    original = (geography / 'validation_report.json').read_bytes()
    for run in [library, geography]:
        result = repair_legacy_cq_evaluation(run, backup)
        assert result['changed'] is True
        assert result['cq_count'] == 1
    assert (backup / 'geography/validation_report.json').read_bytes() == original
    report = json.loads((geography / 'validation_report.json').read_text())
    assert report['layer_4_cq_coverage']['CQ-001']['classes'] == ['River']
    assert report['layer_2_consistency']['errors'] == ['保留原有错误']
    evaluation = json.loads((geography / 'cq_evaluation.json').read_text())
    assert evaluation['fixture'] is None
    assert evaluation['evaluation_scope'] == 'current_run'
    text = (geography / 'report.md').read_text()
    assert '图书馆' not in text and '长江注入哪个海' in text and '保留问题' in text
    for name, content in protected.items():
        assert (geography / name).read_bytes() == content
    after = (geography / 'validation_report.json').read_bytes()
    assert repair_legacy_cq_evaluation(geography, backup)['changed'] is False
    assert (geography / 'validation_report.json').read_bytes() == after


def test_missing_current_artifacts_never_falls_back_to_another_run(tmp_path):
    from cq2linkml.repair_validation import repair_legacy_cq_evaluation
    run = tmp_path / 'incomplete'
    save(run / 'validation_report.json', {'layer_4_cq_coverage': {'FQ-01_读者借阅图书': {}}})
    original = (run / 'validation_report.json').read_bytes()
    result = repair_legacy_cq_evaluation(run, tmp_path / 'backup')
    assert result['changed'] is False
    assert '缺少' in result['reason']
    assert (run / 'validation_report.json').read_bytes() == original


def test_api_and_download_use_each_repaired_tasks_own_questions(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from cq2linkml import webapp
    from cq2linkml.repair_validation import repair_legacy_cq_evaluation
    root = tmp_path / 'results'
    root.mkdir()
    library = make_run(root, '20261017-cq2linkml-library', 'Book', '图书的书名是什么？')
    geography = make_run(root, '20261017-cq2linkml-geography', 'River', '长江注入哪个海？')
    monkeypatch.setattr(webapp, 'RESULTS', root)
    monkeypatch.setattr(webapp, '_runs', {})
    times = {run: run.stat().st_mtime_ns for run in [library, geography]}
    for run in [library, geography]:
        repair_legacy_cq_evaluation(run, tmp_path / 'backup')
        assert run.stat().st_mtime_ns == times[run]
    with TestClient(webapp.app) as client:
        for run, word, foreign in [(library, '图书', '长江'), (geography, '长江', '图书')]:
            result = client.get('/api/result/' + run.name).json()
            item = result['validation']['layer_4_cq_coverage']['CQ-001']
            assert word in item['question'] and foreign not in item['question']
            report = client.get('/api/download/' + run.name + '/report.md').text
            assert word in report and foreign not in report
            assert result['status']['stages']['stage_validate'] == 'partial'
