"""Layer 1 — Canonical Palantir-style IR, Type System, Declarative DSL, Validator, and JSON I/O."""
from __future__ import annotations

# === Type System ===
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

SCALARS = frozenset({"string", "integer", "long", "double", "decimal",
                     "boolean", "date", "timestamp"})
NUMERIC = frozenset({"integer", "long", "double", "decimal"})
INTEGRAL = frozenset({"integer", "long"})
ORDERED = NUMERIC | {"date", "timestamp"}
PRIMARY_KEY_TYPES = frozenset({"string", "integer", "long"})

_ARRAY = re.compile(r"^array<(.+)>$")
_OBJREF = re.compile(r"^objectReference<([A-Z][A-Za-z0-9]*)>$")


class TypeSyntaxError(ValueError):
    pass


@dataclass(frozen=True)
class TypeRef:
    """Resolved type.

    kind: ``scalar`` (name = scalar), ``array`` (name = element scalar),
    ``object`` (name = ObjectType apiName), ``object_list`` (many objects).
    """
    kind: Literal["scalar", "array", "object", "object_list"]
    name: str

    def __str__(self) -> str:
        return {
            "scalar": self.name,
            "array": f"array<{self.name}>",
            "object": f"objectReference<{self.name}>",
            "object_list": f"array<objectReference<{self.name}>>",
        }[self.kind]

    @property
    def many(self) -> bool:
        return self.kind in ("array", "object_list")


def parse_property_type(text: str) -> TypeRef:
    text = (text or "").strip()
    if text in SCALARS:
        return TypeRef("scalar", text)
    m = _ARRAY.match(text)
    if m and m.group(1) in SCALARS:
        return TypeRef("array", m.group(1))
    raise TypeSyntaxError(
        f"非法属性类型 {text!r}；可用：{', '.join(sorted(SCALARS))} 或 array<标量>。")


def parse_parameter_type(text: str) -> TypeRef:
    text = (text or "").strip()
    m = _OBJREF.match(text)
    if m:
        return TypeRef("object", m.group(1))
    m = _ARRAY.match(text)
    if m:
        inner = _OBJREF.match(m.group(1))
        if inner:
            return TypeRef("object_list", inner.group(1))
    try:
        return parse_property_type(text)
    except TypeSyntaxError:
        raise TypeSyntaxError(
            f"非法参数类型 {text!r}；可用：标量、array<标量>、"
            "objectReference<对象类型> 或 array<objectReference<对象类型>>。") from None


# ---------------------------------------------------------------------------
# Value checks and coercion (used for constants, data import and parameters)
# ---------------------------------------------------------------------------
def coerce_scalar(value: Any, scalar: str) -> Any:
    """Return the canonical Python value for ``scalar`` or raise ValueError.

    Canonical forms: int, float, str (decimal kept as str to stay exact in
    JSON), bool, ISO ``YYYY-MM-DD`` for date, ISO datetime string for timestamp.
    """
    if value is None:
        raise ValueError("值为空")
    if scalar == "string":
        if isinstance(value, str):
            return value
        raise ValueError(f"期望字符串，得到 {type(value).__name__}")
    if scalar in INTEGRAL:
        if isinstance(value, bool):
            raise ValueError("期望整数，得到布尔值")
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            s = value.strip()
            if re.fullmatch(r"-?\d+", s):
                return int(s)
            if re.fullmatch(r"-?\d+\.0+", s):
                return int(s.split(".", 1)[0])
        if isinstance(value, float) and value.is_integer():
            return int(value)
        raise ValueError(f"期望整数，得到 {value!r}")
    if scalar == "double":
        if isinstance(value, bool):
            raise ValueError("期望数值，得到布尔值")
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.strip())
            except ValueError:
                pass
        raise ValueError(f"期望数值，得到 {value!r}")
    if scalar == "decimal":
        if isinstance(value, bool):
            raise ValueError("期望十进制数，得到布尔值")
        try:
            d = Decimal(str(value).strip())
        except InvalidOperation:
            raise ValueError(f"期望十进制数，得到 {value!r}") from None
        if not d.is_finite():
            raise ValueError("十进制数必须有限")
        return format(d, "f")
    if scalar == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError(f"期望布尔值，得到 {value!r}")
    if scalar == "date":
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip()).isoformat()
            except ValueError:
                pass
        raise ValueError(f"期望日期 YYYY-MM-DD，得到 {value!r}")
    if scalar == "timestamp":
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.strip()).isoformat()
            except ValueError:
                pass
        raise ValueError(f"期望 ISO 时间戳，得到 {value!r}")
    raise ValueError(f"未知标量类型 {scalar}")


def coerce_value(value: Any, t: TypeRef) -> Any:
    if t.kind == "scalar":
        return coerce_scalar(value, t.name)
    if t.kind == "array":
        if not isinstance(value, list):
            raise ValueError(f"期望数组，得到 {type(value).__name__}")
        return [coerce_scalar(v, t.name) for v in value]
    raise ValueError(f"{t} 不是可直接存储的值类型")


def value_matches(value: Any, t: TypeRef) -> bool:
    try:
        coerce_value(value, t)
        return True
    except ValueError:
        return False


def comparable(a: TypeRef, b: TypeRef) -> bool:
    """Whether two single-valued types may be compared with eq/neq."""
    if a.kind != b.kind:
        return False
    if a.kind == "object":
        return a.name == b.name
    if a.kind == "scalar":
        if a.name in NUMERIC and b.name in NUMERIC:
            return True
        return a.name == b.name
    return False


def assignable(source: TypeRef, target: TypeRef) -> bool:
    """Whether a value of ``source`` type may be written into ``target``."""
    if source == target:
        return True
    if source.kind == "scalar" and target.kind == "scalar":
        if source.name in INTEGRAL and target.name in NUMERIC:
            return True
        if source.name == "timestamp" and target.name == "date":
            return True
        if source.name in NUMERIC and target.name == "decimal":
            return True
    return False


# === Canonical IR (Pydantic v2) ===
import uuid
from typing import Annotated, Any, Literal, Union

from pydantic import (BaseModel, ConfigDict, Discriminator, Field, Tag,
                      field_validator, model_validator)
from pydantic.alias_generators import to_camel


# Naming conventions (Foundry style)
PASCAL = r"^[A-Z][A-Za-z0-9]*$"          # ObjectType / Interface
CAMEL = r"^[a-z][A-Za-z0-9]*$"           # property, link, navigation, parameter
KEBAB = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"  # ActionType, ontology, role
UPPER = r"^[A-Z][A-Z0-9_]*$"             # marking

DecisionType = Literal["explicit", "modeling_choice", "derived", "inferred", "unconfirmed"]
Status = Literal["ACTIVE", "EXPERIMENTAL", "DEPRECATED"]


class IRModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True,
                              extra="forbid")


# ---------------------------------------------------------------------------
# Provenance (compatible with cq2linkml.schema.EvidenceItem)
# ---------------------------------------------------------------------------
class EvidenceItem(IRModel):
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    source_cq_id: str = ""


class Provenanced(IRModel):
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    decision_type: DecisionType = "explicit"


# ---------------------------------------------------------------------------
# Semantic layer
# ---------------------------------------------------------------------------
class PropertyConstraints(IRModel):
    min: float | None = None
    max: float | None = None
    pattern: str | None = None
    enum: list[Any] | None = None

    @field_validator("pattern")
    @classmethod
    def _pattern_compiles(cls, v):
        if v is not None:
            import re
            if len(v) > 200:
                raise ValueError("pattern 过长（>200）")
            re.compile(v)
        return v


class PropertyDef(Provenanced):
    display_name: str = Field(min_length=1)
    description: str = ""
    data_type: str
    required: bool = False
    constraints: PropertyConstraints | None = None
    marking_ids: list[Annotated[str, Field(pattern=UPPER)]] = Field(default_factory=list)
    status: Status = "ACTIVE"

    @field_validator("constraints", mode="before")
    @classmethod
    def _coerce_empty_constraints(cls, v):
        if v == [] or v == {}:
            return None
        return v

    @field_validator("data_type")
    @classmethod
    def _type(cls, v):
        parse_property_type(v)
        return v


PropertyKey = Annotated[str, Field(pattern=CAMEL)]


class ObjectTypeDef(Provenanced):
    api_name: str = Field(pattern=PASCAL)
    display_name: str = Field(min_length=1)
    plural_display_name: str = ""
    description: str = ""
    primary_key: str
    title_property: str
    status: Status = "ACTIVE"
    rid: str = ""
    properties: dict[PropertyKey, PropertyDef]
    implements_interfaces: list[str] = Field(default_factory=list)
    marking_ids: list[Annotated[str, Field(pattern=UPPER)]] = Field(default_factory=list)


class InterfaceTypeDef(Provenanced):
    api_name: str = Field(pattern=PASCAL)
    display_name: str = Field(min_length=1)
    description: str = ""
    rid: str = ""
    properties: dict[PropertyKey, PropertyDef] = Field(default_factory=dict)
    extends_interfaces: list[str] = Field(default_factory=list)


Cardinality = Literal["ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_MANY"]


class LinkTypeDef(Provenanced):
    """Directed link definition. Links carry no properties.

    ``ONE_TO_MANY``: one source object relates to many target objects.
    ``forward_name`` navigates source -> target(s); ``reverse_name``
    navigates target -> source(s). For one-to-one / one-to-many links,
    ``foreign_key_property`` (on the target type) may hold the source's
    primary key, in which case the link is derived from that property.
    """
    api_name: str = Field(pattern=CAMEL)
    display_name: str = Field(min_length=1)
    description: str = ""
    rid: str = ""
    source_object_type: str
    target_object_type: str
    cardinality: Cardinality
    forward_name: str = Field(pattern=CAMEL)
    reverse_name: str = Field(pattern=CAMEL)
    foreign_key_property: str | None = None
    status: Status = "ACTIVE"


# ---------------------------------------------------------------------------
# Condition DSL (declarative; never evaluated with eval/exec)
# ---------------------------------------------------------------------------
class Const(IRModel):
    const: Any

    @field_validator("const")
    @classmethod
    def _not_null(cls, v):
        if v is None:
            raise ValueError("常量不能为 null；判断空值请用 is_null / non_empty")
        return v


AggFn = Literal["count", "sum", "avg", "min", "max"]


class AggExpr(IRModel):
    """Declarative aggregation over an object-list navigation path (zero-eval)."""
    agg: AggFn
    path: str
    property: str | None = None
    where: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_prop(self):
        if self.agg != "count" and not self.property:
            raise ValueError(f"聚合 {self.agg} 需要指定 property")
        return self


class FnCallExpr(IRModel):
    """Reference to an audited Function-on-Objects registered in the runtime."""
    fn: str = Field(pattern=CAMEL)
    args: list[Union[str, Const]] = Field(default_factory=list)
    return_type: str = "string"

    @field_validator("return_type")
    @classmethod
    def _rt(cls, v):
        parse_property_type(v)
        return v


LeftExpr = Union[str, AggExpr, FnCallExpr]
Operand = Union[str, Const, AggExpr, FnCallExpr]
"""A path (``param.order.customer.creditLimit``, ``user.id``, ``user.roles``,
``now()``, ``created.<ref>``), ``{"const": value}``, ``{"agg": ...}``, or ``{"fn": ...}``."""

ComparisonOp = Literal[
    "eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "contains",
    "is_null", "non_empty", "regex", "count_eq", "count_gt", "count_lt",
    "count_lte", "count_gte",
]
UNARY_OPS = frozenset({"is_null", "non_empty"})


class Comparison(IRModel):
    left: LeftExpr
    op: ComparisonOp
    right: Operand | None = None

    @model_validator(mode="after")
    def _arity(self):
        if self.op in UNARY_OPS and self.right is not None:
            raise ValueError(f"{self.op} 不接受 right")
        if self.op not in UNARY_OPS and self.right is None:
            raise ValueError(f"{self.op} 需要 right")
        return self


class AllCondition(IRModel):
    all: list["Condition"] = Field(min_length=1)


class AnyCondition(IRModel):
    any: list["Condition"] = Field(min_length=1)


class NotCondition(IRModel):
    not_: "Condition" = Field(alias="not")


def _condition_tag(v: Any) -> str:
    if isinstance(v, dict):
        for key in ("all", "any", "not"):
            if key in v:
                return key
        return "cmp"
    return {AllCondition: "all", AnyCondition: "any",
            NotCondition: "not"}.get(type(v), "cmp")


Condition = Annotated[
    Union[
        Annotated[AllCondition, Tag("all")],
        Annotated[AnyCondition, Tag("any")],
        Annotated[NotCondition, Tag("not")],
        Annotated[Comparison, Tag("cmp")],
    ],
    Discriminator(_condition_tag),
]

AllCondition.model_rebuild()
AnyCondition.model_rebuild()
NotCondition.model_rebuild()


# ---------------------------------------------------------------------------
# Kinetic layer
# ---------------------------------------------------------------------------
class ActionParameterDef(IRModel):
    display_name: str = Field(min_length=1)
    description: str = ""
    data_type: str
    required: bool = True
    default: Any = None
    allowed_values: list[Any] | None = None

    @field_validator("data_type")
    @classmethod
    def _type(cls, v):
        parse_parameter_type(v)
        return v


class SubmissionCriterion(Provenanced):
    criterion_id: str = Field(pattern=CAMEL)
    condition: Condition
    failure_message: str = Field(min_length=1)
    derived_from: dict[str, Any] | None = None


class UnformalizedCriterion(Provenanced):
    """A rule from the source text that the DSL cannot express faithfully."""
    text: str = Field(min_length=1)
    reason: str = Field(min_length=1)


PropertyMappings = dict[PropertyKey, Operand]


class CreateObjectRule(IRModel):
    type: Literal["create_object"]
    object_type: str
    property_mappings: PropertyMappings
    ref: str | None = Field(default=None, pattern=CAMEL)


class CreateOrModifyObjectRule(IRModel):
    type: Literal["create_or_modify_object"]
    object_type: str
    property_mappings: PropertyMappings
    ref: str | None = Field(default=None, pattern=CAMEL)


class ModifyObjectRule(IRModel):
    type: Literal["modify_object"]
    target: str
    property_mappings: PropertyMappings = Field(min_length=1)


class DeleteObjectRule(IRModel):
    type: Literal["delete_object"]
    target: str


class CreateLinkRule(IRModel):
    type: Literal["create_link"]
    link_type: str
    source: str
    target: str


class DeleteLinkRule(IRModel):
    type: Literal["delete_link"]
    link_type: str
    source: str
    target: str


ActionRule = Annotated[
    Union[CreateObjectRule, CreateOrModifyObjectRule, ModifyObjectRule,
          DeleteObjectRule, CreateLinkRule, DeleteLinkRule],
    Field(discriminator="type"),
]


class StructuredParamBinding(IRModel):
    """Explicit binding from a structured dict / List[Dict] tool parameter to an ActionType parameter.

    ZERO heuristic key guessing:
    - ``key_fields``: explicit dict field(s) constructing ``objectReference<T>`` primary key
      (1 field for single PK, 2+ fields joined by ``key_separator`` for composite PK).
    - ``field``: explicit scalar field extracted from each embedded dict element.
    - ``extract="length"``: integer length of a list parameter.
    """
    tool_param: str = Field(min_length=1)
    key_fields: list[str] | None = None
    key_separator: str = ":"
    field: str | None = None
    extract: Literal["length"] | None = None

    @model_validator(mode="after")
    def _exactly_one_selector(self):
        chosen = sum(x is not None for x in (self.key_fields, self.field, self.extract))
        if chosen != 1:
            raise ValueError("StructuredParamBinding 必须在 keyFields / field / extract 中严格指定恰好一项")
        if self.key_fields is not None and (not self.key_fields or any(not k.strip() for k in self.key_fields)):
            raise ValueError("StructuredParamBinding.keyFields 必须是非空字段名列表")
        return self


ToolParamBindingValue = Union[str, StructuredParamBinding]


class ToolBindingDef(IRModel):
    """Explicit IR binding from an ActionType to an upstream tool signature."""
    tool_name: str = Field(min_length=1)
    parameter_bindings: dict[str, ToolParamBindingValue] = Field(default_factory=dict)  # ActionType paramId -> tool param name or StructuredParamBinding


class ActionTypeDef(Provenanced):
    api_name: str = Field(pattern=KEBAB)
    display_name: str = Field(min_length=1)
    description: str = ""
    status: Status = "ACTIVE"
    rid: str = ""
    parameters: dict[PropertyKey, ActionParameterDef] = Field(default_factory=dict)
    submission_criteria: list[SubmissionCriterion] = Field(default_factory=list)
    rules: list[ActionRule] = Field(default_factory=list)
    unformalized_criteria: list[UnformalizedCriterion] = Field(default_factory=list)
    tool_binding: ToolBindingDef | None = None

    @model_validator(mode="after")
    def _require_rules_unless_tool_bound(self):
        if self.tool_binding is None and not self.rules:
            raise ValueError("无外部 toolBinding 的独立动作必须至少包含 1 条 rules")
        return self


# ---------------------------------------------------------------------------
# Dynamic layer
# ---------------------------------------------------------------------------
class MarkingDef(IRModel):
    marking_id: str = Field(pattern=UPPER)
    display_name: str = Field(min_length=1)
    category: str = ""
    description: str = ""


class RoleDef(Provenanced):
    """Role with held markings and coarse permissions (``"*"`` = all)."""
    role_id: str = Field(pattern=KEBAB)
    display_name: str = Field(min_length=1)
    description: str = ""
    markings: list[str] = Field(default_factory=list)
    viewable_object_types: list[str] = Field(default_factory=list)
    applicable_action_types: list[str] = Field(default_factory=list)


class CompetencyQuestion(Provenanced):
    cq_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    kind: Literal["semantic", "operational"]


# ---------------------------------------------------------------------------
# Ontology root
# ---------------------------------------------------------------------------
class Ontology(IRModel):
    api_name: str = Field(pattern=KEBAB)
    display_name: str = Field(min_length=1)
    description: str = ""
    version: int = Field(default=1, ge=1)
    rid: str = ""
    object_types: list[ObjectTypeDef] = Field(default_factory=list)
    interface_types: list[InterfaceTypeDef] = Field(default_factory=list)
    link_types: list[LinkTypeDef] = Field(default_factory=list)
    action_types: list[ActionTypeDef] = Field(default_factory=list)
    markings: list[MarkingDef] = Field(default_factory=list)
    roles: list[RoleDef] = Field(default_factory=list)
    competency_questions: list[CompetencyQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _assign_rids(self):
        """Deterministic resource identifiers so re-runs are reproducible."""
        def rid(kind: str, name: str) -> str:
            u = uuid.uuid5(uuid.NAMESPACE_URL,
                           f"ontology-agent:{self.api_name}:{kind}:{name}")
            return f"ri.ontology.main.{kind}.{u}"
        if not self.rid:
            self.rid = rid("ontology", self.api_name)
        for kind, items in (("object-type", self.object_types),
                            ("interface-type", self.interface_types),
                            ("link-type", self.link_types),
                            ("action-type", self.action_types)):
            for item in items:
                if not item.rid:
                    item.rid = rid(kind, item.api_name)
        return self

    # Convenience lookups (first match; duplicates are reported by validate)
    def object_type(self, api_name: str) -> ObjectTypeDef | None:
        return next((o for o in self.object_types if o.api_name == api_name), None)

    def link_type(self, api_name: str) -> LinkTypeDef | None:
        return next((l for l in self.link_types if l.api_name == api_name), None)

    def action_type(self, api_name: str) -> ActionTypeDef | None:
        return next((a for a in self.action_types if a.api_name == api_name), None)

    def interface_type(self, api_name: str) -> InterfaceTypeDef | None:
        return next((i for i in self.interface_types if i.api_name == api_name), None)

    def role(self, role_id: str) -> RoleDef | None:
        return next((r for r in self.roles if r.role_id == role_id), None)


# === Declarative Condition DSL & Path Resolution ===
import re
from dataclasses import dataclass, field


MAX_HOPS = 3
MAX_REGEX = 200


class PathError(ValueError):
    pass


@dataclass(frozen=True)
class Navigation:
    link_api_name: str
    target_type: str
    many: bool
    forward: bool        # True: source -> target


@dataclass
class OntologyIndex:
    """Name lookups built once per ontology (first definition wins)."""
    ontology: Ontology
    properties: dict[str, dict[str, TypeRef]] = field(default_factory=dict)
    navigations: dict[str, dict[str, Navigation]] = field(default_factory=dict)

    @classmethod
    def build(cls, ont: Ontology) -> "OntologyIndex":
        idx = cls(ont)
        for ot in ont.object_types:
            if ot.api_name in idx.properties:
                continue
            props = {}
            for name, p in ot.properties.items():
                try:
                    props[name] = parse_property_type(p.data_type)
                except TypeSyntaxError:
                    pass
            idx.properties[ot.api_name] = props
            idx.navigations[ot.api_name] = {}
        for lt in ont.link_types:
            src, tgt = lt.source_object_type, lt.target_object_type
            if src in idx.navigations:
                idx.navigations[src].setdefault(lt.forward_name, Navigation(
                    lt.api_name, tgt, lt.cardinality in ("ONE_TO_MANY", "MANY_TO_MANY"), True))
            if tgt in idx.navigations:
                idx.navigations[tgt].setdefault(lt.reverse_name, Navigation(
                    lt.api_name, src, lt.cardinality == "MANY_TO_MANY", False))
        return idx

    def primary_key_type(self, object_type: str) -> TypeRef | None:
        ot = self.ontology.object_type(object_type)
        if ot is None:
            return None
        return self.properties.get(object_type, {}).get(ot.primary_key)


SESSION_FIELDS: dict[str, TypeRef] = {
    "authenticatedUserId": TypeRef("scalar", "string"),
    "userConfirmed": TypeRef("scalar", "boolean"),
}


@dataclass(frozen=True)
class ResolvedPath:
    type: TypeRef
    root: str                 # param / user / session / now / created
    segments: tuple[str, ...]


def resolve_path(idx: OntologyIndex, path: str, params: dict[str, TypeRef],
                 created: dict[str, str] | None = None) -> ResolvedPath:
    if not isinstance(path, str) or not path:
        raise PathError("路径必须是非空字符串")
    if path == "now()":
        return ResolvedPath(TypeRef("scalar", "timestamp"), "now", ())
    segs = path.split(".")
    if any(not s for s in segs):
        raise PathError(f"路径 {path!r} 含空段")
    root = segs[0]
    if root == "user":
        if segs[1:] == ["id"]:
            return ResolvedPath(TypeRef("scalar", "string"), "user", ("id",))
        if segs[1:] == ["roles"]:
            return ResolvedPath(TypeRef("array", "string"), "user", ("roles",))
        raise PathError(f"路径 {path!r}：user 只支持 user.id / user.roles")
    if root == "session":
        if len(segs) == 2 and segs[1] in SESSION_FIELDS:
            return ResolvedPath(SESSION_FIELDS[segs[1]], "session", (segs[1],))
        allowed = ", ".join(f"session.{k}" for k in sorted(SESSION_FIELDS))
        raise PathError(f"路径 {path!r}：session 只支持 {allowed}")
    if root == "param":
        if len(segs) < 2:
            raise PathError(f"路径 {path!r} 缺少参数名")
        if segs[1] not in params:
            raise PathError(f"路径 {path!r}：参数 {segs[1]} 未定义")
        current = params[segs[1]]
        rest = segs[2:]
    elif root == "created":
        created = created or {}
        if len(segs) < 2 or segs[1] not in created:
            raise PathError(f"路径 {path!r}：created 引用未在之前的规则中定义")
        current = TypeRef("object", created[segs[1]])
        rest = segs[2:]
    else:
        raise PathError(f"路径 {path!r}：根必须是 param / user / session / now() / created")

    _LIST_PATH_HINT = (
        '（提示：集合导航路径不能直接点取属性或 .length；统计关联对象数量请用 '
        '{"agg": "count", "path": "param.<obj>.<集合导航>", "where": {"<属性>": "<常量>"}}，'
        '获取列表入参长度请在 toolBinding 使用 extract="length"）'
    )
    hops = 0
    for i, seg in enumerate(rest):
        if current.kind != "object":
            extra = _LIST_PATH_HINT if current.kind in ("object_list", "array") else ""
            raise PathError(f"路径 {path!r}：{seg!r} 之前的值不是单个对象（{current}），不能继续导航{extra}")
        props = idx.properties.get(current.name)
        if props is None:
            raise PathError(f"路径 {path!r}：对象类型 {current.name} 不存在")
        if seg in props:
            current = props[seg]
            if i != len(rest) - 1:
                extra = _LIST_PATH_HINT if current.kind == "array" else ""
                raise PathError(f"路径 {path!r}：属性 {seg} 之后不能再有路径段{extra}")
            continue
        nav = idx.navigations.get(current.name, {}).get(seg)
        if nav is None:
            raise PathError(f"路径 {path!r}：{current.name} 没有属性或导航 {seg!r}")
        hops += 1
        if hops > MAX_HOPS:
            raise PathError(f"路径 {path!r}：关系导航超过 {MAX_HOPS} 跳")
        current = TypeRef("object_list" if nav.many else "object", nav.target_type)
    return ResolvedPath(current, root, tuple(segs[1:]))


def _const_type_ok(value, t: TypeRef) -> bool:
    if t.kind in ("scalar", "array"):
        return value_matches(value, t)
    return False


def resolve_expr_type(
    idx: OntologyIndex,
    expr: Any,
    params: dict[str, TypeRef],
    created: dict[str, str] | None = None,
) -> TypeRef:
    """Resolve the TypeRef of a path string, AggExpr, or FnCallExpr."""
    if isinstance(expr, str):
        return resolve_path(idx, expr, params, created).type
    if isinstance(expr, AggExpr):
        target = resolve_path(idx, expr.path, params, created).type
        if target.kind != "object_list":
            raise PathError(f"聚合路径 {expr.path!r} 必须是多值对象集合，实际为 {target}")
        props = idx.properties.get(target.name, {})
        for wk, wv in (expr.where or {}).items():
            if wk not in props:
                raise PathError(f"聚合过滤字段 {target.name}.{wk} 不存在")
            if wv is not None and not value_matches(wv, props[wk]):
                raise PathError(f"聚合过滤值 {wv!r} 与 {target.name}.{wk}({props[wk]}) 不兼容")
        if expr.agg == "count":
            if expr.property and expr.property not in props:
                raise PathError(f"聚合目标 {target.name} 没有属性 {expr.property!r}")
            return TypeRef("scalar", "integer")
        pt = props.get(expr.property or "")
        if pt is None:
            raise PathError(f"聚合目标 {target.name} 没有属性 {expr.property!r}")
        if expr.agg in ("sum", "avg"):
            if pt.kind != "scalar" or pt.name not in NUMERIC:
                raise PathError(f"聚合 {expr.agg} 只适用于数值属性，{target.name}.{expr.property} 为 {pt}")
            return TypeRef("scalar", "decimal")
        if pt.kind != "scalar" or pt.name not in ORDERED:
            raise PathError(f"聚合 {expr.agg} 只适用于可排序标量属性，{target.name}.{expr.property} 为 {pt}")
        return pt
    if isinstance(expr, FnCallExpr):
        for a in expr.args:
            if isinstance(a, str):
                resolve_path(idx, a, params, created)
        return parse_property_type(expr.return_type)
    raise PathError(f"不支持的表达式 {expr!r}")


def check_condition(idx: OntologyIndex, cond, params: dict[str, TypeRef],
                    where: str) -> list[str]:
    """Return type errors for a condition tree (empty if well-typed)."""
    if isinstance(cond, AllCondition):
        return [e for c in cond.all for e in check_condition(idx, c, params, where)]
    if isinstance(cond, AnyCondition):
        return [e for c in cond.any for e in check_condition(idx, c, params, where)]
    if isinstance(cond, NotCondition):
        return check_condition(idx, cond.not_, params, where)
    assert isinstance(cond, Comparison)
    try:
        left = resolve_expr_type(idx, cond.left, params)
    except PathError as e:
        return [f"{where}：{e}"]
    right_t: TypeRef | None = None
    right_const = None
    is_const = isinstance(cond.right, Const)
    if is_const:
        right_const = cond.right.const
        _path_prefixes = ("param.", "session.", "user.", "created.")
        if isinstance(right_const, str) and right_const.startswith(_path_prefixes):
            return [
                f"{where}：检测到将路径字符串 {right_const!r} 误包进 {{\"const\": ...}}；"
                f"引用路径请直接写裸字符串（如 \"{right_const}\"），{{\"const\": ...}} 仅用于字面常量"
            ]
        if isinstance(right_const, list):
            bad_paths = [x for x in right_const if isinstance(x, str) and x.startswith(_path_prefixes)]
            if bad_paths:
                return [
                    f"{where}：检测到将路径字符串 {bad_paths[0]!r} 误包进 {{\"const\": ...}}；"
                    f"引用路径请直接写裸字符串（如 \"{bad_paths[0]}\"），{{\"const\": ...}} 仅用于字面常量"
                ]
    elif cond.right is not None:
        try:
            right_t = resolve_expr_type(idx, cond.right, params)
        except PathError as e:
            return [f"{where}：{e}"]
    op = cond.op
    err = f"{where}：{cond.left} {op}"

    if op in ("is_null", "non_empty"):
        return []
    if op in ("count_eq", "count_gt", "count_lt", "count_lte", "count_gte"):
        if left.kind not in ("object_list", "array"):
            return [f"{err} 需要多值路径（沿“多”端关系或数组属性），实际为 {left}"]
        if not (is_const and isinstance(right_const, int) and not isinstance(right_const, bool)
                and right_const >= 0):
            return [f"{err} 的 right 必须是非负整数常量"]
        return []
    if left.many:
        return [f"{err}：左侧是多值类型 {left}，只能用 count_* / contains / non_empty / is_null"] \
            if op != "contains" else _check_contains(left, right_t, right_const, is_const, err)
    if op == "contains":
        return [f"{err}：contains 的左侧必须是数组，实际为 {left}"]
    if op in ("eq", "neq"):
        if is_const:
            if left.kind == "object":
                return [f"{err}：对象引用不能与常量比较，请比较其属性"]
            return [] if _const_type_ok(right_const, left) else \
                [f"{err}：常量 {right_const!r} 与类型 {left} 不兼容"]
        return [] if comparable(left, right_t) else \
            [f"{err}：{left} 与 {right_t} 类型不可比较"]
    if op in ("lt", "lte", "gt", "gte"):
        if left.kind != "scalar" or left.name not in ORDERED:
            return [f"{err}：{left} 不支持大小比较"]
        if is_const:
            return [] if _const_type_ok(right_const, left) else \
                [f"{err}：常量 {right_const!r} 与类型 {left} 不兼容"]
        ok = right_t.kind == "scalar" and (
            right_t.name == left.name or (left.name in NUMERIC and right_t.name in NUMERIC))
        return [] if ok else [f"{err}：{left} 与 {right_t} 不能比较大小"]
    if op in ("in", "not_in"):
        if left.kind != "scalar":
            return [f"{err}：in 的左侧必须是标量，实际为 {left}"]
        if is_const:
            if not isinstance(right_const, list) or not right_const:
                return [f"{err}：right 必须是非空常量列表"]
            bad = [v for v in right_const if not _const_type_ok(v, left)]
            return [f"{err}：列表元素 {bad!r} 与类型 {left} 不兼容"] if bad else []
        ok = right_t.kind == "array" and comparable(left, TypeRef("scalar", right_t.name))
        return [] if ok else [f"{err}：right 必须是与 {left} 同类型的数组"]
    if op == "regex":
        if left != TypeRef("scalar", "string"):
            return [f"{err}：regex 只用于字符串，实际为 {left}"]
        if not (is_const and isinstance(right_const, str)):
            return [f"{err}：regex 的 right 必须是字符串常量"]
        if len(right_const) > MAX_REGEX:
            return [f"{err}：正则过长（>{MAX_REGEX}）"]
        try:
            re.compile(right_const)
        except re.error as e:
            return [f"{err}：正则无效（{e}）"]
        return []
    return [f"{err}：未知操作符"]


def _check_contains(left, right_t, right_const, is_const, err) -> list[str]:
    if left.kind == "array":
        elem = TypeRef("scalar", left.name)
        if is_const:
            return [] if _const_type_ok(right_const, elem) else \
                [f"{err}：常量 {right_const!r} 与元素类型 {left.name} 不兼容"]
        return [] if comparable(elem, right_t) else [f"{err}：{right_t} 与元素类型 {left.name} 不兼容"]
    # object_list contains object
    if is_const:
        return [f"{err}：对象列表只能与对象引用比较"]
    return [] if right_t == TypeRef("object", left.name) else \
        [f"{err}：{right_t} 不是 {left.name} 对象引用"]


# === Cross-Reference & Integrity Validator ===
from collections import Counter



class OntologyValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("本体校验失败：\n" + "\n".join(f"- {e}" for e in errors))


def _dupes(names, what: str) -> list[str]:
    return [f"{what}身份重复：{n}（必须解决，不能静默覆盖）"
            for n, c in Counter(names).items() if c > 1]


def ontology_errors(ont: Ontology) -> list[str]:
    errors: list[str] = []
    errors += _dupes([o.api_name for o in ont.object_types], "对象类型")
    errors += _dupes([i.api_name for i in ont.interface_types], "接口")
    errors += _dupes([l.api_name for l in ont.link_types], "关系")
    errors += _dupes([a.api_name for a in ont.action_types], "动作")
    errors += _dupes([m.marking_id for m in ont.markings], "Marking")
    errors += _dupes([r.role_id for r in ont.roles], "角色")
    errors += _dupes([q.cq_id for q in ont.competency_questions], "CQ")
    shared = {o.api_name for o in ont.object_types} & {i.api_name for i in ont.interface_types}
    errors += [f"名称 {n} 同时被对象类型和接口使用" for n in sorted(shared)]

    markings = {m.marking_id for m in ont.markings}
    idx = OntologyIndex.build(ont)

    errors += _interface_errors(ont)
    errors += _object_type_errors(ont, markings)
    errors += _link_errors(ont, idx)
    for at in ont.action_types:
        errors += _action_errors(ont, idx, at)
    errors += _role_errors(ont, markings)
    return errors


def check_ontology(ont: Ontology) -> Ontology:
    errors = ontology_errors(ont)
    if errors:
        raise OntologyValidationError(errors)
    return ont


# ---------------------------------------------------------------------------
def _interface_props(ont: Ontology, name: str, seen: set[str] | None = None) -> dict:
    """All properties of an interface including inherited ones."""
    seen = seen or set()
    if name in seen:
        return {}
    seen.add(name)
    it = ont.interface_type(name)
    if it is None:
        return {}
    props = {}
    for parent in it.extends_interfaces:
        props.update(_interface_props(ont, parent, seen))
    props.update(it.properties)
    return props


def _interface_errors(ont: Ontology) -> list[str]:
    errors = []
    names = {i.api_name for i in ont.interface_types}
    for it in ont.interface_types:
        for parent in it.extends_interfaces:
            if parent not in names:
                errors.append(f"接口 {it.api_name} 继承的接口 {parent} 不存在")
    # cycle detection
    graph = {i.api_name: list(i.extends_interfaces) for i in ont.interface_types}
    state: dict[str, int] = {}

    def visit(n, stack):
        state[n] = 1
        for p in graph.get(n, []):
            if state.get(p) == 1:
                errors.append(f"接口继承存在环：{' -> '.join(stack + [p])}")
            elif p in graph and state.get(p) is None:
                visit(p, stack + [p])
        state[n] = 2

    for n in graph:
        if state.get(n) is None:
            visit(n, [n])
    return errors


def _object_type_errors(ont: Ontology, markings: set[str]) -> list[str]:
    errors = []
    for ot in ont.object_types:
        where = f"对象类型 {ot.api_name}"
        pk = ot.properties.get(ot.primary_key)
        if pk is None:
            errors.append(f"{where}：主键 {ot.primary_key} 不在 properties 中")
        else:
            if pk.data_type not in PRIMARY_KEY_TYPES:
                errors.append(f"{where}：主键 {ot.primary_key} 的类型 {pk.data_type} 不可作主键"
                              f"（只允许 {'/'.join(sorted(PRIMARY_KEY_TYPES))}）")
            if not pk.required:
                errors.append(f"{where}：主键 {ot.primary_key} 必须 required=true")
        if ot.title_property not in ot.properties:
            errors.append(f"{where}：title_property {ot.title_property} 不在 properties 中")
        for m in ot.marking_ids:
            if m not in markings:
                errors.append(f"{where}：Marking {m} 未定义")
        for name, p in ot.properties.items():
            for m in p.marking_ids:
                if m not in markings:
                    errors.append(f"{where}.{name}：Marking {m} 未定义")
            if p.constraints:
                t = parse_property_type(p.data_type)
                if p.constraints.enum is not None:
                    bad = [v for v in p.constraints.enum
                           if not value_matches(v, TypeRef("scalar", t.name))]
                    if bad:
                        errors.append(f"{where}.{name}：enum 值 {bad!r} 与类型 {p.data_type} 不符")
                if (p.constraints.min is not None or p.constraints.max is not None) \
                        and t.name not in ("integer", "long", "double", "decimal"):
                    errors.append(f"{where}.{name}：min/max 只适用于数值属性")
                if (p.constraints.min is not None and p.constraints.max is not None
                        and p.constraints.min > p.constraints.max):
                    errors.append(f"{where}.{name}：min({p.constraints.min}) 不能大于 max({p.constraints.max})")
                if p.constraints.pattern is not None and t.name != "string":
                    errors.append(f"{where}.{name}：pattern 只适用于字符串属性")
        for iname in ot.implements_interfaces:
            if ont.interface_type(iname) is None:
                errors.append(f"{where}：实现的接口 {iname} 不存在")
                continue
            for pname, ip in _interface_props(ont, iname).items():
                op = ot.properties.get(pname)
                if op is None:
                    errors.append(f"{where}：实现接口 {iname} 但缺少属性 {pname}")
                elif op.data_type != ip.data_type:
                    errors.append(f"{where}：属性 {pname} 类型 {op.data_type} 与接口 {iname} 要求的 "
                                  f"{ip.data_type} 不一致")
                elif ip.required and not op.required:
                    errors.append(f"{where}：属性 {pname} 在接口 {iname} 中必填，实现中也必须必填")
    return errors


def _link_errors(ont: Ontology, idx: OntologyIndex) -> list[str]:
    errors = []
    nav_names: dict[str, list[str]] = {}
    for lt in ont.link_types:
        where = f"关系 {lt.api_name}"
        src = ont.object_type(lt.source_object_type)
        tgt = ont.object_type(lt.target_object_type)
        if src is None:
            errors.append(f"{where}：源对象类型 {lt.source_object_type} 不存在")
        if tgt is None:
            errors.append(f"{where}：目标对象类型 {lt.target_object_type} 不存在")
        if lt.source_object_type == lt.target_object_type and lt.forward_name == lt.reverse_name:
            errors.append(f"{where}：自关联的 forward_name 与 reverse_name 不能相同")
        if src is not None:
            nav_names.setdefault(src.api_name, []).append(lt.forward_name)
            if lt.forward_name in src.properties:
                errors.append(f"{where}：forward_name {lt.forward_name} 与 {src.api_name} 的属性重名")
        if tgt is not None:
            nav_names.setdefault(tgt.api_name, []).append(lt.reverse_name)
            if lt.reverse_name in tgt.properties:
                errors.append(f"{where}：reverse_name {lt.reverse_name} 与 {tgt.api_name} 的属性重名")
        if lt.foreign_key_property is not None:
            if lt.cardinality == "MANY_TO_MANY":
                errors.append(f"{where}：多对多关系不能使用 foreign_key_property")
            elif tgt is not None and src is not None:
                fk = tgt.properties.get(lt.foreign_key_property)
                spk = src.properties.get(src.primary_key)
                if fk is None:
                    errors.append(f"{where}：外键属性 {lt.foreign_key_property} 不在目标类型 "
                                  f"{tgt.api_name} 中")
                elif spk is not None and fk.data_type != spk.data_type:
                    errors.append(f"{where}：外键 {lt.foreign_key_property} 类型 {fk.data_type} 与 "
                                  f"{src.api_name} 主键类型 {spk.data_type} 不一致")
    for type_name, names in nav_names.items():
        for n, c in Counter(names).items():
            if c > 1:
                errors.append(f"对象类型 {type_name} 上的导航名 {n} 重复")
    return errors


def _action_errors(ont: Ontology, idx: OntologyIndex, at) -> list[str]:
    errors = []
    where = f"动作 {at.api_name}"
    params: dict[str, TypeRef] = {}
    for pid, p in at.parameters.items():
        t = parse_parameter_type(p.data_type)
        if t.kind in ("object", "object_list") and ont.object_type(t.name) is None:
            errors.append(f"{where}：参数 {pid} 引用的对象类型 {t.name} 不存在")
            continue
        params[pid] = t
        if t.kind in ("scalar", "array"):
            for label, values in (("default", [p.default] if p.default is not None else []),
                                  ("allowed_values", p.allowed_values or [])):
                for v in values:
                    if not value_matches(v, t):
                        errors.append(f"{where}：参数 {pid} 的 {label} 值 {v!r} 与类型 {t} 不符")
        elif p.default is not None or p.allowed_values:
            errors.append(f"{where}：对象引用参数 {pid} 不支持 default / allowed_values")

    for c in at.submission_criteria:
        errors += check_condition(idx, c.condition, params, f"{where} 条件 {c.criterion_id}")
    errors += _dupes([c.criterion_id for c in at.submission_criteria], f"{where} 条件")
    if at.tool_binding is not None:
        for param_id, binding in at.tool_binding.parameter_bindings.items():
            if param_id not in at.parameters:
                errors.append(
                    f"{where} toolBinding：参数 {param_id} 未在 parameters 中声明"
                    "（注意 parameterBindings 的键必须是 ActionType.parameters 的 camelCase 参数名，值才是工具参数名）"
                )
            if isinstance(binding, str):
                if not binding.strip():
                    errors.append(f"{where} toolBinding：工具参数名不能为空")
            elif isinstance(binding, StructuredParamBinding):
                if not binding.tool_param.strip():
                    errors.append(f"{where} toolBinding：工具参数名不能为空")
            else:
                errors.append(f"{where} toolBinding：不支持的参数绑定类型 {type(binding).__name__}")

    created: dict[str, str] = {}
    for i, rule in enumerate(at.rules, 1):
        rw = f"{where} 规则#{i}({rule.type})"
        if isinstance(rule, (CreateObjectRule, CreateOrModifyObjectRule)):
            ot = ont.object_type(rule.object_type)
            if ot is None:
                errors.append(f"{rw}：对象类型 {rule.object_type} 不存在")
                continue
            errors += _mapping_errors(ont, idx, ot, rule.property_mappings, params, created, rw,
                                      param_defs=at.parameters, allow_auto=True)
            missing = [n for n, p in ot.properties.items()
                       if p.required and n not in rule.property_mappings]
            if missing:
                errors.append(f"{rw}：未映射 {ot.api_name} 的必填属性 {', '.join(missing)}")
            if rule.ref:
                if rule.ref in created:
                    errors.append(f"{rw}：ref {rule.ref} 重复")
                created[rule.ref] = ot.api_name
        elif isinstance(rule, (ModifyObjectRule, DeleteObjectRule)):
            t = _resolve_object(idx, rule.target, params, created, rw, errors)
            if t is None:
                continue
            if isinstance(rule, ModifyObjectRule):
                ot = ont.object_type(t)
                if ot.primary_key in rule.property_mappings:
                    errors.append(f"{rw}：modify 不能修改主键 {ot.primary_key}")
                errors += _mapping_errors(ont, idx, ot, rule.property_mappings, params, created, rw,
                                          param_defs=at.parameters, allow_auto=False)
        elif isinstance(rule, (CreateLinkRule, DeleteLinkRule)):
            lt = ont.link_type(rule.link_type)
            if lt is None:
                errors.append(f"{rw}：关系 {rule.link_type} 不存在")
                continue
            s = _resolve_object(idx, rule.source, params, created, rw, errors)
            t = _resolve_object(idx, rule.target, params, created, rw, errors)
            if s is not None and s != lt.source_object_type:
                errors.append(f"{rw}：source 类型 {s} 与关系源类型 {lt.source_object_type} 不符")
            if t is not None and t != lt.target_object_type:
                errors.append(f"{rw}：target 类型 {t} 与关系目标类型 {lt.target_object_type} 不符")
            if lt.foreign_key_property:
                errors.append(f"{rw}：关系 {lt.api_name} 由外键 {lt.foreign_key_property} 派生，"
                              f"请改为修改该外键属性")
    return errors


def _resolve_object(idx, path, params, created, rw, errors) -> str | None:
    try:
        t = resolve_path(idx, path, params, created).type
    except PathError as e:
        errors.append(f"{rw}：{e}")
        return None
    if t.kind != "object":
        errors.append(f"{rw}：{path} 必须解析为单个对象引用，实际为 {t}")
        return None
    return t.name


def _mapping_errors(ont, idx, ot, mappings, params, created, rw, *,
                    param_defs: dict | None = None,
                    allow_auto: bool = False) -> list[str]:
    errors = []
    for prop, src in mappings.items():
        pdef = ot.properties.get(prop)
        if pdef is None:
            errors.append(f"{rw}：{ot.api_name} 没有属性 {prop}")
            continue
        target = parse_property_type(pdef.data_type)
        if isinstance(src, Const):
            if src.const is None:
                if pdef.required:
                    errors.append(f"{rw}：必填属性 {prop} 不能映射为 null")
            elif not value_matches(src.const, target):
                errors.append(f"{rw}：常量 {src.const!r} 与 {prop} 的类型 {target} 不符")
            continue
        if isinstance(src, str) and src == "auto()":
            if not allow_auto:
                errors.append(f"{rw}：仅 create_object / create_or_modify_object 的属性映射支持 auto()")
            continue
        try:
            st = resolve_expr_type(idx, src, params, created)
        except PathError as e:
            errors.append(f"{rw}：{prop} ← {e}")
            continue
        if pdef.required and param_defs and isinstance(src, str) and src.startswith("param."):
            segs = src.split(".")
            if len(segs) == 2:
                pd = param_defs.get(segs[1])
                if pd is not None and not pd.required and pd.default is None:
                    errors.append(f"{rw}：必填属性 {prop} 不能直接映射自无默认值的可选参数 {segs[1]}")
        if st.kind == "object":
            pk = idx.primary_key_type(st.name)
            if pk is None or not assignable(pk, target):
                errors.append(f"{rw}：{prop}({target}) 不能接收 {st} 的主键")
        elif not assignable(st, target):
            errors.append(f"{rw}：{prop}({target}) 不能接收 {src}({st})")
    return errors


_OBJREF_TARGET_RE = re.compile(r"^(?:array<)?objectReference<([A-Za-z0-9_]+)>>?$")


def _extract_objref_target(dtype: str) -> str | None:
    m = _OBJREF_TARGET_RE.fullmatch((dtype or "").strip())
    return m.group(1) if m else None


def find_fabricated_criterion_reason(sc: Any, at: Any, ont: Ontology | None = None) -> str | None:
    """Deterministic AST check for semantically fabricated pseudo-predicates (domain-agnostic).

    Detects:
    1. `non_empty` applied directly to an `objectReference<T>` parameter or its resolved primary key.
    2. Tautological comparison (`x eq x`, `x gte x`, `x lte x`).
    3. Cross-entity primary-key comparison between two distinct ObjectTypes' primary keys.
    """
    def _check_cond(cond: Any) -> str | None:
        if isinstance(cond, (AllCondition, AnyCondition)):
            for child in (cond.all if isinstance(cond, AllCondition) else cond.any):
                hit = _check_cond(child)
                if hit:
                    return hit
            return None
        if isinstance(cond, NotCondition):
            return _check_cond(cond.not_)
        if isinstance(cond, Comparison) and isinstance(cond.left, str):
            # 1. `param.<objRef> non_empty` or `param.<objRef>.<pk> non_empty`
            if cond.op == "non_empty" and cond.left.startswith("param."):
                parts = cond.left.split(".")
                if len(parts) == 2:
                    pdef = at.parameters.get(parts[1])
                    if pdef is not None and _extract_objref_target(pdef.data_type) is not None:
                        return f"trivial non_empty on objectReference parameter {parts[1]}"
                elif len(parts) == 3:
                    pdef = at.parameters.get(parts[1])
                    tgt = _extract_objref_target(pdef.data_type) if pdef is not None else None
                    if tgt is not None:
                        ot = ont.object_type(tgt) if ont is not None else None
                        if (ot is not None and parts[2] == ot.primary_key) or parts[2].lower().endswith("id"):
                            return f"trivial non_empty on resolved objectReference key {cond.left}"
            # 2. Tautology: identical path on left and right
            if isinstance(cond.right, str) and cond.left == cond.right and cond.op in {"eq", "gte", "lte"}:
                return f"tautological comparison {cond.left} {cond.op} {cond.right}"
            # 3. Cross-entity primary-key comparison across two distinct ObjectTypes
            if (
                ont is not None
                and isinstance(cond.right, str)
                and cond.left.startswith("param.")
                and cond.right.startswith("param.")
            ):
                lp = cond.left.split(".")
                rp = cond.right.split(".")
                if len(lp) == 3 and len(rp) == 3:
                    ltgt = _extract_objref_target(at.parameters[lp[1]].data_type) if lp[1] in at.parameters else None
                    rtgt = _extract_objref_target(at.parameters[rp[1]].data_type) if rp[1] in at.parameters else None
                    if ltgt and rtgt and ltgt != rtgt:
                        lot = ont.object_type(ltgt)
                        rot = ont.object_type(rtgt)
                        if lot and rot and lp[2] == lot.primary_key and rp[2] == rot.primary_key:
                            return f"cross-entity primary key comparison {ltgt}.{lp[2]} {cond.op} {rtgt}.{rp[2]}"
        return None

    return _check_cond(sc.condition)


def pseudo_predicate_errors(ont: Ontology) -> list[str]:
    """Compile-time static guard rejecting deterministic fabricated pseudo-predicates."""
    errs: list[str] = []
    for at in ont.action_types:
        for sc in at.submission_criteria:
            reason = find_fabricated_criterion_reason(sc, at, ont)
            if reason:
                errs.append(
                    f"动作 {at.api_name} 条件 {sc.criterion_id}（{reason}）："
                    "禁止使用无意义的伪谓词凑数；若需校验列表元素数量请使用 "
                    "StructuredParamBinding(extract='length') 绑定整数参数，"
                    "若规则超出零 eval DSL 表达力请移入 unformalizedCriteria"
                )
    return errs


def _role_errors(ont: Ontology, markings: set[str]) -> list[str]:
    errors = []
    types = {o.api_name for o in ont.object_types}
    actions = {a.api_name for a in ont.action_types}
    for r in ont.roles:
        for m in r.markings:
            if m not in markings:
                errors.append(f"角色 {r.role_id}：Marking {m} 未定义")
        for t in r.viewable_object_types:
            if t != "*" and t not in types:
                errors.append(f"角色 {r.role_id}：可查看的对象类型 {t} 不存在")
        for a in r.applicable_action_types:
            if a != "*" and a not in actions:
                errors.append(f"角色 {r.role_id}：可执行的动作 {a} 不存在")
    return errors


# === Strict JSON Loader & Serializer ===
import json
from pathlib import Path

from pydantic import ValidationError



class DuplicateKeyError(ValueError):
    pass


def _no_duplicate_keys(pairs):
    seen = {}
    for k, v in pairs:
        if k in seen:
            raise DuplicateKeyError(f"JSON 对象中键 {k!r} 重复（不能静默覆盖）")
        seen[k] = v
    return seen


def parse_json_strict(text: str):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys)


LEGAL_CARDINALITIES = ("ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_MANY")
LEGAL_COMPARISON_OPS = (
    "eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "contains",
    "is_null", "non_empty", "regex", "count_eq", "count_gt", "count_lt",
    "count_lte", "count_gte",
)
LEGAL_RULE_TYPES = (
    "create_object", "create_or_modify_object", "modify_object",
    "delete_object", "create_link", "delete_link",
)
LEGAL_AGG_FNS = ("count", "sum", "avg", "min", "max")
LEGAL_STATUSES = ("ACTIVE", "EXPERIMENTAL", "DEPRECATED")
LEGAL_DECISION_TYPES = ("explicit", "modeling_choice", "uncertain", "inferred")

SHARED_ENUM_SCHEMA_GUIDANCE = """【核心枚举字段合法取值清单（严格区分大小写，禁止自造取值）】
- linkTypes[].cardinality 仅允许：ONE_TO_ONE | ONE_TO_MANY | MANY_TO_MANY（不存在 MANY_TO_ONE；多对一请写作 ONE_TO_MANY，将“一”的一端放 sourceObjectType、“多”的一端放 targetObjectType）。
- submissionCriteria[].condition.op 仅允许：eq | neq | lt | lte | gt | gte | in | not_in | contains | is_null | non_empty | regex | count_eq | count_gt | count_lt | count_lte | count_gte。
- actionTypes[].rules[].type 仅允许：create_object | create_or_modify_object | modify_object | delete_object | create_link | delete_link。
- properties[].dataType 仅允许：string | integer | long | double | decimal | boolean | date | timestamp | array<标量>；parameters[].dataType 另支持 objectReference<ObjectType> | array<objectReference<ObjectType>>。
- status 仅允许：ACTIVE | EXPERIMENTAL | DEPRECATED；agg 仅允许：count | sum | avg | min | max。"""


def pydantic_errors(e: ValidationError) -> list[str]:
    out = []
    for err in e.errors():
        loc_parts = [str(x) for x in err["loc"]]
        loc = ".".join(loc_parts)
        msg = err["msg"]
        err_type = err.get("type", "")
        if "cardinality" in loc_parts:
            msg += (
                f"（合法取值仅限：{', '.join(LEGAL_CARDINALITIES)}；"
                "多对一请改用 ONE_TO_MANY，将一端放 sourceObjectType、多端放 targetObjectType）"
            )
        elif "op" in loc_parts:
            msg += f"（合法取值仅限：{', '.join(LEGAL_COMPARISON_OPS)}）"
        elif "rules" in loc_parts and (
            "type" in loc_parts or err_type in {"union_tag_invalid", "union_tag_not_found"}
        ):
            msg += f"（合法取值仅限：{', '.join(LEGAL_RULE_TYPES)}）"
        elif "agg" in loc_parts:
            msg += f"（合法取值仅限：{', '.join(LEGAL_AGG_FNS)}）"
        elif "status" in loc_parts and err_type == "literal_error":
            msg += f"（合法取值仅限：{', '.join(LEGAL_STATUSES)}）"
        elif ("decisionType" in loc_parts or "decision_type" in loc_parts) and err_type == "literal_error":
            msg += f"（合法取值仅限：{', '.join(LEGAL_DECISION_TYPES)}）"
        out.append(f"{loc}：{msg}")
    return out


def ontology_from_data(data, *, check: bool = True) -> Ontology:
    try:
        ont = Ontology.model_validate(data)
    except ValidationError as e:
        raise OntologyValidationError(pydantic_errors(e)) from None
    if check:
        errors = ontology_errors(ont)
        if errors:
            raise OntologyValidationError(errors)
    return ont


def load_ontology(source: str | Path, *, check: bool = True) -> Ontology:
    """Load from a path or a JSON string; raise OntologyValidationError on problems."""
    if isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("{")):
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = source
    try:
        data = parse_json_strict(text)
    except (json.JSONDecodeError, DuplicateKeyError) as e:
        raise OntologyValidationError([f"JSON 解析失败：{e}"]) from None
    return ontology_from_data(data, check=check)


def ontology_to_data(ont: Ontology) -> dict:
    return ont.model_dump(mode="json", by_alias=True, exclude_none=True)


def dump_ontology(ont: Ontology) -> str:
    return json.dumps(ontology_to_data(ont), ensure_ascii=False, indent=2) + "\n"


def save_ontology(ont: Ontology, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_ontology(ont), encoding="utf-8")
