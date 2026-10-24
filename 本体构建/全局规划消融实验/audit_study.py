"""Independent artifact/cost/identity verification; never calls a model."""
import argparse,hashlib,json,statistics
from pathlib import Path
from collections import Counter,defaultdict
from rdflib import Graph,RDF,RDFS,OWL
import study_core as core
import evaluate_study as evaluation
OUT=core.HERE/'outputs';read=evaluation.read;save=evaluation.save


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_scored_coverage(rows,scored):
 fields=('cohort','model','domain','repeat','variant')
 expected={tuple(r[k] for k in fields)+(v,) for r in rows for v in ('original','canonical')}
 actual=[tuple(r[k] for k in fields)+(r['representation'],) for r in scored]
 assert len(actual)==len(set(actual)), 'Duplicate evaluated rows'
 assert set(actual)==expected, 'Stale, missing or unexpected evaluated rows'
 return len(actual)


def request_ids(row):
 ids=set(row.get('request_ids') or []);directory=Path(row['output'])
 p=directory/'attempts.json'
 if p.exists():
  data=read(p)
  for k in ('request_ids','plan_request_ids','dependency_request_ids'):ids.update(data.get(k,[]))
 mapping={'all_planned_targeted':'all_planned','cq_planned_targeted':'cq_planned','all_planned_review':'all_planned'}
 source=mapping.get(row['variant'])
 if source:
  p=directory.parent/source/'run.json'
  if p.exists():ids.update(request_ids(read(p)))
 return ids


def run(require_full=False):
 rows=evaluation.rows();live=[x for x in rows if x['cohort']=='live'];scored=read(OUT/'analysis/evaluated_runs.json');summary=read(OUT/'analysis/summary.json')['summary']
 expected={(c['model'],c['domain'],c['repeat'],v) for c in core.make_cells() for v in core.VARIANTS+('all_reflection_control',)}
 keys=[(r['model'],r['domain'],r['repeat'],r['variant']) for r in live]
 duplicates=[list(k) for k,n in Counter(keys).items() if n>1];missing=[list(k) for k in sorted(expected-set(keys))]
 if require_full:assert not missing and len(live)==360
 assert not duplicates
 verify_scored_coverage(rows,scored)
 if require_full:
  assert len(scored)==936
  assert len(summary)==52 and all(g['full_six_domain_three_repeat'] for g in summary)
 assert all(all(r[k]==0 for k in evaluation.METRICS) for r in scored if r['state']!='success')
 checked=0
 for group in summary:
  values=[r for r in scored if all(r[k]==group[k] for k in ['cohort','model','variant','representation'])]
  for m in evaluation.METRICS:
   by_repeat=defaultdict(list)
   for r in values:by_repeat[r['repeat']].append(r[m])
   means=[sum(a)/len(a) for a in by_repeat.values()]
   assert abs(sum(means)/len(means)-group[m]['mean'])<1e-12
   if len(means)>1:assert abs(statistics.stdev(means)-group[m]['sd'])<1e-12
   checked+=1
 policies=[];repair_audits=[]
 for r in rows:
  p=Path(r['output'])
  if r['state']!='success':continue
  a=Graph().parse(str(p/'ontology.ttl'),format='turtle');b=Graph().parse(str(p/'ontology.canonical.ttl'),format='turtle')
  assert {t for t in a if t[1]!=RDFS.label}=={t for t in b if t[1]!=RDFS.label}
  policies.append({'cohort':r['cohort'],'model':r['model'],'domain':r['domain'],'repeat':r['repeat'],'variant':r['variant'],'non_label_triples_unchanged':True})
  if r.get('source_variant'):
   before=read(p.parent/r['source_variant']/'projection.json');after=read(p/'projection.json');errs=core.ensure_additive(before,after);assert not errs,errs
   original=Graph().parse(str(p.parent/r['source_variant']/'ontology.ttl'),format='turtle')
   semantic_predicates={RDF.type,RDFS.domain,RDFS.range,RDFS.subClassOf,OWL.inverseOf,OWL.equivalentClass,OWL.disjointWith}
   lost=set(t for t in original if t[1] in semantic_predicates)-set(a)
   bc,ba=core.signatures(before);ac,aa=core.signatures(after)
   repair_audits.append({'model':r['model'],'domain':r['domain'],'repeat':r['repeat'],'variant':r['variant'],'added_class_ids':sorted(ac-bc),'added_property_signatures':[list(x) for x in sorted(aa-ba)],'preserved_ids_and_endpoints':True,'other_semantic_triples_lost':[[str(x) for x in t] for t in sorted(lost,key=str)]})
 snapshot=read(core.HERE/'snapshots/protected-source.json')
 changed=[n for n,h in snapshot['files'].items() if not (Path(snapshot['root'])/n).exists() or sha(Path(snapshot['root'])/n)!=h]
 assert not changed,changed
 reports=read(core.PROJECT/'reports/group-meeting/archives/2026-10-24-baseline-v1.json')
 report_changes=[n for n,v in reports['report_files'].items() if not (core.PROJECT/n).exists() or sha(core.PROJECT/n)!=v['sha256']]
 assert not report_changes,report_changes
 upstream=read(core.PROJECT/'本体构建/原版A复现实验/source-manifest.json')
 upstream_root=core.PROJECT/'本体构建/原版A复现实验/upstream'
 upstream_changes=[n for n,h in upstream['files'].items() if not (upstream_root/n).exists() or sha(upstream_root/n)!=h]
 assert not upstream_changes,upstream_changes
 total,req=evaluation.usage();costs=[]
 for model in core.MODELS.values():
  for variant in core.VARIANTS+('all_reflection_control',):
   selected=[r for r in live if r['model']==model and r['variant']==variant]
   if not selected:continue
   logical=[]
   for r in selected:
    ids=request_ids(r);items=[req[i] for i in ids if i in req]
    logical.append({'domain':r['domain'],'repeat':r['repeat'],'requests':len(items),'known_tokens':sum(x['tokens'] or 0 for x in items),'usage_unknown':sum(x['tokens'] is None for x in items)})
   costs.append({'model':model,'variant':variant,'attempts':len(selected),'mean_known_tokens':statistics.mean(x['known_tokens'] for x in logical),'mean_requests':statistics.mean(x['requests'] for x in logical),'usage_unknown':sum(x['usage_unknown'] for x in logical),'per_run':logical})
 mismatches=[x for x in total['served_models'] if x['requested']!=x['served']];assert not mismatches
 result={'status':'pass','complete_360_live_states':not missing,'live_states':len(live),'historical_states':sum(r['cohort']=='historical' for r in rows),'scored_rows':len(scored),'missing_states':missing,'duplicate_states':duplicates,'summary_metric_cells_independently_recomputed':checked,'canonical_graphs_verified':len(policies),'repair_preservations_verified':len(repair_audits),'repairs_with_other_semantic_losses':sum(bool(x['other_semantic_triples_lost']) for x in repair_audits),'protected_current_files':len(snapshot['files']),'current_source_changed':changed,'original_report_files_checked':len(reports['report_files']),'original_reports_changed':report_changes,'upstream_files_checked':len(upstream['files']),'upstream_changed':upstream_changes,'state_counts':dict(Counter(r['state'] for r in live)),'served_model_mismatches':mismatches,'cost':total,'per_variant_logical_costs':costs}
 save(OUT/'analysis/final-verification.json',result);save(OUT/'analysis/repair-structure-audit.json',repair_audits)
 print(json.dumps({k:v for k,v in result.items() if k not in {'per_variant_logical_costs','missing_states'}},ensure_ascii=False))
 return result


if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--require-full',action='store_true');a=p.parse_args();run(a.require_full)
