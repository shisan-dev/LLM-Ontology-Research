"""Separate, versioned parser-compatibility recovery; primary E09 stays intact.

Chosen before scoring. Reuses recorded complete runs and valid partial responses;
only missing CQs are sent. This is engineering recovery, not a new independent trial.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import traceback

import external as e

OUT=e.OUT/'parser-compat'
EXTERNAL={'memoryless_author','ontogenia_no_patterns','ontogenia_patterns'}


def decode_compat(raw):
    try:return e.decode_rdf(raw),{'preamble_removed':False}
    except ValueError as original:
        start=re.search(r'(?m)^(?:@prefix\s|PREFIX\s|<\?xml\s|<rdf:RDF\b)',raw)
        if start is None or start.start()==0:raise original
        graph=e.decode_rdf(raw[start.start():])
        return graph,{'preamble_removed':True,'removed_characters':start.start()}


def checked(client,prompt,directory):
    directory.mkdir(parents=True,exist_ok=True)
    (directory/'prompt.txt').write_text(prompt)
    raw,error='',''
    for attempt in range(2):
        request=prompt if attempt==0 else prompt+'\nCorrect serialization only, without adding domain knowledge. Return one complete Turtle ontology. Parser error:\n'+error+'\nPrevious output:\n'+raw
        raw,meta=client.complete(request,max_tokens=e.PROTOCOL['max_tokens'])
        (directory/f'raw-{attempt+1}.txt').write_text(raw)
        try:
            graph,info=decode_compat(raw)
            e.save(directory/f'parse-{attempt+1}.json',{'valid':True,**info})
            return graph,raw,info
        except ValueError as exc:
            error=str(exc);e.save(directory/f'parse-{attempt+1}.json',{'valid':False,'error':error})
    raise ValueError('Compatibility serialization retry exhausted: '+error)


def recover(row):
    if row['state']=='success' or row['variant'] not in EXTERNAL:
        return {**row,'source_state':row['state'],'recovery':'unchanged_base','new_request_ids':[]}
    recoverable=False
    for rawfile in Path(row['output']).glob('cq-*/raw-*.txt'):
        try:
            _,info=decode_compat(rawfile.read_text())
            recoverable=recoverable or info['preamble_removed']
        except ValueError:pass
    if not row.get('error','').startswith('ValueError: Serialization retry exhausted:') or not recoverable:
        return {**row,'source_state':row['state'],'recovery':'unchanged_non_parser_failure','new_request_ids':[]}
    directory=OUT/'cells'/row['cell_id']/row['variant']
    if (directory/'run.json').exists():return e.read(directory/'run.json')
    directory.mkdir(parents=True,exist_ok=True)
    original=Path(row['output'])
    result={**row,'source_state':row['state'],'source_output':str(original),'output':str(directory),'state':'failed','recovery':'parser_compat_resume'}
    client=e.prior.previous.QueueClient(row['model'],row['cell_id']+'-'+row['variant']+'-compat',e.OUT)
    graph,previous=e.Graph(),''
    steps=[]
    try:
        for index,cq in enumerate(e.read(row['cq_file'])):
            source=original/f'cq-{index+1:03d}'
            valid=[]
            for rawfile in sorted(source.glob('raw-*.txt')):
                try:
                    parsed,info=decode_compat(rawfile.read_text())
                    valid.append((rawfile,parsed,info))
                except ValueError:pass
            # Successful original stages use the actual last successful attempt.
            original_success=[v for v in valid if e.read(v[0].parent/('parse-'+v[0].stem.split('-')[-1]+'.json')).get('valid')]
            if original_success:
                rawfile,part,info=original_success[-1];raw=rawfile.read_text()
                origin={'raw_source':str(rawfile),'sha256':e.digest(rawfile),'reused':True}
            elif valid:
                rawfile,part,info=valid[0];raw=rawfile.read_text()
                origin={'raw_source':str(rawfile),'sha256':e.digest(rawfile),'reused':True}
            else:
                prompt=e.author_prompt(row['variant'],cq['value'],row['domain'],previous)
                part,raw,info=checked(client,prompt,directory/f'cq-{index+1:03d}')
                origin={'reused':False}
            if row['variant']=='memoryless_author':
                for triple in part:graph.add(triple)
            else:graph,previous=part,raw
            steps.append({'cq_id':cq['id'],**origin,**info})
        result.update(e.persist_graph(graph,directory));result['state']='success'
        e.save(directory/'recovery-audit.json',steps)
    except Exception as exc:
        result['error']=type(exc).__name__+': '+str(exc)[:1500]
        (directory/'error.txt').write_text(traceback.format_exc())
    result['new_request_ids']=client.ids
    result['request_ids']=row['request_ids']+client.ids
    e.save(directory/'run.json',result)
    return result


def run():
    rows=e.runs();e.require_complete(rows)
    source_files=list((e.OUT/'cells').rglob('raw-*.txt'))+list((e.OUT/'cells').glob('*/*/run.json'))
    source_files += [Path(__file__),e.ROOT/'parser-compat-protocol.json']
    digest={str(p):e.digest(p) for p in source_files}
    frozen=OUT/'frozen-inputs.json'
    if frozen.exists() and e.read(frozen)['files']!=digest:raise ValueError('Recovery dependencies changed')
    e.save(frozen,{'files':digest,'selected_before_scoring':not (e.OUT/'evaluation/scored.json').exists()})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(recover,rows))
    e.require_complete(results)
    e.save(OUT/'runs.json',results)
    print(json.dumps({'states':len(results),'success':sum(r['state']=='success' for r in results),
                      'new_requests':sum(len(r['new_request_ids']) for r in results)},ensure_ascii=False))


if __name__=='__main__':run()
