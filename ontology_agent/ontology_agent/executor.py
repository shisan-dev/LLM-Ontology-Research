"""ActionExecutor: governance checks, declarative rule evaluation, atomic writes and hash-chained audit."""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from .evaluator import EvalContext, eval_path, evaluate_condition, resolve_operand
from .schema import (ActionTypeDef, CreateLinkRule, CreateObjectRule,
                     CreateOrModifyObjectRule, DeleteLinkRule,
                     DeleteObjectRule, ModifyObjectRule)
from .storage import (Actor, ObjectInstance, ObjectStore, StorageError)
from .types import TypeRef, coerce_value, parse_parameter_type

FailureKind = Literal["permission", "parameter", "criterion", "unformalized", "execution"]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass
class CriterionFailure:
    criterion_id: str
    message: str
    explanation: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterionId": self.criterion_id,
            "message": self.message,
            "explanation": self.explanation,
        }


@dataclass
class ActionResult:
    allowed: bool
    mode: Literal["validate", "apply"]
    action_api_name: str
    failure_kind: FailureKind | None = None
    errors: list[str] = field(default_factory=list)
    criterion_results: list[dict[str, Any]] = field(default_factory=list)
    failed_criteria: list[CriterionFailure] = field(default_factory=list)
    unformalized_criteria: list[dict[str, Any]] = field(default_factory=list)
    edits: list[dict[str, Any]] = field(default_factory=list)
    audit_id: str | None = None
    idempotent_replay: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "mode": self.mode,
            "actionApiName": self.action_api_name,
            "failureKind": self.failure_kind,
            "errors": list(self.errors),
            "criterionResults": list(self.criterion_results),
            "failedCriteria": [f.to_dict() for f in self.failed_criteria],
            "unformalizedCriteria": list(self.unformalized_criteria),
            "edits": list(self.edits),
            "auditId": self.audit_id,
            "idempotentReplay": self.idempotent_replay,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ActionResult":
        return cls(
            allowed=d["allowed"],
            mode=d["mode"],
            action_api_name=d["actionApiName"],
            failure_kind=d.get("failureKind"),
            errors=list(d.get("errors", [])),
            criterion_results=list(d.get("criterionResults", [])),
            failed_criteria=[
                CriterionFailure(f["criterionId"], f["message"], f["explanation"])
                for f in d.get("failedCriteria", [])
            ],
            unformalized_criteria=list(d.get("unformalizedCriteria", [])),
            edits=list(d.get("edits", [])),
            audit_id=d.get("auditId"),
            idempotent_replay=bool(d.get("idempotentReplay", False)),
        )


@dataclass
class AuditRecord:
    audit_id: str
    timestamp: str
    actor_id: str
    roles: list[str]
    action_api_name: str
    parameters: dict[str, Any]
    mode: str
    passed: bool
    failure_kind: str | None
    errors: list[str]
    edits: list[dict[str, Any]]
    prev_hash: str
    hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "auditId": self.audit_id,
            "timestamp": self.timestamp,
            "actorId": self.actor_id,
            "roles": list(self.roles),
            "actionApiName": self.action_api_name,
            "parameters": dict(self.parameters),
            "mode": self.mode,
            "passed": self.passed,
            "failureKind": self.failure_kind,
            "errors": list(self.errors),
            "edits": list(self.edits),
            "prevHash": self.prev_hash,
            "hash": self.hash,
        }


def _sanitize_params(parameters: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in parameters.items():
        if isinstance(v, ObjectInstance):
            out[k] = v.pk
        elif isinstance(v, list):
            out[k] = [x.pk if isinstance(x, ObjectInstance) else x for x in v]
        else:
            out[k] = v
    return out


class ActionExecutor:
    """Executes and validates Foundry-style ActionTypes against an ObjectStore."""

    def __init__(self, store: ObjectStore):
        self.store = store

    def _resolve_parameters(
        self, at: ActionTypeDef, raw_params: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, TypeRef], list[str]]:
        errors: list[str] = []
        resolved: dict[str, Any] = {}
        param_types: dict[str, TypeRef] = {}

        unknown = sorted(set(raw_params) - set(at.parameters))
        if unknown:
            errors.append(f"未知参数：{', '.join(unknown)}")

        for pid, pdef in at.parameters.items():
            t = parse_parameter_type(pdef.data_type)
            param_types[pid] = t
            has_val = pid in raw_params and raw_params[pid] is not None
            if not has_val:
                if pdef.default is not None:
                    val = pdef.default
                elif not pdef.required:
                    resolved[pid] = None
                    continue
                else:
                    errors.append(f"缺少必填参数 {pid}")
                    continue
            else:
                val = raw_params[pid]

            if t.kind == "object":
                pk = val.pk if isinstance(val, ObjectInstance) else str(val)
                if isinstance(val, ObjectInstance) and val.object_type != t.name:
                    errors.append(f"参数 {pid} 期望 {t.name}，得到 {val.object_type}")
                    continue
                inst = self.store.get_object(t.name, pk)
                if inst is None:
                    errors.append(f"参数 {pid} 引用的对象 {t.name}({pk}) 不存在")
                    continue
                resolved[pid] = inst
            elif t.kind == "object_list":
                if not isinstance(val, list):
                    errors.append(f"参数 {pid} 期望对象列表")
                    continue
                objs: list[ObjectInstance] = []
                bad = False
                for item in val:
                    pk = item.pk if isinstance(item, ObjectInstance) else str(item)
                    inst = self.store.get_object(t.name, pk)
                    if inst is None:
                        errors.append(f"参数 {pid} 引用的对象 {t.name}({pk}) 不存在")
                        bad = True
                        break
                    objs.append(inst)
                if not bad:
                    resolved[pid] = objs
            else:
                try:
                    coerced = coerce_value(val, t)
                except ValueError as e:
                    errors.append(f"参数 {pid}：{e}")
                    continue
                if pdef.allowed_values is not None:
                    if t.name == "decimal":
                        if not any(Decimal(str(a)) == Decimal(str(coerced)) for a in pdef.allowed_values):
                            errors.append(f"参数 {pid} 值 {coerced!r} 不在允许列表 {pdef.allowed_values!r} 中")
                            continue
                    elif coerced not in pdef.allowed_values:
                        errors.append(f"参数 {pid} 值 {coerced!r} 不在允许列表 {pdef.allowed_values!r} 中")
                        continue
                resolved[pid] = coerced

        return resolved, param_types, errors

    def _validate_internal(
        self,
        action_api_name: str,
        parameters: dict[str, Any],
        actor: Actor,
        *,
        mode: Literal["validate", "apply"] = "validate",
        now_iso: str | None = None,
    ) -> tuple[ActionResult, dict[str, Any], dict[str, TypeRef], str]:
        now = now_iso or _utc_now_iso()
        at = self.store.ontology.action_type(action_api_name)
        if at is None:
            res = ActionResult(
                allowed=False, mode=mode, action_api_name=action_api_name,
                failure_kind="parameter", errors=[f"未知动作 {action_api_name}"],
            )
            return res, {}, {}, now

        unformalized = [u.model_dump(mode="json", by_alias=True) for u in at.unformalized_criteria]

        if not self.store.can_apply_action(actor, action_api_name):
            res = ActionResult(
                allowed=False, mode=mode, action_api_name=action_api_name,
                failure_kind="permission",
                errors=[f"角色 {list(actor.roles)} 无权执行动作 {action_api_name}"],
                unformalized_criteria=unformalized,
            )
            return res, {}, {}, now

        resolved, param_types, param_errors = self._resolve_parameters(at, parameters)
        if param_errors:
            res = ActionResult(
                allowed=False, mode=mode, action_api_name=action_api_name,
                failure_kind="parameter", errors=param_errors,
                unformalized_criteria=unformalized,
            )
            return res, resolved, param_types, now

        ctx = EvalContext(
            store=self.store,
            idx=self.store.index,
            params=resolved,
            param_types=param_types,
            actor=actor,
            now_iso=now,
        )
        criterion_results: list[dict[str, Any]] = []
        failed_criteria: list[CriterionFailure] = []
        for sc in at.submission_criteria:
            node = evaluate_condition(sc.condition, ctx)
            node_dict = node.to_dict()
            criterion_results.append({
                "criterionId": sc.criterion_id,
                "passed": node.passed,
                "failureMessage": sc.failure_message,
                "explanation": node_dict,
            })
            if not node.passed:
                failed_criteria.append(
                    CriterionFailure(sc.criterion_id, sc.failure_message, node_dict)
                )

        if failed_criteria:
            res = ActionResult(
                allowed=False,
                mode=mode,
                action_api_name=action_api_name,
                failure_kind="criterion",
                errors=[f.message for f in failed_criteria],
                criterion_results=criterion_results,
                failed_criteria=failed_criteria,
                unformalized_criteria=unformalized,
            )
            return res, resolved, param_types, now

        res = ActionResult(
            allowed=True,
            mode=mode,
            action_api_name=action_api_name,
            criterion_results=criterion_results,
            unformalized_criteria=unformalized,
        )
        return res, resolved, param_types, now

    def validate_action(
        self,
        action_api_name: str,
        parameters: dict[str, Any],
        actor: Actor,
        *,
        record_audit: bool = False,
    ) -> ActionResult:
        res, _, _, now = self._validate_internal(action_api_name, parameters, actor, mode="validate")
        if record_audit:
            with self.store.transaction():
                res.audit_id = self._append_audit(res, actor, parameters, now)
        return res

    def apply_action(
        self,
        action_api_name: str,
        parameters: dict[str, Any],
        actor: Actor,
        *,
        request_id: str | None = None,
        require_unformalized_approval: bool = False,
        allow_unformalized: bool = False,
    ) -> ActionResult:
        clean_params = _sanitize_params(parameters)
        fingerprint = ""
        if request_id is not None:
            fingerprint = hashlib.sha256(
                _canonical_json([action_api_name, actor.id, list(actor.roles), clean_params]).encode("utf-8")
            ).hexdigest()
            prior = self.store.conn.execute(
                "SELECT fingerprint, result_json FROM idempotency_keys WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if prior is not None:
                if prior["fingerprint"] != fingerprint:
                    return ActionResult(
                        allowed=False,
                        mode="apply",
                        action_api_name=action_api_name,
                        failure_kind="parameter",
                        errors=[f"请求编号 {request_id} 已用于不同参数"],
                    )
                cached = ActionResult.from_dict(json.loads(prior["result_json"]))
                cached.idempotent_replay = True
                return cached

        res, resolved, param_types, now = self._validate_internal(
            action_api_name, parameters, actor, mode="apply"
        )
        if not res.allowed:
            with self.store.transaction():
                res.audit_id = self._append_audit(res, actor, clean_params, now)
            return res

        at = self.store.ontology.action_type(action_api_name)
        assert at is not None

        if require_unformalized_approval and at.unformalized_criteria and not allow_unformalized:
            res = ActionResult(
                allowed=False,
                mode="apply",
                action_api_name=action_api_name,
                failure_kind="unformalized",
                errors=[u.text for u in at.unformalized_criteria],
                criterion_results=res.criterion_results,
                unformalized_criteria=res.unformalized_criteria,
            )
            with self.store.transaction():
                res.audit_id = self._append_audit(res, actor, clean_params, now)
            return res

        ctx = EvalContext(
            store=self.store,
            idx=self.store.index,
            params=resolved,
            param_types=param_types,
            actor=actor,
            now_iso=now,
        )
        edits: list[dict[str, Any]] = []
        try:
            with self.store.transaction():
                for rule in at.rules:
                    edits.append(self._execute_rule(rule, ctx))
                res.edits = edits
                res.audit_id = self._append_audit(res, actor, clean_params, now)
                if request_id is not None:
                    self.store.conn.execute(
                        "INSERT INTO idempotency_keys(request_id, action_api_name, fingerprint, result_json) "
                        "VALUES (?, ?, ?, ?)",
                        (request_id, action_api_name, fingerprint, _canonical_json(res.to_dict())),
                    )
            return res
        except (StorageError, ValueError) as exc:
            failed = ActionResult(
                allowed=False,
                mode="apply",
                action_api_name=action_api_name,
                failure_kind="execution",
                errors=[str(exc)],
                criterion_results=res.criterion_results,
                unformalized_criteria=res.unformalized_criteria,
            )
            with self.store.transaction():
                failed.audit_id = self._append_audit(failed, actor, clean_params, now)
            return failed

    def _eval_mappings(self, mappings: dict[str, Any], ctx: EvalContext) -> dict[str, Any]:
        props: dict[str, Any] = {}
        for prop_name, operand in mappings.items():
            val = resolve_operand(operand, ctx)
            if isinstance(val, ObjectInstance):
                val = val.pk
            if val is not None:
                props[prop_name] = val
        return props

    def _execute_rule(self, rule: Any, ctx: EvalContext) -> dict[str, Any]:
        if isinstance(rule, CreateObjectRule):
            props = self._eval_mappings(rule.property_mappings, ctx)
            inst = self.store.create_object(rule.object_type, props)
            if rule.ref:
                ctx.created[rule.ref] = inst
            return {
                "op": "create_object",
                "objectType": inst.object_type,
                "pk": inst.pk,
                "before": None,
                "after": inst.to_dict(),
            }
        if isinstance(rule, CreateOrModifyObjectRule):
            props = self._eval_mappings(rule.property_mappings, ctx)
            ot = self.store.ontology.object_type(rule.object_type)
            assert ot is not None
            pk = props.get(ot.primary_key)
            before = self.store.get_object(ot.api_name, pk) if pk is not None else None
            inst = self.store.put_object(ot.api_name, props)
            if rule.ref:
                ctx.created[rule.ref] = inst
            return {
                "op": "create_or_modify_object",
                "objectType": inst.object_type,
                "pk": inst.pk,
                "before": before.to_dict() if before else None,
                "after": inst.to_dict(),
            }
        if isinstance(rule, ModifyObjectRule):
            tgt = eval_path(rule.target, ctx)
            if not isinstance(tgt, ObjectInstance):
                raise StorageError(f"modify_object 目标 {rule.target} 未解析为单个对象")
            before = self.store.get_object(tgt.object_type, tgt.pk)
            assert before is not None
            changes = self._eval_mappings(rule.property_mappings, ctx)
            after = self.store.modify_object(
                tgt.object_type, tgt.pk, changes, expected_version=before.version
            )
            return {
                "op": "modify_object",
                "objectType": after.object_type,
                "pk": after.pk,
                "before": before.to_dict(),
                "after": after.to_dict(),
            }
        if isinstance(rule, DeleteObjectRule):
            tgt = eval_path(rule.target, ctx)
            if not isinstance(tgt, ObjectInstance):
                raise StorageError(f"delete_object 目标 {rule.target} 未解析为单个对象")
            before = self.store.delete_object(tgt.object_type, tgt.pk)
            return {
                "op": "delete_object",
                "objectType": before.object_type,
                "pk": before.pk,
                "before": before.to_dict(),
                "after": None,
            }
        if isinstance(rule, CreateLinkRule):
            src = eval_path(rule.source, ctx)
            tgt = eval_path(rule.target, ctx)
            if not isinstance(src, ObjectInstance) or not isinstance(tgt, ObjectInstance):
                raise StorageError(f"create_link 端点未解析为对象")
            self.store.create_link(rule.link_type, src.pk, tgt.pk)
            return {
                "op": "create_link",
                "linkType": rule.link_type,
                "sourcePk": src.pk,
                "targetPk": tgt.pk,
            }
        if isinstance(rule, DeleteLinkRule):
            src = eval_path(rule.source, ctx)
            tgt = eval_path(rule.target, ctx)
            if not isinstance(src, ObjectInstance) or not isinstance(tgt, ObjectInstance):
                raise StorageError(f"delete_link 端点未解析为对象")
            self.store.delete_link(rule.link_type, src.pk, tgt.pk)
            return {
                "op": "delete_link",
                "linkType": rule.link_type,
                "sourcePk": src.pk,
                "targetPk": tgt.pk,
            }
        raise StorageError(f"未知动作规则类型 {type(rule).__name__}")

    # ------------------------------------------------------------------
    # Proposals (human-in-the-loop approval)
    # ------------------------------------------------------------------
    def propose_action(
        self, action_api_name: str, parameters: dict[str, Any], actor: Actor
    ) -> dict[str, Any]:
        validation = self.validate_action(action_api_name, parameters, actor, record_audit=True)
        proposal_id = f"PROP-{uuid.uuid4().hex[:10]}"
        proposal = {
            "proposalId": proposal_id,
            "actionApiName": action_api_name,
            "parameters": _sanitize_params(parameters),
            "proposer": {"id": actor.id, "roles": list(actor.roles)},
            "createdAt": _utc_now_iso(),
            "status": "PENDING" if validation.allowed else "REJECTED_ON_DRY_RUN",
            "validation": validation.to_dict(),
        }
        with self.store.transaction():
            self.store.conn.execute(
                "INSERT INTO action_proposals(proposal_id, proposal_json, status) VALUES (?, ?, ?)",
                (proposal_id, json.dumps(proposal, ensure_ascii=False), proposal["status"]),
            )
        return proposal

    def list_proposals(self) -> list[dict[str, Any]]:
        rows = self.store.conn.execute(
            "SELECT proposal_json FROM action_proposals ORDER BY rowid DESC"
        ).fetchall()
        return [json.loads(r["proposal_json"]) for r in rows]

    def approve_proposal(
        self,
        proposal_id: str,
        approver: Actor,
        *,
        execute_as_proposer: bool = True,
    ) -> ActionResult:
        row = self.store.conn.execute(
            "SELECT proposal_json, status FROM action_proposals WHERE proposal_id = ?",
            (proposal_id,),
        ).fetchone()
        if row is None:
            raise StorageError(f"提议 {proposal_id} 不存在")
        proposal = json.loads(row["proposal_json"])
        if row["status"] != "PENDING":
            raise StorageError(f"提议 {proposal_id} 状态为 {row['status']}，不可批准")
        proposer = proposal["proposer"]
        exec_actor = Actor(proposer["id"], proposer["roles"]) if execute_as_proposer else approver
        result = self.apply_action(
            proposal["actionApiName"],
            proposal["parameters"],
            exec_actor,
            allow_unformalized=True,
        )
        new_status = "APPLIED" if result.allowed else "FAILED_ON_APPLY"
        proposal["status"] = new_status
        proposal["approvedBy"] = {"id": approver.id, "roles": list(approver.roles)}
        proposal["approvedAt"] = _utc_now_iso()
        proposal["applyResult"] = result.to_dict()
        with self.store.transaction():
            self.store.conn.execute(
                "UPDATE action_proposals SET proposal_json = ?, status = ? WHERE proposal_id = ?",
                (json.dumps(proposal, ensure_ascii=False), new_status, proposal_id),
            )
        return result

    # ------------------------------------------------------------------
    # Hash-chained audit log
    # ------------------------------------------------------------------
    def _append_audit(
        self,
        res: ActionResult,
        actor: Actor,
        parameters: dict[str, Any],
        timestamp: str,
    ) -> str:
        last = self.store.conn.execute(
            "SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = last["hash"] if last is not None else "GENESIS"
        audit_id = f"AUD-{uuid.uuid4().hex[:12]}"
        payload = {
            "auditId": audit_id,
            "timestamp": timestamp,
            "actorId": actor.id,
            "roles": list(actor.roles),
            "actionApiName": res.action_api_name,
            "parameters": _sanitize_params(parameters),
            "mode": res.mode,
            "passed": res.allowed,
            "failureKind": res.failure_kind,
            "errors": list(res.errors),
            "edits": list(res.edits),
            "prevHash": prev_hash,
        }
        digest = hashlib.sha256((prev_hash + "|" + _canonical_json(payload)).encode("utf-8")).hexdigest()
        payload["hash"] = digest
        self.store.conn.execute(
            "INSERT INTO audit_log(audit_id, record_json, prev_hash, hash) VALUES (?, ?, ?, ?)",
            (audit_id, json.dumps(payload, ensure_ascii=False), prev_hash, digest),
        )
        return audit_id

    def get_audit_log(self, limit: int = 100) -> list[AuditRecord]:
        rows = self.store.conn.execute(
            "SELECT record_json FROM audit_log ORDER BY seq ASC LIMIT ?",
            (limit,),
        ).fetchall()
        records = []
        for r in rows:
            d = json.loads(r["record_json"])
            records.append(
                AuditRecord(
                    audit_id=d["auditId"],
                    timestamp=d["timestamp"],
                    actor_id=d["actorId"],
                    roles=d["roles"],
                    action_api_name=d["actionApiName"],
                    parameters=d["parameters"],
                    mode=d["mode"],
                    passed=d["passed"],
                    failure_kind=d.get("failureKind"),
                    errors=d.get("errors", []),
                    edits=d.get("edits", []),
                    prev_hash=d["prevHash"],
                    hash=d["hash"],
                )
            )
        return records

    def verify_audit_chain(self) -> tuple[bool, list[str]]:
        rows = self.store.conn.execute(
            "SELECT seq, audit_id, record_json, prev_hash, hash FROM audit_log ORDER BY seq ASC"
        ).fetchall()
        errors: list[str] = []
        expected_prev = "GENESIS"
        for r in rows:
            d = json.loads(r["record_json"])
            if r["prev_hash"] != expected_prev or d.get("prevHash") != expected_prev:
                errors.append(f"audit seq={r['seq']} ({r['audit_id']}) prev_hash 不连续")
            stored_hash = d.pop("hash", None)
            recomputed = hashlib.sha256(
                (expected_prev + "|" + _canonical_json(d)).encode("utf-8")
            ).hexdigest()
            if stored_hash != recomputed or r["hash"] != recomputed:
                errors.append(f"audit seq={r['seq']} ({r['audit_id']}) 内容哈希校验失败（疑似被篡改）")
            expected_prev = r["hash"]
        return (not errors), errors
