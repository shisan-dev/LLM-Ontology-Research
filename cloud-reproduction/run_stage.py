"""Run only the author's concept stage, or original RDFLib functions, in isolation."""
import argparse
import configparser
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def ontology(repo, source, output):
    # Fail closed rather than inventing or silently cleaning model output.
    text = source.read_text()
    headers = ['Concepts', 'Relationships', 'DataProperties', 'InverseProperties']
    lines = [line.strip() for line in text.splitlines() if line.strip() and line.strip() != 'Answer:::']
    if len(lines) != 4 or any(not line.startswith(h + ':') for line, h in zip(lines, headers)):
        raise ValueError('Raw response is not exactly four ordered section lines. Review raw output manually; no ontology written.')
    for line in lines:
        items = line.split(':', 1)[1].strip().split(', ')
        if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', item) for item in items):
            raise ValueError('Non-identifier or empty item: inspect response manually; source is preserved.')
    spec = importlib.util.spec_from_file_location('author_ontology', repo / 'Code/create_ontology.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ontology_folder = str(output)
    module.create_ontology('Mixtral_8_22b', *module.load_concept_relations(source))
    from rdflib import Graph, OWL, RDF
    g = Graph().parse(output / 'Mixtral_8_22b/Ontology/dlprov.ttl')
    report = {'triples': len(g), 'classes': len(set(g.subjects(RDF.type, OWL.Class))),
              'self_inverse_properties': [str(s) for s, o in g.subject_objects(OWL.inverseOf) if s == o],
              'note': 'Original inverse-property semantics retained, not repaired.'}
    (output / 'ontology-validation.json').write_text(json.dumps(report, indent=2))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('stage', choices=['concepts', 'ontology'])
    p.add_argument('--repo', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path, help='New directory; refuses overwrite')
    p.add_argument('--input', type=Path, help='Raw concept file for ontology stage')
    a = p.parse_args()
    repo, output = a.repo.resolve(), a.output.resolve()
    if a.stage == 'concepts':
        import torch
        if sys.platform != 'linux' or not torch.cuda.is_available():
            raise RuntimeError('Concept inference requires Linux NVIDIA CUDA')
        if sum(torch.cuda.get_device_properties(i).total_memory for i in range(torch.cuda.device_count())) < 90 * 2**30:
            raise RuntimeError('This reproduction profile requires >=90 GiB aggregate VRAM; use H200 or 2x80GB')
    elif not a.input:
        p.error('--input required for ontology')
    output.mkdir(parents=True, exist_ok=False)
    if a.stage == 'ontology':
        ontology(repo, a.input.resolve(), output)
        return
    stage = output / 'author-runtime'
    shutil.copytree(repo / 'Code/mixtral', stage, ignore=shutil.ignore_patterns('__pycache__'))
    helper = stage / 'helper_functions.py'
    original = helper.read_text()
    needle = 'login(token = access_token_read)'
    if original.count(needle) != 1:
        raise RuntimeError('Author authentication code changed; review before running')
    helper.write_text(original.replace(needle, '# Use the HF credential cache populated manually by the user.'))
    config = configparser.ConfigParser()
    config.read(stage / 'config.ini')
    for key in config['Paths']:
        config['Paths'][key] = str((repo / 'Code/mixtral' / config['Paths'][key]).resolve())
    raw = output / 'concept_relation_data_inverse.txt'
    config['Paths']['Concepts_and_relationships_save_path'] = str(raw)
    with (stage / 'config.ini').open('w') as f:
        config.write(f)
    inputs = [repo / 'CQs/CQs.txt', repo / 'Ontology/Mixtral_8_22b/Prompt/Concepts_relationships_dataproperties_extraction.txt', repo / 'Code/create_ontology.py', repo / 'Code/mixtral/helper_functions.py']
    manifest = {'repo_commit': subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip(),
                'source_sha256': {str(f.relative_to(repo)): hashlib.sha256(f.read_bytes()).hexdigest() for f in inputs},
                'adaptations': ['Remove empty-token login only in runtime copy', 'Absolute input paths and isolated output'],
                'generation': 'Original NF4 double quantization, BF16 compute, temperature=0.00001, max_new_tokens=25000 retained'}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    # No environment dump: credentials are never written to the manifest.
    os.chdir(stage)
    sys.path.insert(0, str(stage))
    from Concepts_relations_generate import Concepts_relations_generate
    from LLM_loader import llm
    model = llm.pipeline.model
    if any(str(v) in ('cpu', 'disk') for v in model.hf_device_map.values()):
        raise RuntimeError('Unexpected CPU/disk offload; inspect placement before generation')
    tokenizer = llm.pipeline.tokenizer
    from helper_functions import read_txt, load_cqs
    from langchain.prompts import PromptTemplate
    prompt = PromptTemplate(input_variables=['CQs'], template=read_txt(config['Paths']['Concepts_and_relationships_prompt_path'])).format(CQs=load_cqs(config['Paths']['CQs_path']))
    (output / 'prompt.txt').write_text(prompt)
    manifest.update(prompt_tokens=len(tokenizer(prompt)['input_ids']), model_commit=getattr(model.config, '_commit_hash', None), device_map=model.hf_device_map)
    if manifest['prompt_tokens'] + 25000 > model.config.max_position_embeddings:
        raise RuntimeError('Prompt plus original generation limit exceeds model context')
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    Concepts_relations_generate(config)
    manifest['peak_allocated_gib'] = [torch.cuda.max_memory_allocated(i)/2**30 for i in range(torch.cuda.device_count())]
    manifest['peak_reserved_gib'] = [torch.cuda.max_memory_reserved(i)/2**30 for i in range(torch.cuda.device_count())]
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    print('Raw response saved:', raw)


if __name__ == '__main__':
    main()
