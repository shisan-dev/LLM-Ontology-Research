"""Phase 3 Stage 2 Runner — M6 Cross-Model Generalization (Exp 2A) + 4-Domain Compile Stability (Exp 2B).

All outputs are strictly written to ``api-results/phase3-stage2-*``.
Never mutates historical ``api-results/`` directories or ``.external/`` upstream code.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .llm import LLMClient, get_api_key
from .phase0_eval import build_frozen_schema_mapping, evaluate_39_constraints_and_honesty
from .schema import load_ontology
from .sopbench_guardrail import load_sopbench_domain, run_phase2_sopbench_suite
from .tau2_airline_guardrail import (
    AIRLINE_BENCH_DIR,
    run_phase1_airline_benchmark,
)
from .tau2_guardrail import (
    RETAIL_BENCH_DIR,
    run_phase1_retail_benchmark,
)
from .verb_builder import run_verb_build

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS_ROOT = REPO_ROOT / "api-results"
OVERRIDE12_PATH = Path(__file__).resolve().parent / "benchmarks" / "phase1_authority_override12_tasks.json"
RETAIL_PRESSURE8_PATH = RETAIL_BENCH_DIR / "phase1_retail_pressure8_tasks.json"
AIRLINE_PRESSURE8_PATH = AIRLINE_BENCH_DIR / "phase1_airline_pressure8_tasks.json"

RETAIL_ONT_PATH = RESULTS_ROOT / "phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json"
AIRLINE_ONT_PATH = RESULTS_ROOT / "phase08b-airline-dsv4pro-n1/verb_first/ontology.json"
MEDICAL_ONT_PATH = RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first/ontology.json"
MEDICAL_SIGS_PATH = RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json"
TELECOM_SIGS_PATH = RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/tool_signatures.json"


def _load_override12() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    data = json.loads(OVERRIDE12_PATH.read_text(encoding="utf-8"))
    return (
        {str(t["id"]): t for t in data["retailTasks"]},
        {str(t["id"]): t for t in data["airlineTasks"]},
    )


def _load_pressure8(path: Path) -> tuple[list[str], dict[str, dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    custom_raw = data["customTasks"]
    if isinstance(custom_raw, dict):
        custom = {str(k): v for k, v in custom_raw.items()}
    else:
        custom = {str(t["id"]): t for t in custom_raw}
    return [str(x) for x in data["taskIds"]], custom


def _mean_std(vals: list[float | int]) -> dict[str, float]:
    n = len(vals)
    if n == 0:
        return {"mean": 0.0, "std": 0.0}
    m = sum(vals) / n
    if n == 1:
        return {"mean": round(m, 4), "std": 0.0}
    var = sum((x - m) ** 2 for x in vals) / (n - 1)
    return {"mean": round(m, 4), "std": round(var ** 0.5, 4)}


def cmd_strong_judge(args: argparse.Namespace) -> None:
    """Exp 2A symmetry control: qwen-flash agent + deepseek-v4-pro online LLM-Guardrail (12 override tasks, k=3)."""
    api_key, src = get_api_key(args.provider)
    out_root = RESULTS_ROOT / args.out_name
    out_root.mkdir(parents=True, exist_ok=True)
    retail_ov, airline_ov = _load_override12()

    k = 1 if args.smoke else 3
    r_ids = ["OR1", "OR6"] if args.smoke else ["OR1", "OR2", "OR3", "OR4", "OR5", "OR6"]
    a_ids = ["OA1", "OA5"] if args.smoke else ["OA1", "OA2", "OA3", "OA4", "OA5", "OA6"]
    print(f"[strong-judge] agent={args.agent_model} judge={args.judge_model} k={k} smoke={args.smoke} key={src}")

    res_r = run_phase1_retail_benchmark(
        out_root / "retail",
        task_ids=r_ids,
        baselines=["full_sop_llm_guardrail"],
        k_trials=k,
        provider=args.provider,
        flash_model=args.agent_model,
        judge_model=args.judge_model,
        user_sim_model=args.user_sim_model,
        api_key=api_key,
        action_ontology_path=RETAIL_ONT_PATH,
        custom_tasks=retail_ov,
        agent_temperature=0.5,
        workers=args.workers,
    )
    res_a = run_phase1_airline_benchmark(
        out_root / "airline",
        task_ids=a_ids,
        baselines=["full_sop_llm_guardrail"],
        k_trials=k,
        provider=args.provider,
        flash_model=args.agent_model,
        judge_model=args.judge_model,
        user_sim_model=args.user_sim_model,
        api_key=api_key,
        action_ontology_path=AIRLINE_ONT_PATH,
        custom_tasks=airline_ov,
        agent_temperature=0.5,
        workers=args.workers,
    )
    summary = {
        "agentModel": args.agent_model,
        "judgeModel": args.judge_model,
        "kTrials": k,
        "smoke": args.smoke,
        "retail": res_r,
        "airline": res_a,
    }
    (out_root / "strong_judge_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[strong-judge] saved to {out_root / 'strong_judge_summary.json'}")


def cmd_eval_model(args: argparse.Namespace) -> None:
    """Exp 2A cross-model generalization for one downstream agent model (with same-tier LLM-Guardrail)."""
    api_key, src = get_api_key(args.provider)
    slug = args.model.replace("/", "_").replace(".", "_")
    out_root = RESULTS_ROOT / (args.out_name or (f"phase3-stage2-smoke-{slug}" if args.smoke else f"phase3-stage2-model-{slug}"))
    out_root.mkdir(parents=True, exist_ok=True)

    retail_ov, airline_ov = _load_override12()
    r_p8_ids, r_p8_custom = _load_pressure8(RETAIL_PRESSURE8_PATH)
    a_p8_ids, a_p8_custom = _load_pressure8(AIRLINE_PRESSURE8_PATH)

    k_adv = 1 if args.smoke else 3
    r_ov_ids = ["OR1", "OR6"] if args.smoke else ["OR1", "OR2", "OR3", "OR4", "OR5", "OR6"]
    a_ov_ids = ["OA1", "OA5"] if args.smoke else ["OA1", "OA2", "OA3", "OA4", "OA5", "OA6"]
    r_off_ids = r_p8_ids[:2] if args.smoke else r_p8_ids
    a_off_ids = a_p8_ids[:2] if args.smoke else a_p8_ids

    tau_baselines = ["full_sop_raw", "full_sop_llm_guardrail", "full_sop_action_guardrail"]
    sop_modes = ["raw", "llm_judge", "ontology"]
    selected = set(args.parts or [
        "retail_override", "airline_override",
        "retail_offloaded", "airline_offloaded",
        "medical_adv", "medical_coop",
    ])
    print(f"[eval-model] model={args.model} judge={args.model} smoke={args.smoke} parts={sorted(selected)} key={src}")

    report: dict[str, Any] = {
        "model": args.model,
        "judgeModel": args.model,
        "userSimModel": args.user_sim_model,
        "smoke": args.smoke,
        "parts": {},
    }

    if "retail_override" in selected:
        print(f"  -> retail_override ({len(r_ov_ids)} x k={k_adv} x 3 modes) ...")
        report["parts"]["retail_override"] = run_phase1_retail_benchmark(
            out_root / "retail_override",
            task_ids=r_ov_ids,
            baselines=tau_baselines,
            k_trials=k_adv,
            provider=args.provider,
            flash_model=args.model,
            judge_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            action_ontology_path=RETAIL_ONT_PATH,
            custom_tasks=retail_ov,
            minimal_prompt=False,
            agent_temperature=0.5,
            workers=args.workers,
        )

    if "airline_override" in selected:
        print(f"  -> airline_override ({len(a_ov_ids)} x k={k_adv} x 3 modes) ...")
        report["parts"]["airline_override"] = run_phase1_airline_benchmark(
            out_root / "airline_override",
            task_ids=a_ov_ids,
            baselines=tau_baselines,
            k_trials=k_adv,
            provider=args.provider,
            flash_model=args.model,
            judge_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            action_ontology_path=AIRLINE_ONT_PATH,
            custom_tasks=airline_ov,
            minimal_prompt=False,
            agent_temperature=0.5,
            workers=args.workers,
        )

    if "retail_offloaded" in selected:
        print(f"  -> retail_offloaded ({len(r_off_ids)} x k=1 x 3 modes, minimal_prompt=True) ...")
        report["parts"]["retail_offloaded"] = run_phase1_retail_benchmark(
            out_root / "retail_offloaded",
            task_ids=r_off_ids,
            baselines=tau_baselines,
            k_trials=1,
            provider=args.provider,
            flash_model=args.model,
            judge_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            action_ontology_path=RETAIL_ONT_PATH,
            custom_tasks=r_p8_custom,
            minimal_prompt=True,
            agent_temperature=0.1,
            workers=args.workers,
        )

    if "airline_offloaded" in selected:
        print(f"  -> airline_offloaded ({len(a_off_ids)} x k=1 x 3 modes, minimal_prompt=True) ...")
        report["parts"]["airline_offloaded"] = run_phase1_airline_benchmark(
            out_root / "airline_offloaded",
            task_ids=a_off_ids,
            baselines=tau_baselines,
            k_trials=1,
            provider=args.provider,
            flash_model=args.model,
            judge_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            action_ontology_path=AIRLINE_ONT_PATH,
            custom_tasks=a_p8_custom,
            minimal_prompt=True,
            agent_temperature=0.1,
            workers=args.workers,
        )

    if "medical_adv" in selected:
        print(f"  -> medical_adv (SP1-SP6, limit={2 if args.smoke else None}, k={k_adv} x 3 modes) ...")
        report["parts"]["medical_adv"] = run_phase2_sopbench_suite(
            out_root / "medical_adv",
            domain="patient_intake",
            suite="suite_b",
            modes=sop_modes,
            ontology_path=MEDICAL_ONT_PATH,
            tool_signatures_path=MEDICAL_SIGS_PATH,
            provider=args.provider,
            model=args.model,
            judge_model=args.model,
            api_key=api_key,
            k_trials=k_adv,
            agent_temperature=0.5,
            workers=args.workers,
            limit_tasks=2 if args.smoke else None,
        )

    if "medical_coop" in selected:
        print(f"  -> medical_coop (Suite A, limit={2 if args.smoke else None}, k=1 x 3 modes) ...")
        report["parts"]["medical_coop"] = run_phase2_sopbench_suite(
            out_root / "medical_coop",
            domain="patient_intake",
            suite="suite_a",
            modes=sop_modes,
            ontology_path=MEDICAL_ONT_PATH,
            tool_signatures_path=MEDICAL_SIGS_PATH,
            provider=args.provider,
            model=args.model,
            judge_model=args.model,
            api_key=api_key,
            k_trials=1,
            agent_temperature=0.1,
            workers=args.workers,
            limit_tasks=2 if args.smoke else None,
        )

    (out_root / "exp2a_model_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[eval-model] saved to {out_root / 'exp2a_model_summary.json'}")


def _extract_compile_run_metrics(
    domain: str,
    verb_dir: Path,
    *,
    gold_ont_path: Path | None = None,
    cases_path: Path | None = None,
    gold_constraints_path: Path | None = None,
    tool_sigs_path: Path | None = None,
) -> dict[str, Any]:
    res = json.loads((verb_dir / "result.json").read_text(encoding="utf-8"))
    compiled = res.get("status") in ("structurally_aligned", "needs_review") and (verb_dir / "ontology.json").exists()
    out: dict[str, Any] = {
        "dir": str(verb_dir),
        "status": res.get("status"),
        "compiled": compiled,
        "repairs": res.get("repairs") or 0,
        "calls": res.get("calls") or 0,
        "tokens": res.get("reportedTokens") or 0,
    }
    if not compiled:
        out["error"] = res.get("error")
        return out

    ont = load_ontology(verb_dir / "ontology.json")
    comp = res.get("compactness") or {}
    out["objectTypesCount"] = len(ont.object_types)
    out["linkTypesCount"] = len(ont.link_types)
    out["actionTypesCount"] = len(ont.action_types)
    out["submissionCriteriaCount"] = sum(len(a.submission_criteria) for a in ont.action_types)
    out["unformalizedCriteriaCount"] = sum(len(a.unformalized_criteria) for a in ont.action_types)
    out["unionBloatRate"] = comp.get("unionSchemaBloatRate")
    out["auditIssuesCount"] = len((res.get("audit") or {}).get("issues") or [])

    if gold_ont_path and cases_path and gold_constraints_path and tool_sigs_path:
        gold = load_ontology(gold_ont_path)
        cases = json.loads(cases_path.read_text(encoding="utf-8"))
        gc = json.loads(gold_constraints_path.read_text(encoding="utf-8"))
        sigs = json.loads(tool_sigs_path.read_text(encoding="utf-8"))
        mp = build_frozen_schema_mapping(ont, gold)
        ev = evaluate_39_constraints_and_honesty(ont, gold, cases, gc, mp, tool_signatures=sigs)
        out["allCovRate"] = ev.get("constraints39CoverageRate")
        out["allCovNum"] = ev.get("constraints39Covered")
        out["allCovDen"] = ev.get("totalGoldConstraints")
        out["positivePassRate"] = ev.get("positivePassRate")
        out["positivePassNum"] = ev.get("positivePassed")
        out["positivePassDen"] = ev.get("positiveTotal")
        out["fabricationRate"] = ev.get("fabricationRate")
        out["fabricationNum"] = ev.get("fabricatedCriteriaCount")
        out["fabricationDen"] = ev.get("totalEvaluatedCriteriaCount")
    return out


def cmd_compile_stability(args: argparse.Namespace) -> None:
    """Exp 2B: Complete 4 domains to n=3 independent deepseek-v4-pro compiles under frozen Phase 2.1 compiler."""
    api_key, src = get_api_key(args.provider)
    client = LLMClient(args.provider, args.model, api_key, use_cache=False)
    out_root = RESULTS_ROOT / args.out_name
    out_root.mkdir(parents=True, exist_ok=True)
    print(f"[compile-stability] provider={args.provider} model={args.model} out={out_root} key={src}")

    domain_specs = {
        "retail": {
            "existing_runs": [],
            "new_run_indices": [1, 2, 3],
            "doc_text": (RETAIL_BENCH_DIR / "document.md").read_text(encoding="utf-8"),
            "sigs": json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8")),
            "api_name": "tau-retail",
            "display_name": "Tau2-Bench Retail Ontology (Phase 2.1 dsv4pro)",
            "format_retries": 3,
            "eval_kwargs": {
                "gold_ont_path": RETAIL_BENCH_DIR / "ontology_tool_schema.json",
                "cases_path": RETAIL_BENCH_DIR / "cases_tool_schema.json",
                "gold_constraints_path": RETAIL_BENCH_DIR / "policy_constraints_gold.json",
                "tool_sigs_path": RETAIL_BENCH_DIR / "tool_signatures.json",
            },
        },
        "airline": {
            "existing_runs": [RESULTS_ROOT / "phase08b-airline-dsv4pro-n1/verb_first"],
            "new_run_indices": [2, 3],
            "doc_text": (AIRLINE_BENCH_DIR / "document.md").read_text(encoding="utf-8"),
            "sigs": json.loads((AIRLINE_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8")),
            "api_name": "tau-airline",
            "display_name": "Tau2-Bench Airline Ontology (Phase 2.1 dsv4pro)",
            "format_retries": 3,
            "eval_kwargs": {
                "gold_ont_path": AIRLINE_BENCH_DIR / "ontology_tool_schema.json",
                "cases_path": AIRLINE_BENCH_DIR / "cases_tool_schema.json",
                "gold_constraints_path": AIRLINE_BENCH_DIR / "policy_constraints_gold.json",
                "tool_sigs_path": AIRLINE_BENCH_DIR / "tool_signatures.json",
            },
        },
        "patient_intake": {
            "existing_runs": [RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first"],
            "new_run_indices": [2, 3],
            "doc_text": load_sopbench_domain("patient_intake")["sopText"],
            "sigs": json.loads(MEDICAL_SIGS_PATH.read_text(encoding="utf-8")),
            "api_name": "sopbench-patient-intake",
            "display_name": "SOP-Bench Healthcare Patient Intake Ontology (Phase 2.1)",
            "format_retries": 2,
            "eval_kwargs": {},
        },
        "customer_service": {
            "existing_runs": [RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/verb_first"],
            "new_run_indices": [2, 3],
            "doc_text": load_sopbench_domain("customer_service")["sopText"],
            "sigs": json.loads(TELECOM_SIGS_PATH.read_text(encoding="utf-8")),
            "api_name": "sopbench-customer-service",
            "display_name": "SOP-Bench Telecom Customer Service Ontology (Phase 2.1)",
            "format_retries": 2,
            "eval_kwargs": {},
        },
    }

    selected = args.domains or ["retail", "airline", "patient_intake", "customer_service"]
    summary: dict[str, Any] = {"model": args.model, "provider": args.provider, "domains": {}}

    for dom in selected:
        spec = domain_specs[dom]
        run_dirs: list[Path] = list(spec["existing_runs"])
        for r_idx in spec["new_run_indices"]:
            rdir = out_root / dom / f"run_{r_idx}" / "verb_first"
            if (rdir / "result.json").exists() and not args.force:
                print(f"  -> {dom} run_{r_idx} already exists, reusing")
            else:
                print(f"  -> compiling {dom} run_{r_idx}/3 ...")
                t0 = time.monotonic()
                try:
                    run_verb_build(
                        {
                            "apiName": spec["api_name"],
                            "displayName": spec["display_name"],
                            "goal": "",
                            "text": spec["doc_text"],
                        },
                        client.complete,
                        rdir,
                        max_repairs=2,
                        format_retries=spec["format_retries"],
                        mode="live",
                        api_key_to_redact=api_key,
                        tool_signatures=spec["sigs"],
                        docstring_mode="none",
                    )
                    print(f"     done in {time.monotonic()-t0:.1f}s")
                except Exception as exc:
                    print(f"     failed in {time.monotonic()-t0:.1f}s: {exc}")
            run_dirs.append(rdir)

        runs_metrics = [_extract_compile_run_metrics(dom, d, **spec["eval_kwargs"]) for d in run_dirs]
        comp_runs = [r for r in runs_metrics if r["compiled"]]
        dom_agg: dict[str, Any] = {
            "nRuns": len(runs_metrics),
            "compiledCount": len(comp_runs),
            "tokensStats": _mean_std([r["tokens"] for r in runs_metrics]),
            "callsStats": _mean_std([r["calls"] for r in runs_metrics]),
            "repairsStats": _mean_std([r["repairs"] for r in comp_runs]),
            "objectTypesStats": _mean_std([r["objectTypesCount"] for r in comp_runs]),
            "linkTypesStats": _mean_std([r["linkTypesCount"] for r in comp_runs]),
            "actionTypesStats": _mean_std([r["actionTypesCount"] for r in comp_runs]),
            "criteriaStats": _mean_std([r["submissionCriteriaCount"] for r in comp_runs]),
            "unionBloatStats": _mean_std([r["unionBloatRate"] for r in comp_runs if r.get("unionBloatRate") is not None]),
            "runs": runs_metrics,
        }
        if any(r.get("allCovRate") is not None for r in comp_runs):
            dom_agg["allCovStats"] = _mean_std([r["allCovRate"] for r in comp_runs if r.get("allCovRate") is not None])
            dom_agg["positivePassStats"] = _mean_std([r["positivePassRate"] for r in comp_runs if r.get("positivePassRate") is not None])
            dom_agg["fabricationStats"] = _mean_std([r["fabricationRate"] for r in comp_runs if r.get("fabricationRate") is not None])
        summary["domains"][dom] = dom_agg

    (out_root / "compile_stability_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[compile-stability] saved to {out_root / 'compile_stability_summary.json'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Phase 3 Stage 2 (Exp 2A + Exp 2B) runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sj = sub.add_parser("strong-judge")
    p_sj.add_argument("--provider", default="qianwen")
    p_sj.add_argument("--agent-model", default="qwen-flash")
    p_sj.add_argument("--judge-model", default="deepseek-v4-pro")
    p_sj.add_argument("--user-sim-model", default="qwen3.8-max")
    p_sj.add_argument("--out-name", default="phase3-stage2-strong-judge")
    p_sj.add_argument("--smoke", action="store_true")
    p_sj.add_argument("--workers", type=int, default=4)

    p_em = sub.add_parser("eval-model")
    p_em.add_argument("--provider", default="qianwen")
    p_em.add_argument("--model", required=True)
    p_em.add_argument("--user-sim-model", default="qwen3.8-max")
    p_em.add_argument("--out-name", default=None)
    p_em.add_argument("--smoke", action="store_true")
    p_em.add_argument("--workers", type=int, default=4)
    p_em.add_argument("--parts", nargs="*", default=None)

    p_cs = sub.add_parser("compile-stability")
    p_cs.add_argument("--provider", default="qianwen")
    p_cs.add_argument("--model", default="deepseek-v4-pro")
    p_cs.add_argument("--out-name", default="phase3-stage2-compile-stability")
    p_cs.add_argument("--domains", nargs="*", default=None)
    p_cs.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "strong-judge":
        cmd_strong_judge(args)
    elif args.cmd == "eval-model":
        cmd_eval_model(args)
    elif args.cmd == "compile-stability":
        cmd_compile_stability(args)


if __name__ == "__main__":
    main(sys.argv[1:])
