"""Admit justified exact-nonduplicate requirements into a new immutable plan version."""
from __future__ import annotations

from collections import Counter

from .contracts import Requirement, cq_rows
from .requirements import RELATION_KINDS, requirement_key


def adopt_candidates(plan, proposals, cqs, source_text, unmet_cq_ids, *, relation_requirements=True):
    allowed = {c['cq_id']: c for c in cq_rows(cqs)}
    unmet = set(unmet_cq_ids)
    result = plan.model_copy(deep=True)
    counts = Counter((r.cq_id, r.kind) for r in result.requirements)
    seen = {requirement_key(r) for r in result.requirements}
    log = {'accepted': [], 'rejected': [], 'semantic_verified': False}
    for item in proposals:
        try:
            if not isinstance(item, dict):
                raise ValueError('Candidate must be an object.')
            if item.get('cq_id') not in allowed or item['cq_id'] not in unmet:
                raise ValueError('Candidate must reference an unmet original CQ.')
            if not all(isinstance(item.get(k), str) and item[k].strip()
                       for k in ('reason', 'necessity', 'distinct_from_existing')):
                raise ValueError('Candidate needs reason, necessity and distinction.')
            r = Requirement.model_validate({**{k: v for k, v in item.items()
                                               if k not in ('necessity', 'distinct_from_existing')},
                                             'requirement_id': ''})
            if not relation_requirements and r.kind in RELATION_KINDS:
                raise ValueError('Relation requirements disabled.')
            source = allowed[r.cq_id]
            if set(r.evidence_ids) - set(source['evidence_ids']):
                raise ValueError('Evidence IDs outside original CQ input.')
            if r.evidence_quote and r.evidence_quote not in source_text and r.evidence_quote not in source['question']:
                raise ValueError('Evidence quote not found in allowed input.')
            key = requirement_key(r)
            if key in seen:
                raise ValueError('Exact duplicate requirement.')
            counts[(r.cq_id, r.kind)] += 1
            r.requirement_id = f'{r.cq_id}:{r.kind}:{counts[(r.cq_id, r.kind)]:03d}'
            result.requirements.append(r)
            seen.add(key)
            log['accepted'].append({'requirement': r.model_dump(), 'necessity': item['necessity'],
                                    'distinct_from_existing': item['distinct_from_existing']})
        except (ValueError, TypeError) as exc:
            log['rejected'].append({'candidate': item, 'reason': str(exc)})
    if log['accepted']:
        result.parent_version = plan.version
        result.version = plan.version + 1
    return result, log
