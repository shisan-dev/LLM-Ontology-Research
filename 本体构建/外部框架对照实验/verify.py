"""Recompute persisted score arithmetic and separate original/recovery costs."""
from collections import Counter,defaultdict
from pathlib import Path
import json
import shutil
import statistics
from rdflib import Graph,RDFS
from rdflib.compare import isomorphic
import external as e
import parser_compat as compat


def cost(metas,ids):
    values=[metas[x] for x in ids]
    return {'requests':len(values),'reported_tokens':sum((m.get('usage') or {}).get('total_tokens',0) for m in values),
            'unknown_usage':sum(not isinstance((m.get('usage') or {}).get('total_tokens'),int) for m in values)}


def main():
    original=e.runs();recovered=e.read(compat.OUT/'runs.json')
    e.require_complete(original);e.require_complete(recovered)
    preserved={}
    for name,root,runs in [('primary',e.OUT,original),('parser_compat',compat.OUT,recovered)]:
        rows=e.read(root/'evaluation/scored.json');summary=e.read(root/'evaluation/summary.json')
        expected={(r['cell_id'],r['variant'],view) for r in runs for view in e.PROTOCOL['views']}
        counts=Counter((r['cell_id'],r['variant'],r['representation']) for r in rows)
        assert set(counts)==expected and all(n==1 for n in counts.values())
        groups=defaultdict(list)
        for r in rows:
            groups[(r['model'],r['variant'],r['representation'])].append(r)
            if r['state']!='success':assert all(r[m]==0 for m in e.prior.METRICS)
        for s in summary:
            group=groups[s['model'],s['variant'],s['representation']]
            assert len(group)==s['total']==2
            for metric in e.prior.METRICS:
                assert abs(statistics.mean(r[metric] for r in group)-s[metric+'_mean'])<1e-12
        count=0
        for r in runs:
            if r['state']!='success':continue
            d=Path(r['output']);a=Graph().parse(str(d/'ontology.ttl'),format='turtle');b=Graph().parse(str(d/'ontology.identifier.ttl'),format='turtle')
            a.remove((None,RDFS.label,None));b.remove((None,RDFS.label,None));assert isomorphic(a,b)
            count+=1
        preserved[name]=count
    frozen=e.read(e.OUT/'frozen-inputs.json')
    for group in ('files','protected_main_source'):
        for p,digest in frozen[group].items():assert e.digest(p)==digest
    recovered_frozen=e.read(compat.OUT/'frozen-inputs.json')
    assert recovered_frozen['selected_before_scoring']
    for p,digest in recovered_frozen['files'].items():assert e.digest(p)==digest
    source=e.read(e.prior.core.OLD/'cq4oe-source-manifest.json')
    assert source['commit']==e.PROTOCOL['dataset_commit']
    for f in source['files']:assert e.digest(e.prior.core.OLD/'sources/cq4oe'/f['path'])==f['sha256']
    metas={p.parent.name:e.read(p) for p in (e.OUT/'transport/requests').glob('*/meta.json') if (p.parent/'request.json').exists()}
    primary_ids={x for r in original for x in r['request_ids']}
    extra_ids={x for r in recovered for x in r['new_request_ids']}
    assert not primary_ids&extra_ids and set(metas)==primary_ids|extra_ids
    assert all(m.get('http_status')==200 and m.get('requested_model')==m.get('served_model') for m in metas.values())
    grouped=defaultdict(set)
    for r in recovered:grouped[r['variant']].update(r['request_ids'])
    embedding_files=list((e.OUT/'evaluation/new-embedding-requests').glob('*.json'))+list((compat.OUT/'evaluation/new-embedding-requests').glob('*.json'))
    embeddings=[e.read(p) for p in embedding_files]
    for x in embeddings:
        assert x['meta']['http_status']==200
        assert len(x['response']['data'])==len(x['request']['input'])
        assert all(len(item['embedding'])==1024 for item in x['response']['data'])
    report={'primary_states':20,'primary_success':sum(r['state']=='success' for r in original),
            'compatibility_states':20,'compatibility_success':sum(r['state']=='success' for r in recovered),
            'not_independent_repeats':True,'score_rows_per_cohort':40,'summary_arithmetic_verified':True,
            'identifier_non_label_graphs_preserved':preserved,'protected_main_files_unchanged':len(frozen['protected_main_source']),
            'generation_dependencies_unchanged':len(frozen['files']),'pinned_dataset_files_unchanged':len(source['files']),
            'primary_generation':cost(metas,primary_ids),'parser_recovery_generation':cost(metas,extra_ids),'total_generation':cost(metas,set(metas)),
            'cost_by_variant_including_recovery':{k:cost(metas,v) for k,v in grouped.items()},
            'embedding_requests':len(embeddings),'embedding_reported_tokens':sum((x['meta'].get('usage') or {}).get('total_tokens',0) for x in embeddings),
            'embedding_unknown_usage':sum(not isinstance((x['meta'].get('usage') or {}).get('total_tokens'),int) for x in embeddings),
            'served_model_id_mismatches':0,'scope':'Software, persisted data, arithmetic and graph preservation. No independent semantic or answerability acceptance.'}
    dest=e.ROOT/'results';dest.mkdir(exist_ok=True)
    e.save(dest/'verification.json',report)
    for name in ('仓库调研.md','parser-compat-protocol.json'):
        shutil.copy2(e.ROOT/name,dest/name)
    # Keep raw CSVs untouched; the Git archive uses LF with identical field values.
    for path in dest.rglob('*.csv'):
        path.write_bytes(path.read_bytes().replace(b'\r\n',b'\n'))
    e.save(dest/'SHA256.json',{str(p.relative_to(dest)):e.digest(p) for p in sorted(dest.rglob('*')) if p.is_file() and p.name!='SHA256.json'})
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
