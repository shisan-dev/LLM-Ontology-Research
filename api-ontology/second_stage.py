"""Author's second-stage prompt via API; no edits to upstream or baseline."""
import hashlib
import json
import re
from rdflib import Graph, RDF, RDFS, OWL, URIRef
import run

TEMPLATE = run.REPO/'Ontology/Mixtral_8_22b/Prompt/Ontology_creation_with_data_props.txt'
BASE = run.REPO/'SOTAOntologies/prov-o.owl'

def sections(text):
    return {k: [v.strip() for v in body.split(',') if v.strip()]
            for k, body in (line.split(':',1) for line in run.normalize(text).splitlines())}

def prepare_prompt(text):
    data=sections(text)
    base=Graph().parse(BASE)  # Trusted, checked-in reference ontology; no imports followed.
    # Same extraction as author's get_base_onto_class; sorted for repeatability.
    classes=sorted(str(s).split('#')[-1] for s in base.subjects(RDF.type,OWL.Class))
    properties=sorted(str(s).split('#')[-1] for s in base.subjects(RDF.type,OWL.ObjectProperty))
    template=TEMPLATE.read_text()
    prompt=template.format(concepts=', '.join(data['Concepts']),relations=', '.join(data['Relationships']),
        data_properties=', '.join(data['DataProperties']),InverseProperties=', '.join(data['InverseProperties']),
        base_onto_class=classes,base_onto_property=properties)
    return prompt, {'template_modified':False,'template_sha256':hashlib.sha256(TEMPLATE.read_bytes()).hexdigest(),
        'reference_sha256':hashlib.sha256(BASE.read_bytes()).hexdigest(),
        'adaptations':['API replaces local Mixtral','Reference term lists sorted','Parse RDF and serialize Turtle after response'],
        'limitations':['Author prompt is specific to deep learning provenance, including for other input domains.',
                      'Author example contains ##Model; preserved for comparison.',
                      'Second stage receives extraction lists, not original source text.']}

def parse_rdf(raw):
    text=raw.strip()
    if text.startswith('```'):
        m=re.fullmatch(r'```(?:xml|rdf|turtle|ttl|rdfxml)?\s*\n(.*?)\n```',text,re.S|re.I)
        if not m: raise ValueError('回答代码围栏不完整，未生成对比本体。')
        text=m.group(1).strip()
    if re.search(r'<!\s*(DOCTYPE|ENTITY)',text,re.I):
        raise ValueError('模型 RDF 包含 DTD/实体声明，已拒绝解析。')
    for fmt in ('xml','turtle'):
        try:
            g=Graph().parse(data=text,format=fmt,publicID='https://example.invalid/llm-output/')
            if not g or not any(g.subjects(RDF.type,OWL.Class)):
                continue
            return g,fmt
        except Exception:
            pass
    raise ValueError('模型回答不能解析为含 OWL 类的 RDF/XML 或 Turtle；原回答已保留。')

def local_name(uri):
    return str(uri).rsplit('#',1)[-1].rsplit('/',1)[-1]

def inspect_graph(g, text):
    classes=set(g.subjects(RDF.type,OWL.Class))
    objs=set(g.subjects(RDF.type,OWL.ObjectProperty))
    dats=set(g.subjects(RDF.type,OWL.DatatypeProperty))
    pairs=sorted({tuple(sorted((str(a),str(b)))) for a,b in g.subject_objects(OWL.inverseOf)})
    expected=sections(text)
    declared={'Concepts':classes,'Relationships':objs,'InverseProperties':objs,'DataProperties':dats}
    missing={k:sorted(set(v)-{local_name(u) for u in declared[k]}) for k,v in expected.items()}
    expected_names=set(sum(expected.values(),[]))
    extra=sorted(str(u) for u in classes|objs|dats if local_name(u) not in expected_names)
    endpoints=[]
    for prop in sorted(objs|dats,key=str):
        endpoints.append({'property':str(prop),'kind':'object' if prop in objs else 'data',
            'domain':sorted(str(x) for x in g.objects(prop,RDFS.domain)),
            'range':sorted(str(x) for x in g.objects(prop,RDFS.range))})
    unknown=sorted({str(v) for p in objs|dats for pred in (RDFS.domain,RDFS.range)
        for v in g.objects(p,pred) if isinstance(v,URIRef) and v not in classes
        and not str(v).startswith(('http://www.w3.org/2001/XMLSchema#','http://www.w3.org/ns/prov#','http://www.w3.org/2002/07/owl#','http://www.w3.org/2000/01/rdf-schema#'))})
    return {'triples':len(g),'classes':len(classes),'object_properties':len(objs),'data_properties':len(dats),
        'self_inverse_properties':sorted(str(a) for a,b in g.subject_objects(OWL.inverseOf) if a==b),
        'inverse_pairs':[{'property':a,'inverse':b} for a,b in pairs],
        'object_properties_with_domain_range':sum(bool(list(g.objects(p,RDFS.domain))) and bool(list(g.objects(p,RDFS.range))) for p in objs),
        'property_endpoints':endpoints,'missing_input_terms':missing,'additional_declared_terms':extra,
        'undeclared_endpoint_iris':unknown,'suspicious_double_hash_iris':sorted({str(v) for t in g for v in t if isinstance(v,URIRef) and '##' in str(v)}),
        'semantic_review':'未执行推理器；配对正确性、原文依据、约束及外部引用需人工审查。名称覆盖按本地名比较，不能证明语义等价。'}

def write_json(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2))
