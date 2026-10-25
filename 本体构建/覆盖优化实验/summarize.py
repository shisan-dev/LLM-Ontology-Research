"""Summarize saved E08 measurements only; never starts generation or scoring."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs'


def request_usage(metas, request_ids):
    selected = [metas.get(key, {}) for key in sorted(set(request_ids))]
    known = [(row.get('usage') or {}).get('total_tokens') for row in selected]
    return {'requests': len(selected),
            'http_200': sum(row.get('http_status') == 200 for row in selected),
            'reported_tokens': sum(n for n in known if isinstance(n, int)),
            'missing_usage': sum(not isinstance(n, int) for n in known)}


def paired_delta(rows, model, variant, baseline, metric, representation='original'):
    def select(name):
        selected = [r for r in rows if r['model'] == model and r['variant'] == name
                    and r['representation'] == representation]
        result = {(r['domain'], r['repeat']): r for r in selected}
        if len(result) != len(selected):
            raise ValueError('Duplicate domain/repeat measurements')
        return result
    left, right = select(variant), select(baseline)
    if left.keys() != right.keys():
        raise ValueError('Comparison requires the same domains and repeats, including failures')
    pairs = [(left[k], right[k]) for k in sorted(left)]
    common = [(a, b) for a, b in pairs if a['state'] == b['state'] == 'success']
    mean = lambda values: statistics.mean(values) if values else None
    return {'model': model, 'variant': variant, 'baseline': baseline,
            'representation': representation, 'metric': metric,
            'paired_n': len(pairs), 'common_success_n': len(common),
            'delta_all': mean([a[metric] - b[metric] for a, b in pairs]),
            'delta_common_success': mean([a[metric] - b[metric] for a, b in common])}


def main():
    read = lambda p: json.loads(p.read_text())
    rows = read(OUT / 'evaluation/scored.json')
    summary = read(OUT / 'evaluation/summary.json')
    protocol = read(ROOT / 'protocol.json')
    metas = {p.parent.name: read(p) for p in (OUT / 'transport/requests').glob('*/meta.json')
             if (p.parent / 'request.json').exists()}
    usage = request_usage(metas, list(metas))
    embedding_metas = {p.name: read(p).get('meta', {})
                       for p in (OUT / 'evaluation/new-embedding-requests').glob('*.json')}
    embedding_usage = request_usage(embedding_metas, list(embedding_metas))
    groups = defaultdict(set)
    for row in rows:
        if row['representation'] == 'original':
            groups[(row['model'], row['variant'])].update(row.get('request_ids', []))
    logical_usage = [{'model': model, 'variant': variant, **request_usage(metas, ids)}
                     for (model, variant), ids in sorted(groups.items())]
    variants = ('requirements', 'requirements_targeted', 'requirements_generic')
    pairs = []
    expansion = []
    for tag, model in protocol['models'].items():
        baseline = protocol['preselected_model_baselines'][tag]
        for variant in variants:
            for comparison in (baseline, 'A_original'):
                for metric in ('class_f1', 'property_f1'):
                    pairs.append(paired_delta(rows, model, variant, comparison, metric))
            chosen = {r['variant']: r for r in summary if r['model'] == model and r['representation'] == 'original'}
            if variant not in chosen or baseline not in chosen:
                continue
            scope = {(r['domain'], r['repeat']) for r in rows if r['model'] == model
                     and r['variant'] == variant and r['representation'] == 'original'}
            full_first = {(d, 1) for d in protocol['domains']} <= scope
            gain = chosen[variant]['class_f1_mean'] - chosen[baseline]['class_f1_mean']
            prop = chosen[variant]['property_f1_mean'] - chosen[baseline]['property_f1_mean']
            expansion.append({'model': model, 'variant': variant, 'baseline': baseline,
                              'six_domains_present': full_first, 'class_f1_delta': gain,
                              'property_f1_delta': prop,
                              'meets_development_expansion_gate': full_first
                              and gain >= protocol['expansion_min_class_f1_gain']
                              and prop >= -protocol['expansion_max_property_f1_loss']})
    result = {'generation_usage': usage, 'embedding_usage': embedding_usage,
              'per_variant_logical_usage': logical_usage,
              'usage_note': 'Physical generation requests are counted once. Logical variant costs include shared dependencies and must not be summed across variants. Cached embeddings have earlier costs, not zero end-to-end cost.',
              'paired_comparisons': pairs,
              'development_gate': expansion, 'automatic_promotion': False,
              'boundary': 'Development data, term alignment only; no significance or full semantic accuracy claim.'}
    (OUT / 'evaluation/report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    text = ['# E08：需求识别与保守补全结果', '',
            '这是已查看领域上的开发对照；术语 F1 不等于完整事实准确率。失败保留计零，未自动切换正式默认流程。', '',
            f"生成请求 {usage['requests']} 次，已报告 tokens {usage['reported_tokens']}，用量未知 {usage['missing_usage']} 次。新增嵌入请求 {embedding_usage['requests']} 次、已报告 tokens {embedding_usage['reported_tokens']}；复用向量的历史成本不记作零端到端成本。没有单价，不推算费用。", '']
    for view in ('original', 'canonical'):
        text += [('原样主结果' if view == 'original' else '统一标签诊断：不替代主结果'), '',
                 '| 模型 | 方法 | 类精确率 | 类召回率 | 类F1 | 属性F1 | 成功/总数 |',
                 '|---|---|---:|---:|---:|---:|---:|']
        for row in summary:
            if row['representation'] != view:
                continue
            values = [f"{row[k + '_mean'] * 100:.2f}%" for k in ('class_precision','class_recall','class_f1','property_f1')]
            text.append(f"| {row['model']} | {row['variant']} | {' | '.join(values)} | {row['success']}/{row['total']} |")
        text.append('')
    text += ['候选选择、按领域配对差值和共同成功子集见 report.json；不能只选择对新方法有利的子集。',
             'targeted 与 generic 共用同一需求清单、底稿和增补过滤规则；阶段数与上限相同，实际 tokens 未强制相等。',
             '原版 A 保留自己的规划、RDF 生成与 PROV-O 背景，整体比较不能归因为只开关一个 B 模块。', '']
    (OUT / 'evaluation/结果解读.md').write_text('\n'.join(text))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
