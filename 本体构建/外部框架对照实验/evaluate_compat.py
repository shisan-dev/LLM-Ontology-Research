"""Run the identical evaluator on the separately persisted recovery cohort."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil

import external as e
import evaluate as evaluator
import parser_compat as compat


def main(action):
    original_out,original_runs=e.OUT,e.runs
    rows=e.read(compat.OUT/'runs.json');e.require_complete(rows)
    try:
        # A process-local binding, not source modification or a scorer change.
        e.OUT=compat.OUT
        e.runs=lambda:rows
        if action=='collect':
            cached=original_out/'evaluation/embedding-cache.json'
            if cached.exists():
                destination=e.OUT/'evaluation/embedding-cache.json'
                destination.parent.mkdir(parents=True,exist_ok=True)
                if not destination.exists():shutil.copy2(cached,destination)
            evaluator.collect()
        elif action=='score':evaluator.score()
        else:
            summary=e.read(e.OUT/'evaluation/summary.json')
            lines=['# E09 说明文字解析兼容修复','',
                   '这是同一轮的小规模工程恢复，不是新的独立重复。原始20份状态与分数保留不覆盖。作者Memoryless提示本来要求先输出说明；兼容层只移除RDF之前的说明，不改任何RDF。',
                   '', '方案在看任何F1分数前已单独提交、固定协议；复用已成功结果及部分原始响应，只为缺失CQ增加调用。失败仍计零。额外ODP知识和作者提示适配边界与主实验相同。']
            for view in e.PROTOCOL['views']:
                lines+=['','## '+view,'','| 模型 | 方法 | 类P | 类R | 类F1 | 属性P | 属性R | 属性F1 | 成功/总数 |','|---|---|---:|---:|---:|---:|---:|---:|---|']
                for x in summary:
                    if x['representation']!=view:continue
                    label={'deepseek-v4.1-flash-1017':'DeepSeek v4.1 Flash 1017','qwen3.8-flash':'Qwen 3.8 Flash（千问）'}[x['model']]
                    lines.append('| '+' | '.join([label,x['variant'],*[f"{100*x[m+'_mean']:.2f}%" for m in e.prior.METRICS],f"{x['success']}/{x['total']}"])+' |')
            (e.ROOT/'兼容修复结果.md').write_text('\n'.join(lines)+'\n')
            destination=e.ROOT/'results/parser-compat';destination.mkdir(parents=True,exist_ok=True)
            for name in ('scored.json','summary.json','results.csv'):
                shutil.copy2(e.OUT/'evaluation'/name,destination/name)
            e.save(destination/'recovery.json',{'states':len(rows),'success':sum(r['state']=='success' for r in rows),
                                              'new_requests':sum(len(r['new_request_ids']) for r in rows),
                                              'runs':rows})
            shutil.copy2(e.ROOT/'兼容修复结果.md',destination/'兼容修复结果.md')
            print(json.dumps({'compatibility_states':len(rows),'success':sum(r['state']=='success' for r in rows)}))
    finally:e.OUT,e.runs=original_out,original_runs


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['collect','score','report']);a=p.parse_args();main(a.action)
