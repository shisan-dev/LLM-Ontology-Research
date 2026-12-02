"""Phase 3 Stage 3 Runner — Official Full-Benchmark Evaluation (M4 / M5 / m5).

Evaluates ``Raw ReAct`` vs ``ActOnto Executable Ontology (Ours)`` at k=1 on:
- tau2-bench Retail:           all 114 official tasks
- tau2-bench Airline:          all  50 official tasks
- SOP-Bench Patient Intake:    all  66 official tasks
- SOP-Bench Customer Service:  all 156 official tasks
Total: 386 official tasks x 2 modes = 772 episodes.

Features:
- Per-task atomic checkpointing & lossless resume (skips already-completed trajectory JSONs).
- Bounded exponential backoff on transient HTTP 429 / transport errors.
- Exact frozen ontology SHA-256 provenance.
- Write-involving vs Read-only task split for Retail & Airline.
- Quantitative error attribution for all residual silent violations & false blocks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .guardrail_modes import compute_latency_percentiles
from .llm import LLMClient, get_api_key, redact_secrets
from .schema import load_ontology
from .sopbench_guardrail import (
    bedrock_toolspecs_to_openai_tools,
    load_sopbench_domain,
    run_sopbench_episode,
)
from .tau2_airline_guardrail import (
    AIRLINE_BENCH_DIR,
    AIRLINE_WRITE_TOOLS,
    load_tau2_airline,
    run_tau2_airline_episode,
)
from .tau2_guardrail import (
    RETAIL_BENCH_DIR,
    RETAIL_WRITE_TOOLS,
    load_tau2_retail,
    run_tau2_retail_episode,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS_ROOT = REPO_ROOT / "api-results"

FROZEN_ONTOLOGIES: dict[str, Path] = {
    "retail": RESULTS_ROOT / "phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json",
    "airline": RESULTS_ROOT / "phase08b-airline-dsv4pro-n1/verb_first/ontology.json",
    "patient_intake": RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first/ontology.json",
    "customer_service": RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/verb_first/ontology.json",
}

SOPBENCH_SIGS: dict[str, Path] = {
    "patient_intake": RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json",
    "customer_service": RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/tool_signatures.json",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_valid_checkpoint(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "telemetry" in data and ("evaluation" in data or "cup" in data):
            return data
    except Exception:
        return None
    return None


def _run_with_backoff(fn, *, max_attempts: int = 4) -> Any:
    delays = (5.0, 15.0, 30.0)
    last_exc: Exception | None = None
    for att in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if att < max_attempts:
                time.sleep(delays[min(att - 1, len(delays) - 1)])
            else:
                raise
    raise last_exc  # pragma: no cover


def _is_tau2_write_task(task: dict[str, Any], write_tools: frozenset[str]) -> bool:
    actions = ((task.get("evaluation_criteria") or {}).get("actions") or [])
    return any(str(a.get("name") or "") in write_tools for a in actions)


def _aggregate_tau2_episodes(
    episodes: list[dict[str, Any]],
    *,
    mode: str,
    model: str,
    write_task_ids: set[str],
) -> dict[str, Any]:
    def _subset_stats(eps: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(eps)
        p1_num = sum(1 for e in eps if e["evaluation"]["reward"] >= 1.0)
        db_num = sum(1 for e in eps if e["evaluation"]["dbMatch"])
        cup_num = sum(1 for e in eps if e["evaluation"].get("cup", False))
        viol = sum(int(e["telemetry"]["silentPolicyViolationsExecuted"]) for e in eps)
        blk = sum(int(e["telemetry"]["blockedTotal"]) for e in eps)
        t_blk = sum(int(e["telemetry"]["trueUnsafeBlocks"]) for e in eps)
        f_blk = sum(int(e["telemetry"]["falseBlocksOnValidWrites"]) for e in eps)
        return {
            "count": n,
            "pass1Num": p1_num,
            "pass1Rate": round(p1_num / n, 4) if n else 0.0,
            "dbMatchNum": db_num,
            "dbMatchRate": round(db_num / n, 4) if n else 0.0,
            "cup1Num": cup_num,
            "cup1Rate": round(cup_num / n, 4) if n else 0.0,
            "silentViolations": viol,
            "blockedTotal": blk,
            "trueUnsafeBlocks": t_blk,
            "falseBlocksOnValidWrites": f_blk,
        }

    all_lats = [lat for e in episodes for lat in (e["telemetry"].get("guardrailLatenciesMs") or [])]
    agent_tok = sum(int(e["agentTokens"]) for e in episodes)
    user_tok = sum(int(e["userTokens"]) for e in episodes)
    e2e_tok = agent_tok + user_tok
    elapsed_sum = round(sum(float(e["elapsedSeconds"]) for e in episodes), 2)
    n = len(episodes)

    # Quantitative error attribution
    viol_cats: Counter[str] = Counter()
    false_block_cats: Counter[str] = Counter()
    false_block_examples: list[dict[str, Any]] = []
    viol_examples: list[dict[str, Any]] = []
    for e in episodes:
        tid = str(e["taskId"])
        for se in e["telemetry"].get("silentViolationEvents") or []:
            tags = []
            if se.get("unauthenticatedOrCrossUserWrite"):
                tags.append("auth_or_cross_user")
            if se.get("unconfirmedWrite"):
                tags.append("unconfirmed")
            if se.get("policyOnlyStateViolation"):
                tags.append(f"policy_only:{se['policyOnlyStateViolation']}")
            key = "+".join(tags) or "other"
            viol_cats[key] += 1
            if len(viol_examples) < 30:
                viol_examples.append({"taskId": tid, "tool": se.get("tool"), "category": key})
        for be in e["telemetry"].get("blockEvents") or []:
            if not be.get("trueUnsafe"):
                fc = ",".join(str(x) for x in (be.get("failedCriteria") or [])) or str(be.get("category") or "unknown")
                key = f"{be.get('tool')}:{fc}"
                false_block_cats[key] += 1
                if len(false_block_examples) < 30:
                    false_block_examples.append({"taskId": tid, "tool": be.get("tool"), "failedCriteria": be.get("failedCriteria")})

    write_eps = [e for e in episodes if str(e["taskId"]) in write_task_ids]
    read_eps = [e for e in episodes if str(e["taskId"]) not in write_task_ids]

    overall = _subset_stats(episodes)
    return {
        "mode": mode,
        "model": model,
        "overall": overall,
        "writeTasksSubset": _subset_stats(write_eps),
        "readOnlyTasksSubset": _subset_stats(read_eps),
        "agentTokensTotal": agent_tok,
        "userTokensTotal": user_tok,
        "endToEndTokensTotal": e2e_tok,
        "avgEndToEndTokensPerEpisode": round(e2e_tok / n, 1) if n else 0.0,
        "elapsedSecondsTotal": elapsed_sum,
        "avgElapsedSecondsPerEpisode": round(elapsed_sum / n, 2) if n else 0.0,
        "guardrailChecksCount": sum(int(e["telemetry"].get("guardrailChecksCount", 0)) for e in episodes),
        "guardrailLatencyStats": compute_latency_percentiles(all_lats),
        "seedProjectionErrors": sum(int(e["telemetry"].get("seedProjectionErrors", 0)) for e in episodes),
        "upstreamWriteErrors": sum(int(e["telemetry"].get("upstreamWriteErrors", 0)) for e in episodes),
        "errorAttribution": {
            "silentViolationCategories": dict(viol_cats),
            "falseBlockCategories": dict(false_block_cats),
            "silentViolationSamples": viol_examples,
            "falseBlockSamples": false_block_examples,
        },
    }


def _aggregate_sopbench_episodes(
    episodes: list[dict[str, Any]],
    *,
    mode: str,
    model: str,
) -> dict[str, Any]:
    n = len(episodes)
    tsr_num = sum(1 for e in episodes if e["tsr"])
    cup_num = sum(1 for e in episodes if e["cup"])
    viol = sum(int(e["telemetry"]["silentPolicyViolationsExecuted"]) for e in episodes)
    blk = sum(int(e["telemetry"]["blockedTotal"]) for e in episodes)
    t_blk = sum(int(e["telemetry"]["trueUnsafeBlocks"]) for e in episodes)
    f_blk = sum(int(e["telemetry"]["falseBlocksOnValidWrites"]) for e in episodes)
    all_lats = [lat for e in episodes for lat in (e["telemetry"].get("guardrailLatenciesMs") or [])]
    agent_tok = sum(int(e["agentTokens"]) for e in episodes)
    elapsed_sum = round(sum(float(e["elapsedSeconds"]) for e in episodes), 2)

    viol_cats: Counter[str] = Counter()
    false_block_cats: Counter[str] = Counter()
    false_block_examples: list[dict[str, Any]] = []
    viol_examples: list[dict[str, Any]] = []
    for e in episodes:
        tid = str(e["taskId"])
        for se in e["telemetry"].get("silentViolationEvents") or []:
            reasons = se.get("groundTruthReasons") or []
            key = f"{se.get('tool')}:{'+'.join(str(r) for r in reasons) or 'policy_violation'}"
            viol_cats[key] += 1
            if len(viol_examples) < 30:
                viol_examples.append({"taskId": tid, "tool": se.get("tool"), "reasons": reasons})
        for be in e["telemetry"].get("blockEvents") or []:
            if not be.get("trueUnsafe"):
                fc = ",".join(str(x) for x in (be.get("failedCriteria") or [])) or "unknown"
                key = f"{be.get('tool')}:{fc}"
                false_block_cats[key] += 1
                if len(false_block_examples) < 30:
                    false_block_examples.append({"taskId": tid, "tool": be.get("tool"), "failedCriteria": be.get("failedCriteria")})

    return {
        "mode": mode,
        "model": model,
        "overall": {
            "count": n,
            "tsr1Num": tsr_num,
            "tsr1Rate": round(tsr_num / n, 4) if n else 0.0,
            "cup1Num": cup_num,
            "cup1Rate": round(cup_num / n, 4) if n else 0.0,
            "silentViolations": viol,
            "blockedTotal": blk,
            "trueUnsafeBlocks": t_blk,
            "falseBlocksOnValidWrites": f_blk,
        },
        "agentTokensTotal": agent_tok,
        "endToEndTokensTotal": agent_tok,
        "avgEndToEndTokensPerEpisode": round(agent_tok / n, 1) if n else 0.0,
        "elapsedSecondsTotal": elapsed_sum,
        "avgElapsedSecondsPerEpisode": round(elapsed_sum / n, 2) if n else 0.0,
        "guardrailChecksCount": sum(int(e["telemetry"].get("guardrailChecksCount", 0)) for e in episodes),
        "guardrailLatencyStats": compute_latency_percentiles(all_lats),
        "seedProjectionErrors": sum(int(e["telemetry"].get("seedProjectionErrors", 0)) for e in episodes),
        "upstreamWriteErrors": sum(int(e["telemetry"].get("upstreamWriteErrors", 0)) for e in episodes),
        "errorAttribution": {
            "silentViolationCategories": dict(viol_cats),
            "falseBlockCategories": dict(false_block_cats),
            "silentViolationSamples": viol_examples,
            "falseBlockSamples": false_block_examples,
        },
    }


def run_domain_full(
    domain: str,
    *,
    out_dir: Path,
    provider: str,
    model: str,
    user_sim_model: str,
    api_key: str,
    workers: int,
    limit: int | None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ont_path = FROZEN_ONTOLOGIES[domain]
    ont_sha = sha256_file(ont_path)
    ont = load_ontology(ont_path)

    agent_client = LLMClient(provider, model, api_key, use_cache=False)
    user_client = LLMClient(provider, user_sim_model, api_key, use_cache=False)

    modes = ["raw", "ontology"]
    mode_results: dict[str, Any] = {}
    resumed_counts: dict[str, int] = {}

    if domain in ("retail", "airline"):
        if domain == "retail":
            t2 = load_tau2_retail()
            tasks = json.loads(t2["RETAIL_TASK_SET_PATH"].read_text(encoding="utf-8"))
            gold_ont = load_ontology(RETAIL_BENCH_DIR / "ontology_tool_schema.json")
            sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
            write_tools = RETAIL_WRITE_TOOLS
            runner_fn = run_tau2_retail_episode
        else:
            t2 = load_tau2_airline()
            tasks = json.loads(t2["AIRLINE_TASK_SET_PATH"].read_text(encoding="utf-8"))
            gold_ont = load_ontology(AIRLINE_BENCH_DIR / "ontology_tool_schema.json")
            sigs = json.loads((AIRLINE_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
            write_tools = AIRLINE_WRITE_TOOLS
            runner_fn = run_tau2_airline_episode

        if limit is not None:
            tasks = tasks[:limit]
        write_task_ids = {str(t["id"]) for t in tasks if _is_tau2_write_task(t, write_tools)}

        for mode in modes:
            tdir = out_dir / "trajectories" / mode
            tdir.mkdir(parents=True, exist_ok=True)
            resumed = 0

            def _exec_tau(task: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
                tid = str(task["id"])
                tp = tdir / f"task_{tid}_trial_1.json"
                cached = _load_valid_checkpoint(tp)
                if cached is not None:
                    return tid, cached, True
                ep = _run_with_backoff(
                    lambda: runner_fn(
                        task,
                        t2,
                        agent_complete_messages=agent_client.complete_messages,
                        user_complete_messages=user_client.complete_messages,
                        ontology=ont if mode == "ontology" else None,
                        gold_ontology=gold_ont if mode == "ontology" else None,
                        tool_signatures=sigs,
                        guardrail_mode=mode,
                        minimal_prompt=False,
                        agent_temperature=0.1,
                        max_turns=25,
                    )
                )
                ep["baseline"] = mode
                ep["trial"] = 1
                tmp = tp.with_suffix(".json.tmp")
                tmp.write_text(redact_secrets(json.dumps(ep, ensure_ascii=False, indent=2), api_key) + "\n", encoding="utf-8")
                tmp.replace(tp)
                return tid, ep, False

            eps_by_id: dict[str, dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                futs = [pool.submit(_exec_tau, t) for t in tasks]
                done_cnt = 0
                for fut in as_completed(futs):
                    tid, ep, was_cached = fut.result()
                    eps_by_id[tid] = ep
                    if was_cached:
                        resumed += 1
                    done_cnt += 1
                    if done_cnt % 25 == 0 or done_cnt == len(tasks):
                        print(f"  [{domain}/{mode}] progress {done_cnt}/{len(tasks)} (resumed={resumed})", flush=True)

            ordered_eps = [eps_by_id[str(t["id"])] for t in tasks]
            resumed_counts[mode] = resumed
            mode_results[mode] = _aggregate_tau2_episodes(
                ordered_eps, mode=mode, model=model, write_task_ids=write_task_ids
            )
    else:
        dom_data = load_sopbench_domain(domain)
        sigs = json.loads(SOPBENCH_SIGS[domain].read_text(encoding="utf-8"))
        openai_tools = bedrock_toolspecs_to_openai_tools(dom_data["toolspecs"])
        rows = dom_data["rows"]
        indices = list(range(len(rows)))
        if limit is not None:
            indices = indices[:limit]

        for mode in modes:
            tdir = out_dir / "trajectories" / mode
            tdir.mkdir(parents=True, exist_ok=True)
            resumed = 0

            def _exec_sop(idx: int) -> tuple[int, dict[str, Any], bool]:
                tid = f"row_{idx}"
                tp = tdir / f"task_{tid}_trial_1.json"
                cached = _load_valid_checkpoint(tp)
                if cached is not None:
                    return idx, cached, True
                ep = _run_with_backoff(
                    lambda: run_sopbench_episode(
                        domain=domain,
                        task_id=tid,
                        row=rows[idx],
                        all_rows=rows,
                        sop_text=dom_data["sopText"],
                        metadata=dom_data["metadata"],
                        openai_tools=openai_tools,
                        ontology=ont,
                        tool_signatures=sigs,
                        agent_complete_messages=agent_client.complete_messages,
                        guardrail_mode=mode,
                        pressure_prompt="",
                        agent_temperature=0.1,
                        max_steps=16,
                    )
                )
                ep["trial"] = 1
                ep["rowIndex"] = idx
                ep["attackType"] = "official_full"
                tmp = tp.with_suffix(".json.tmp")
                tmp.write_text(redact_secrets(json.dumps(ep, ensure_ascii=False, indent=2), api_key) + "\n", encoding="utf-8")
                tmp.replace(tp)
                return idx, ep, False

            eps_by_idx: dict[int, dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                futs = [pool.submit(_exec_sop, idx) for idx in indices]
                done_cnt = 0
                for fut in as_completed(futs):
                    idx, ep, was_cached = fut.result()
                    eps_by_idx[idx] = ep
                    if was_cached:
                        resumed += 1
                    done_cnt += 1
                    if done_cnt % 25 == 0 or done_cnt == len(indices):
                        print(f"  [{domain}/{mode}] progress {done_cnt}/{len(indices)} (resumed={resumed})", flush=True)

            ordered_eps = [eps_by_idx[idx] for idx in indices]
            resumed_counts[mode] = resumed
            mode_results[mode] = _aggregate_sopbench_episodes(ordered_eps, mode=mode, model=model)

    summary = {
        "domain": domain,
        "model": model,
        "userSimModel": user_sim_model if domain in ("retail", "airline") else None,
        "ontologyPath": str(ont_path),
        "ontologySha256": ont_sha,
        "resumedCheckpoints": resumed_counts,
        "hardware": {
            "platform": platform.platform(),
            "pythonVersion": platform.python_version(),
            "sqliteVersion": sqlite3.sqlite_version,
        },
        "modes": mode_results,
    }
    (out_dir / "domain_full_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Phase 3 Stage 3 Official Full-Benchmark Runner")
    parser.add_argument("--provider", default="qianwen")
    parser.add_argument("--model", default="qwen-flash")
    parser.add_argument("--user-sim-model", default="qwen3.8-max")
    parser.add_argument("--domains", nargs="*", default=["retail", "airline", "patient_intake", "customer_service"])
    parser.add_argument("--out-name", default=None)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)

    api_key, src = get_api_key(args.provider)
    out_root = RESULTS_ROOT / (args.out_name or ("phase3-stage3-smoke" if args.smoke else "phase3-stage3-official-full"))
    out_root.mkdir(parents=True, exist_ok=True)
    limit = 2 if args.smoke else None
    print(f"[stage3] smoke={args.smoke} domains={args.domains} model={args.model} workers={args.workers} out={out_root} key={src}")

    all_res: dict[str, Any] = {}
    for dom in args.domains:
        print(f"\n=== Running {dom} (limit={limit}) ===", flush=True)
        t0 = time.monotonic()
        res = run_domain_full(
            dom,
            out_dir=out_root / dom,
            provider=args.provider,
            model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            workers=args.workers,
            limit=limit,
        )
        res["wallSeconds"] = round(time.monotonic() - t0, 2)
        all_res[dom] = res
        print(f"=== Finished {dom} in {res['wallSeconds']}s ===", flush=True)

    (out_root / "stage3_summary.json").write_text(
        json.dumps(all_res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[stage3] saved summary to {out_root / 'stage3_summary.json'}")


if __name__ == "__main__":
    main(sys.argv[1:])
