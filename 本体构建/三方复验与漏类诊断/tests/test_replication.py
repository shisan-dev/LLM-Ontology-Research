import importlib.util
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]


def module():
    path = ROOT / 'replicate.py'
    assert path.exists(), 'E10 adapter is not implemented yet'
    spec = importlib.util.spec_from_file_location('e10_replication', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_fixed_denominator_rejects_duplicates_and_missing_states():
    m = module()
    cells = m.design()
    rows = [{**c, 'variant':v} for c in cells for v in m.PROTOCOL['variants']]
    assert len(rows) == 24
    m.require_complete(rows)
    with pytest.raises(ValueError):
        m.require_complete(rows[:-1])
    with pytest.raises(ValueError):
        m.require_complete(rows + [rows[0]])


def test_pairing_does_not_silently_drop_failed_or_unbalanced_cells():
    m = module()
    rows = [{**c, 'variant':v, 'state':'failed', 'representation':view,
             **{x:0.0 for x in m.ext.prior.METRICS}}
            for c in m.design() for v in m.PROTOCOL['variants'] for view in m.PROTOCOL['views']]
    result = m.paired_deltas(rows)
    assert len(result) == 8
    assert all(x['pairs'] == 4 and x['class_f1_delta'] == 0 for x in result)
    with pytest.raises(ValueError):
        m.paired_deltas(rows[:-1])
