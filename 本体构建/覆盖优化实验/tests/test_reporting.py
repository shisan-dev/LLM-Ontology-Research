import importlib.util
from pathlib import Path
import pytest


def module():
    p = Path(__file__).resolve().parents[1] / 'summarize.py'
    assert p.exists(), 'reporting not implemented'
    spec = importlib.util.spec_from_file_location('coverage_reporting', p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_usage_does_not_count_shared_dependency_twice():
    mod = module()
    metas = {'a':{'usage':{'total_tokens':100},'http_status':200},
             'b':{'usage':None,'http_status':None}}
    usage = mod.request_usage(metas, ['a','a','b'])
    assert usage == {'requests':2,'http_200':1,'reported_tokens':100,'missing_usage':1}


def test_pairing_keeps_failures_and_separates_success_only():
    mod = module()
    rows = [dict(model='m',representation='original',variant=v,domain=d,repeat=1,state=s,class_f1=f)
            for v,d,s,f in [('base','a','failed',0),('new','a','success',.8),
                            ('base','b','success',.9),('new','b','success',.7)]]
    result = mod.paired_delta(rows, 'm', 'new', 'base', 'class_f1')
    assert result['paired_n']==2 and result['common_success_n']==1
    assert result['delta_all']==pytest.approx(.3)
    assert result['delta_common_success']==pytest.approx(-.2)
