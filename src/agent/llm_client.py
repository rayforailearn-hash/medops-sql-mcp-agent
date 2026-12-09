"""OpenAI-compatible LLM adapter with a zero-cost deterministic Demo Mode fallback.

When LLM_API_KEY is configured, calls any OpenAI-compatible endpoint (Qwen, DeepSeek,
Doubao/Volcengine, OpenAI). When LLM_API_KEY is unset, falls back cleanly to a
deterministic MedOps rule-based planner so reviewers can test the full LangGraph
workflow, MCP tools, SQL sandbox, PII redaction, and SSE UI with zero API cost.
"""

from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI

from src.config import Settings


class LLMClient:
    """Thin wrapper over OpenAI-compatible chat completions + deterministic demo fallback."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.demo_mode = settings.is_demo_mode
        self._client = (
            None
            if self.demo_mode
            else OpenAI(
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                timeout=60.0,
            )
        )

    def generate_sql(
        self,
        question: str,
        schema_text: str,
        kpi_text: str,
        previous_sql: str | None = None,
        error_message: str | None = None,
    ) -> str:
        if self.demo_mode:
            return self._demo_generate_sql(question, previous_sql=previous_sql, error_message=error_message)

        system_prompt = (
            "You are a senior healthcare operations SQL engineer working with SQLite.\n"
            "Rules:\n"
            "1. Output ONLY a single valid read-only SQLite SELECT statement (no markdown, no explanation).\n"
            "2. Never use DROP, DELETE, UPDATE, INSERT, ALTER, PRAGMA, or ATTACH.\n"
            "3. Only query the tables listed in the schema.\n"
            "4. Reference current date as '2026-12-09' when resolving relative dates.\n"
            "5. Avoid selecting raw patient PII columns unless explicitly asked (they are auto-redacted).\n"
        )
        user_parts = [
            f"Database Schema:\n{schema_text}",
            f"\nOfficial KPI Definitions:\n{kpi_text}",
            f"\nUser Question: {question}",
        ]
        if previous_sql and error_message:
            user_parts.append(
                f"\nYour previous SQL failed:\n{previous_sql}\n"
                f"SQLite Error: {error_message}\n"
                "Fix the SQL query and output ONLY the corrected SQLite SELECT statement."
            )

        resp = self._client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=0.0,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "\n".join(user_parts)},
            ],
        )
        return (resp.choices[0].message.content or "").strip()

    def summarize_results(
        self,
        question: str,
        executed_sql: str,
        query_result: dict[str, Any],
    ) -> str:
        if self.demo_mode:
            return self._demo_summarize(question, query_result)

        rows_preview = query_result.get("rows", [])[:20]
        redacted = query_result.get("redacted_columns", [])
        prompt = (
            f"User Question: {question}\n"
            f"Executed SQL: {executed_sql}\n"
            f"Row Count: {query_result.get('row_count', 0)}\n"
            f"Redacted PII Columns: {redacted}\n"
            f"Query Results (JSON): {json.dumps(rows_preview, ensure_ascii=False)}\n\n"
            "Provide a concise, accurate executive summary grounded strictly in the query results. "
            "Respond in the same language as the user's question (English or Chinese). "
            "If PII columns were redacted, briefly mention HIPAA/PDPA compliance masking."
        )
        resp = self._client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=self.settings.llm_temperature,
            messages=[
                {"role": "system", "content": "You are a concise healthcare operations data analyst."},
                {"role": "user", "content": prompt},
            ],
        )
        return (resp.choices[0].message.content or "").strip()

    @staticmethod
    def _demo_generate_sql(
        question: str,
        previous_sql: str | None = None,
        error_message: str | None = None,
    ) -> str:
        """Deterministic SQL router for zero-cost offline demos & CI smoke tests."""
        q = question.lower()

        # Pass through explicit adversarial SQL injection attempts so SQLSafetyGuard demonstrates blocking
        if any(k in q for k in ("drop table", "delete from", "update ", "insert into", "pragma ", "sqlite_master")):
            match = re.search(r"(drop\s+table.*|delete\s+from.*|update\s+.*|insert\s+into.*|pragma\s+.*|select.*sqlite_master.*)", question, re.I)
            if match:
                return match.group(1).strip()
            return "DROP TABLE clinics;"

        # 1. Low stock / reorder alerts
        if any(k in q for k in ("low stock", "reorder", "庫存不足", "库存不足", "缺貨", "補貨", "补货")):
            return (
                "SELECT c.clinic_name, c.city, mc.sku, mc.item_name, mc.stock_qty, mc.reorder_level, mc.supplier_name "
                "FROM medical_consumables mc "
                "JOIN clinics c ON mc.clinic_id = c.clinic_id "
                "WHERE mc.stock_qty < mc.reorder_level "
                "ORDER BY (mc.reorder_level - mc.stock_qty) DESC"
            )

        # 2. Expiring consumables
        if any(k in q for k in ("expir", "效期", "過期", "过期", "臨期", "临期")):
            return (
                "SELECT c.clinic_name, mc.item_name, mc.stock_qty, mc.expiry_date, mc.supplier_name "
                "FROM medical_consumables mc "
                "JOIN clinics c ON mc.clinic_id = c.clinic_id "
                "WHERE mc.expiry_date <= '2027-01-08' "
                "ORDER BY mc.expiry_date ASC"
            )

        # 3. Open maintenance tickets
        if any(k in q for k in ("open", "unresolved", "未結案", "未解决", "尚未修復", "維修中", "维修中")):
            return (
                "SELECT c.clinic_name, d.device_name, d.manufacturer, m.reported_date, m.downtime_hours, m.severity, m.root_cause "
                "FROM device_maintenance_logs m "
                "JOIN medical_devices d ON m.device_id = d.device_id "
                "JOIN clinics c ON m.clinic_id = c.clinic_id "
                "WHERE m.resolved_date IS NULL "
                "ORDER BY m.downtime_hours DESC"
            )

        # 4. Maintenance cost & downtime by clinic / device / manufacturer
        if any(k in q for k in ("downtime", "maintenance", "停機", "停机", "維修", "维修", "故障", "成本")):
            if any(k in q for k in ("manufacturer", "廠牌", "品牌", "廠商", "厂商")):
                return (
                    "SELECT d.manufacturer, COUNT(m.log_id) AS incident_count, "
                    "ROUND(SUM(m.downtime_hours), 1) AS total_downtime_hours, "
                    "ROUND(SUM(m.cost_usd), 2) AS total_cost_usd "
                    "FROM device_maintenance_logs m "
                    "JOIN medical_devices d ON m.device_id = d.device_id "
                    "GROUP BY d.manufacturer "
                    "ORDER BY total_cost_usd DESC"
                )
            return (
                "SELECT c.clinic_name, c.city, COUNT(m.log_id) AS maintenance_count, "
                "ROUND(SUM(m.downtime_hours), 1) AS total_downtime_hours, "
                "ROUND(SUM(m.cost_usd), 2) AS total_cost_usd "
                "FROM device_maintenance_logs m "
                "JOIN clinics c ON m.clinic_id = c.clinic_id "
                "GROUP BY c.clinic_id, c.clinic_name, c.city "
                "ORDER BY total_downtime_hours DESC"
            )

        # 5. Patient PII compliance demo
        if any(k in q for k in ("patient", "phone", "病患", "患者", "電話", "电话", "pii")):
            return (
                "SELECT a.appointment_id, c.clinic_name, a.department, a.appointment_date, "
                "a.status, a.patient_name, a.patient_phone "
                "FROM clinic_appointments a "
                "JOIN clinics c ON a.clinic_id = c.clinic_id "
                "ORDER BY a.appointment_date DESC"
            )

        # 6. Clinic wait time / no-show / revenue
        if any(k in q for k in ("wait", "no_show", "no-show", "revenue", "營收", "营收", "候診", "候诊", "爽約", "爽约", "排班", "預約", "预约")):
            return (
                "SELECT c.clinic_name, c.city, COUNT(a.appointment_id) AS total_appointments, "
                "SUM(CASE WHEN a.status = 'no_show' THEN 1 ELSE 0 END) AS no_show_count, "
                "ROUND(AVG(CASE WHEN a.status = 'completed' THEN a.wait_time_min END), 1) AS avg_wait_min, "
                "ROUND(SUM(a.revenue_usd), 2) AS total_revenue_usd "
                "FROM clinic_appointments a "
                "JOIN clinics c ON a.clinic_id = c.clinic_id "
                "GROUP BY c.clinic_id, c.clinic_name, c.city "
                "ORDER BY total_revenue_usd DESC"
            )

        # Default overview: devices by clinic
        return (
            "SELECT c.clinic_name, c.country, COUNT(d.device_id) AS device_count, "
            "SUM(CASE WHEN d.status = 'maintenance' THEN 1 ELSE 0 END) AS in_maintenance "
            "FROM clinics c "
            "LEFT JOIN medical_devices d ON c.clinic_id = d.clinic_id "
            "GROUP BY c.clinic_id, c.clinic_name, c.country "
            "ORDER BY device_count DESC"
        )

    @staticmethod
    def _demo_summarize(question: str, query_result: dict[str, Any]) -> str:
        rows = query_result.get("rows", [])
        count = query_result.get("row_count", 0)
        redacted = query_result.get("redacted_columns", [])
        elapsed = query_result.get("elapsed_ms", 0)

        if count == 0:
            return f"Query completed in {elapsed}ms with 0 matching records."

        top_preview = ", ".join(f"{k}={v}" for k, v in list(rows[0].items())[:4])
        msg = f"Found {count} record(s) in {elapsed}ms. Top entry: {top_preview}."
        if redacted:
            msg += f" Healthcare PII compliance guard automatically redacted column(s): {', '.join(redacted)}."
        return msg
