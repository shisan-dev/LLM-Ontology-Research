"""Prepare/freeze and dispatch isolated E11 state interpreters. No keys, no gold in children."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import random
import subprocess
import sys
import harness as h


def phase_config(p, phase):
    jobs = h.design(p, phase)
    smoke = phase == "smoke"
    global_caps = {
        "max_attempts": p["smoke"]["attempt_cap"] if smoke else p["formal_attempt_cap"],
        "total_token_budget": (
            p["smoke"]["generation_token_cap"]
            if smoke
            else p["formal_generation_token_cap"]
        ),
    }
    prefix = "smoke" if smoke else "formal"
    return {
        "phase": phase,
        "provider_base_url": h.read(h.ROOT / "provider-discovery.json")[
            "base_url"
        ].rstrip("/"),
        "protocol": p,
        "jobs": jobs,
        "limits": {
            "global": global_caps,
            "jobs": {
                x["job_id"]: {
                    k: p["arms"][x["variant"]][k]
                    for k in ("max_attempts", "total_token_budget")
                }
                for x in jobs
            },
        },
        "embedding_limits": {
            "max_attempts": p["embedding_budget"][prefix + "_max_attempts"],
            "total_token_budget": p["embedding_budget"][prefix + "_total_token_budget"],
        },
    }


def smoke_artifact_snapshot(smoke):
    """Hash the completed artifact set root actually inspected; no score gate."""
    smoke = Path(smoke)
    files = {
        str(p.relative_to(smoke)): h.digest(p)
        for p in sorted(smoke.rglob("*"))
        if p.is_file() and not p.name.endswith((".tmp", ".lock"))
    }
    fingerprint = hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {"sha256": fingerprint, "files": files}


def _usage_tokens(usage):
    usage = usage or {}
    total = usage.get("total_tokens")
    if type(total) is int and total >= 0:
        return total
    a = usage.get("prompt_tokens", usage.get("input_tokens"))
    b = usage.get("completion_tokens", usage.get("output_tokens"))
    return a + b if type(a) is int and a >= 0 and type(b) is int and b >= 0 else None


def validate_smoke_review(path, protocol):
    if not path:
        raise ValueError(
            "Formal freeze requires an explicit inspected smoke review receipt"
        )
    review = h.read(path)
    if review.get("reviewed") is not True or review.get("protocol_sha256") != h.digest(
        h.ROOT / "protocol-draft.json"
    ):
        raise ValueError("Smoke review missing or protocol changed")
    smoke = Path(review["smoke_output"]).resolve()
    config = h.read(smoke / "phase.json")
    expected = phase_config(protocol, "smoke")
    if config != expected or h.read(smoke / "planned-jobs.json") != expected["jobs"]:
        raise ValueError(
            "Smoke must use the fixed four-arm design, model, provider and budgets"
        )
    if (smoke / "transport/pump.lock").exists() or (
        smoke / "evaluation/embedding.lock"
    ).exists():
        raise ValueError("Smoke transport must be stopped before manual review")
    phase_state = (
        h.read(smoke / "transport/phase-state.json")
        if (smoke / "transport/phase-state.json").exists()
        else {}
    )
    if (smoke / "transport/halt.json").exists() or phase_state.get("halt"):
        raise ValueError(
            "Fatal smoke transport halt requires review/correction before formal admission"
        )
    h.check_freeze(smoke / "frozen-inputs.json")
    h.check_freeze(smoke / "generation-inputs.json")
    from verify import check

    recomputed = check(smoke, require_scores=True, write=False)
    if not recomputed["passed"] or h.read(smoke / "verification.json") != recomputed:
        raise ValueError(
            "Smoke artifacts/physical budgets no longer match successful verification"
        )
    runs = h.read(smoke / "runs.json")
    h.require_complete(runs, expected["jobs"])
    by_id = {r["job_id"]: r for r in runs}
    jobs = {j["job_id"]: j for j in expected["jobs"]}
    ledger_path = smoke / "transport/ledger.json"
    if not ledger_path.exists():
        raise ValueError("Real four-arm smoke requires physical dispatch receipts")
    ledger = h.read(ledger_path)
    served = set()
    base_url = expected["provider_base_url"]
    for rid, receipt in ledger.items():
        job = jobs.get(receipt.get("job_id"))
        if not job or not receipt.get("finished") or receipt.get("request_id") != rid:
            raise ValueError("Invalid physical smoke receipt identity/completion")
        if receipt.get("fatal_reason") or receipt.get("http_status") in (401, 403):
            raise ValueError(
                "Fatal physical smoke receipt requires correction before formal admission"
            )
        directory = smoke / "transport/requests" / rid
        request = h.read(directory / "request.json")
        response = h.read(directory / "response.json")
        provider = h.read(directory / "provider.json")
        if (
            request.get("job_id") != job["job_id"]
            or request.get("model") != job["model"]
            or receipt.get("requested_model") != job["model"]
            or receipt.get("base_url") != base_url
        ):
            raise ValueError(
                "Smoke receipt model/provider does not match frozen requested service"
            )
        if (
            type(request.get("max_tokens")) is not int
            or not 1 <= request["max_tokens"] <= protocol["max_output_tokens"]
        ):
            raise ValueError("Invalid smoke output request cap")
        reservation = len(request["prompt"].encode("utf-8")) + request["max_tokens"]
        used = _usage_tokens(receipt.get("usage"))
        if (
            receipt.get("reservation") != reservation
            or receipt.get("charged") != (reservation if used is None else used)
            or receipt.get("unknown") != (used is None)
        ):
            raise ValueError("Smoke receipt charge/reservation mismatch")
        for key in (
            "status",
            "http_status",
            "requested_model",
            "served_model",
            "usage",
            "error",
            "unknown_outcome",
            "base_url",
        ):
            if response.get("meta", {}).get(key) != receipt.get(key):
                raise ValueError(
                    "Smoke response metadata differs from authoritative receipt"
                )
        if receipt.get("served_model") not in (None, job["model"]):
            raise ValueError("Smoke served model mismatch")
        if receipt.get("status") == "ok":
            choices = provider.get("choices", [])
            content = choices[0].get("message", {}).get("content") if choices else None
            if (
                receipt.get("http_status") != 200
                or receipt.get("served_model") != job["model"]
                or provider.get("model") != job["model"]
                or not isinstance(content, str)
                or response.get("raw") != content
                or provider.get("usage") != receipt.get("usage")
                or response["meta"].get("finish_reason")
                != choices[0].get("finish_reason")
            ):
                raise ValueError(
                    "Smoke successful served-model/provider/response evidence is inconsistent"
                )
            served.add(job["job_id"])
    if served != set(jobs):
        raise ValueError(
            "Each of the four smoke arms requires an actual confirmed served-model physical receipt"
        )
    for job_id, job in jobs.items():
        row = by_id[job_id]
        directory = smoke / "cells" / job_id
        if (
            row.get("state") not in {"success", "partial", "failed"}
            or Path(row.get("output", "")).resolve() != directory
            or h.read(directory / "run.json") != row
            or any(row.get(k) != v for k, v in job.items())
        ):
            raise ValueError(
                "Smoke run state/artifacts do not match the inspected fixed arm"
            )
    for filename in ("scored.json", "strict-scored.json"):
        for score in h.read(smoke / "evaluation" / filename):
            row = by_id[score["job_id"]]
            if any(
                score.get(k) != row.get(k)
                for k in ("state", "model", "domain", "repeat", "variant")
            ):
                raise ValueError("Smoke score identity/state differs from run artifact")
    snapshot = smoke_artifact_snapshot(smoke)
    if review.get("artifact_snapshot_sha256") != snapshot["sha256"]:
        raise ValueError(
            "Inspected smoke artifact snapshot changed or was not bound to review"
        )
    return review


def probe(mode):
    r = subprocess.run(
        [str(h.PYTHON), str(h.ROOT / "dependency_probe.py"), mode],
        capture_output=True,
        text=True,
        check=True,
        cwd=h.LEGACY,
    )
    return [Path(x) for x in __import__("json").loads(r.stdout)]


def cache_paths():
    return [
        h.LEGACY / f"本体构建/{name}/outputs/evaluation/embedding-cache.json"
        for name in (
            "覆盖优化实验",
            "外部框架对照实验",
            "外部框架对照实验-解析兼容",
            "三方复验与漏类诊断",
        )
    ]


def prepare(out, phase, smoke_review=None):
    out = Path(out).resolve()
    p = h.read(h.ROOT / "protocol-draft.json")
    if phase == "formal":
        validate_smoke_review(smoke_review, p)
    discovery = h.read(h.ROOT / "provider-discovery.json")
    advertised = {x["id"] for x in discovery["models"] if x.get("advertised")}
    if not set(p["models"].values()) <= advertised:
        raise ValueError(
            "Requested generation model is not advertised; no fallback allowed"
        )
    legacy_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=h.LEGACY,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    if legacy_commit != h.read(h.ROOT / "E10-baseline-freeze.json")["legacy_commit"]:
        raise ValueError("Frozen legacy checkout commit changed")
    config = phase_config(p, phase)
    if (out / "phase.json").exists() and h.read(out / "phase.json") != config:
        raise ValueError("Phase config changed; new revision required")
    h.save(out / "phase.json", config)
    own = [
        *h.ROOT.glob("*.py"),
        *h.ROOT.glob("*.mjs"),
        h.ROOT / "protocol-draft.json",
        h.ROOT / "E10-baseline-freeze.json",
        h.ROOT / "provider-discovery.json",
        out / "phase.json",
    ]
    old = probe("generation")
    new = list((h.CHECKOUT / "cq2linkml/cq2linkml").rglob("*.py"))
    generation = own + old + new + [Path(x["cq_file"]) for x in config["jobs"]]
    h.freeze_files(out / "generation-inputs.json", generation)
    full = generation + probe("evaluation") + [x for x in cache_paths() if x.exists()]
    # All protected legacy/main files already verified by root are guarded at each phase too.
    baseline = h.read(h.ROOT / "E10-baseline-freeze.json")
    for item in baseline["legacy_generation_and_main_hashes_verified"]:
        if h.digest(item["path"]) != item["sha256"]:
            raise ValueError("Frozen E10 baseline drift: " + item["path"])
        full.append(Path(item["path"]))
    h.freeze_files(out / "frozen-inputs.json", full)
    (out / "transport/requests").mkdir(parents=True, exist_ok=True)
    h.save(out / "planned-jobs.json", config["jobs"])
    if phase == "formal":
        h.save(
            out / "formal-manifest.json",
            {
                "phase": config,
                "frozen_inputs_sha256": h.digest(out / "frozen-inputs.json"),
                "smoke_review": h.read(smoke_review),
            },
        )
    return config


def run(out):
    out = Path(out).resolve()
    h.check_freeze(out / "frozen-inputs.json")
    phase = h.read(out / "phase.json")
    jobs = list(phase["jobs"])
    random.Random(20261026).shuffle(jobs)

    def one(job):
        if (out / "cells" / job["job_id"] / "run.json").exists():
            return
        r = subprocess.run(
            [str(h.PYTHON), str(h.ROOT / "child.py"), str(out), job["job_id"]],
            cwd=h.CHECKOUT,
            capture_output=True,
            text=True,
        )
        if r.returncode:
            # Child crashes remain explicit fixed-denominator failures, never silently skipped.
            directory = out / "cells" / job["job_id"]
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "child-error.txt").write_text(r.stderr)
            graph, source = h.find_graph(directory)
            row = {
                **job,
                "output": str(directory),
                "state": "partial" if graph else "failed",
                "controller_state": "child_crashed",
                "error": r.stderr[-2000:],
            }
            if graph:
                row.update(h.persist_graph(graph, directory))
            h.save(directory / "run.json", row)

    with ThreadPoolExecutor(max_workers=phase["protocol"]["concurrent_cells"]) as pool:
        for future in as_completed([pool.submit(one, j) for j in jobs]):
            future.result()
    rows = [h.read(out / "cells" / j["job_id"] / "run.json") for j in jobs]
    h.require_complete(rows, jobs)
    h.save(out / "runs.json", rows)
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["prepare", "run", "check"])
    p.add_argument("--out", required=True)
    p.add_argument("--phase", choices=["smoke", "formal"], default="smoke")
    p.add_argument("--smoke-review")
    a = p.parse_args()
    if a.action == "prepare":
        print(
            __import__("json").dumps(
                {
                    "states": len(prepare(a.out, a.phase, a.smoke_review)["jobs"]),
                    "output": a.out,
                }
            )
        )
    elif a.action == "run":
        print(__import__("json").dumps({"states": len(run(a.out))}))
    else:
        h.check_freeze(Path(a.out) / "frozen-inputs.json")
        print("Frozen dependencies unchanged")
