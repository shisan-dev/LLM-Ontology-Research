"""Layer 2 — Runtime & Governance Engine: ObjectStore, OntologyQuery, RuleEvaluator, ActionExecutor, AuditLog."""
from __future__ import annotations

from .schema import (
    ActionTypeDef, AggExpr, AllCondition, AnyCondition, Comparison, Condition, Const,
    CreateLinkRule, CreateObjectRule, CreateOrModifyObjectRule, DeleteLinkRule,
    DeleteObjectRule, FnCallExpr, ModifyObjectRule, NotCondition, ObjectTypeDef, Ontology,
    NUMERIC, OntologyIndex, PropertyDef, TypeRef, check_ontology, coerce_value,
    ontology_from_data, ontology_to_data, parse_parameter_type, parse_property_type, resolve_expr_type,
)

# === SQLite ObjectStore, DataSourceBinding & Role/Marking Governance ===
import csv
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SQL_CHUNK = 500
_NO_VIEW = object()



class StorageError(ValueError):
    pass


class ConflictError(StorageError):
    pass


class NotFoundError(StorageError):
    pass


class SchemaEvolutionError(StorageError):
    pass


class PermissionDeniedError(PermissionError):
    pass


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class Actor:
    """Caller identity and assigned role IDs."""
    id: str
    roles: tuple[str, ...] | list[str] = field(default_factory=tuple)

    def __post_init__(self):
        object.__setattr__(self, "roles", tuple(self.roles))


@dataclass(frozen=True)
class ObjectInstance:
    object_type: str
    pk: str
    properties: dict[str, Any]
    version: int = 1
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "objectType": self.object_type,
            "pk": self.pk,
            "properties": dict(self.properties),
            "version": self.version,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True)
class DataSourceBinding:
    """Maps a source table / CSV columns into an ObjectType's properties."""
    object_type: str
    table: str
    primary_key_column: str
    property_mappings: dict[str, str]  # property_api_name -> column_name

    @classmethod
    def from_v20(cls, payload: dict[str, Any]) -> "DataSourceBinding":
        """Accept either native format or V2.0 mapper payload {class_id, table, key, fields}."""
        if "object_type" in payload or "objectType" in payload:
            return cls(
                object_type=payload.get("object_type") or payload["objectType"],
                table=payload["table"],
                primary_key_column=payload.get("primary_key_column") or payload["primaryKeyColumn"],
                property_mappings=dict(
                    payload.get("property_mappings") or payload.get("propertyMappings") or {}
                ),
            )
        return cls(
            object_type=payload["class_id"],
            table=payload["table"],
            primary_key_column=payload["key"],
            property_mappings=dict(payload.get("fields") or {}),
        )


def _check_property_constraints(ot_name: str, pname: str, pdef: PropertyDef, value: Any) -> None:
    c = pdef.constraints
    if c is None or value is None:
        return
    if c.enum is not None and value not in c.enum:
        # Handle decimal normalization like "10" vs "10.0" by numeric match if needed
        if pdef.data_type == "decimal":
            dec_val = Decimal(str(value))
            if not any(Decimal(str(e)) == dec_val for e in c.enum):
                raise StorageError(f"{ot_name}.{pname} 值 {value!r} 不在允许枚举 {c.enum!r} 中")
        else:
            raise StorageError(f"{ot_name}.{pname} 值 {value!r} 不在允许枚举 {c.enum!r} 中")
    if c.min is not None or c.max is not None:
        num = Decimal(str(value))
        if c.min is not None and num < Decimal(str(c.min)):
            raise StorageError(f"{ot_name}.{pname} 值 {value} 小于最小值 {c.min}")
        if c.max is not None and num > Decimal(str(c.max)):
            raise StorageError(f"{ot_name}.{pname} 值 {value} 大于最大值 {c.max}")
    if c.pattern is not None:
        import re
        if not isinstance(value, str) or re.fullmatch(c.pattern, value) is None:
            raise StorageError(f"{ot_name}.{pname} 值 {value!r} 不匹配模式 {c.pattern!r}")


def validate_and_coerce_properties(
    ot: ObjectTypeDef, props: dict[str, Any], *, partial: bool = False
) -> dict[str, Any]:
    """Validate property names, requiredness, data types and constraints."""
    cleaned: dict[str, Any] = {}
    for k, v in props.items():
        pdef = ot.properties.get(k)
        if pdef is None:
            raise StorageError(f"对象类型 {ot.api_name} 没有属性 {k}")
        if v is None:
            if pdef.required:
                raise StorageError(f"对象类型 {ot.api_name} 的必填属性 {k} 不能为空")
            continue
        t = parse_property_type(pdef.data_type)
        try:
            coerced = coerce_value(v, t)
        except ValueError as e:
            raise StorageError(f"{ot.api_name}.{k}：{e}") from None
        if k == ot.primary_key and isinstance(coerced, str) and not coerced.strip():
            raise StorageError(f"{ot.api_name} 主键 {k} 不能为空白字符串")
        _check_property_constraints(ot.api_name, k, pdef, coerced)
        cleaned[k] = coerced

    if not partial:
        for pname, pdef in ot.properties.items():
            if pdef.required and pname not in cleaned:
                raise StorageError(f"对象类型 {ot.api_name} 缺少必填属性 {pname}")
    return cleaned


class ObjectStore:
    """SQLite-backed runtime store for Palantir-style Objects, Links and Audit."""

    def __init__(self, ontology: Ontology, db_path: str | Path = ":memory:"):
        self.ontology = check_ontology(ontology)
        self.index = OntologyIndex.build(self.ontology)
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._tx_depth = 0
        self._vis_cache: dict[tuple[str, tuple[str, ...]], Any] = {}
        self.indexed_properties: dict[str, set[str]] = {}
        self.functions: dict[str, Any] = {}
        self._init_schema()
        self._ensure_default_indexes()

    def register_function(self, name: str, fn: Any) -> None:
        """Register an audited deterministic Python function (Functions on Objects)."""
        if not callable(fn):
            raise StorageError(f"注册函数 {name!r} 必须是可调用对象")
        self.functions[name] = fn

    def call_function(self, name: str, *args: Any, **kwargs: Any) -> Any:
        fn = self.functions.get(name)
        if fn is None:
            raise StorageError(f"未注册的本体函数 {name!r}")
        return fn(*args, **kwargs)

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------
    # Property indexes (Object Set Service-style push-down support)
    # ------------------------------------------------------------------
    @staticmethod
    def json_path_expr(prop: str) -> str:
        """SQL expression extracting a property; names are validated before inlining."""
        if not _SAFE_IDENT.fullmatch(prop):
            raise StorageError(f"非法属性名 {prop!r}")
        return f"json_extract(properties_json, '$.{prop}')"

    def ensure_property_index(self, object_type: str, prop: str) -> None:
        ot = self._require_object_type(object_type)
        if prop not in ot.properties:
            raise StorageError(f"{object_type} 没有属性 {prop}")
        expr = self.json_path_expr(prop)
        name = "idx_obj_" + hashlib.sha1(f"{object_type}.{prop}".encode("utf-8")).hexdigest()[:16]
        self.conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON objects(object_type, {expr})")
        self.indexed_properties.setdefault(object_type, set()).add(prop)

    def _ensure_default_indexes(self) -> None:
        """Index FK properties (used by Search Around) and enum-constrained status-like fields."""
        wanted: dict[str, set[str]] = {}
        for lt in self.ontology.link_types:
            if lt.foreign_key_property:
                wanted.setdefault(lt.target_object_type, set()).add(lt.foreign_key_property)
        for ot in self.ontology.object_types:
            for pname, pdef in ot.properties.items():
                if pdef.constraints is not None and pdef.constraints.enum:
                    wanted.setdefault(ot.api_name, set()).add(pname)
        for ot_name, props in wanted.items():
            ot = self.ontology.object_type(ot_name)
            if ot is None:
                continue
            for p in sorted(props):
                if p in ot.properties and _SAFE_IDENT.fullmatch(p):
                    self.ensure_property_index(ot_name, p)

    def _init_schema(self) -> None:
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ontology_meta (
                api_name TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                schema_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS objects (
                object_type TEXT NOT NULL,
                pk TEXT NOT NULL,
                properties_json TEXT NOT NULL,
                version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (object_type, pk)
            );
            CREATE TABLE IF NOT EXISTS links (
                link_type TEXT NOT NULL,
                source_pk TEXT NOT NULL,
                target_pk TEXT NOT NULL,
                PRIMARY KEY (link_type, source_pk, target_pk)
            );
            CREATE INDEX IF NOT EXISTS idx_links_source ON links(link_type, source_pk);
            CREATE INDEX IF NOT EXISTS idx_links_target ON links(link_type, target_pk);
            CREATE TABLE IF NOT EXISTS audit_log (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                audit_id TEXT UNIQUE NOT NULL,
                record_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                request_id TEXT PRIMARY KEY,
                action_api_name TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                result_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS action_proposals (
                proposal_id TEXT PRIMARY KEY,
                proposal_json TEXT NOT NULL,
                status TEXT NOT NULL
            );
            """
        )
        rows = self.conn.execute("SELECT api_name, version, schema_json FROM ontology_meta").fetchall()
        if rows:
            existing_names = {r["api_name"] for r in rows}
            if self.ontology.api_name not in existing_names:
                raise SchemaEvolutionError(
                    f"数据库已绑定本体 {sorted(existing_names)}，无法加载 {self.ontology.api_name}"
                )
            row = next(r for r in rows if r["api_name"] == self.ontology.api_name)
            old_ont = ontology_from_data(json.loads(row["schema_json"]), check=False)
            self._check_evolution(old_ont, self.ontology)
        self.conn.execute(
            "INSERT OR REPLACE INTO ontology_meta(api_name, version, schema_json) VALUES (?, ?, ?)",
            (
                self.ontology.api_name,
                self.ontology.version,
                json.dumps(ontology_to_data(self.ontology), ensure_ascii=False),
            ),
        )

    @staticmethod
    def _check_evolution(old_ont: Ontology, new_ont: Ontology) -> None:
        for old_ot in old_ont.object_types:
            new_ot = new_ont.object_type(old_ot.api_name)
            if new_ot is None:
                raise SchemaEvolutionError(f"破坏性变更：对象类型 {old_ot.api_name} 被移除")
            if new_ot.primary_key != old_ot.primary_key:
                raise SchemaEvolutionError(
                    f"破坏性变更：{old_ot.api_name} 主键从 {old_ot.primary_key} 改为 {new_ot.primary_key}"
                )
            for pname, old_p in old_ot.properties.items():
                new_p = new_ot.properties.get(pname)
                if new_p is None:
                    raise SchemaEvolutionError(f"破坏性变更：{old_ot.api_name}.{pname} 被移除")
                if new_p.data_type != old_p.data_type:
                    raise SchemaEvolutionError(
                        f"破坏性变更：{old_ot.api_name}.{pname} 类型从 {old_p.data_type} 改为 {new_p.data_type}"
                    )
            for pname, new_p in new_ot.properties.items():
                if pname not in old_ot.properties and new_p.required:
                    raise SchemaEvolutionError(
                        f"破坏性变更：向已有对象类型 {old_ot.api_name} 新增必填属性 {pname}"
                    )

    @contextmanager
    def transaction(self):
        outer = self._tx_depth == 0
        if outer:
            self.conn.execute("BEGIN IMMEDIATE")
        self._tx_depth += 1
        try:
            yield
        except Exception:
            self._tx_depth -= 1
            if outer:
                self.conn.execute("ROLLBACK")
            raise
        else:
            self._tx_depth -= 1
            if outer:
                self.conn.execute("COMMIT")

    # ------------------------------------------------------------------
    # Role & Marking helpers
    # ------------------------------------------------------------------
    def actor_markings(self, actor: Actor) -> set[str]:
        held: set[str] = set()
        for rid in actor.roles:
            r = self.ontology.role(rid)
            if r is not None:
                held.update(r.markings)
        return held

    def can_view_object_type(self, actor: Actor, object_type: str) -> bool:
        ot = self.ontology.object_type(object_type)
        if ot is None:
            return False
        if self.ontology.roles:
            allowed_view = False
            for rid in actor.roles:
                r = self.ontology.role(rid)
                if r and ("*" in r.viewable_object_types or object_type in r.viewable_object_types):
                    allowed_view = True
                    break
            if not allowed_view:
                return False
        return set(ot.marking_ids) <= self.actor_markings(actor)

    def can_view_property(self, actor: Actor, object_type: str, prop_name: str) -> bool:
        if not self.can_view_object_type(actor, object_type):
            return False
        ot = self.ontology.object_type(object_type)
        pdef = ot.properties.get(prop_name) if ot else None
        if pdef is None:
            return False
        return set(pdef.marking_ids) <= self.actor_markings(actor)

    def can_apply_action(self, actor: Actor, action_api_name: str) -> bool:
        if not self.ontology.roles:
            return True
        for rid in actor.roles:
            r = self.ontology.role(rid)
            if r and ("*" in r.applicable_action_types or action_api_name in r.applicable_action_types):
                return True
        return False

    def _visible_props(self, object_type: str, actor: Actor) -> Any:
        """Cached readable-property set for (type, roles); ``_NO_VIEW`` if type is hidden."""
        key = (object_type, tuple(actor.roles))
        cached = self._vis_cache.get(key)
        if cached is None:
            if not self.can_view_object_type(actor, object_type):
                cached = _NO_VIEW
            else:
                ot = self.ontology.object_type(object_type)
                held = self.actor_markings(actor)
                cached = frozenset(
                    k for k, p in ot.properties.items() if set(p.marking_ids) <= held
                )
            self._vis_cache[key] = cached
        return cached

    def _redact_instance(self, inst: ObjectInstance, actor: Actor | None) -> ObjectInstance | None:
        if actor is None:
            return inst
        visible = self._visible_props(inst.object_type, actor)
        if visible is _NO_VIEW:
            return None
        visible_props = {k: v for k, v in inst.properties.items() if k in visible}
        return ObjectInstance(
            object_type=inst.object_type,
            pk=inst.pk,
            properties=visible_props,
            version=inst.version,
            created_at=inst.created_at,
            updated_at=inst.updated_at,
        )

    def _require_object_type(self, object_type: str) -> ObjectTypeDef:
        ot = self.ontology.object_type(object_type)
        if ot is None:
            raise StorageError(f"未知对象类型 {object_type}")
        return ot

    def _row_to_instance(self, row: sqlite3.Row) -> ObjectInstance:
        return ObjectInstance(
            object_type=row["object_type"],
            pk=row["pk"],
            properties=json.loads(row["properties_json"]),
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # Object CRUD
    # ------------------------------------------------------------------
    def get_object(
        self, object_type: str, pk: Any, *, actor: Actor | None = None
    ) -> ObjectInstance | None:
        self._require_object_type(object_type)
        row = self.conn.execute(
            "SELECT * FROM objects WHERE object_type = ? AND pk = ?",
            (object_type, str(pk)),
        ).fetchone()
        if row is None:
            return None
        return self._redact_instance(self._row_to_instance(row), actor)

    def list_objects(
        self, object_type: str, *, actor: Actor | None = None
    ) -> list[ObjectInstance]:
        self._require_object_type(object_type)
        if actor is not None and not self.can_view_object_type(actor, object_type):
            return []
        rows = self.conn.execute(
            "SELECT * FROM objects WHERE object_type = ? ORDER BY rowid ASC",
            (object_type,),
        ).fetchall()
        out = []
        for r in rows:
            inst = self._redact_instance(self._row_to_instance(r), actor)
            if inst is not None:
                out.append(inst)
        return out

    def create_object(self, object_type: str, properties: dict[str, Any]) -> ObjectInstance:
        ot = self._require_object_type(object_type)
        cleaned = validate_and_coerce_properties(ot, properties, partial=False)
        pk_str = str(cleaned[ot.primary_key])
        now = _utc_now_iso()
        with self.transaction():
            exists = self.conn.execute(
                "SELECT 1 FROM objects WHERE object_type = ? AND pk = ?",
                (object_type, pk_str),
            ).fetchone()
            if exists is not None:
                raise ConflictError(f"{object_type}({pk_str}) 已存在")
            self.conn.execute(
                "INSERT INTO objects(object_type, pk, properties_json, version, created_at, updated_at) "
                "VALUES (?, ?, ?, 1, ?, ?)",
                (object_type, pk_str, json.dumps(cleaned, ensure_ascii=False), now, now),
            )
        return ObjectInstance(object_type, pk_str, cleaned, 1, now, now)

    def put_object(
        self,
        object_type: str,
        properties: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> ObjectInstance:
        ot = self._require_object_type(object_type)
        cleaned = validate_and_coerce_properties(ot, properties, partial=False)
        pk_str = str(cleaned[ot.primary_key])
        now = _utc_now_iso()
        with self.transaction():
            existing = self.get_object(object_type, pk_str)
            if existing is None:
                if expected_version is not None:
                    raise ConflictError(f"{object_type}({pk_str}) 不存在，无法匹配版本 {expected_version}")
                self.conn.execute(
                    "INSERT INTO objects(object_type, pk, properties_json, version, created_at, updated_at) "
                    "VALUES (?, ?, ?, 1, ?, ?)",
                    (object_type, pk_str, json.dumps(cleaned, ensure_ascii=False), now, now),
                )
                return ObjectInstance(object_type, pk_str, cleaned, 1, now, now)
            if expected_version is not None and existing.version != expected_version:
                raise ConflictError(
                    f"{object_type}({pk_str}) 版本冲突：期望 {expected_version}，实际 {existing.version}"
                )
            new_ver = existing.version + 1
            self.conn.execute(
                "UPDATE objects SET properties_json = ?, version = ?, updated_at = ? "
                "WHERE object_type = ? AND pk = ?",
                (json.dumps(cleaned, ensure_ascii=False), new_ver, now, object_type, pk_str),
            )
            return ObjectInstance(object_type, pk_str, cleaned, new_ver, existing.created_at, now)

    def modify_object(
        self,
        object_type: str,
        pk: Any,
        changes: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> ObjectInstance:
        ot = self._require_object_type(object_type)
        if ot.primary_key in changes:
            raise StorageError(f"禁止修改 {object_type} 的主键 {ot.primary_key}")
        pk_str = str(pk)
        with self.transaction():
            existing = self.get_object(object_type, pk_str)
            if existing is None:
                raise NotFoundError(f"未找到 {object_type}({pk_str})")
            if expected_version is not None and existing.version != expected_version:
                raise ConflictError(
                    f"{object_type}({pk_str}) 版本冲突：期望 {expected_version}，实际 {existing.version}"
                )
            coerced_changes = validate_and_coerce_properties(ot, changes, partial=True)
            merged = dict(existing.properties)
            for k, v in changes.items():
                if v is None:
                    merged.pop(k, None)
            merged.update(coerced_changes)
            merged = validate_and_coerce_properties(ot, merged, partial=False)
            now = _utc_now_iso()
            new_ver = existing.version + 1
            self.conn.execute(
                "UPDATE objects SET properties_json = ?, version = ?, updated_at = ? "
                "WHERE object_type = ? AND pk = ?",
                (json.dumps(merged, ensure_ascii=False), new_ver, now, object_type, pk_str),
            )
        return ObjectInstance(object_type, pk_str, merged, new_ver, existing.created_at, now)

    def delete_object(self, object_type: str, pk: Any) -> ObjectInstance:
        self._require_object_type(object_type)
        pk_str = str(pk)
        with self.transaction():
            existing = self.get_object(object_type, pk_str)
            if existing is None:
                raise NotFoundError(f"未找到 {object_type}({pk_str})")
            self.conn.execute(
                "DELETE FROM objects WHERE object_type = ? AND pk = ?",
                (object_type, pk_str),
            )
            for lt in self.ontology.link_types:
                if lt.foreign_key_property is None:
                    if lt.source_object_type == object_type:
                        self.conn.execute(
                            "DELETE FROM links WHERE link_type = ? AND source_pk = ?",
                            (lt.api_name, pk_str),
                        )
                    if lt.target_object_type == object_type:
                        self.conn.execute(
                            "DELETE FROM links WHERE link_type = ? AND target_pk = ?",
                            (lt.api_name, pk_str),
                        )
        return existing

    # ------------------------------------------------------------------
    # Links & Navigation
    # ------------------------------------------------------------------
    def create_link(self, link_type: str, source_pk: Any, target_pk: Any) -> None:
        lt = self.ontology.link_type(link_type)
        if lt is None:
            raise StorageError(f"未知关系 {link_type}")
        if lt.foreign_key_property:
            raise StorageError(
                f"关系 {link_type} 由外键 {lt.foreign_key_property} 派生，请修改目标对象外键"
            )
        spk, tpk = str(source_pk), str(target_pk)
        with self.transaction():
            if self.get_object(lt.source_object_type, spk) is None:
                raise NotFoundError(f"源对象 {lt.source_object_type}({spk}) 不存在")
            if self.get_object(lt.target_object_type, tpk) is None:
                raise NotFoundError(f"目标对象 {lt.target_object_type}({tpk}) 不存在")
            dup = self.conn.execute(
                "SELECT 1 FROM links WHERE link_type = ? AND source_pk = ? AND target_pk = ?",
                (link_type, spk, tpk),
            ).fetchone()
            if dup is not None:
                return
            if lt.cardinality == "ONE_TO_ONE":
                s_used = self.conn.execute(
                    "SELECT target_pk FROM links WHERE link_type = ? AND source_pk = ?",
                    (link_type, spk),
                ).fetchone()
                t_used = self.conn.execute(
                    "SELECT source_pk FROM links WHERE link_type = ? AND target_pk = ?",
                    (link_type, tpk),
                ).fetchone()
                if s_used or t_used:
                    raise ConflictError(f"一对一关系 {link_type} 不允许重复关联")
            elif lt.cardinality == "ONE_TO_MANY":
                t_used = self.conn.execute(
                    "SELECT source_pk FROM links WHERE link_type = ? AND target_pk = ?",
                    (link_type, tpk),
                ).fetchone()
                if t_used:
                    raise ConflictError(
                        f"一对多关系 {link_type} 中目标 {tpk} 已关联到 {t_used['source_pk']}"
                    )
            self.conn.execute(
                "INSERT INTO links(link_type, source_pk, target_pk) VALUES (?, ?, ?)",
                (link_type, spk, tpk),
            )

    def delete_link(self, link_type: str, source_pk: Any, target_pk: Any) -> None:
        lt = self.ontology.link_type(link_type)
        if lt is None:
            raise StorageError(f"未知关系 {link_type}")
        if lt.foreign_key_property:
            raise StorageError(
                f"关系 {link_type} 由外键 {lt.foreign_key_property} 派生，请修改目标对象外键"
            )
        with self.transaction():
            self.conn.execute(
                "DELETE FROM links WHERE link_type = ? AND source_pk = ? AND target_pk = ?",
                (link_type, str(source_pk), str(target_pk)),
            )

    def _coerce_fk_param(self, object_type: str, fk_prop: str, raw_pk: str) -> Any:
        t = self.index.properties.get(object_type, {}).get(fk_prop)
        if t is not None and t.kind == "scalar":
            try:
                return coerce_value(raw_pk, t)
            except ValueError:
                return raw_pk
        return raw_pk

    def get_linked_objects_batch(
        self,
        object_type: str,
        pks: list[Any],
        navigation_name: str,
        *,
        actor: Actor | None = None,
        source_instances: list[ObjectInstance] | None = None,
    ) -> list[ObjectInstance]:
        nav = self.index.navigations.get(object_type, {}).get(navigation_name)
        if nav is None:
            raise StorageError(f"{object_type} 没有关系导航 {navigation_name}")
        lt = self.ontology.link_type(nav.link_api_name)
        assert lt is not None
        if not pks:
            return []
        if actor is not None and not self.can_view_object_type(actor, nav.target_type):
            return []

        unique_pks = list(dict.fromkeys(str(p) for p in pks))
        results: list[ObjectInstance] = []
        seen_target_pks: set[str] = set()

        if lt.foreign_key_property:
            fk = lt.foreign_key_property
            if nav.forward:
                if (
                    self._tx_depth == 0
                    and fk not in self.indexed_properties.get(lt.target_object_type, ())
                    and _SAFE_IDENT.fullmatch(fk)
                ):
                    self.ensure_property_index(lt.target_object_type, fk)
                fk_expr = self.json_path_expr(fk)
                coerced_pks = [self._coerce_fk_param(lt.target_object_type, fk, p) for p in unique_pks]
                for i in range(0, len(coerced_pks), _SQL_CHUNK):
                    chunk = coerced_pks[i : i + _SQL_CHUNK]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = self.conn.execute(
                        f"SELECT * FROM objects WHERE object_type = ? AND {fk_expr} IN ({placeholders}) ORDER BY rowid ASC",
                        (lt.target_object_type, *chunk),
                    ).fetchall()
                    for r in rows:
                        if r["pk"] in seen_target_pks:
                            continue
                        redacted = self._redact_instance(self._row_to_instance(r), actor)
                        if redacted is not None:
                            seen_target_pks.add(redacted.pk)
                            results.append(redacted)
            else:
                fk_vals: list[str] = []
                seen_fk: set[str] = set()
                if source_instances is not None:
                    for inst in source_instances:
                        v = inst.properties.get(fk)
                        if v is not None and str(v) not in seen_fk:
                            seen_fk.add(str(v))
                            fk_vals.append(str(v))
                else:
                    fk_expr = self.json_path_expr(fk)
                    for i in range(0, len(unique_pks), _SQL_CHUNK):
                        chunk = unique_pks[i : i + _SQL_CHUNK]
                        placeholders = ",".join("?" for _ in chunk)
                        rows = self.conn.execute(
                            f"SELECT {fk_expr} AS fk_val FROM objects WHERE object_type = ? AND pk IN ({placeholders}) ORDER BY rowid ASC",
                            (object_type, *chunk),
                        ).fetchall()
                        for r in rows:
                            v = r["fk_val"]
                            if v is not None and str(v) not in seen_fk:
                                seen_fk.add(str(v))
                                fk_vals.append(str(v))
                if fk_vals:
                    by_pk: dict[str, ObjectInstance] = {}
                    for i in range(0, len(fk_vals), _SQL_CHUNK):
                        chunk = fk_vals[i : i + _SQL_CHUNK]
                        placeholders = ",".join("?" for _ in chunk)
                        rows = self.conn.execute(
                            f"SELECT * FROM objects WHERE object_type = ? AND pk IN ({placeholders})",
                            (lt.source_object_type, *chunk),
                        ).fetchall()
                        for r in rows:
                            redacted = self._redact_instance(self._row_to_instance(r), actor)
                            if redacted is not None:
                                by_pk[redacted.pk] = redacted
                    for fv in fk_vals:
                        if fv in by_pk and fv not in seen_target_pks:
                            seen_target_pks.add(fv)
                            results.append(by_pk[fv])
            return results

        if nav.forward:
            join_col, filter_col = "target_pk", "source_pk"
        else:
            join_col, filter_col = "source_pk", "target_pk"
        for i in range(0, len(unique_pks), _SQL_CHUNK):
            chunk = unique_pks[i : i + _SQL_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT o.* FROM links l "
                f"JOIN objects o ON o.object_type = ? AND o.pk = l.{join_col} "
                f"WHERE l.link_type = ? AND l.{filter_col} IN ({placeholders}) "
                f"ORDER BY l.rowid ASC",
                (nav.target_type, lt.api_name, *chunk),
            ).fetchall()
            for r in rows:
                if r["pk"] in seen_target_pks:
                    continue
                redacted = self._redact_instance(self._row_to_instance(r), actor)
                if redacted is not None:
                    seen_target_pks.add(redacted.pk)
                    results.append(redacted)
        return results

    def get_linked_objects(
        self,
        object_type: str,
        pk: Any,
        navigation_name: str,
        *,
        actor: Actor | None = None,
    ) -> list[ObjectInstance]:
        return self.get_linked_objects_batch(
            object_type, [str(pk)], navigation_name, actor=actor
        )

    # ------------------------------------------------------------------
    # Seed loading & DataSourceBinding ingestion
    # ------------------------------------------------------------------
    def load_seed(self, seed: dict[str, Any]) -> None:
        with self.transaction():
            for ot_name, rows in seed.get("objects", {}).items():
                for row in rows:
                    self.put_object(ot_name, row)
            for link in seed.get("links", []):
                self.create_link(link["linkType"], link["sourcePk"], link["targetPk"])

    def import_rows(
        self, binding: DataSourceBinding, rows: list[dict[str, Any]]
    ) -> dict[str, Any]:
        ot = self._require_object_type(binding.object_type)
        imported = 0
        errors: list[dict[str, Any]] = []
        for idx, row in enumerate(rows, 1):
            try:
                props: dict[str, Any] = {}
                for prop_name, col_name in binding.property_mappings.items():
                    if col_name in row and row[col_name] != "":
                        props[prop_name] = row[col_name]
                if (
                    ot.primary_key not in props
                    and binding.primary_key_column in row
                    and row[binding.primary_key_column] not in ("", None)
                ):
                    props[ot.primary_key] = row[binding.primary_key_column]
                self.put_object(ot.api_name, props)
                imported += 1
            except (StorageError, ValueError, KeyError) as exc:
                errors.append({"row": idx, "error": str(exc)})
        return {"objectType": ot.api_name, "table": binding.table, "imported": imported, "errors": errors}

    def import_csv(self, binding: DataSourceBinding, csv_path: Path) -> dict[str, Any]:
        with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        return self.import_rows(binding, rows)

    def query(self, object_type: str, *, actor: Actor | None = None):
        return OntologyQuery(self, object_type, actor=actor)


# === Chainable Multi-Hop OntologyQuery ===
import re
from decimal import Decimal, InvalidOperation
from typing import Any



def _num(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _matches_op(left: Any, op: str, right: Any) -> bool:
    if op == "is_null":
        return left is None
    if op == "non_empty":
        if left is None:
            return False
        if isinstance(left, str):
            return bool(left.strip())
        if isinstance(left, (list, dict)):
            return len(left) > 0
        return True
    if left is None:
        return False
    if op in ("eq", "neq"):
        ln, rn = _num(left), _num(right)
        equal = (ln == rn) if (ln is not None and rn is not None) else (left == right)
        return equal if op == "eq" else not equal
    if op in ("lt", "lte", "gt", "gte"):
        ln, rn = _num(left), _num(right)
        if ln is not None and rn is not None:
            a, b = ln, rn
        elif isinstance(left, str) and isinstance(right, str):
            a, b = left, right
        else:
            return False
        return {"lt": a < b, "lte": a <= b, "gt": a > b, "gte": a >= b}[op]
    if op in ("in", "not_in"):
        if not isinstance(right, (list, tuple, set)):
            return False
        hit = any(_matches_op(left, "eq", item) for item in right)
        return hit if op == "in" else not hit
    if op == "contains":
        if isinstance(left, list):
            return any(_matches_op(item, "eq", right) for item in left)
        if isinstance(left, str) and isinstance(right, str):
            return right in left
        return False
    if op == "regex":
        return isinstance(left, str) and isinstance(right, str) and bool(re.fullmatch(right, left))
    raise StorageError(f"不支持的查询操作符 {op!r}")


class OntologyQuery:
    """Lazy, chainable query over ObjectStore respecting Role/Marking rules."""

    def __init__(
        self,
        store: ObjectStore,
        object_type: str,
        *,
        actor: Actor | None = None,
        _instances: list[ObjectInstance] | None = None,
        _limit: int | None = None,
    ):
        if store.ontology.object_type(object_type) is None:
            raise StorageError(f"未知对象类型 {object_type}")
        self._store = store
        self._object_type = object_type
        self._actor = actor
        self._predicates: list[tuple[str, str, Any]] = []
        self._search_term: str | None = None
        self._instances = _instances
        self._limit = _limit

    def _clone(self, **updates) -> "OntologyQuery":
        q = OntologyQuery(
            self._store,
            updates.get("object_type", self._object_type),
            actor=self._actor,
            _instances=updates.get("instances", self._instances),
            _limit=updates.get("limit", self._limit),
        )
        if "predicates" in updates:
            q._predicates = list(updates["predicates"])
        else:
            q._predicates = list(self._predicates)
        q._search_term = updates.get("search_term", self._search_term)
        return q

    def filter(self, **exact_matches: Any) -> "OntologyQuery":
        preds = list(self._predicates)
        for prop, val in exact_matches.items():
            self._check_readable_prop(prop)
            preds.append((prop, "eq", val))
        return self._clone(predicates=preds)

    def where(self, prop: str, op: str, value: Any = None) -> "OntologyQuery":
        self._check_readable_prop(prop)
        preds = list(self._predicates)
        preds.append((prop, op, value))
        return self._clone(predicates=preds)

    def search(self, keyword: str) -> "OntologyQuery":
        return self._clone(search_term=(keyword or "").strip().lower())

    def limit(self, n: int) -> "OntologyQuery":
        if n < 0:
            raise ValueError("limit 不能为负数")
        return self._clone(limit=n)

    def _check_readable_prop(self, prop: str) -> None:
        ot = self._store.ontology.object_type(self._object_type)
        assert ot is not None
        if prop not in ot.properties:
            raise StorageError(f"{self._object_type} 没有属性 {prop}")
        if self._actor is not None and not self._store.can_view_property(self._actor, self._object_type, prop):
            raise PermissionDeniedError(f"当前身份无权按受限属性 {self._object_type}.{prop} 过滤")

    def _compile_sql_predicates(
        self,
    ) -> tuple[list[str], list[Any], list[tuple[str, str, Any]]]:
        """Compile push-downable predicates to SQLite WHERE fragments + residual Python predicates."""
        sql_clauses: list[str] = ["object_type = ?"]
        sql_params: list[Any] = [self._object_type]
        residual: list[tuple[str, str, Any]] = []
        prop_types = self._store.index.properties.get(self._object_type, {})

        for prop, op, val in self._predicates:
            if op not in (
                "is_null", "non_empty", "eq", "neq", "lt", "lte", "gt", "gte",
                "in", "not_in", "contains", "regex",
            ):
                raise StorageError(f"不支持的查询操作符 {op!r}")
            t = prop_types.get(prop)
            if t is None or t.kind != "scalar" or not _SAFE_IDENT.fullmatch(prop):
                residual.append((prop, op, val))
                continue
            expr = self._store.json_path_expr(prop)
            if op == "is_null":
                sql_clauses.append(f"{expr} IS NULL")
                continue
            if (
                op in ("eq", "in", "lt", "lte", "gt", "gte")
                and self._store._tx_depth == 0
                and prop not in self._store.indexed_properties.get(self._object_type, ())
            ):
                self._store.ensure_property_index(self._object_type, prop)

            if t.name in ("string", "date", "timestamp"):
                if op == "eq" and isinstance(val, str) and _num(val) is None:
                    sql_clauses.append(f"{expr} = ?")
                    sql_params.append(val)
                    continue
                if op == "neq" and isinstance(val, str) and _num(val) is None:
                    sql_clauses.append(f"({expr} IS NOT NULL AND {expr} != ?)")
                    sql_params.append(val)
                    continue
                if op in ("lt", "lte", "gt", "gte") and isinstance(val, str) and _num(val) is None:
                    sql_op = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[op]
                    sql_clauses.append(f"{expr} {sql_op} ?")
                    sql_params.append(val)
                    continue
                if (
                    op in ("in", "not_in")
                    and isinstance(val, (list, tuple, set))
                    and all(isinstance(x, str) and _num(x) is None for x in val)
                ):
                    seq = list(val)
                    if not seq:
                        sql_clauses.append("0 = 1" if op == "in" else f"{expr} IS NOT NULL")
                    else:
                        ph = ",".join("?" for _ in seq)
                        if op == "in":
                            sql_clauses.append(f"{expr} IN ({ph})")
                        else:
                            sql_clauses.append(f"({expr} IS NOT NULL AND {expr} NOT IN ({ph}))")
                        sql_params.extend(seq)
                    continue
            elif t.name in ("integer", "long") and isinstance(val, int) and not isinstance(val, bool):
                if op == "eq":
                    sql_clauses.append(f"{expr} = ?")
                    sql_params.append(val)
                    continue
                if op == "neq":
                    sql_clauses.append(f"({expr} IS NOT NULL AND {expr} != ?)")
                    sql_params.append(val)
                    continue
                if op in ("lt", "lte", "gt", "gte"):
                    sql_op = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}[op]
                    sql_clauses.append(f"{expr} {sql_op} ?")
                    sql_params.append(val)
                    continue
            elif t.name == "boolean" and isinstance(val, bool) and op in ("eq", "neq"):
                bval = 1 if val else 0
                if op == "eq":
                    sql_clauses.append(f"{expr} = ?")
                else:
                    sql_clauses.append(f"({expr} IS NOT NULL AND {expr} != ?)")
                sql_params.append(bval)
                continue

            residual.append((prop, op, val))

        if self._search_term:
            like_pat = f"%{self._search_term}%"
            sql_clauses.append("(LOWER(pk) LIKE ? OR LOWER(properties_json) LIKE ?)")
            sql_params.extend([like_pat, like_pat])

        return sql_clauses, sql_params, residual

    def _resolve_current(self, *, apply_limit: bool = False) -> list[ObjectInstance]:
        if self._actor is not None and not self._store.can_view_object_type(self._actor, self._object_type):
            return []

        if self._instances is None:
            sql_clauses, sql_params, residual = self._compile_sql_predicates()
            where_sql = " AND ".join(sql_clauses)
            can_push_limit = (
                apply_limit
                and self._limit is not None
                and not residual
                and not self._search_term
            )
            limit_sql = f" LIMIT {int(self._limit)}" if can_push_limit else ""
            rows = self._store.conn.execute(
                f"SELECT * FROM objects WHERE {where_sql} ORDER BY rowid ASC{limit_sql}",
                sql_params,
            ).fetchall()
            items: list[ObjectInstance] = []
            for r in rows:
                redacted = self._store._redact_instance(self._store._row_to_instance(r), self._actor)
                if redacted is not None:
                    items.append(redacted)
        else:
            items = list(self._instances)
            residual = list(self._predicates)
            for _, op, _ in residual:
                if op not in (
                    "is_null", "non_empty", "eq", "neq", "lt", "lte", "gt", "gte",
                    "in", "not_in", "contains", "regex",
                ):
                    raise StorageError(f"不支持的查询操作符 {op!r}")

        if residual:
            items = [
                inst
                for inst in items
                if all(_matches_op(inst.properties.get(p), op, val) for p, op, val in residual)
            ]

        if self._search_term:
            term = self._search_term
            matched = []
            for inst in items:
                if term in inst.pk.lower() or any(
                    term in str(v).lower() for v in inst.properties.values() if v is not None
                ):
                    matched.append(inst)
            items = matched
        return items

    def navigate(self, navigation_name: str) -> "OntologyQuery":
        nav = self._store.index.navigations.get(self._object_type, {}).get(navigation_name)
        if nav is None:
            raise StorageError(f"{self._object_type} 没有关系导航 {navigation_name}")
        current = self._resolve_current(apply_limit=True)
        next_items = self._store.get_linked_objects_batch(
            self._object_type,
            [inst.pk for inst in current],
            navigation_name,
            actor=self._actor,
            source_instances=current,
        )
        return OntologyQuery(
            self._store,
            nav.target_type,
            actor=self._actor,
            _instances=next_items,
        )

    def all(self) -> list[ObjectInstance]:
        items = self._resolve_current(apply_limit=True)
        if self._limit is not None:
            items = items[: self._limit]
        return items

    def first(self) -> ObjectInstance | None:
        items = self.limit(1).all()
        return items[0] if items else None

    def count(self) -> int:
        if self._actor is not None and not self._store.can_view_object_type(self._actor, self._object_type):
            return 0
        if self._instances is None and not self._search_term:
            sql_clauses, sql_params, residual = self._compile_sql_predicates()
            if not residual:
                where_sql = " AND ".join(sql_clauses)
                n = self._store.conn.execute(
                    f"SELECT COUNT(*) AS c FROM objects WHERE {where_sql}",
                    sql_params,
                ).fetchone()["c"]
                if self._limit is not None:
                    return min(int(n), self._limit)
                return int(n)
        return len(self.all())

    def pks(self) -> list[str]:
        if self._actor is not None and not self._store.can_view_object_type(self._actor, self._object_type):
            return []
        if self._instances is None and not self._search_term:
            sql_clauses, sql_params, residual = self._compile_sql_predicates()
            if not residual:
                where_sql = " AND ".join(sql_clauses)
                limit_sql = f" LIMIT {int(self._limit)}" if self._limit is not None else ""
                rows = self._store.conn.execute(
                    f"SELECT pk FROM objects WHERE {where_sql} ORDER BY rowid ASC{limit_sql}",
                    sql_params,
                ).fetchall()
                return [r["pk"] for r in rows]
        return [inst.pk for inst in self.all()]

    def aggregate(
        self,
        *,
        metrics: list[dict[str, Any]] | None = None,
        group_by: list[str] | None = None,
    ) -> dict[str, Any]:
        """Compute Palantir-style Object Set aggregations (count/sum/avg/min/max + groupBy)."""
        if self._actor is not None and not self._store.can_view_object_type(self._actor, self._object_type):
            return {"objectType": self._object_type, "groups": []}
        groups_cols = list(group_by or [])
        for g in groups_cols:
            self._check_readable_prop(g)
        metric_specs = list(metrics or [{"fn": "count", "alias": "count"}])
        normalized_metrics: list[tuple[str, str | None, str]] = []
        for m in metric_specs:
            fn = str(m.get("fn") or m.get("agg") or "count").lower()
            if fn not in ("count", "sum", "avg", "min", "max"):
                raise StorageError(f"不支持的聚合函数 {fn!r}")
            prop = m.get("property")
            if fn != "count" and not prop:
                raise StorageError(f"聚合 {fn} 必须指定 property")
            if prop:
                self._check_readable_prop(prop)
            alias = str(m.get("alias") or (f"{prop}_{fn}" if prop else "count"))
            normalized_metrics.append((fn, prop, alias))

        # Fast SQLite count shortcut when only count() with no group_by
        if not groups_cols and normalized_metrics == [("count", None, normalized_metrics[0][2])]:
            return {
                "objectType": self._object_type,
                "groups": [{normalized_metrics[0][2]: self.count()}],
            }

        needed_props = list(
            dict.fromkeys([*groups_cols, *(p for _, p, _ in normalized_metrics if p)])
        )
        # Fast SQLite JSON-column projection when querying base table without residual Python predicates
        if (
            self._instances is None
            and not self._search_term
            and all(_SAFE_IDENT.fullmatch(p) for p in needed_props)
        ):
            sql_clauses, sql_params, residual = self._compile_sql_predicates()
            if not residual:
                where_sql = " AND ".join(sql_clauses)
                limit_sql = f" LIMIT {int(self._limit)}" if self._limit is not None else ""
                proj = (
                    ", ".join(f"{self._store.json_path_expr(p)} AS p_{i}" for i, p in enumerate(needed_props))
                    if needed_props
                    else "1 AS p_0"
                )
                rows = self._store.conn.execute(
                    f"SELECT {proj} FROM objects WHERE {where_sql} ORDER BY rowid ASC{limit_sql}",
                    sql_params,
                ).fetchall()
                records = [
                    {p: r[f"p_{i}"] for i, p in enumerate(needed_props)}
                    for r in rows
                ]
                return {
                    "objectType": self._object_type,
                    "groups": _compute_groups(records, groups_cols, normalized_metrics),
                }

        items = self.all()
        records = [inst.properties for inst in items]
        return {
            "objectType": self._object_type,
            "groups": _compute_groups(records, groups_cols, normalized_metrics),
        }


def _compute_groups(
    records: list[dict[str, Any]],
    groups_cols: list[str],
    normalized_metrics: list[tuple[str, str | None, str]],
) -> list[dict[str, Any]]:
    buckets: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    if not groups_cols:
        buckets[()] = records
    else:
        for rec in records:
            key = tuple(rec.get(g) for g in groups_cols)
            buckets.setdefault(key, []).append(rec)
    out: list[dict[str, Any]] = []
    for key, rows in buckets.items():
        row_dict: dict[str, Any] = {g: key[i] for i, g in enumerate(groups_cols)}
        for fn, prop, alias in normalized_metrics:
            row_dict[alias] = _eval_agg_metric(fn, prop, rows)
        out.append(row_dict)
    return out


def _eval_agg_metric(fn: str, prop: str | None, rows: list[dict[str, Any]]) -> Any:
    if fn == "count":
        if not prop:
            return len(rows)
        return sum(1 for r in rows if r.get(prop) is not None)
    vals = [r.get(prop) for r in rows if prop and r.get(prop) is not None]
    if not vals:
        return "0" if fn == "sum" else None
    if fn in ("sum", "avg"):
        nums = [_to_decimal(v) for v in vals]
        clean = [d for d in nums if d is not None]
        if not clean:
            return "0" if fn == "sum" else None
        total = sum(clean, Decimal("0"))
        res = total if fn == "sum" else (total / Decimal(len(clean)))
        return format(res.normalize(), "f") if res != 0 else "0"
    # min / max
    best = vals[0]
    for v in vals[1:]:
        cmp = _compare_ordered(v, best)
        if (fn == "min" and cmp < 0) or (fn == "max" and cmp > 0):
            best = v
    return best


# === Zero-eval Declarative RuleEvaluator ===
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any



@dataclass
class SessionContext:
    """Deterministic runtime session context for pre-action guardrails.

    - ``authenticated_user_id``: set deterministically by identity lookup tool returns.
    - ``user_confirmed``: set deterministically by the host-side propose->confirm protocol
      (never self-asserted by the agent LLM).
    """
    authenticated_user_id: str | None = None
    user_confirmed: bool | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SessionContext | None":
        if not data:
            return None
        return cls(
            authenticated_user_id=data.get("authenticatedUserId") or data.get("authenticated_user_id"),
            user_confirmed=data.get("userConfirmed") if "userConfirmed" in data else data.get("user_confirmed"),
        )


@dataclass
class EvalContext:
    store: ObjectStore
    idx: OntologyIndex
    params: dict[str, Any]         # resolved ObjectInstance / list[ObjectInstance] / coerced scalars
    param_types: dict[str, TypeRef]
    actor: Actor
    now_iso: str
    created: dict[str, ObjectInstance] = field(default_factory=dict)
    session: SessionContext | None = None


@dataclass
class EvaluationNode:
    passed: bool
    kind: str
    summary: str
    left_path: str | None = None
    left_value: Any = None
    op: str | None = None
    right_value: Any = None
    children: list["EvaluationNode"] = field(default_factory=list)
    missing: bool = False  # A missing operand leaves the truth value unknown, even under NOT.

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "passed": self.passed,
            "kind": self.kind,
            "summary": self.summary,
        }
        if self.left_path is not None:
            d["leftPath"] = self.left_path
            d["leftValue"] = _serialize_value(self.left_value)
        if self.op is not None:
            d["op"] = self.op
        if self.right_value is not None:
            d["rightValue"] = _serialize_value(self.right_value)
        if self.children:
            d["children"] = [c.to_dict() for c in self.children]
        return d


def _serialize_value(val: Any) -> Any:
    if isinstance(val, ObjectInstance):
        return f"{val.object_type}({val.pk})"
    if isinstance(val, list):
        return [_serialize_value(v) for v in val]
    return val


def eval_path(path: str, ctx: EvalContext) -> Any:
    """Resolve a validated DSL path against runtime objects and parameters."""
    if path == "now()":
        return ctx.now_iso
    segs = path.split(".")
    root = segs[0]
    if root == "user":
        if segs[1:] == ["id"]:
            return ctx.actor.id
        if segs[1:] == ["roles"]:
            return list(ctx.actor.roles)
        raise StorageError(f"不支持的 user 路径 {path!r}")
    if root == "session":
        if ctx.session is None:
            return None
        key = segs[1] if len(segs) == 2 else ""
        if key == "authenticatedUserId":
            return ctx.session.authenticated_user_id
        if key == "userConfirmed":
            return ctx.session.user_confirmed
        raise StorageError(f"不支持的 session 路径 {path!r}")
    if root == "param":
        if segs[1] not in ctx.params:
            return None
        current: Any = ctx.params[segs[1]]
        rest = segs[2:]
    elif root == "created":
        if segs[1] not in ctx.created:
            raise StorageError(f"created 引用 {segs[1]} 尚未创建")
        current = ctx.created[segs[1]]
        rest = segs[2:]
    else:
        raise StorageError(f"不支持的路径根 {path!r}")

    for seg in rest:
        if current is None:
            return None
        if not isinstance(current, ObjectInstance):
            raise StorageError(f"路径 {path!r} 在 {seg!r} 处遇到非对象值 {current!r}")
        ot = ctx.store.ontology.object_type(current.object_type)
        if ot is None:
            return None
        if seg in ot.properties:
            current = current.properties.get(seg)
            continue
        nav = ctx.idx.navigations.get(current.object_type, {}).get(seg)
        if nav is None:
            raise StorageError(f"{current.object_type} 没有属性或导航 {seg!r}")
        linked = ctx.store.get_linked_objects(current.object_type, current.pk, seg, actor=None)
        if nav.many:
            current = linked
        else:
            current = linked[0] if linked else None
    return current


def _expr_label(expr: Any) -> str:
    if isinstance(expr, str):
        return expr
    if isinstance(expr, AggExpr):
        return f"{expr.agg}({expr.path}{'.' + expr.property if expr.property else ''})"
    if isinstance(expr, FnCallExpr):
        return f"fn:{expr.fn}()"
    if isinstance(expr, dict):
        if "agg" in expr:
            return f"{expr['agg']}({expr.get('path', '')})"
        if "fn" in expr:
            return f"fn:{expr['fn']}()"
    return str(expr)


def resolve_operand(operand: Any, ctx: EvalContext) -> Any:
    if isinstance(operand, Const):
        return operand.const
    if isinstance(operand, AggExpr):
        items = eval_path(operand.path, ctx) or []
        if not isinstance(items, list):
            items = [items]
        recs = [
            inst.properties
            for inst in items
            if isinstance(inst, ObjectInstance)
            and all(_matches_op(inst.properties.get(k), "eq", v) for k, v in (operand.where or {}).items())
        ]
        return _eval_agg_metric(operand.agg, operand.property, recs)
    if isinstance(operand, FnCallExpr):
        resolved_args = [resolve_operand(a, ctx) for a in operand.args]
        return ctx.store.call_function(operand.fn, *resolved_args)
    if isinstance(operand, dict):
        if "const" in operand:
            return operand["const"]
        if "agg" in operand:
            return resolve_operand(AggExpr.model_validate(operand), ctx)
        if "fn" in operand:
            return resolve_operand(FnCallExpr.model_validate(operand), ctx)
    return eval_path(operand, ctx)


def _to_decimal(val: Any) -> Decimal | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val))
    if isinstance(val, str):
        try:
            return Decimal(val.strip())
        except InvalidOperation:
            return None
    return None


def _to_temporal(val: Any) -> datetime | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    try:
        if "T" in s or " " in s:
            return datetime.fromisoformat(s)
        return datetime.combine(date.fromisoformat(s), datetime.min.time())
    except ValueError:
        return None


def _equal_values(a: Any, b: Any, operand_type: TypeRef | None = None) -> bool:
    if isinstance(a, ObjectInstance) and isinstance(b, ObjectInstance):
        return a.object_type == b.object_type and a.pk == b.pk
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if operand_type and operand_type.kind in ("scalar", "array"):
        if operand_type.name in NUMERIC:
            da, db = _to_decimal(a), _to_decimal(b)
            return da is not None and db is not None and da == db
        if operand_type.name in ("date", "timestamp"):
            ta, tb = _to_temporal(a), _to_temporal(b)
            if ta is not None and tb is not None:
                return ta == tb
    return a == b


def _compare_ordered(a: Any, b: Any) -> int:
    da, db = _to_decimal(a), _to_decimal(b)
    if da is not None and db is not None:
        return -1 if da < db else (1 if da > db else 0)
    ta, tb = _to_temporal(a), _to_temporal(b)
    if ta is not None and tb is not None:
        if ta.tzinfo != tb.tzinfo:
            ta, tb = ta.replace(tzinfo=None), tb.replace(tzinfo=None)
        return -1 if ta < tb else (1 if ta > tb else 0)
    raise StorageError(f"无法进行大小比较：{a!r} vs {b!r}")


def evaluate_condition(cond: Condition, ctx: EvalContext) -> EvaluationNode:
    if isinstance(cond, AllCondition):
        children = [evaluate_condition(c, ctx) for c in cond.all]
        passed = all(c.passed for c in children)
        return EvaluationNode(
            passed=passed,
            kind="all",
            missing=not passed and all(c.passed or c.missing for c in children),
            summary="全部条件满足" if passed else "存在不满足的子条件",
            children=children,
        )
    if isinstance(cond, AnyCondition):
        children = [evaluate_condition(c, ctx) for c in cond.any]
        passed = any(c.passed for c in children)
        return EvaluationNode(
            passed=passed,
            kind="any",
            missing=not passed and any(c.missing for c in children),
            summary="至少一个条件满足" if passed else "所有备选条件均不满足",
            children=children,
        )
    if isinstance(cond, NotCondition):
        child = evaluate_condition(cond.not_, ctx)
        passed = not child.passed and not child.missing
        return EvaluationNode(
            passed=passed,
            kind="not",
            missing=child.missing,
            summary="取反条件满足" if passed else "取反条件不满足",
            children=[child],
        )

    assert isinstance(cond, Comparison)
    left_label = _expr_label(cond.left)
    left_val = resolve_operand(cond.left, ctx)
    right_val = None if cond.right is None else resolve_operand(cond.right, ctx)
    op = cond.op

    if op == "is_null":
        passed = left_val is None
        return EvaluationNode(
            passed, "comparison", f"{left_label} {'为空' if passed else '不为空'}",
            left_label, left_val, op, None,
        )
    if op == "non_empty":
        if left_val is None:
            passed = False
        elif isinstance(left_val, str):
            passed = bool(left_val.strip())
        elif isinstance(left_val, (list, dict)):
            passed = len(left_val) > 0
        else:
            passed = True
        return EvaluationNode(
            passed, "comparison", f"{left_label} {'非空' if passed else '为空或缺失'}",
            left_label, left_val, op, None,
        )

    if left_val is None or right_val is None:
        return EvaluationNode(
            False, "comparison", f"值缺失：{left_label}={_serialize_value(left_val)!r}",
            left_label, left_val, op, right_val, missing=True,
        )

    if op in ("count_eq", "count_gt", "count_lt", "count_lte", "count_gte"):
        n = len(left_val) if isinstance(left_val, list) else 0
        target = int(right_val)
        passed = {
            "count_eq": n == target,
            "count_gt": n > target,
            "count_lt": n < target,
            "count_lte": n <= target,
            "count_gte": n >= target,
        }[op]
        return EvaluationNode(
            passed, "comparison", f"{left_label} 数量={n} ({op} {target}) -> {passed}",
            left_label, n, op, target,
        )
    if op in ("eq", "neq", "in", "not_in", "contains"):
        operand_type = resolve_expr_type(
            ctx.idx, cond.left, ctx.param_types, {k: obj.object_type for k, obj in ctx.created.items()}
        )
        if op in ("eq", "neq"):
            equal = _equal_values(left_val, right_val, operand_type)
            passed = equal if op == "eq" else not equal
        elif op == "contains":
            passed = isinstance(left_val, list) and any(
                _equal_values(item, right_val, operand_type) for item in left_val
            )
        else:
            passed = False
            if isinstance(right_val, list):
                found = any(_equal_values(left_val, item, operand_type) for item in right_val)
                passed = found if op == "in" else not found
    elif op in ("lt", "lte", "gt", "gte"):
        cmp = _compare_ordered(left_val, right_val)
        passed = {"lt": cmp < 0, "lte": cmp <= 0, "gt": cmp > 0, "gte": cmp >= 0}[op]
    elif op == "regex":
        passed = isinstance(left_val, str) and isinstance(right_val, str) and bool(
            re.fullmatch(right_val, left_val)
        )
    else:
        raise StorageError(f"未知操作符 {op!r}")

    return EvaluationNode(
        passed,
        "comparison",
        f"{left_label}({_serialize_value(left_val)!r}) {op} {_serialize_value(right_val)!r} -> {passed}",
        left_label,
        left_val,
        op,
        right_val,
    )


# === Transactional ActionExecutor, Proposals & Hash-Chained AuditLog ===
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal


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
        session: SessionContext | None = None,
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
            session=session,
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
        session: SessionContext | None = None,
    ) -> ActionResult:
        res, _, _, now = self._validate_internal(
            action_api_name, parameters, actor, mode="validate", session=session
        )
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
        session: SessionContext | None = None,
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
            action_api_name, parameters, actor, mode="apply", session=session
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
            session=session,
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

    def _eval_mappings(
        self,
        mappings: dict[str, Any],
        ctx: EvalContext,
        *,
        target_object_type: str | None = None,
    ) -> dict[str, Any]:
        import uuid as _uuid

        ot = self.store.ontology.object_type(target_object_type) if target_object_type else None
        props: dict[str, Any] = {}
        for prop_name, operand in mappings.items():
            if isinstance(operand, str) and operand == "auto()":
                pdef = ot.properties.get(prop_name) if ot is not None else None
                dtype = (pdef.data_type or "string").strip() if pdef is not None else "string"
                seed_str = f"{ctx.now_iso}:{ctx.actor.id}:{target_object_type or ''}:{prop_name}"
                det_uuid = str(_uuid.uuid5(_uuid.NAMESPACE_OID, seed_str))
                if dtype == "string":
                    val: Any = det_uuid
                elif dtype in {"integer", "long"}:
                    val = int(det_uuid.replace("-", "")[:12], 16) % (10**9)
                elif dtype == "double":
                    val = 0.0
                elif dtype == "decimal":
                    val = "0.00"
                elif dtype == "boolean":
                    val = False
                elif dtype == "date":
                    val = ctx.now_iso[:10]
                elif dtype == "timestamp":
                    val = ctx.now_iso
                elif dtype.startswith("array<"):
                    val = []
                else:
                    val = det_uuid
            else:
                val = resolve_operand(operand, ctx)
            if isinstance(val, ObjectInstance):
                val = val.pk
            if val is not None:
                props[prop_name] = val
        return props

    def _execute_rule(self, rule: Any, ctx: EvalContext) -> dict[str, Any]:
        if isinstance(rule, CreateObjectRule):
            props = self._eval_mappings(rule.property_mappings, ctx, target_object_type=rule.object_type)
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
            props = self._eval_mappings(rule.property_mappings, ctx, target_object_type=rule.object_type)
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
