"""Independent persisted-data arithmetic/preservation check, plus success-only diagnostic."""
from collections import defaultdict
from pathlib import Path
import json
import statistics
from rdflib import Graph, RDFS
from rdflib.compare import isomorphic
import replicate as r


def main():
    runs=r.read(r.OUT/'runs.json');r.require_complete(runs)
    rows=r.read(r.ROOT/'results/scored.json');r.paired_deltas(rows)
    assert len(rows)==48
    groups=defaultdict(list)
    for x in rows:
        groups[x['model'],x['variant'],x['representation']].append(x)
        if x['state']!='success':assert all(x[m]==0 for m in r.ext.prior.METRICS)
    for s in r.read(r.ROOT/'results/summary.json'):
        values=groups[s['model'],s['variant'],s['representation']]
        assert s['total']==len(values)==4
        for metric in r.ext.prior.METRICS:
            repeat_means=[statistics.mean(x[metric] for x in values if x['repeat']==n)
                          for n in r.PROTOCOL['repeats']]
            assert abs(statistics.mean(repeat_means)-s[metric+'_mean'])<1e-12
            assert abs(statistics.stdev(repeat_means)-s[metric+'_sd'])<1e-12
    preserved=0
    for x in runs:
        if x['state']!='success':continue
        p=Path(x['output']);a=Graph().parse(str(p/'ontology.ttl'),format='turtle')
        b=Graph().parse(str(p/'ontology.identifier.ttl'),format='turtle')
        a.remove((None,RDFS.label,None));b.remove((None,RDFS.label,None))
        assert isomorphic(a,b);preserved+=1
    manifest=r.read(r.ext.prior.core.OLD/'cq4oe-source-manifest.json')
    assert manifest['commit']==r.PROTOCOL['dataset_commit']
    for x in manifest['files']:
        assert r.digest(r.ext.prior.core.OLD/'sources/cq4oe'/x['path'])==x['sha256']
    for group in ('files','protected_main_source'):
        for p,sha in r.read(r.OUT/'frozen-inputs.json')[group].items():assert r.digest(p)==sha
    # This excludes failures explicitly as a supplemental diagnostic only.
    # The primary table's four-cell denominator and failure zeros remain intact.
    common=[]
    for model in r.PROTOCOL['models'].values():
        cells=[c for c in r.design() if c['model']==model]
        for view in r.PROTOCOL['views']:
            for baseline in ('A_original','cq_direct'):
                pairs=[]
                for c in cells:
                    a=next(x for x in rows if x['cell_id']==c['cell_id'] and x['variant']=='requirements_generic' and x['representation']==view)
                    b=next(x for x in rows if x['cell_id']==c['cell_id'] and x['variant']==baseline and x['representation']==view)
                    if a['state']==b['state']=='success':pairs.append((a,b))
                common.append({'model':model,'view':view,'baseline':baseline,'pairs':len(pairs),'planned_pairs':4,
                               'candidate_class_f1':statistics.mean(a['class_f1'] for a,b in pairs),
                               'baseline_class_f1':statistics.mean(b['class_f1'] for a,b in pairs),
                               'candidate_property_f1':statistics.mean(a['property_f1'] for a,b in pairs),
                               'baseline_property_f1':statistics.mean(b['property_f1'] for a,b in pairs)})
    usage=defaultdict(lambda:{'requests':0,'reported_tokens':0,'unknown_usage':0})
    for x in runs:
        values=[r.read(r.OUT/'transport/requests'/i/'meta.json') for i in x['request_ids']]
        d=usage[x['model']+' / '+x['variant']]
        d['requests']+=len(values)
        d['reported_tokens']+=sum((v.get('usage') or {}).get('total_tokens',0) for v in values)
        d['unknown_usage']+=sum(not isinstance((v.get('usage') or {}).get('total_tokens'),int) for v in values)
    info={'score_rows':len(rows),'primary_states':len(runs),'success':sum(x['state']=='success' for x in runs),'all_summary_means_and_repeat_sd_recomputed':True,
          'identifier_nonlabel_graphs_preserved':preserved,'pinned_dataset_files_unchanged':len(manifest['files']),
          'protected_main_files_unchanged':len(r.read(r.OUT/'frozen-inputs.json')['protected_main_source']),
          'common_success_supplement':common,'usage_by_model_method':dict(usage),
          'failures':[x for x in runs if x['state']!='success'],
          'boundary':'Software/arithmetic and graph preservation only; exact term or semantic name similarity does not prove factual accuracy or answerability.'}
    r.save(r.ROOT/'results/independent-verification.json',info)
    r.save(r.ROOT/'results/SHA256.json',{p.name:r.digest(p) for p in (r.ROOT/'results').iterdir() if p.is_file() and p.name!='SHA256.json'})
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
