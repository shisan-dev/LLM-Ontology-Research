"""Bounded model retries and per-attempt prompt/response artifacts."""
from __future__ import annotations

import json
from pathlib import Path
from .llm import LLMClient


class GenerationFailed(RuntimeError):
    """重试耗尽仍未通过校验。"""


def _write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _call_with_retries(client: LLMClient, build_prompt, validate,
                       out_dir: Path, base: str, retries: int) -> tuple[object, list[dict]]:
    """build_prompt(attempt, previous, errors) -> prompt；validate(raw) -> (parsed, errors)。

    返回 (最终 parsed 对象, 每轮记录列表)。"""
    history: list[dict] = []
    previous, errors = "", []
    for attempt in range(1, retries + 2):  # 首发 + retries 次重试
        prompt = build_prompt(attempt, previous, errors)
        _write(out_dir / f"{base}_prompt_{attempt}.txt", prompt)
        raw, meta = client.complete(prompt)
        _write(out_dir / f"{base}_response_{attempt}.txt", raw)
        parsed, errors = validate(raw)
        history.append({"attempt": attempt, "cache_hit": meta.get("cache_hit"),
                         "served_model": meta.get("served_model"),
                         "errors": errors})
        if parsed is not None and not errors:
            if isinstance(parsed, list):          # 阶段一返回 list[CQItem]
                payload = [x.model_dump() if hasattr(x, "model_dump") else x
                           for x in parsed]
            elif hasattr(parsed, "model_dump"):
                payload = parsed.model_dump()
            else:
                payload = parsed
            _write(out_dir / f"{base}_ok.json",
                   json.dumps(payload, ensure_ascii=False, indent=2))
            return parsed, history
        previous = raw
    raise GenerationFailed(
        f"{base}：重试 {retries} 次后仍未通过校验。最后错误：\n" + "\n".join(errors))
