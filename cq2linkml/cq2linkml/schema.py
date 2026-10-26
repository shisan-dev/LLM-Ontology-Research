"""升级版受限输出 schema + 解析/校验/回喂重试的通用机制。

改动（相对旧版本）：
  - CQ 附带 evidence_ids 和 answerability
  - TBoxFragment 附带证据引用和建模决策分类
  - 新增无证据的 query-only 类标记
  - 新增结构化中间模型 IntermediateModel 用于统一导出
  - 旧版本 parse_cq_list 仍保留

pydantic v2 负责结构校验；
错误信息结构化收集后回喂给 LLM 重试。
"""
from __future__ import annotations

import json
import re

from pydantic import BaseModel, Field, ValidationError, field_validator


# ---------------------------------------------------------------------------
# CQ 结构化模型（带证据）
# ---------------------------------------------------------------------------
class CQItem(BaseModel):
    """单条能力问题，附带原文证据引用。"""
    cq_id: str = ""
    question: str
    evidence_ids: list[str] = Field(default_factory=list)
    answerability: str = "answerable"
    # answerability 取值：answerable / partially_answerable / unanswerable_from_material


# ---------------------------------------------------------------------------
# 受限输出模型（TBox 片段）
# ---------------------------------------------------------------------------
class AttributeDef(BaseModel):
    name: str = Field(pattern=r"^[a-z][A-Za-z0-9]*$",
                      description="camelCase 属性名（英文标识符）")
    range: str = Field(min_length=1)
    description: str = ""
    label_zh: str = ""  # 中文简称标签，如"借阅日期"；留空则用 name
    multivalued: bool = False
    evidence_quote: str = ""  # 原文支持证据
    evidence_items: list[EvidenceItem] = Field(default_factory=list, description="逐条证据记录（引用+来源绑定）")
    # 建模决策分类：
    #   "explicit"  - 原文明确支持
    #   "modeling_choice" - 建模选择
    #   "derived"   - 从已有声明推导
    #   "unconfirmed" - 待确认
    decision_type: str = "explicit"


class InverseDef(BaseModel):
    """逆关系表达。"""
    property_name: str = ""  # 对应哪个属性
    inverse_range: str = ""
    evidence_quote: str = ""


class ConstraintDef(BaseModel):
    """约束（唯一性、基数等）。"""
    element: str = ""  # 类.属性
    constraint: str = ""
    evidence_quote: str = ""
    support_status: str = "explicit"  # explicit / derived / unconfirmed


class ClassDef(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Za-z0-9]*$",
                       description="PascalCase 类名（英文标识符）")
    description: str
    label_zh: str = ""  # 中文简称标签，如"读者"；留空则用 name 作为 label
    attributes: list[AttributeDef] = Field(default_factory=list)
    inverse_relations: list[InverseDef] = Field(default_factory=list)
    constraints: list[ConstraintDef] = Field(default_factory=list)
    is_query_only: bool = False  # True = 仅为表达查询引入的类，非领域实体


class EvidenceItem(BaseModel):
    """一条证据记录：原文引用与来源绑定。"""
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    source_cq_id: str = ""


class SubclassDef(BaseModel):
    """Explicit child -> parent axiom; identifiers are never translated."""
    child: str = Field(min_length=1)
    parent: str = Field(min_length=1)
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    source_cq_ids: list[str] = Field(default_factory=list)
    # merge 时按片段在输入列表中的位置生成（1-based）。它不是 CQ ID，输入值会被忽略。
    source_fragment_indexes: list[int] = Field(default_factory=list)


class UnresolvedItem(BaseModel):
    """待确认项"""
    element: str = ""
    reason: str = ""
    candidates: list[str] = Field(default_factory=list)


class TBoxFragment(BaseModel):
    """单条 CQ 生成的 TBox 片段（升级版）。

    competency_question 保留以便兼容旧校验工具。
    新增 evidence_id 跟踪每个片段原文来源。
    """
    competency_question: str
    evidence_id: list[str] = Field(default_factory=list)  # 此片段的证据来源段落 ID
    # 调用方在明确知道本片段只属于某条输入 CQ 时赋值；全局草稿或跨 CQ 补丁留空。
    # 模型输出中的同名字段会被清空，不能据此伪造 CQ 来源。
    source_cq_id: str = ""
    classes: list[ClassDef] = Field(min_length=1)
    unresolved: list[UnresolvedItem] = Field(default_factory=list)
    subclasses: list[SubclassDef] = Field(default_factory=list)

    @field_validator("source_cq_id", mode="before")
    @classmethod
    def _discard_untrusted_cq_id(cls, value):
        return ""


# ---------------------------------------------------------------------------
# 实例抽取结果（阶段 5：实体抽取）
# ---------------------------------------------------------------------------
class ExtractedInstance(BaseModel):
    """从文本中抽取的一个实体实例。"""
    entity_id: str = Field(description="实例标识符，如 D001、T001", pattern=r"^[A-Z][A-Za-z0-9]*$")
    class_name: str = Field(description="所属类名，如 Device、Technician")
    label: str = ""
    attributes: list['ExtractedAttribute'] = Field(default_factory=list)
    evidence_quote: str = ""  # 原文证据

class ExtractedAttribute(BaseModel):
    """实例的一个属性值。"""
    attr_name: str = Field(pattern=r"^[a-z][A-Za-z0-9]*$")
    value: str = ""

    @field_validator("value", mode="before")
    @classmethod
    def preserve_scalar_value(cls, value):
        # LLM JSON often uses native numbers/booleans. Preserve their JSON literal
        # instead of rejecting the whole extraction; containers remain invalid.
        if isinstance(value, (int, float, bool)):
            return json.dumps(value, allow_nan=False)
        return value

    property_type: str = "data"  # "data" 或 "object"（对象属性指向另一实例）
    range_class: str = ""  # 当 property_type="object" 时，目标类名
    target_id: str = ""    # 当 property_type="object" 时，目标实例 ID
    evidence_quote: str = ""

class ExtractedRelation(BaseModel):
    """实例之间的关系。"""
    source_id: str = ""
    source_class: str = ""
    property_name: str = ""
    target_id: str = ""
    target_class: str = ""
    evidence_quote: str = ""

class ExtractionResult(BaseModel):
    """一次实例抽取的完整结果。"""
    entities: list[ExtractedInstance] = Field(default_factory=list)
    relations: list[ExtractedRelation] = Field(default_factory=list)
    extraction_backend: str = "direct_llm"  # "direct_llm" | "ontogpt"
    unresolved: list[str] = Field(default_factory=list)
class BilingualLabels(BaseModel):
    """双语标签字段组（可选）。所有字段默认为 ""，向后兼容。"""
    label_en: str = ""
    definition_en: str = ""
    label_zh: str = ""
    definition_zh: str = ""


class IClass(BaseModel):
    """中间模型：类"""
    id: str = ""
    label: str = ""
    definition: str = ""
    aliases: list[str] = Field(default_factory=list)
    source_cq_ids: list[str] = Field(default_factory=list)
    source_fragment_indexes: list[int] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    is_query_only: bool = False
    bilingual: BilingualLabels = Field(default_factory=BilingualLabels)


class IObjectProperty(BaseModel):
    """中间模型：对象属性"""
    id: str = ""
    label: str = ""
    domain: str = ""
    range: str = ""
    inverse_of: str = ""  # range 类中的逆属性局部名；身份由 (range, inverse_of) 解析
    source_cq_ids: list[str] = Field(default_factory=list)
    source_fragment_indexes: list[int] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    decision_type: str = "explicit"
    bilingual: BilingualLabels = Field(default_factory=BilingualLabels)


class IDataProperty(BaseModel):
    """中间模型：数据属性"""
    id: str = ""
    label: str = ""
    domain: str = ""
    datatype: str = "string"
    source_cq_ids: list[str] = Field(default_factory=list)
    source_fragment_indexes: list[int] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    decision_type: str = "explicit"
    bilingual: BilingualLabels = Field(default_factory=BilingualLabels)


class IConstraint(BaseModel):
    """中间模型：约束"""
    element: str = ""
    constraint: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ""
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    support_status: str = "explicit"


class IUnresolved(BaseModel):
    """中间模型：待确认"""
    element: str = ""
    reason: str = ""
    candidates: list[str] = Field(default_factory=list)
    conflict_type: str = ""
    sources: list[list[str]] = Field(default_factory=list)
    fragment_indexes: list[int] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class IntermediateModel(BaseModel):
    """统一中间模型——所有后续导出的唯一来源。"""
    classes: list[IClass] = Field(default_factory=list)
    object_properties: list[IObjectProperty] = Field(default_factory=list)
    data_properties: list[IDataProperty] = Field(default_factory=list)
    constraints: list[IConstraint] = Field(default_factory=list)
    unresolved: list[IUnresolved] = Field(default_factory=list)
    subclasses: list[SubclassDef] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# JSON 提取与校验（保持与旧版本兼容）
# ---------------------------------------------------------------------------
_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)


def extract_json(text: str) -> str:
    """剥掉 markdown 围栏、截取首个 { 到末个 } 之间的内容。"""
    t = text.strip()
    t = _FENCE_RE.sub("", t).strip()
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("输出里找不到 JSON 对象（没有成对的花括号）。")
    return t[start:end + 1]


def parse_fragment(text: str) -> tuple[TBoxFragment | None, list[str]]:
    """LLM 原始输出 -> (TBoxFragment | None, 错误列表)。"""
    errors: list[str] = []
    try:
        obj = json.loads(extract_json(text))
    except json.JSONDecodeError as e:
        return None, [f"JSON 语法错误：{e.msg}（第 {e.lineno} 行第 {e.colno} 列附近）"]
    try:
        return TBoxFragment(**obj), []
    except ValidationError as e:
        for err in e.errors():
            loc = " -> ".join(str(x) for x in err["loc"]) or "<root>"
            errors.append(f"字段 {loc}：{err['msg']}")
        return None, errors


def parse_cq_list(text: str, expected: int) -> tuple[list[str], list[str]]:
    """CQ 阶段：JSON 数组 -> CQ 列表（保留旧接口）。"""
    t = text.strip()
    t = _FENCE_RE.sub("", t).strip()
    start, end = t.find("["), t.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return [], ["输出里找不到 JSON 数组（CQ 阶段要求输出字符串数组）。"]
    try:
        arr = json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        return [], [f"JSON 语法错误：{e.msg}"]
    if not isinstance(arr, list) or not arr or not all(isinstance(x, str) and x.strip() for x in arr):
        return [], ["JSON 数组必须非空且每个元素是字符串（一条 CQ）。"]
    if len(arr) != expected:
        return arr, []
    return arr, []


# ---------------------------------------------------------------------------
# 语义级检查
# ---------------------------------------------------------------------------
PRIMITIVES = {"string", "integer", "float", "boolean", "double", "date"}


def check_fragment_semantics(frag: TBoxFragment) -> list[str]:
    """片段内语义检查（pydantic 之后的补充）。

    使用限定名 'ClassName.propertyName' 检测重复，允许不同类拥有同名属性。
    同一类内同名属性仍被检测（同一属性重复定义属于错误）。
    """
    errors: list[str] = []
    seen_attrs: set[str] = set()
    for cls in frag.classes:
        for attr in cls.attributes:
            qname = f"{cls.name}.{attr.name}"
            if qname in seen_attrs:
                errors.append(f"属性 {qname} 在片段内重复定义。")
            seen_attrs.add(qname)
    return errors


def parse_cq_item_list(text: str) -> tuple[list[CQItem] | None, list[str]]:
    """新版 CQ 解析：JSON 数组 of CQItem 对象。"""
    t = text.strip()
    t = _FENCE_RE.sub("", t).strip()
    start, end = t.find("["), t.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return None, ["输出里找不到 JSON 数组。"]
    try:
        arr = json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        return None, [f"JSON 语法错误：{e.msg}"]
    if not isinstance(arr, list) or not arr:
        return None, ["JSON 数组必须非空。"]
    items: list[CQItem] = []
    errors: list[str] = []
    for i, item in enumerate(arr):
        if not isinstance(item, dict):
            errors.append(
                f"[{i}] 期望对象，收到 {type(item).__name__}；每条 CQ 必须是含 "
                "question / evidence_ids / answerability 的对象（旧版纯字符串数组已被取代）。")
            continue
        try:
            items.append(CQItem(**item))
        except ValidationError as e:
            for err in e.errors():
                errors.append(f"[{i}] {err['msg']}")
    if errors:
        return None, errors
    return items, []
