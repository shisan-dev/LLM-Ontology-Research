"""Structural coverage is checked by code; alternative model decisions remain proposals."""
from __future__ import annotations

from ..merge import fragments_to_intermediate
from ..taxonomy import TAXONOMY_BLOCKING_CODES, validate_taxonomy
from .contracts import AuditReport, Mapping
from .requirements import resolve_role


def audit_requirements(plan, fragments, *, taxonomy=True, decisions=None):
    im = fragments_to_intermediate(fragments)[0]
    classes = {c.id for c in im.classes}
    objects = {(p.domain, p.id, p.range) for p in im.object_properties}
    data = {(p.domain, p.id, p.datatype) for p in im.data_properties}
    edges = {(e.child, e.parent) for e in im.subclasses}
    findings = validate_taxonomy(im)
    blocked = any(i['code'] in TAXONOMY_BLOCKING_CODES for i in findings)
    proposed = {d.get('requirement_id'): d for d in decisions or []}
    mappings = []

    def link(cq_id, subject, predicate, obj, datatype, direction):
        subject = resolve_role(plan, cq_id, subject)
        obj = resolve_role(plan, cq_id, obj)
        if datatype:
            ok = subject in classes and (subject, predicate, datatype) in data
            return ok, f'data:{subject}.{predicate}'
        domain, target = (obj, subject) if direction == 'inverse' else (subject, obj)
        ok = domain in classes and target in classes and (domain, predicate, target) in objects
        return ok, f'object:{domain}.{predicate}'

    for r in plan.requirements:
        status, issue, actual, path = 'missing', 'missing_structure', [], []
        if r.kind == 'concept':
            if r.representation == 'instance':
                status, issue = 'unsupported', 'instance_requirement_outside_tbox'
            elif r.representation == 'uncertain':
                status, issue = 'uncertain', 'uncertain_representation'
            elif r.representation == 'literal_value':
                status, issue = 'alternative_representation', 'literal_representation_requires_review'
            elif r.name in classes:
                status, issue, actual = 'covered', '', ['class:' + r.name]
        elif r.kind in ('object_property', 'data_property'):
            ok, identity = link(r.cq_id, r.subject, r.predicate, r.object, r.datatype, r.direction)
            if ok:
                status, issue, actual = 'covered', '', [identity]
            else:
                issue = 'endpoint_direction_or_kind_mismatch'
        elif r.kind == 'path':
            ok, previous = True, None
            for step_index, s in enumerate(r.path):
                found, identity = link(r.cq_id, s.subject, s.predicate, s.object, s.datatype, s.direction)
                start = resolve_role(plan, r.cq_id, s.subject)
                if previous is not None and start != previous:
                    found = False
                previous = resolve_role(plan, r.cq_id, s.object) if s.object else None
                if s.datatype and step_index != len(r.path) - 1:
                    found = False
                ok = ok and found
                path.append(identity)
            if ok:
                status, issue, actual = 'covered', '', list(path)
            else:
                issue = 'missing_or_disconnected_path'
        elif r.kind == 'subclass':
            child, parent = resolve_role(plan, r.cq_id, r.child), resolve_role(plan, r.cq_id, r.parent)
            if not taxonomy:
                status, issue = 'unsupported', 'taxonomy_disabled'
            elif not blocked and child in classes and parent in classes and (child, parent) in edges:
                status, issue, actual = 'covered', '', [f'subclass:{child}->{parent}']
        reason, review = r.reason, status in ('alternative_representation', 'uncertain')
        decision = proposed.get(r.requirement_id)
        # A model cannot override exact structural checks as covered or assert equivalence.
        if decision and decision.get('reason') and status not in ('covered', 'unsupported'):
            if decision.get('status') in ('alternative_representation', 'uncertain'):
                status = decision['status']
                reason = decision['reason']
                review = True
                issue = 'model_decision_requires_independent_review'
        mappings.append(Mapping(requirement_id=r.requirement_id, cq_id=r.cq_id, status=status,
                                actual_ids=actual, actual_path=path, issue=issue, reason=reason,
                                review_required=review))
    return AuditReport(plan_version=plan.version, mappings=mappings, taxonomy_findings=findings)
