import importlib.util
import json
from pathlib import Path
import sys
import pytest
from rdflib import Graph, URIRef, RDF, RDFS, OWL, Literal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import harness as h


def test_fixed_denominator_and_duplicates():
    p = h.read(ROOT / "protocol-draft.json")
    jobs = h.design(p, "formal")
    assert len(jobs) == 32 and len({x["job_id"] for x in jobs}) == 32
    h.require_complete(jobs, jobs)
    with pytest.raises(ValueError):
        h.require_complete(jobs[:-1], jobs)
    with pytest.raises(ValueError):
        h.require_complete(jobs + [jobs[0]], jobs)
    assert len(h.design(p, "smoke")) == 4


def test_common_execution_not_controller_coverage():
    assert h.execution_state(True, "partial", "round_limit", True) == "success"
    assert h.execution_state(True, "partial", "patch_rejected", True) == "partial"
    assert h.execution_state(True, "success", "covered", False) == "partial"
    assert h.execution_state(False, "success", "covered", True) == "failed"
    assert h.score_allowed("partial", "graph_available")
    assert not h.score_allowed("partial", "strict_execution")


def test_identifier_labels_only_and_partial_discovery(tmp_path):
    g = Graph()
    c = URIRef("urn:test:Actor")
    g.add((c, RDF.type, OWL.Class))
    g.add((c, RDFS.label, Literal("角色", lang="zh")))
    d = tmp_path / "draft"
    d.mkdir()
    g.serialize(d / "ontology.ttl", format="turtle")
    assert h.find_graph(tmp_path)[0] is not None
    view = h.identifier_view(g)
    assert set(view.objects(c, RDFS.label)) == {Literal("Actor", lang="en")}
    assert set(t for t in view if t[1] != RDFS.label) == set(
        t for t in g if t[1] != RDFS.label
    )


def test_freeze_detects_mutations(tmp_path):
    src = tmp_path / "source"
    src.write_text("a")
    target = tmp_path / "freeze.json"
    h.freeze_files(target, [src])
    h.check_freeze(target)
    src.write_text("b")
    with pytest.raises(ValueError):
        h.check_freeze(target)


def test_recovery_sets_and_taxonomy_exclusions():
    gold = Graph()
    a, b = URIRef("urn:g:A"), URIRef("urn:g:B")
    for c in [a, b]:
        gold.add((c, RDF.type, OWL.Class))
    gold.add((a, RDFS.subClassOf, b))
    pred = Graph()
    for c in [URIRef("urn:p:A"), URIRef("urn:p:B")]:
        pred.add((c, RDF.type, OWL.Class))
    pred.add((URIRef("urn:p:A"), RDFS.subClassOf, URIRef("urn:p:B")))
    assert h.taxonomy_metrics(pred, gold)["recall"] == 1
    assert h.name_recovery({"A"}, {"A", "B", "Odd"}, {"A", "B"}) == {
        "recovered_reference_names": ["B"],
        "lost_reference_names": [],
        "reference_unmatched_additions": ["Odd"],
        "removed_names": [],
    }


def test_phase_limits_and_formal_smoke_gate(tmp_path):
    import run as runner

    p = h.read(ROOT / "protocol-draft.json")
    smoke = runner.phase_config(p, "smoke")
    formal = runner.phase_config(p, "formal")
    assert smoke["limits"]["global"] == {
        "max_attempts": 40,
        "total_token_budget": 420000,
    }
    assert formal["limits"]["global"] == {
        "max_attempts": 320,
        "total_token_budget": 3360000,
    }
    assert sum(x["max_attempts"] for x in formal["limits"]["jobs"].values()) == 320
    with pytest.raises(ValueError):
        runner.validate_smoke_review(None, p)


def test_queue_replay_changed_prompt_refused(tmp_path):
    from client import QueueClient

    request = tmp_path / "transport/requests/j-001"
    h.save(
        request / "response.json",
        {"raw": "answer", "meta": {"usage": {"total_tokens": 3}}},
    )
    q = QueueClient("model", "j", tmp_path)
    assert q.complete("prompt", 10)[0] == "answer"
    replay = QueueClient("model", "j", tmp_path)
    assert replay.complete("prompt", 10)[0] == "answer"
    with pytest.raises(RuntimeError, match="Resume prompt changed"):
        QueueClient("model", "j", tmp_path).complete("changed", 10)


def test_all_failed_scores_keep_32_denominator_and_strict_partial():
    import evaluate as ev

    jobs = h.design(h.read(ROOT / "protocol-draft.json"), "formal")
    runs = [{**x, "state": "failed"} for x in jobs]

    def no_score(*args):
        raise AssertionError("Failed/no graph must not call scorer")

    rows, strict = ev.score_tables(runs, jobs, no_score)
    assert len(rows) == len(strict) == 64
    assert all(r["class_f1"] == r["property_f1"] == 0 for r in rows + strict)
    with pytest.raises(ValueError):
        ev.score_tables(runs[:-1], jobs, no_score)


def test_embedding_cache_rejects_nonfinite_wrong_dimension():
    import evaluate as ev

    with pytest.raises(ValueError):
        ev.validate_vectors({"model": "m", "vectors": {"x": [0] * 3}}, "m")
    with pytest.raises(ValueError):
        ev.validate_vectors(
            {"model": "m", "vectors": {"x": [float("nan")] * 1024}}, "m"
        )


def test_verify_rejects_over_budget_and_duplicate_scores(tmp_path):
    import verify

    p = h.read(ROOT / "protocol-draft.json")
    import run

    phase = run.phase_config(p, "smoke")
    jobs = phase["jobs"]
    h.save(tmp_path / "phase.json", phase)
    h.save(tmp_path / "frozen-inputs.json", {"files": {}})
    h.save(
        tmp_path / "runs.json",
        [{**x, "state": "failed", "output": str(tmp_path / x["job_id"])} for x in jobs],
    )
    h.save(
        tmp_path / "transport/ledger.json",
        {
            "bad": {
                "job_id": jobs[0]["job_id"],
                "reservation": 50001,
                "charged": 50001,
                "finished": "yes",
                "usage": {"total_tokens": 50001},
            }
        },
    )
    report = verify.check(tmp_path, False)
    assert not report["passed"] and any("arm token" in x for x in report["errors"])


def test_isolated_v2_real_controller_exports_and_partial_linkml(tmp_path):
    import subprocess

    job = {
        "job_id": "fixture-v2",
        "cell_id": "fixture",
        "variant": "coverage_v2_full",
        "model": "fixture-model",
        "domain": "test",
        "repeat": 0,
        "cq_file": str(tmp_path / "cqs.json"),
    }
    h.save(tmp_path / "cqs.json", [{"id": "CQ-1", "value": "Which actors exist?"}])
    plan = {
        "requirements": [
            {
                "cq_id": "CQ-1",
                "concepts": [
                    {
                        "name": "Actor",
                        "definition": "Actor",
                        "representation": "class",
                        "support": "explicit",
                        "reason": "CQ actor",
                    }
                ],
            }
        ]
    }
    draft = {
        "fragments": [
            {
                "competency_question": "Which actors exist?",
                "classes": [{"name": "Actor", "description": "Actor"}],
            }
        ]
    }
    for n, value in enumerate((plan, draft), 1):
        h.save(
            tmp_path / f"transport/requests/fixture-v2-{n:03d}/response.json",
            {
                "raw": json.dumps(value),
                "meta": {"usage": {"total_tokens": 5}, "finish_reason": "stop"},
            },
        )
    h.save(tmp_path / "job.json", job)
    program = "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]);import child,harness as h;out=Path(sys.argv[2]);work=out/'work';work.mkdir();native,source=child.v2(h.read(out/'job.json'),out,work,h.read(h.ROOT/'protocol-draft.json'));h.save(out/'native.json',native)"
    subprocess.run(
        [str(h.PYTHON), "-c", program, str(ROOT), str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    native = h.read(tmp_path / "native.json")
    assert native["state"] == "success"
    assert len(native["request_ids"]) == 2
    graph = Graph().parse(str(tmp_path / "work/ontology.ttl"))
    assert len(h.classes(graph)) == 1
    assert (tmp_path / "work/ontology.owl").exists() and (
        tmp_path / "work/draft/ontology.ttl"
    ).exists()


@pytest.mark.parametrize(
    "arm,expected_calls",
    [("A_original", 2), ("E10_current", 3), ("ordinary_review", 3)],
)
def test_legacy_isolated_frozen_adapter_and_ordinary_noop(
    tmp_path, arm, expected_calls
):
    import subprocess

    job = {
        "job_id": "fixture-legacy",
        "cell_id": "fixture",
        "variant": arm,
        "model": "fixture-model",
        "domain": "test",
        "repeat": 0,
        "cq_file": str(tmp_path / "cqs.json"),
    }
    h.save(tmp_path / "cqs.json", [{"id": "CQ-1", "value": "Which actors exist?"}])
    h.save(tmp_path / "job.json", job)
    plan = {
        "requirements": [
            {
                "cq_id": "CQ-1",
                "concepts": [
                    {
                        "name": "Actor",
                        "definition": "Actor",
                        "representation": "class",
                        "support": "explicit",
                        "reason": "CQ actor",
                    }
                ],
            }
        ]
    }
    draft = {
        "competency_question": "Which actors exist?",
        "classes": [{"name": "Actor", "description": "Actor"}],
    }
    noop = {"competency_question": "Which actors exist?", "classes": []}
    if arm == "A_original":
        g = Graph()
        g.add((URIRef("urn:test:Actor"), RDF.type, OWL.Class))
        responses = [
            "Concepts: Actor\nRelationships:\nDataProperties:\nInverseProperties:",
            g.serialize(format="xml"),
        ]
    else:
        responses = [
            json.dumps(x)
            for x in [plan, draft, noop] + ([noop] if arm == "ordinary_review" else [])
        ]
    for n, value in enumerate(responses, 1):
        h.save(
            tmp_path / f"transport/requests/fixture-legacy-{n:03d}/response.json",
            {
                "raw": value,
                "meta": {"usage": {"total_tokens": 5}, "finish_reason": "stop"},
            },
        )
    program = "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import child,harness as h;out=Path(sys.argv[2]);work=out/'work';work.mkdir();native,source=child.legacy(h.read(out/'job.json'),out,work,h.read(h.ROOT/'protocol-draft.json'));h.save(out/'native.json',native);assert 'cq2linkml.coverage_v2' not in sys.modules"
    proc = subprocess.run(
        [str(h.PYTHON), "-c", program, str(ROOT), str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    native = h.read(tmp_path / "native.json")
    assert native["state"] == "success", native
    assert len(native["request_ids"]) == expected_calls
    if arm == "ordinary_review":
        assert native["stop_reason"] == "no_op"


def test_late_legacy_failure_keeps_last_valid_draft_partial(tmp_path):
    import subprocess

    job = {
        "job_id": "fixture-partial",
        "cell_id": "fixture",
        "variant": "E10_current",
        "model": "fixture-model",
        "domain": "test",
        "repeat": 0,
        "cq_file": str(tmp_path / "cqs.json"),
    }
    h.save(tmp_path / "cqs.json", [{"id": "CQ-1", "value": "Which actors exist?"}])
    h.save(tmp_path / "job.json", job)
    import run

    phase = run.phase_config(h.read(ROOT / "protocol-draft.json"), "smoke")
    phase["jobs"] = [job]
    h.save(tmp_path / "phase.json", phase)
    h.save(tmp_path / "generation-inputs.json", {"files": {}})
    plan = {
        "requirements": [
            {
                "cq_id": "CQ-1",
                "concepts": [
                    {
                        "name": "Actor",
                        "definition": "Actor",
                        "representation": "class",
                        "support": "explicit",
                        "reason": "CQ actor",
                    }
                ],
            }
        ]
    }
    draft = {
        "competency_question": "Which actors exist?",
        "classes": [{"name": "Actor", "description": "Actor"}],
    }
    for n, value in enumerate((plan, draft), 1):
        h.save(
            tmp_path / f"transport/requests/fixture-partial-{n:03d}/response.json",
            {
                "raw": json.dumps(value),
                "meta": {"usage": {"total_tokens": 5}, "finish_reason": "stop"},
            },
        )
    h.save(
        tmp_path / "transport/requests/fixture-partial-003/response.json",
        {"error": "HTTP 500 known error", "meta": {}},
    )
    program = "import sys;sys.path.insert(0,sys.argv[1]);import child,harness as h;out=__import__('pathlib').Path(sys.argv[2]);child.execute(h.read(out/'job.json'),out)"
    proc = subprocess.run(
        [str(h.PYTHON), "-c", program, str(ROOT), str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    row = h.read(tmp_path / "cells/fixture-partial/run.json")
    assert row["state"] == "partial"
    assert row["native_record"]["state"] == "failed"
    assert (tmp_path / "cells/fixture-partial/ontology.ttl").exists()


def test_exact_name_metrics_and_matched_property_reference_recovery():
    import evaluate as ev

    assert ev.exact_metrics({"A", "Odd"}, {"A", "B"}) == {
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
        "matched_names": ["A"],
        "prediction_count": 2,
        "reference_count": 2,
    }
    before = {"property_details": {"ObjectProperty": {"best_map": {}}}}
    after = {
        "property_details": {
            "ObjectProperty": {
                "best_map": {"uses": {"gold_term": "uses", "pred_term": "uses"}}
            }
        }
    }
    assert ev.matched_recovery(before, after, "property")[
        "matched_reference_names_recovered"
    ] == ["ObjectProperty::uses"]


def test_actual_prepare_keeps_gold_and_cache_out_of_generation_guard(tmp_path):
    import run

    phase = run.prepare(tmp_path, "smoke")
    generated = h.read(tmp_path / "generation-inputs.json")["files"]
    full = h.read(tmp_path / "frozen-inputs.json")["files"]
    assert len(phase["jobs"]) == 4
    assert not any(
        "/00_gold_standard/" in p or p.endswith("embedding-cache.json")
        for p in generated
    )
    assert any("/00_gold_standard/" in p for p in full)
    assert any(p.endswith("/semantic_scores.py") for p in full)
    assert any(p.endswith("/concept/eval_concept.py") for p in full)
    assert any(p.endswith("/property/eval_property.py") for p in full)
    assert not (tmp_path / "formal-manifest.json").exists()


# Synthetic artifacts exercise admission policy only; they are never a live smoke.
def _review_smoke_bundle(tmp_path, physical=True):
    import run
    import verify

    p = h.read(ROOT / "protocol-draft.json")
    phase = run.phase_config(p, "smoke")
    out = tmp_path / "smoke"
    h.save(out / "phase.json", phase)
    h.save(out / "frozen-inputs.json", {"files": {}})
    h.save(out / "generation-inputs.json", {"files": {}})
    h.save(out / "planned-jobs.json", phase["jobs"])
    rows = []
    ledger = {}
    base = h.read(ROOT / "provider-discovery.json")["base_url"]
    for job in phase["jobs"]:
        directory = out / "cells" / job["job_id"]
        row = {
            **job,
            "state": "failed",
            "output": str(directory),
            "controller_state": "failed",
            "stop_reason": "stage_failed",
        }
        rows.append(row)
        h.save(directory / "run.json", row)
        if physical:
            rid = job["job_id"] + "-001"
            request = {
                "job_id": job["job_id"],
                "model": job["model"],
                "prompt": "p",
                "max_tokens": 10,
                "temperature": 0.1,
            }
            raw = "invalid generation JSON in a test fixture"
            receipt = {
                "status": "ok",
                "requested_model": job["model"],
                "served_model": job["model"],
                "http_status": 200,
                "usage": {"total_tokens": 10},
                "elapsed_ms": 1,
                "error": "",
                "unknown_outcome": False,
                "base_url": base,
            }
            ledger[rid] = {
                **receipt,
                "request_id": rid,
                "job_id": job["job_id"],
                "reservation": 11,
                "charged": 10,
                "unknown": False,
                "started": "2026-10-26T00:00:00Z",
                "finished": "2026-10-26T00:00:01Z",
            }
            d = out / "transport/requests" / rid
            h.save(d / "request.json", request)
            h.save(
                d / "provider.json",
                {
                    "model": job["model"],
                    "usage": receipt["usage"],
                    "choices": [{"message": {"content": raw}, "finish_reason": "stop"}],
                },
            )
            h.save(
                d / "response.json",
                {"raw": raw, "meta": {**receipt, "finish_reason": "stop"}},
            )
    h.save(out / "runs.json", rows)
    if physical:
        h.save(out / "transport/ledger.json", ledger)
    for filename, policy in [
        ("scored.json", "graph_available"),
        ("strict-scored.json", "strict_execution"),
    ]:
        h.save(
            out / "evaluation" / filename,
            [
                {
                    **row,
                    "representation": view,
                    "score_policy": policy,
                    **{m: 0 for m in h.METRICS},
                }
                for row in rows
                for view in p["score_views"]
            ],
        )
    assert verify.check(out)["passed"]
    return out


def _bind_review(out, path):
    import hashlib

    files = {
        str(p.relative_to(out)): h.digest(p)
        for p in sorted(out.rglob("*"))
        if p.is_file() and not p.name.endswith((".tmp", ".lock"))
    }
    fingerprint = hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    h.save(
        path,
        {
            "reviewed": True,
            "smoke_output": str(out),
            "protocol_sha256": h.digest(ROOT / "protocol-draft.json"),
            "artifact_snapshot_sha256": fingerprint,
        },
    )


def test_formal_gate_rejects_zero_dispatch_reviewed_fixture(tmp_path):
    import run

    out = _review_smoke_bundle(tmp_path, False)
    review = tmp_path / "review.json"
    _bind_review(out, review)
    with pytest.raises(ValueError, match="physical|receipt"):
        run.validate_smoke_review(review, h.read(ROOT / "protocol-draft.json"))


def test_formal_gate_accepts_four_served_arms_even_when_generation_failed(tmp_path):
    import run

    out = _review_smoke_bundle(tmp_path)
    review = tmp_path / "review.json"
    _bind_review(out, review)
    assert (
        run.validate_smoke_review(review, h.read(ROOT / "protocol-draft.json"))[
            "reviewed"
        ]
        is True
    )


@pytest.mark.parametrize(
    "defect",
    [
        "missing_arm",
        "wrong_served_model",
        "wrong_base_url",
        "changed_inspected_artifact",
    ],
)
def test_formal_gate_rejects_inconsistent_receipts_or_changed_inspected_artifacts(
    tmp_path, defect
):
    import run

    out = _review_smoke_bundle(tmp_path)
    review = tmp_path / "review.json"
    ledger = h.read(out / "transport/ledger.json")
    rid = next(iter(ledger))
    if defect == "missing_arm":
        del ledger[rid]
    if defect == "wrong_served_model":
        ledger[rid]["served_model"] = "other"
    if defect == "wrong_base_url":
        ledger[rid]["base_url"] = "https://other.invalid/v1"
    if defect != "changed_inspected_artifact":
        h.save(out / "transport/ledger.json", ledger)
        import verify

        verify.check(out)
    _bind_review(out, review)
    if defect == "changed_inspected_artifact":
        response = out / "transport/requests" / rid / "provider.json"
        value = h.read(response)
        value["changed_after_manual_review"] = True
        h.save(response, value)
    with pytest.raises(ValueError):
        run.validate_smoke_review(review, h.read(ROOT / "protocol-draft.json"))
