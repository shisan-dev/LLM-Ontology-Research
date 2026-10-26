"""Normalize old concept tables and typed plans; IDs belong to code, never the model."""
from __future__ import annotations

from collections import Counter

from .contracts import Requirement, RequirementPlan, cq_rows


RELATION_KINDS = frozenset({'object_property', 'data_property', 'path'})


def requirement_key(r: Requirement) -> tuple:
    """Exact structural key, with no spelling-based semantic merging."""
    return (r.cq_id, r.kind, r.name, r.representation, r.subject, r.predicate, r.object,
            r.datatype, r.direction, tuple((s.subject, s.predicate, s.object, s.datatype, s.direction)
                                         for s in r.path), r.child, r.parent)


def load_plan(value: dict, cqs, *, relation_requirements: bool = True) -> RequirementPlan:
    rows = cq_rows(cqs)
    allowed = {r['cq_id']: r for r in rows}
    if not isinstance(value, dict) or not isinstance(value.get('requirements'), list):
        raise ValueError('Plan needs a requirements list.')
    if value.keys() - {'version', 'parent_version', 'note', 'requirements'}:
        raise ValueError('Unknown plan fields.')
    flat, represented = [], set()
    for row in value['requirements']:
        if not isinstance(row, dict) or row.get('cq_id') not in allowed:
            raise ValueError('Requirement references an unknown CQ.')
        represented.add(row['cq_id'])
        if 'kind' in row:
            flat.append(row)
        else:
            # Explicit legacy/grouped conversion: missing fields remain empty.
            if row.keys() - {'cq_id', 'concepts', 'relations', 'paths', 'taxonomy'}:
                raise ValueError('Unknown grouped requirement fields.')
            for group, kind in [('concepts', 'concept'), ('relations', None), ('paths', 'path'), ('taxonomy', 'subclass')]:
                for item in row.get(group, []):
                    flat.append({**item, 'cq_id': row['cq_id'], 'kind': kind or item.get('kind')})
    if represented != set(allowed):
        raise ValueError('Plan must account for every supplied CQ, including empty grouped records.')
    counts, requirements, seen = Counter(), [], set()
    for row in flat:
        # Discard model-provided IDs even if they happen to look stable.
        r = Requirement.model_validate({**row, 'requirement_id': ''})
        if not relation_requirements and r.kind in RELATION_KINDS:
            continue
        source = allowed[r.cq_id]
        if set(r.evidence_ids) - set(source['evidence_ids']):
            raise ValueError('Requirement evidence IDs must belong to its CQ input.')
        key = requirement_key(r)
        if key in seen:
            raise ValueError('Duplicate requirement.')
        seen.add(key)
        counts[(r.cq_id, r.kind)] += 1
        r.requirement_id = f'{r.cq_id}:{r.kind}:{counts[(r.cq_id, r.kind)]:03d}'
        requirements.append(r)
    return RequirementPlan(version=value.get('version', 1), parent_version=value.get('parent_version'),
                           requirements=requirements)


def resolve_role(plan: RequirementPlan, cq_id: str, role: str) -> str:
    """Local requirement IDs can name concept roles before generation assigns classes."""
    for r in plan.requirements:
        if r.cq_id == cq_id and r.kind == 'concept' and r.requirement_id == role:
            return r.name
    return role
