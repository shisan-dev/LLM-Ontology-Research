"""Evaluation-only access to reference ontologies; generation never calls this."""
from __future__ import annotations
import argparse
import contextlib
import csv
import io
import json
from pathlib import Path
import shutil
import sys

import external as e
import semantic_scores as official
import evaluate_study as evaluator


def collect():
    rows = e.runs()
    e.require_complete(rows)
    cm,pm = official.modules()
    files = []
    for domain in e.PROTOCOL['domains']:
        source = e.prior.core.OLD/f'sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/ontology/sub_{domain}.owl'
        directory = e.OUT/'evaluation/gold'/domain
        directory.mkdir(parents=True,exist_ok=True)
        graph = e.Graph().parse(str(source))
        graph.serialize(destination=str(directory/'ontology.ttl'),format='turtle')
        e.save(directory/'source.json',{'path':str(source),'sha256':e.digest(source)})
        files.append(directory/'ontology.ttl')
    files += [Path(row['output'])/name for row in rows if row['state']=='success'
              for name in ('ontology.ttl','ontology.identifier.ttl')]
    texts = set()
    with contextlib.redirect_stdout(io.StringIO()):
        for path in files:
            texts.update(cm.normalize_text(x) for x in cm.extract_classes(str(path)))
            texts.update(pm.normalize_text(x.label) for x in pm.parse_properties(str(path)) if x.label)
    vectors = {}
    for path in (e.E08/'outputs/evaluation/embedding-cache.json',e.OUT/'evaluation/embedding-cache.json'):
        if path.exists():
            stored=e.read(path)
            if stored['model']!=e.PROTOCOL['embedding_model']:raise ValueError('Wrong embedding model')
            if any(len(v)!=1024 for v in stored['vectors'].values()):raise ValueError('Wrong embedding dimensions')
            vectors.update(stored['vectors'])
    e.save(e.OUT/'evaluation/embedding-texts.json',{'model':official.EMBEDDING_MODEL,'texts':sorted(texts)})
    e.save(e.OUT/'evaluation/embedding-cache.json',{'model':official.EMBEDDING_MODEL,'vectors':vectors})
    print(json.dumps({'texts':len(texts),'missing':len(texts-vectors.keys())}))


def score():
    runs=e.runs();e.require_complete(runs)
    stored=e.read(e.OUT/'evaluation/embedding-cache.json')
    if stored['model']!=official.EMBEDDING_MODEL:raise ValueError('Wrong embedding model')
    required=e.read(e.OUT/'evaluation/embedding-texts.json')['texts']
    if set(required)-stored['vectors'].keys():raise ValueError('Missing genuine vectors')
    cm,pm=official.configure(stored['vectors']);rows=[]
    for run in runs:
        for view,filename in [('original','ontology.ttl'),('prediction_identifier_only','ontology.identifier.ttl')]:
            row={**run,'representation':view}
            if run['state']=='success':
                aligned=evaluator.calculate(Path(run['output'])/filename,e.OUT/'evaluation/gold'/run['domain']/'ontology.ttl',cm,pm)
                e.save(Path(run['output'])/f'evaluation-{view}.json',aligned)
                row.update({f'{kind}_{m}':aligned[f'{kind}_score'][m] for kind in ('class','property') for m in ('precision','recall','f1')})
            else:row.update({m:0 for m in e.prior.METRICS})
            rows.append(row)
    e.save(e.OUT/'evaluation/scored.json',rows)
    summary=e.prior.aggregate(rows);e.save(e.OUT/'evaluation/summary.json',summary)
    with (e.OUT/'evaluation/results.csv').open('w',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=['model','domain','repeat','variant','representation','state',*e.prior.METRICS],extrasaction='ignore')
        writer.writeheader();writer.writerows(rows)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


def report():
    rows=e.read(e.OUT/'evaluation/scored.json');summary=e.read(e.OUT/'evaluation/summary.json')
    metas=[e.read(p) for p in (e.OUT/'transport/requests').glob('*/meta.json') if (p.parent/'request.json').exists()]
    embeddings=[e.read(p) for p in (e.OUT/'evaluation/new-embedding-requests').glob('*.json')]
    usage={'generation_attempts':len(metas),'generation_reported_tokens':sum((m.get('usage') or {}).get('total_tokens',0) for m in metas),
           'generation_unknown_usage':sum(not isinstance((m.get('usage') or {}).get('total_tokens'),int) for m in metas),
           'http_200':sum(m.get('http_status')==200 for m in metas),'embedding_requests':len(embeddings),
           'embedding_reported_tokens':sum((x.get('meta',{}).get('usage') or {}).get('total_tokens',0) for x in embeddings),
           'embedding_unknown_usage':sum(not isinstance((x.get('meta',{}).get('usage') or {}).get('total_tokens'),int) for x in embeddings)}
    if any(m.get('http_status')==200 and m.get('requested_model')!=m.get('served_model') for m in metas):raise ValueError('Served-model mismatch')
    frozen=e.read(e.OUT/'frozen-inputs.json')
    for collection in ('files','protected_main_source'):
        for path,digest in frozen[collection].items():
            if e.digest(path)!=digest:raise ValueError('Frozen file changed: '+path)
    by_id={m['job_id']:m for m in metas}
    costs=[]
    for run in e.runs():
        receipts=[by_id[x] for x in run['request_ids'] if x in by_id]
        costs.append({'cell_id':run['cell_id'],'variant':run['variant'],'requests':len(receipts),
                      'reported_tokens':sum((m.get('usage') or {}).get('total_tokens',0) for m in receipts),
                      'unknown_usage':sum((m.get('usage') or {}).get('total_tokens') is None for m in receipts)})
    info={'usage':usage,'cost_by_run':costs,'states':len(e.runs()),'success':sum(r['state']=='success' for r in e.runs()),
          'generation_dependencies_unchanged':len(frozen['files']),'main_source_unchanged':len(frozen['protected_main_source']),
          'adaptation':e.PROTOCOL['external_adapter'],'patterns_policy':e.PROTOCOL['patterns_policy'],
          'failures':[{'cell_id':r['cell_id'],'variant':r['variant'],'error':r.get('error')} for r in e.runs() if r['state']!='success']}
    e.save(e.OUT/'evaluation/report.json',info)
    names={'deepseek-v4.1-flash-1017':'DeepSeek v4.1 Flash 1017','qwen3.8-flash':'Qwen 3.8 Flash（千问）'}
    lines=['# E09 外部框架小试结果','', '2026-10-26；CQ4OE固定旧版本，wine 5 CQ、awo 7 CQ，两模型、五方法、各一轮。失败计零。已见开发数据，不据此宣布稳定优越。',
           '', '外部方法是作者提示适配，不是原论文全部设置的精确复现。模式组额外使用八个作者模式，包含野生动物相关知识；不带模式组分别报告。两组均使用2025提示与单独固定的2024程序文件。',
           '', '原样与预测英文ID显示都保留，参考本体标签不变。不剥离作者Cl_等ID前缀，不改身份或端点。作者相似度匹配分数不等于事实准确率；未验证CQ可回答性、完整SPIRES或OWL逻辑一致性。']
    for view in e.PROTOCOL['views']:
        lines+=['','## '+view,'','| 模型 | 方法 | 类P | 类R | 类F1 | 属性P | 属性R | 属性F1 | 成功/总数 |','|---|---|---:|---:|---:|---:|---:|---:|---|']
        for x in summary:
            if x['representation']!=view:continue
            values=[f"{100*x[m+'_mean']:.2f}%" for m in e.prior.METRICS]
            lines.append('| '+' | '.join([names[x['model']],x['variant'],*values,f"{x['success']}/{x['total']}"])+' |')
    lines+=['','## 实际用量','',json.dumps(usage,ensure_ascii=False,indent=2),
            '', '相同每次输出上限不等于相同总预算；逐CQ与模式库增加调用或输入量。未取得单价，不估金额。每组实际消耗见report.json。',
            '', '本次只有两领域一轮；不将同一结果的两种显示评分当作独立重复。没有自动扩大。Text2KGBench属于给定本体约束下的实例抽取，另设任务后再比较。']
    (e.ROOT/'结果解读.md').write_text('\n'.join(lines)+'\n')
    dest=e.ROOT/'results';dest.mkdir(exist_ok=True)
    for name in ('scored.json','summary.json','results.csv','report.json'):
        shutil.copy2(e.OUT/'evaluation'/name,dest/name)
    for name in ('protocol.json','source-manifest.json','结果解读.md'):
        shutil.copy2(e.ROOT/name,dest/name)
    e.save(dest/'SHA256.json',{p.name:e.digest(p) for p in dest.iterdir() if p.is_file() and p.name!='SHA256.json'})
    print(json.dumps(info,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['collect','score','report']);args=parser.parse_args()
    {'collect':collect,'score':score,'report':report}[args.action]()
