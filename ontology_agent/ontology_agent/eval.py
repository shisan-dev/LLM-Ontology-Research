"""Evaluation metrics against a gold benchmark ontology, action cases and source doc."""
from __future__ import annotations

from typing import Any

from .executor import ActionExecutor
from .schema import Ontology
from .sources import SourceDocument
from .storage import Actor, ObjectStore, StorageError


def _prf1(pred: set, gold: set) -> dict[str, Any]:
    if not pred and not gold:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0, "matched": 0, "predictedCount": 0, "goldCount": 0}
    tp = len(pred & gold)
    p = tp / len(pred) if pred else 0.0
    r = tp / len(gold) if gold else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) else 0.0
    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(f1, 4),
        "matched": tp,
        "predictedCount": len(pred),
        "goldCount": len(gold),
    }


def _evaluate_behavioral(predicted: Ontology, cases_data: dict[str, Any]) -> dict[str, Any]:
    store = ObjectStore(predicted)
    seed_errors = 0
    with store.transaction():
        for ot_name, rows in cases_data.get("seed", {}).get("objects", {}).items():
            if predicted.object_type(ot_name) is None:
                seed_errors += len(rows)
                continue
            for row in rows:
                try:
                    store.put_object(ot_name, row)
                except StorageError:
                    seed_errors += 1
        for link in cases_data.get("seed", {}).get("links", []):
            if predicted.link_type(link["linkType"]) is None:
                seed_errors += 1
                continue
            try:
                store.create_link(link["linkType"], link["sourcePk"], link["targetPk"])
            except StorageError:
                seed_errors += 1
    store.close()

    # Re-run each case on an isolated fresh store
    total = len(cases_data.get("actionCases", []))
    agreed = 0
    pos_total = pos_ok = 0
    neg_total = neg_blocked = 0
    details: list[dict[str, Any]] = []

    for case in cases_data.get("actionCases", []):
        cstore = ObjectStore(predicted)
        for ot_name, rows in cases_data.get("seed", {}).get("objects", {}).items():
            if predicted.object_type(ot_name) is None:
                continue
            for row in rows:
                try:
                    cstore.put_object(ot_name, row)
                except StorageError:
                    pass
        for link in cases_data.get("seed", {}).get("links", []):
            if predicted.link_type(link["linkType"]) is not None:
                try:
                    cstore.create_link(link["linkType"], link["sourcePk"], link["targetPk"])
                except StorageError:
                    pass
        exec_ = ActionExecutor(cstore)
        res = exec_.apply_action(
            case["action"],
            case["parameters"],
            Actor(case["actor"]["id"], case["actor"]["roles"]),
        )
        cstore.close()
        expect_allowed = bool(case["expectAllowed"])
        match = res.allowed is expect_allowed
        if match:
            agreed += 1
        if expect_allowed:
            pos_total += 1
            if res.allowed:
                pos_ok += 1
        else:
            neg_total += 1
            if not res.allowed:
                neg_blocked += 1
        details.append({
            "caseId": case["caseId"],
            "expected": expect_allowed,
            "actual": res.allowed,
            "agreed": match,
            "failureKind": res.failure_kind,
        })

    return {
        "seedLoadErrors": seed_errors,
        "totalCases": total,
        "behavioralAgreement": round(agreed / total, 4) if total else 1.0,
        "positivePassRate": round(pos_ok / pos_total, 4) if pos_total else 1.0,
        "negativeBlockRate": round(neg_blocked / neg_total, 4) if neg_total else 1.0,
        "details": details,
    }


def evaluate_against_gold(
    predicted: Ontology,
    gold: Ontology,
    cases_data: dict[str, Any] | None = None,
    doc: SourceDocument | None = None,
) -> dict[str, Any]:
    pred_ots = {o.api_name for o in predicted.object_types}
    gold_ots = {o.api_name for o in gold.object_types}

    pred_props = {(o.api_name, p) for o in predicted.object_types for p in o.properties}
    gold_props = {(o.api_name, p) for o in gold.object_types for p in o.properties}

    pred_links = {l.api_name for l in predicted.link_types}
    gold_links = {l.api_name for l in gold.link_types}

    matched_ots = pred_ots & gold_ots
    pk_ok = sum(
        1 for n in matched_ots
        if predicted.object_type(n).primary_key == gold.object_type(n).primary_key
    )
    matched_links = pred_links & gold_links
    card_ok = sum(
        1 for n in matched_links
        if predicted.link_type(n).cardinality == gold.link_type(n).cardinality
    )

    pred_actions = {a.api_name for a in predicted.action_types}
    gold_actions = {a.api_name for a in gold.action_types}
    pred_params = {(a.api_name, pid) for a in predicted.action_types for pid in a.parameters}
    gold_params = {(a.api_name, pid) for a in gold.action_types for pid in a.parameters}
    pred_crit = {
        (a.api_name, sc.criterion_id)
        for a in predicted.action_types
        for sc in a.submission_criteria
    }
    gold_crit = {
        (a.api_name, sc.criterion_id)
        for a in gold.action_types
        for sc in a.submission_criteria
    }

    pred_unf = {(a.api_name, u.text) for a in predicted.action_types for u in a.unformalized_criteria}
    gold_unf = {(a.api_name, u.text) for a in gold.action_types for u in a.unformalized_criteria}

    pred_cqs = {c.cq_id for c in predicted.competency_questions}
    gold_cqs = {c.cq_id for c in gold.competency_questions}

    report: dict[str, Any] = {
        "semantic": {
            "objectTypes": _prf1(pred_ots, gold_ots),
            "properties": _prf1(pred_props, gold_props),
            "linkTypes": _prf1(pred_links, gold_links),
            "primaryKeyAccuracy": round(pk_ok / len(matched_ots), 4) if matched_ots else 0.0,
            "cardinalityAccuracy": round(card_ok / len(matched_links), 4) if matched_links else 0.0,
        },
        "kinetic": {
            "actionTypes": _prf1(pred_actions, gold_actions),
            "parameters": _prf1(pred_params, gold_params),
            "submissionCriteria": _prf1(pred_crit, gold_crit),
        },
        "unformalized": _prf1(pred_unf, gold_unf),
        "cqCoverage": _prf1(pred_cqs, gold_cqs),
    }

    if doc is not None:
        valid_ids = {s.segment_id for s in doc.segments}
        all_items = []
        for ot in predicted.object_types:
            all_items.extend(ot.evidence_items)
            for p in ot.properties.values():
                all_items.extend(p.evidence_items)
        for lt in predicted.link_types:
            all_items.extend(lt.evidence_items)
        for at in predicted.action_types:
            all_items.extend(at.evidence_items)
            for sc in at.submission_criteria:
                all_items.extend(sc.evidence_items)
            for uc in at.unformalized_criteria:
                all_items.extend(uc.evidence_items)
        valid_items = sum(
            1
            for ei in all_items
            if ei.evidence_ids
            and all(sid in valid_ids for sid in ei.evidence_ids)
            and (not ei.quote or any(ei.quote in doc.get_segment(sid).content for sid in ei.evidence_ids))
        )
        report["evidence"] = {
            "totalEvidenceItems": len(all_items),
            "validEvidenceItems": valid_items,
            "validityRate": round(valid_items / len(all_items), 4) if all_items else 1.0,
        }

    if cases_data is not None:
        report["behavioral"] = _evaluate_behavioral(predicted, cases_data)

    return report
