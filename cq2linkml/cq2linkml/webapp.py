"""cq2linkml Web 工作台：浏览器里贴文本 -> 点按钮 -> 看每阶段产物。

唯一工作台：http://127.0.0.1:8766/studio#new （只绑本机回环）
文本 -> CQ -> TBox -> LinkML/OWL -> 直接 LLM 实例抽取。

密钥约定：页面密钥框留空 = 走环境变量/钥匙串；填了则只进本次进程内存。
产物：api-results/<时间戳>-cq2linkml-web/
"""
from __future__ import annotations

import argparse
import json
import hashlib
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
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
    page = (STATIC_STUDIO / "index.html").read_text(encoding="utf-8")
    def versioned(match):
        asset = STATIC_STUDIO / match.group(1)
        version = hashlib.sha256(asset.read_bytes()).hexdigest()[:16]
        return f'/static/studio/{match.group(1)}?v={version}'
    page = re.sub(r'/static/studio/([A-Za-z0-9_./-]+\.(?:js|css))', versioned, page)
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse(url="/studio#new", status_code=307)


@app.get("/api/example", response_class=PlainTextResponse)
def example():
    return (LIBRARY_DATA / "input.txt").read_text(encoding="utf-8")


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8766, log_level="warning")


if __name__ == "__main__":
    main()
