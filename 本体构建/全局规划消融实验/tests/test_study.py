from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
from rdflib import Graph,Namespace,RDF,RDFS,OWL,Literal
import study_core as s


def fragment(classes=('Student','Course'), prop_range='Course'):
 return {'classes':[{'name':n,'attributes':([{'name':'enrolls','range':prop_range,'multivalued':False}] if n=='Student' else [])} for n in classes]}


def test_factorial_cells_have_no_gold_and_fixed_repeats():
 cells=s.make_cells()
 assert len(cells)==36
 assert {(x['tag'],x['repeat'],x['domain']) for x in cells}.__len__()==36
 assert all('gold' not in str(x).lower() for x in cells)
 assert set(s.VARIANTS)=={'all_direct','cq_direct','all_planned','cq_planned','all_coverage','all_planned_targeted','cq_planned_targeted','all_planned_review','A_shared_plan'}


def test_planning_appends_context_without_changing_base_prompt():
 cqs=[{'id':'CQ1','value':'Which courses do students take?'}]
 base=s.generation_prompt(cqs)
 planned=s.generation_prompt(cqs,plan='Concepts: Student, Course')
 assert planned.startswith(base)
 assert 'Concepts: Student, Course' in planned
 assert 'GLOBAL PLANNING CANDIDATES' not in base
 covered=s.generation_prompt(cqs,coverage=True)
 assert covered.replace(s.COVERAGE_INSTRUCTION,s.MINIMAL_INSTRUCTION,1)==base


def test_additive_patch_accepts_new_class_and_property():
 old=fragment();new=fragment(classes=('Student','Course','Teacher'))
 new['classes'][2]['attributes']=[{'name':'teaches','range':'Course','multivalued':False}]
 assert s.ensure_additive(old,new)==[]


def test_additive_patch_rejects_identity_loss_and_endpoint_change():
 assert s.ensure_additive(fragment(),fragment(classes=('Learner','Course')))
 assert s.ensure_additive(fragment(),fragment(prop_range='Student'))


def test_canonical_labels_do_not_rewrite_identities_or_endpoints():
 g=Graph();n=Namespace('http://example.org/')
 for c in ['Student','Teacher']:g.add((n[c],RDF.type,OWL.Class))
 for c in ['Student','Teacher']:
  p=n['data.'+c+'.name'];g.add((p,RDF.type,OWL.DatatypeProperty));g.add((p,RDFS.domain,n[c]));g.add((p,RDFS.label,Literal('名称',lang='zh')))
 g.add((n.Student,RDFS.label,Literal('学生',lang='zh')))
 before=set(g)
 h,meta=s.canonicalize_graph(g)
 assert set(g)==before
 assert {(a,b,c) for a,b,c in h if b!=RDFS.label}=={(a,b,c) for a,b,c in g if b!=RDFS.label}
 assert str(h.value(n.Student,RDFS.label))=='Student'
 assert str(h.value(n['data.Student.name'],RDFS.label))=='name'
 assert len(set(h.subjects(RDF.type,OWL.DatatypeProperty)))==2
 assert meta['non_label_triples_unchanged']


def test_review_requires_current_cqs_and_known_statuses():
 good={'reviews':[{'cq_id':'CQ1','status':'missing','requirements':[]}],'issues':[]}
 assert s.validate_review(good,['CQ1'])==[]
 assert s.validate_review({'reviews':[{'cq_id':'OTHER','status':'covered'}]},['CQ1'])


def test_final_audit_rejects_stale_or_incomplete_evaluation():
 import audit_study as audit
 row={'cohort':'live','model':'fixture','domain':'wine','repeat':1,'variant':'all_direct'}
 scored=[{**row,'representation':v} for v in ('original','canonical')]
 assert audit.verify_scored_coverage([row],scored)==2
 with pytest.raises(AssertionError):audit.verify_scored_coverage([row],scored[:1])
 with pytest.raises(AssertionError):audit.verify_scored_coverage([row],[*scored,scored[0]])


def test_pairwise_failure_impact_is_separate_from_common_success_delta():
 import evaluate_study as e
 data=[]
 for domain,newer,base,base_state in [('wine',.6,.5,'success'),('awo',.4,0,'failed')]:
  for variant,value,state in [('all_planned',newer,'success'),('all_direct',base,base_state)]:
   data.append({'cohort':'live','model':s.MODELS['deepseek'],'representation':'original','domain':domain,'repeat':1,'variant':variant,'state':state,**{m:value for m in e.METRICS}})
 result=next(x for x in e.contrasts(data) if x['contrast']=='planning_with_all_questions')
 assert result['class_f1']==pytest.approx(.25)
 assert result['common_success_delta']['class_f1']==pytest.approx(.1)
 assert result['common_success_pairs']==1


def test_persisted_graph_audit_handles_blank_nodes_but_detects_uri_change():
 import audit_study as audit
 text='@prefix : <http://example.org/> . @prefix owl: <http://www.w3.org/2002/07/owl#> . :Student a owl:Class ; owl:equivalentClass [ a owl:Restriction ; owl:onProperty :enrolls ; owl:someValuesFrom :Course ] .'
 a=Graph().parse(data=text,format='turtle');b=Graph().parse(data=a.serialize(format='turtle'),format='turtle')
 assert audit.non_label_isomorphic(a,b)
 for subject in list(b.subjects(OWL.someValuesFrom,None)):
  b.set((subject,OWL.someValuesFrom,Namespace('http://example.org/').Teacher))
 assert not audit.non_label_isomorphic(a,b)


def test_export_collision_diagnostic_preserves_domain_identity_distinction():
 import audit_study as audit
 before={'classes':[{'id':'Student'},{'id':'Course'},{'id':'Teacher'}],'object_properties':[{'id':'takes','domain':'Student','range':'Course'}]}
 after={**before,'object_properties':[*before['object_properties'],{'id':'takes','domain':'Teacher','range':'Course'}]}
 migrations=audit.export_migrations(before,after)
 assert len(migrations)==1
 assert migrations[0]['domain']=='Student'
 assert migrations[0]['new_uri'].endswith('object.Student.takes')


def test_existing_projection_retains_every_property_identity():
 old=fragment();out=s.merge_projection([old])
 assert {x['name'] for x in out['classes']}=={'Student','Course'}
 assert out['classes'][0]['attributes'][0]['range']=='Course'


def test_structural_audit_does_not_accept_classes_without_required_relation():
 draft={'classes':[{'name':'Student','attributes':[]},{'name':'Course','attributes':[]}]}
 review={'reviews':[{'cq_id':'CQ1','status':'covered','requirements':[{'kind':'object_property','name':'enrolls','domain':'Student','range':'Course','status':'covered'}]}]}
 audit=s.verify_requirements(review,draft)
 assert audit['reviews'][0]['requirements'][0]['exact_structure']=='missing'
 assert audit['review_disagreements']==1


def test_structural_audit_preserves_direction_and_rejects_empty_proof():
 draft=fragment()
 review={'reviews':[{'cq_id':'CQ1','requirements':[{'kind':'object_property','name':'enrolls','domain':'Course','range':'Student'}]},{'cq_id':'CQ2','requirements':[]}]}
 audit=s.verify_requirements(review,draft)
 assert audit['reviews'][0]['requirements'][0]['exact_structure']=='missing'
 assert audit['reviews'][1]['exact_structure']=='no_requirements_proposed'


def test_extra_call_control_keeps_global_inventory_out_of_generation(tmp_path):
 import json
 import run_controls
 path=tmp_path/'cqs.json';path.write_text(json.dumps([{'id':'CQ1','value':'Which courses do students take?'}]))
 seen=[]
 class Fake:
  def __init__(self,role):self.role=role;self.ids=[]
  def complete(self,prompt,**kwargs):
   seen.append((self.role,prompt,kwargs));self.ids.append('fixture-'+self.role)
   if self.role=='notes':text='Check ambiguity and avoid unsupported assumptions.'
   else:text=json.dumps({'competency_question':'Course selection','classes':[{'name':'Student','description':'Student','attributes':[]}],'unresolved':[]})
   return text,{}
 cell={'cell_id':'fixture','model':'fixture','tag':'fixture','domain':'fixture','repeat':1,'cq_file':str(path)}
 result=run_controls.run_control(cell,tmp_path/'out',Fake)
 assert result['state']=='success',result
 assert len(result['request_ids'])==2
 assert seen[0][2]['max_tokens']==4096
 assert 'GLOBAL PLANNING CANDIDATES' not in seen[1][1]
 assert 'Check ambiguity and avoid unsupported assumptions.' in seen[1][1]


def test_offline_full_cell_exports_reusable_schemas_without_endpoint_rewrites(tmp_path):
 import json
 import run_study as run
 cqs=tmp_path/'questions.json';cqs.write_text(json.dumps([{'id':'CQ1','value':'Which courses do students take?'},{'id':'CQ2','value':'Which students take a course?'}]))
 payload={'competency_question':'Course selection','evidence_id':[], 'classes':[
  {'name':'Student','description':'A student','label_zh':'学生','attributes':[{'name':'enrolls','range':'Course','description':'A selected course','decision_type':'modeling_choice'}]},
  {'name':'Course','description':'A course','label_zh':'课程','attributes':[]}], 'unresolved':[]}
 class Fake:
  def __init__(self,role):self.role=role;self.ids=[]
  def complete(self,prompt,**kwargs):
   self.ids.append('offline-'+self.role+str(len(self.ids)))
   if self.role=='plan':text='Concepts: Student, Course\nRelationships: enrolls\nDataProperties: []\nInverseProperties: []'
   elif self.role=='author':text='@prefix : <http://example.org/> . @prefix owl: <http://www.w3.org/2002/07/owl#> . :Student a owl:Class . :Course a owl:Class . :enrolls a owl:ObjectProperty .'
   elif self.role.endswith('-check'):text=json.dumps({'reviews':[{'cq_id':cid,'status':'covered','requirements':[]} for cid in ['CQ1','CQ2']],'issues':[]})
   else:text=json.dumps(payload,ensure_ascii=False)
   return text,{'served_model':'offline-fixture'}
  def invoke(self,prompt):return self.complete(prompt)[0]
 cell={'cell_id':'offline-cell','model':'offline-fixture','tag':'fixture','domain':'fixture','repeat':1,'cq_file':str(cqs)}
 result=run.run_cell(cell,tmp_path/'output',Fake)
 assert len(result)==9
 assert all(r['state']=='success' for r in result.values()),{k:v.get('error') for k,v in result.items()}
 assert all(r['template_valid'] for k,r in result.items() if k!='A_shared_plan')
 for name in ['all_planned_targeted','cq_planned_targeted','all_planned_review']:assert result[name]['additive_preservation_passed']
