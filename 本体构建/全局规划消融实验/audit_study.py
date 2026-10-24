"""Independent artifact/cost/identity verification; never calls a model."""
import argparse,hashlib,json,statistics,re,contextlib,io
from pathlib import Path
from collections import Counter,defaultdict
from rdflib import Graph,RDF,RDFS,OWL,URIRef
from rdflib.compare import isomorphic
import study_core as core
import evaluate_study as evaluation
OUT=core.HERE/'outputs';read=evaluation.read;save=evaluation.save


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def non_label_isomorphic(a,b):
 left=Graph();right=Graph()
 for triple in a:
  if triple[1]!=RDFS.label:left.add(triple)
 for triple in b:
  if triple[1]!=RDFS.label:right.add(triple)
 return isomorphic(left,right)


def export_migrations(before,after):
 # Diagnose the existing exporter's collision policy without rewriting any
 # scored graph or treating different domains as equivalent properties.
 from cq2linkml.schema import IntermediateModel
 from cq2linkml.property_identity import export_property_ids
 from cq2linkml.export import DEFAULT_BASE
 old=export_property_ids(IntermediateModel.model_validate(before));new=export_property_ids(IntermediateModel.model_validate(after))
 return [{'kind':k[0],'domain':k[1],'name':k[2],'old_uri':DEFAULT_BASE+v,'new_uri':DEFAULT_BASE+new[k]} for k,v in old.items() if k in new and new[k]!=v]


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
  # RDF parsers assign fresh blank-node IDs. Graph isomorphism permits only
  # those anonymous-node renamings; class/property URIs remain exact.
  assert non_label_isomorphic(a,b), str(p)
  policies.append({'cohort':r['cohort'],'model':r['model'],'domain':r['domain'],'repeat':r['repeat'],'variant':r['variant'],'non_label_triples_unchanged':True})
  if r.get('source_variant'):
   before=read(p.parent/r['source_variant']/'projection.json');after=read(p/'projection.json');errs=core.ensure_additive(before,after);assert not errs,errs
   original=Graph().parse(str(p.parent/r['source_variant']/'ontology.ttl'),format='turtle')
   semantic_predicates={RDF.type,RDFS.domain,RDFS.range,RDFS.subClassOf,OWL.inverseOf,OWL.equivalentClass,OWL.disjointWith}
   lost=set(t for t in original if t[1] in semantic_predicates)-set(a)
   before_im=read(p.parent/r['source_variant']/'stage_merge/intermediate_model.json');after_im=read(p/'stage_merge/intermediate_model.json')
   migrations=export_migrations(before_im,after_im)
   uri_map={URIRef(x['old_uri']):URIRef(x['new_uri']) for x in migrations}
   unexplained=[t for t in lost if tuple(uri_map.get(x,x) for x in t) not in a]
   bc,ba=core.signatures(before);ac,aa=core.signatures(after)
   repair_audits.append({'model':r['model'],'domain':r['domain'],'repeat':r['repeat'],'variant':r['variant'],'added_class_ids':sorted(ac-bc),'added_property_signatures':[list(x) for x in sorted(aa-ba)],'preserved_projected_ids_and_endpoints':True,'rdf_uri_stable_additive':not lost,'export_uri_migrations':migrations,'other_semantic_triples_lost':[[str(x) for x in t] for t in sorted(lost,key=str)],'unexplained_after_diagnostic_uri_mapping':[[str(x) for x in t] for t in sorted(unexplained,key=str)]})
   provenance=[]
   for kind in ('classes','object_properties','data_properties'):
    key=lambda x:(x.get('domain',''),x['id'])
    index={key(x):x for x in after_im.get(kind,[])}
    for entity in before_im.get(kind,[]):
     later=index.get(key(entity),{})
     for field in ('source_cq_ids','evidence_ids'):
      removed=set(entity.get(field,[]))-set(later.get(field,[]))
      if removed:provenance.append({'kind':kind,'domain':entity.get('domain'),'id':entity['id'],'field':field,'removed':sorted(removed)})
   repair_audits[-1]['provenance_entries_lost']=provenance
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
 benchmark=read(core.OLD/'cq4oe-source-manifest.json');benchmark_root=core.OLD/'sources/cq4oe'
 assert benchmark['commit']=='ded082853bf4e8d0a84070063c67c9f156654594'
 benchmark_changes=[x['path'] for x in benchmark['files'] if not (benchmark_root/x['path']).exists() or sha(benchmark_root/x['path'])!=x['sha256']]
 assert not benchmark_changes,benchmark_changes
 assert all(r['cq_sha256']==sha(r['cq_file']) for r in live)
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
 result={'status':'pass','complete_360_live_states':not missing,'live_states':len(live),'historical_states':sum(r['cohort']=='historical' for r in rows),'scored_rows':len(scored),'missing_states':missing,'duplicate_states':duplicates,'summary_metric_cells_independently_recomputed':checked,'canonical_graphs_verified':len(policies),'repair_preservations_verified':len(repair_audits),'repairs_with_other_semantic_losses':sum(bool(x['other_semantic_triples_lost']) for x in repair_audits),'repairs_with_export_uri_migrations':sum(bool(x['export_uri_migrations']) for x in repair_audits),'repairs_with_unexplained_semantic_loss':sum(bool(x['unexplained_after_diagnostic_uri_mapping']) for x in repair_audits),'protected_current_files':len(snapshot['files']),'current_source_changed':changed,'original_report_files_checked':len(reports['report_files']),'original_reports_changed':report_changes,'upstream_files_checked':len(upstream['files']),'upstream_changed':upstream_changes,'state_counts':dict(Counter(r['state'] for r in live)),'served_model_mismatches':mismatches,'cost':total,'per_variant_logical_costs':costs}
 result.update({'benchmark_commit':benchmark['commit'],'benchmark_files_verified':len(benchmark['files']),'benchmark_changed':benchmark_changes,'live_input_cq_hashes_verified':len(live)})
 result['repairs_with_provenance_loss']=sum(bool(x['provenance_entries_lost']) for x in repair_audits)
 cm,pm=evaluation.official.modules();label_audit=[]
 for r in live:
  if r['state']!='success':continue
  with contextlib.redirect_stdout(io.StringIO()):labels=cm.extract_classes(str(Path(r['output'])/'ontology.ttl'))
  label_audit.append({**{k:r[k] for k in ('model','variant','domain','repeat')},'classes_extracted':len(labels),'labels_with_han':sum(bool(re.search('[\u4e00-\u9fff]',x)) for x in labels)})
 save(OUT/'analysis/new-label-audit.json',label_audit)
 save(OUT/'analysis/final-verification.json',result);save(OUT/'analysis/repair-structure-audit.json',repair_audits)
 print(json.dumps({k:v for k,v in result.items() if k not in {'per_variant_logical_costs','missing_states'}},ensure_ascii=False))
 return result


if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--require-full',action='store_true');a=p.parse_args();run(a.require_full)
