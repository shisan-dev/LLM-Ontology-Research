"""Evaluation-only frozen author matchers, genuine cached embeddings, fixed denominator."""

from __future__ import annotations
import argparse
from collections import defaultdict
import contextlib
import csv
import io
import math
from pathlib import Path
import statistics
import sys
import harness as h
from run import cache_paths


def scorer():
    sys.path.insert(0, str(h.LEGACY / "本体构建/外部框架对照实验"))
    import external
    import semantic_scores as official
    import evaluate_study as evaluator

    return official, evaluator


def validate_vectors(stored, model):
    if stored.get("model") != model:
        raise ValueError("Wrong embedding model")
    for text, v in stored["vectors"].items():
        if len(v) != 1024 or not all(
            isinstance(x, (float, int)) and math.isfinite(x) for x in v
        ):
            raise ValueError("Non-genuine dimensions/nonfinite embedding: " + text)
    return stored["vectors"]


def graph_paths(run):
    directory = Path(run["output"])
    paths = [directory / "ontology.ttl", directory / "ontology.identifier.ttl"]
    # Freeze/extract draft labels too: draft->final semantic alignment must use genuine vectors.
    paths += list(directory.glob("attempt-*/draft/ontology.ttl"))
    paths += list(directory.glob("attempt-*/cells/*/*/draft/ontology.ttl"))
    return [p for p in paths if p.exists()]


def collect(out):
    out = Path(out)
    h.check_freeze(out / "frozen-inputs.json")
    phase = h.read(out / "phase.json")
    runs = h.read(out / "runs.json")
    h.require_complete(runs, phase["jobs"])
    official, _ = scorer()
    cm, pm = official.modules()
    files = []
    for domain in phase["protocol"]["domains"]:
        source = (
            h.OLD
            / f"sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/ontology/sub_{domain}.owl"
        )
        directory = out / "evaluation/gold" / domain
        directory.mkdir(parents=True, exist_ok=True)
        g = h.Graph().parse(str(source))
        g.serialize(directory / "ontology.ttl", format="turtle")
        h.save(
            directory / "source.json", {"path": str(source), "sha256": h.digest(source)}
        )
        files.append(directory / "ontology.ttl")
    for run in runs:
        if run["state"] != "failed":
            files += graph_paths(run)
    texts = set()
    with contextlib.redirect_stdout(io.StringIO()):
        for p in files:
            texts.update(cm.normalize_text(x) for x in cm.extract_classes(str(p)))
            texts.update(
                pm.normalize_text(x.label)
                for x in pm.parse_properties(str(p))
                if x.label
            )
    vectors = {}
    sources = []
    paths = cache_paths() + [out / "evaluation/embedding-cache.json"]
    for p in paths:
        if not p.exists():
            continue
        stored = h.read(p)
        valid = validate_vectors(stored, official.EMBEDDING_MODEL)
        for k, v in valid.items():
            if k in vectors and vectors[k] != v:
                raise ValueError("Conflicting genuine fixed embedding caches: " + k)
            vectors[k] = v
        sources.append({"path": str(p), "sha256": h.digest(p), "vectors": len(valid)})
    h.save(
        out / "evaluation/embedding-texts.json",
        {"model": official.EMBEDDING_MODEL, "texts": sorted(texts)},
    )
    h.save(
        out / "evaluation/embedding-cache.json",
        {"model": official.EMBEDDING_MODEL, "vectors": vectors},
    )
    h.save(out / "evaluation/cache-sources.json", sources)
    return {"texts": len(texts), "missing": len(texts - vectors.keys())}


def score_tables(runs, jobs, calculate):
    h.require_complete(runs, jobs)
    rows = []
    strict = []
    for run in runs:
        for view, name in [
            ("original", "ontology.ttl"),
            ("prediction_identifier_only", "ontology.identifier.ttl"),
        ]:
            row = {**run, "representation": view, "score_policy": "graph_available"}
            aligned = (
                calculate(run, name, view)
                if h.score_allowed(run["state"], "graph_available")
                else None
            )
            row.update(
                {
                    f"{kind}_{m}": aligned[f"{kind}_score"][m] if aligned else 0
                    for kind in ("class", "property")
                    for m in ("precision", "recall", "f1")
                }
            )
            rows.append(row)
            secondary = {**row, "score_policy": "strict_execution"}
            if not h.score_allowed(run["state"], "strict_execution"):
                secondary.update({m: 0 for m in h.METRICS})
            strict.append(secondary)
    return rows, strict


def summarize(rows, group_fields):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in group_fields)].append(row)
    return [
        {
            **dict(zip(group_fields, key)),
            "total": len(group),
            "success": sum(r["state"] == "success" for r in group),
            "partial": sum(r["state"] == "partial" for r in group),
            "failed": sum(r["state"] == "failed" for r in group),
            **{m + "_mean": statistics.mean(r[m] for r in group) for m in h.METRICS},
        }
        for key, group in sorted(groups.items())
    ]


def names(g, kind):
    types = (
        (h.OWL.Class, h.RDFS.Class)
        if kind == "class"
        else (h.OWL.ObjectProperty, h.OWL.DatatypeProperty)
    )
    return {
        h.local_id(x)
        for t in types
        for x in g.subjects(h.RDF.type, t)
        if isinstance(x, h.URIRef)
    }


def exact_metrics(predicted, reference):
    matched = predicted & reference
    p = len(matched) / len(predicted) if predicted else 0
    r = len(matched) / len(reference) if reference else 0
    return {
        "precision": p,
        "recall": r,
        "f1": 2 * p * r / (p + r) if p + r else 0,
        "matched_names": sorted(matched),
        "prediction_count": len(predicted),
        "reference_count": len(reference),
    }


def matched_recovery(before, after, kind="class"):
    def matched(aligned):
        if kind == "class":
            return set(aligned.get("class_alignment", {}))
        return {
            k + "::" + name
            for k, values in aligned.get("property_details", {}).items()
            if isinstance(values, dict)
            for name in values.get("best_map", {})
        }

    b = matched(before)
    a = matched(after)
    return {
        "matched_reference_names_recovered": sorted(a - b),
        "matched_reference_names_lost": sorted(b - a),
        "meaning": "Independent author term matches, not established semantic truth",
    }


def score(out):
    out = Path(out)
    h.check_freeze(out / "frozen-inputs.json")
    phase = h.read(out / "phase.json")
    runs = h.read(out / "runs.json")
    directory = out / "evaluation"
    official, evaluator = scorer()
    stored = h.read(directory / "embedding-cache.json")
    cache = validate_vectors(stored, official.EMBEDDING_MODEL)
    required = h.read(directory / "embedding-texts.json")["texts"]
    missing = set(required) - cache.keys()
    if missing:
        raise ValueError(
            f"Missing {len(missing)} genuine embeddings; run embedMissing before scoring"
        )
    cm, pm = official.configure(cache)
    alignments = {}

    def calculate(run, name, view):
        aligned = evaluator.calculate(
            Path(run["output"]) / name,
            directory / "gold" / run["domain"] / "ontology.ttl",
            cm,
            pm,
        )
        h.save(Path(run["output"]) / f"evaluation-{view}.json", aligned)
        alignments[run["job_id"], view] = aligned
        return aligned

    rows, strict = score_tables(runs, phase["jobs"], calculate)
    h.save(directory / "scored.json", rows)
    h.save(directory / "strict-scored.json", strict)
    groupings = {
        "arm_model_macro": ["model", "variant", "representation"],
        "domain_model_means": ["model", "domain", "variant", "representation"],
        "arm_domain_macro": ["domain", "variant", "representation"],
    }
    for policy, data in [("graph_available", rows), ("strict_execution", strict)]:
        h.save(
            directory / f"summary-{policy}.json",
            {k: summarize(data, v) for k, v in groupings.items()},
        )
        with (directory / f"results-{policy}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "job_id",
                    "model",
                    "domain",
                    "repeat",
                    "variant",
                    "representation",
                    "state",
                    "controller_state",
                    "stop_reason",
                    "score_policy",
                    *h.METRICS,
                ],
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(data)
    # Exact local-ID and independent matched reference recovery are separate outputs.
    indexed = {r["job_id"]: r for r in runs}
    deltas = []
    taxonomies = []
    drafts = []
    exact = []
    for run in runs:
        gold = h.Graph().parse(
            str(directory / "gold" / run["domain"] / "ontology.ttl"), format="turtle"
        )
        graph = (
            h.Graph()
            if run["state"] == "failed"
            else h.Graph().parse(
                str(Path(run["output"]) / "ontology.ttl"), format="turtle"
            )
        )
        taxonomies.append(
            {
                "job_id": run["job_id"],
                "state": run["state"],
                **h.taxonomy_metrics(graph, gold),
            }
        )
        paired = next(
            r
            for r in runs
            if r["cell_id"] == run["cell_id"] and r["variant"] == "E10_current"
        )
        before = (
            h.Graph()
            if paired["state"] == "failed"
            else h.Graph().parse(
                str(Path(paired["output"]) / "ontology.ttl"), format="turtle"
            )
        )
        for kind in ("class", "property"):
            exact.append(
                {
                    "job_id": run["job_id"],
                    "kind": kind,
                    **exact_metrics(names(graph, kind), names(gold, kind)),
                }
            )
            deltas.append(
                {
                    "job_id": run["job_id"],
                    "paired_job_id": paired["job_id"],
                    "kind": kind,
                    **h.name_recovery(
                        names(before, kind), names(graph, kind), names(gold, kind)
                    ),
                }
            )
        for view in phase["protocol"]["score_views"]:
            if (run["job_id"], view) in alignments:
                for kind in ("class", "property"):
                    deltas.append(
                        {
                            "job_id": run["job_id"],
                            "paired_job_id": paired["job_id"],
                            "representation": view,
                            "kind": "matched_" + kind,
                            **matched_recovery(
                                alignments.get((paired["job_id"], view), {}),
                                alignments[run["job_id"], view],
                                kind,
                            ),
                        }
                    )
        candidates = graph_paths(run)
        for draft in [p for p in candidates if p.parent.name == "draft"][-1:]:
            dg = h.Graph().parse(str(draft), format="turtle")
            da = evaluator.calculate(
                draft, directory / "gold" / run["domain"] / "ontology.ttl", cm, pm
            )
            drafts.append(
                {
                    "job_id": run["job_id"],
                    "draft_source": str(draft),
                    "exact_classes": h.name_recovery(
                        names(dg, "class"), names(graph, "class"), names(gold, "class")
                    ),
                    "matched_classes": matched_recovery(
                        da, alignments.get((run["job_id"], "original"), {})
                    ),
                    "matched_properties": matched_recovery(
                        da, alignments.get((run["job_id"], "original"), {}), "property"
                    ),
                    "draft_score": {
                        k: da[k] for k in ("class_score", "property_score")
                    },
                    "final_state": run["state"],
                }
            )
    h.save(directory / "exact-name-metrics.json", exact)
    h.save(directory / "paired-name-recoveries.json", deltas)
    h.save(directory / "draft-final-recoveries.json", drafts)
    h.save(directory / "taxonomy-reference-metrics.json", taxonomies)
    # Numeric paired metric changes retain repeats, including failures/partial.
    paired_metrics = []
    for row in rows:
        baseline = next(
            r
            for r in rows
            if r["cell_id"] == row["cell_id"]
            and r["variant"] == "E10_current"
            and r["representation"] == row["representation"]
        )
        paired_metrics.append(
            {
                k: row[k]
                for k in (
                    "job_id",
                    "domain",
                    "model",
                    "repeat",
                    "variant",
                    "representation",
                )
            }
            | {m + "_delta": row[m] - baseline[m] for m in h.METRICS}
        )
    h.save(directory / "paired-metric-deltas.json", paired_metrics)
    h.save(
        directory / "scoring-contract.json",
        {
            "methods": official.METHODS,
            "top_n": 3,
            "class_threshold": 0.6,
            "property_threshold": 0.7,
            "model": official.EMBEDDING_MODEL,
            "dimensions": 1024,
            "gold_labels": "unchanged",
            "scope": "Term alignment and named direct taxonomy only; not semantic truth, logical acceptance, or independent repeats",
        },
    )
    return {"states": len(runs), "score_rows": len(rows), "strict_rows": len(strict)}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["collect", "score"])
    p.add_argument("--out", required=True)
    a = p.parse_args()
    print(
        __import__("json").dumps(
            collect(a.out) if a.action == "collect" else score(a.out)
        )
    )
