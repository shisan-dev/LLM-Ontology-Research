"""Evidence-aware CQ and independent TBox fragment generation."""
from __future__ import annotations

import json
from pathlib import Path
from . import prompts
from .generation import GenerationFailed as GenerationFailed, _call_with_retries, _write
from .extraction import extract_instances_direct_llm as extract_instances_direct_llm
from .llm import LLMClient
from .schema import TBoxFragment, CQItem, check_fragment_semantics, parse_cq_item_list, parse_fragment
from .sources import SourceDocument


def generate_cqs(client: LLMClient, text: str, n_cqs: int,
                 out_dir: Path, retries: int = 3) -> list[CQItem]:
    def build(attempt, previous, errors):
        if attempt == 1:
            return prompts.CQ_PROMPT.format(n=n_cqs, text=text)
        return prompts.CQ_RETRY_PROMPT.format(
            text=text, previous=previous, errors="\n".join(errors))

    def validate(raw):
        return parse_cq_item_list(raw)

    items, _ = _call_with_retries(client, build, validate,
                                  out_dir, "cq_gen", retries)
    # 补 cq_id
    for i, item in enumerate(items, 1):
        item.cq_id = f"CQ-{i:03d}"
    _write(out_dir / "cqs.json",
           json.dumps([i.model_dump() for i in items],
                      ensure_ascii=False, indent=2))
    return items


def generate_fragments(client: LLMClient, cqs: list[CQItem],
                       source_doc: SourceDocument,
                       out_dir: Path, retries: int = 3) -> list[TBoxFragment]:
    """生成 TBox 片段，每个 CQ 独立调用 LLM，传入证据段落。"""
    # 构建段落实体文本
    segments_text = ""
    for seg in source_doc.segments:
        segments_text += f"\n---\n[{seg.segment_id}]\n{seg.content}\n"

    fragments: list[TBoxFragment] = []
    for i, cq in enumerate(cqs, 1):
        base = f"cq_{i:03d}"
        cq_dir = out_dir / base
        _write(cq_dir / "question.txt", cq.question)
        _write(cq_dir / "evidence_ids.json",
               json.dumps(cq.evidence_ids, ensure_ascii=False, indent=2))

        def build(attempt, previous, errors, _cq=cq, _st=segments_text):
            if attempt == 1:
                return prompts.TBOX_PROMPT.format(cq=_cq.question, segments_text=_st)
            return prompts.TBOX_RETRY_PROMPT.format(
                cq=_cq.question, previous=previous,
                errors="\n".join(errors), segments_text=_st)

        def validate(raw):
            frag, errs = parse_fragment(raw)
            if frag is not None and not errs:
                errs = check_fragment_semantics(frag)
            return frag, errs

        frag, history = _call_with_retries(client, build, validate,
                                           cq_dir, "tbox", retries)
        # 本路径按 CQ 逐条生成，调用方明确知道片段只属于该 CQ。
        frag.source_cq_id = cq.cq_id
        _write(cq_dir / "meta.json",
               json.dumps({"question": cq.question, "cq_id": cq.cq_id,
                           "evidence_ids": cq.evidence_ids,
                           "attempts": history},
                          ensure_ascii=False, indent=2))
        fragments.append(frag)
    return fragments
