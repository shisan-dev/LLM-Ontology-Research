"""Direct-LLM instance extraction, separate from CQ/TBox generation."""
from __future__ import annotations

from pathlib import Path
from pydantic import ValidationError
from . import prompts
from .generation import _call_with_retries
from .llm import LLMClient
from .schema import ExtractionResult, ExtractedInstance, ExtractedRelation, ExtractedAttribute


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
        original = prompts.EXTRACT_PROMPT.format(
            ontology_summary=ontology_summary, text=text)
        if attempt == 1:
            return original
        # 重试仍执行实例抽取，保留本体与 entities/relations 契约。
        return (original + "\n\n上一次输出未通过校验，请修正以下错误：\n"
                + "\n".join(errors) + "\n上一次输出：\n" + previous
                + "\n再次输出包含 entities 和 relations 的 JSON 对象，不要输出本体片段。")

    def validate_payload(raw):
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
        if not isinstance(entities_raw, list) or not isinstance(relations_raw, list):
            return None, ["entities 和 relations 必须是 JSON 数组。"]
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
            if not isinstance(attrs_raw, list):
                errors.append(f"entities[{i}].attributes 必须是 JSON 数组")
                continue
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

    def validate(raw):
        try:
            return validate_payload(raw)
        except ValidationError as exc:
            # Pydantic 字段错误交给已有的有界反馈重试，不逃逸成阶段异常。
            return None, [f"字段 {' -> '.join(map(str, e['loc']))}：{e['msg']}"
                          for e in exc.errors(include_url=False, include_input=False)]

    result, history = _call_with_retries(client, build, validate,
                                         out_dir, base, retries)
    return result
