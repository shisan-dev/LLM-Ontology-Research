"""SQLite-backed ObjectStore, DataSourceBinding, Marking/Role filtering and schema checks."""
from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .dsl import OntologyIndex
from .io import ontology_from_data, ontology_to_data
from .schema import ObjectTypeDef, Ontology, PropertyDef
from .types import coerce_value, parse_property_type
from .validate import check_ontology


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
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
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

    def _redact_instance(self, inst: ObjectInstance, actor: Actor | None) -> ObjectInstance | None:
        if actor is None:
            return inst
        if not self.can_view_object_type(actor, inst.object_type):
            return None
        ot = self.ontology.object_type(inst.object_type)
        assert ot is not None
        held = self.actor_markings(actor)
        visible_props = {
            k: v
            for k, v in inst.properties.items()
            if k in ot.properties and set(ot.properties[k].marking_ids) <= held
        }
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

    def get_linked_objects(
        self,
        object_type: str,
        pk: Any,
        navigation_name: str,
        *,
        actor: Actor | None = None,
    ) -> list[ObjectInstance]:
        nav = self.index.navigations.get(object_type, {}).get(navigation_name)
        if nav is None:
            raise StorageError(f"{object_type} 没有关系导航 {navigation_name}")
        lt = self.ontology.link_type(nav.link_api_name)
        assert lt is not None
        pk_str = str(pk)

        if actor is not None and not self.can_view_object_type(actor, nav.target_type):
            return []

        results: list[ObjectInstance] = []
        if lt.foreign_key_property:
            fk = lt.foreign_key_property
            if nav.forward:
                for inst in self.list_objects(lt.target_object_type):
                    val = inst.properties.get(fk)
                    if val is not None and str(val) == pk_str:
                        redacted = self._redact_instance(inst, actor)
                        if redacted is not None:
                            results.append(redacted)
            else:
                src_inst = self.get_object(object_type, pk_str)
                if src_inst is not None:
                    fk_val = src_inst.properties.get(fk)
                    if fk_val is not None:
                        tgt = self.get_object(lt.source_object_type, str(fk_val), actor=actor)
                        if tgt is not None:
                            results.append(tgt)
            return results

        if nav.forward:
            rows = self.conn.execute(
                "SELECT target_pk AS other_pk FROM links WHERE link_type = ? AND source_pk = ? ORDER BY rowid ASC",
                (lt.api_name, pk_str),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT source_pk AS other_pk FROM links WHERE link_type = ? AND target_pk = ? ORDER BY rowid ASC",
                (lt.api_name, pk_str),
            ).fetchall()
        for r in rows:
            tgt = self.get_object(nav.target_type, r["other_pk"], actor=actor)
            if tgt is not None:
                results.append(tgt)
        return results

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
        from .query import OntologyQuery
        return OntologyQuery(self, object_type, actor=actor)
