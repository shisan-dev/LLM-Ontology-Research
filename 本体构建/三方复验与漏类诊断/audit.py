"""Offline, gold-aware diagnosis only. Never imported by generation/transport."""
from __future__ import annotations
from collections import Counter, defaultdict
import contextlib
import io
import json
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parent
CHECKOUT=ROOT.parents[1]
E08=CHECKOUT/'本体构建/覆盖优化实验'
E09=CHECKOUT/'本体构建/外部框架对照实验'
sys.path.insert(0,str(E08))
import experiment as e
import semantic_scores as official
from rdflib import Graph, RDF, RDFS, OWL, URIRef


def names(fragments):
    return {c['name'] for f in fragments for c in f['classes']}


def means(rows,model,variant,domains=None):
    selected=[x for x in rows if x['model']==model and x['variant']==variant
              and (domains is None or x['domain'] in domains)]
    return {'model':model,'variant':variant,'domains':domains or e.PROTOCOL['domains'],
            'states':len(selected),'success':sum(x['state']=='success' for x in selected),
            **{m:statistics.mean(x[m] for x in selected) for m in e.METRICS}}


def main():
    dest=ROOT/'results';dest.mkdir(exist_ok=True)
    old=e.read(E08/'results/identifier_diagnostic.json')['per_run']
    raw=e.read(E08/'outputs/evaluation/scored.json')
    new=[x for x in e.read(E09/'results/parser-compat/scored.json')
         if x['representation']=='prediction_identifier_only']
    variants=['A_original','cq_direct','requirements','requirements_generic']
    models=list(e.PROTOCOL['models'].values())
    scopes=[{'study':'E08','view':'prediction_identifier_only',**means(old,m,v,d)}
            for m in models for v in variants for d in (None,['wine','awo'])]
    scopes += [{'study':'E09','view':'prediction_identifier_only',**means(new,m,v,['wine','awo'])}
               for m in models for v in ('A_original','requirements_generic')]
    scopes += [{'study':'E08','view':'original',**means([r for r in raw if r['representation']=='original'],m,v)}
               for m in models for v in variants]
    a=e.read(E08/'outputs/frozen-inputs.json')['files']
    b=e.read(E09/'outputs/frozen-inputs.json')['files']
    common=sorted(set(a)&set(b))
    assert all(a[p]==b[p] for p in common)
    comparison={'scope_rows':scopes,'common_generation_dependencies':len(common),
                'all_common_dependencies_identical':True,
                'common_dependency_hashes':{p:a[p] for p in common},
                'warning':'E08 six-domain versus E09 two-domain is not an algorithm gain; within-two-domain independent generations vary, including a DeepSeek decrease. No causal partition from these non-randomized cohorts.'}
    e.save(dest/'historical-scope-comparison.json',comparison)

    cm,_=official.modules();traces=[];preservation=[];patch_counts=Counter()
    for run in old:
        if run['state']!='success' or run['variant']=='A_original':continue
        folder=Path(run['output'])
        fragments=e.read(folder/'fragments.json')
        fragment_names=names(fragments)
        im_names={c['id'] for c in e.read(folder/'stage_merge/intermediate_model.json')['classes']}
        graph=Graph().parse(str(folder/'ontology.ttl'),format='turtle')
        graph_names={e.core.local_name(u) for kind in (OWL.Class,RDFS.Class)
                     for u in graph.subjects(RDF.type,kind) if isinstance(u,URIRef)}
        preservation.append({'cell_id':run['cell_id'],'variant':run['variant'],
                             'fragment_count':len(fragment_names),'intermediate_count':len(im_names),'export_count':len(graph_names),
                             'lost_fragment_to_merge':sorted(fragment_names-im_names),
                             'lost_merge_to_export':sorted(im_names-graph_names)})
        if run['variant']!='requirements_generic':continue
        base=folder.parent/'requirements'
        plan=e.read(base/'requirements.json')['requirements']
        candidates=defaultdict(list)
        for req in plan:
            for item in req['concepts']:
                candidates[item['name'].casefold()].append({'cq_id':req['cq_id'],**item})
        draft_fragments=e.read(base/'fragments.json')
        draft=names(draft_fragments)
        draft_unresolved=[x for f in draft_fragments for x in f.get('unresolved',[])]
        audit=e.read(folder/'patch-audit.json')
        patch_counts.update('accepted_'+x['kind'] for x in audit['accepted'])
        patch_counts.update('rejected_'+x['reason'] for x in audit['rejected'])
        evaluation=e.read(folder/'evaluation-prediction-identifier.json')
        aligned={x['gold_term'] for x in evaluation['class_alignment'].values()}
        with contextlib.redirect_stdout(io.StringIO()):
            gold=cm.extract_classes(str(E08/'outputs/evaluation/gold'/run['domain']/'ontology.ttl'))
        missing=sorted(set(gold)-aligned)
        assert len(missing)==evaluation['class_score']['fn']
        for term in missing:
            key=term.casefold();entries=candidates[key]
            in_final=key in {x.casefold() for x in fragment_names}
            in_draft=key in {x.casefold() for x in draft}
            reps={x['representation'] for x in entries}
            if in_final:category='exact_identifier_present_but_unaligned'
            elif in_draft:category='draft_exact_name_missing_from_final'
            elif 'class' in reps:category='planned_exact_class_absent_from_final'
            elif entries:category='plan_exact_name_only_nonclass_or_uncertain'
            else:category='no_exact_named_plan_entry'
            traces.append({'model':run['model'],'domain':run['domain'],'cell_id':run['cell_id'],
                           'reference_label':term,'category':category,'exact_plan_entries':entries,
                           'draft_exact_identifier_present':in_draft,'final_exact_identifier_present':in_final,
                           'related_draft_unresolved':[x for x in draft_unresolved if key in json.dumps(x,ensure_ascii=False).casefold()],
                           'final_class_ids':sorted(fragment_names),
                           'boundary':'Exact case-insensitive name trace only. Synonyms, modeling alternatives and semantic obligations require manual review; this category is not an entailment or causal label.'})
    data={'scope':'E08 successful requirements_generic runs; fixed six-domain cohort with one failed DeepSeek SWO run retained separately.',
          'new_model_requests':0,'candidate_successful_runs':11,'candidate_failed_runs':1,
          'unmatched_reference_name_counts':dict(Counter(t['category'] for t in traces)),
          'patch_operation_counts':dict(patch_counts),'unmatched_reference_traces':traces,
          'all_successful_structured_runs_stage_preservation':preservation,
          'lost_fragment_ids_total':sum(len(x['lost_fragment_to_merge']) for x in preservation),
          'lost_export_ids_total':sum(len(x['lost_merge_to_export']) for x in preservation),
          'important':'The unmatched reference names are diagnostic labels, not generation input. Never feed these gold traces back into the same development test and claim held-out improvement.'}
    e.save(dest/'missing-class-audit.json',data)
    lines=['# 为什么分数变好：核算与改动对照','','2026-10-26；从E08/E09既存输出重算，没有新生成调用。',
           '', '## 先把统计范围对齐','','千问当前候选类F1：E08六领域56.91%；E08相同wine/awo两领域74.52%；E09两领域77.44%。',
           '数值上20.53个百分点的表面差距，可以写成17.61个百分点的汇总范围差与2.92个百分点的两轮输出差；这只是算术拆分，不能把任何部分解释为已识别的因果贡献。',
           'DeepSeek相同两领域同候选从82.38%变为76.30%，说明不能只凭千问单轮上涨宣布算法再次改进。',
           f'E08/E09共{len(common)}项生成依赖完全相同。Memoryless解析恢复、外部ODP模式均未修改当前候选。',
           '', '## 三个版本的实际区别','',
           '| 环节 | 原版A领域适配 | 最初逐CQ融合版的研究适配 | 当前候选 |',
           '|---|---|---|---|',
           '| 需求分析 | 作者全局概念与关系清单 | 无显式独立规划；全部CQ仅作命名上下文 | 一次分析全部CQ，为每条列候选类/值/实例/不确定及理由 |',
           '| 生成 | 基于计划整体生成RDF | 每个目标CQ独立生成JSON片段 | 基于全局需求整体生成JSON本体 |',
           '| 结构处理 | 作者RDF解码 | 结构化校验→合并→LinkML/OWL | 继续使用结构化校验→合并→LinkML/OWL |',
           '| 补全 | 此基线无当前补丁步骤 | 此对照无新补丁步骤 | 一般审查后只增不删，禁止改旧身份、端点 |',
           '| 已验证边界 | 作者流程领域适配 | 不是完整SPIRES实例抽取 | 不含外部Ontogenia ODP；不是完整SPIRES |',
           '', '## 同一轮六领域、同一英文ID评分视图','',
           '| 模型 | 方法 | 类P | 类R | 类F1 | 属性F1 |',
           '|---|---|---:|---:|---:|---:|']
    for s in scopes:
        if s['study']=='E08' and s['view']=='prediction_identifier_only' and len(s['domains'])==6:
            lines.append('| '+' | '.join([s['model'],s['variant'],*[f"{s[k]*100:.2f}%" for k in ('class_precision','class_recall','class_f1','property_f1')]])+' |')
    lines+=['', '千问新候选比A类F1高4.73个百分点，属性F1高11.01个百分点；但类R 52.84%仍略低于A的53.53%。DeepSeek新候选类F1仍低于A。不要概括为所有模型召回都超过A。',
            '', '## 评分标签影响','',
            '千问六领域当前候选原样类F1 47.53%，预测英文ID视图56.91%；约9.37个百分点来自标签表示切换，同一张图的非标签三元组不变。原表未被替换。',
            'DeepSeek E09当前候选原样为0，ID视图76.30%；默认标签回退并未自动修好。正式可选identifier导出与生产默认preferred应分开。',
            '', '## 补全带来的直接可观察变化','',
            'E08千问同一需求草稿一般补全前：类F1 51.68%、属性F1 22.67%；补全后56.91%、33.79%。这是共享同一草稿的增量对照。仍没有排除额外模型调用预算的作用。',
            'DeepSeek同一草稿一般补全前后类F1均53.67%，属性F1 21.98%→33.41%；它主要补到了关系，没有解决类召回。',
            '', '## 漏类离线轨迹','',
            f'检查{len(preservation)}份成功结构化输出：片段到中间模型丢失{data["lost_fragment_ids_total"]}个类ID；中间模型到OWL丢失{data["lost_export_ids_total"]}个类ID。这里只检查已有类身份保留，不证明合并语义正确。',
            '当前候选11份成功结果的未对齐参考名称，按精确名称追踪统计：'+json.dumps(data['unmatched_reference_name_counts'],ensure_ascii=False),
            '这些是名称轨迹，不是语义漏类的自动结论；同义词、类/值/实例建模替代仍需逐项判断。失败SWO不能混入成功轨迹来掩盖，仍保留在主分母。',
            '具体例子：千问wine需求计划列出RedWine/WhiteWine，但草稿unresolved明确选择Wine→hasColor→WineColor的建模方式，未创建这两个类。它不是简单忘写，而是与参考分类法不同；模型给出的理由也不等于正确的本体工程原则。Bordeaux则在需求中被判为实例。只加模型调用或关系不一定能改变这类决策。',
            '', '## 下一步','',
            '先完成已提交协议的三方两次新重复，再决定是否开发候选扩展。优先查需求阶段未列出的概念、被判成值/实例的概念，以及补丁只允许已计划类所形成的召回上限。',
            '不得把参考本体缺项清单直接输入同一测试生成流程后宣称泛化提高。']
    (ROOT/'为什么变好与版本对照.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps({k:v for k,v in data.items() if k not in ('unmatched_reference_traces','all_successful_structured_runs_stage_preservation')},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
