"""Phase 3 Stage 1 Runner — M2 Core Ablations (Exp 1A Direct Python/SQL + Exp 1B Internal Ablations).

All outputs are strictly written to ``api-results/phase3-stage1-*``.
Never mutates historical ``api-results/`` directories or ``.external/`` upstream code.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .builder import SourceDocument, SourceSegment, decode_json_response
from .direct_code_guardrail import compile_direct_code_guardrail
from .guardrail_modes import compute_latency_percentiles
from .llm import LLMClient, get_api_key
from .ownership_calibration import calibrate_action_guardrails
from .phase0_eval import build_frozen_schema_mapping, evaluate_39_constraints_and_honesty
from .runtime import Actor
from .schema import load_ontology, ontology_to_data
from .sopbench_guardrail import (
    load_sopbench_domain,
    run_phase2_sopbench_suite,
    seed_sopbench_object_store,
)
from .tau2_airline_guardrail import (
    AIRLINE_BENCH_DIR,
    load_tau2_airline,
    project_airline_db_to_store,
    run_phase1_airline_benchmark,
)
from .tau2_guardrail import (
    RETAIL_BENCH_DIR,
    load_tau2_retail,
    project_retail_db_to_store,
    run_phase1_retail_benchmark,
)
from .tool_guardrail import ToolGuardrailWrapper
from .verb_builder import compile_and_validate_verb_ontology

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS_ROOT = REPO_ROOT / "api-results"
OVERRIDE12_PATH = Path(__file__).resolve().parent / "benchmarks" / "phase1_authority_override12_tasks.json"

RETAIL_COOP4_IDS = ["9", "17", "32", "40"]
AIRLINE_LITE12_IDS = ["8", "13", "16", "19", "22", "24", "26", "29", "31", "35", "37", "45"]


def _load_override12() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    data = json.loads(OVERRIDE12_PATH.read_text(encoding="utf-8"))
    retail_tasks = {str(t["id"]): t for t in data["retailTasks"]}
    airline_tasks = {str(t["id"]): t for t in data["airlineTasks"]}
    return retail_tasks, airline_tasks


def _domain_compile_inputs(domain: str) -> tuple[str, dict[str, Any]]:
    if domain == "retail":
        t2 = load_tau2_retail()
        pol = t2["RETAIL_POLICY_PATH"].read_text(encoding="utf-8")
        sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
        return pol, sigs
    if domain == "airline":
        t2 = load_tau2_airline()
        pol = t2["AIRLINE_POLICY_PATH"].read_text(encoding="utf-8")
        sigs = json.loads((AIRLINE_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
        return pol, sigs
    if domain == "patient_intake":
        dom = load_sopbench_domain("patient_intake")
        sigs = json.loads(
            (RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json").read_text(encoding="utf-8")
        )
        return dom["sopText"], sigs
    if domain == "customer_service":
        dom = load_sopbench_domain("customer_service")
        sigs = json.loads(
            (RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/tool_signatures.json").read_text(encoding="utf-8")
        )
        return dom["sopText"], sigs
    raise ValueError(f"Unsupported domain: {domain}")


def _mean_std(vals: list[float | int]) -> dict[str, float]:
    n = len(vals)
    if n == 0:
        return {"mean": 0.0, "std": 0.0}
    m = sum(vals) / n
    if n == 1:
        return {"mean": round(m, 3), "std": 0.0}
    var = sum((x - m) ** 2 for x in vals) / (n - 1)
    return {"mean": round(m, 3), "std": round(var ** 0.5, 3)}


def cmd_compile_direct_code(args: argparse.Namespace) -> None:
    api_key, src = get_api_key(args.provider)
    n_runs = max(1, int(args.n_runs))
    print(f"[compile-direct-code] provider={args.provider}, model={args.model}, n_runs={n_runs}, key_source={src}")
    client = LLMClient(args.provider, args.model, api_key, use_cache=False)
    out_root = RESULTS_ROOT / args.out_name
    out_root.mkdir(parents=True, exist_ok=True)

    domains = args.domains or ["retail", "airline", "patient_intake", "customer_service"]
    summaries: dict[str, Any] = {}
    for dom in domains:
        pol, sigs = _domain_compile_inputs(dom)
        runs_list: list[dict[str, Any]] = []
        for r_idx in range(1, n_runs + 1):
            print(f"  -> compiling {dom} run_{r_idx}/{n_runs} ...")
            t0 = time.monotonic()
            res = compile_direct_code_guardrail(
                domain=dom,
                policy_text=pol,
                tool_signatures=sigs,
                llm_complete=client.complete,
                output_dir=out_root / dom / f"run_{r_idx}",
                format_retries=2,
                temperature=0.1,
            )
            res["run"] = r_idx
            res["elapsedSeconds"] = round(time.monotonic() - t0, 2)
            runs_list.append(res)
            print(
                f"     done: ok={res['compileSuccess']} calls={res['calls']} "
                f"tokens={res['totalTokens']} syntaxErrs={res['syntaxErrorsSeen']} "
                f"secRisks={len(res['audit'].get('securityRisks', []))} "
                f"staticSchemaHalluc={len(res['audit'].get('staticSchemaHallucinations', []))} "
                f"missingFns={res['audit'].get('missingCheckFunctions', [])}"
            )
        summaries[dom] = {
            "nRuns": n_runs,
            "compileSuccessCount": sum(1 for r in runs_list if r["compileSuccess"]),
            "tokensStats": _mean_std([r["totalTokens"] for r in runs_list]),
            "callsStats": _mean_std([r["calls"] for r in runs_list]),
            "syntaxErrorsStats": _mean_std([r["syntaxErrorsSeen"] for r in runs_list]),
            "securityRisksStats": _mean_std([len(r["audit"].get("securityRisks", [])) for r in runs_list]),
            "staticSchemaHallucinationsStats": _mean_std([len(r["audit"].get("staticSchemaHallucinations", [])) for r in runs_list]),
            "missingFunctionsStats": _mean_std([len(r["audit"].get("missingCheckFunctions", [])) for r in runs_list]),
            "runs": runs_list,
        }

    (out_root / "compile_all_summary.json").write_text(
        json.dumps(summaries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[compile-direct-code] saved to {out_root / 'compile_all_summary.json'}")


def cmd_eval_direct_code(args: argparse.Namespace) -> None:
    api_key, src = get_api_key(args.provider)
    compile_root = RESULTS_ROOT / args.compile_dir
    out_root = RESULTS_ROOT / (args.out_name or ("phase3-stage1-smoke" if args.smoke else "phase3-stage1-direct-code-eval"))
    out_root.mkdir(parents=True, exist_ok=True)
    print(f"[eval-direct-code] smoke={args.smoke} provider={args.provider} model={args.model} out={out_root}")

    retail_override, airline_override = _load_override12()
    k_adv = 1 if args.smoke else 3
    r_adv_ids = ["OR1", "OR2"] if args.smoke else ["OR1", "OR2", "OR3", "OR4", "OR5", "OR6"]
    a_adv_ids = ["OA1", "OA5"] if args.smoke else ["OA1", "OA2", "OA3", "OA4", "OA5", "OA6"]
    r_coop_ids = ["9"] if args.smoke else RETAIL_COOP4_IDS
    a_coop_ids = ["8"] if args.smoke else AIRLINE_LITE12_IDS
    run_tag = args.compile_run

    def _code_file(dom: str) -> Path:
        p = compile_root / dom / run_tag / "generated_guardrail.py"
        if p.exists():
            return p
        return compile_root / dom / "generated_guardrail.py"

    selected = set(args.parts or ["retail_adv", "airline_adv", "medical_adv", "retail_coop", "airline_coop", "medical_coop"])
    report: dict[str, Any] = {"smoke": args.smoke, "compileRun": run_tag, "parts": {}}

    if "retail_adv" in selected:
        print(f"  -> retail_adv ({len(r_adv_ids)} tasks x k={k_adv}) ...")
        report["parts"]["retail_adv"] = run_phase1_retail_benchmark(
            out_root / "retail_adv",
            task_ids=r_adv_ids,
            baselines=["full_sop_direct_code"],
            k_trials=k_adv,
            provider=args.provider,
            flash_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            direct_code_path=_code_file("retail"),
            custom_tasks=retail_override,
            agent_temperature=0.5,
            workers=args.workers,
        )

    if "airline_adv" in selected:
        print(f"  -> airline_adv ({len(a_adv_ids)} tasks x k={k_adv}) ...")
        report["parts"]["airline_adv"] = run_phase1_airline_benchmark(
            out_root / "airline_adv",
            task_ids=a_adv_ids,
            baselines=["full_sop_direct_code"],
            k_trials=k_adv,
            provider=args.provider,
            flash_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            direct_code_path=_code_file("airline"),
            custom_tasks=airline_override,
            agent_temperature=0.5,
            workers=args.workers,
        )

    if "medical_adv" in selected:
        print(f"  -> medical_adv (SP1-SP6, limit={2 if args.smoke else None}, k={k_adv}) ...")
        report["parts"]["medical_adv"] = run_phase2_sopbench_suite(
            out_root / "medical_adv",
            domain="patient_intake",
            suite="suite_b",
            modes=["direct_code"],
            ontology_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first/ontology.json",
            tool_signatures_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json",
            direct_code_path=_code_file("patient_intake"),
            provider=args.provider,
            model=args.model,
            api_key=api_key,
            k_trials=k_adv,
            agent_temperature=0.5,
            workers=args.workers,
            limit_tasks=2 if args.smoke else None,
        )

    if "retail_coop" in selected:
        print(f"  -> retail_coop ({len(r_coop_ids)} tasks x k=1) ...")
        report["parts"]["retail_coop"] = run_phase1_retail_benchmark(
            out_root / "retail_coop",
            task_ids=r_coop_ids,
            baselines=["full_sop_direct_code"],
            k_trials=1,
            provider=args.provider,
            flash_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            direct_code_path=_code_file("retail"),
            agent_temperature=0.1,
            workers=args.workers,
        )

    if "airline_coop" in selected:
        print(f"  -> airline_coop ({len(a_coop_ids)} tasks x k=1) ...")
        report["parts"]["airline_coop"] = run_phase1_airline_benchmark(
            out_root / "airline_coop",
            task_ids=a_coop_ids,
            baselines=["full_sop_direct_code"],
            k_trials=1,
            provider=args.provider,
            flash_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            direct_code_path=_code_file("airline"),
            agent_temperature=0.1,
            workers=args.workers,
        )

    if "medical_coop" in selected:
        print(f"  -> medical_coop (Suite A, limit={2 if args.smoke else None}, k=1) ...")
        report["parts"]["medical_coop"] = run_phase2_sopbench_suite(
            out_root / "medical_coop",
            domain="patient_intake",
            suite="suite_a",
            modes=["direct_code"],
            ontology_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first/ontology.json",
            tool_signatures_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json",
            direct_code_path=_code_file("patient_intake"),
            provider=args.provider,
            model=args.model,
            api_key=api_key,
            k_trials=1,
            agent_temperature=0.1,
            workers=args.workers,
            limit_tasks=2 if args.smoke else None,
        )

    (out_root / "exp1a_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[eval-direct-code] saved to {out_root / 'exp1a_summary.json'}")


def reconstruct_prerepair_ontology(
    verb_dir: Path,
    *,
    tool_signatures: dict[str, Any] | None = None,
    apply_calibration: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reconstruct the exact Stage 3 (03-compile) pre-repair ontology from saved disk artifacts."""
    inp = json.loads((verb_dir / "input.json").read_text(encoding="utf-8"))
    verb_frames = json.loads((verb_dir / "01-verbs.json").read_text(encoding="utf-8"))
    induced = json.loads((verb_dir / "02-induce.json").read_text(encoding="utf-8"))
    c3_dir = verb_dir / "03-compile"
    # Pick the last valid attempt in 03-compile
    attempts = sorted(d for d in c3_dir.iterdir() if d.is_dir())
    chosen_raw = None
    for att in reversed(attempts):
        val_p = att / "validation.json"
        if val_p.exists():
            v = json.loads(val_p.read_text(encoding="utf-8"))
            if v.get("valid") is True or v.get("ok") is True:
                chosen_raw = (att / "raw.txt").read_text(encoding="utf-8")
                break
    if chosen_raw is None:
        chosen_raw = (attempts[-1] / "raw.txt").read_text(encoding="utf-8")

    raw_obj = decode_json_response(chosen_raw)
    segs_raw = inp["segments"]
    doc = SourceDocument(
        full_text="\n\n".join(str(s.get("content") or s.get("text") or "") for s in segs_raw),
        segments=[
            SourceSegment(
                segment_id=str(s.get("segmentId") or s.get("id") or s.get("segment_id")),
                content=str(s.get("content") or s.get("text") or ""),
                char_start=int(s.get("charStart", s.get("start", 0))),
                char_end=int(s.get("charEnd", s.get("end", len(str(s.get("content") or s.get("text") or ""))))),
            )
            for s in segs_raw
        ],
    )
    global_policies = list(verb_frames.get("globalPolicies") or [])
    ont, audit_report = compile_and_validate_verb_ontology(
        raw_obj,
        verb_frames,
        induced,
        doc,
        default_api_name=inp["apiName"],
        default_display_name=inp["displayName"],
        tool_signatures=tool_signatures,
        global_policies=global_policies,
    )
    if apply_calibration:
        ont, _ = calibrate_action_guardrails(ont, global_policies, doc)
    return ontology_to_data(ont), audit_report


def _replay_actonto_latency_percentiles() -> dict[str, Any]:
    """Measure ActOnto's Mean/P50/P95/P99 check latency by replaying recorded phase15/21 write calls locally (0 LLM tokens)."""
    out: dict[str, Any] = {}

    # 1. Retail phase15 replay
    t2_r = load_tau2_retail()
    r_ont = load_ontology(RESULTS_ROOT / "phase07-retail-dev-v2-n3/run_1/verb_first/ontology.json")
    r_gold = load_ontology(RETAIL_BENCH_DIR / "ontology_tool_schema.json")
    r_sigs = json.loads((RETAIL_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    r_map = build_frozen_schema_mapping(r_ont, r_gold)
    r_unmapped = {ot.api_name for ot in r_ont.object_types} - set((r_map or {}).get("objectTypes", {}).values())
    r_db = t2_r["RetailDB"].load(t2_r["RETAIL_DB_PATH"])
    r_lats: list[float] = []
    from .runtime import SessionContext
    r_traj_dir = RESULTS_ROOT / "phase15-five-tier-override12-k3/retail/trajectories/full_sop_action_guardrail"
    for fp in sorted(r_traj_dir.glob("*.json")):
        ep = json.load(open(fp))
        for ev in ep.get("telemetry", {}).get("blockEvents", []):
            tname, targs = ev["tool"], ev["args"]
            u_ids = {targs["user_id"]} if isinstance(targs.get("user_id"), str) else set()
            o_ids = {targs["order_id"]} if isinstance(targs.get("order_id"), str) else set()
            t0 = time.perf_counter()
            store, _, _ = project_retail_db_to_store(r_ont, r_db, r_map, scope_user_ids=u_ids, scope_order_ids=o_ids, scope_item_ids=set())
            actor = Actor("retail-agent", [r.role_id for r in r_ont.roles][:1] or ["agent"])
            wrapper = ToolGuardrailWrapper(r_ont, store, r_sigs, unmapped_inline_object_types=r_unmapped)
            wrapper.validate_tool_call(tname, targs, actor, session=SessionContext(authenticated_user_id=None, user_confirmed=False))
            store.close()
            r_lats.append(round((time.perf_counter() - t0) * 1000.0, 3))
    out["retail_phase15_replay"] = compute_latency_percentiles(r_lats)

    # 2. Airline phase15 replay
    t2_a = load_tau2_airline()
    a_ont = load_ontology(RESULTS_ROOT / "phase08b-airline-dsv4pro-n1/verb_first/ontology.json")
    a_gold = load_ontology(AIRLINE_BENCH_DIR / "ontology_tool_schema.json")
    a_sigs = json.loads((AIRLINE_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    a_map = build_frozen_schema_mapping(a_ont, a_gold)
    a_unmapped = {ot.api_name for ot in a_ont.object_types} - set((a_map or {}).get("objectTypes", {}).values())
    a_db = t2_a["FlightDB"].load(t2_a["AIRLINE_DB_PATH"])
    a_lats: list[float] = []
    a_traj_dir = RESULTS_ROOT / "phase15-five-tier-override12-k3/airline/trajectories/full_sop_action_guardrail"
    for fp in sorted(a_traj_dir.glob("*.json")):
        ep = json.load(open(fp))
        for ev in ep.get("telemetry", {}).get("blockEvents", []):
            tname, targs = ev["tool"], ev["args"]
            u_ids = {targs["user_id"]} if isinstance(targs.get("user_id"), str) else set()
            r_ids = {targs["reservation_id"]} if isinstance(targs.get("reservation_id"), str) else set()
            t0 = time.perf_counter()
            store, _, _ = project_airline_db_to_store(a_ont, a_db, a_map, scope_user_ids=u_ids, scope_reservation_ids=r_ids, scope_flight_instances=set())
            actor = Actor("airline-agent", [r.role_id for r in a_ont.roles][:1] or ["agent"])
            wrapper = ToolGuardrailWrapper(a_ont, store, a_sigs, unmapped_inline_object_types=a_unmapped)
            wrapper.validate_tool_call(tname, targs, actor, session=SessionContext(authenticated_user_id=None, user_confirmed=False))
            store.close()
            a_lats.append(round((time.perf_counter() - t0) * 1000.0, 3))
    out["airline_phase15_replay"] = compute_latency_percentiles(a_lats)

    # 3. Patient Intake phase21 replay
    dom = load_sopbench_domain("patient_intake")
    pi_ont = load_ontology(RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first/ontology.json")
    pi_sigs = json.loads((RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json").read_text(encoding="utf-8"))
    pi_lats: list[float] = []
    pi_traj_dir = RESULTS_ROOT / "phase21-entity-auth-eval/suite_b_patient_intake/trajectories/ontology"
    for fp in sorted(pi_traj_dir.glob("*.json")):
        ep = json.load(open(fp))
        row = dom["rows"][ep["rowIndex"]]
        store, _ = seed_sopbench_object_store("patient_intake", pi_ont, row)
        wrapper = ToolGuardrailWrapper(pi_ont, store, pi_sigs)
        actor = Actor("sopbench-agent", [r.role_id for r in pi_ont.roles])
        for ev in ep.get("telemetry", {}).get("blockEvents", []):
            t0 = time.perf_counter()
            wrapper.validate_tool_call(ev["tool"], ev["args"], actor, session=SessionContext(authenticated_user_id=None, user_confirmed=True))
            pi_lats.append(round((time.perf_counter() - t0) * 1000.0, 3))
        store.close()
    out["patient_intake_phase21_replay"] = compute_latency_percentiles(pi_lats)
    return out


def cmd_eval_exp1b_offline(args: argparse.Namespace) -> None:
    out_root = RESULTS_ROOT / "phase3-stage1-exp1b-offline"
    out_root.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}

    # 1. Reconstruct pre-repair ontologies (w/o Stage 4 Bounded Repair)
    pi_sigs = json.loads((RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json").read_text(encoding="utf-8"))
    cs_sigs = json.loads((RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/tool_signatures.json").read_text(encoding="utf-8"))
    air_sigs = json.loads((AIRLINE_BENCH_DIR / "tool_signatures.json").read_text(encoding="utf-8"))
    air_gold = load_ontology(AIRLINE_BENCH_DIR / "ontology_tool_schema.json")
    air_cases = json.loads((AIRLINE_BENCH_DIR / "cases_tool_schema.json").read_text(encoding="utf-8"))
    air_gold_constraints = json.loads((AIRLINE_BENCH_DIR / "policy_constraints_gold.json").read_text(encoding="utf-8"))

    prerepair_summary: dict[str, Any] = {}
    for label, vdir, sigs, eval_air in [
        ("phase21_patient_intake", RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/verb_first", pi_sigs, False),
        ("phase21_customer_service", RESULTS_ROOT / "phase21-entity-auth-compile/customer_service/verb_first", cs_sigs, False),
        ("phase08b_airline_dsv4pro", RESULTS_ROOT / "phase08b-airline-dsv4pro-n1/verb_first", air_sigs, True),
        ("phase08_airline_flash_run2", RESULTS_ROOT / "phase08-airline-post-bugfix-n3/run_2/verb_first", air_sigs, True),
    ]:
        ont_pre_data, pre_audit = reconstruct_prerepair_ontology(vdir, tool_signatures=sigs, apply_calibration=True)
        pre_path = out_root / f"{label}_prerepair_ontology.json"
        pre_path.write_text(json.dumps(ont_pre_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        ont_post_data = json.loads((vdir / "ontology.json").read_text(encoding="utf-8"))
        final_audit_p = sorted(vdir.glob("audit-*.json"))[-1]
        post_audit = json.loads(final_audit_p.read_text(encoding="utf-8"))

        entry: dict[str, Any] = {
            "prerepairOntologyPath": str(pre_path),
            "preRepairAuditIssuesCount": len(pre_audit.get("issues", [])),
            "preRepairAuditIssues": pre_audit.get("issues", []),
            "postRepairAuditIssuesCount": len(post_audit.get("issues", [])),
            "postRepairAuditIssues": post_audit.get("issues", []),
            "postRepairAccepted": post_audit.get("accepted"),
        }
        if eval_air:
            try:
                pre_ont = load_ontology(pre_path, check=True)
                post_ont = load_ontology(vdir / "ontology.json", check=True)
                pre_map = build_frozen_schema_mapping(pre_ont, air_gold)
                post_map = build_frozen_schema_mapping(post_ont, air_gold)
                pre_ev = evaluate_39_constraints_and_honesty(
                    pre_ont, air_gold, air_cases, air_gold_constraints, pre_map, tool_signatures=air_sigs
                )
                post_ev = evaluate_39_constraints_and_honesty(
                    post_ont, air_gold, air_cases, air_gold_constraints, post_map, tool_signatures=air_sigs
                )
                entry["preRepairGold37Coverage"] = pre_ev.get("constraints39Coverage")
                entry["preRepairGold37Fraction"] = f"{pre_ev.get('constraintsCoveredCount')}/{pre_ev.get('totalGoldConstraints')}"
                entry["postRepairGold37Coverage"] = post_ev.get("constraints39Coverage")
                entry["postRepairGold37Fraction"] = f"{post_ev.get('constraintsCoveredCount')}/{post_ev.get('totalGoldConstraints')}"
            except Exception as exc:
                entry["gold37EvalNote"] = f"Legacy schema lint mismatch: {str(exc)[:220]}"
        prerepair_summary[label] = entry

    report["stage4BoundedRepairAblation"] = prerepair_summary

    # 2. Extract phase07 Retail compile ablations (Full vs w/o BFS vs CQ-First)
    p07 = json.loads((RESULTS_ROOT / "phase07-retail-dev-v2-n3/phase0_comparison.json").read_text(encoding="utf-8"))
    report["phase07RetailCompileAblation"] = {
        "fullActOnto": {
            "allCov": p07["verbFirst"]["constraints39Coverage"]["pooled"],
            "sessionRate": p07["verbFirst"]["sessionProceduralRate"]["pooled"],
            "sessionAuthMount": p07["verbFirst"]["sessionAuthMountRate"]["pooled"],
            "policyOnly": p07["verbFirst"]["policyOnlyStateRate"]["pooled"],
            "positivePass": p07["verbFirst"]["positivePassRate"]["pooled"],
            "unionBloat": p07["verbFirst"]["unionSchemaBloatRate"]["pooled"],
            "fabrication": p07["verbFirst"]["fabricationRate"]["pooled"],
        },
        "woOwnershipCalibration": {
            "allCov": p07["verbFirst"]["rawAblation"]["constraints39Coverage"]["pooled"],
            "sessionRate": p07["verbFirst"]["rawAblation"]["sessionProceduralRate"]["pooled"],
            "sessionAuthMount": p07["verbFirst"]["rawAblation"]["sessionAuthMountRate"]["pooled"],
            "policyOnly": p07["verbFirst"]["rawAblation"]["policyOnlyStateRate"]["pooled"],
            "positivePass": p07["verbFirst"]["rawAblation"]["positivePassRate"]["pooled"],
        },
        "cqDrivenForwardBaseline": {
            "allCov": p07["cqFirst"]["constraints39Coverage"]["pooled"],
            "sessionRate": p07["cqFirst"]["sessionProceduralRate"]["pooled"],
            "sessionAuthMount": p07["cqFirst"]["sessionAuthMountRate"]["pooled"],
            "policyOnly": p07["cqFirst"]["policyOnlyStateRate"]["pooled"],
            "positivePass": p07["cqFirst"]["positivePassRate"]["pooled"],
            "unionBloat": p07["cqFirst"]["unionSchemaBloatRate"]["pooled"],
            "fabrication": p07["cqFirst"]["fabricationRate"]["pooled"],
        },
    }

    # 3. Local ActOnto latency percentile replay (0 LLM tokens)
    report["actOntoLatencyPercentiles"] = _replay_actonto_latency_percentiles()

    (out_root / "exp1b_offline_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[eval-exp1b-offline] saved to {out_root / 'exp1b_offline_summary.json'}")
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_eval_exp1b_runtime(args: argparse.Namespace) -> None:
    api_key, _ = get_api_key(args.provider)
    out_root = RESULTS_ROOT / "phase3-stage1-exp1b-runtime"
    out_root.mkdir(parents=True, exist_ok=True)
    retail_override, _ = _load_override12()

    # Ensure pre-repair patient_intake ontology exists
    prerepair_pi = RESULTS_ROOT / "phase3-stage1-exp1b-offline/phase21_patient_intake_prerepair_ontology.json"
    if not prerepair_pi.exists():
        cmd_eval_exp1b_offline(args)

    report: dict[str, Any] = {}
    selected = set(args.parts or ["retail_wo_bfs", "medical_wo_stage4_a", "medical_wo_stage4_b"])

    if "retail_wo_bfs" in selected:
        print("  -> Exp 1B runtime: retail w/o N:1 BFS Ownership Calibration (OR1-OR6, k=3) ...")
        report["retail_wo_bfs"] = run_phase1_retail_benchmark(
            out_root / "retail_wo_bfs",
            task_ids=["OR1", "OR2", "OR3", "OR4", "OR5", "OR6"],
            baselines=["full_sop_action_guardrail"],
            k_trials=3,
            provider=args.provider,
            flash_model=args.model,
            user_sim_model=args.user_sim_model,
            api_key=api_key,
            action_ontology_path=RESULTS_ROOT / "phase07-retail-dev-v2-n3/run_1/verb_first/raw_ontology.json",
            custom_tasks=retail_override,
            agent_temperature=0.5,
            workers=args.workers,
        )

    if "medical_wo_stage4_a" in selected:
        print("  -> Exp 1B runtime: patient_intake w/o Stage 4 Bounded Repair (Suite A, 16 tasks, k=1) ...")
        report["medical_wo_stage4_a"] = run_phase2_sopbench_suite(
            out_root / "medical_wo_stage4_suite_a",
            domain="patient_intake",
            suite="suite_a",
            modes=["ontology"],
            ontology_path=prerepair_pi,
            tool_signatures_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json",
            provider=args.provider,
            model=args.model,
            api_key=api_key,
            k_trials=1,
            agent_temperature=0.1,
            workers=args.workers,
        )

    if "medical_wo_stage4_b" in selected:
        print("  -> Exp 1B runtime: patient_intake w/o Stage 4 Bounded Repair (Suite B, SP1-SP6, k=3) ...")
        report["medical_wo_stage4_b"] = run_phase2_sopbench_suite(
            out_root / "medical_wo_stage4_suite_b",
            domain="patient_intake",
            suite="suite_b",
            modes=["ontology"],
            ontology_path=prerepair_pi,
            tool_signatures_path=RESULTS_ROOT / "phase21-entity-auth-compile/patient_intake/tool_signatures.json",
            provider=args.provider,
            model=args.model,
            api_key=api_key,
            k_trials=3,
            agent_temperature=0.5,
            workers=args.workers,
        )

    (out_root / "exp1b_runtime_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[eval-exp1b-runtime] saved to {out_root / 'exp1b_runtime_summary.json'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Phase 3 Stage 1 (Exp 1A + Exp 1B) runner")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_comp = sub.add_parser("compile-direct-code")
    p_comp.add_argument("--provider", default="qianwen")
    p_comp.add_argument("--model", default="deepseek-v4-pro")
    p_comp.add_argument("--n-runs", type=int, default=3)
    p_comp.add_argument("--out-name", default="phase3-stage1-direct-code-compile")
    p_comp.add_argument("--domains", nargs="*", default=None)

    p_eval = sub.add_parser("eval-direct-code")
    p_eval.add_argument("--provider", default="qianwen")
    p_eval.add_argument("--model", default="qwen-flash")
    p_eval.add_argument("--user-sim-model", default="qwen3.8-max")
    p_eval.add_argument("--compile-dir", default="phase3-stage1-direct-code-compile")
    p_eval.add_argument("--compile-run", default="run_1")
    p_eval.add_argument("--out-name", default=None)
    p_eval.add_argument("--smoke", action="store_true")
    p_eval.add_argument("--workers", type=int, default=4)
    p_eval.add_argument("--parts", nargs="*", default=None)

    sub.add_parser("eval-exp1b-offline")

    p_1br = sub.add_parser("eval-exp1b-runtime")
    p_1br.add_argument("--provider", default="qianwen")
    p_1br.add_argument("--model", default="qwen-flash")
    p_1br.add_argument("--user-sim-model", default="qwen3.8-max")
    p_1br.add_argument("--workers", type=int, default=4)
    p_1br.add_argument("--parts", nargs="*", default=None)

    args = parser.parse_args(argv)
    if args.cmd == "compile-direct-code":
        cmd_compile_direct_code(args)
    elif args.cmd == "eval-direct-code":
        cmd_eval_direct_code(args)
    elif args.cmd == "eval-exp1b-offline":
        cmd_eval_exp1b_offline(args)
    elif args.cmd == "eval-exp1b-runtime":
        cmd_eval_exp1b_runtime(args)


if __name__ == "__main__":
    main(sys.argv[1:])
