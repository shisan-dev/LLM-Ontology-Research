"""Prepare/freeze and dispatch isolated E11 state interpreters. No keys, no gold in children."""

import argparse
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
    smoke = Path(review["smoke_output"])
    config = h.read(smoke / "phase.json")
    if config["phase"] != "smoke":
        raise ValueError("Review must refer to separate smoke")
    h.check_freeze(smoke / "frozen-inputs.json")
    if h.read(smoke / "verification.json").get("passed") is not True:
        raise ValueError("Smoke software/output verification not passed")
    scores = h.read(smoke / "evaluation/scored.json")
    if len(scores) != 8:
        raise ValueError("All four smoke arms and both views must be inspected")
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
