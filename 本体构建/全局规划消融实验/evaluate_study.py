"""Evaluation-only access to frozen gold, separate from generation."""
from __future__ import annotations
import argparse,contextlib,io,json,csv,hashlib,statistics
from collections import defaultdict
from pathlib import Path
from rdflib import Graph,RDF,OWL
import study_core as core
pilot=core.legacy()
import semantic_scores as official
ROOT=core.HERE;OUT=ROOT/'outputs'
read=pilot.read_json;save=pilot.save_json
METRICS=('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1')


def historical():
 source=core.PROJECT/'reports/group-meeting/2026-10-24-CQ4OE原版A对照/完整结果.json'
 rows=[]
 for old in read(source)['per_run']:
  if old['strategy'] not in {'all_at_once','cq_by_cq'}:continue
  tag={'deepseek-v4.1-flash-1017':'deepseek','qwen3.8-flash':'qwen','deepseek-v4-pro':'pro'}[old['model']]
  directory=OUT/'historical'/f"{tag}-r{old['repeat']}-{old['domain']}"/old['strategy'];directory.mkdir(parents=True,exist_ok=True)
  row={**old,'variant':old['strategy'],'cohort':'historical','source_output':old['output'],'output':str(directory)}
  src=Path(old['output'])/'ontology.ttl'
  if src.exists():
   (directory/'ontology.ttl').write_bytes(src.read_bytes())
   g=Graph().parse(str(src),format='turtle');h,meta=core.canonicalize_graph(g);h.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle');save(directory/'canonicalization.json',meta)
   row['state']='success';row['source_ttl_sha256']=hashlib.sha256(src.read_bytes()).hexdigest()
  else:row['state']='failed'
  rows.append(row)
 save(OUT/'analysis/historical_runs.json',rows)
 return rows


def rows():
 data=read(OUT/'analysis/historical_runs.json') if (OUT/'analysis/historical_runs.json').exists() else []
 p=OUT/'analysis/ontology_runs.json'
 if p.exists():data+=[{**x,'cohort':'live'} for x in read(p)]
 p=OUT/'analysis/control_runs.json'
 if p.exists():data+=[{**x,'cohort':'live'} for x in read(p)]
 return data


def gold_files():
 result={}
 for domain in core.DOMAINS:
  source=core.OLD/f'sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/ontology/sub_{domain}.owl'
  directory=OUT/'evaluation/gold'/domain;directory.mkdir(parents=True,exist_ok=True)
  graph=Graph().parse(str(source));graph.serialize(destination=str(directory/'ontology.ttl'),format='turtle')
  other,meta=core.canonicalize_graph(graph);other.serialize(destination=str(directory/'ontology.canonical.ttl'),format='turtle')
  save(directory/'policy.json',{'source':str(source),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),**meta})
  result[domain]=directory
 return result


def collect():
 cm,pm=official.modules();gold=gold_files();files=set()
 for directory in list(gold.values())+[Path(r['output']) for r in rows() if r['state']=='success']:
  files.update(x for x in directory.glob('ontology*.ttl'))
 texts=set()
 with contextlib.redirect_stdout(io.StringIO()):
  for file in files:
   texts.update(cm.normalize_text(x) for x in cm.extract_classes(str(file)))
   texts.update(pm.normalize_text(x.label) for x in pm.parse_properties(str(file)) if x.label)
 save(OUT/'evaluation/embedding-texts.json',{'model':official.EMBEDDING_MODEL,'texts':sorted(texts),'source_ontology_files':len(files)})
 print(json.dumps({'ontology_files':len(files),'required_embeddings':len(texts)}))


def calculate(pred,gold,cm,pm):
 with contextlib.redirect_stdout(io.StringIO()):
  predicted=cm.extract_classes(str(pred));reference=cm.extract_classes(str(gold))
  tables={m:cm.compute_full_score_table(predicted,reference,m,model_id=official.EMBEDDING_MODEL if m=='semantic' else None) for m in official.METHODS}
  best,trace=cm.build_best_class_map_top_n(tables,top_n=3,final_threshold=.6,return_trace=True)
  p=pm.eval_label_matching(pm.parse_properties(str(gold)),pm.parse_properties(str(pred)),official.METHODS,model_id=official.EMBEDDING_MODEL,top_n=3,final_threshold=.7)
 tp=len(best);precision=tp/len(predicted) if predicted else 0;recall=tp/len(reference) if reference else 0
 c={'tp':tp,'fp':len(predicted)-tp,'fn':len(reference)-tp,'precision':precision,'recall':recall,'f1':2*precision*recall/(precision+recall) if precision+recall else 0}
 return {'class_score':c,'class_alignment':best,'class_trace':trace,'property_score':p['overall'],'property_details':p}


def score():
 data=read(OUT/'evaluation/embedding-cache.json');cache=data['vectors'];required=read(OUT/'evaluation/embedding-texts.json')['texts']
 missing=[x for x in required if x not in cache]
 if missing:raise ValueError(f'Missing {len(missing)} stored embedding vectors')
 cm,pm=official.configure(cache);gold=gold_files();results=[]
 for row in rows():
  for representation,filename in [('original','ontology.ttl'),('canonical','ontology.canonical.ttl')]:
   pred=Path(row['output'])/filename;reference=gold[row['domain']]/filename
   record={k:row.get(k) for k in ['cohort','model','tag','domain','repeat','variant','state','output','request_ids','source_variant','review_policy']};record['representation']=representation
   if row['state']=='success' and pred.exists():
    signature=hashlib.sha256(pred.read_bytes()+reference.read_bytes()+b'top3-class.6-property.7-qwen1024').hexdigest()
    path=Path(row['output'])/f'evaluation-{representation}.json'
    if path.exists() and read(path).get('signature')==signature:aligned=read(path)
    else:aligned={'signature':signature,**calculate(pred,reference,cm,pm)};save(path,aligned)
    record.update({f'{kind}_{metric}':aligned[f'{kind}_score'][metric] for kind in ('class','property') for metric in ('precision','recall','f1')})
    record['class_tp']=aligned['class_score']['tp'];record['class_fp']=aligned['class_score']['fp'];record['class_fn']=aligned['class_score']['fn']
   else:record.update({k:0 for k in METRICS})
   results.append(record)
 save(OUT/'analysis/evaluated_runs.json',results)
 print(json.dumps({'evaluated_rows':len(results),'original_and_canonical_separate':True}))
 return results


def usage():
 requests={};served=defaultdict(int)
 for path in (OUT/'transport/requests').glob('*/meta.json'):
  if not (path.parent/'request.json').exists():continue
  m=read(path);u=m.get('usage') or {};requests[path.parent.name]={'tokens':u.get('total_tokens'),'http_status':m.get('http_status'),'finish_reason':m.get('finish_reason'),'requested':m.get('requested_model'),'served':m.get('served_model')}
  if m.get('http_status')==200:served[(m.get('requested_model'),m.get('served_model'))]+=1
 embeddings=[read(p) for p in (OUT/'evaluation/new-embedding-requests').glob('*.json')]
 return {'generation_attempts':len(requests),'http_200':sum(x['http_status']==200 for x in requests.values()),'generation_reported_tokens':sum(x['tokens'] or 0 for x in requests.values()),'generation_usage_unknown':sum(x['tokens'] is None for x in requests.values()),'embedding_attempts':len(embeddings),'embedding_reported_tokens':sum((x.get('meta',{}).get('usage') or {}).get('total_tokens',0) for x in embeddings),'served_models':[{'requested':a,'served':b,'requests':n} for (a,b),n in served.items()]},requests


def aggregate(data):
 grouped=defaultdict(list)
 for x in data:grouped[(x['cohort'],x['model'],x['variant'],x['representation'])].append(x)
 result=[]
 for (cohort,model,variant,representation),group in grouped.items():
  repeats=[]
  for repeat in sorted({x['repeat'] for x in group}):
   values=[x for x in group if x['repeat']==repeat]
   repeats.append({'repeat':repeat,'domains':len(values),**{m:statistics.mean(x[m] for x in values) for m in METRICS}})
  full=len(group)==18 and all(x['domains']==6 for x in repeats)
  result.append({'cohort':cohort,'model':model,'variant':variant,'representation':representation,'attempts':len(group),'successes':sum(x['state']=='success' for x in group),'full_six_domain_three_repeat':full,'repeats':repeats,**{m:{'mean':statistics.mean(x[m] for x in repeats),'sd':statistics.stdev(x[m] for x in repeats) if len(repeats)>1 else None} for m in METRICS}})
 return result


def contrasts(data):
 pairs=[('all_planned','all_direct','planning_with_all_questions'),('cq_planned','cq_direct','planning_with_per_CQ'),('all_coverage','all_direct','coverage_prompt_only'),('all_planned_targeted','all_planned','targeted_after_planned_all'),('cq_planned_targeted','cq_planned','targeted_after_planned_per_CQ'),('all_planned_targeted','all_planned_review','targeted_vs_generic_same_stage_count'),('all_planned','A_shared_plan','structured_vs_author_shared_plan'),('all_planned','all_reflection_control','planning_vs_general_deliberation_same_stage_count')]
 results=[]
 for model in core.MODELS.values():
  for representation in ('original','canonical'):
   by={(x['variant'],x['domain'],x['repeat']):x for x in data if x['cohort']=='live' and x['model']==model and x['representation']==representation}
   for newer,base,name in pairs:
    values=[]
    for domain in core.DOMAINS:
     for repeat in (1,2,3):
      a=by.get((newer,domain,repeat));b=by.get((base,domain,repeat))
      if a and b:values.append({'domain':domain,'repeat':repeat,'both_success':a['state']==b['state']=='success',**{m:a[m]-b[m] for m in METRICS}})
    if values:
     common=[x for x in values if x['both_success']]
     results.append({'model':model,'representation':representation,'contrast':name,'newer':newer,'baseline':base,'pairs':len(values),'common_success_pairs':len(common),**{m:statistics.mean(x[m] for x in values) for m in METRICS},'common_success_delta':{m:statistics.mean(x[m] for x in common) if common else None for m in METRICS},'per_pair':values})
 return results


def mapping_audit():
 result=[]
 for domain in core.DOMAINS:
  cq=read(core.OLD/f'sources/cq4oe/CQ2Onto/competency_question/{domain}_cq2onto_cqs.json');ids={c['id'] for c in cq}
  path=core.OLD/f'sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/axioms/{domain}_axiom_gold.json';d=read(path)
  nums={str(n) for ax in d.get('gold_axioms',[]) for n in ax.get('cq_numbers',[])}
  result.append({'domain':domain,'input_cq_count':len(ids),'gold_cq_reference_count':len(nums),'unmatched_gold_references':sorted(nums-ids),'cq_definitions_count':len(d.get('cq_definitions',[]))})
 save(OUT/'analysis/cq-mapping-audit.json',result)
 return result


def report():
 data=read(OUT/'analysis/evaluated_runs.json');summary=aggregate(data);effects=contrasts(data);cost,requests=usage();audit=mapping_audit()
 structural=[]
 for run in rows():
  if run.get('cohort')!='live' or not run.get('source_variant'):continue
  directory=Path(run['output']);rp=directory/'review.json';before=directory.parent/run['source_variant']/'projection.json'
  if rp.exists() and before.exists():
   review=read(rp);initial=core.verify_requirements(review,read(before));after=directory/'projection.json'
   record={'model':run['model'],'variant':run['variant'],'domain':run['domain'],'repeat':run['repeat'],**initial}
   if after.exists():
    patched=core.verify_requirements(review,read(after));record['after_patch']=patched
    transitions=[]
    for old,new in zip(initial['reviews'],patched['reviews']):
     for a,b in zip(old['requirements'],new['requirements']):transitions.append((a['exact_structure'],b['exact_structure']))
    record['fixed_candidate_requirement_transitions']={'total':len(transitions),'missing_to_covered':sum(a=='missing' and b=='covered' for a,b in transitions),'covered_to_missing':sum(a=='covered' and b=='missing' for a,b in transitions),'scope':'Same checker-proposed candidates before/after, not independently validated CQ answerability'}
   structural.append(record)
 save(OUT/'analysis/structural-reviews.json',structural)
 save(OUT/'analysis/summary.json',{'summary':summary,'paired_contrasts':effects,'usage':cost,'evaluation':'Original and canonical separately; author top3 with fixed Qwen embeddings, not default leaderboard','cq_mapping_audit':audit})
 with (OUT/'analysis/results.csv').open('w',newline='') as f:
  keys=['cohort','model','variant','representation','domain','repeat','state',*METRICS];w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore');w.writeheader();w.writerows(data)
 names={**core.MODELS,'pro':'deepseek-v4-pro'};display={'deepseek-v4.1-flash-1017':'DeepSeek v4.1 Flash 1017','qwen3.8-flash':'Qwen 3.8 Flash（千问）','deepseek-v4-pro':'DeepSeek v4.0 Pro'}
 lines=['# 全局规划消融实验结果','', '这是独立实验目录的真实结果；正式A+B与旧材料未覆盖。原样与只改标签的表示诊断分别报告。生成时未读取参考本体。','', '## 当前覆盖与实际用量','',json.dumps(cost,ensure_ascii=False,indent=2),'']
 for representation in ('original','canonical'):
  lines+=['## '+('原样评价' if representation=='original' else '统一英文ID显示的表示诊断'),'','| 模型 | 方法 | 类P | 类R | 类F1 | 属性P | 属性R | 属性F1 | 成功/尝试 | 范围 |','|---|---|---:|---:|---:|---:|---:|---:|---:|---|']
  order=core.VARIANTS+('all_reflection_control',)
  for x in sorted((x for x in summary if x['cohort']=='live' and x['representation']==representation),key=lambda x:(x['model'],order.index(x['variant']))):
   vals=['%.2f%%'%(100*x[m]['mean']) for m in METRICS]
   lines.append('| '+' | '.join([display[x['model']],x['variant'],*vals,f"{x['successes']}/{x['attempts']}",'六域三轮' if x['full_six_domain_three_repeat'] else '部分运行，非全量结论'])+' |')
 lines+=['','## 对照解释','','四组核心比较必须固定生成方式再看规划开关；A共享同一规划，但输出格式和PROV-O上下文仍不同。规划增加调用，不能把所有差值解释成严格等计算预算的纯内容效应。定点补全与一般复查阶段数及上限一致，实际tokens另记。','', '共享规划和初始本体只算一次物理调用；不能将每组依赖成本相加当成总消耗。未知usage不按零费用，未取得单价，不推测货币金额。','', '统一表示只改RDFS标签，所有类/属性URI、端点及非标签三元组保持；其分数变化不是新的生成能力。原样分数与历史报告保持可追溯。','', '需求检查是模型提出的结构要求与缺口，不把它自评的covered当作真实可回答性。金标准CQ编号映射的审计见cq-mapping-audit.json；本轮不伪造完整查询可回答率。可加载LinkML不等于完整SPIRES或事实准确。','', '完整数据、配对差值和失败均保存在analysis/，原始提示/响应/usage在transport/及cells/，未提交Git。']
 (OUT/'研究结果.md').write_text('\n'.join(lines)+'\n')
 print(json.dumps({'summary_groups':len(summary),'contrasts':len(effects),'usage':cost},ensure_ascii=False))


if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('action',choices=['historical','collect','score','report']);a=p.parse_args()
 if a.action=='historical':print(json.dumps({'historical_runs':len(historical())}))
 elif a.action=='collect':collect()
 elif a.action=='score':score()
 else:report()
