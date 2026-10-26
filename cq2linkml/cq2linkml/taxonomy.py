"""Deterministic taxonomy checks, without claiming OWL logical consistency.

All findings have code/severity/element/reason. Endpoint errors and policy
self/cycle findings block assertion export. Inherited local-name differences
are review candidates only: domain-scoped property identities remain distinct.
"""
from __future__ import annotations

import json
from collections import defaultdict

from .schema import IntermediateModel


TAXONOMY_BLOCKING_CODES = frozenset({
    "taxonomy_dangling_child", "taxonomy_dangling_parent",
    "taxonomy_self_reference", "taxonomy_cycle",
})


class TaxonomyValidationError(ValueError):
    """Assertion export was blocked; ``issues`` and ``report`` are JSON-safe."""
    def __init__(self, issues: list[dict], *, format: str):
        self.issues = issues
        self.report = {"format": format, "supported": False, "issues": issues}
        super().__init__("Invalid taxonomy for " + format + ": " +
                         "; ".join(i["code"] + " " + i["element"] for i in issues))


class UnsupportedTaxonomyError(TaxonomyValidationError):
    """LinkML multi-parent mapping has not been verified and is unsupported."""
    def __init__(self, issues: list[dict]):
        super().__init__(issues, format="linkml")
        self.args = ("Unsupported taxonomy: multiple parents in LinkML; " +
                     "; ".join(i["element"] for i in issues),)


def taxonomy_parents(im: IntermediateModel) -> dict[str, list[str]]:
    """Return sorted unique explicit parents per child (including invalid edges)."""
    parents = defaultdict(set)
    for edge in im.subclasses:
        parents[edge.child].add(edge.parent)
    return {child: sorted(values) for child, values in sorted(parents.items())}


def _ancestors(parents: dict[str, list[str]], class_ids: set[str]) -> dict[str, set[str]]:
    reachable = {}
    for child in sorted(class_ids):
        pending, seen = list(parents.get(child, [])), set()
        while pending:
            parent = pending.pop()
            if parent not in seen and parent in class_ids:
                seen.add(parent)
                pending.extend(parents.get(parent, []))
        reachable[child] = seen
    return reachable


def validate_taxonomy(im: IntermediateModel) -> list[dict]:
    """Return stable structural and inherited-declaration findings; never mutate.

    ``severity=error``: undefined endpoints. ``severity=unresolved``: self/cycle
    policy or inherited same-local-name range/kind review. The latter is not a
    proof that independently scoped properties are equivalent or inconsistent.
    Inherited free-form constraints are reported for review, not interpreted.
    No reasoner is used; logical_consistency is always not_evaluated.
    """
    if not im.subclasses:
        return []
    findings = []

    def add(code, severity, element, reason, **details):
        findings.append(dict(code=code, severity=severity, element=element,
                             reason=reason, logical_consistency="not_evaluated", **details))

    class_ids = {c.id for c in im.classes}
    parents = taxonomy_parents(im)
    for child, values in parents.items():
        for parent in values:
            element = f"{child} subClassOf {parent}"
            if child not in class_ids:
                add("taxonomy_dangling_child", "error", element,
                    "Subclass child endpoint is not a declared class.", child=child, parent=parent)
            if parent not in class_ids:
                add("taxonomy_dangling_parent", "error", element,
                    "Subclass parent endpoint is not a declared class.", child=child, parent=parent)
            if child == parent:
                add("taxonomy_self_reference", "unresolved", element,
                    "First-version policy does not automatically adopt self subclass assertions; "
                    "this is not an OWL inconsistency finding.", child=child, parent=parent)

    ancestors = _ancestors(parents, class_ids)
    checked = set()
    for child in sorted(class_ids):
        if child in checked:
            continue
        component = sorted(p for p in ancestors[child]
                           if p != child and child in ancestors[p])
        if component:
            component = sorted({child, *component})
            checked.update(component)
            add("taxonomy_cycle", "unresolved", " -> ".join(component),
                "First-version policy does not automatically adopt subclass cycles; "
                "OWL cycles can imply equivalence and are not inherently inconsistent.",
                classes=component)

    declarations = defaultdict(list)
    for prop in im.data_properties:
        declarations[prop.domain].append(("data", prop.domain, prop.id, prop.datatype))
    for prop in im.object_properties:
        declarations[prop.domain].append(("object", prop.domain, prop.id, prop.range))
    for child in sorted(class_ids):
        inherited = ancestors[child] - {child}
        if not inherited:
            continue
        inherited_constraints = [c.model_dump() for c in im.constraints
                                 if c.element.split(".", 1)[0] in inherited]
        if inherited_constraints:
            inherited_constraints.sort(key=lambda c: json.dumps(c, sort_keys=True))
            add("inherited_constraint_review_required", "unresolved", child,
                "Inherited free-form constraints require review; this checker does not "
                "interpret cardinality expressions or establish logical consistency.",
                inherited_constraints=inherited_constraints)
        by_local_name = defaultdict(set)
        for domain in sorted({child} | inherited):
            for declaration in declarations[domain]:
                by_local_name[declaration[2]].add(declaration)
        for local_id, decls in sorted(by_local_name.items()):
            # Only compare declarations from different scopes participating in
            # inheritance. Same-scope duplicate errors belong to identity checks.
            if len({d[1] for d in decls}) < 2:
                continue
            kinds = {d[0] for d in decls}
            ranges = {d[3] for d in decls}
            if len(kinds) < 2 and len(ranges) < 2:
                continue
            code = ("inherited_property_kind_conflict" if len(kinds) > 1 else
                    "inherited_property_range_conflict")
            add(code, "unresolved", f"{child}.{local_id}",
                "Inherited declarations with the same local name differ; review needed. "
                "Their domain-scoped property identities are distinct; no equivalence "
                "or logical inconsistency is inferred.",
                property_identities=[list(d) for d in sorted({d[:3] for d in decls})],
                declarations=[dict(kind=d[0], domain=d[1], id=d[2], range=d[3]) for d in sorted(decls)])
    return sorted(findings, key=lambda i: (i["code"], i["element"], json.dumps(i, sort_keys=True)))


def require_exportable_taxonomy(im: IntermediateModel, *, format: str) -> None:
    """Raise TaxonomyValidationError for endpoint/self/cycle findings only."""
    issues = [i for i in validate_taxonomy(im) if i["code"] in TAXONOMY_BLOCKING_CODES]
    if issues:
        raise TaxonomyValidationError(issues, format=format)


def linkml_parent_map(im: IntermediateModel) -> dict[str, str]:
    """Validated single parents; raise with a report instead of dropping parents."""
    require_exportable_taxonomy(im, format="linkml")
    parents = taxonomy_parents(im)
    issues = [dict(code="linkml_multiple_parents_unsupported", severity="unsupported",
                   element=child, parents=values,
                   reason="Lossless LinkML multiple-parent mapping is not verified.")
              for child, values in parents.items() if len(values) > 1]
    if issues:
        raise UnsupportedTaxonomyError(issues)
    return {child: values[0] for child, values in parents.items()}
