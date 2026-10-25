"""Prediction-only identifier-label replay; reference labels stay unchanged.

This is an additional representation diagnostic, not a replacement primary
result or a reason to retroactively change the generation expansion gate.
"""
from __future__ import annotations
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import experiment as e
import evaluate_study as evaluator
import semantic_scores as official
from cq2linkml.schema import IntermediateModel
from rdflib import Graph,RDFS


def main():
    source=e.CHECKOUT/'cq2linkml/cq2linkml/export.py'
    spec=importlib.util.spec_from_file_location('cq2linkml.identifier_export',source)
    export=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)
    stored=e.read(e.OUT/'evaluation/embedding-cache.json')
    assert stored['model']==e.PROTOCOL['embedding_model']
    cm,pm=official.configure(stored['vectors'])
    runs=e.collect_runs();e.require_complete_runs(runs)
    rows=[];preserved=0
    gold_hashes={d:e.digest(e.OUT/'evaluation/gold'/d/'ontology.ttl') for d in e.PROTOCOL['domains']}
    for run in runs:
        row={**run,'representation':'prediction_identifier_only'}
        if run['state']=='success':
            directory=Path(run['output']);original=Graph().parse(str(directory/'ontology.ttl'),format='turtle')
            if run['variant']=='A_original':
                view,_=e.core.canonicalize_graph(original)
            else:
                model=IntermediateModel.model_validate(e.read(directory/'stage_merge/intermediate_model.json'))
                view=Graph().parse(data=export.export_owl(model,language='en',label_mode='identifier'),format='turtle')
            assert {t for t in original if t[1]!=RDFS.label}=={t for t in view if t[1]!=RDFS.label}
            path=directory/'prediction_identifier.ttl'
            view.serialize(destination=str(path),format='turtle')
            aligned=evaluator.calculate(path,e.OUT/'evaluation/gold'/run['domain']/'ontology.ttl',cm,pm)
            e.save(directory/'evaluation-prediction-identifier.json',aligned)
            row.update({f'{kind}_{metric}':aligned[f'{kind}_score'][metric]
                        for kind in ('class','property') for metric in ('precision','recall','f1')})
            preserved+=1
        else:row.update({m:0 for m in e.METRICS})
        rows.append(row)
    assert all(e.digest(e.OUT/'evaluation/gold'/d/'ontology.ttl')==value for d,value in gold_hashes.items())
    data={'policy':'Prediction class/property labels use existing English identifiers. All reference labels remain original. Same author scoring and cached genuine embeddings; no gold-dependent names/aliases/threshold selection.',
          'new_generation_requests':0,'source_export_sha256':e.digest(source),
          'non_label_graphs_preserved':preserved,'reference_files_unchanged':len(gold_hashes),
          'primary_results_unchanged':True,'expansion_gate_unchanged':True,
          'summary':e.aggregate(rows),'per_run':rows}
    e.save(e.OUT/'evaluation/identifier_diagnostic.json',data)
    print(json.dumps([{'model':x['model'],'variant':x['variant'],
                       'class_f1':round(x['class_f1_mean']*100,2),
                       'property_f1':round(x['property_f1_mean']*100,2)} for x in data['summary']],ensure_ascii=False,indent=2))


if __name__=='__main__':main()
