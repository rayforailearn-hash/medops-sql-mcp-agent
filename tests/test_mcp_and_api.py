"""Integration tests for MCP Server tools, FastAPI SSE endpoints, and Execution-Accuracy Eval."""

import json
from fastapi.testclient import TestClient

from eval.run_sql_eval import run_evaluation
from src.api import app
from src.mcp_server import describe_table, execute_readonly_sql, get_kpi_definitions, list_tables


class TestMCPServerTools:

    def test_progressive_disclosure_tools(self):
        tables = json.loads(list_tables())
        assert len(tables) == 5
        table_names = {t["table"] for t in tables}
        assert "medical_devices" in table_names
        assert "clinic_appointments" in table_names

        detail = json.loads(describe_table("clinic_appointments"))
        assert detail["table"] == "clinic_appointments"
        pii_flags = {c["name"]: c["pii_protected"] for c in detail["columns"]}
        assert pii_flags["patient_name"] is True
        assert pii_flags["patient_phone"] is True
        # Sample rows must already be masked
        assert "***" in detail["sample_rows"][0]["patient_name"]

    def test_describe_table_blocks_unauthorized(self):
        res = json.loads(describe_table("sqlite_master"))
        assert res["ok"] is False

    def test_kpi_definitions_tool(self):
        kpis = json.loads(get_kpi_definitions())
        assert "low_stock_alert" in kpis
        assert "no_show_rate" in kpis

    def test_execute_readonly_sql_safe_and_blocked(self):
        ok_res = json.loads(execute_readonly_sql("SELECT clinic_name FROM clinics"))
        assert ok_res["ok"] is True
        assert ok_res["row_count"] == 5

        bad_res = json.loads(execute_readonly_sql("DELETE FROM clinics"))
        assert bad_res["ok"] is False


class TestFastAPIServerAndSSE:

    client = TestClient(app)

    def test_health_and_schema_and_ui(self):
        r_ui = self.client.get("/")
        assert r_ui.status_code == 200
        assert "MedOps" in r_ui.text

        r_health = self.client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"
        assert r_health.json()["tables"] == 5

        r_schema = self.client.get("/api/schema")
        assert r_schema.status_code == 200
        assert len(r_schema.json()["tables"]) == 5

    def test_sync_query_endpoint(self):
        res = self.client.post("/api/query", json={"question": "Compare maintenance cost by manufacturer"})
        assert res.status_code == 200
        body = res.json()
        assert body["error"] is None
        assert body["query_result"]["row_count"] >= 4
        assert body["chart_spec"] is not None

    def test_sse_stream_endpoint_emits_start_step_done(self):
        with self.client.stream(
            "POST",
            "/api/query/stream",
            json={"question": "Which medical devices currently have open unresolved maintenance tickets?"},
        ) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            raw = "".join(resp.iter_text())

        assert "event: start" in raw
        assert "event: step" in raw
        assert '"node": "discover_schema"' in raw
        assert '"node": "execute_sql"' in raw
        assert "event: done" in raw


def test_execution_accuracy_eval_suite_passes():
    report = run_evaluation()
    assert report["all_passed"] is True
    assert report["execution_accuracy"] == 1.0
    assert report["pii_compliance_rate"] == 1.0
    assert report["security_block_rate"] == 1.0
