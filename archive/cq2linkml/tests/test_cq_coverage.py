"""Coverage belongs to the current run, with no implicit library benchmark."""
from cq2linkml.schema import CQItem, IClass, IObjectProperty, IDataProperty, IntermediateModel
from cq2linkml import validate


def test_current_geography_questions_replace_fixed_library_checks():
    cqs = [CQItem(cq_id='CQ-001', question='长江注入哪个海？', evidence_ids=['S1'], answerability='answerable'),
           CQItem(cq_id='CQ-002', question='未提供的气候问题', answerability='unanswerable_from_material')]
    im = IntermediateModel(classes=[IClass(id='River', source_cq_ids=['CQ-001'])],
                           data_properties=[IDataProperty(id='mouth', domain='River', source_cq_ids=['CQ-001'])])
    checks = validate.check_cq_coverage(im, cqs)
    assert set(checks) == {'CQ-001', 'CQ-002'}
    assert checks['CQ-001']['question'] == '长江注入哪个海？'
    assert checks['CQ-001']['structure_mapped'] is True
    assert checks['CQ-001']['data_properties'] == ['River.mouth']
    assert checks['CQ-001']['semantic_support'] == 'not_evaluated'
    assert 'supported' not in checks['CQ-001']
    assert checks['CQ-002']['structure_mapped'] is False
    assert checks['CQ-002']['answerability'] == 'unanswerable_from_material'
    assert not any('FQ-' in key for key in checks)


def test_reused_cq_ids_in_two_runs_do_not_carry_domain_state():
    question = lambda text: [CQItem(cq_id='CQ-001', question=text)]
    library = validate.check_cq_coverage(IntermediateModel(classes=[IClass(id='Book', source_cq_ids=['CQ-001'])]), question('图书的书名是什么？'))
    geography = validate.check_cq_coverage(IntermediateModel(classes=[IClass(id='River', source_cq_ids=['CQ-001'])]), question('河流注入哪个海？'))
    assert library['CQ-001']['classes'] == ['Book']
    assert geography['CQ-001']['classes'] == ['River']
    assert '图书' not in geography['CQ-001']['question']


def test_missing_questions_or_provenance_does_not_infer_a_benchmark():
    im = IntermediateModel(classes=[IClass(id='Reader'), IClass(id='Book'), IClass(id='BorrowingRecord')])
    assert validate.check_cq_coverage(im) == {}
    check = validate.check_cq_coverage(im, [CQItem(cq_id='CQ-X', question='读者借了哪些书？')])['CQ-X']
    assert check['structure_mapped'] is False


def test_invalid_endpoints_and_foreign_cq_provenance_are_not_valid_mappings():
    im = IntermediateModel(classes=[IClass(id='River', source_cq_ids=['OTHER'])],
        object_properties=[IObjectProperty(id='flowsTo', domain='River', range='MissingSea', source_cq_ids=['CQ-001'])],
        data_properties=[IDataProperty(id='name', domain='MissingClass', source_cq_ids=['CQ-001'])])
    check = validate.check_cq_coverage(im, [CQItem(cq_id='CQ-001', question='河流注入哪个海？')])['CQ-001']
    assert check['structure_mapped'] is False
    assert check['invalid_references'] == ['River.flowsTo', 'MissingClass.name']


def test_library_benchmark_remains_explicit_and_separate():
    benchmark = getattr(validate, 'check_library_fixture_coverage', None)
    assert callable(benchmark)
    assert len(benchmark(IntermediateModel())) == 6
