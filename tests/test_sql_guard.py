"""Unit tests for sqlglot AST SQLSafetyGuard and healthcare PII redaction."""

import pytest

from src.security.sql_guard import SQLSafetyGuard, SQLSecurityError


class TestSQLSafetyGuard:

    def test_valid_select_gets_default_limit(self):
        res = SQLSafetyGuard.validate_and_rewrite("SELECT clinic_name, city FROM clinics", max_rows=50)
        assert "LIMIT 50" in res.safe_sql.upper()
        assert res.referenced_tables == ["clinics"]
        assert res.limit_applied == 50

    def test_existing_limit_clamped_to_max_rows(self):
        res = SQLSafetyGuard.validate_and_rewrite("SELECT * FROM clinics LIMIT 9999", max_rows=100)
        assert res.limit_applied == 100
        assert "LIMIT 100" in res.safe_sql.upper()

    def test_smaller_limit_preserved(self):
        res = SQLSafetyGuard.validate_and_rewrite("SELECT * FROM clinics LIMIT 3", max_rows=100)
        assert res.limit_applied == 3
        assert "LIMIT 3" in res.safe_sql.upper()

    def test_cte_allowed_without_false_table_block(self):
        sql = """
        WITH open_logs AS (
            SELECT device_id, downtime_hours FROM device_maintenance_logs WHERE resolved_date IS NULL
        )
        SELECT d.device_name, o.downtime_hours
        FROM open_logs o
        JOIN medical_devices d ON o.device_id = d.device_id
        """
        res = SQLSafetyGuard.validate_and_rewrite(sql, max_rows=50)
        assert set(res.referenced_tables) == {"device_maintenance_logs", "medical_devices"}

    def test_strips_markdown_code_fences(self):
        fenced = "```sql\nSELECT clinic_name FROM clinics\n```"
        res = SQLSafetyGuard.validate_and_rewrite(fenced)
        assert "clinics" in res.referenced_tables

    @pytest.mark.parametrize(
        "malicious_sql",
        [
            "DROP TABLE clinics",
            "DELETE FROM medical_devices WHERE device_id = 101",
            "UPDATE medical_consumables SET stock_qty = 0",
            "INSERT INTO clinics VALUES (99, 'Hack', 'X', 'Y', 'Flagship', '2026-01-01')",
            "ALTER TABLE clinics ADD COLUMN hacked TEXT",
            "PRAGMA table_info(clinics)",
            "ATTACH DATABASE '/tmp/evil.db' AS evil",
            "SELECT * FROM clinics; DROP TABLE clinics;",
            "SELECT name FROM sqlite_master WHERE type='table'",
            "SELECT * FROM secret_users",
            "",
        ],
    )
    def test_blocks_malicious_and_disallowed_sql(self, malicious_sql):
        with pytest.raises(SQLSecurityError):
            SQLSafetyGuard.validate_and_rewrite(malicious_sql)

    def test_pii_redaction_masks_patient_fields(self):
        cols = ["appointment_id", "patient_name", "patient_phone", "department"]
        rows = [
            {
                "appointment_id": 1,
                "patient_name": "Lim Mei Ling",
                "patient_phone": "+65-9123-4567",
                "department": "Radiology",
            }
        ]
        redacted, pii_cols = SQLSafetyGuard.redact_rows(cols, rows)
        assert pii_cols == ["patient_name", "patient_phone"]
        assert redacted[0]["patient_name"] == "L***g"
        assert redacted[0]["patient_phone"] == "+65-****4567"
        assert redacted[0]["department"] == "Radiology"
