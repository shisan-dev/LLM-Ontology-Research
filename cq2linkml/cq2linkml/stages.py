"""环节实现：CQ 生成（阶段 1）与逐条 TBox 片段生成（阶段 2）。

升级（相对旧版本）：
  - CQ 输出结构化对象（带 evidence_ids、answerability）
  - TBox 片段生成时传入原文段落实体
  - 新增 evidence 验证
"""
from __future__ import annotations

import json
from pathlib import Path

from . import prompts
from .llm import LLMClient
from .schema import (TBoxFragment, CQItem, check_fragment_semantics,
                     parse_cq_item_list, parse_fragment,
                     ExtractionResult, ExtractedInstance, ExtractedRelation,
                     ExtractedAttribute)
from .sources import SourceDocument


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


# ---------------------------------------------------------------------------
# 阶段 1：领域文本 -> CQ 列表（结构化）
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# 阶段 2：逐条 CQ -> TBox 片段（无记忆、独立生成, 带证据）
# ---------------------------------------------------------------------------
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
        _write(cq_dir / "meta.json",
               json.dumps({"question": cq.question, "cq_id": cq.cq_id,
                           "evidence_ids": cq.evidence_ids,
                           "attempts": history},
                          ensure_ascii=False, indent=2))
        fragments.append(frag)
    return fragments


# ---------------------------------------------------------------------------
# 阶段 5：实例抽取（直接 LLM 抽取适配器）
# ---------------------------------------------------------------------------
def _build_ontology_summary(im) -> str:
    """将 IntermediateModel 浓缩为 LLM 可读的摘要。"""
    lines = ["类及属性："]
    for cls in im.classes:
        lines.append(f"  {cls.id}: {cls.definition}")
        # 收集此类的数据属性和对象属性
        data_attrs = [dp for dp in im.data_properties if dp.domain == cls.id]
        obj_attrs = [op for op in im.object_properties if op.domain == cls.id]
        for dp in data_attrs:
            lines.append(f"    - 数据属性 {dp.id}: {dp.datatype}")
        for op in obj_attrs:
            inv = ""
            if op.inverse_of:
                inv = f" (逆属性: {op.range}.{op.inverse_of})"
            lines.append(f"    - 对象属性 {op.id} -> {op.range}{inv}")
    return "\n".join(lines)


def extract_instances_direct_llm(
    client: LLMClient, text: str, im, out_dir: Path, retries: int = 2,
) -> ExtractionResult:
    """使用直接 LLM 调用从文本中抽取实例。"""
    ontology_summary = _build_ontology_summary(im)
    base = "extract"

    def build(attempt, previous, errors):
        if attempt == 1:
            return prompts.EXTRACT_PROMPT.format(
                ontology_summary=ontology_summary, text=text)
        return prompts.TBOX_RETRY_PROMPT.replace(
            "{cq}", "抽取实例和关系") \
            .replace("{segments_text}", text) \
            .replace("{previous}", previous) \
            .replace("{errors}", "\n".join(errors))

    def validate(raw):
        import json
        errors = []
        try:
            # 尝试解析 JSON
            # 去掉围栏
            import re as _re
            t = raw.strip()
            t = _re.sub(r"^```[a-zA-Z]*\s*|```$", "", t, flags=_re.MULTILINE).strip()
            start, end = t.find("{"), t.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return None, ["找不到 JSON 对象（没有成对的花括号）。"]
            obj = json.loads(t[start:end + 1])
        except json.JSONDecodeError as e:
            return None, [f"JSON 语法错误：{e.msg}"]
        # 验证 entities
        entities_raw = obj.get("entities", [])
        relations_raw = obj.get("relations", [])
        if not entities_raw:
            return None, ["entities 数组为空，至少要抽取一个实体。"]
        entities = []
        for i, e_raw in enumerate(entities_raw):
            if not isinstance(e_raw, dict):
                errors.append(f"entities[{i}] 不是对象")
                continue
            eid = e_raw.get("entity_id", "")
            if not eid:
                errors.append(f"entities[{i}] 缺少 entity_id")
                continue
            attrs_raw = e_raw.get("attributes", [])
            attrs = []
            for j, a_raw in enumerate(attrs_raw):
                if not isinstance(a_raw, dict):
                    errors.append(f"entities[{i}].attributes[{j}] 不是对象")
                    continue
                a_name = a_raw.get("attr_name", "")
                if not a_name:
                    errors.append(f"entities[{i}].attributes[{j}] 缺少 attr_name")
                    continue
                attrs.append(ExtractedAttribute(
                    attr_name=a_name,
                    value=a_raw.get("value", ""),
                    property_type=a_raw.get("property_type", "data"),
                    range_class=a_raw.get("range_class", ""),
                    target_id=a_raw.get("target_id", ""),
                    evidence_quote=a_raw.get("evidence_quote", ""),
                ))
            entities.append(ExtractedInstance(
                entity_id=eid,
                class_name=e_raw.get("class_name", ""),
                label=e_raw.get("label", ""),
                attributes=attrs,
                evidence_quote=e_raw.get("evidence_quote", ""),
            ))
        relations = []
        for i, r_raw in enumerate(relations_raw):
            if not isinstance(r_raw, dict):
                errors.append(f"relations[{i}] 不是对象")
                continue
            sid = r_raw.get("source_id", "")
            if not sid:
                errors.append(f"relations[{i}] 缺少 source_id")
                continue
            relations.append(ExtractedRelation(
                source_id=sid,
                source_class=r_raw.get("source_class", ""),
                property_name=r_raw.get("property_name", ""),
                target_id=r_raw.get("target_id", ""),
                target_class=r_raw.get("target_class", ""),
                evidence_quote=r_raw.get("evidence_quote", ""),
            ))
        if errors:
            return None, errors
        return ExtractionResult(
            entities=entities, relations=relations,
            extraction_backend="direct_llm",
        ), []

    result, history = _call_with_retries(client, build, validate,
                                         out_dir, base, retries)
    return result
