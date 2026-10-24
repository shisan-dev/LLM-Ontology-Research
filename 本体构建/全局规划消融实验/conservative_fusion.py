"""Post-hoc development experiment. No generation calls and no gold selection."""
import json,hashlib,contextlib,io
from pathlib import Path
from rdflib import Graph,Namespace,RDF,RDFS,OWL,Literal,XSD
import study_core as core
import evaluate_study as evaluation
OUT=core.HERE/'outputs';NS=Namespace('http://example.org/library/')
DT={'string':XSD.string,'integer':XSD.integer,'float':XSD.float,'double':XSD.double,'boolean':XSD.boolean,'date':XSD.date}
DONORS=('all_planned','all_planned_targeted','all_planned_review')


def combine(graph,base,donor):
 result=Graph()
 for prefix,ns in graph.namespaces():result.bind(prefix,ns)
 for t in graph:result.add(t)
 classes={c['id'] for c in base.get('classes',[])}
 existing={(kind,p['domain'],p['id']) for kind in ('object_properties','data_properties') for p in base.get(kind,[])}
 used={str(x)[len(str(NS)):] for t in graph for x in t if str(x).startswith(str(NS))};accepted=[];rejected=[]
 for kind in ('object_properties','data_properties'):
  for prop in sorted(donor.get(kind,[]),key=lambda p:(p['domain'],p['id'])):
   key=(kind,prop['domain'],prop['id']);target=prop.get('range') if kind=='object_properties' else prop.get('datatype','string')
   reason=None
   if key in existing:reason='existing_domain_scoped_identity_not_overwritten'
   elif prop['domain'] not in classes:reason='domain_not_in_base_classes'
   elif kind=='object_properties' and target not in classes:reason='range_not_in_base_classes'
   elif kind=='data_properties' and target not in DT:reason='unsupported_datatype'
   if reason:rejected.append({'identity':list(key),'reason':reason});continue
   name=prop['id'];candidate=name
   if candidate in used:candidate=('object' if kind=='object_properties' else 'data')+'.'+prop['domain']+'.'+name
   while candidate in used:candidate='property.'+candidate
   used.add(candidate);existing.add(key);uri=NS[candidate]
   result.add((uri,RDF.type,OWL.ObjectProperty if kind=='object_properties' else OWL.DatatypeProperty))
   result.add((uri,RDFS.domain,NS[prop['domain']]))
   result.add((uri,RDFS.range,NS[target] if kind=='object_properties' else DT[target]))
   result.add((uri,RDFS.label,Literal(name,lang='en')))
   accepted.append({'identity':list(key),'range':target,'export_uri':str(uri),'donor_source_cq_ids':prop.get('source_cq_ids',[]),'donor_evidence_ids':prop.get('evidence_ids',[])})
 assert set(graph)<=set(result)
 assert set(graph.subjects(RDF.type,OWL.Class))==set(result.subjects(RDF.type,OWL.Class))
 return result,{'accepted':accepted,'rejected':rejected,'all_base_triples_preserved':True,'class_uris_and_labels_unchanged':True,'scope':'RDF property additions only; not full LinkML/OWL axiom merge'}


def run(base_variant='all_direct'):
 read=evaluation.read;save=evaluation.save;root=OUT/('conservative' if base_variant=='all_direct' else 'conservative-per-cq');root.mkdir(exist_ok=True)
 rows=[r for r in evaluation.rows() if r['cohort']=='live'];index={(r['model'],r['domain'],r['repeat'],r['variant']):r for r in rows}
 cache=read(OUT/'evaluation/embedding-cache.json')['vectors'];cm,pm=evaluation.official.configure(cache);gold=evaluation.gold_files()
 baseline={(r['model'],r['domain'],r['repeat'],r['representation']):r for r in read(OUT/'analysis/evaluated_runs.json') if r['cohort']=='live' and r['variant']==base_variant}
 scored=[];audits=[]
 for cell in core.make_cells():
  b=index[cell['model'],cell['domain'],cell['repeat'],base_variant];bp=Path(b['output']);base=read(bp/'stage_merge/intermediate_model.json');graph=Graph().parse(str(bp/'ontology.ttl'),format='turtle')
  for donor in DONORS:
   d=index[cell['model'],cell['domain'],cell['repeat'],donor];dp=Path(d['output']);directory=root/cell['cell_id']/donor;directory.mkdir(parents=True,exist_ok=True)
   assert b['state']==d['state']=='success'
   result,audit=combine(graph,base,read(dp/'stage_merge/intermediate_model.json'))
   audit.update({**{k:cell[k] for k in ('cell_id','model','domain','repeat')},'donor':donor,'base_output':str(bp),'donor_output':str(dp),'base_sha256':hashlib.sha256((bp/'ontology.ttl').read_bytes()).hexdigest(),'donor_sha256':hashlib.sha256((dp/'ontology.ttl').read_bytes()).hexdigest()})
   result.serialize(destination=str(directory/'ontology.ttl'),format='turtle');other,policy=core.canonicalize_graph(result);other.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle');save(directory/'assembly-audit.json',audit);audits.append(audit)
   with contextlib.redirect_stdout(io.StringIO()):
    for representation,filename in [('original','ontology.ttl'),('canonical','ontology.canonical.ttl')]:
     aligned=evaluation.calculate(directory/filename,gold[cell['domain']]/filename,cm,pm);save(directory/f'evaluation-{representation}.json',aligned)
     record={'cohort':'conservative_development','model':cell['model'],'domain':cell['domain'],'repeat':cell['repeat'],'variant':donor,'representation':representation,'state':'success'}
     record.update({f'{kind}_{m}':aligned[f'{kind}_score'][m] for kind in ('class','property') for m in ('precision','recall','f1')})
     old=baseline[cell['model'],cell['domain'],cell['repeat'],representation]
     assert all(abs(record[m]-old[m])<1e-12 for m in ('class_precision','class_recall','class_f1'))
     record['property_f1_delta']=record['property_f1']-old['property_f1'];scored.append(record)
 assert len(audits)==108 and len(scored)==216
 summary=evaluation.aggregate(scored);save(OUT/'analysis'/('conservative-results.json' if base_variant=='all_direct' else 'conservative-cq-results.json'),{'scope':'Post-hoc development; not blind test; original E06 untouched','baseline_variant':base_variant,'additional_generation_requests':0,'states':len(audits),'evaluated_rows':len(scored),'summary':summary,'per_run':scored,'audit':audits})
 print(json.dumps({'states':len(audits),'evaluated_rows':len(scored),'base_graph_and_class_scores_preserved':True,'summary':[{'model':r['model'],'donor':r['variant'],'class_f1':r['class_f1']['mean'],'property_f1':r['property_f1']['mean']} for r in summary if r['representation']=='original']},ensure_ascii=False))


if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser();p.add_argument('--base',choices=['all_direct','cq_direct'],default='all_direct');run(p.parse_args().base)
