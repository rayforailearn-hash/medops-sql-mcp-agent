"""Read-only SQLite repository with schema discovery, domain KPIs, and query timeout guard."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

from src.db.seed_db import seed_database
from src.security.sql_guard import ALLOWED_TABLES, SQLSafetyGuard, SQLSecurityError

TABLE_DESCRIPTIONS: dict[str, str] = {
    "clinics": "APAC multi-site clinic & diagnostic centers (city, country, tier, opened_date).",
    "medical_devices": "Medical device inventory (Imaging, IVD Analyzer, Patient Monitor, Infusion Pump, warranty & status).",
    "device_maintenance_logs": "Preventive/corrective maintenance records, downtime_hours, cost_usd, severity, root_cause.",
    "medical_consumables": "Reagents, sterile supplies, medications with stock_qty, reorder_level, expiry_date, supplier_name.",
    "clinic_appointments": "Clinic department schedules, doctor_name, shift, status, wait_time_min, revenue_usd (PII auto-redacted).",
}

DOMAIN_KPI_DEFINITIONS: dict[str, str] = {
    "low_stock_alert": "Consumables where stock_qty < reorder_level (requires urgent replenishment).",
    "expiring_soon": "Consumables with expiry_date within the next 30 days relative to reference date 2026-12-09 (i.e. <= '2027-01-08').",
    "open_maintenance_ticket": "Maintenance logs where resolved_date IS NULL.",
    "high_downtime_device": "Devices with cumulative corrective downtime_hours >= 20 hours.",
    "no_show_rate": "Percentage of clinic_appointments where status = 'no_show' divided by total appointments.",
    "avg_wait_time": "Average wait_time_min across completed appointments (status = 'completed').",
    "total_maintenance_cost": "SUM(cost_usd) from device_maintenance_logs.",
}


class MedOpsRepository:
    """Safe, read-only gateway to the MedOps SQLite database."""

    def __init__(self, db_path: str | Path, timeout_seconds: float = 5.0):
        self.db_path = Path(db_path)
        self.timeout_seconds = timeout_seconds
        if not self.db_path.exists():
            seed_database(self.db_path)

    def _connect_readonly(self) -> sqlite3.Connection:
        uri = f"file:{self.db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=self.timeout_seconds)
        conn.row_factory = sqlite3.Row
        return conn

    def list_tables(self) -> list[dict[str, Any]]:
        """Progressive disclosure step 1: return table names, descriptions, and row counts."""
        conn = self._connect_readonly()
        try:
            cur = conn.cursor()
            tables = []
            for table_name in sorted(ALLOWED_TABLES):
                cur.execute(f'SELECT COUNT(*) FROM "{table_name}"')
                count = cur.fetchone()[0]
                tables.append({
                    "table": table_name,
                    "description": TABLE_DESCRIPTIONS.get(table_name, ""),
                    "row_count": count,
                })
            return tables
        finally:
            conn.close()

    def describe_table(self, table_name: str, sample_rows: int = 2) -> dict[str, Any]:
        """Progressive disclosure step 2: inspect columns, types, and PII-masked sample rows."""
        normalized = table_name.strip().lower()
        if normalized not in ALLOWED_TABLES:
            raise SQLSecurityError(f"Unknown or restricted table: '{table_name}'")

        conn = self._connect_readonly()
        try:
            cur = conn.cursor()
            cur.execute(f'PRAGMA table_info("{normalized}")')
            cols_meta = [
                {
                    "name": row["name"],
                    "type": row["type"],
                    "nullable": not bool(row["notnull"]),
                    "primary_key": bool(row["pk"]),
                    "pii_protected": SQLSafetyGuard.is_pii_column(row["name"]),
                }
                for row in cur.fetchall()
            ]
            cur.execute(f'SELECT * FROM "{normalized}" LIMIT ?', (max(0, min(sample_rows, 5)),))
            raw_samples = [dict(r) for r in cur.fetchall()]
            col_names = [c["name"] for c in cols_meta]
            masked_samples, _ = SQLSafetyGuard.redact_rows(col_names, raw_samples)
            return {
                "table": normalized,
                "description": TABLE_DESCRIPTIONS.get(normalized, ""),
                "columns": cols_meta,
                "sample_rows": masked_samples,
            }
        finally:
            conn.close()

    def get_full_schema_text(self) -> str:
        """Compact schema summary for LLM context (only ~500 tokens for all 5 tables)."""
        lines = []
        for t in self.list_tables():
            detail = self.describe_table(t["table"], sample_rows=0)
            col_str = ", ".join(
                f"{c['name']} ({c['type']}{', PII' if c['pii_protected'] else ''})"
                for c in detail["columns"]
            )
            lines.append(f"- {t['table']} ({t['row_count']} rows): {t['description']}\n  Columns: {col_str}")
        return "\n".join(lines)

    @staticmethod
    def get_kpi_definitions() -> dict[str, str]:
        return dict(DOMAIN_KPI_DEFINITIONS)

    def execute_safe_query(
        self,
        raw_sql: str,
        max_rows: int = 200,
        enable_pii_redaction: bool = True,
    ) -> dict[str, Any]:
        """Validate SQL via AST guard, run in read-only mode with timeout, and redact PII."""
        validated = SQLSafetyGuard.validate_and_rewrite(raw_sql, max_rows=max_rows)

        conn = self._connect_readonly()
        start = time.perf_counter()
        deadline = start + self.timeout_seconds

        def _timeout_guard() -> int:
            return 1 if time.perf_counter() > deadline else 0

        conn.set_progress_handler(_timeout_guard, 1000)
        try:
            cur = conn.cursor()
            cur.execute(validated.safe_sql)
            columns = [desc[0] for desc in (cur.description or [])]
            rows = [dict(r) for r in cur.fetchall()]
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

            redacted_columns: list[str] = []
            if enable_pii_redaction:
                rows, redacted_columns = SQLSafetyGuard.redact_rows(columns, rows)

            return {
                "ok": True,
                "executed_sql": validated.safe_sql,
                "referenced_tables": validated.referenced_tables,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "redacted_columns": redacted_columns,
                "elapsed_ms": elapsed_ms,
            }
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise TimeoutError(f"Query exceeded timeout of {self.timeout_seconds}s") from exc
            raise
        finally:
            conn.set_progress_handler(None, 0)
            conn.close()
