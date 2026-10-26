"""Typed additions are one atomic transaction. Destructive requests are proposals only."""
from __future__ import annotations

from ..merge import fragments_to_intermediate
from ..property_identity import export_property_ids
from ..schema import AttributeDef, ClassDef, PRIMITIVES, SubclassDef, TBoxFragment
from ..taxonomy import TAXONOMY_BLOCKING_CODES, validate_taxonomy
from .contracts import reject_unknown
from .requirements import resolve_role


OPERATION_FIELDS = {
    'add_class': {'op', 'requirement_id', 'class_def', 'reason'},
    'add_property': {'op', 'requirement_id', 'domain', 'property', 'reason'},
    'add_subclass': {'op', 'requirement_id', 'subclass', 'reason'},
    'record_alternative': {'op', 'requirement_id', 'reason', 'actual_ids'},
    'mark_unresolved': {'op', 'requirement_id', 'reason'},
}
MIGRATION_PREFIXES = ('remove', 'delete', 'rewrite', 'replace', 'rename', 'merge', 'redirect', 'set_', 'change')


def _property_matches(plan, r, domain, attr):
    parts = r.path if r.kind == 'path' else [r] if r.kind in ('object_property', 'data_property') else []
    for s in parts:
        subject, obj = resolve_role(plan, r.cq_id, s.subject), resolve_role(plan, r.cq_id, s.object)
        dom, ran = (obj, subject) if s.direction == 'inverse' else (subject, obj)
        if domain == dom and attr.name == s.predicate and attr.range == (s.datatype or ran):
            return True
    return False


def apply_patch(fragments, patch, plan, *, taxonomy=True):
    originals = [f.model_copy(deep=True) for f in fragments]
    log = {'applied': False, 'no_op': True, 'accepted': [], 'rejected': [],
           'migration_proposals': [], 'alternatives': [], 'unresolved': [],
           'taxonomy_findings': [], 'semantic_verified': False}
    try:
        if not isinstance(patch, dict) or set(patch) != {'operations'} or not isinstance(patch['operations'], list):
            raise ValueError('Patch needs only an operations list.')
        old_im = fragments_to_intermediate(originals)[0]
        old_exports = export_property_ids(old_im)
        old_classes = {c.id: c.model_dump(exclude={'source_cq_ids', 'source_fragment_indexes'}) for c in old_im.classes}
        old_props = {(kind, p.domain, p.id): p.model_dump() for kind, group in (
            ('object', old_im.object_properties), ('data', old_im.data_properties)) for p in group}
        existing = {c.id for c in old_im.classes}
        old_local_props = {(p.domain, p.id) for group in (old_im.object_properties, old_im.data_properties) for p in group}
        edges = {(e.child, e.parent) for e in old_im.subclasses}
        requirements = {r.requirement_id: r for r in plan.requirements}
        delta_classes, delta_edges, properties = {}, [], []
        for item in patch['operations']:
            if not isinstance(item, dict) or not isinstance(item.get('op'), str):
                raise ValueError('Every operation needs a string op.')
            op = item['op']
            if op.startswith(MIGRATION_PREFIXES):
                log['migration_proposals'].append(item)
                continue
            if op not in OPERATION_FIELDS or item.keys() - OPERATION_FIELDS[op]:
                raise ValueError(f'Unknown operation or fields: {op}')
            r = requirements.get(item.get('requirement_id'))
            if r is None:
                raise ValueError('Addition/log operation must reference an adopted requirement ID.')
            if op in ('record_alternative', 'mark_unresolved'):
                if not isinstance(item.get('reason'), str) or not item['reason'].strip():
                    raise ValueError('Decision logs need a reason.')
                log['alternatives' if op == 'record_alternative' else 'unresolved'].append(item)
                continue
            if op == 'add_class':
                raw = item.get('class_def')
                reject_unknown(raw, ClassDef)
                cls = ClassDef.model_validate(raw)
                if r.kind != 'concept' or r.representation != 'class' or r.name != cls.name:
                    raise ValueError('Class addition must match an adopted class requirement.')
                if cls.name in existing or cls.name in delta_classes:
                    raise ValueError('Existing or duplicate class addition is forbidden.')
                if cls.attributes or cls.constraints or cls.inverse_relations:
                    raise ValueError('add_class cannot hide property/constraint/inverse edits.')
                if not cls.description.strip():
                    raise ValueError('New classes need a definition.')
                delta_classes[cls.name] = cls
            elif op == 'add_property':
                raw = item.get('property')
                reject_unknown(raw, AttributeDef)
                attr = AttributeDef.model_validate(raw)
                domain = item.get('domain')
                if not isinstance(domain, str) or not _property_matches(plan, r, domain, attr):
                    raise ValueError('Property kind/direction/endpoints must match its requirement.')
                if (domain, attr.name) in old_local_props or any(d == domain and a.name == attr.name for d, a in properties):
                    raise ValueError('Existing property identity or endpoint edits are forbidden.')
                if not attr.description.strip() or not any(e.source_cq_id == r.cq_id for e in attr.evidence_items):
                    raise ValueError('New property needs CQ relevance and matching CQ evidence.')
                if any(e.source_cq_id and e.source_cq_id != r.cq_id for e in attr.evidence_items):
                    raise ValueError('Property evidence references a different CQ.')
                properties.append((domain, attr))
            elif op == 'add_subclass':
                if not taxonomy:
                    raise ValueError('taxonomy_disabled: subclass additions unsupported.')
                raw = item.get('subclass')
                reject_unknown(raw, SubclassDef)
                edge = SubclassDef.model_validate(raw)
                # 片段序号由 merge 统一生成，不接受模型/补丁输入。
                edge.source_fragment_indexes = []
                if r.kind != 'subclass' or (edge.child, edge.parent) != (
                        resolve_role(plan, r.cq_id, r.child), resolve_role(plan, r.cq_id, r.parent)):
                    raise ValueError('Subclass addition must match an adopted taxonomy requirement.')
                if (edge.child, edge.parent) in edges or any((e.child, e.parent) == (edge.child, edge.parent) for e in delta_edges):
                    raise ValueError('Duplicate subclass edge.')
                if set(edge.source_cq_ids) - {r.cq_id} or any(
                        e.source_cq_id and e.source_cq_id != r.cq_id for e in edge.evidence_items):
                    raise ValueError('Subclass evidence references a different CQ.')
                if r.cq_id not in edge.source_cq_ids:
                    edge.source_cq_ids.append(r.cq_id)
                delta_edges.append(edge)
            log['accepted'].append(item)
        all_classes = existing | delta_classes.keys()
        for domain, attr in properties:
            if domain not in all_classes or attr.range not in all_classes | PRIMITIVES:
                raise ValueError('Dangling property domain or range.')
            cls = delta_classes.setdefault(domain, ClassDef(name=domain, description=''))
            cls.attributes.append(attr)
        if not delta_classes and not delta_edges:
            return originals, log
        # A taxonomy-only fragment uses an empty-metadata existing-class stub.
        if not delta_classes:
            if not existing:
                raise ValueError('Taxonomy requires defined classes.')
            name = sorted(existing)[0]
            delta_classes[name] = ClassDef(name=name, description='')
        result = originals + [TBoxFragment(competency_question='Coverage V2 requirement additions',
                                           classes=list(delta_classes.values()), subclasses=delta_edges)]
        im = fragments_to_intermediate(result)[0]
        log['taxonomy_findings'] = validate_taxonomy(im)
        if any(i['code'] in TAXONOMY_BLOCKING_CODES for i in log['taxonomy_findings']):
            raise ValueError('Blocking taxonomy finding; entire patch rejected.')
        new_exports = export_property_ids(im)
        if any(new_exports.get(k) != v for k, v in old_exports.items()):
            raise ValueError('export_identity_migration: adding this local name changes an existing URI.')
        new_classes = {c.id: c.model_dump(exclude={'source_cq_ids', 'source_fragment_indexes'}) for c in im.classes}
        new_props = {(kind, p.domain, p.id): p.model_dump() for kind, group in (
            ('object', im.object_properties), ('data', im.data_properties)) for p in group}
        if any(new_classes.get(k) != val for k, val in old_classes.items()) or any(
                new_props.get(k) != val for k, val in old_props.items()):
            raise ValueError('Existing merged metadata changed.')
        log['applied'], log['no_op'] = True, False
        return result, log
    except (ValueError, TypeError, KeyError) as exc:
        log['rejected'].append({'reason': str(exc), 'patch': patch})
        log['accepted'] = []
        return originals, log
