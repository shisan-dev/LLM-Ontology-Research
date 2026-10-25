"""E09 generation adapter. Fixed CQ inputs; gold is accessed only by evaluate.py."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import importlib.util
import json
from pathlib import Path
import random
import re
import sys
import traceback

from rdflib import Graph, OWL, RDF, RDFS
from rdflib.compare import isomorphic

ROOT = Path(__file__).resolve().parent
CHECKOUT = ROOT.parents[1]
E08 = CHECKOUT / '本体构建/覆盖优化实验'
sys.path.insert(0, str(E08))
import experiment as prior

OUT = ROOT / 'outputs'
PROTOCOL = prior.read(ROOT / 'protocol.json')
VARIANTS = tuple(PROTOCOL['variants'])
SOURCE = ROOT / 'upstream/author-snapshot'
read, save, digest = prior.read, prior.save, prior.digest


def design():
    return [{**c, 'cell_id':c['cell_id'].replace('-r1-', '-e09r1-')}
            for c in prior.design([1], PROTOCOL['domains'])]


def require_complete(rows):
    expected = {(c['cell_id'], v) for c in design() for v in VARIANTS}
    actual = Counter((r['cell_id'], r['variant']) for r in rows)
    if set(actual) != expected or any(n != 1 for n in actual.values()):
        raise ValueError('Missing, duplicate or unexpected final states in fixed denominator')


def author_prompt(variant, cq, domain, previous=''):
    """Read author templates verbatim, evaluating only their f-string expression."""
    text = (SOURCE / 'Onto-Generation/PromptingTechniques/README.md').read_text()
    scenario = 'Domain: ' + domain + '. No additional story is supplied.'
    if variant == 'memoryless_author':
        template = re.search(r'```python\s+"""(.*?)"""\s*```', text, re.S).group(1)
        return template.format(CQ=cq, story=scenario, rdf='')
    if variant not in {'ontogenia_no_patterns', 'ontogenia_patterns'}:
        raise ValueError('Unknown external prompt variant')
    section = text.split('#### Grouped CQs Ontology Design', 1)[1]
    blocks = re.findall(r'```python\s*(.*?)```', section, re.S)
    element_node = ast.parse(blocks[0].strip()).body[0].value
    ontology_elements = ast.literal_eval(element_node)
    function = ast.parse(blocks[2].strip()).body[0]
    expression = function.body[0].value
    allowed = (ast.JoinedStr, ast.FormattedValue, ast.Constant, ast.Name, ast.Load)
    if not all(isinstance(n, allowed) for n in ast.walk(expression)):
        raise ValueError('Author prompt is not a simple bounded f-string')
    patterns = {}
    if variant == 'ontogenia_patterns':
        with (SOURCE / 'Ontogenia-2024/data/patterns.csv').open() as handle:
            patterns = {row['Name']:row['Pattern_owl'] for row in csv.DictReader(handle)}
    fields = {'procedure':(SOURCE/'Ontogenia-2024/data/procedure.txt').read_text(),
              'scenario':scenario, 'CQ':cq, 'patterns_json':json.dumps(patterns),
              'ontology_elements':ontology_elements, 'previous_output':previous}
    return eval(compile(ast.Expression(expression), '<author-prompt>', 'eval'), {'__builtins__':{}}, fields)


def decode_rdf(raw):
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b[^>]*\b(?:SYSTEM|PUBLIC)\b', raw, re.I):
        raise ValueError('External XML entities are not allowed')
    blocks = re.findall(r'```(?:turtle|ttl|rdf|xml|owl)?\s*\n(.*?)```', raw, re.S|re.I)
    candidates = blocks + [raw.strip()]
    errors = []
    for content in candidates:
        for fmt in ('turtle', 'xml'):
            try:
                graph = Graph().parse(data=content, format=fmt)
                if not (set(graph.subjects(RDF.type, OWL.Class)) | set(graph.subjects(RDF.type, RDFS.Class))):
                    raise ValueError('No declared ontology classes')
                return graph
            except Exception as exc:
                errors.append(type(exc).__name__+': '+str(exc)[:180])
    raise ValueError('No complete parseable ontology: '+str(errors[-2:]))


def identifier_view(graph):
    view, _ = prior.core.canonicalize_graph(graph)
    before, after = Graph(), Graph()
    for triple in graph:
        if triple[1] != RDFS.label: before.add(triple)
    for triple in view:
        if triple[1] != RDFS.label: after.add(triple)
    if not isomorphic(before, after):
        raise AssertionError('Identifier display changed non-label structure')
    return view


def persist_graph(graph, directory):
    directory.mkdir(parents=True, exist_ok=True)
    graph.serialize(destination=str(directory/'ontology.ttl'), format='turtle')
    graph.serialize(destination=str(directory/'ontology.owl'), format='xml')
    identifier_view(graph).serialize(destination=str(directory/'ontology.identifier.ttl'), format='turtle')
    return {'class_count':len(set(graph.subjects(RDF.type, OWL.Class))|set(graph.subjects(RDF.type, RDFS.Class))),
            'object_property_count':len(set(graph.subjects(RDF.type, OWL.ObjectProperty))),
            'data_property_count':len(set(graph.subjects(RDF.type, OWL.DatatypeProperty))),
            'triples':len(graph), 'ontology_sha256':digest(directory/'ontology.ttl')}


def checked_rdf(client, prompt, directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory/'prompt.txt').write_text(prompt)
    raw, error = '', ''
    for attempt in range(2):
        request = prompt if attempt == 0 else prompt+'\nCorrect serialization only, without adding domain knowledge. Return one complete Turtle ontology. Parser error:\n'+error+'\nPrevious output:\n'+raw
        raw, meta = client.complete(request, max_tokens=PROTOCOL['max_tokens'])
        (directory/f'raw-{attempt+1}.txt').write_text(raw)
        try:
            graph = decode_rdf(raw)
            save(directory/f'parse-{attempt+1}.json', {'valid':True, 'served_model':meta.get('served_model')})
            return graph, raw
        except ValueError as exc:
            error = str(exc)
            save(directory/f'parse-{attempt+1}.json', {'valid':False, 'error':error})
    raise ValueError('Serialization retry exhausted: '+error)


def freeze():
    files = prior.generation_dependencies()
    files += [Path(c['cq_file']) for c in design()]
    files += list(SOURCE.rglob('*'))
    files += [ROOT/name for name in ('protocol.json','source-manifest.json','external.py','evaluate.py','transport.mjs')]
    values = {str(p):digest(p) for p in sorted(set(files)) if p.is_file()}
    path = OUT/'frozen-inputs.json'
    if path.exists():
        if read(path)['files'] != values:
            raise ValueError('Frozen dependencies changed; create a new revision')
    else:
        protected = {str(p):digest(p) for p in (prior.PROJECT/'cq2linkml/cq2linkml').rglob('*')
                     if p.is_file() and '__pycache__' not in p.parts}
        save(path, {'files':values, 'protected_main_source':protected,
                    'dataset_commit':PROTOCOL['dataset_commit'], 'frozen_before_generation':True})


def run_variant(cell, variant):
    directory = OUT/'cells'/cell['cell_id']/variant
    directory.mkdir(parents=True, exist_ok=True)
    if (directory/'run.json').exists(): return read(directory/'run.json')
    cqs = read(cell['cq_file'])
    client = prior.previous.QueueClient(cell['model'], cell['cell_id']+'-'+variant, OUT)
    record = {**cell, 'variant':variant, 'state':'failed', 'output':str(directory),
              'cq_sha256':digest(cell['cq_file'])}
    try:
        if variant == 'A_original':
            author, upstream = prior.previous.author, prior.previous.upstream
            cfg = prior.previous.author_config(cqs, directory, directory/'concepts.raw.txt')
            helpers = author.load_functions('Code/mixtral/helper_functions.py', ['load_cqs','read_txt','get_base_onto_class'], {'Graph':Graph,'Namespace':prior.previous.Namespace})
            scope = {**helpers, 'llm':prior.AuthorPhaseClient(client, PROTOCOL['author_plan_max_tokens']), 'PromptTemplate':author.PromptTemplate}
            author.load_functions('Code/mixtral/Concepts_relations_generate.py', ['Concepts_relations_generate'],scope)['Concepts_relations_generate'](cfg)
            scope = {**scope,'llm':prior.AuthorPhaseClient(client, PROTOCOL['max_tokens'])}
            author.load_functions('Code/mixtral/Ontology_creation.py',['Ontology_creation'],scope)['Ontology_creation'](cfg)
            decoded = upstream.decode_ontology((directory/'ontology.author.rdf').read_text(),directory)
            if not decoded['success']: raise ValueError('Original A RDF parsing failed')
            graph = Graph().parse(str(directory/'ontology.ttl'),format='turtle')
        elif variant == 'requirements_generic':
            cov = prior.coverage_module()
            requirements = prior.checked_json(client,cov.build_requirements_prompt(cqs),directory,lambda raw:cov.parse_requirements(raw,cqs),'requirements')
            save(directory/'requirements.json',requirements)
            base = prior.checked_json(client,cov.build_generation_prompt(cqs,requirements),directory/'generation',cov._parse_tbox,'generation')
            prior.previous.emit([base],directory/'draft')
            delta = prior.checked_json(client,cov.build_patch_prompt(cqs,requirements,[base],policy='generic'),directory,cov.parse_patch,'patch')
            fragments,audit = cov.apply_additions([base],delta,requirements)
            save(directory/'patch-audit.json',audit)
            prior.previous.emit(fragments,directory)
            graph = Graph().parse(str(directory/'ontology.ttl'),format='turtle')
        else:
            graph, previous = Graph(), ''
            steps = []
            for index,cq in enumerate(cqs):
                prompt = author_prompt(variant,cq['value'],cell['domain'],previous)
                part,raw = checked_rdf(client,prompt,directory/f'cq-{index+1:03d}')
                before_classes = set(graph.subjects(RDF.type,OWL.Class))
                if variant == 'memoryless_author':
                    for triple in part: graph.add(triple)
                else:
                    graph = part
                    previous = raw
                steps.append({'cq_id':cq['id'],'classes':len(set(graph.subjects(RDF.type,OWL.Class))),
                              'previous_class_uris_missing':sorted(map(str,before_classes-set(graph.subjects(RDF.type,OWL.Class))))})
            save(directory/'incremental-audit.json',steps)
        record.update(persist_graph(graph,directory))
        record['state'] = 'success'
    except Exception as exc:
        record['error'] = type(exc).__name__+': '+str(exc)[:1500]
        (directory/'error.txt').write_text(traceback.format_exc())
    record['request_ids'] = client.ids
    save(directory/'run.json',record)
    return record


def runs():
    return [read(p) for p in sorted((OUT/'cells').glob('*/*/run.json'))]


def run():
    freeze()
    cells = design()
    save(OUT/'planned-cells.json',cells)
    jobs = [(c,v) for c in cells for v in VARIANTS]
    random.Random(20261026).shuffle(jobs)
    with ThreadPoolExecutor(max_workers=PROTOCOL['concurrency']) as pool:
        for future in as_completed([pool.submit(run_variant,c,v) for c,v in jobs]):
            row = future.result()
            print(row['cell_id'],row['variant'],row['state'],flush=True)
    values = runs()
    require_complete(values)
    save(OUT/'runs.json',values)
    print(json.dumps({'states':len(values),'success':sum(x['state']=='success' for x in values)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['run','freeze'])
    args = parser.parse_args()
    run() if args.action == 'run' else freeze()
