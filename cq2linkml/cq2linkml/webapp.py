"""cq2linkml Web 工作台：浏览器里贴文本 -> 点按钮 -> 看每阶段产物。

访问：http://127.0.0.1:8766 （只绑本机回环）

和另外两个服务的关系：
  8765  api-ontology 工作台（旧链路：四行文本 -> dlprov.ttl）
  8000  web-ontogpt（SPIRES 抽取 + 接地，用模板抽 ABox）
  8766  本服务（新链路第②环：文本 -> CQ -> TBox -> LinkML 模板）

密钥约定：页面密钥框留空 = 走环境变量/钥匙串；填了则只进本次进程内存。
产物：api-results/<时间戳>-cq2linkml-web/
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel as PyModel, Field

from .cli import run as cli_run
from .llm import PROVIDERS
from .studio_service import create_router, list_history, load_result, resolve_run, read_json, task_title, outcome

PACKAGE_DIR = Path(__file__).resolve().parent
PKG_ROOT = PACKAGE_DIR.parent
PROJ_ROOT = PKG_ROOT.parent
RESULTS = PROJ_ROOT / "api-results"
LIBRARY_DATA = PKG_ROOT / "tests" / "library-test-data"
FAKE_RESPONSES = LIBRARY_DATA / "fake-responses"
STATIC_STUDIO = PACKAGE_DIR / "static" / "studio"

app = FastAPI(title="cq2linkml webapp")

# 挂载静态文件
app.mount("/static/studio", StaticFiles(directory=str(STATIC_STUDIO)), name="studio-static")

# ---------------------------------------------------------------------------
# 运行管理：同一时刻只允许一个 run（模型调用串行，避免并发烧钱）
# ---------------------------------------------------------------------------
_lock = threading.Lock()
_runs: dict[str, dict] = {}
app.include_router(create_router(lambda: RESULTS, lambda: _runs, lambda: _read_prefs()))


def _read_prefs() -> dict:
    p = Path.home() / "Library" / "Application Support" / "OntologyStudio" / "preferences.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"provider": "bit", "model": "deepseek-v4-flash"}


class RunRequest(PyModel):
    text: str
    n_cqs: int = Field(default=7, ge=1, le=30)
    title: str = Field(default="", max_length=100)
    source_name: str = Field(default="", max_length=200)
    provider: str | None = None
    model: str | None = None
    grounding: str | None = None
    api_key: str | None = None  # 留空 = env/钥匙串；填了只进内存
    smoke: bool = False  # 假 LLM，不烧钱


def _stage_of(line: str) -> int | None:
    match = re.match(r"^\[(\d+)/(\d+)\]", line)
    return int(match.group(1)) if match else None


def _worker(run_id: str, req: RunRequest):
    rec = _runs[run_id]
    tmp_input: Path | None = None
    terminal_state = "error"
    previous_key = os.environ.get("ONTOGPT_API_KEY")
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        RESULTS.mkdir(parents=True, exist_ok=True)
        out_dir = RESULTS / f"{stamp}-{run_id}-cq2linkml-web"
        rec["output_dir"] = str(out_dir)
        meta = {"run_id": run_id, "title": req.title or task_title(req.text, req.source_name),
                "source_name": Path(req.source_name).name if req.source_name else "原始材料.txt",
                "started": rec["started"], "state": "running"}
        rec.update(title=meta["title"], source_name=meta["source_name"], input_text=req.text)
        tmp_input = out_dir.parent / f".{run_id}-webinput.txt"
        tmp_input.write_text(req.text, encoding="utf-8")

        if req.api_key:
            os.environ["ONTOGPT_API_KEY"] = req.api_key

        args = argparse.Namespace(
            input=str(tmp_input), output=str(out_dir),
            n_cqs=req.n_cqs, retries=3,
            provider=req.provider, model=req.model,
            no_cache=False, max_input_chars=50000,
            grounding=req.grounding, template_name=None, template_id=None,
            offline_response=str(FAKE_RESPONSES) if req.smoke else None)

        def progress(*parts, sep=" "):
            line = sep.join(str(part) for part in parts)
            if out_dir.is_dir() and not (out_dir / "studio.json").exists():
                (out_dir / "studio.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            st = _stage_of(line)
            if st:
                rec["stage"] = st
            rec["log"].append(line)

        cli_run(args, progress=progress)
        terminal_state = "done"
        rec["output_dir"] = str(out_dir)
    except Exception as e:  # noqa: BLE001 - 后台线程必须自己兜住
        terminal_state = "error"
        rec["log"].append(f"\n运行停止：{e}")
    finally:
        if previous_key is None:
            os.environ.pop("ONTOGPT_API_KEY", None)
        else:
            os.environ["ONTOGPT_API_KEY"] = previous_key
        req.api_key = None
        if rec.get("output_dir"):
            meta_path = Path(rec["output_dir"]) / "studio.json"
            saved_meta = read_json(meta_path, {})
            saved_meta.update(run_id=run_id, title=rec.get("title", "未命名任务"),
                              source_name=rec.get("source_name", "原始材料.txt"),
                              started=rec["started"], state=terminal_state)
            if terminal_state == "error":
                saved_meta["error"] = rec["log"][-1] if rec["log"] else "构建未完成。"
            try:
                meta_path.parent.mkdir(parents=True, exist_ok=True)
                if not (meta_path.parent / "input.txt").exists():
                    (meta_path.parent / "input.txt").write_text(req.text, encoding="utf-8")
                meta_path.write_text(json.dumps(saved_meta, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        rec["state"] = terminal_state
        _lock.release()
        try:
            tmp_input.unlink(missing_ok=True)
        except Exception:
            pass


@app.post("/api/run")
def start_run(req: RunRequest):
    if not req.text.strip():
        raise HTTPException(400, "输入文本为空。")
    if req.smoke and req.text.strip() != (LIBRARY_DATA / "input.txt").read_text(encoding="utf-8").strip():
        raise HTTPException(400, "演示使用固定图书馆样例；自定义文本请使用真实模型生成。")
    if req.smoke:
        req.n_cqs = 7
    if len(req.text) > 50000:
        raise HTTPException(400, f"输入 {len(req.text)} 字符超过 50000 上限。")
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, "已有一个运行在进行中，请等它完成。")
    run_id = uuid.uuid4().hex[:12]
    _runs[run_id] = {"state": "running", "stage": 0, "log": [],
                     "smoke": req.smoke, "started": datetime.now().isoformat()}
    threading.Thread(target=_worker, args=(run_id, req), daemon=True).start()
    return {"run_id": run_id}


@app.get("/api/status/{run_id}")
def get_status(run_id: str):
    rec = _runs.get(run_id)
    if not rec:
        result = load_result(run_id, RESULTS, _runs)
        return {"state": result["state"], "stage": 0, "log": [],
                "output_dir": result["output_dir"], "outcome": result["outcome"]}
    return {"state": rec["state"], "stage": rec["stage"], "log": rec["log"][-50:],
            "output_dir": rec.get("output_dir")}


@app.get("/api/result/{run_id}")
def get_result(run_id: str):
    rec = _runs.get(run_id)
    if rec and (not rec.get("output_dir") or not Path(rec["output_dir"]).is_dir()):
        return {"state": rec["state"], "run_id": run_id, "title": rec.get("title", "构建任务"),
                "input_text": rec.get("input_text", ""), "source_name": rec.get("source_name", "原始材料.txt")}
    return load_result(run_id, RESULTS, _runs)


@app.get("/api/history")
def history():
    return list_history(RESULTS, _runs)


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------

@app.get("/studio", response_class=HTMLResponse)
def studio():
    return (STATIC_STUDIO / "index.html").read_text(encoding="utf-8")

PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>cq2linkml 工作台</title>
<style>
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin:0; font-family: -apple-system, "PingFang SC", sans-serif;
       background:#f5f5f7; color:#1d1d1f; padding:24px; }
@media (prefers-color-scheme: dark) { body { background:#1c1c1e; color:#e6e6e6; } }
.wrap { max-width: 980px; margin: 0 auto; }
h1 { font-size: 22px; } h1 small { font-weight:400; opacity:.6; font-size:14px; }
.card { background:rgba(127,127,127,.08); border-radius:12px; padding:18px; margin:14px 0; }
label { font-size:13px; opacity:.75; display:block; margin:8px 0 4px; }
textarea, input, select { width:100%; font:inherit; padding:8px 10px; border-radius:8px;
  border:1px solid rgba(127,127,127,.4); background:transparent; color:inherit; }
textarea { min-height:170px; font-family: ui-monospace, monospace; font-size:12.5px; }
.row { display:flex; gap:12px; } .row > div { flex:1; }
button { font:inherit; font-weight:600; padding:10px 22px; border:none; border-radius:9px;
  background:#0a84ff; color:#fff; cursor:pointer; margin-top:12px; }
button.sec { background:rgba(127,127,127,.25); color:inherit; }
button:disabled { opacity:.4; cursor:default; }
#log { font-family: ui-monospace, monospace; font-size:12px; white-space:pre-wrap;
  background:rgba(127,127,127,.12); border-radius:8px; padding:12px; min-height:40px; }
.bar { height:6px; border-radius:3px; background:rgba(127,127,127,.25); margin:10px 0; overflow:hidden;}
.bar > i { display:block; height:100%; width:0; background:#30d158; transition:width .5s; }
pre { background:rgba(127,127,127,.12); border-radius:8px; padding:12px; overflow:auto;
  font-size:12px; max-height:420px; }
ol li { margin:4px 0; font-size:14px; }
.tab { display:inline-block; padding:6px 14px; border-radius:8px 8px 0 0; cursor:pointer;
  font-size:13px; background:rgba(127,127,127,.15); }
.tab.on { background:#0a84ff; color:#fff; }
.err { color:#ff6961; } .ok { color:#30d158; }
table { border-collapse:collapse; width:100%; font-size:13px; }
td,th { padding:6px 8px; border-bottom:1px solid rgba(127,127,127,.25); text-align:left; }
a { color:#0a84ff; }
.hidden { display:none; }
.note { font-size:12px; opacity:.6; }
</style></head><body><div class="wrap">
<h1>本体构建工作台</h1>

<div class="card">
  <label>领域文本（UTF-8，≤50000 字符）</label>
  <textarea id="text" placeholder="粘贴一段领域文本……（或点「载入示例」）"></textarea>
  <div class="row">
    <div><label>CQ 数量</label><input id="n_cqs" type="number" value="7" min="1" max="20"></div>
    <div><label>平台（默认读工作台偏好）</label>
      <select id="provider"><option value="">（自动）</option>
      <option value="bit">北理 MaaS</option><option value="deepseek">DeepSeek 官方</option></select></div>
    <div><label>模型（留空 = 偏好里的模型）</label><input id="model" placeholder="deepseek-v4-flash"></div>
    <div><label>接地前缀（可选）</label><input id="grounding" placeholder="如 MESH,NCIT"></div>
  </div>
  <label>API Key（留空 = 环境变量/钥匙串；填了只进本次进程内存，不落盘）</label>
  <input id="key" type="password" autocomplete="off" placeholder="sk-...">
  <button onclick="start(false)">生成本体与模板</button>
  <button class="sec" onclick="loadExample()">载入示例</button>
  <button class="sec" onclick="start(true)">运行固定样例（不调用模型）</button>
  <p class="note">固定样例只演示流程；自定义文本需真实模型调用。结果可能包含待确认项。实例使用直接LLM抽取（不依赖OntoGPT），见"实例"页签。</p>
</div>

<div class="card hidden" id="runcard">
  <div class="bar"><i id="barfill"></i></div>
  <div id="log">…</div>
</div>

<div class="card hidden" id="resultcard">
  <div>
    <span class="tab on" data-t="cqs">CQ</span><span class="tab" data-t="frags">片段</span>
    <span class="tab" data-t="tpl">模板 YAML</span><span class="tab" data-t="log">合并日志</span>
    <span class="tab" data-t="owl">本体 Turtle</span><span class="tab" data-t="extract">抽取结果</span><span class="tab" data-t="inst">实例</span><span class="tab" data-t="val">验收与待确认</span><span class="tab" data-t="rep">报告</span>
  </div>
  <div id="panes" style="padding-top:12px"></div>
</div>

<div class="card">
  <label>历史运行（api-results/ 目录）</label>
  <div id="hist">…</div>
</div>

<script>
let pollTimer = null, lastResult = null;
const $ = id => document.getElementById(id);

async function loadExample() {
  $("text").value = await (await fetch("/api/example")).text();
}
async function start(smoke) {
  if (smoke) await loadExample();
  const body = { text: $("text").value, n_cqs: +$("n_cqs").value || 6,
    provider: $("provider").value || null, model: $("model").value || null,
    grounding: $("grounding").value || null, api_key: $("key").value || null, smoke };
  if (!body.text.trim()) { alert("请先粘贴文本或载入示例"); return; }
  const r = await fetch("/api/run", { method: "POST",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(body) });
  if (!r.ok) { alert((await r.json()).detail || r.statusText); return; }
  const { run_id } = await r.json();
  $("key").value = "";
  if (pollTimer) clearInterval(pollTimer);
  $("runcard").classList.remove("hidden");
  $("resultcard").classList.add("hidden");
  $("log").textContent = smoke ? "== 假 LLM 冒烟（不调 API）==\\n" : "";
  pollTimer = setInterval(() => poll(run_id), 1200);
}
async function poll(run_id) {
  const s = await (await fetch("/api/status/" + run_id)).json();
  $("barfill").style.width = (s.stage * 20) + "%";
  $("log").textContent = s.log.join("\\n");
  $("log").scrollTop = 1e9;
  if (s.state !== "running") {
    clearInterval(pollTimer);
    $("barfill").style.width = s.state === "done" ? "100%" : "0";
    if (s.state === "done") showResult(run_id);
    else $("log").textContent += "\\n\\n（失败。检查上面最后几行。）";
  }
}
async function showResult(run_id) {
  const d = await (await fetch("/api/result/" + run_id)).json();
  lastResult = d;
  $("resultcard").classList.remove("hidden");
  const views = {
    cqs: `<ol>${d.cqs.map(c=>`<li>${esc(c.question)}<br><small>证据：${esc((c.evidence_ids||[]).join(", "))}</small></li>`).join("")}</ol>`,
    frags: `<p>${d.summary.classes} 个类 / ${d.summary.object_properties} 个对象属性 / ${d.summary.data_properties} 个数据属性</p><pre>${esc(JSON.stringify(d.merge_log, null, 2))}</pre>`,
    tpl: `<pre>${esc(d.template)}</pre>`,
    owl: `<pre>${esc(d.ontology)}</pre>`,
    val: `<pre>${esc(JSON.stringify(d.validation, null, 2))}</pre>`,
    log: `<pre>${esc(JSON.stringify(d.merge_log, null, 2))}</pre>`,
    rep: `<pre>${esc(d.report)}</pre>`,
    extract: (() => {
      if (!d.extraction) return '<p class="note">暂无抽取结果（可能抽取失败或未执行）</p>';
      const ex = d.extraction;
      let html = `<p>抽取模式：${esc(ex.extraction_backend)} — ${ex.entities.length} 实体, ${ex.relations.length} 关系</p>`;
      html += '<table><tr><th>ID</th><th>类</th><th>标签</th><th>属性</th><th>证据</th></tr>';
      for (const e of ex.entities) {
        const attrStr = (e.attributes || []).map(a => `${esc(a.attr_name)}=${esc(a.value)}`).join(', ');
        html += `<tr><td>${esc(e.entity_id)}</td><td>${esc(e.class_name)}</td><td>${esc(e.label)}</td><td>${esc(attrStr)}</td><td>${esc((e.evidence_quote||'').slice(0,40))}</td></tr>`;
      }
      html += '</table>';
      return html;
    })(),
    inst: (() => {
      if (!d.extraction) return '<p class="note">暂无实例数据。</p>';
      const ex = d.extraction;
      let html = `<p><strong>关系列表</strong>（${ex.relations.length} 条）</p>`;
      if (ex.relations.length) {
        html += '<table><tr><th>源</th><th>关系</th><th>目标</th><th>证据</th></tr>';
        for (const r of ex.relations) {
          html += `<tr><td>${esc(r.source_id)}</td><td>${esc(r.property_name)}</td><td>${esc(r.target_id)}</td><td>${esc((r.evidence_quote||'').slice(0,40))}</td></tr>`;
        }
        html += '</table>';
      }
      if (d.instances && d.instances.evidence_verified != null) {
        html += `<p>证据校验：${d.instances.evidence_verified ? '通过' : '有错误'}</p>`;
      }
      return html;
    })(),
  };
  document.querySelectorAll(".tab").forEach(t=>{
    t.classList.toggle("on", t.dataset.t === "cqs");
    t.onclick = () => {
      document.querySelectorAll(".tab").forEach(x=>x.classList.remove("on"));
      t.classList.add("on");
      $("panes").innerHTML = views[t.dataset.t];
    };
  });
  $("panes").innerHTML = views.cqs;
  loadHist();
}
async function loadHist() {
  const h = await (await fetch("/api/history")).json();
  $("hist").innerHTML = h.runs.length ? `<table><tr><th>目录</th><th>时间</th><th>CQ</th><th>类</th><th>终检</th></tr>` +
    h.runs.map(r=>`<tr><td>${r.dir}</td><td>${r.created}</td><td>${r.cqs}</td>
      <td>${r.classes}</td><td class="${r.ok?'ok':'err'}">${r.status==='success'?'结构检查通过':r.status==='partial'?'有待确认项':'失败'}</td></tr>`).join("") + "</table>"
    : "（还没有运行记录）";
}
function esc(s){ return String(s??"").replace(/&/g,"&amp;").replace(/</g,"&lt;"); }
loadHist();
</script></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


@app.get("/api/example", response_class=PlainTextResponse)
def example():
    return (LIBRARY_DATA / "input.txt").read_text(encoding="utf-8")


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8766, log_level="warning")


if __name__ == "__main__":
    main()
