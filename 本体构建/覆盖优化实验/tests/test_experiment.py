import importlib.util
from pathlib import Path
import pytest
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.machinery import ModuleSpec

ROOT = Path(__file__).resolve().parents[1]


def module():
    path = ROOT / 'experiment.py'
    assert path.exists(), 'paired experiment harness not implemented'
    spec = importlib.util.spec_from_file_location('coverage_experiment', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fixed_cells_include_all_domains_and_shared_repeats():
    mod = module()
    cells = mod.design(repeats=[1, 2, 3])
    assert len(cells) == 36
    assert len({c['cell_id'] for c in cells}) == 36
    assert {c['domain'] for c in cells} == {'wine','awo','odrl','swo','vgo','water'}
    assert len(mod.design(repeats=[1], domains=['wine','awo'])) == 4


def test_aggregate_failure_is_in_denominator_and_f1_not_recomputed():
    mod = module()
    rows = [dict(model='m', variant='v', representation='original', domain=d, repeat=1,
                 state=s, class_precision=p, class_recall=r, class_f1=f,
                 property_precision=0, property_recall=0, property_f1=0)
            for d,s,p,r,f in [('a','success',1,.5,2/3),('b','failed',0,0,0)]]
    result = mod.aggregate(rows)[0]
    assert result['class_f1_mean'] == pytest.approx(1/3)
    assert result['success'] == 1 and result['total'] == 2


def test_require_run_rows_rejects_duplicate_and_missing_results():
    mod = module()
    cells = mod.design(repeats=[1], domains=['wine'])
    rows = [dict(cell_id=c['cell_id'], variant=v) for c in cells for v in mod.VARIANTS]
    assert mod.validate_run_rows(rows, cells) == []
    assert mod.validate_run_rows(rows + [rows[0]], cells)
    assert mod.validate_run_rows(rows[1:], cells)


def test_concurrent_loader_never_returns_partially_initialized_module(monkeypatch):
    mod = module()
    class Loader:
        def create_module(self, spec):
            return None
        def exec_module(self, value):
            time.sleep(.05)
            value.fully_initialized = True
    monkeypatch.delitem(mod.sys.modules, 'cq2linkml.coverage', raising=False)
    monkeypatch.setattr(mod.importlib.util, 'spec_from_file_location', lambda name, path: ModuleSpec(name, Loader()))
    with ThreadPoolExecutor(max_workers=8) as pool:
        ready = list(pool.map(lambda _: hasattr(mod.coverage_module(), 'fully_initialized'), range(8)))
    assert all(ready), 'Concurrent cells observed a partially initialized coverage module'


def test_scoring_rejects_an_unfinished_planned_cell(tmp_path, monkeypatch):
    mod = module()
    monkeypatch.setattr(mod, 'OUT', tmp_path)
    cells = mod.design(repeats=[1], domains=['wine'])
    mod.save(tmp_path / 'planned-cells.json', cells)
    rows = [dict(cell_id=c['cell_id'], variant=v) for c in cells for v in mod.VARIANTS]
    with pytest.raises(ValueError, match='Missing'):
        mod.require_complete_runs(rows[:-1])
    mod.require_complete_runs(rows)


def test_generation_dependencies_include_frozen_runtime_and_author_prompts():
    mod = module()
    files = set(map(str, mod.generation_dependencies()))
    assert str(mod.core.OLD / 'runtime-source/cq2linkml/cq2linkml/schema.py') in files
    assert str(mod.previous.upstream.UPSTREAM / 'Code/mixtral/Ontology_creation.py') in files
    assert all(str(mod.previous.upstream.UPSTREAM / p) in files
               for p in mod.previous.upstream.PROMPTS.values())


def test_author_phase_budget_is_explicit():
    mod = module()
    calls = []
    class Queue:
        def complete(self, text, max_tokens):
            calls.append((text, max_tokens))
            return 'answer', {}
    queue = Queue()
    assert mod.AuthorPhaseClient(queue, 4096).invoke('plan') == 'answer'
    assert mod.AuthorPhaseClient(queue, 12288).invoke('ontology') == 'answer'
    assert calls == [('plan',4096), ('ontology',12288)]
