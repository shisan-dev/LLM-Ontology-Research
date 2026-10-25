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
