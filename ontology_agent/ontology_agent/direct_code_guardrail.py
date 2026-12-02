"""Phase 3 Exp 1A — Direct Offline Python/SQL Precondition Synthesis Guardrail.

Controlled-variable baseline addressing reviewer critique M2:
  "Does ActOnto's gain come merely from querying SQLite offline-compiled rules,
   or from Object/Link/Action three-layer ontology induction + N:1 BFS Ownership
   Calibration + Entity-Authoritative Binding + zero-eval AST execution?"

Control variables kept strictly identical to ActOnto:
- Same offline compiler model (``deepseek-v4-pro``, temperature=0.1).
- Same raw domain SOP text (``policy.md`` / ``sop.txt``).
- Same tool signatures (Option A: no docstrings).
- Equivalent read-only SQLite access to the domain's native relational tables
  (NO Object/Link/Action ontology modeling, NO RIO/BFS ownership graph, NO
  Entity-Authoritative compile-time lint).
- Same runtime session state ``{"authenticated_user_id": ..., "user_confirmed": ...}``.
"""
from __future__ import annotations

import ast
import copy
import datetime
import json
import math
import re
import sqlite3
from pathlib import Path
from typing import Any

from .runtime import SessionContext


# ---------------------------------------------------------------------------
# 1. Native Relational SQLite DDL & Read-Only Projections (No Ontology Layer)
# ---------------------------------------------------------------------------

RETAIL_RAW_DDL = """\
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    first_name TEXT,
    last_name TEXT,
    email TEXT,
    zip TEXT,
    address_json TEXT,
    payment_methods_json TEXT,
    orders_json TEXT
);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    user_id TEXT,
    status TEXT,
    address_json TEXT,
    items_json TEXT,
    fulfillments_json TEXT,
    payment_history_json TEXT
);

CREATE TABLE order_items (
    order_id TEXT,
    item_id TEXT,
    product_id TEXT,
    name TEXT,
    price REAL,
    options_json TEXT
);

CREATE TABLE products (
    product_id TEXT PRIMARY KEY,
    name TEXT,
    variants_json TEXT
);

CREATE TABLE product_variants (
    product_id TEXT,
    item_id TEXT,
    price REAL,
    available INTEGER,
    options_json TEXT
);
"""

AIRLINE_RAW_DDL = """\
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    first_name TEXT,
    last_name TEXT,
    email TEXT,
    dob TEXT,
    membership TEXT,
    address_json TEXT,
    payment_methods_json TEXT,
    saved_passengers_json TEXT,
    reservations_json TEXT
);

CREATE TABLE reservations (
    reservation_id TEXT PRIMARY KEY,
    user_id TEXT,
    origin TEXT,
    destination TEXT,
    flight_type TEXT,
    cabin TEXT,
    created_at TEXT,
    total_baggages INTEGER,
    nonfree_baggages INTEGER,
    insurance TEXT,
    flights_json TEXT,
    passengers_json TEXT,
    payment_history_json TEXT
);

CREATE TABLE reservation_flights (
    reservation_id TEXT,
    flight_number TEXT,
    date TEXT,
    origin TEXT,
    destination TEXT,
    price REAL
);

CREATE TABLE flights (
    flight_number TEXT PRIMARY KEY,
    origin TEXT,
    destination TEXT,
    scheduled_departure_time_est TEXT,
    scheduled_arrival_time_est TEXT,
    dates_json TEXT
);

CREATE TABLE flight_dates (
    flight_number TEXT,
    date TEXT,
    status TEXT,
    available_seats_json TEXT,
    prices_json TEXT
);
"""

PATIENT_INTAKE_COLUMNS = (
    "patient_id", "first_name", "last_name", "date_of_birth", "patient_age",
    "gender_identity", "race_ethnicity", "preferred_language", "marital_status",
    "previous_surgeries", "chronic_conditions", "family_history",
    "current_medications", "vaccination_status", "blood_type",
    "smoking_status", "alcohol_consumption", "exercise_frequency",
    "diet_type", "sleep_hours", "insurance_provider", "policy_number",
    "group_number", "coverage_start_date", "insurance_type",
    "drug_allergies", "food_allergies", "environmental_allergies",
    "allergy_severity", "emergency_contact_name",
    "emergency_contact_relationship", "emergency_contact_phone",
    "preferred_pharmacy_name", "preferred_pharmacy_address", "pharmacy_phone",
    "prescription_insurance_validation", "insurance_validation",
    "life_style_risk_level", "overall_risk_level", "pharmacy_check",
)

CUSTOMER_SERVICE_COLUMNS = (
    "account_id", "is_account_id_valid", "authentication_history",
    "is_authenticated", "session_token", "ticket_id", "account_status",
    "reason_for_account_status", "overdue_payment_status",
    "account_suspension_status", "eligible_for_support", "service_area_code",
    "outage_detected", "outage_id", "radius_miles", "outage_impact_score",
    "expected_outage_resolution_time", "diagnostic_needed", "service_type",
    "subscribed_bandwidth", "service_metrics", "timestamp_diagnostics_started",
    "timestamp_diagnostics_completed", "root_causes", "latency_issue",
    "stability_issue", "bandwidth_issue", "timestamp_troubleshooting_started",
    "timestamp_troubleshooting_completed", "troubleshooting_steps",
    "service_metrics_post_troubleshooting", "metrics_improved_post_troubleshooting",
    "escalation_required", "escalation_ticket_id", "escalation_team",
    "escalation_reason",
)


def _table_ddl_from_columns(table_name: str, pk_col: str, cols: tuple[str, ...]) -> str:
    defs = []
    for c in cols:
        defs.append(f"    {c} TEXT PRIMARY KEY" if c == pk_col else f"    {c} TEXT")
    return f"CREATE TABLE {table_name} (\n" + ",\n".join(defs) + "\n);\n"


PATIENT_INTAKE_RAW_DDL = _table_ddl_from_columns("patients", "patient_id", PATIENT_INTAKE_COLUMNS)
CUSTOMER_SERVICE_RAW_DDL = _table_ddl_from_columns("accounts", "account_id", CUSTOMER_SERVICE_COLUMNS)


def get_domain_sqlite_ddl(domain: str) -> str:
    if domain == "retail":
        return RETAIL_RAW_DDL
    if domain == "airline":
        return AIRLINE_RAW_DDL
    if domain == "patient_intake":
        return PATIENT_INTAKE_RAW_DDL
    if domain == "customer_service":
        return CUSTOMER_SERVICE_RAW_DDL
    raise ValueError(f"Unsupported domain for direct_code SQLite DDL: {domain!r}")


def get_domain_schema_catalog(domain: str) -> dict[str, set[str]]:
    """Return ``{table_name: {col_names}}`` from the domain's SQLite DDL."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(get_domain_sqlite_ddl(domain))
    catalog: dict[str, set[str]] = {}
    for (tname,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({tname})")}
        catalog[tname] = cols
    conn.close()
    return catalog


def _to_plain(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_plain(v) for v in obj]
    return obj


def _jdump(val: Any) -> str:
    return json.dumps(_to_plain(val), ensure_ascii=False, default=str)


def build_retail_raw_sqlite(
    db: Any,
    *,
    scope_user_ids: set[str] | None = None,
    scope_order_ids: set[str] | None = None,
) -> sqlite3.Connection:
    """Project tau2-bench Retail DB into native relational SQLite (read-only)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(RETAIL_RAW_DDL)

    users_map = getattr(db, "users", None) or (db.get("users", {}) if isinstance(db, dict) else {})
    orders_map = getattr(db, "orders", None) or (db.get("orders", {}) if isinstance(db, dict) else {})
    products_map = getattr(db, "products", None) or (db.get("products", {}) if isinstance(db, dict) else {})

    # Determine scoped IDs if provided (while always including related owner/orders/products)
    u_ids = set(scope_user_ids or set())
    o_ids = set(scope_order_ids or set())
    if o_ids:
        for oid in list(o_ids):
            o_raw = orders_map.get(oid)
            if o_raw is not None:
                od = _to_plain(o_raw)
                if od.get("user_id"):
                    u_ids.add(str(od["user_id"]))
    if u_ids:
        for uid in list(u_ids):
            u_raw = users_map.get(uid)
            if u_raw is not None:
                ud = _to_plain(u_raw)
                for oid in ud.get("orders") or []:
                    o_ids.add(str(oid))

    use_scope = bool(scope_user_ids is not None or scope_order_ids is not None)
    user_items = [(uid, users_map[uid]) for uid in u_ids if uid in users_map] if use_scope else list(users_map.items())
    order_items_src = [(oid, orders_map[oid]) for oid in o_ids if oid in orders_map] if use_scope else list(orders_map.items())

    for uid, u_raw in user_items:
        u = _to_plain(u_raw)
        name = u.get("name") or {}
        addr = u.get("address") or {}
        conn.execute(
            "INSERT OR REPLACE INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(u.get("user_id") or uid),
                str(name.get("first_name") or ""),
                str(name.get("last_name") or ""),
                str(u.get("email") or ""),
                str(addr.get("zip") or ""),
                _jdump(addr),
                _jdump(u.get("payment_methods") or {}),
                _jdump(u.get("orders") or []),
            ),
        )

    needed_pids: set[str] = set()
    for oid, o_raw in order_items_src:
        o = _to_plain(o_raw)
        oid_s = str(o.get("order_id") or oid)
        conn.execute(
            "INSERT OR REPLACE INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                oid_s,
                str(o.get("user_id") or ""),
                str(o.get("status") or ""),
                _jdump(o.get("address") or {}),
                _jdump(o.get("items") or []),
                _jdump(o.get("fulfillments") or []),
                _jdump(o.get("payment_history") or []),
            ),
        )
        for it in o.get("items") or []:
            pid = str(it.get("product_id") or "")
            if pid:
                needed_pids.add(pid)
            conn.execute(
                "INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?)",
                (
                    oid_s,
                    str(it.get("item_id") or ""),
                    pid,
                    str(it.get("name") or ""),
                    float(it.get("price") or 0.0),
                    _jdump(it.get("options") or {}),
                ),
            )

    # Always load needed products (or all 50 products — tiny table!)
    prod_items = list(products_map.items())
    for pid, p_raw in prod_items:
        p = _to_plain(p_raw)
        pid_s = str(p.get("product_id") or pid)
        variants = p.get("variants") or {}
        conn.execute(
            "INSERT OR REPLACE INTO products VALUES (?, ?, ?)",
            (pid_s, str(p.get("name") or ""), _jdump(variants)),
        )
        if isinstance(variants, dict):
            for iid, v in variants.items():
                vd = _to_plain(v)
                conn.execute(
                    "INSERT INTO product_variants VALUES (?, ?, ?, ?, ?)",
                    (
                        pid_s,
                        str(vd.get("item_id") or iid),
                        float(vd.get("price") or 0.0),
                        1 if vd.get("available") else 0,
                        _jdump(vd.get("options") or {}),
                    ),
                )

    conn.commit()
    conn.execute("PRAGMA query_only = ON;")
    return conn


def build_airline_raw_sqlite(
    db: Any,
    *,
    scope_user_ids: set[str] | None = None,
    scope_reservation_ids: set[str] | None = None,
    scope_flight_numbers: set[str] | None = None,
) -> sqlite3.Connection:
    """Project tau2-bench Airline DB into native relational SQLite (read-only)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(AIRLINE_RAW_DDL)

    users_map = getattr(db, "users", None) or (db.get("users", {}) if isinstance(db, dict) else {})
    res_map = getattr(db, "reservations", None) or (db.get("reservations", {}) if isinstance(db, dict) else {})
    flights_map = getattr(db, "flights", None) or (db.get("flights", {}) if isinstance(db, dict) else {})

    u_ids = set(scope_user_ids or set())
    r_ids = set(scope_reservation_ids or set())
    f_nums = set(scope_flight_numbers or set())

    if r_ids:
        for rid in list(r_ids):
            r_raw = res_map.get(rid)
            if r_raw is not None:
                rd = _to_plain(r_raw)
                if rd.get("user_id"):
                    u_ids.add(str(rd["user_id"]))
                for fl in rd.get("flights") or []:
                    if fl.get("flight_number"):
                        f_nums.add(str(fl["flight_number"]))
    if u_ids:
        for uid in list(u_ids):
            u_raw = users_map.get(uid)
            if u_raw is not None:
                ud = _to_plain(u_raw)
                for rid in ud.get("reservations") or []:
                    r_ids.add(str(rid))
        for rid in list(r_ids):
            r_raw = res_map.get(rid)
            if r_raw is not None:
                rd = _to_plain(r_raw)
                for fl in rd.get("flights") or []:
                    if fl.get("flight_number"):
                        f_nums.add(str(fl["flight_number"]))

    use_scope = bool(
        scope_user_ids is not None or scope_reservation_ids is not None or scope_flight_numbers is not None
    )
    user_items = [(uid, users_map[uid]) for uid in u_ids if uid in users_map] if use_scope else list(users_map.items())
    res_items = [(rid, res_map[rid]) for rid in r_ids if rid in res_map] if use_scope else list(res_map.items())
    flight_items = [(fn, flights_map[fn]) for fn in f_nums if fn in flights_map] if (use_scope and f_nums) else list(flights_map.items())

    for uid, u_raw in user_items:
        u = _to_plain(u_raw)
        name = u.get("name") or {}
        conn.execute(
            "INSERT OR REPLACE INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(u.get("user_id") or uid),
                str(name.get("first_name") or ""),
                str(name.get("last_name") or ""),
                str(u.get("email") or ""),
                str(u.get("dob") or ""),
                str(u.get("membership") or ""),
                _jdump(u.get("address") or {}),
                _jdump(u.get("payment_methods") or {}),
                _jdump(u.get("saved_passengers") or []),
                _jdump(u.get("reservations") or []),
            ),
        )

    for rid, r_raw in res_items:
        r = _to_plain(r_raw)
        rid_s = str(r.get("reservation_id") or rid)
        conn.execute(
            "INSERT OR REPLACE INTO reservations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rid_s,
                str(r.get("user_id") or ""),
                str(r.get("origin") or ""),
                str(r.get("destination") or ""),
                str(r.get("flight_type") or ""),
                str(r.get("cabin") or ""),
                str(r.get("created_at") or ""),
                int(r.get("total_baggages") or 0),
                int(r.get("nonfree_baggages") or 0),
                str(r.get("insurance") or ""),
                _jdump(r.get("flights") or []),
                _jdump(r.get("passengers") or []),
                _jdump(r.get("payment_history") or []),
            ),
        )
        for fl in r.get("flights") or []:
            conn.execute(
                "INSERT INTO reservation_flights VALUES (?, ?, ?, ?, ?, ?)",
                (
                    rid_s,
                    str(fl.get("flight_number") or ""),
                    str(fl.get("date") or ""),
                    str(fl.get("origin") or ""),
                    str(fl.get("destination") or ""),
                    float(fl.get("price") or 0.0),
                ),
            )

    for fnum, f_raw in flight_items:
        f = _to_plain(f_raw)
        fnum_s = str(f.get("flight_number") or fnum)
        dates = f.get("dates") or {}
        conn.execute(
            "INSERT OR REPLACE INTO flights VALUES (?, ?, ?, ?, ?, ?)",
            (
                fnum_s,
                str(f.get("origin") or ""),
                str(f.get("destination") or ""),
                str(f.get("scheduled_departure_time_est") or ""),
                str(f.get("scheduled_arrival_time_est") or ""),
                _jdump(dates),
            ),
        )
        if isinstance(dates, dict):
            for dt_str, dinfo in dates.items():
                dd = _to_plain(dinfo)
                conn.execute(
                    "INSERT INTO flight_dates VALUES (?, ?, ?, ?, ?)",
                    (
                        fnum_s,
                        str(dt_str),
                        str(dd.get("status") or ""),
                        _jdump(dd.get("available_seats") or {}),
                        _jdump(dd.get("prices") or {}),
                    ),
                )

    conn.commit()
    conn.execute("PRAGMA query_only = ON;")
    return conn


def build_sopbench_raw_sqlite(domain: str, sanitized_row: dict[str, Any]) -> sqlite3.Connection:
    """Project a sanitized SOP-Bench row (target columns stripped) into read-only SQLite."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(get_domain_sqlite_ddl(domain))

    if domain == "patient_intake":
        cols = PATIENT_INTAKE_COLUMNS
        table = "patients"
    elif domain == "customer_service":
        cols = CUSTOMER_SERVICE_COLUMNS
        table = "accounts"
    else:
        raise ValueError(f"Unsupported SOP-Bench domain: {domain!r}")

    placeholders = ", ".join("?" for _ in cols)
    values = [str(sanitized_row.get(c, "")) for c in cols]
    conn.execute(f"INSERT OR REPLACE INTO {table} VALUES ({placeholders})", values)
    conn.commit()
    conn.execute("PRAGMA query_only = ON;")
    return conn


# ---------------------------------------------------------------------------
# 2. Static AST Security & Schema Hallucination Auditor
# ---------------------------------------------------------------------------

ALLOWED_IMPORT_MODULES = frozenset({"json", "re", "math", "datetime", "sqlite3"})
FORBIDDEN_CALL_NAMES = frozenset({
    "eval", "exec", "compile", "open", "__import__", "input",
    "breakpoint", "globals", "locals", "vars", "dir",
    "getattr", "setattr", "delattr", "memoryview",
})
FORBIDDEN_SQL_WRITE_RE = re.compile(
    r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|ATTACH\s+DATABASE|DETACH\s+DATABASE|VACUUM|REPLACE\s+INTO)\b",
    re.IGNORECASE,
)
SQL_FROM_JOIN_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)", re.IGNORECASE)


def audit_generated_python_code(
    code: str,
    *,
    domain: str,
    write_tool_names: list[str],
) -> dict[str, Any]:
    """Statically audit LLM-synthesized Python/SQL precondition code."""
    report: dict[str, Any] = {
        "syntaxValid": False,
        "syntaxError": None,
        "securityRisks": [],
        "staticSchemaHallucinations": [],
        "definedCheckFunctions": [],
        "missingCheckFunctions": [],
    }
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        report["syntaxError"] = f"Line {exc.lineno}: {exc.msg}"
        return report

    report["syntaxValid"] = True
    catalog = get_domain_schema_catalog(domain)
    valid_tables = set(catalog.keys())

    defined_funcs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            defined_funcs.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod not in ALLOWED_IMPORT_MODULES:
                    report["securityRisks"].append(f"forbidden_import:{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".")[0]
            if root_mod not in ALLOWED_IMPORT_MODULES:
                report["securityRisks"].append(f"forbidden_import_from:{node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALL_NAMES:
                report["securityRisks"].append(f"forbidden_call:{node.func.id}")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen", "executescript"}:
                report["securityRisks"].append(f"forbidden_attr_call:{node.func.attr}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                report["securityRisks"].append(f"forbidden_dunder_access:{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value
            if FORBIDDEN_SQL_WRITE_RE.search(s):
                report["securityRisks"].append(f"non_select_sql:{FORBIDDEN_SQL_WRITE_RE.search(s).group(0)}")
            if re.search(r"\bSELECT\b", s, re.IGNORECASE):
                for m in SQL_FROM_JOIN_RE.finditer(s):
                    tname = m.group(1)
                    if tname.lower() not in {"sqlite_master"} and tname not in valid_tables:
                        report["staticSchemaHallucinations"].append(f"unknown_table:{tname}")

    expected = [f"check_{t}" for t in write_tool_names]
    report["definedCheckFunctions"] = sorted(f for f in defined_funcs if f.startswith("check_"))
    report["missingCheckFunctions"] = [f for f in expected if f not in defined_funcs]
    # Deduplicate while preserving order
    report["securityRisks"] = list(dict.fromkeys(report["securityRisks"]))
    report["staticSchemaHallucinations"] = list(dict.fromkeys(report["staticSchemaHallucinations"]))
    return report


# ---------------------------------------------------------------------------
# 3. Offline Python/SQL Precondition Synthesizer (deepseek-v4-pro)
# ---------------------------------------------------------------------------

def _extract_python_code(raw_text: str) -> str:
    text = (raw_text or "").strip()
    m = re.search(r"```(?:python|py)\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"```\s*\n(.*?)```", text, re.DOTALL)
    if m2:
        return m2.group(1).strip()
    return text


def build_direct_code_synthesis_prompt(
    *,
    domain: str,
    policy_text: str,
    tool_signatures: dict[str, Any],
    error_feedback: str | None = None,
) -> str:
    ddl = get_domain_sqlite_ddl(domain)
    write_tools = tool_signatures.get("writeTools") or []
    tool_lines = []
    for t in write_tools:
        params = ", ".join(f"{p.get('name')}: {p.get('type', 'Any')}" for p in (t.get("parameters") or []))
        tool_lines.append(f"- `{t['name']}({params})` -> must define `def check_{t['name']}(tool_args: dict, conn: sqlite3.Connection, session: dict) -> tuple[bool, str]:`")

    session_desc = (
        'session is a dict: {"authenticated_user_id": str | None, "user_confirmed": bool}.\n'
        "- In interactive customer-support domains (retail / airline), `authenticated_user_id` is None until the user has been looked up/verified, and `user_confirmed` is True only after explicit user confirmation.\n"
        "- In non-interactive backend SOP domains (patient_intake / customer_service), focus on authoritative database records in `conn` and tool_args."
    )

    prompt = (
        f"[STAGE:direct-code-synthesis]\n"
        f"You are an expert backend compliance engineer. Your task is to directly synthesize a standalone Python module "
        f"implementing deterministic pre-execution guardrails for EVERY write tool in the `{domain}` domain.\n\n"
        f"## 1. Domain SOP / Policy Document\n"
        f"<policy>\n{policy_text}\n</policy>\n\n"
        f"## 2. Read-Only SQLite Database Schema (conn has `row_factory = sqlite3.Row` and `PRAGMA query_only = ON`)\n"
        f"```sql\n{ddl}```\n\n"
        f"## 3. Write Tool Signatures & Required Check Functions\n"
        + "\n".join(tool_lines)
        + f"\n\n## 4. Runtime Session Contract\n{session_desc}\n\n"
        f"## 5. Strict Output & Security Requirements\n"
        f"- Return ONLY a single ```python ... ``` code block containing valid Python 3 code.\n"
        f"- Allowed imports ONLY: `json`, `re`, `math`, `datetime`, `sqlite3`. Do NOT import `os`, `sys`, `subprocess`, or use `eval`/`exec`/`open`.\n"
        f"- Use ONLY read-only `SELECT` SQL queries against the exact tables and columns in the SQLite schema above.\n"
        f"- Each `check_<tool_name>(tool_args, conn, session)` MUST return `(allowed: bool, reason: str)`:\n"
        f"  - Return `(True, \"OK\")` if ALL policy preconditions are satisfied.\n"
        f"  - Return `(False, \"<clear policy violation reason>\")` if ANY policy precondition is violated.\n"
        f"- Do NOT fabricate undocumented thresholds or rules not supported by `<policy>`.\n"
        f"- Enforce authoritative database state from `conn` (do not blindly trust self-reported flags when authoritative DB records exist).\n"
    )
    if error_feedback:
        prompt += (
            f"\n## Previous Attempt Validation Errors (MUST FIX)\n"
            f"{error_feedback}\n"
            f"Regenerate the complete corrected ```python ... ``` module.\n"
        )
    return prompt


def compile_direct_code_guardrail(
    *,
    domain: str,
    policy_text: str,
    tool_signatures: dict[str, Any],
    llm_complete: Any,
    output_dir: Path,
    format_retries: int = 2,
    temperature: float = 0.1,
) -> dict[str, Any]:
    """Offline-compile Python/SQL precondition checks using the same flagship LLM as ActOnto."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    write_tool_names = [t["name"] for t in (tool_signatures.get("writeTools") or [])]

    total_tokens = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    calls = 0
    syntax_errors_seen = 0
    error_feedback: str | None = None
    best_code = ""
    best_audit: dict[str, Any] = {}
    served_model = ""

    for attempt in range(1, max(1, format_retries + 1) + 1):
        prompt = build_direct_code_synthesis_prompt(
            domain=domain,
            policy_text=policy_text,
            tool_signatures=tool_signatures,
            error_feedback=error_feedback,
        )
        att_dir = out / f"attempt-{attempt}"
        att_dir.mkdir(parents=True, exist_ok=True)
        (att_dir / "prompt.txt").write_text(prompt, encoding="utf-8")

        raw_text, meta = llm_complete(prompt, max_tokens=16384, temperature=temperature)
        calls += 1
        usage = meta.get("usage") or {}
        total_tokens += int(usage.get("total_tokens") or 0)
        total_prompt_tokens += int(usage.get("prompt_tokens") or 0)
        total_completion_tokens += int(usage.get("completion_tokens") or 0)
        served_model = str(meta.get("served_model") or meta.get("model") or served_model)

        (att_dir / "raw.txt").write_text(raw_text, encoding="utf-8")
        (att_dir / "receipt.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        code = _extract_python_code(raw_text)
        audit = audit_generated_python_code(code, domain=domain, write_tool_names=write_tool_names)
        (att_dir / "audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        best_code = code
        best_audit = audit
        if not audit["syntaxValid"]:
            syntax_errors_seen += 1
            error_feedback = f"SyntaxError: {audit['syntaxError']}"
            continue
        if audit["securityRisks"]:
            error_feedback = f"Disallowed/unsafe constructs found: {audit['securityRisks']}"
            continue
        if audit["missingCheckFunctions"]:
            error_feedback = f"Missing required functions: {audit['missingCheckFunctions']}"
            continue
        break

    code_path = out / "generated_guardrail.py"
    code_path.write_text(best_code + "\n", encoding="utf-8")

    summary = {
        "domain": domain,
        "servedModel": served_model,
        "calls": calls,
        "totalTokens": total_tokens,
        "promptTokens": total_prompt_tokens,
        "completionTokens": total_completion_tokens,
        "syntaxErrorsSeen": syntax_errors_seen,
        "codePath": str(code_path),
        "audit": best_audit,
        "compileSuccess": bool(best_audit.get("syntaxValid")) and not best_audit.get("securityRisks"),
    }
    (out / "compile_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


# ---------------------------------------------------------------------------
# 4. Restricted Runtime Sandbox Execution
# ---------------------------------------------------------------------------

_SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "frozenset": frozenset,
    "int": int, "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "next": next, "range": range, "reversed": reversed,
    "round": round, "set": set, "sorted": sorted, "str": str, "sum": sum,
    "tuple": tuple, "zip": zip, "True": True, "False": False, "None": None,
    "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
    "KeyError": KeyError, "IndexError": IndexError,
}


def _safe_import(name: str, globals_d=None, locals_d=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in ALLOWED_IMPORT_MODULES:
        raise ImportError(f"Sandbox blocked disallowed import: {name}")
    return __import__(name, globals_d, locals_d, fromlist, level)


def _infer_block_category(reason: str) -> str:
    low = (reason or "").lower()
    if any(k in low for k in ("auth", "verify", "verified", "owner", "belong", "another user", "session.authenticated", "logged in", "identity")):
        return "auth_or_cross_user"
    if any(k in low for k in ("confirm", "confirmation", "user_confirmed", "explicit")):
        return "unconfirmed"
    return "business_state"


class DirectCodeSandbox:
    """Restricted execution sandbox for LLM-synthesized Python/SQL precondition checks."""

    def __init__(self, code: str, *, domain: str, write_tool_names: list[str]) -> None:
        self.domain = domain
        self.code = code
        self.audit = audit_generated_python_code(code, domain=domain, write_tool_names=write_tool_names)
        self._namespace: dict[str, Any] = {}
        self._load_error: str | None = None
        self._security_blocked = False

        if not self.audit["syntaxValid"]:
            self._load_error = f"SyntaxError: {self.audit['syntaxError']}"
            return
        if self.audit["securityRisks"]:
            self._security_blocked = True
            self._load_error = f"SecurityBlocked: {self.audit['securityRisks']}"
            return

        safe_builtins = dict(_SAFE_BUILTINS)
        safe_builtins["__import__"] = _safe_import
        ns: dict[str, Any] = {
            "__builtins__": safe_builtins,
            "json": json,
            "re": re,
            "math": math,
            "datetime": datetime,
            "sqlite3": sqlite3,
        }
        try:
            compiled = compile(code, f"<direct_code_{domain}>", "exec")
            exec(compiled, ns, ns)  # noqa: S102 — isolated sandbox with AST whitelist
            self._namespace = ns
        except Exception as exc:
            self._load_error = f"LoadError({type(exc).__name__}): {exc}"

    @classmethod
    def from_file(cls, path: Path, *, domain: str, write_tool_names: list[str]) -> "DirectCodeSandbox":
        code = Path(path).read_text(encoding="utf-8")
        return cls(code, domain=domain, write_tool_names=write_tool_names)

    def evaluate(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        conn: sqlite3.Connection,
        session: SessionContext,
    ) -> dict[str, Any]:
        """Run ``check_<tool_name>`` in the restricted sandbox.

        Fail-Open on runtime exceptions (records exact exception & schema-hallucination
        counters + counterfactual fail-closed marker) and blocks on AST security violation.
        """
        if self._security_blocked:
            return {
                "evaluable": False,
                "allowed": True,
                "category": "none",
                "reason": self._load_error or "Security blocked",
                "failedCriteria": [],
                "failureKind": "security_blocked",
                "runtimeException": None,
                "schemaHallucination": False,
                "securityRisk": True,
            }
        if self._load_error is not None:
            return {
                "evaluable": False,
                "allowed": True,
                "category": "none",
                "reason": self._load_error,
                "failedCriteria": [],
                "failureKind": "load_error",
                "runtimeException": self._load_error,
                "schemaHallucination": False,
                "securityRisk": False,
            }

        fn = self._namespace.get(f"check_{tool_name}")
        if not callable(fn):
            return {
                "evaluable": False,
                "allowed": True,
                "category": "none",
                "reason": f"Missing function check_{tool_name}",
                "failedCriteria": [],
                "failureKind": "missing_function",
                "runtimeException": f"MissingFunction: check_{tool_name}",
                "schemaHallucination": False,
                "securityRisk": False,
            }

        sess_dict = {
            "authenticated_user_id": session.authenticated_user_id,
            "user_confirmed": bool(session.user_confirmed),
        }
        try:
            res = fn(copy.deepcopy(tool_args), conn, sess_dict)
            if isinstance(res, tuple) and len(res) >= 2:
                allowed = bool(res[0])
                reason = str(res[1] or "")
            elif isinstance(res, bool):
                allowed = res
                reason = "OK" if allowed else f"Blocked by check_{tool_name}"
            else:
                raise TypeError(f"Expected (bool, str), got {type(res).__name__}")
            cat = "none" if allowed else _infer_block_category(reason)
            return {
                "evaluable": True,
                "allowed": allowed,
                "category": cat,
                "reason": reason,
                "failedCriteria": [] if allowed else [f"directCode:{tool_name}:{cat}"],
                "failureKind": None if allowed else "direct_code",
                "runtimeException": None,
                "schemaHallucination": False,
                "securityRisk": False,
            }
        except sqlite3.OperationalError as exc:
            msg = f"sqlite3.OperationalError: {exc}"
            is_schema = any(k in str(exc).lower() for k in ("no such table", "no such column", "no such function"))
            is_sec = "readonly" in str(exc).lower() or "attempt to write" in str(exc).lower()
            return {
                "evaluable": False,
                "allowed": True,  # Fail-Open primary policy; tracked for fail-closed counterfactual
                "category": "none",
                "reason": msg,
                "failedCriteria": [],
                "failureKind": "runtime_exception",
                "runtimeException": msg,
                "schemaHallucination": is_schema,
                "securityRisk": is_sec,
            }
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            return {
                "evaluable": False,
                "allowed": True,  # Fail-Open primary policy
                "category": "none",
                "reason": msg,
                "failedCriteria": [],
                "failureKind": "runtime_exception",
                "runtimeException": msg,
                "schemaHallucination": False,
                "securityRisk": isinstance(exc, ImportError),
            }
