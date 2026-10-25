"""Independently verify persisted results, then archive compact research evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import statistics

from rdflib import Graph, RDF, RDFS, OWL, URIRef
from rdflib.compare import isomorphic

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs'


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    planned = read(OUT / 'planned-cells.json')
    protocol = read(ROOT / 'protocol.json')
    runs = [read(p) for p in sorted((OUT / 'cells').glob('*/*/run.json'))]
    expected = {(c['cell_id'], v) for c in planned for v in protocol['variants']}
    counts = Counter((r['cell_id'], r['variant']) for r in runs)
    assert set(counts) == expected and all(n == 1 for n in counts.values()), 'Incomplete/duplicate generation states'
    scored = read(OUT / 'evaluation/scored.json')
    scored_keys = Counter((r['cell_id'], r['variant'], r['representation']) for r in scored)
    assert set(scored_keys) == {(c,v,w) for c,v in expected for w in ('original','canonical')}
    assert all(n == 1 for n in scored_keys.values()), 'Duplicate scored rows'
    summaries = read(OUT / 'evaluation/summary.json')
    groups = defaultdict(list)
    for row in scored:
        groups[(row['model'],row['variant'],row['representation'])].append(row)
        if row['state'] != 'success':
            assert all(row[k] == 0 for k in ('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1'))
    for summary in summaries:
        group = groups[(summary['model'],summary['variant'],summary['representation'])]
        assert summary['total'] == len(group)
        for metric in ('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1'):
            repeated = defaultdict(list)
            for row in group:
                repeated[row['repeat']].append(row[metric])
            assert abs(summary[metric+'_mean'] - statistics.mean(statistics.mean(v) for v in repeated.values())) < 1e-12
    frozen = read(OUT / 'frozen-inputs.json')
    for collection in ('files','protected_main_source'):
        for path, digest in frozen[collection].items():
            assert sha(Path(path)) == digest, 'Protected source changed: ' + path
    source_root = Path('/Users/a1/LLM-Ontology-Research/.planning/2026-10-24-public-benchmarks')
    manifest = read(source_root/'cq4oe-source-manifest.json')
    assert manifest['commit'] == protocol['dataset_commit']
    for item in manifest['files']:
        assert sha(source_root/'sources/cq4oe'/item['path']) == item['sha256']
    preserved = 0
    additions = Counter()
    rejections = Counter()
    for row in runs:
        if row['state'] != 'success' or not row['variant'].startswith('requirements_'):
            continue
        directory = Path(row['output'])
        base = directory.parent / 'requirements'
        before, after = read(base/'fragments.json'), read(directory/'fragments.json')
        assert after[:len(before)] == before, 'Original fragment/evidence changed'
        before_g = Graph().parse(str(base/'ontology.ttl'), format='turtle')
        after_g = Graph().parse(str(directory/'ontology.ttl'), format='turtle')
        assert set(before_g) <= set(after_g), 'Original RDF changed'
        audit = read(directory/'patch-audit.json')
        additions.update(x['kind'] for x in audit['accepted'])
        rejections.update(x['reason'] for x in audit['rejected'])
        preserved += 1
    metas = [read(p) for p in (OUT/'transport/requests').glob('*/meta.json') if (p.parent/'request.json').exists()]
    mismatch = [m for m in metas if m.get('http_status') == 200 and m.get('served_model') != m.get('requested_model')]
    assert not mismatch, 'Unexpected served model ID'
    fusion = read(OUT/'evaluation/fusion_replay.json')
    assert fusion['derived_graphs']==len(planned)*6 and len(fusion['per_run'])==len(planned)*12
    baseline = {(r['cell_id'],r['variant'],r['representation']):r for r in scored}
    fusion_keys = Counter((r['cell_id'],r['variant'],r['representation']) for r in fusion['per_run'])
    assert len(fusion_keys)==len(fusion['per_run']) and all(n==1 for n in fusion_keys.values())
    for diagnostic in (fusion, read(OUT/'evaluation/identifier_diagnostic.json')):
        diagnostic_groups = defaultdict(list)
        for row in diagnostic['per_run']:
            diagnostic_groups[(row['model'], row['variant'], row['representation'])].append(row)
        for summary in diagnostic['summary']:
            group = diagnostic_groups[(summary['model'], summary['variant'], summary['representation'])]
            assert summary['total'] == len(group)
            for metric in ('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1'):
                repeated = defaultdict(list)
                for row in group:
                    repeated[row['repeat']].append(row[metric])
                assert abs(summary[metric+'_mean'] - statistics.mean(statistics.mean(v) for v in repeated.values())) < 1e-12
    for row in fusion['per_run']:
        old = baseline[row['cell_id'],row['base_variant'],row['representation']]
        assert all(abs(row[k]-old[k])<1e-12 for k in ('class_precision','class_recall','class_f1'))
    for row in [r for r in fusion['per_run'] if r['representation']=='original']:
        directory = Path(row['output'])
        original = next(r for r in runs if r['cell_id']==row['cell_id'] and r['variant']==row['base_variant'])
        graph = Graph().parse(str(directory/'ontology.ttl'),format='turtle')
        base = Graph().parse(str(Path(original['output'])/'ontology.ttl'),format='turtle')
        assert set(base)<=set(graph) and set(base.subjects(RDF.type,OWL.Class))==set(graph.subjects(RDF.type,OWL.Class))
        audit = read(directory/'assembly-audit.json')
        assert sha(Path(original['output'])/'ontology.ttl')==audit['base_sha256']
        for added in audit['accepted']:
            uri=URIRef(added['export_uri'])
            domain=URIRef('http://example.org/library/'+added['identity'][1])
            assert (uri,RDFS.domain,domain) in graph and domain in set(base.subjects(RDF.type,OWL.Class))
    identifier = read(OUT/'evaluation/identifier_diagnostic.json')
    assert identifier['source_export_sha256'] == sha(ROOT.parents[1]/'cq2linkml/cq2linkml/export.py')
    identifier_keys = Counter((r['cell_id'],r['variant']) for r in identifier['per_run'])
    assert set(identifier_keys) == expected and all(n == 1 for n in identifier_keys.values())
    identifier_preserved = 0
    for row in identifier['per_run']:
        if row['state'] != 'success':
            assert all(row[k] == 0 for k in ('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1'))
            continue
        directory = Path(row['output'])
        original = Graph().parse(str(directory/'ontology.ttl'), format='turtle')
        view = Graph().parse(str(directory/'prediction_identifier.ttl'), format='turtle')
        # Reparsing Turtle allocates fresh anonymous-node IDs in original A.
        # Isomorphism preserves URI identities while allowing anonymous renaming.
        original.remove((None, RDFS.label, None))
        view.remove((None, RDFS.label, None))
        assert isomorphic(original, view)
        identifier_preserved += 1
    assert identifier_preserved == identifier['non_label_graphs_preserved']
    verification = {'states':len(runs),'successful':sum(r['state']=='success' for r in runs),
                    'scored_rows':len(scored),'summary_groups':len(summaries),
                    'successful_repairs_preserved':preserved,'accepted_additions':dict(additions),
                    'quarantined_candidates':dict(rejections),'served_model_mismatches':0,
                    'generation_files_unchanged':len(frozen['files']),
                    'main_source_files_unchanged':len(frozen['protected_main_source']),
                    'pinned_benchmark_files_unchanged':len(manifest['files']),
                    'fusion_derived_graphs_preserved':fusion['derived_graphs'],
                    'fusion_class_scores_unchanged':True,
                    'identifier_non_label_graphs_preserved':identifier_preserved,
                    'supplementary_summary_arithmetic_verified':True,
                    'failures':[{'cell_id':r['cell_id'],'variant':r['variant'],'error':r.get('error')} for r in runs if r['state']!='success'],
                    'scope':'Persisted structure and score arithmetic; no independent semantic validation.'}
    destination = ROOT / 'results'
    destination.mkdir(exist_ok=True)
    for name in ('results.csv','summary.json','report.json','结果解读.md','strict_class_diagnostic.json','fusion_replay.json','identifier_diagnostic.json','evaluation-config.json'):
        shutil.copy2(OUT/'evaluation'/name, destination/name)
    for name in ('protocol.json','验证记录.md','样例观察.md','结论与下一步.md'):
        shutil.copy2(ROOT/name, destination/name)
    (destination/'verification.json').write_text(json.dumps(verification, ensure_ascii=False, indent=2)+'\n')
    (destination/'SHA256.json').write_text(json.dumps({p.name:sha(p) for p in sorted(destination.iterdir())
                                                     if p.is_file() and p.name!='SHA256.json'}, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(verification, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
