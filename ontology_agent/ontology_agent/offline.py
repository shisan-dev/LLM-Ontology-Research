"""Deterministic offline fixture replay for the V2.0-style build pipeline."""
from __future__ import annotations

import re
from pathlib import Path

from .llm import LLMError

STAGE_RE = re.compile(r"\[STAGE:([0-9]+-[a-z]+)\]")


class FakeLLM:
    """Reads pre-recorded stage responses from a directory without network calls.

    File resolution order for ``stage`` (e.g. ``01-cq``, ``03-generate``, ``04-repair``)
    on call count ``n``:
      1. ``<stage>_attempt<n>.json`` / ``.txt``
      2. ``<stage>_round<round>.json`` / ``.txt`` (for 04-repair)
      3. ``<stage>.json`` / ``.txt``
    """

    def __init__(self, fixture_dir: Path):
        self.dir = Path(fixture_dir)
        self.counters: dict[str, int] = {}
        self.repair_round = 0
        self.last_served_model = "fake-palantir-model"

    def complete(self, prompt: str, **_kw) -> tuple[str, dict]:
        m = STAGE_RE.search(prompt)
        if not m:
            raise LLMError("FakeLLM 无法从 prompt 中识别 [STAGE:...] 标记")
        stage = m.group(1)
        if stage == "04-repair":
            # Detect a new repair round if previous error feedback isn't appended
            if "上次输出" not in prompt:
                self.repair_round += 1
        n = self.counters.get(stage, 0) + 1
        self.counters[stage] = n

        candidates: list[str] = [f"{stage}_attempt{n}"]
        if stage == "04-repair":
            candidates.append(f"{stage}-{self.repair_round}_attempt{n}")
            candidates.append(f"{stage}-{self.repair_round}")
        candidates.append(stage)

        for stem in candidates:
            for ext in (".json", ".txt"):
                path = self.dir / f"{stem}{ext}"
                if path.exists():
                    return path.read_text(encoding="utf-8"), {
                        "cache_hit": False,
                        "served_model": "fake-palantir-model",
                        "usage": {"total_tokens": 0},
                    }
        raise LLMError(f"FakeLLM 缺少阶段 {stage} 的响应文件（目录：{self.dir}，尝试：{candidates}）")
