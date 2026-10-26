"""Post-run graph, physical-budget, fixed-denominator and score receipt checks."""

from __future__ import annotations
import argparse
from collections import Counter
from pathlib import Path
import harness as h
from rdflib.compare import isomorphic


def check(out, require_scores=True, *, write=True):
    out = Path(out)
    errors = []
    warnings = []
    cost = []
    try:
        h.check_freeze(out / "frozen-inputs.json")
    except Exception as exc:
        errors.append(str(exc))
    phase = h.read(out / "phase.json")
    runs = h.read(out / "runs.json")
    jobs = phase["jobs"]
    try:
        h.require_complete(runs, jobs)
    except ValueError as exc:
        errors.append(str(exc))
    ledger = (
        h.read(out / "transport/ledger.json")
        if (out / "transport/ledger.json").exists()
        else {}
    )
    allowed = {x["job_id"] for x in jobs}
    if any(x["job_id"] not in allowed for x in ledger.values()):
        errors.append("Unexpected physical ledger job")
    total = 0
    for job in jobs:
        entries = [x for x in ledger.values() if x["job_id"] == job["job_id"]]
        charged = sum(x.get("charged", x["reservation"]) for x in entries)
        total += charged
        limits = phase["limits"]["jobs"][job["job_id"]]
        if len(entries) > limits["max_attempts"]:
            errors.append("arm request budget exceeded: " + job["job_id"])
        if charged > limits["total_token_budget"]:
            errors.append("arm token budget exceeded: " + job["job_id"])
        if any(not x.get("finished") for x in entries):
            errors.append("Unresolved physical receipt: " + job["job_id"])
        reported = sum((x.get("usage") or {}).get("total_tokens", 0) for x in entries)
        cost.append(
            {
                "job_id": job["job_id"],
                "requests": len(entries),
                "tokens_charged": charged,
                "reported_tokens": reported,
                "unknown_usage": sum(
                    bool(x.get("unknown", not x.get("usage"))) for x in entries
                ),
                "elapsed_ms": sum(x.get("elapsed_ms", 0) for x in entries),
            }
        )
    if len(ledger) > phase["limits"]["global"]["max_attempts"]:
        errors.append("global request budget exceeded")
    if total > phase["limits"]["global"]["total_token_budget"]:
        errors.append("global token budget exceeded")
    for run in runs:
        if run["state"] == "failed":
            continue
        directory = Path(run["output"])
        try:
            graph = h.Graph().parse(str(directory / "ontology.ttl"), format="turtle")
            if not h.classes(graph):
                raise ValueError("No declared classes")
            owl = h.Graph().parse(str(directory / "ontology.owl"), format="xml")
            if not isomorphic(graph, owl):
                raise ValueError("RDFXML lost graph")
            view = h.Graph().parse(
                str(directory / "ontology.identifier.ttl"), format="turtle"
            )
            before, after = h.Graph(), h.Graph()
            for t in graph:
                if t[1] != h.RDFS.label:
                    before.add(t)
            for t in view:
                if t[1] != h.RDFS.label:
                    after.add(t)
            if not isomorphic(before, after):
                raise ValueError("Identifier view changed non-label graph")
        except Exception as exc:
            errors.append(run["job_id"] + ": " + str(exc))
    if require_scores:
        expected = {
            (x["job_id"], v) for x in jobs for v in phase["protocol"]["score_views"]
        }
        for name in ("scored.json", "strict-scored.json"):
            try:
                rows = h.read(out / "evaluation" / name)
                counts = Counter((r["job_id"], r["representation"]) for r in rows)
                if set(counts) != expected or any(n != 1 for n in counts.values()):
                    raise ValueError("Score denominator missing/duplicate")
                for r in rows:
                    if any(
                        not isinstance(r[m], (int, float)) or not 0 <= r[m] <= 1
                        for m in h.METRICS
                    ):
                        raise ValueError("Invalid metric")
                    allowed_score = h.score_allowed(
                        r["state"],
                        (
                            "strict_execution"
                            if name.startswith("strict")
                            else "graph_available"
                        ),
                    )
                    if not allowed_score and any(r[m] != 0 for m in h.METRICS):
                        raise ValueError("Failure policy zero violated")
            except Exception as exc:
                errors.append(name + ": " + str(exc))
    embedding_path = out / "evaluation/embedding-ledger/ledger.json"
    embeddings = h.read(embedding_path) if embedding_path.exists() else {}
    embed_tokens = sum(x.get("charged", x["reservation"]) for x in embeddings.values())
    if (
        len(embeddings) > phase["embedding_limits"]["max_attempts"]
        or embed_tokens > phase["embedding_limits"]["total_token_budget"]
    ):
        errors.append("embedding budget exceeded")
    if any(not x.get("finished") for x in embeddings.values()):
        errors.append("Unresolved embedding receipt")
    report = {
        "passed": not errors,
        "states": len(runs),
        "errors": errors,
        "warnings": warnings,
        "cost_by_run": cost,
        "generation_requests": len(ledger),
        "generation_tokens_charged": total,
        "generation_unknown_usage": sum(
            x.get("unknown", False) for x in ledger.values()
        ),
        "embedding_requests": len(embeddings),
        "embedding_tokens_charged": embed_tokens,
        "total_tokens_charged": total + embed_tokens,
        "semantic_accuracy": "not_established_by_software_verification",
    }
    if write:
        h.save(out / "verification.json", report)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--without-scores", action="store_true")
    a = p.parse_args()
    result = check(a.out, not a.without_scores)
    print(__import__("json").dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
