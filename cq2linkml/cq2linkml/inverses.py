"""Conservative, order-independent inverse pairing of domain-qualified properties."""
from collections import defaultdict


def pair_inverses(properties, declarations, class_names, unresolved):
    by_key = {(p.domain, p.id): p for p in properties}
    by_endpoints = defaultdict(list)
    for key, p in by_key.items():
        by_endpoints[p.domain, p.range].append(key)
    range_conflicts = {u['element'] for u in unresolved
                       if u.get('conflict_type', '').endswith('range_conflict')}
    proposals = defaultdict(list)
    blocked = set()

    def label(key):
        return '.'.join(key)

    def report(decl, kind, reason, candidates=()):
        unresolved.append({
            'element': label((decl['class_name'], decl['property_name'])),
            'conflict_type': kind, 'reason': reason,
            'candidates': sorted(label(k) for k in candidates),
            'sources': [list(decl['cq_ids'])],
            'fragment_indexes': [decl['fragment_index']],
            'evidence_ids': sorted(set(decl['evidence_ids'])),
        })

    for decl in declarations:
        key = (decl['class_name'], decl['property_name'])
        current = by_key.get(key)
        if current is None:
            report(decl, 'inverse_mismatch', '声明引用的对象属性不存在。')
            continue
        if decl['inverse_range'] != current.domain:
            report(decl, 'inverse_mismatch',
                   f"逆属性 range={decl['inverse_range']} 必须等于正向 domain={current.domain}。")
            continue
        if label(key) in range_conflicts or current.range not in class_names:
            blocked.add(key)
            report(decl, 'inverse_conflict', '属性端点缺失或存在 range 冲突，不能确认逆关系。')
            continue
        candidates = sorted(k for k in by_endpoints[current.range, current.domain] if k != key)
        if not candidates:
            reason = ('缺少可核验的显式对称语义，不能将属性自动设为自逆。'
                      if current.range == current.domain else '未找到端点互换的反向属性。')
            report(decl, 'inverse_mismatch', reason)
            continue
        if len(candidates) > 1:
            blocked.add(key)
            report(decl, 'inverse_ambiguous', '存在多个反向候选，缺少消歧依据。', candidates)
            continue
        other = candidates[0]
        if label(other) in range_conflicts:
            blocked.update((key, other))
            report(decl, 'inverse_conflict', '反向候选有 range 冲突，不能确认逆关系。', candidates)
            continue
        proposals[tuple(sorted((key, other)))].append(decl)

    # Commit only after checking every declaration; never overwrite an earlier pair.
    neighbors = defaultdict(set)
    for a, b in proposals:
        neighbors[a].add(b)
        neighbors[b].add(a)
    blocked.update(k for k, values in neighbors.items() if len(values) > 1)
    log = []
    for (a, b), support in sorted(proposals.items()):
        if a in blocked or b in blocked:
            for decl in support:
                report(decl, 'inverse_conflict', '配对参与者存在歧义或不兼容的配对声明。',
                       neighbors[a] | neighbors[b])
            continue
        by_key[a].inverse_of = b[1]
        by_key[b].inverse_of = a[1]
        log.append({
            'property': a[1], 'inverse': b[1], 'domain': a[0], 'range': b[0],
            'property_key': label(a), 'inverse_key': label(b),
            'decision_type': 'explicit_inverse_declaration',
            'source_cqs': sorted({cq for d in support for cq in d['cq_ids']}),
            'fragment_indexes': sorted({d['fragment_index'] for d in support}),
            'evidence_ids': sorted({e for d in support for e in d['evidence_ids']}),
            'evidence_quotes': sorted({d['evidence_quote'] for d in support if d['evidence_quote']}),
        })
    return log
