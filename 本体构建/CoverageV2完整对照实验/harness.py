"""Shared E11 contracts. No generation imports and no credentials."""

from __future__ import annotations
from collections import Counter
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote
from rdflib import Graph, URIRef, Literal, RDF, RDFS, OWL
from rdflib.compare import isomorphic

ROOT = Path(__file__).resolve().parent
CHECKOUT = ROOT.parents[1]
PROJECT = Path("/Users/a1/LLM-Ontology-Research")
OLD = PROJECT / ".planning/2026-10-24-public-benchmarks"
LEGACY = Path("/Users/a1/.codex/worktrees/ontology-global-plan/LLM-Ontology-Research")
PYTHON = PROJECT / "本体构建/原版A复现实验/.venv/bin/python"
ARMS = ("A_original", "E10_current", "coverage_v2_full", "ordinary_review")
METRICS = tuple(
    f"{k}_{m}" for k in ("class", "property") for m in ("precision", "recall", "f1")
)


def read(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def design(protocol, phase):
    if phase not in {"formal", "smoke"}:
        raise ValueError("Invalid phase")
    domains = protocol["domains"] if phase == "formal" else protocol["smoke"]["domains"]
    repeats = protocol["repeats"] if phase == "formal" else [0]
    models = (
        protocol["models"]
        if phase == "formal"
        else {"deepseek": protocol["models"]["deepseek"]}
    )
    return [
        dict(
            job_id=f"{tag}-r{repeat}-{domain}-{arm}",
            cell_id=f"{tag}-r{repeat}-{domain}",
            tag=tag,
            model=model,
            domain=domain,
            repeat=repeat,
            variant=arm,
            cq_file=str(
                OLD
                / f"sources/cq4oe/CQ2Onto/competency_question/{domain}_cq2onto_cqs.json"
            ),
        )
        for repeat in repeats
        for domain in domains
        for tag, model in models.items()
        for arm in ARMS
    ]


def require_complete(rows, jobs):
    counts = Counter(x["job_id"] for x in rows)
    if set(counts) != {x["job_id"] for x in jobs} or any(
        x != 1 for x in counts.values()
    ):
        raise ValueError("Missing, duplicate or unexpected states in fixed denominator")


def execution_state(graph, native, stop, exports):
    if not graph:
        return "failed"
    normal = {
        "covered",
        "no_actionable_gaps",
        "no_op",
        "repeated_gaps",
        "round_limit",
        "repair_disabled",
    }
    return (
        "success"
        if exports and (stop in normal or (native == "success" and not stop))
        else "partial"
    )


def score_allowed(state, policy):
    if policy not in {"graph_available", "strict_execution"}:
        raise ValueError("Unknown scoring policy")
    return state == "success" or (state == "partial" and policy == "graph_available")


def local_id(uri):
    return unquote(str(uri).rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1])


def classes(g):
    return set(g.subjects(RDF.type, OWL.Class)) | set(g.subjects(RDF.type, RDFS.Class))


def identifier_view(graph):
    view = Graph()
    for t in graph:
        if t[1] != RDFS.label:
            view.add(t)
    named = (
        classes(graph)
        | set(graph.subjects(RDF.type, OWL.ObjectProperty))
        | set(graph.subjects(RDF.type, OWL.DatatypeProperty))
    )
    for uri in named:
        if isinstance(uri, URIRef):
            view.add((uri, RDFS.label, Literal(local_id(uri), lang="en")))
    a, b = Graph(), Graph()
    for t in graph:
        if t[1] != RDFS.label:
            a.add(t)
    for t in view:
        if t[1] != RDFS.label:
            b.add(t)
    if not isomorphic(a, b):
        raise AssertionError("Identifier view changed non-label structure")
    return view


def find_graph(directory):
    directory = Path(directory)
    paths = [directory / "ontology.ttl"] + sorted(
        directory.rglob("ontology.ttl"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    errors = []
    for p in dict.fromkeys(paths):
        if not p.exists():
            continue
        try:
            g = Graph().parse(str(p), format="turtle")
            if classes(g):
                return g, p
        except Exception as exc:
            errors.append(str(exc))
    return None, None


def persist_graph(g, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    g.serialize(directory / "ontology.ttl", format="turtle")
    g.serialize(directory / "ontology.owl", format="xml")
    identifier_view(g).serialize(directory / "ontology.identifier.ttl", format="turtle")
    if not isomorphic(g, Graph().parse(str(directory / "ontology.owl"), format="xml")):
        raise AssertionError("RDFXML lost graph")
    return {
        "class_count": len(classes(g)),
        "triples": len(g),
        "ontology_sha256": digest(directory / "ontology.ttl"),
    }


def freeze_files(target, files):
    values = {
        str(Path(p).resolve()): digest(p)
        for p in sorted(set(map(Path, files)))
        if p.is_file()
    }
    if Path(target).exists():
        if read(target)["files"] != values:
            raise ValueError("Frozen dependencies changed; use a new revision")
    else:
        save(target, {"files": values, "frozen_before_generation": True})


def check_freeze(target):
    for p, sha in read(target)["files"].items():
        if not Path(p).exists() or digest(p) != sha:
            raise ValueError("Frozen dependency changed: " + p)


def name_recovery(before, after, gold):
    return {
        "recovered_reference_names": sorted((after - before) & gold),
        "lost_reference_names": sorted((before - after) & gold),
        "reference_unmatched_additions": sorted((after - before) - gold),
        "removed_names": sorted(before - after),
    }


def taxonomy_metrics(pred, gold):
    gc = classes(gold)
    pc = classes(pred)
    aliases = {}
    mapping = {}
    excluded = []
    for c in gc:
        if not isinstance(c, URIRef):
            continue
        labels = {local_id(c)} | {
            str(x)
            for x in gold.objects(c, RDFS.label)
            if not x.language or x.language == "en"
        }
        for x in labels:
            aliases.setdefault(x, set()).add(c)
    for c in pc:
        names = {local_id(c)} | {
            str(x)
            for x in pred.objects(c, RDFS.label)
            if not x.language or x.language == "en"
        }
        matches = set().union(*(aliases.get(x, set()) for x in names))
        if len(matches) == 1:
            mapping[c] = next(iter(matches))
        else:
            excluded.append(
                {
                    "prediction": str(c),
                    "reason": "unmapped_or_ambiguous",
                    "candidates": sorted(map(str, matches)),
                }
            )
    ge = set()
    pe = set()
    for a, b in gold.subject_objects(RDFS.subClassOf):
        if isinstance(a, URIRef) and isinstance(b, URIRef) and a in gc and b in gc:
            ge.add((a, b))
        else:
            excluded.append(
                {
                    "reference_edge": [str(a), str(b)],
                    "reason": "not_two_named_declared_classes",
                }
            )
    unmapped = 0
    for a, b in pred.subject_objects(RDFS.subClassOf):
        if a in mapping and b in mapping:
            pe.add((mapping[a], mapping[b]))
        else:
            unmapped += 1
            excluded.append(
                {"prediction_edge": [str(a), str(b)], "reason": "unmapped_endpoint"}
            )
    tp = len(pe & ge)
    den = len(pe) + unmapped
    p = tp / den if den else 0
    r = tp / len(ge) if ge else 0
    return {
        "precision": p,
        "recall": r,
        "f1": 2 * p * r / (p + r) if p + r else 0,
        "matched": tp,
        "prediction_edges": den,
        "reference_edges": len(ge),
        "mapping": {str(k): str(v) for k, v in mapping.items()},
        "exclusions": excluded,
        "reference_named_edges": sorted([list(map(str, x)) for x in ge]),
        "matched_named_edges": sorted([list(map(str, x)) for x in pe & ge]),
    }
