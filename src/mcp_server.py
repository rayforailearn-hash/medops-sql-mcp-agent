"""Standard Model Context Protocol (MCP) Server for MedOps SQL Analytics.

Exposes progressive-disclosure database tools over MCP:
- list_tables          : Step 1 — discover available tables & row counts
- describe_table       : Step 2 — inspect schema & PII-masked sample rows for one table
- get_kpi_definitions  : Domain semantic layer for healthcare operations KPIs
- execute_readonly_sql : AST-validated, read-only, PII-redacted SQL execution

Run standalone as a stdio MCP server (for Claude Desktop / Cursor / Antigravity):
    python -m src.mcp_server
"""

from __future__ import annotations

import json
from typing import Any

try:
    # MCP Python SDK v2+
    from mcp.server.mcpserver import MCPServer
except ImportError:
    # Fallback for MCP Python SDK v1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

from src.config import get_settings
from src.db.repository import MedOpsRepository
from src.security.sql_guard import SQLSecurityError

settings = get_settings()
repo = MedOpsRepository(settings.db_path, timeout_seconds=settings.sql_timeout_seconds)

mcp = MCPServer(
    name="medops-sql-mcp",
    instructions=(
        "Read-only healthcare & medical-device operations SQL server. "
        "Always inspect tables via list_tables/describe_table and check get_kpi_definitions "
        "before calling execute_readonly_sql."
    ),
)


@mcp.tool()
def list_tables() -> str:
    """List all allowed MedOps operational tables with descriptions and row counts."""
    return json.dumps(repo.list_tables(), ensure_ascii=False, indent=2)


@mcp.tool()
def describe_table(table_name: str) -> str:
    """Inspect column schema, types, PII flags, and masked sample rows for a specific table."""
    try:
        return json.dumps(repo.describe_table(table_name), ensure_ascii=False, indent=2)
    except SQLSecurityError as exc:
        return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)


@mcp.tool()
def get_kpi_definitions() -> str:
    """Return official healthcare operations KPI definitions (low stock, expiring soon, no-show rate, etc.)."""
    return json.dumps(repo.get_kpi_definitions(), ensure_ascii=False, indent=2)


@mcp.tool()
def execute_readonly_sql(sql: str) -> str:
    """Validate and execute a read-only SELECT query with automatic LIMIT and healthcare PII redaction."""
    try:
        result: dict[str, Any] = repo.execute_safe_query(
            sql,
            max_rows=settings.sql_max_rows,
            enable_pii_redaction=settings.enable_pii_redaction,
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    except (SQLSecurityError, TimeoutError, Exception) as exc:
        return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()
