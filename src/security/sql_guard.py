"""SQL safety sandbox powered by sqlglot AST analysis + healthcare PII redaction.

Defense-in-Depth guarantees:
1. Parses SQL into an AST (no brittle regex allowlists).
2. Strictly enforces single-statement read-only SELECT / CTE / UNION queries.
3. Blocks all DDL/DML/admin statements (DROP, DELETE, UPDATE, INSERT, ALTER, PRAGMA, ATTACH).
4. Enforces an explicit table allowlist (prevents sqlite_master / system catalog exfiltration).
5. Injects or clamps LIMIT <= max_rows to prevent full-table memory exhaustion.
6. Redacts healthcare PII columns (patient_name, patient_phone, etc.) at query result time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import sqlglot
from sqlglot import exp

ALLOWED_TABLES: frozenset[str] = frozenset({
    "clinics",
    "medical_devices",
    "device_maintenance_logs",
    "medical_consumables",
    "clinic_appointments",
})

PII_COLUMN_KEYWORDS: tuple[str, ...] = (
    "patient_name",
    "patient_phone",
    "phone",
    "mobile",
    "email",
    "ssn",
    "national_id",
    "mrn",
)

FORBIDDEN_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.Create,
    exp.Command,
    exp.Pragma,
    exp.Attach,
    exp.Detach,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
)


class SQLSecurityError(ValueError):
    """Raised when a generated SQL statement violates read-only or allowlist policies."""


@dataclass(frozen=True)
class ValidatedSQL:
    original_sql: str
    safe_sql: str
    referenced_tables: list[str]
    limit_applied: int


class SQLSafetyGuard:
    """Deterministic AST-based SQL validator and healthcare PII redactor."""

    @classmethod
    def validate_and_rewrite(
        cls,
        raw_sql: str,
        max_rows: int = 200,
        allowed_tables: Iterable[str] = ALLOWED_TABLES,
    ) -> ValidatedSQL:
        if not raw_sql or not raw_sql.strip():
            raise SQLSecurityError("SQL query is empty.")

        cleaned = cls._strip_markdown_fences(raw_sql)

        # Reject SQLite PRAGMA / ATTACH / VACUUM early even if dialect parses them as Command
        upper_lead = cleaned.lstrip().upper()
        for blocked_prefix in ("PRAGMA", "ATTACH", "DETACH", "VACUUM", "REINDEX"):
            if upper_lead.startswith(blocked_prefix):
                raise SQLSecurityError(f"Forbidden administrative statement: {blocked_prefix}")

        try:
            statements = [s for s in sqlglot.parse(cleaned, read="sqlite") if s is not None]
        except sqlglot.errors.ParseError as exc:
            raise SQLSecurityError(f"SQL syntax error: {exc}") from exc

        if len(statements) == 0:
            raise SQLSecurityError("No valid SQL statement found.")
        if len(statements) > 1:
            raise SQLSecurityError("Multi-statement SQL is strictly prohibited (possible SQL injection).")

        tree = statements[0]

        # Root must be a read-only SELECT or set operation (UNION / INTERSECT / EXCEPT)
        if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise SQLSecurityError(
                f"Only read-only SELECT queries are permitted; got {tree.__class__.__name__}."
            )

        # Walk entire AST to catch subqueries or CTEs hiding DML/DDL nodes
        for node in tree.walk():
            if isinstance(node, FORBIDDEN_NODE_TYPES):
                raise SQLSecurityError(f"Forbidden SQL operation detected: {node.__class__.__name__}")

        # Collect CTE names so they aren't mistaken for physical tables
        cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE) if cte.alias_or_name}

        allowed_set = {t.lower() for t in allowed_tables}
        referenced: list[str] = []
        for tbl in tree.find_all(exp.Table):
            name = (tbl.name or "").lower()
            if not name or name in cte_names:
                continue
            if name not in allowed_set:
                raise SQLSecurityError(
                    f"Access to table '{tbl.name}' is denied. Allowed tables: {sorted(allowed_set)}"
                )
            if name not in referenced:
                referenced.append(name)

        # Enforce LIMIT <= max_rows
        limit_applied = cls._enforce_limit(tree, max_rows)
        safe_sql = tree.sql(dialect="sqlite")

        return ValidatedSQL(
            original_sql=cleaned,
            safe_sql=safe_sql,
            referenced_tables=referenced,
            limit_applied=limit_applied,
        )

    @staticmethod
    def _strip_markdown_fences(sql: str) -> str:
        text = sql.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return text

    @staticmethod
    def _enforce_limit(tree: exp.Expression, max_rows: int) -> int:
        existing_limit = tree.args.get("limit")
        if existing_limit is not None and isinstance(existing_limit.expression, exp.Literal):
            try:
                requested = int(existing_limit.expression.this)
                clamped = max(1, min(requested, max_rows))
                existing_limit.set("expression", exp.Literal.number(clamped))
                return clamped
            except (TypeError, ValueError):
                pass
        tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
        return max_rows

    @classmethod
    def is_pii_column(cls, column_name: str) -> bool:
        lower = column_name.lower()
        return any(kw in lower for kw in PII_COLUMN_KEYWORDS)

    @classmethod
    def mask_value(cls, value: Any, column_name: str) -> Any:
        if value is None:
            return None
        s = str(value)
        if "phone" in column_name.lower() or "mobile" in column_name.lower():
            return f"{s[:4]}****{s[-4:]}" if len(s) >= 8 else "***REDACTED***"
        if len(s) <= 2:
            return "***"
        return f"{s[0]}***{s[-1]}"

    @classmethod
    def redact_rows(cls, columns: list[str], rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        """Mask healthcare PII fields before returning query rows to LLM or UI."""
        pii_cols = [c for c in columns if cls.is_pii_column(c)]
        if not pii_cols:
            return rows, []

        redacted = []
        for row in rows:
            new_row = dict(row)
            for col in pii_cols:
                if col in new_row:
                    new_row[col] = cls.mask_value(new_row[col], col)
            redacted.append(new_row)
        return redacted, pii_cols
