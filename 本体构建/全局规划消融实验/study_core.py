"""Pure rules for a versioned CQ4OE planning ablation; no model credentials."""
from __future__ import annotations
from pathlib import Path
import importlib,os,random,re,sys
from urllib.parse import unquote
from rdflib import Graph,Literal,RDF,RDFS,OWL,URIRef

HERE=Path(__file__).resolve().parent
PROJECT=Path(os.environ.get('ONTOLOGY_RESEARCH_ROOT','/Users/a1/LLM-Ontology-Research'))
OLD=PROJECT/'.planning/2026-10-24-public-benchmarks'
MODELS={'deepseek':'deepseek-v4.1-flash-1017','qwen':'qwen3.8-flash'}
DOMAINS=('wine','awo','odrl','swo','vgo','water')
VARIANTS=('all_direct','cq_direct','all_planned','cq_planned','all_coverage','all_planned_targeted','cq_planned_targeted','all_planned_review','A_shared_plan')
MINIMAL_INSTRUCTION='Design a minimal domain ontology needed to represent and answer competency questions.'
COVERAGE_INSTRUCTION=('Design a domain ontology covering every class role, relationship, and literal attribute required by the supplied competency questions. Preserve necessary distinctions; do not compress required categories into generic strings solely to minimize the model.')


def legacy():
 if str(OLD) not in sys.path:sys.path.insert(0,str(OLD))
 return importlib.import_module('pilot')


def make_cells():
 cells=[{'tag':tag,'model':model,'domain':domain,'repeat':repeat,'cell_id':f'{tag}-r{repeat}-{domain}',
         'cq_file':str(OLD/f'sources/cq4oe/CQ2Onto/competency_question/{domain}_cq2onto_cqs.json')}
        for repeat in (1,2,3) for domain in DOMAINS for tag,model in MODELS.items()]
 random.Random(20261024).shuffle(cells)
 return cells


def generation_prompt(cqs,focus=None,plan=None,coverage=False):
 text=legacy().cq_prompt(cqs,focus)
 if coverage:text=text.replace(MINIMAL_INSTRUCTION,COVERAGE_INSTRUCTION,1)
 if plan:
  text+='\n\nGLOBAL PLANNING CANDIDATES (derived only from the same input questions):\n'+plan
  text+=('\nUse this as a shared vocabulary and global modeling proposal, not external factual evidence. '
         'Select the candidates relevant to the target question(s). Add a required term if the plan missed it; '
         'do not create unnecessary classes only to copy the plan. Preserve distinct meanings and all required endpoints. '
         'Return exactly the same JSON schema requested above.')
 return text


def signatures(fragment):
 classes={c['name'] for c in fragment.get('classes',[])}
 attrs={(c['name'],a['name'],a['range'],bool(a.get('multivalued',False))) for c in fragment.get('classes',[]) for a in c.get('attributes',[])}
 return classes,attrs


def ensure_additive(before,after):
 bc,ba=signatures(before);ac,aa=signatures(after);errors=[]
 if bc-ac:errors.append('Existing class IDs removed or renamed: '+str(sorted(bc-ac)))
 if ba-aa:errors.append('Existing property identities/endpoints/multiplicity changed or removed: '+str(sorted(ba-aa)))
 return errors


def merge_projection(fragments):
 classes={}
 for frag in fragments:
  for raw in frag.get('classes',[]):
   item=classes.setdefault(raw['name'],{**raw,'attributes':[]})
   seen={(x['name'],x['range'],bool(x.get('multivalued',False))) for x in item['attributes']}
   for a in raw.get('attributes',[]):
    key=(a['name'],a['range'],bool(a.get('multivalued',False)))
    if key not in seen:item['attributes'].append(dict(a));seen.add(key)
 return {'competency_question':'Combined input requirements','evidence_id':[], 'classes':list(classes.values()),'unresolved':[]}


def local_name(uri):
 return unquote(re.split(r'[/#]',str(uri))[-1])


def canonicalize_graph(graph):
 out=Graph()
 for prefix,ns in graph.namespaces():out.bind(prefix,ns)
 for triple in graph:out.add(triple)
 classes=set(graph.subjects(RDF.type,OWL.Class))|set(graph.subjects(RDF.type,RDFS.Class))
 props=set()
 for kind in (OWL.ObjectProperty,OWL.DatatypeProperty,OWL.AnnotationProperty,RDF.Property):props.update(graph.subjects(RDF.type,kind))
 terms={x for x in classes|props if isinstance(x,URIRef)};qualified=0
 for uri in terms:
  label=local_name(uri)
  if uri in props:
   for domain in graph.objects(uri,RDFS.domain):
    for kind in ('object','data'):
     prefix=f'{kind}.{local_name(domain)}.'
     candidate=label
     while candidate.startswith('property.'):candidate=candidate[len('property.'):]
     if candidate.startswith(prefix):label=candidate[len(prefix):];qualified+=1;break
  out.remove((uri,RDFS.label,None));out.add((uri,RDFS.label,Literal(label,lang='en')))
 before={x for x in graph if x[1]!=RDFS.label};after={x for x in out if x[1]!=RDFS.label}
 if before!=after:raise AssertionError('Canonicalization changed ontology identities or non-label triples')
 return out,{'terms':len(terms),'class_uris':len(classes),'property_uris':len(props),'qualified_labels_unwrapped':qualified,
             'non_label_triples_unchanged':True,'policy':'iri-local-English-display-v1; no URI or endpoint rewrites'}


def validate_review(value,cq_ids):
 if not isinstance(value,dict):return ['Review must be an object']
 rows=value.get('reviews');errors=[]
 if not isinstance(rows,list):return ['reviews must be an array']
 seen=[]
 for row in rows:
  if not isinstance(row,dict):errors.append('Each review must be an object');continue
  cq=row.get('cq_id');seen.append(cq)
  if cq not in cq_ids:errors.append('Unknown CQ ID '+str(cq))
  if row.get('status') not in {'covered','missing','uncertain','not_expressible'}:errors.append('Invalid review status')
  if not isinstance(row.get('requirements',[]),list):errors.append('requirements must be an array')
 if len(seen)!=len(set(seen)):errors.append('Repeated CQ IDs')
 if set(cq_ids)-set(seen):errors.append('Missing CQ reviews: '+str(sorted(set(cq_ids)-set(seen))))
 if not isinstance(value.get('issues',[]),list):errors.append('issues must be an array')
 return errors


def verify_requirements(review,draft):
 """Audit exact structures proposed by a fallible checker; never proves the
 proposed requirements are semantically necessary or complete. Evaluation only.
 """
 classes,attrs=signatures(draft);primitives={'string','integer','float','double','boolean','date'}
 results=[];disagreements=0
 for item in review.get('reviews',[]):
  requirements=[]
  for req in item.get('requirements',[]):
   if not isinstance(req,dict):continue
   kind=req.get('kind');name=req.get('name');domain=req.get('domain');target=req.get('range')
   if kind=='class':state='covered' if name in classes else 'missing'
   elif kind in {'object_property','data_property'}:
    present=any(a==domain and b==name and c==target for a,b,c,m in attrs)
    correct_type=(target not in primitives) if kind=='object_property' else target in primitives
    state='covered' if present and correct_type else 'missing'
   else:state='unsupported_requirement_kind'
   if req.get('status') in {'covered','missing'} and req['status']!=state:disagreements+=1
   requirements.append({**req,'exact_structure':state})
  states=[r['exact_structure'] for r in requirements]
  overall='no_requirements_proposed' if not states else ('covered' if all(x=='covered' for x in states) else 'missing_or_uncertain')
  results.append({'cq_id':item.get('cq_id'),'checker_status':item.get('status'),'exact_structure':overall,'requirements':requirements})
 return {'reviews':results,'review_disagreements':disagreements,'scope':'Exact structures only; proposed requirements are not independently validated gold; empty list is not answerability proof'}
