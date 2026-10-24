"""Independent live-model ablation; generating code never reads benchmark gold."""
from __future__ import annotations
import argparse,json,time,sys,traceback,hashlib,random
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from configparser import ConfigParser
from rdflib import Graph,Namespace
import study_core as core

ROOT=core.HERE;PROJECT=core.PROJECT;OLD=core.OLD;OUT=ROOT/'outputs'
pilot=core.legacy()
sys.path.insert(0,str(PROJECT/'本体构建/原版A复现实验'))
import reproduction as author
import cq4oe_a_baseline as upstream
from cq2linkml.schema import parse_fragment,check_fragment_semantics
from cq2linkml.merge import assemble
from cq2linkml.export import export_owl,export_owl_rdfxml
from cq2linkml.validate import validate_template
read=author.read;save=author.save


class BudgetStop(RuntimeError):pass


class QueueClient:
 def __init__(self,model,prefix,output=OUT):self.model=model;self.prefix=prefix;self.output=Path(output);self.counter=0;self.ids=[]
 def complete(self,prompt,max_tokens=12288,temperature=.1):
  self.counter+=1;logical=f'{self.prefix}__{self.counter:03d}'
  for attempt in range(2):
   if (self.output/'budget-stop.json').exists():raise BudgetStop('Dispatch stopped: see budget-stop.json')
   jid=logical+('_net1' if attempt else '');self.ids.append(jid)
   pending=self.output/'transport/pending'/f'{jid}.json';directory=self.output/'transport/requests'/jid
   if not pending.exists():save(pending,{'job_id':jid,'model':self.model,'prompt':prompt,'max_tokens':max_tokens,'temperature':temperature,'logical_job_id':logical,'network_attempt':attempt})
   deadline=time.monotonic()+420
   while time.monotonic()<deadline:
    if (self.output/'budget-stop.json').exists():raise BudgetStop('Dispatch stopped: see budget-stop.json')
    try:meta=read(directory/'meta.json')
    except FileNotFoundError:time.sleep(.12);continue
    if (meta.get('http_status') is None or meta.get('http_status') in {429,500,502,503,504}) and attempt==0:break
    if meta.get('http_status')!=200:raise RuntimeError(f'API failed {meta.get("http_status")}: {str(meta.get("error",""))[:300]}')
    if meta.get('finish_reason')!='stop':raise RuntimeError('Incomplete model response: '+str(meta.get('finish_reason')))
    response=read(directory/'response.json')
    if meta.get('served_model')!=self.model:raise RuntimeError('Served model mismatch')
    return response['choices'][0]['message']['content'],meta
   else:raise TimeoutError('Queue deadline; not silently resending an unknown request')
  raise TimeoutError('Network recovery exhausted')
 def invoke(self,prompt):return self.complete(prompt,max_tokens=4096 if self.prefix.endswith('-plan') else 12288)[0]


def object_json(raw):
 a,b=raw.find('{'),raw.rfind('}')
 if a<0 or b<=a:raise ValueError('Missing JSON object')
 return json.loads(raw[a:b+1])


def generate(client,prompt,directory,before=None):
 directory.mkdir(parents=True,exist_ok=True);(directory/'prompt.txt').write_text(prompt)
 errors=[]
 for attempt in range(2):
  request=prompt if not attempt else prompt+'\nCorrect only the invalid structure or preservation error. Return the same schema. Errors:\n'+'\n'.join(errors)+'\nPrevious output:\n'+raw
  raw,meta=client.complete(request);(directory/f'raw-{attempt+1}.txt').write_text(raw)
  fragment,errors=parse_fragment(raw)
  if fragment is not None and not errors:errors=check_fragment_semantics(fragment)
  if fragment is not None and not errors and before is not None:errors=core.ensure_additive(before,fragment.model_dump())
  save(directory/f'validation-{attempt+1}.json',{'errors':errors,'model':meta.get('served_model')})
  if fragment is not None and not errors:return fragment
 raise ValueError('Fragment validation failed: '+'; '.join(errors)[:1600])


def projection(im):
 props={c.id:[] for c in im.classes}
 # The existing IM does not retain multiplicity. This projection preserves its
 # declared identities/endpoints, without inventing a new cardinality claim.
 for p in im.object_properties:props[p.domain].append({'name':p.id,'range':p.range,'description':p.label or p.id,'multivalued':False,'decision_type':'modeling_choice'})
 for p in im.data_properties:props[p.domain].append({'name':p.id,'range':p.datatype,'description':p.label or p.id,'multivalued':False,'decision_type':'modeling_choice'})
 return {'competency_question':'All supplied competency questions','evidence_id':[],
  'classes':[{'name':c.id,'label_zh':c.bilingual.label_zh or '', 'description':c.definition or c.id,'attributes':props[c.id],'inverse_relations':[],'constraints':[],'is_query_only':c.is_query_only} for c in im.classes], 'unresolved':[]}


def emit(fragments,directory):
 path,im=assemble(fragments,directory,template_id='https://example.org/cq-planning-study',template_name='cq_planning_study')
 errors=validate_template(path)
 save(directory/'template-validation.json',{'errors':errors,'boundary':'Loadable schema, not semantic truth or SPIRES execution'})
 if errors:raise ValueError('LinkML template invalid: '+'; '.join(errors)[:1000])
 export_owl(im,file_path=directory/'ontology.ttl',language='en')
 export_owl_rdfxml(im,file_path=directory/'ontology.owl',language='en')
 g=Graph().parse(str(directory/'ontology.ttl'),format='turtle');canonical,info=core.canonicalize_graph(g)
 canonical.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle')
 save(directory/'canonicalization.json',info);save(directory/'projection.json',projection(im))
 save(directory/'fragments.json',[f.model_dump() for f in fragments])
 return {'class_count':len(im.classes),'object_property_count':len(im.object_properties),'data_property_count':len(im.data_properties),'template_valid':True,'unresolved_count':len(im.unresolved),'canonicalization':info}


def review_prompt(cqs,before,policy):
 goal=('For EACH competency question, identify the required class roles and property paths, map them to the draft, and state missing or unexpressible requirements.' if policy=='targeted' else 'Review the draft broadly for useful omissions and ontology quality improvements. Consider all input requirements, and propose general additions.')
 schema={'reviews':[{'cq_id':cqs[0]['id'],'status':'covered | missing | uncertain | not_expressible','requirements':[{'kind':'class | object_property | data_property','name':'English ID','domain':'when applicable','range':'when applicable','status':'covered | missing | uncertain','reason':'brief justification'}]}],'issues':[{'element':'English ID','reason':'brief concern','proposal':'additive suggestion'}]}
 return ('You are reviewing a draft domain ontology. '+goal+'\nOnly use the input requirements; no outside factual answers. '
  'Do not treat a keyword or source link as proof of complete answerability. Return one review for EVERY supplied CQ ID exactly once. '
  'Uncertainty must be explicit. Do not rename or delete existing IDs or change endpoints. Output JSON only.\nCQs:\n'+json.dumps(cqs,ensure_ascii=False)+'\nDRAFT:\n'+json.dumps(before,ensure_ascii=False)+'\nOUTPUT SCHEMA:\n'+json.dumps(schema,ensure_ascii=False))


def checked_review(client,cqs,before,policy,directory):
 prompt=review_prompt(cqs,before,policy);(directory/'check.prompt.txt').write_text(prompt);previous='';errors=[]
 for attempt in range(2):
  text=prompt if attempt==0 else prompt+'\nFix invalid JSON/CQ fields:\n'+str(errors)+'\nPrevious:\n'+previous
  previous,meta=client.complete(text,max_tokens=12288);(directory/f'check.raw-{attempt+1}.txt').write_text(previous)
  try:value=object_json(previous);errors=core.validate_review(value,[c['id'] for c in cqs])
  except Exception as exc:errors=[str(exc)]
  if not errors:save(directory/'review.json',value);return value
 raise ValueError('Review schema failed: '+str(errors))


def author_config(cqs,directory,plan_path):
 directory.mkdir(parents=True,exist_ok=True);(directory/'questions.txt').write_text('\n'.join(f"{c['id']}: {c['value']}" for c in cqs)+'\n')
 for key,relative in upstream.PROMPTS.items():(directory/f'{key}.prompt.txt').write_text(upstream.transfer_prompt((upstream.UPSTREAM/relative).read_text()))
 cfg=ConfigParser();cfg.add_section('Paths')
 for k,v in {'CQs_path':directory/'questions.txt','Concepts_and_relationships_prompt_path':directory/'concepts.prompt.txt','Concepts_and_relationships_save_path':plan_path,'Ontology_creation_prompt':directory/'ontology.prompt.txt','SOTAOntology_path':upstream.UPSTREAM/'SOTAOntologies/prov-o.owl','Created_onto_path':directory/'ontology.author.rdf'}.items():cfg.set('Paths',k,str(v))
 return cfg


def run_cell(cell,output=OUT,client_factory=None):
 output=Path(output);folder=output/'cells'/cell['cell_id'];folder.mkdir(parents=True,exist_ok=True)
 cqs=read(cell['cq_file']);cq_hash=hashlib.sha256(Path(cell['cq_file']).read_bytes()).hexdigest()
 client=lambda role:(client_factory(role) if client_factory else QueueClient(cell['model'],cell['cell_id']+'-'+role,output))
 results={}
 def stage(variant,operation):
  directory=folder/variant;directory.mkdir(exist_ok=True);runfile=directory/'run.json'
  if runfile.exists():results[variant]=read(runfile);return results[variant]
  record={**cell,'variant':variant,'strategy':variant,'output':str(directory),'cq_sha256':cq_hash,'state':'failed','request_ids':[]}
  try:record.update(operation(directory));record['state']='success'
  except Exception as exc:
   record['error']=f'{type(exc).__name__}: {str(exc)[:1600]}'
   (directory/'error.txt').write_text(traceback.format_exc())
  save(runfile,record);results[variant]=record;return record
 plan_dir=folder/'plan';plan_dir.mkdir(exist_ok=True);plan_file=plan_dir/'concepts.raw.txt';plan_client=client('plan');plan_ids=[];plan_error=None
 try:
  if not (plan_dir/'status.json').exists():
   cfg=author_config(cqs,plan_dir,plan_file)
   helpers=author.load_functions('Code/mixtral/helper_functions.py',['load_cqs','read_txt','get_base_onto_class'],{'Graph':Graph,'Namespace':Namespace})
   fn=author.load_functions('Code/mixtral/Concepts_relations_generate.py',['Concepts_relations_generate'],{**helpers,'llm':plan_client,'PromptTemplate':author.PromptTemplate})['Concepts_relations_generate']
   fn(cfg)
   if len(plan_file.read_text().strip())<8:raise ValueError('Empty global planning output')
   save(plan_dir/'status.json',{'state':'success','request_ids':plan_client.ids})
  status=read(plan_dir/'status.json')
  if status['state']!='success':raise RuntimeError(status.get('error','Saved plan failed'))
  plan_ids=status['request_ids'];plan=plan_file.read_text()
 except Exception as exc:plan_error=str(exc);plan='';save(plan_dir/'status.json',{'state':'failed','error':plan_error,'request_ids':plan_client.ids})
 order=['all_direct','cq_direct','all_planned','cq_planned','all_coverage'];random.Random(cell['cell_id']).shuffle(order)
 for variant in order:
  def build(directory,variant=variant):
   planned=variant in {'all_planned','cq_planned'}
   if planned and plan_error:raise RuntimeError('Global plan unavailable: '+plan_error)
   llm=client(variant);fragments=[];focuses=cqs if variant.startswith('cq_') else [None]
   try:
    for i,focus in enumerate(focuses):fragments.append(generate(llm,core.generation_prompt(cqs,focus,plan if planned else None,variant=='all_coverage'),directory/f'fragment-{i:03d}'))
    return {**emit(fragments,directory),'request_ids':(plan_ids if planned else [])+llm.ids,'shared_plan':planned}
   finally:save(directory/'attempts.json',{'request_ids':llm.ids,'plan_request_ids':plan_ids if planned else []})
  stage(variant,build)
 for variant,source,policy in [('all_planned_targeted','all_planned','targeted'),('cq_planned_targeted','cq_planned','targeted'),('all_planned_review','all_planned','generic')]:
  def repair(directory,source=source,policy=policy,variant=variant):
   base=results[source]
   if base['state']!='success':raise RuntimeError('Initial ontology unavailable: '+source)
   before=read(Path(base['output'])/'projection.json');checker=client(variant+'-check');patcher=client(variant+'-patch')
   try:
    review=checked_review(checker,cqs,before,policy,directory)
    prompt=core.generation_prompt(cqs,plan=plan)+'\nCURRENT DRAFT (preserve every class ID and existing property name, domain, range, and multivalued value):\n'+json.dumps(before,ensure_ascii=False)+'\nREVIEW CANDIDATES (fallible suggestions, not gold):\n'+json.dumps(review,ensure_ascii=False)
    prompt+='\nReturn a complete JSON ontology in the original schema. Only add justified missing classes/properties needed by the CQs. Do not delete or rename anything; do not change existing property ranges/multiplicity. Keep uncertain suggestions unresolved. No instance answers or fabricated evidence.'
    frag=generate(patcher,prompt,directory/'patch',before)
    return {**emit([frag],directory),'request_ids':base['request_ids']+checker.ids+patcher.ids,'source_variant':source,'review_policy':policy,'additive_preservation_passed':True}
   finally:save(directory/'attempts.json',{'request_ids':checker.ids+patcher.ids,'dependency_request_ids':base.get('request_ids',[])})
  stage(variant,repair)
 def make_author(directory):
  if plan_error:raise RuntimeError('Shared plan unavailable')
  llm=client('author');cfg=author_config(cqs,directory,plan_file)
  helpers=author.load_functions('Code/mixtral/helper_functions.py',['load_cqs','read_txt','get_base_onto_class'],{'Graph':Graph,'Namespace':Namespace})
  fn=author.load_functions('Code/mixtral/Ontology_creation.py',['Ontology_creation'],{**helpers,'llm':llm,'PromptTemplate':author.PromptTemplate})['Ontology_creation']
  try:
   fn(cfg);decoded=upstream.decode_ontology((directory/'ontology.author.rdf').read_text(),directory)
   if not decoded['success']:raise ValueError('Author RDF parsing failed')
   g=Graph().parse(str(directory/'ontology.ttl'),format='turtle');h,info=core.canonicalize_graph(g);h.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle');save(directory/'canonicalization.json',info)
   return {**decoded,'request_ids':plan_ids+llm.ids,'shared_plan':True,'template_valid':None}
  finally:save(directory/'attempts.json',{'request_ids':llm.ids,'plan_request_ids':plan_ids})
 stage('A_shared_plan',make_author)
 save(folder/'cell.json',{'cell':cell,'results':{k:v['state'] for k,v in results.items()}})
 return results


def collect(output=OUT):
 output=Path(output);rows=[]
 for cell in core.make_cells():
  for variant in core.VARIANTS:
   p=output/'cells'/cell['cell_id']/variant/'run.json'
   if p.exists():rows.append(read(p))
 save(output/'analysis/ontology_runs.json',rows);return rows


def run(pilot_only=False):
 OUT.mkdir(parents=True,exist_ok=True);cells=[c for c in core.make_cells() if not pilot_only or c['repeat']==1 and c['domain'] in {'wine','awo'}]
 save(OUT/'design.json',core.make_cells())
 with ThreadPoolExecutor(max_workers=6) as pool:
  for future in as_completed([pool.submit(run_cell,c) for c in cells]):
   values=future.result();first=next(iter(values.values()));print(first['cell_id'],{k:v['state'] for k,v in values.items()},flush=True)
 rows=collect();print(json.dumps({'recorded':len(rows),'successful':sum(r['state']=='success' for r in rows)},ensure_ascii=False))


if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('action',choices=['run','collect']);p.add_argument('--pilot',action='store_true');a=p.parse_args()
 if a.action=='run':run(a.pilot)
 else:print(json.dumps({'runs':len(collect())}))

