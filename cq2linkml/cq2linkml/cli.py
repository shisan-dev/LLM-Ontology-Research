"""Command-line arguments and compatibility exports for cq2linkml.

Use `python -m cq2linkml` or the installed `cq2linkml` command.
Execution is shared with Studio through pipeline.run; explicit offline replay
uses bundled sample responses and never represents live-model acceptance.
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import get_api_key as get_api_key, read_prefs as read_prefs
from .offline import FakeLLM as FakeLLM
from .pipeline import run as run
from .llm import PROVIDERS, LLMError
from .generation import GenerationFailed


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="cq2linkml",
        description="领域文本 -> 带证据的 CQ -> 逐条 TBox -> 统一中间模型 -> OWL + LinkML 模板 + 分层验收")
    p.add_argument("input", help="领域文本文件（UTF-8）")
    p.add_argument("--output", help="输出目录（默认 api-results/<时间戳>-cq2linkml）")
    p.add_argument("--n-cqs", type=int, default=6, help="生成 CQ 数量（默认 6）")
    p.add_argument("--retries", type=int, default=3, help="校验失败回喂重试次数")
    p.add_argument("--tbox-strategy", choices=['per-cq', 'coverage', 'coverage-no-repair', 'coverage-v2-full'],
                   default='per-cq', help="TBox 策略（默认逐 CQ；coverage 为实验性需求驱动生成）")
    for flag in ('relation_requirements', 'decision_audit', 'candidate_reopen', 'taxonomy', 'targeted_repair'):
        p.add_argument('--coverage-v2-no-' + flag.replace('_', '-'),
                       dest='coverage_v2_' + flag, action='store_false', default=True,
                       help='关闭 Coverage V2 ' + flag)
    p.add_argument('--coverage-v2-repair-rounds', type=int, choices=range(3), default=2)
    p.add_argument('--coverage-v2-max-attempts', type=int, choices=range(1, 13), default=12)
    p.add_argument('--coverage-v2-token-budget', type=int, default=140000)
    p.add_argument("--provider", choices=list(PROVIDERS), help="覆盖平台")
    p.add_argument("--model", help="覆盖模型名")
    p.add_argument("--no-cache", action="store_true", help="禁用磁盘缓存（会重复计费）")
    p.add_argument("--max-input-chars", type=int, default=50000)
    p.add_argument("--grounding", help="接地前缀列表，如 MESH,NCIT（可选）")
    p.add_argument("--template-name", default=None, help="模板名（默认 cq2linkml_domain）")
    p.add_argument("--template-id", default=None, help="模板标题")
    p.add_argument("--offline-response", help="假 LLM 响应目录（冒烟测试，不调 API）")
    args = p.parse_args(argv)
    try:
        run(args)
    except (LLMError, GenerationFailed, OSError, json.JSONDecodeError) as e:
        print("运行停止：" + str(e), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
