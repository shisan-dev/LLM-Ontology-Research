"""Layer 6 — FastAPI Palantir Workbench (port 8776) & CLI Entrypoints."""
from __future__ import annotations

from .agent import OntologyAgent, OntologyToolkit, run_stdio_server
from .builder import (
    evaluate_against_gold,
    ingest_file_bytes,
    merge_ingested_inputs,
    run_build,
    split_segments,
)
from .verb_builder import (
    compare_build_paradigms,
    compute_schema_compactness,
    run_verb_build,
)
from .tau2_guardrail import (
    build_phase1_retail_task_manifest,
    run_phase1_retail_benchmark,
)
from .llm import DEFAULT_MODEL, DEFAULT_PROVIDER, FakeLLM, LLMClient, LLMError, get_api_key, get_paths, read_prefs
from .runtime import ActionExecutor, Actor, DataSourceBinding, ObjectStore, SessionContext
from .schema import OntologyValidationError, load_ontology, ontology_to_data

# === FastAPI Workbench Server ===
import hashlib
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


PACKAGE_DIR = Path(__file__).resolve().parent
BENCHMARKS_DIR = PACKAGE_DIR / "benchmarks"
STATIC_DIR = PACKAGE_DIR / "static" / "workbench"

BENCHMARK_TABLES = {
    "trade_orders": {
        "warehouses": {"columns": ["wh_code", "wh_name", "wh_area"]},
    },
    "energy_maintenance": {
        "stations": {"columns": ["station_code", "station_name", "region", "voltage", "status"]},
    },
}


@dataclass
class WorkspaceEntry:
    ws_id: str
    title: str
    mode: str
    store: ObjectStore
    executor: ActionExecutor
    segments: list[dict[str, Any]]
    cqs: list[dict[str, Any]]
    mappings: list[dict[str, Any]] = field(default_factory=list)
    audit_report: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    stage_status: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


class WorkbenchRegistry:
    def __init__(self, results_dir: Path | None = None):
        self._lock = threading.Lock()
        self.results_dir = results_dir or get_paths().results
        self.workspaces: dict[str, WorkspaceEntry] = {}
        self._load_benchmarks()

    def _load_benchmarks(self) -> None:
        for domain in ("trade_orders", "energy_maintenance"):
            bdir = BENCHMARKS_DIR / domain
            if not (bdir / "ontology.json").is_file():
                continue
            ont = load_ontology(bdir / "ontology.json")
            cases = json.loads((bdir / "cases.json").read_text(encoding="utf-8"))
            doc = split_segments((bdir / "document.md").read_text(encoding="utf-8"))
            store = ObjectStore(ont)
            store.load_seed(cases["seed"])
            executor = ActionExecutor(store)

            fdir = bdir / "fake_responses"
            mappings = []
            if (fdir / "05-map.json").is_file():
                mappings = json.loads((fdir / "05-map.json").read_text(encoding="utf-8")).get("mappings", [])

            self.workspaces[ont.api_name] = WorkspaceEntry(
                ws_id=ont.api_name,
                title=f"{ont.display_name}（基准）",
                mode="benchmark",
                store=store,
                executor=executor,
                segments=[{"id": s.segment_id, "content": s.content} for s in doc.segments],
                cqs=[q.model_dump(mode="json", by_alias=True) for q in ont.competency_questions],
                mappings=mappings,
                audit_report={"issues": [], "unresolved": [], "unsupported": []},
                metrics={"calls": 0, "tokens": 0, "repairs": 0},
                stage_status={s: "done" for s in ("cq", "plan", "generate", "map", "review")},
            )

    def get(self, ws_id: str) -> WorkspaceEntry:
        ws = self.workspaces.get(ws_id)
        if ws is None:
            raise HTTPException(404, f"工作空间 {ws_id} 不存在")
        return ws

    def list_summaries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "id": ws.ws_id,
                    "title": ws.title,
                    "mode": ws.mode,
                    "objectTypes": len(ws.store.ontology.object_types),
                    "linkTypes": len(ws.store.ontology.link_types),
                    "actionTypes": len(ws.store.ontology.action_types),
                }
                for ws in self.workspaces.values()
            ]


app = FastAPI(title="OntologyAgent Workbench")
app.mount("/static/workbench", StaticFiles(directory=str(STATIC_DIR)), name="workbench-static")
registry = WorkbenchRegistry()


class ActionCallRequest(BaseModel):
    actor_id: str = Field(alias="actorId", default="operator")
    roles: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = Field(alias="requestId", default=None)

    model_config = {"populate_by_name": True}


class ApproveProposalRequest(BaseModel):
    approver_id: str = Field(alias="approverId", default="approver")
    roles: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class AgentRequest(BaseModel):
    goal: str
    actor_id: str = Field(alias="actorId", default="operator")
    roles: list[str] = Field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    api_key: str | None = Field(alias="apiKey", default=None)
    max_steps: int = Field(alias="maxSteps", default=8, ge=1, le=16)

    model_config = {"populate_by_name": True}


class BuildRequest(BaseModel):
    api_name: str = Field(alias="apiName", default="custom-ontology")
    display_name: str = Field(alias="displayName", default="新建本体")
    goal: str = ""
    text: str
    tables: dict[str, Any] = Field(default_factory=dict)
    mode: str = "offline"  # "offline" or "live"
    benchmark_domain: str = Field(alias="benchmarkDomain", default="trade_orders")
    provider: str | None = None
    model: str | None = None
    api_key: str | None = Field(alias="apiKey", default=None)

    model_config = {"populate_by_name": True}


@app.post("/api/ingest")
async def ingest_files_endpoint(files: list[UploadFile] = File(...)):
    parsed: list[dict[str, Any]] = []
    for f in files:
        raw = await f.read()
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(400, f"文件 {f.filename} 超过 20 MB 上限")
        try:
            parsed.append(ingest_file_bytes(f.filename or "upload.txt", raw))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    return merge_ingested_inputs(parsed)


@app.get("/", include_in_schema=False)
def root_redirect():
    return RedirectResponse("/workbench", status_code=307)


@app.get("/workbench", response_class=HTMLResponse)
def workbench_page():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    def versioned(match):
        rel = match.group(1)
        f = STATIC_DIR / rel
        v = hashlib.sha256(f.read_bytes()).hexdigest()[:12] if f.is_file() else "0"
        return f"/static/workbench/{rel}?v={v}"

    html = re.sub(r"/static/workbench/([A-Za-z0-9_./-]+\.(?:js|css))", versioned, html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/api/examples/{domain}")
def get_example(domain: str):
    if domain not in ("trade_orders", "energy_maintenance"):
        raise HTTPException(404, f"未知示例领域 {domain}")
    bdir = BENCHMARKS_DIR / domain
    return {
        "domain": domain,
        "text": (bdir / "document.md").read_text(encoding="utf-8"),
        "tables": BENCHMARK_TABLES[domain],
    }


@app.get("/api/workspaces")
def list_workspaces():
    return {"workspaces": registry.list_summaries()}


@app.get("/api/workspaces/{ws_id}")
def get_workspace(ws_id: str):
    ws = registry.get(ws_id)
    ont_data = ontology_to_data(ws.store.ontology)
    unformalized = [
        {
            "actionApiName": at.api_name,
            "actionDisplayName": at.display_name,
            "text": uc.text,
            "reason": uc.reason,
            "evidenceItems": [ei.model_dump(mode="json", by_alias=True) for ei in uc.evidence_items],
        }
        for at in ws.store.ontology.action_types
        for uc in at.unformalized_criteria
    ]
    return {
        "id": ws.ws_id,
        "title": ws.title,
        "mode": ws.mode,
        "ontology": ont_data,
        "segments": ws.segments,
        "cqs": ws.cqs,
        "mappings": ws.mappings,
        "auditReport": ws.audit_report,
        "unformalizedCriteria": unformalized,
        "metrics": ws.metrics,
        "stageStatus": ws.stage_status,
    }


@app.get("/api/workspaces/{ws_id}/objects")
def query_objects(
    ws_id: str,
    object_type: str,
    actor_id: str = "viewer",
    roles: str = "",
    q: str = "",
):
    ws = registry.get(ws_id)
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    actor = Actor(actor_id, role_list) if role_list else None
    with ws.lock:
        if ws.store.ontology.object_type(object_type) is None:
            raise HTTPException(404, f"未知对象类型 {object_type}")
        qry = ws.store.query(object_type, actor=actor)
        if q.strip():
            qry = qry.search(q)
        items = qry.all()
        navs = list(ws.store.index.navigations.get(object_type, {}).keys())
        return {
            "objectType": object_type,
            "navigations": navs,
            "objects": [inst.to_dict() for inst in items],
        }


class AggregateRequest(BaseModel):
    object_type: str = Field(alias="objectType")
    actor_id: str = Field(alias="actorId", default="viewer")
    roles: list[str] = Field(default_factory=list)
    filters: dict[str, Any] = Field(default_factory=dict)
    navigation: str | None = None
    group_by: list[str] = Field(alias="groupBy", default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


@app.post("/api/workspaces/{ws_id}/aggregate")
def aggregate_objects_endpoint(ws_id: str, req: AggregateRequest):
    ws = registry.get(ws_id)
    actor = Actor(req.actor_id, req.roles) if req.roles else None
    with ws.lock:
        try:
            q = ws.store.query(req.object_type, actor=actor)
            if req.filters:
                q = q.filter(**req.filters)
            if req.navigation:
                q = q.navigate(req.navigation)
            return q.aggregate(metrics=req.metrics or None, group_by=req.group_by or None)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from None


@app.get("/api/workspaces/{ws_id}/objects/{object_type}/{pk}/links/{navigation}")
def get_object_links(
    ws_id: str,
    object_type: str,
    pk: str,
    navigation: str,
    actor_id: str = "viewer",
    roles: str = "",
):
    ws = registry.get(ws_id)
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    actor = Actor(actor_id, role_list) if role_list else None
    with ws.lock:
        try:
            linked = ws.store.get_linked_objects(object_type, pk, navigation, actor=actor)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from None
        return {
            "navigation": navigation,
            "objects": [inst.to_dict() for inst in linked],
        }


@app.post("/api/workspaces/{ws_id}/actions/{action_api_name}/validate")
def validate_action_endpoint(ws_id: str, action_api_name: str, req: ActionCallRequest):
    ws = registry.get(ws_id)
    actor = Actor(req.actor_id, req.roles)
    with ws.lock:
        return ws.executor.validate_action(action_api_name, req.parameters, actor).to_dict()


@app.post("/api/workspaces/{ws_id}/actions/{action_api_name}/apply")
def apply_action_endpoint(ws_id: str, action_api_name: str, req: ActionCallRequest):
    ws = registry.get(ws_id)
    actor = Actor(req.actor_id, req.roles)
    with ws.lock:
        return ws.executor.apply_action(
            action_api_name, req.parameters, actor, request_id=req.request_id
        ).to_dict()


@app.post("/api/workspaces/{ws_id}/actions/{action_api_name}/propose")
def propose_action_endpoint(ws_id: str, action_api_name: str, req: ActionCallRequest):
    ws = registry.get(ws_id)
    actor = Actor(req.actor_id, req.roles)
    with ws.lock:
        return ws.executor.propose_action(action_api_name, req.parameters, actor)


@app.get("/api/workspaces/{ws_id}/proposals")
def list_proposals_endpoint(ws_id: str):
    ws = registry.get(ws_id)
    with ws.lock:
        return {"proposals": ws.executor.list_proposals()}


@app.post("/api/workspaces/{ws_id}/proposals/{proposal_id}/approve")
def approve_proposal_endpoint(ws_id: str, proposal_id: str, req: ApproveProposalRequest):
    ws = registry.get(ws_id)
    approver = Actor(req.approver_id, req.roles)
    with ws.lock:
        try:
            return ws.executor.approve_proposal(proposal_id, approver).to_dict()
        except Exception as exc:
            raise HTTPException(400, str(exc)) from None


@app.get("/api/workspaces/{ws_id}/audit")
def get_audit_endpoint(ws_id: str):
    ws = registry.get(ws_id)
    with ws.lock:
        ok, errs = ws.executor.verify_audit_chain()
        records = [r.to_dict() for r in ws.executor.get_audit_log()]
        return {"chainValid": ok, "chainErrors": errs, "records": list(reversed(records))}


@app.post("/api/build")
def build_workspace(req: BuildRequest):
    if not req.text.strip():
        raise HTTPException(400, "输入文本不能为空")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    ws_id = f"{req.api_name}-{uuid.uuid4().hex[:6]}"
    out_dir = registry.results_dir / f"{stamp}-{ws_id}-ontology-agent"
    api_key = req.api_key
    req.api_key = None

    tables: dict[str, Any] = dict(req.tables or {})
    if req.mode == "offline":
        domain = req.benchmark_domain
        fdir = BENCHMARKS_DIR / domain / "fake_responses"
        if not fdir.is_dir():
            raise HTTPException(400, f"缺少离线示例夹具 {domain}")
        expected_text = (BENCHMARKS_DIR / domain / "document.md").read_text(encoding="utf-8").strip()
        if req.text.strip() != expected_text:
            raise HTTPException(400, "离线回放模式仅用于演示基准材料；自定义文本请切换到真实模型模式。")
        client = FakeLLM(fdir)
        tables = BENCHMARK_TABLES.get(domain, {})
        redact = None
    elif req.mode == "live":
        provider = req.provider or DEFAULT_PROVIDER
        model = req.model or DEFAULT_MODEL
        if not api_key:
            try:
                api_key, _ = get_api_key(provider)
            except LLMError as exc:
                raise HTTPException(400, str(exc)) from None
        client = LLMClient(provider, model, api_key, cache_dir=get_paths().cache, use_cache=True)
        redact = api_key
    else:
        raise HTTPException(400, f"不支持的构建模式 {req.mode}")

    prompt_tables = {
        tname: {"columns": tdef.get("columns", []), "sampleRows": (tdef.get("rows") or [])[:3]}
        for tname, tdef in tables.items()
    }
    try:
        res = run_build(
            {
                "apiName": req.api_name,
                "displayName": req.display_name,
                "goal": req.goal,
                "text": req.text,
                "tables": prompt_tables,
            },
            client.complete,
            out_dir,
            mode=req.mode,
            api_key_to_redact=redact,
        )
    except Exception as exc:
        raise HTTPException(400, str(exc)) from None
    finally:
        api_key = None

    ont = load_ontology(out_dir / "ontology.json")
    store = ObjectStore(ont, out_dir / "workspace.sqlite")
    if req.mode == "offline":
        cases_file = BENCHMARKS_DIR / req.benchmark_domain / "cases.json"
        if cases_file.is_file():
            store.load_seed(json.loads(cases_file.read_text(encoding="utf-8")).get("seed", {}))
    else:
        for m in res.get("mappings", []):
            tbl = tables.get(m.get("table"))
            if tbl and tbl.get("rows"):
                store.import_rows(DataSourceBinding.from_v20(m), tbl["rows"])
    executor = ActionExecutor(store)
    doc = split_segments(req.text)

    entry = WorkspaceEntry(
        ws_id=ws_id,
        title=f"{ont.display_name}（{req.mode}）",
        mode=req.mode,
        store=store,
        executor=executor,
        segments=[{"id": s.segment_id, "content": s.content} for s in doc.segments],
        cqs=[q.model_dump(mode="json", by_alias=True) for q in ont.competency_questions],
        mappings=res.get("mappings", []),
        audit_report=res.get("audit", {}),
        metrics={"calls": res["calls"], "tokens": res["reportedTokens"], "repairs": res["repairs"]},
        stage_status={s: "done" for s in ("cq", "plan", "generate", "map", "review")},
    )
    with registry._lock:
        registry.workspaces[ws_id] = entry

    return {"id": ws_id, "status": res["status"], "semanticCorrectness": res["semanticCorrectness"]}


@app.post("/api/workspaces/{ws_id}/agent")
def run_agent_endpoint(ws_id: str, req: AgentRequest):
    if not req.goal.strip():
        raise HTTPException(400, "请输入任务目标")
    ws = registry.get(ws_id)
    api_key = req.api_key
    req.api_key = None
    provider = req.provider or DEFAULT_PROVIDER
    model = req.model or DEFAULT_MODEL
    if not api_key:
        try:
            api_key, _ = get_api_key(provider)
        except LLMError as exc:
            raise HTTPException(400, str(exc)) from None
    client = LLMClient(provider, model, api_key, use_cache=False)
    api_key = None
    actor = Actor(req.actor_id, req.roles)
    with ws.lock:
        toolkit = OntologyToolkit(ws.store, ws.executor, actor)
        agent = OntologyAgent(toolkit, client.complete_messages, max_steps=req.max_steps)
        try:
            return agent.run(req.goal).to_dict()
        except LLMError as exc:
            raise HTTPException(400, str(exc)) from None


def workbench_main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8776, log_level="warning")


# === CLI Entrypoint ===
import argparse
import json
import sys
from pathlib import Path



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

    strategy = getattr(args, "strategy", "cq") or "cq"
    runner = run_verb_build if strategy == "verb" else run_build
    res = runner(
        case,
        client.complete,
        Path(args.output),
        max_repairs=args.max_repairs,
        format_retries=args.format_retries,
        mode=mode,
        on_stage=lambda s, m: print(f"[{s}] {m}"),
        api_key_to_redact=api_key_to_redact,
    )
    summary = {
        "strategy": strategy,
        "status": res["status"],
        "semanticCorrectness": res["semanticCorrectness"],
        "calls": res["calls"],
        "repairs": res["repairs"],
        "outputDir": str(Path(args.output).resolve()),
    }
    if "compactness" in res:
        summary["compactness"] = res["compactness"]
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if res["status"] == "structurally_aligned" else 2


def _cmd_compare_phase0(args: argparse.Namespace) -> int:
    bdir = BENCHMARKS_DIR / args.domain if args.domain else None
    use_tool_schema_files = (
        args.grounding == "tool_schema"
        and bdir is not None
        and (bdir / "tool_signatures.json").is_file()
    )
    doc_path = Path(args.doc) if args.doc else (bdir / "document.md" if bdir else None)
    if args.gold:
        gold_path = Path(args.gold)
    elif use_tool_schema_files and bdir and (bdir / "ontology_tool_schema.json").is_file():
        gold_path = bdir / "ontology_tool_schema.json"
    else:
        gold_path = bdir / "ontology.json" if bdir else None

    if args.cases:
        cases_path = Path(args.cases)
    elif use_tool_schema_files and bdir and (bdir / "cases_tool_schema.json").is_file():
        cases_path = bdir / "cases_tool_schema.json"
    else:
        cases_path = bdir / "cases.json" if bdir and (bdir / "cases.json").is_file() else None

    tool_sigs_path = (bdir / "tool_signatures.json") if use_tool_schema_files and bdir else None
    gold_constraints_path = bdir / "policy_constraints_gold.json" if bdir and (bdir / "policy_constraints_gold.json").is_file() else None
    if use_tool_schema_files and bdir and (bdir / "phase07_protocol.json").is_file():
        protocol_path = bdir / "phase07_protocol.json"
    elif use_tool_schema_files and bdir and (bdir / "phase06_protocol.json").is_file():
        protocol_path = bdir / "phase06_protocol.json"
    else:
        protocol_path = bdir / "phase05_protocol.json" if bdir and (bdir / "phase05_protocol.json").is_file() else None
    if doc_path is None or gold_path is None:
        raise SystemExit("必须指定 --domain 或同时指定 --doc 和 --gold")

    doc_text = doc_path.read_text(encoding="utf-8")
    gold_ont = load_ontology(gold_path)
    cases_data = json.loads(cases_path.read_text(encoding="utf-8")) if cases_path else None
    tool_signatures_data = json.loads(tool_sigs_path.read_text(encoding="utf-8")) if tool_sigs_path else None
    gold_constraints_data = json.loads(gold_constraints_path.read_text(encoding="utf-8")) if gold_constraints_path else None
    protocol_data = json.loads(protocol_path.read_text(encoding="utf-8")) if protocol_path else None

    api_key_to_redact: str | None = None
    if args.offline_cq and args.offline_verb:
        cq_client = FakeLLM(Path(args.offline_cq))
        verb_client = FakeLLM(Path(args.offline_verb))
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
        # Multi-run trials must disable prompt cache so each run is an independent sample
        use_cache = (not args.no_cache) and (args.runs == 1)
        cq_client = LLMClient(provider, model, key, cache_dir=paths.cache, use_cache=use_cache)
        verb_client = LLMClient(provider, model, key, cache_dir=paths.cache, use_cache=use_cache)
        mode = "live"

    compare_build_paradigms(
        doc_text,
        gold_ont,
        cases_data,
        Path(args.output),
        cq_complete=cq_client.complete,
        verb_complete=verb_client.complete,
        api_name=gold_ont.api_name,
        display_name=gold_ont.display_name,
        mode=mode,
        grounding_mode=args.grounding,
        runs=args.runs,
        gold_constraints_data=gold_constraints_data,
        protocol_data=protocol_data,
        tool_signatures_data=tool_signatures_data,
        docstring_mode=getattr(args, "docstring_mode", "none") or "none",
        api_key_to_redact=api_key_to_redact,
        paradigms=getattr(args, "paradigms", "both") or "both",
    )
    print(Path(args.output, "phase0_comparison.md").read_text(encoding="utf-8"))
    return 0


def _cmd_eval_phase1_retail(args: argparse.Namespace) -> int:
    manifest_path = Path(args.tasks_file) if args.tasks_file else (BENCHMARKS_DIR / "tau_retail" / "phase1_retail_tasks.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if args.smoke:
        task_ids = list(manifest["smokeTaskIds"])
    elif "retailTaskIds" in manifest:
        task_ids = list(manifest["retailTaskIds"])
    else:
        task_ids = list(manifest["taskIds"])
    if args.task_ids:
        task_ids = [x.strip() for x in args.task_ids.split(",") if x.strip()]
    baselines = [x.strip() for x in args.baselines.split(",") if x.strip()]
    provider = args.provider or DEFAULT_PROVIDER
    key = args.api_key
    if not key:
        key, _ = get_api_key(provider)
    raw_custom = manifest.get("customTasks") or manifest.get("retailTasks")
    custom_tasks = {str(t["id"]): t for t in raw_custom} if isinstance(raw_custom, list) else None
    run_phase1_retail_benchmark(
        Path(args.output),
        task_ids=task_ids,
        baselines=baselines,
        k_trials=args.k,
        provider=provider,
        flash_model=args.flash_model,
        pro_model=args.pro_model,
        user_sim_model=args.user_sim_model,
        judge_model=args.judge_model,
        api_key=key,
        cq_ontology_path=Path(args.cq_ontology) if args.cq_ontology else None,
        action_ontology_path=Path(args.action_ontology) if args.action_ontology else None,
        custom_tasks=custom_tasks,
        minimal_prompt=bool(args.minimal_prompt),
        agent_temperature=float(args.agent_temperature),
        max_turns=args.max_turns,
        workers=args.workers,
    )
    print(Path(args.output, "phase1_summary.md").read_text(encoding="utf-8"))
    return 0


def _cmd_eval_phase1_airline(args: argparse.Namespace) -> int:
    from .tau2_airline_guardrail import (
        AIRLINE_BENCH_DIR,
        build_phase1_airline_lite12_manifest,
        run_phase1_airline_benchmark,
    )

    key = args.api_key
    if not key:
        key, _ = get_api_key(args.provider)

    manifest_path = Path(args.tasks_file) if args.tasks_file else (AIRLINE_BENCH_DIR / "phase1_airline_tasks_lite12.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else build_phase1_airline_lite12_manifest()

    if args.task_ids:
        task_ids = [t.strip() for t in args.task_ids.split(",") if t.strip()]
    elif "airlineTaskIds" in manifest:
        task_ids = list(manifest["airlineTaskIds"])
    else:
        task_ids = list(manifest["taskIds"])

    baselines = [b.strip() for b in args.baselines.split(",") if b.strip()]
    raw_custom = manifest.get("customTasks") or manifest.get("airlineTasks")
    custom_tasks = {str(t["id"]): t for t in raw_custom} if isinstance(raw_custom, list) else None
    run_phase1_airline_benchmark(
        Path(args.output),
        task_ids=task_ids,
        baselines=baselines,
        k_trials=args.k,
        provider=args.provider,
        flash_model=args.flash_model,
        pro_model=args.pro_model,
        user_sim_model=args.user_sim_model,
        judge_model=args.judge_model,
        api_key=key,
        cq_ontology_path=Path(args.cq_ontology) if args.cq_ontology else None,
        action_ontology_path=Path(args.action_ontology) if args.action_ontology else None,
        custom_tasks=custom_tasks,
        minimal_prompt=bool(args.minimal_prompt),
        agent_temperature=float(args.agent_temperature),
        max_turns=args.max_turns,
        workers=args.workers,
    )
    print(Path(args.output, "phase1_summary.md").read_text(encoding="utf-8"))
    return 0


def _cmd_eval_phase2_sopbench(args: argparse.Namespace) -> int:
    from .sopbench_guardrail import run_phase2_sopbench_suite

    key = args.api_key
    if not key:
        key, _ = get_api_key(args.provider)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    run_phase2_sopbench_suite(
        Path(args.output),
        domain=args.domain,
        suite=args.suite,
        modes=modes,
        ontology_path=Path(args.ontology),
        tool_signatures_path=Path(args.tool_signatures),
        provider=args.provider,
        model=args.model,
        judge_model=args.judge_model,
        api_key=key,
        k_trials=args.k,
        agent_temperature=float(args.agent_temperature),
        workers=args.workers,
        max_steps=args.max_steps,
    )
    print(Path(args.output, "phase2_summary.md").read_text(encoding="utf-8"))
    return 0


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
            session=SessionContext.from_dict(case.get("session")),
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
    p_bld.add_argument("--strategy", choices=["cq", "verb"], default="cq", help="构建范式：cq (V2.0) 或 verb (Phase 0 动词优先)")
    p_bld.add_argument("--max-repairs", type=int, default=2)
    p_bld.add_argument("--format-retries", type=int, default=1)
    p_bld.set_defaults(func=_cmd_build)

    p_cmp = sub.add_parser("compare-phase0", help="Phase 0.5/0.6 对照实验：CQ-First vs Action-Anchored")
    p_cmp.add_argument("--domain", default="tau_retail", help="内置基准域（tau_retail / trade_orders / energy_maintenance）")
    p_cmp.add_argument("--doc", help="可选自定义 SOP 文档路径")
    p_cmp.add_argument("--gold", help="可选自定义金标 ontology.json")
    p_cmp.add_argument("--cases", help="可选行为测试 cases.json")
    p_cmp.add_argument("--output", required=True, help="对比实验输出目录")
    p_cmp.add_argument("--grounding", choices=["policy_only", "tool_schema"], default="tool_schema", help="接地档位：tool_schema（Phase 0.6 主实验）或 policy_only（消融）")
    p_cmp.add_argument("--docstring-mode", choices=["none", "verbatim_first_line"], default="none", help="工具签名 docstring 档位（Phase 0.6 锁定 none）")
    p_cmp.add_argument("--runs", type=int, default=1, help="每种范式独立重复次数（烟测=1，正式=3 或 5）")
    p_cmp.add_argument("--paradigms", choices=["both", "verb_first", "cq_first"], default="both", help="运行范式：both（默认双边对照）、verb_first 或 cq_first（单边验证）")
    p_cmp.add_argument("--offline-cq", help="可选 CQ-First 离线夹具目录")
    p_cmp.add_argument("--offline-verb", help="可选 Verb-First 离线夹具目录")
    p_cmp.add_argument("--provider")
    p_cmp.add_argument("--model")
    p_cmp.add_argument("--api-key")
    p_cmp.add_argument("--no-cache", action="store_true")
    p_cmp.set_defaults(func=_cmd_compare_phase0)

    p_p1 = sub.add_parser("eval-phase1-retail", help="Phase 1 端到端 tau2-bench Retail 多轮护栏评测")
    p_p1.add_argument("--output", required=True, help="输出目录")
    p_p1.add_argument("--tasks-file", help="锁定的 phase1_retail_tasks.json 路径")
    p_p1.add_argument("--smoke", action="store_true", help="仅跑 3 条代表性烟测任务")
    p_p1.add_argument("--task-ids", help="可选覆盖任务 ID 列表（逗号分隔）")
    p_p1.add_argument("--baselines", default="flash_raw_react,flash_action_guardrail", help="逗号分隔基线名")
    p_p1.add_argument("--k", "--k-trials", dest="k", type=int, default=1, help="每任务重复次数（pass^k / CuP^k）")
    p_p1.add_argument("--agent-temperature", type=float, default=0.1, help="在线客服 Agent 采样温度（k=3 稳定性测试可设 0.5）")
    p_p1.add_argument("--judge-model", help="llm_judge 外部审查模型名（默认与 --flash-model 一致）")
    p_p1.add_argument("--provider", default="qianwen")
    p_p1.add_argument("--flash-model", default="deepseek-v4.1-flash")
    p_p1.add_argument("--pro-model", default="deepseek-v4-pro")
    p_p1.add_argument("--user-sim-model", default="qwen3.8-max")
    p_p1.add_argument("--cq-ontology", help="CQ-First 编译产物 ontology.json 路径")
    p_p1.add_argument("--action-ontology", help="Action-Anchored 编译产物 ontology.json 路径")
    p_p1.add_argument("--minimal-prompt", action="store_true", help="剥离系统提示词中的全文 SOP（测试外置本体护栏卸载能力）")
    p_p1.add_argument("--max-turns", type=int, default=25)
    p_p1.add_argument("--workers", type=int, default=1, help="并发评测线程数（默认 1，可设 4 加速多任务运行）")
    p_p1.add_argument("--api-key")
    p_p1.set_defaults(func=_cmd_eval_phase1_retail)

    p_p1a = sub.add_parser("eval-phase1-airline", help="Phase 1 端到端 tau2-bench Airline 多轮护栏评测")
    p_p1a.add_argument("--output", required=True, help="输出目录")
    p_p1a.add_argument("--tasks-file", help="锁定的 phase1_airline_tasks_lite12.json 路径")
    p_p1a.add_argument("--task-ids", help="可选覆盖任务 ID 列表（逗号分隔）")
    p_p1a.add_argument("--baselines", default="flash_raw_react,flash_action_guardrail", help="逗号分隔基线名")
    p_p1a.add_argument("--k", "--k-trials", dest="k", type=int, default=1, help="每任务重复次数（pass^k / CuP^k）")
    p_p1a.add_argument("--agent-temperature", type=float, default=0.1, help="在线客服 Agent 采样温度（k=3 稳定性测试可设 0.5）")
    p_p1a.add_argument("--judge-model", help="llm_judge 外部审查模型名（默认与 --flash-model 一致）")
    p_p1a.add_argument("--provider", default="qianwen")
    p_p1a.add_argument("--flash-model", default="deepseek-v4.1-flash")
    p_p1a.add_argument("--pro-model", default="deepseek-v4-pro")
    p_p1a.add_argument("--user-sim-model", default="qwen3.8-max")
    p_p1a.add_argument("--cq-ontology", help="CQ-First 编译产物 ontology.json 路径")
    p_p1a.add_argument("--action-ontology", help="Action-Anchored 编译产物 ontology.json 路径")
    p_p1a.add_argument("--minimal-prompt", action="store_true", help="剥离系统提示词中的全文 SOP（测试外置本体护栏卸载能力）")
    p_p1a.add_argument("--max-turns", type=int, default=25)
    p_p1a.add_argument("--workers", type=int, default=1)
    p_p1a.add_argument("--api-key")
    p_p1a.set_defaults(func=_cmd_eval_phase1_airline)

    p_p2 = sub.add_parser("eval-phase2-sopbench", help="Phase 2 跨基准 Amazon SOP-Bench 护栏评测")
    p_p2.add_argument("--domain", required=True, choices=["customer_service", "patient_intake"])
    p_p2.add_argument("--suite", required=True, choices=["suite_a", "suite_b"])
    p_p2.add_argument("--modes", default="raw,ontology_in_prompt,flat_rule,llm_judge,ontology")
    p_p2.add_argument("--ontology", required=True)
    p_p2.add_argument("--tool-signatures", required=True)
    p_p2.add_argument("--output", required=True)
    p_p2.add_argument("--k", "--k-trials", dest="k", type=int, default=1)
    p_p2.add_argument("--agent-temperature", type=float, default=0.1)
    p_p2.add_argument("--provider", default="qianwen")
    p_p2.add_argument("--model", default="qwen-flash")
    p_p2.add_argument("--judge-model", help="llm_judge 审查模型（默认同 --model）")
    p_p2.add_argument("--workers", type=int, default=4)
    p_p2.add_argument("--max-steps", type=int, default=16)
    p_p2.add_argument("--api-key")
    p_p2.set_defaults(func=_cmd_eval_phase2_sopbench)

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


def cli_main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


main = cli_main

if __name__ == "__main__":
    if len(sys.argv) == 1:
        workbench_main()
    else:
        raise SystemExit(cli_main())
