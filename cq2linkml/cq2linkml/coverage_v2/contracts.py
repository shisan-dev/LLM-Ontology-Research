"""Public V2 contracts. All semantic claims remain proposals, not proofs."""
from __future__ import annotations

import json
from typing import Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..schema import CQItem, PRIMITIVES, TBoxFragment, extract_json


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class CoverageV2Config(Contract):
    relation_requirements: bool = True
    decision_audit: bool = True
    candidate_reopen: bool = True
    taxonomy: bool = True
    targeted_repair: bool = True
    repair_rounds: int = Field(default=2, ge=0, le=2)
    max_attempts: int = Field(default=12, ge=1, le=12)
    total_token_budget: int = Field(default=140000, ge=1)
    max_output_tokens: int = Field(default=12288, ge=1, le=12288)
    stage_retries: int = Field(default=1, ge=0, le=2)


def ablation_configs() -> dict[str, CoverageV2Config]:
    flags = ('relation_requirements', 'decision_audit', 'candidate_reopen', 'taxonomy', 'targeted_repair')
    return {'full': CoverageV2Config(), **{
        'without_' + flag: CoverageV2Config(**{flag: False}) for flag in flags}}


class PathStep(Contract):
    subject: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    object: str = ''
    datatype: str = ''
    direction: Literal['forward', 'inverse'] = 'forward'

    @model_validator(mode='after')
    def one_range(self):
        if bool(self.object) == bool(self.datatype):
            raise ValueError('A path step needs exactly one object or datatype.')
        if self.datatype and self.datatype not in PRIMITIVES:
            raise ValueError('Path datatype must be a supported primitive.')
        if self.object in PRIMITIVES:
            raise ValueError('Object path endpoints must be classes, not primitives.')
        if self.datatype and self.direction != 'forward':
            raise ValueError('Data properties cannot be inverse paths.')
        return self


class Requirement(Contract):
    requirement_id: str = ''
    cq_id: str = Field(min_length=1)
    kind: Literal['concept', 'object_property', 'data_property', 'path', 'subclass']
    name: str = ''
    definition: str = ''
    representation: Literal['class', 'literal_value', 'instance', 'uncertain'] = 'class'
    support: Literal['explicit', 'implicit', 'derived', 'uncertain'] = 'uncertain'
    reason: str = ''
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_quote: str = ''
    uncertainty: str = ''
    subject: str = ''
    predicate: str = ''
    object: str = ''
    datatype: str = ''
    direction: Literal['forward', 'inverse'] = 'forward'
    path: list[PathStep] = Field(default_factory=list)
    child: str = ''
    parent: str = ''
    status: Literal['proposed'] = 'proposed'

    @model_validator(mode='after')
    def typed_roles(self):
        if self.kind == 'concept' and not self.name:
            raise ValueError('A concept needs name.')
        if self.kind in ('object_property', 'data_property'):
            if not self.subject or not self.predicate:
                raise ValueError('A relation needs subject and predicate.')
            if self.kind == 'object_property' and (not self.object or self.datatype or self.object in PRIMITIVES):
                raise ValueError('An object relation needs an object class, not a datatype.')
            if self.kind == 'data_property' and (self.datatype not in PRIMITIVES or self.object or self.direction != 'forward'):
                raise ValueError('A data relation needs a datatype and forward direction.')
        if self.kind == 'path' and not self.path:
            raise ValueError('A path requirement needs steps.')
        if self.kind == 'subclass' and (not self.child or not self.parent):
            raise ValueError('A subclass requirement needs child and parent.')
        return self


class RequirementPlan(Contract):
    version: int = Field(default=1, ge=1)
    parent_version: int | None = None
    requirements: list[Requirement] = Field(default_factory=list)
    note: str = 'Input-grounded modeling proposals; semantic necessity is not independently verified.'


class Mapping(Contract):
    requirement_id: str
    cq_id: str
    status: Literal['covered', 'missing', 'alternative_representation', 'unsupported', 'uncertain']
    actual_ids: list[str] = Field(default_factory=list)
    actual_path: list[str] = Field(default_factory=list)
    issue: str = ''
    reason: str = ''
    review_required: bool = False


class AuditReport(Contract):
    plan_version: int
    mappings: list[Mapping]
    taxonomy_findings: list[dict] = Field(default_factory=list)
    semantic_verified: bool = False


class CoverageV2Result(Contract):
    fragments: list[TBoxFragment] = Field(default_factory=list)
    plan: RequirementPlan | None = None
    state: Literal['success', 'partial', 'failed']
    stop_reason: str
    usage: dict = Field(default_factory=dict)
    audit: AuditReport | None = None
    errors: list[str] = Field(default_factory=list)


def cq_rows(cqs) -> list[dict]:
    rows = []
    for c in cqs:
        c = c.model_dump() if isinstance(c, CQItem) else c
        rows.append({'cq_id': c.get('cq_id', c.get('id', '')),
                     'question': c.get('question', c.get('value', '')),
                     'evidence_ids': c.get('evidence_ids', [])})
    if (any(not isinstance(r['cq_id'], str) or not r['cq_id'].strip() or
            not isinstance(r['question'], str) or not r['question'].strip() for r in rows)
            or len({r['cq_id'] for r in rows}) != len(rows)):
        raise ValueError('CQs need unique nonempty string IDs and question text.')
    return rows


def load_json(raw: str) -> dict:
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f'Duplicate JSON key: {key}')
            obj[key] = value
        return obj
    value = json.loads(extract_json(raw), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object.')
    return value


def reject_unknown(value: dict, model, path='') -> None:
    """Legacy schema ignores extras; V2 must reject silently dropped axiom fields."""
    if not isinstance(value, dict):
        return
    unknown = value.keys() - model.model_fields.keys()
    if unknown:
        raise ValueError(f'Unknown fields at {path}: {sorted(unknown)}')
    for key, field in model.model_fields.items():
        annotation, child = field.annotation, value.get(key)
        if get_origin(annotation) is list and isinstance(child, list):
            item_type = get_args(annotation)[0]
            if isinstance(item_type, type) and issubclass(item_type, BaseModel):
                for i, item in enumerate(child):
                    reject_unknown(item, item_type, f'{path}{key}[{i}].')
