"""Post-hoc development replay of E07 property fusion on E08 artifacts.

No new generation calls. Keep every base triple/class; a failed donor explicitly
degrades to the unchanged base, while its real request costs remain recorded.
"""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import experiment as e
import conservative_fusion as fusion
import evaluate_study as evaluator
import semantic_scores as official
from rdflib import Graph

OUT = e.OUT
DONORS = ('requirements','requirements_targeted','requirements_generic')


def main():
    runs = e.collect_runs()
    e.require_complete_runs(runs)
    index = {(r['cell_id'],r['variant']):r for r in runs}
    baseline = {(r['cell_id'],r['variant'],r['representation']):r
                for r in e.read(OUT/'evaluation/scored.json')}
    cache = e.read(OUT/'evaluation/embedding-cache.json')['vectors']
    cm, pm = official.configure(cache)
    gold = e.gold_files()
    rows, audits = [], []
    for cell in e.read(OUT/'planned-cells.json'):
        for base_name in ('all_direct','cq_direct'):
            base = index[cell['cell_id'],base_name]
            if base['state'] != 'success':
                raise ValueError('Fusion requires a successful recorded base')
            bp = Path(base['output'])
            original = Graph().parse(str(bp/'ontology.ttl'),format='turtle')
            model = e.read(bp/'stage_merge/intermediate_model.json')
            for donor_name in DONORS:
                donor = index[cell['cell_id'],donor_name]
                dp = Path(donor['output'])
                donor_ok = donor['state']=='success'
                candidate = e.read(dp/'stage_merge/intermediate_model.json') if donor_ok else {}
                graph, audit = fusion.combine(original, model, candidate)
                audit.update({'base_variant':base_name,'donor_variant':donor_name,
                              'donor_state':donor['state'],'degraded_base_only':not donor_ok,
                              'base_sha256':e.digest(bp/'ontology.ttl'),
                              'donor_sha256':e.digest(dp/'ontology.ttl') if donor_ok else None})
                directory = OUT/'fusion'/cell['cell_id']/base_name/donor_name
                directory.mkdir(parents=True,exist_ok=True)
                graph.serialize(destination=str(directory/'ontology.ttl'),format='turtle')
                canonical, _ = e.core.canonicalize_graph(graph)
                canonical.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle')
                persisted = Graph().parse(str(directory/'ontology.ttl'),format='turtle')
                assert set(original) <= set(persisted), 'Persisted base triples changed'
                e.save(directory/'assembly-audit.json',audit)
                audits.append(audit)
                for representation, filename in [('original','ontology.ttl'),('canonical','ontology.canonical.ttl')]:
                    with contextlib.redirect_stdout(io.StringIO()):
                        aligned = evaluator.calculate(directory/filename,gold[cell['domain']]/filename,cm,pm)
                    e.save(directory/f'evaluation-{representation}.json',aligned)
                    old = baseline[cell['cell_id'],base_name,representation]
                    record = {**cell,'variant':base_name+'+'+donor_name,'representation':representation,
                              'state':'success' if donor_ok else 'degraded_base_only',
                              'base_variant':base_name,'donor_variant':donor_name,'donor_state':donor['state'],
                              'output':str(directory),'request_ids':sorted(set(base['request_ids']+donor['request_ids']))}
                    for kind in ('class','property'):
                        record.update({kind+'_'+m:aligned[kind+'_score'][m] for m in ('precision','recall','f1')})
                    assert all(abs(record[k]-old[k]) < 1e-12 for k in ('class_precision','class_recall','class_f1'))
                    record['property_f1_delta']=record['property_f1']-old['property_f1']
                    rows.append(record)
    assert len(rows)==len(audits)*2==len(e.read(OUT/'planned-cells.json'))*12
    data = {'scope':'Post-hoc development selection on seen domains; RDF-only assembly, not production LinkML integration.',
            'new_generation_requests':0,'derived_graphs':len(audits),'scored_rows':len(rows),
            'failure_policy':'Successful base retained explicitly if donor fails. E08 original failures remain unchanged and zero-scored in their own arms.',
            'cost_note':'Production requires both base and donor calls; shared request IDs must be deduplicated, not counted as free.',
            'all_base_triples_and_class_scores_preserved':True,
            'summary':e.aggregate(rows),'per_run':rows,'audit':audits}
    e.save(OUT/'evaluation/fusion_replay.json',data)
    print(json.dumps([{'model':x['model'],'variant':x['variant'],'class_f1':round(x['class_f1_mean']*100,2),
                       'property_f1':round(x['property_f1_mean']*100,2)}
                      for x in data['summary'] if x['representation']=='original'],ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
