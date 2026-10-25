"""Paired CQ4OE development study. Generation never loads gold; evaluation does."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import contextlib
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import random
import statistics
import sys
from threading import Lock
import traceback

ROOT = Path(__file__).resolve().parent
CHECKOUT = ROOT.parents[1]
PROJECT = Path('/Users/a1/LLM-Ontology-Research')
LEGACY = CHECKOUT / '本体构建/全局规划消融实验'
OUT = ROOT / 'outputs'
sys.path.insert(0, str(LEGACY))
import run_study as previous
import study_core as core
from rdflib import Graph, Namespace
from cq2linkml.schema import TBoxFragment

read, save = previous.read, previous.save
PROTOCOL = read(ROOT / 'protocol.json')
VARIANTS = tuple(PROTOCOL['variants'])
METRICS = tuple(f'{kind}_{m}' for kind in ('class', 'property') for m in ('precision', 'recall', 'f1'))
_COVERAGE_LOCK = Lock()


def coverage_module():
    with _COVERAGE_LOCK:
        if 'cq2linkml.coverage' not in sys.modules:
            file = CHECKOUT / 'cq2linkml/cq2linkml/coverage.py'
            spec = importlib.util.spec_from_file_location('cq2linkml.coverage', file)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            try:
                spec.loader.exec_module(mod)
            except Exception:
                sys.modules.pop(spec.name, None)
                raise
        return sys.modules['cq2linkml.coverage']


def design(repeats=(1,), domains=None):
    domains = domains or PROTOCOL['domains']
    cells = [dict(tag=tag, model=model, domain=domain, repeat=repeat,
                  cell_id=f'{tag}-r{repeat}-{domain}',
                  cq_file=str(core.OLD / f'sources/cq4oe/CQ2Onto/competency_question/{domain}_cq2onto_cqs.json'))
             for repeat in repeats for domain in domains for tag, model in PROTOCOL['models'].items()]
    random.Random(20261025).shuffle(cells)
    return cells


def validate_run_rows(rows, cells):
    expected = {(c['cell_id'], v) for c in cells for v in VARIANTS}
    counts = Counter((r['cell_id'], r['variant']) for r in rows)
    errors = []
    if expected - counts.keys():
        errors.append(f'Missing {len(expected - counts.keys())} states')
    if counts.keys() - expected:
        errors.append('Unexpected states')
    if any(n != 1 for n in counts.values()):
        errors.append('Duplicate states')
    return errors


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def generation_dependencies():
    files = [ROOT / 'protocol.json', ROOT / 'experiment.py',
             CHECKOUT / 'cq2linkml/cq2linkml/coverage.py',
             LEGACY / 'run_study.py', LEGACY / 'study_core.py', core.OLD / 'pilot.py']
    files += list((core.OLD / 'runtime-source/cq2linkml/cq2linkml').glob('*.py'))
    files += [Path(previous.author.__file__), Path(previous.upstream.__file__),
              PROJECT / '本体构建/原版A复现实验/transport-continuous.mjs',
              LEGACY / 'transport.mjs', ROOT / 'transport.mjs']
    upstream = previous.upstream.UPSTREAM
    files += [upstream / p for p in previous.upstream.PROMPTS.values()]
    files += [upstream / 'Code/mixtral' / name for name in
              ('helper_functions.py', 'Concepts_relations_generate.py', 'Ontology_creation.py')]
    files.append(upstream / 'SOTAOntologies/prov-o.owl')
    return sorted(set(files))


def freeze():
    files = generation_dependencies()
    files += [Path(c['cq_file']) for c in design()]
    fingerprint = {str(p): digest(p) for p in sorted(set(files))}
    path = OUT / 'frozen-inputs.json'
    if path.exists() and read(path)['files'] != fingerprint:
        raise RuntimeError('Frozen generation code/inputs changed; create a distinct revision, do not overwrite completed runs')
    if not path.exists():
        protected = {}
        source = PROJECT / 'cq2linkml/cq2linkml'
        for p in source.rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts:
                protected[str(p)] = digest(p)
        save(path, {'files': fingerprint, 'protected_main_source': protected,
                    'dataset_commit': PROTOCOL['dataset_commit'], 'status': 'frozen before requests'})


def checked_json(client, prompt, directory, validator, stem):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f'{stem}.prompt.txt').write_text(prompt)
    errors, raw = [], ''
    for attempt in range(2):
        text = prompt if not attempt else prompt + '\nCorrect invalid structure only. Errors:\n' + str(errors) + '\nPrevious:\n' + raw
        raw, meta = client.complete(text, max_tokens=PROTOCOL['max_tokens'])
        (directory / f'{stem}.raw-{attempt + 1}.txt').write_text(raw)
        try:
            value, errors = validator(raw)
        except (ValueError, TypeError, KeyError) as exc:
            value, errors = None, [str(exc)]
        save(directory / f'{stem}.validation-{attempt + 1}.json', {'errors': errors, 'served_model': meta.get('served_model')})
        if value is not None and not errors:
            return value
    raise ValueError(f'{stem} validation exhausted: {errors}')


class AuthorPhaseClient:
    """Explicit per-stage cap; the author opens its output before calling invoke."""
    def __init__(self, client, max_tokens):
        self.client = client
        self.max_tokens = max_tokens

    def invoke(self, text):
        return self.client.complete(text, max_tokens=self.max_tokens)[0]


def run_cell(cell):
    cov = coverage_module()
    folder = OUT / 'cells' / cell['cell_id']
    folder.mkdir(parents=True, exist_ok=True)
    cqs = read(cell['cq_file'])
    results = {}

    def execute(variant, operation):
        directory = folder / variant
        directory.mkdir(exist_ok=True)
        path = directory / 'run.json'
        if path.exists():
            results[variant] = read(path)
            return
        client = previous.QueueClient(cell['model'], cell['cell_id'] + '-' + variant, OUT)
        record = {**cell, 'variant': variant, 'output': str(directory), 'state': 'failed',
                  'request_ids': [], 'cq_sha256': digest(cell['cq_file'])}
        if variant.startswith('requirements_'):
            record['dependency_request_ids'] = results['requirements'].get('request_ids', [])
        try:
            record.update(operation(directory, client))
            record['state'] = 'success'
        except Exception as exc:
            record['error'] = f'{type(exc).__name__}: {str(exc)[:1600]}'
            (directory / 'error.txt').write_text(traceback.format_exc())
        record['own_request_ids'] = list(client.ids)
        record['request_ids'] = record.get('dependency_request_ids', []) + client.ids
        save(path, record)
        results[variant] = record

    def baseline(directory, client, per_cq=False):
        fragments = [previous.generate(client, core.generation_prompt(cqs, focus), directory / f'fragment-{i:03d}')
                     for i, focus in enumerate(cqs if per_cq else [None])]
        return previous.emit(fragments, directory)

    def requirement_generation(directory, client):
        prompt = cov.build_requirements_prompt(cqs)
        requirements = checked_json(client, prompt, directory, lambda raw: cov.parse_requirements(raw, cqs), 'requirements')
        save(directory / 'requirements.json', requirements)
        draft = checked_json(client, cov.build_generation_prompt(cqs, requirements),
                             directory / 'generation', cov._parse_tbox, 'generation')
        return previous.emit([draft], directory)

    def original_a(directory, client):
        author, upstream = previous.author, previous.upstream
        plan_file = directory / 'concepts.raw.txt'
        cfg = previous.author_config(cqs, directory, plan_file)
        helpers = author.load_functions('Code/mixtral/helper_functions.py', ['load_cqs','read_txt','get_base_onto_class'], {'Graph': Graph, 'Namespace': Namespace})
        scope = {**helpers, 'llm': AuthorPhaseClient(client, PROTOCOL['author_plan_max_tokens']),
                 'PromptTemplate': author.PromptTemplate}
        author.load_functions('Code/mixtral/Concepts_relations_generate.py', ['Concepts_relations_generate'], scope)['Concepts_relations_generate'](cfg)
        scope = {**scope, 'llm': AuthorPhaseClient(client, PROTOCOL['max_tokens'])}
        author.load_functions('Code/mixtral/Ontology_creation.py', ['Ontology_creation'], scope)['Ontology_creation'](cfg)
        decoded = upstream.decode_ontology((directory / 'ontology.author.rdf').read_text(), directory)
        if not decoded['success']:
            raise ValueError('Author RDF could not be parsed')
        g = Graph().parse(str(directory / 'ontology.ttl'), format='turtle')
        h, info = core.canonicalize_graph(g)
        h.serialize(destination=str(directory / 'ontology.canonical.ttl'), format='turtle')
        save(directory / 'canonicalization.json', info)
        return {**decoded, 'author_prompt_domain_adaptation': True}

    operations = [('all_direct', lambda d,c: baseline(d,c)),
                  ('cq_direct', lambda d,c: baseline(d,c,True)),
                  ('requirements', requirement_generation), ('A_original', original_a)]
    random.Random(cell['cell_id']).shuffle(operations)
    for name, operation in operations:
        execute(name, operation)

    def patch(directory, client, policy):
        base = results['requirements']
        if base['state'] != 'success':
            raise RuntimeError('Requirements draft failed; no repair input')
        before = [TBoxFragment(**f) for f in read(Path(base['output']) / 'fragments.json')]
        requirements = read(Path(base['output']) / 'requirements.json')
        prompt = cov.build_patch_prompt(cqs, requirements, before, policy=policy)
        delta = checked_json(client, prompt, directory, cov.parse_patch, 'patch')
        save(directory / 'proposed-patch.json', delta.model_dump())
        merged, audit = cov.apply_additions(before, delta, requirements)
        save(directory / 'patch-audit.json', audit)
        if [f.model_dump() for f in merged[:len(before)]] != [f.model_dump() for f in before]:
            raise AssertionError('Original fragments changed')
        result = previous.emit(merged, directory)
        original_graph = Graph().parse(str(Path(base['output']) / 'ontology.ttl'), format='turtle')
        repaired_graph = Graph().parse(str(directory / 'ontology.ttl'), format='turtle')
        missing = set(original_graph) - set(repaired_graph)
        save(directory / 'preservation.json', {'base_fragments_unchanged': True, 'base_rdf_triples_preserved': not missing,
                                             'missing_base_triples': [list(map(str,t)) for t in sorted(missing, key=str)]})
        if missing:
            raise AssertionError('Patch changed or removed original RDF triples')
        return {**result, 'dependency_request_ids': base['request_ids'], 'source_variant': 'requirements', 'policy': policy}

    for policy in random.Random(cell['cell_id']).sample(['targeted','generic'],2):
        execute('requirements_' + policy, lambda d,c,p=policy: patch(d,c,p))
    save(folder / 'cell.json', {'cell': cell, 'states': {k:v['state'] for k,v in results.items()}})
    return results


def collect_runs():
    return [read(p) for p in sorted((OUT / 'cells').glob('*/*/run.json'))]


def require_complete_runs(rows):
    planned = read(OUT / 'planned-cells.json')
    errors = validate_run_rows(rows, planned)
    if errors:
        raise ValueError('Incomplete fixed-denominator study: ' + '; '.join(errors))


def run(repeats, domains):
    freeze()
    cells = design(repeats, domains)
    save(OUT / 'current-design.json', cells)
    planned_path = OUT / 'planned-cells.json'
    planned = {c['cell_id']: c for c in read(planned_path)} if planned_path.exists() else {}
    planned.update({c['cell_id']: c for c in cells})
    save(planned_path, list(planned.values()))
    with ThreadPoolExecutor(max_workers=PROTOCOL['concurrent_cells']) as pool:
        for future in as_completed([pool.submit(run_cell, cell) for cell in cells]):
            result = future.result()
            first = next(iter(result.values()))
            print(first['cell_id'], {k:v['state'] for k,v in result.items()}, flush=True)
    rows = collect_runs()
    save(OUT / 'runs.json', rows)
    selected = [r for r in rows if r['cell_id'] in {c['cell_id'] for c in cells}]
    errors = validate_run_rows(selected, cells)
    if errors:
        raise AssertionError(errors)
    print(json.dumps({'states':len(rows), 'success':sum(r['state']=='success' for r in rows)}))


def gold_files():
    result = {}
    for domain in PROTOCOL['domains']:
        directory = OUT / 'evaluation/gold' / domain
        directory.mkdir(parents=True, exist_ok=True)
        source = core.OLD / f'sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/ontology/sub_{domain}.owl'
        g = Graph().parse(str(source))
        g.serialize(destination=str(directory/'ontology.ttl'), format='turtle')
        h, info = core.canonicalize_graph(g)
        h.serialize(destination=str(directory/'ontology.canonical.ttl'), format='turtle')
        save(directory/'policy.json', {'source_sha256':digest(source),**info})
        result[domain] = directory
    return result


def collect_embeddings():
    import semantic_scores as official
    cm, pm = official.modules()
    files = set()
    for directory in list(gold_files().values()) + [Path(r['output']) for r in collect_runs() if r['state']=='success']:
        files.update(directory.glob('ontology*.ttl'))
    texts = set()
    with contextlib.redirect_stdout(io.StringIO()):
        for file in files:
            texts.update(cm.normalize_text(x) for x in cm.extract_classes(str(file)))
            texts.update(pm.normalize_text(x.label) for x in pm.parse_properties(str(file)) if x.label)
    save(OUT/'evaluation/embedding-texts.json', {'model':official.EMBEDDING_MODEL,'texts':sorted(texts)})
    vectors = {}
    for file in [LEGACY/'outputs/evaluation/embedding-cache.json',OUT/'evaluation/embedding-cache.json']:
        if file.exists():
            stored = read(file)
            if stored['model'] != official.EMBEDDING_MODEL:
                raise ValueError('Embedding model mismatch')
            vectors.update(stored['vectors'])
    save(OUT/'evaluation/embedding-cache.json', {'model':official.EMBEDDING_MODEL,'vectors':vectors})
    print(json.dumps({'texts':len(texts),'missing':len(texts-vectors.keys())}))


def aggregate(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row['model'],row['variant'],row['representation'])].append(row)
    result = []
    for (model,variant,representation), group in sorted(grouped.items()):
        record = dict(model=model,variant=variant,representation=representation,
                      success=sum(x['state']=='success' for x in group),total=len(group))
        for metric in METRICS:
            repeats = defaultdict(list)
            for row in group:
                repeats[row['repeat']].append(row[metric])
            means = [statistics.mean(values) for values in repeats.values()]
            record[metric+'_mean'] = statistics.mean(means)
            record[metric+'_sd'] = statistics.stdev(means) if len(means)>1 else None
        result.append(record)
    return result


def score():
    import semantic_scores as official
    import evaluate_study as evaluator
    runs = collect_runs()
    require_complete_runs(runs)
    stored = read(OUT/'evaluation/embedding-cache.json')
    if stored['model'] != PROTOCOL['embedding_model']:
        raise ValueError('Embedding model differs from protocol')
    vectors = stored['vectors']
    required = read(OUT/'evaluation/embedding-texts.json')['texts']
    if set(required)-vectors.keys():
        raise ValueError('Missing real embedding vectors; do not substitute fake or lexical-only scores')
    cm, pm = official.configure(vectors)
    gold = gold_files()
    rows = []
    for run in runs:
        for view,filename in [('original','ontology.ttl'),('canonical','ontology.canonical.ttl')]:
            row = {**run,'representation':view}
            if run['state']=='success':
                pred = Path(run['output'])/filename
                ref = gold[run['domain']]/filename
                aligned = evaluator.calculate(pred,ref,cm,pm)
                save(Path(run['output'])/f'evaluation-{view}.json',aligned)
                for kind in ('class','property'):
                    row.update({f'{kind}_{m}':aligned[f'{kind}_score'][m] for m in ('precision','recall','f1')})
            else:
                row.update({m:0 for m in METRICS})
            rows.append(row)
    save(OUT/'evaluation/scored.json',rows)
    summary = aggregate(rows)
    save(OUT/'evaluation/summary.json',summary)
    fields = ['model','variant','representation','domain','repeat','state',*METRICS]
    with (OUT/'evaluation/results.csv').open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=fields,extrasaction='ignore',lineterminator='\n')
        writer.writeheader();writer.writerows(rows)
    print(json.dumps([s for s in summary if s['representation']=='original'],ensure_ascii=False,indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action',choices=['run','collect','score'])
    p.add_argument('--repeats',nargs='+',type=int,default=[1])
    p.add_argument('--domains',nargs='+',choices=PROTOCOL['domains'])
    args = p.parse_args()
    if args.action=='run': run(args.repeats,args.domains)
    elif args.action=='collect': collect_embeddings()
    else: score()
