"""Deterministic fixture replay for explicitly selected offline smoke runs."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .llm import LLMError

TBOX_SEGMENT_RE = re.compile(r"^\[S\d+\]$", re.MULTILINE)


class FakeLLM:
    """按调用顺序读预置响应文件，不烧钱。

    目录约定：
      <dir>/cq_gen.txt     阶段一（CQ 生成）的 JSON 数组（新格式为对象数组）
      <dir>/cq_NNN.json    第 N 条 CQ 的 TBox 片段（新格式，推荐）
      <dir>/cq_NNN.txt     同上（旧格式，向后兼容）

    重试时会依次尝试 cq_NNN_retryN.<ext>、再回退到 cq_NNN.<ext>，
    因此只放一份响应也能把 3 次重试全部服务完。
    """

    def __init__(self, response_dir: Path):
        self.dir = response_dir
        self.counters: dict[str, int] = {}
        self.last_served_model = "fake-model"
        self._questions: list[str] | None = None

    def _load_questions(self) -> list[str]:
        if self._questions is None:
            gen = self.dir / "cq_gen.txt"
            if not gen.exists():
                raise LLMError(f"假 LLM 缺少阶段一响应文件：{gen}")
            arr = json.loads(gen.read_text(encoding="utf-8"))
            self._questions = [
                x["question"] if isinstance(x, dict) else str(x) for x in arr]
        return self._questions

    def complete(self, prompt: str, **_kw) -> tuple[str, dict]:
        if TBOX_SEGMENT_RE.search(prompt):             # 阶段二：TBox 片段
            base = None
            for i, question in enumerate(self._load_questions(), 1):
                if question and question in prompt:
                    base = f"cq_{i:03d}"
                    break
            if base is None:
                raise LLMError(
                    "假 LLM：无法从 prompt 中识别当前 CQ"
                    "（提示词里没找到任何一条 CQ 原文，检查 cq_gen.txt 与 TBOX 提示词是否一致）。")
            exts = (".json", ".txt")
        else:                                          # 阶段一：CQ 生成
            base = "cq_gen"
            exts = (".txt", ".json")

        n = self.counters.get(base, 0) + 1
        self.counters[base] = n
        stems = [f"{base}_retry{n}", base] if n > 1 else [base]
        for stem in stems:
            for ext in exts:
                f = self.dir / f"{stem}{ext}"
                if f.exists():
                    return f.read_text(encoding="utf-8"), {
                        "cache_hit": False, "served_model": "fake-model"}
        raise LLMError(
            f"假 LLM 响应文件不存在：{self.dir}/{base}{'' if n == 1 else f'[_retry{n}]'}"
            f"。当前已尝试 {exts}。")
