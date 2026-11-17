"""CLI entrypoint for ontology_agent (validate, build, run-cases, eval)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import OntologyAgent
from .config import get_api_key, get_paths, read_prefs
from .eval import evaluate_against_gold
from .executor import ActionExecutor
from .io import load_ontology
from .llm import LLMClient
from .mcp_server import OntologyToolkit, run_stdio_server
from .offline import FakeLLM
from .pipeline import run_build
from .sources import split_segments
from .storage import Actor, ObjectStore
from .validate import OntologyValidationError


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        ont = load_ontology(Path(args.ontology))
    except OntologyValidationError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(
        f"OK: {ont.api_name} ({len(ont.object_types)} ObjectTypes, "
        f"{len(ont.link_types)} LinkTypes, {len(ont.action_types)} ActionTypes)"
    )
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    text = Path(args.input).read_text(encoding="utf-8")
    tables = {}
    if args.tables:
        tables = json.loads(Path(args.tables).read_text(encoding="utf-8"))

    case = {
        "apiName": args.api_name,
        "displayName": args.display_name,
        "goal": args.goal,
        "text": text,
        "tables": tables,
    }
    api_key_to_redact: str | None = None
    if args.offline:
        client = FakeLLM(Path(args.offline))
        mode = "offline"
    else:
        paths = get_paths()
        pref_prov, pref_model = read_prefs()
        provider = args.provider or pref_prov
        model = args.model or pref_model
        key = args.api_key
        if not key:
            key, _ = get_api_key(provider)
        api_key_to_redact = key
        client = LLMClient(
            provider, model, key, cache_dir=paths.cache, use_cache=not args.no_cache
        )
        mode = "live"

    res = run_build(
        case,
        client.complete,
        Path(args.output),
        max_repairs=args.max_repairs,
        format_retries=args.format_retries,
        mode=mode,
        on_stage=lambda s, m: print(f"[{s}] {m}"),
        api_key_to_redact=api_key_to_redact,
    )
    print(json.dumps({
        "status": res["status"],
        "semanticCorrectness": res["semanticCorrectness"],
        "calls": res["calls"],
        "repairs": res["repairs"],
        "outputDir": str(Path(args.output).resolve()),
    }, ensure_ascii=False, indent=2))
    return 0 if res["status"] == "structurally_aligned" else 2


def _cmd_run_cases(args: argparse.Namespace) -> int:
    ont = load_ontology(Path(args.ontology))
    cases_data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    passed = 0
    failed = 0
    for case in cases_data.get("actionCases", []):
        store = ObjectStore(ont)
        store.load_seed(cases_data.get("seed", {}))
        executor = ActionExecutor(store)
        res = executor.apply_action(
            case["action"],
            case["parameters"],
            Actor(case["actor"]["id"], case["actor"]["roles"]),
        )
        ok = res.allowed is bool(case["expectAllowed"])
        if ok and not case["expectAllowed"] and "expectFailedCriterion" in case:
            ok = case["expectFailedCriterion"] in [f.criterion_id for f in res.failed_criteria]
        if ok:
            passed += 1
        else:
            failed += 1
            print(f"FAIL {case['caseId']}: expected={case['expectAllowed']} actual={res.allowed} errors={res.errors}")
        store.close()
    print(f"Cases: {passed} passed, {failed} failed (total {passed + failed})")
    return 0 if failed == 0 else 1


def _cmd_eval(args: argparse.Namespace) -> int:
    pred = load_ontology(Path(args.predicted))
    gold = load_ontology(Path(args.gold))
    cases_data = json.loads(Path(args.cases).read_text(encoding="utf-8")) if args.cases else None
    doc = split_segments(Path(args.doc).read_text(encoding="utf-8")) if args.doc else None
    report = evaluate_against_gold(pred, gold, cases_data=cases_data, doc=doc)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    roles = [r.strip() for r in args.roles.split(",") if r.strip()]
    run_stdio_server(
        Path(args.ontology),
        db_path=args.db,
        seed_path=Path(args.seed) if args.seed else None,
        actor_id=args.actor_id,
        roles=roles,
    )
    return 0


def _cmd_agent(args: argparse.Namespace) -> int:
    ont = load_ontology(Path(args.ontology))
    store = ObjectStore(ont, args.db)
    if args.seed:
        data = json.loads(Path(args.seed).read_text(encoding="utf-8"))
        store.load_seed(data.get("seed", data))
    executor = ActionExecutor(store)
    roles = [r.strip() for r in args.roles.split(",") if r.strip()]
    actor = Actor(args.actor_id, roles)
    toolkit = OntologyToolkit(store, executor, actor)

    pref_prov, pref_model = read_prefs()
    provider = args.provider or pref_prov
    model = args.model or pref_model
    key = args.api_key
    if not key:
        key, _ = get_api_key(provider)
    client = LLMClient(provider, model, key, use_cache=False)
    agent = OntologyAgent(toolkit, client.complete_messages, max_steps=args.max_steps)
    res = agent.run(args.goal)
    print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    store.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ontology-agent", description="Palantir-style three-layer OntologyAgent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="校验 ontology.json")
    p_val.add_argument("ontology")
    p_val.set_defaults(func=_cmd_validate)

    p_bld = sub.add_parser("build", help="从业务文档构建三层本体")
    p_bld.add_argument("--input", required=True)
    p_bld.add_argument("--output", required=True)
    p_bld.add_argument("--offline", help="离线夹具目录")
    p_bld.add_argument("--api-name", default="generated-ontology")
    p_bld.add_argument("--display-name", default="自动构建本体")
    p_bld.add_argument("--goal", default="")
    p_bld.add_argument("--tables", help="可选表结构 JSON 文件")
    p_bld.add_argument("--provider")
    p_bld.add_argument("--model")
    p_bld.add_argument("--api-key")
    p_bld.add_argument("--no-cache", action="store_true")
    p_bld.add_argument("--max-repairs", type=int, default=2)
    p_bld.add_argument("--format-retries", type=int, default=1)
    p_bld.set_defaults(func=_cmd_build)

    p_cases = sub.add_parser("run-cases", help="针对本体与种子数据回放 Action 测试集")
    p_cases.add_argument("--ontology", required=True)
    p_cases.add_argument("--cases", required=True)
    p_cases.set_defaults(func=_cmd_run_cases)

    p_eval = sub.add_parser("eval", help="对照金标本体评测预测本体")
    p_eval.add_argument("--predicted", required=True)
    p_eval.add_argument("--gold", required=True)
    p_eval.add_argument("--cases")
    p_eval.add_argument("--doc")
    p_eval.add_argument("--output")
    p_eval.set_defaults(func=_cmd_eval)

    p_mcp = sub.add_parser("mcp", help="启动 stdio MCP Server 暴露本体工具")
    p_mcp.add_argument("--ontology", required=True)
    p_mcp.add_argument("--seed", help="可选种子数据 JSON")
    p_mcp.add_argument("--db", default=":memory:")
    p_mcp.add_argument("--actor-id", default="agent")
    p_mcp.add_argument("--roles", default="")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_agent = sub.add_parser("agent", help="运行闭环 OntologyAgent 完成业务目标")
    p_agent.add_argument("--ontology", required=True)
    p_agent.add_argument("--goal", required=True)
    p_agent.add_argument("--seed")
    p_agent.add_argument("--db", default=":memory:")
    p_agent.add_argument("--actor-id", default="agent")
    p_agent.add_argument("--roles", default="")
    p_agent.add_argument("--provider")
    p_agent.add_argument("--model")
    p_agent.add_argument("--api-key")
    p_agent.add_argument("--max-steps", type=int, default=8)
    p_agent.set_defaults(func=_cmd_agent)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
