"""Canonical Palantir-style IR (Pydantic v2).

Python fields are snake_case; JSON uses camelCase aliases (``by_alias=True``),
mirroring the Foundry Ontology v2 field style. Structural checks live in the
models; cross-reference checks live in :mod:`ontology_agent.validate` so that
partial fragments (e.g. during LLM extraction) can still be constructed and
all reference errors can be reported at once for retry feedback.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, Union

from pydantic import (BaseModel, ConfigDict, Discriminator, Field, Tag,
                      field_validator, model_validator)
from pydantic.alias_generators import to_camel

from .types import TypeSyntaxError, parse_parameter_type, parse_property_type

# Naming conventions (Foundry style)
PASCAL = r"^[A-Z][A-Za-z0-9]*$"          # ObjectType / Interface
CAMEL = r"^[a-z][A-Za-z0-9]*$"           # property, link, navigation, parameter
KEBAB = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"  # ActionType, ontology, role
UPPER = r"^[A-Z][A-Z0-9_]*$"             # marking

DecisionType = Literal["explicit", "modeling_choice", "derived", "unconfirmed"]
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


Operand = Union[str, Const]
"""A path (``param.order.customer.creditLimit``, ``user.id``, ``user.roles``,
``now()``, ``created.<ref>``) or ``{"const": value}``."""

ComparisonOp = Literal[
    "eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "contains",
    "is_null", "non_empty", "regex", "count_eq", "count_gt", "count_lt",
]
UNARY_OPS = frozenset({"is_null", "non_empty"})


class Comparison(IRModel):
    left: str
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


class ActionTypeDef(Provenanced):
    api_name: str = Field(pattern=KEBAB)
    display_name: str = Field(min_length=1)
    description: str = ""
    status: Status = "ACTIVE"
    rid: str = ""
    parameters: dict[PropertyKey, ActionParameterDef] = Field(default_factory=dict)
    submission_criteria: list[SubmissionCriterion] = Field(default_factory=list)
    rules: list[ActionRule] = Field(min_length=1)
    unformalized_criteria: list[UnformalizedCriterion] = Field(default_factory=list)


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


__all__ = [n for n in dir() if not n.startswith("_")] + ["TypeSyntaxError"]
