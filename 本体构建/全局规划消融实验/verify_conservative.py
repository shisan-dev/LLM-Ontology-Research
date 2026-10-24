"""Independently read persisted candidate graphs, scores, summaries and costs."""
import statistics,json
from pathlib import Path
from rdflib import Graph,RDF,RDFS,OWL,URIRef,Literal
import study_core as core
import evaluate_study as e
import audit_study as a
import conservative_fusion as f


def run():
 rows=[r for r in e.rows() if r['cohort']=='live'];index={(r['model'],r['domain'],r['repeat'],r['variant']):r for r in rows}
 baseline={(r['model'],r['domain'],r['repeat'],r['variant'],r['representation']):r for r in e.read(e.OUT/'analysis/evaluated_runs.json') if r['cohort']=='live'}
 total_usage,requests=e.usage();assert total_usage['generation_attempts']==1880
 graph_count=0;costs=[]
 for base,filename,root in [('all_direct','conservative-results.json','conservative'),('cq_direct','conservative-cq-results.json','conservative-per-cq')]:
  data=e.read(e.OUT/'analysis'/filename);assert data['states']==108 and data['evaluated_rows']==216
  expected={(c['model'],c['domain'],c['repeat'],d,v) for c in core.make_cells() for d in f.DONORS for v in ('original','canonical')}
  keys=[(r['model'],r['domain'],r['repeat'],r['variant'],r['representation']) for r in data['per_run']];assert len(keys)==len(set(keys)) and set(keys)==expected
  for r in data['per_run']:
   old=baseline[r['model'],r['domain'],r['repeat'],base,r['representation']]
   assert all(abs(r[m]-old[m])<1e-12 for m in ('class_precision','class_recall','class_f1'))
  for summary in data['summary']:
   selected=[r for r in data['per_run'] if r['model']==summary['model'] and r['variant']==summary['variant'] and r['representation']==summary['representation']]
   for metric in e.METRICS:
    means=[statistics.mean(r[metric] for r in selected if r['repeat']==i) for i in (1,2,3)]
    assert abs(statistics.mean(means)-summary[metric]['mean'])<1e-12
    assert abs(statistics.stdev(means)-summary[metric]['sd'])<1e-12
  for cell in core.make_cells():
   b=index[cell['model'],cell['domain'],cell['repeat'],base];bp=Path(b['output']);original=Graph().parse(str(bp/'ontology.ttl'),format='turtle');classes=set(original.subjects(RDF.type,OWL.Class))
   for donor in f.DONORS:
    path=e.OUT/root/cell['cell_id']/donor;metadata=e.read(path/'assembly-audit.json');current=Graph().parse(str(path/'ontology.ttl'),format='turtle')
    assert a.sha(bp/'ontology.ttl')==metadata['base_sha256']
    assert a.sha(Path(metadata['donor_output'])/'ontology.ttl')==metadata['donor_sha256']
    assert set(original)<=set(current) and set(current.subjects(RDF.type,OWL.Class))==classes
    assert a.non_label_isomorphic(current,Graph().parse(str(path/'ontology.canonical.ttl'),format='turtle'))
    for prop in metadata['accepted']:
     kind,domain,name=prop['identity'];uri=URIRef(prop['export_uri']);target=f.NS[prop['range']] if kind=='object_properties' else f.DT[prop['range']]
     assert f.NS[domain] in classes and (kind!='object_properties' or target in classes)
     assert (uri,RDFS.domain,f.NS[domain]) in current and (uri,RDFS.range,target) in current
     assert (uri,RDFS.label,Literal(name,lang='en')) in current
    graph_count+=1
  for model in core.MODELS.values():
   for donor in f.DONORS:
    selected=[c for c in core.make_cells() if c['model']==model];counts=[];tokens=[]
    for c in selected:
     ids=a.request_ids(index[model,c['domain'],c['repeat'],base])|a.request_ids(index[model,c['domain'],c['repeat'],donor]);items=[requests[i] for i in ids];counts.append(len(items));tokens.append(sum(x['tokens'] or 0 for x in items))
    costs.append({'base':base,'donor':donor,'model':model,'mean_logical_generation_requests':statistics.mean(counts),'mean_reported_tokens':statistics.mean(tokens)})
 assert graph_count==216
 result={'status':'pass','derived_graphs':graph_count,'scored_rows':432,'all_base_triples_and_class_scores_preserved':True,'additional_generation_requests':0,'physical_generation_requests_still':total_usage['generation_attempts'],'cost_scope':'End-to-end candidate requires base plus donor generations; cached replay is not a free production method','logical_generation_costs':costs,'scope':'Post-hoc development, not independent blind validation'}
 e.save(e.OUT/'analysis/conservative-verification.json',result);print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':run()
