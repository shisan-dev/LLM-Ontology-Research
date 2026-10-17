"""Studio history, result loading and local font assets. No credentials stored here."""
from __future__ import annotations

import json
import re
import uuid
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from .localization import display_metadata, complete_display_labels

FONT_ROOT = Path('/Applications/Claude.app/Contents/Resources/fonts')
FONT_FILES = {
    'sans': 'AnthropicSans-Romans-Variable-25x258.ttf',
    'sans-italic': 'AnthropicSans-Italics-Variable-25x258.ttf',
    'serif': 'AnthropicSerif-Romans-Variable-25x258.ttf',
}


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def task_title(text: str, filename: str = '') -> str:
    if filename:
        return Path(filename).stem[:40]
    line = re.sub(r'\s+', ' ', text).strip()
    line = re.split(r'[。\n]', line, maxsplit=1)[0]
    return (line[:25] + '…') if len(line) > 25 else (line or '未命名任务')


def identifier(directory: Path) -> str:
    meta = read_json(directory / 'studio.json', {})
    if meta.get('run_id'):
        return meta['run_id']
    match = re.search(r'-([0-9a-f]{12})-cq2linkml', directory.name)
    return match.group(1) if match else directory.name


def directories(results: Path):
    root = results.resolve()
    candidates = [p for p in results.glob('*-cq2linkml*')
                  if p.is_dir() and not p.is_symlink() and p.resolve().parent == root]
    def activity(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0
    return sorted(candidates, key=activity, reverse=True)


def resolve_run(run_id: str, results: Path, runs: dict) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9._-]+', run_id) or run_id in ('.', '..'):
        raise HTTPException(404, '没有这个任务。')
    rec = runs.get(run_id, {})
    if rec.get('output_dir'):
        p = Path(rec['output_dir'])
        if p.is_dir() and not p.is_symlink() and p.resolve().parent == results.resolve():
            return p
    for p in directories(results):
        if p.name == run_id or identifier(p) == run_id:
            return p
    raise HTTPException(404, '没有这个任务，可能已被删除。')


def outcome(status: dict) -> str:
    values = list(status.get('stages', {}).values())
    if 'failed' in values:
        return 'partial' if 'success' in values else 'failed'
    if 'partial' in values:
        return 'partial'
    if any(v in ('pending', 'running') for v in values):
        return 'interrupted'
    return 'success'


def list_history(results: Path, runs: dict) -> dict:
    items = []
    for directory in directories(results):
        status = read_json(directory / 'status.json')
        meta = read_json(directory / 'studio.json', {})
        if status is None and not meta:
            continue
        text = (directory / 'input.txt').read_text(encoding='utf-8') if (directory / 'input.txt').exists() else ''
        run_id = identifier(directory)
        state = 'running' if runs.get(run_id, {}).get('state') == 'running' else outcome(status or {})
        if meta.get('state') == 'error':
            state = 'partial' if status and 'success' in status.get('stages', {}).values() else 'failed'
        counts = read_json(directory / 'stage_merge/merge_log.json', {})
        cqs = read_json(directory / 'stage_cq/cqs.json', [])
        items.append({'dir': directory.name, 'run_id': run_id,
                      'title': meta.get('title') or task_title(text),
                      'created': datetime.fromtimestamp(directory.stat().st_mtime).strftime('%m-%d %H:%M'),
                      'cqs': len(cqs), 'classes': counts.get('classes', 0),
                      'status': state, 'ok': state == 'success'})
    known = {item['run_id'] for item in items}
    for rid, rec in list(runs.items()):
        if rid not in known and rec.get('state') == 'running':
            items.insert(0, {'dir': Path(rec.get('output_dir', rid)).name, 'run_id': rid,
                             'title': rec.get('title') or '正在构建的任务', 'created': rec.get('started', ''),
                             'cqs': 0, 'classes': 0, 'status': 'running', 'ok': False})
    return {'runs': items[:100]}


def load_result(run_id: str, results: Path, runs: dict) -> dict:
    directory = resolve_run(run_id, results, runs)
    rid = identifier(directory)
    rec = runs.get(rid, {})
    meta = read_json(directory / 'studio.json', {})
    status = read_json(directory / 'status.json', {})
    text = lambda name: (directory / name).read_text(encoding='utf-8') if (directory / name).is_file() else None
    source = text('input.txt') or ''
    state = rec.get('state') or meta.get('state') or ('error' if outcome(status) == 'interrupted' else 'done')
    if state == 'running' and not rec:
        state = 'error'  # The server was restarted; do not claim an orphan is still running.
    result = {'state': state, 'run_id': rid, 'directory': directory.name,
            'title': meta.get('title') or task_title(source),
            'source_name': meta.get('source_name') or '原始材料.txt',
            'input_text': source, 'output_dir': str(directory),
            'status': status, 'outcome': 'failed' if state == 'error' and not status else outcome(status),
            'error': meta.get('error', ''),
            'cqs': read_json(directory / 'stage_cq/cqs.json', []),
            'merge_log': read_json(directory / 'stage_merge/merge_log.json', {}),
            'summary': read_json(directory / 'stage_merge/merge_log.json', {}),
            'intermediate_model': read_json(directory / 'stage_merge/intermediate_model.json', {}),
            'sources': read_json(directory / 'sources.json', {}),
            'template': text('template.yaml'), 'report': text('report.md'),
            'ontology': text('ontology.ttl'),
            'validation': read_json(directory / 'validation_report.json', {}),
            'extraction': read_json(directory / 'stage_extract/extraction_result.json'),
            'instances': read_json(directory / 'stage_instances/instances.json')}
    result['display_labels'] = display_metadata(result, read_json(directory / 'display_labels.json'))
    return result


def translation_client(prefs, payload):
    from .cli import get_api_key
    from .llm import LLMClient, PROVIDERS
    provider = payload.get('provider') or prefs.get('provider', 'deepseek')
    if provider not in PROVIDERS:raise ValueError('不支持此翻译服务商。')
    key = payload.get('api_key') or get_api_key()[0]
    return LLMClient(provider, payload.get('model') or prefs.get('model', 'deepseek-v4-pro'), key,
                     cache_dir=Path(__file__).resolve().parent.parent / '.cache', use_cache=True)


def create_router(get_results, get_runs, get_prefs) -> APIRouter:
    router = APIRouter()
    translation_lock = threading.Lock()

    @router.post('/api/localize/{run_id}')
    def localize(run_id: str, request: Request, payload: dict | None = None):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            raise HTTPException(403, '只允许从本机工作台补齐中文。')
        directory = resolve_run(run_id, get_results(), get_runs())
        if any(r.get('state') == 'running' for r in get_runs().values()):
            raise HTTPException(409, '请等待当前构建完成后再补齐中文。')
        if not translation_lock.acquire(blocking=False):
            raise HTTPException(409, '正在补齐中文，请稍后重试。')
        try:
            result = load_result(run_id, get_results(), get_runs())
            saved = read_json(directory / 'display_labels.json')
            if not result['display_labels']['missing_count']:return result['display_labels']
            translated = complete_display_labels(result, translation_client(get_prefs(), payload or {}), saved)
            target = directory / 'display_labels.json'
            if target.exists():shutil.copy2(target, directory / ('display_labels.backup-' + uuid.uuid4().hex[:8] + '.json'))
            temporary = directory / ('.display_labels-' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps(translated, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            return translated
        except HTTPException:raise
        except Exception:
            raise HTTPException(502, '中文补齐未完成，请重试或检查模型配置；原结果保持不变。') from None
        finally:translation_lock.release()

    @router.get('/api/ui-config')
    def ui_config():
        prefs = get_prefs()
        return {'provider': prefs.get('provider', 'bit'),
                'model': prefs.get('model', 'deepseek-v4-flash'),
                'fonts_available': (FONT_ROOT / FONT_FILES['sans']).is_file()}

    @router.get('/api/runs/active')
    def active_runs():
        return {'runs': [{'run_id': k, 'state': v['state']} for k, v in get_runs().items() if v.get('state') == 'running']}

    @router.delete('/api/history/{directory}')
    def delete_history(directory: str, request: Request):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            raise HTTPException(403, '只允许从本机工作台删除任务。')
        p = resolve_run(directory, get_results(), get_runs())
        rid = identifier(p)
        for key, rec in list(get_runs().items()):
            if (key == rid or rec.get('output_dir') == str(p)) and rec.get('state') == 'running':
                raise HTTPException(409, '正在构建的任务暂时不能删除。')
        trash = get_results() / '.trash'
        trash.mkdir(exist_ok=True)
        target = trash / p.name
        if target.exists():
            target = trash / (p.name + '-' + uuid.uuid4().hex[:8])
        try:
            p.rename(target)
        except FileNotFoundError:
            raise HTTPException(404, '该任务已被删除。') from None
        for key, rec in list(get_runs().items()):
            if key == rid or rec.get('output_dir') == str(p):
                get_runs().pop(key, None)
        return {'deleted': True, 'run_id': rid}

    @router.get('/studio-fonts.css')
    def font_css():
        # Personal local use only. Font binaries are read from the installed app,
        # never copied into this repository or included in exports.
        rules = []
        for key, filename in FONT_FILES.items():
            if (FONT_ROOT / filename).is_file():
                family = 'anthropic-serif' if key == 'serif' else 'anthropic-sans'
                style = 'italic' if key.endswith('italic') else 'normal'
                rules.append(f'@font-face{{font-family:"{family}";src:url("/api/ui-fonts/{key}") format("truetype");font-weight:300 800;font-style:{style};font-display:swap;}}')
        return Response('\n'.join(rules), media_type='text/css')

    @router.get('/api/ui-fonts/{font}')
    def font_asset(font: str):
        filename = FONT_FILES.get(font)
        if not filename or not (FONT_ROOT / filename).is_file():
            raise HTTPException(404, '本机没有此字体。')
        return FileResponse(FONT_ROOT / filename, media_type='font/ttf', headers={'Cache-Control': 'private, max-age=86400'})

    @router.get('/api/download/{run_id}/{name}')
    def download(run_id: str, name: str):
        directory = resolve_run(run_id, get_results(), get_runs())
        if name == 'result.json':
            return JSONResponse(load_result(run_id, get_results(), get_runs()), headers={'Content-Disposition': 'attachment; filename="result.json"'})
        files = {'ontology.ttl': 'ontology.ttl', 'ontology.owl': 'ontology.owl',
                 'template.yaml': 'template.yaml',
                 'report.md': 'report.md', 'instances.json': 'stage_instances/instances.json'}
        if name not in files or not (directory / files[name]).is_file():
            raise HTTPException(404, '当前任务没有这项产物。')
        return FileResponse(directory / files[name], filename=name)

    return router
