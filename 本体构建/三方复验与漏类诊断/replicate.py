"""E10 replication harness; reuse frozen generators, never load gold in run()."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import random
import shutil
import statistics
import sys
import traceback

ROOT = Path(__file__).resolve().parent
CHECKOUT = ROOT.parents[1]
E09 = CHECKOUT / '本体构建/外部框架对照实验'
sys.path.insert(0, str(E09))
import external as ext

read, save, digest = ext.read, ext.save, ext.digest
OUT = ROOT / 'outputs'
PROTOCOL = read(ROOT / 'protocol.json')


def design():
    return [{**c, 'cell_id':c['cell_id'].replace('-r', '-e10r', 1)}
            for c in ext.prior.design(PROTOCOL['repeats'], PROTOCOL['domains'])]


def require_complete(rows):
    expected = {(c['cell_id'],v) for c in design() for v in PROTOCOL['variants']}
    actual = Counter((r['cell_id'],r['variant']) for r in rows)
    if set(actual) != expected or any(n != 1 for n in actual.values()):
        raise ValueError('Missing, duplicate or unexpected E10 final states')


def paired_deltas(rows):
    expected = {(c['cell_id'],v,view) for c in design()
                for v in PROTOCOL['variants'] for view in PROTOCOL['views']}
    keyed = {(r['cell_id'],r['variant'],r['representation']):r for r in rows}
    if len(keyed) != len(rows) or set(keyed) != expected:
        raise ValueError('Incomplete or duplicate scored pairs; failures must remain zero rows')
    result = []
    for model in PROTOCOL['models'].values():
        cells = [c for c in design() if c['model']==model]
        for view in PROTOCOL['views']:
            for baseline in ('A_original','cq_direct'):
                pairs = [(keyed[c['cell_id'],'requirements_generic',view],
                          keyed[c['cell_id'],baseline,view]) for c in cells]
                result.append({'model':model,'representation':view,'candidate':'requirements_generic',
                               'baseline':baseline,'pairs':len(pairs),
                               **{m+'_delta':statistics.mean(a[m]-b[m] for a,b in pairs)
                                  for m in ext.prior.METRICS}})
    return result


def configure():
    # Only redirect storage, fixed design and protocol in this isolated process.
    # Existing generation implementations/prompts are reused without source edits.
    ext.OUT = OUT
    ext.PROTOCOL = PROTOCOL
    ext.design = design
    ext.require_complete = require_complete


def frozen_files():
    files = ext.prior.generation_dependencies()
    files += [E09 / x for x in ('external.py','evaluate.py')]
    files += [ROOT / x for x in ('replicate.py','protocol.json','transport.mjs')]
    files += [Path(c['cq_file']) for c in design()]
    files += [ext.prior.PROJECT/'本体构建/原版A复现实验/embed_cq4oe_a.mjs']
    return {str(p):digest(p) for p in sorted(set(files))}


def freeze():
    fingerprint = frozen_files()
    path = OUT / 'frozen-inputs.json'
    protected = read(E09/'outputs/frozen-inputs.json')['protected_main_source']
    for p,sha in protected.items():
        if digest(p)!=sha:raise ValueError('Main application changed before replication: '+p)
    record = {'files':fingerprint,'protected_main_source':protected,
              'dataset_commit':PROTOCOL['dataset_commit'],'frozen_before_generation':True}
    if path.exists():
        if read(path)!=record:raise ValueError('Frozen E10 dependencies changed; do not overwrite')
    else:save(path,record)


def run_old_cq(cell):
    directory = OUT/'cells'/cell['cell_id']/'cq_direct'
    directory.mkdir(parents=True,exist_ok=True)
    if (directory/'run.json').exists():return read(directory/'run.json')
    client = ext.prior.previous.QueueClient(cell['model'],cell['cell_id']+'-cq_direct',OUT)
    record = {**cell,'variant':'cq_direct','state':'failed','output':str(directory),
              'cq_sha256':digest(cell['cq_file'])}
    try:
        cqs = read(cell['cq_file'])
        fragments = [ext.prior.previous.generate(client,ext.prior.core.generation_prompt(cqs,cq),
                     directory/f'fragment-{i:03d}') for i,cq in enumerate(cqs)]
        ext.prior.previous.emit(fragments,directory)
        graph = ext.Graph().parse(str(directory/'ontology.ttl'),format='turtle')
        record.update(ext.persist_graph(graph,directory))
        record['state']='success'
    except Exception as exc:
        record['error']=type(exc).__name__+': '+str(exc)[:1500]
        (directory/'error.txt').write_text(traceback.format_exc())
    record['request_ids']=client.ids
    save(directory/'run.json',record)
    return record


def run():
    freeze();configure()
    cells=design();save(OUT/'planned-cells.json',cells)
    jobs=[(c,v) for c in cells for v in PROTOCOL['variants']]
    random.Random(2026102601).shuffle(jobs)
    with ThreadPoolExecutor(max_workers=PROTOCOL['concurrency']) as pool:
        futures=[pool.submit(run_old_cq,c) if v=='cq_direct' else pool.submit(ext.run_variant,c,v)
                 for c,v in jobs]
        for future in as_completed(futures):
            row=future.result();print(row['cell_id'],row['variant'],row['state'],flush=True)
    rows=ext.runs();require_complete(rows);save(OUT/'runs.json',rows)
    print(json.dumps({'states':len(rows),'success':sum(r['state']=='success' for r in rows)}))


def collect():
    configure()
    # Merge only existing genuine vectors of the fixed embedding model.
    vectors={}
    for path in [ext.E08/'outputs/evaluation/embedding-cache.json',
                 E09/'outputs/evaluation/embedding-cache.json',
                 E09/'outputs/parser-compat/evaluation/embedding-cache.json',
                 OUT/'evaluation/embedding-cache.json']:
        if path.exists():
            stored=read(path)
            if stored['model']!=PROTOCOL['embedding_model']:raise ValueError('Wrong embedding model')
            vectors.update(stored['vectors'])
    save(OUT/'evaluation/embedding-cache.json',{'model':PROTOCOL['embedding_model'],'vectors':vectors})
    import evaluate
    evaluate.collect()


def score():
    configure()
    import evaluate
    evaluate.score()


def report():
    configure()
    rows=read(OUT/'evaluation/scored.json');pairs=paired_deltas(rows)
    runs=ext.runs();require_complete(runs)
    for group in ('files','protected_main_source'):
        for p,sha in read(OUT/'frozen-inputs.json')[group].items():
            if digest(p)!=sha:raise ValueError('Frozen file changed: '+p)
    metas={p.parent.name:read(p) for p in (OUT/'transport/requests').glob('*/meta.json')
           if (p.parent/'request.json').exists()}
    ids={x for r in runs for x in r['request_ids']}
    if ids!=metas.keys():raise ValueError('Request accounting mismatch')
    if any(m.get('http_status')==200 and m.get('requested_model')!=m.get('served_model') for m in metas.values()):
        raise ValueError('Served model mismatch')
    usage={'requests':len(metas),'reported_tokens':sum((m.get('usage') or {}).get('total_tokens',0) for m in metas.values()),
           'unknown_usage':sum(not isinstance((m.get('usage') or {}).get('total_tokens'),int) for m in metas.values()),
           'http_200':sum(m.get('http_status')==200 for m in metas.values())}
    summary=ext.prior.aggregate(rows)
    info={'states':len(runs),'success':sum(r['state']=='success' for r in runs),'generation':usage,
          'paired_deltas':pairs,'frozen_dependencies_unchanged':len(read(OUT/'frozen-inputs.json')['files']),
          'scope':PROTOCOL['scope'],'two_views_are_not_independent_repeats':True}
    embeddings=[read(p) for p in (OUT/'evaluation/new-embedding-requests').glob('*.json')]
    info['embedding']={'requests':len(embeddings),'reported_tokens':sum((x['meta'].get('usage') or {}).get('total_tokens',0) for x in embeddings),
                       'unknown_usage':sum(not isinstance((x['meta'].get('usage') or {}).get('total_tokens'),int) for x in embeddings)}
    dest=ROOT/'results';dest.mkdir(exist_ok=True)
    for name in ('scored.json','summary.json','results.csv'):
        shutil.copy2(OUT/'evaluation'/name,dest/name)
    (dest/'results.csv').write_bytes((dest/'results.csv').read_bytes().replace(b'\r\n',b'\n'))
    save(dest/'verification.json',info);save(dest/'paired-deltas.json',pairs)
    save(dest/'protocol.json',PROTOCOL)
    save(dest/'frozen-inputs.json',read(OUT/'frozen-inputs.json'))
    lines=['# E10 三方新鲜复验结果','','两个已见开发领域、两次预先固定的新重复。失败计零。预测英文ID仅改变标签，参考标签不变。',
           '', '| 模型 | 方法 | 类P | 类R | 类F1 | 属性F1 | 类F1两轮均值的样本标准差 | 成功/总数 |',
           '|---|---|---:|---:|---:|---:|---:|---|']
    for s in summary:
        if s['representation']!='prediction_identifier_only':continue
        lines.append('| '+' | '.join([s['model'],s['variant'],*[f"{s[x+'_mean']*100:.2f}%" for x in ('class_precision','class_recall','class_f1','property_f1')],
                                     f"{s['class_f1_sd']*100:.2f}个百分点",f"{s['success']}/{s['total']}"])+' |')
    lines+=['','原样完整表见results.csv；DeepSeek原样标签错位与英文ID视图必须分开，不用较高值替代原表。',
            '两轮标准差只是两个两领域均值之间的波动，不是领域间误差或显著性结论。',
            '', '用量：'+json.dumps(usage,ensure_ascii=False),'', '未自动扩大；未修改正式默认。没有验证事实、完整OWL推理或CQ回答。']
    (ROOT/'复验结果.md').write_text('\n'.join(lines)+'\n')
    save(dest/'SHA256.json',{p.name:digest(p) for p in sorted(dest.iterdir()) if p.is_file() and p.name!='SHA256.json'})
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['freeze','run','collect','score','report'])
    args=parser.parse_args();globals()[args.action]()
