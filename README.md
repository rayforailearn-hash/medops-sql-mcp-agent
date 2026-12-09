<div align="center">

![MedOps SQL MCP Agent Banner](docs/hero-banner.svg)

# MedOps SQL MCP Agent

**Self-Correcting Healthcare & Medical Device Operations Text-to-SQL AI Agent built with LangGraph, FastMCP, sqlglot AST Sandbox & FastAPI SSE**

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-0EA5E9)](#architecture)
[![MCP](https://img.shields.io/badge/Protocol-MCP%20Server-14B8A6)](#mcp-server-integration)
[![FastAPI](https://img.shields.io/badge/Streaming-FastAPI%20SSE-059669?logo=fastapi&logoColor=white)](#quick-start)
[![Compliance](https://img.shields.io/badge/Compliance-HIPAA%2FPDPA%20PII%20Masking-6366F1)](#security--compliance-guardrails)

**English** | [繁體中文](README.zh-TW.md)

</div>

---

## Overview

**MedOps SQL MCP Agent** turns natural-language operational questions into validated, read-only SQL analytics across an **APAC multi-site healthcare & medical-device database** (clinics in Singapore, Ho Chi Minh City, Kuala Lumpur, Shenzhen, and Taipei; imaging/IVD devices; maintenance downtime logs; consumable expiry/stock alerts; and clinic appointment schedules).

It is purpose-built to demonstrate **production-ready Text-to-SQL engineering** without external infrastructure friction—works **out of the box in Zero-Cost Demo Mode** (no API key needed) and switches seamlessly to **any OpenAI-compatible LLM** (Qwen, DeepSeek, Doubao/Volcengine, OpenAI) via `.env`.

---

## Architecture

```mermaid
flowchart TD
    UI["Web Analytics Console / API Client"] -->|POST /api/query/stream (SSE)| API["FastAPI SSE Server"]
    API --> LG["LangGraph StateGraph (MemorySaver Checkpointer)"]
    LG --> N1["1. discover_schema (MCP Progressive Disclosure + KPI Definitions)"]
    N1 --> N2["2. generate_sql (OpenAI-Compatible LLM / Demo Router)"]
    N2 --> N3["3. execute_sql (sqlglot AST Guard + Read-Only SQLite + Timeout + PII Redaction)"]
    N3 -->|security_blocked| Refusal["safe_refusal (Immediate Short-Circuit, Zero Retries)"]
    N3 -->|execution_error & attempts < 3| N4["self_correct_sql (Feeds SQLite Error Back to LLM)"]
    N4 --> N3
    N3 -->|success| N5["4. summarize_answer (Executive Insight + Auto Chart Spec)"]
    N5 --> END_NODE["SSE done event → Live Table & Chart"]
```

---

## Key Engineering Highlights

### 1. Standard Model Context Protocol (MCP) Server
- Implemented with MCP Python SDK v2 `MCPServer` ([src/mcp_server.py](src/mcp_server.py)), runnable directly as a standalone `stdio` MCP server for **Claude Desktop, Cursor, or Antigravity**.
- Applies **progressive disclosure** to minimize token overhead:
  - `list_tables()` → table names, business descriptions, and row counts.
  - `describe_table(table_name)` → columns, types, PII protection flags, and PII-masked sample rows.
  - `get_kpi_definitions()` → official MedOps semantic layer (*low stock alert*, *expiring soon*, *open maintenance ticket*, *no-show rate*).
  - `execute_readonly_sql(sql)` → AST-guarded, read-only, PII-redacted execution.

### 2. LangGraph Self-Correcting StateGraph
- Clean 6-node [StateGraph](src/agent/graph.py) (`discover_schema → generate_sql → execute_sql → [self_correct_sql] → summarize_answer / safe_refusal`) with `MemorySaver` checkpointer and `recursion_limit=20`.
- **Smart Failure Routing**:
  - **SQLite execution/syntax errors** (`execution_error`) automatically loop through `self_correct_sql` with the exact error trace (up to `MAX_SQL_RETRIES=3`).
  - **Security policy violations** (`security_blocked`) immediately short-circuit to `safe_refusal` on attempt 1—never wasting tokens retrying an attack.

### 3. Security & Compliance Guardrails
- **sqlglot AST Static Analysis** ([src/security/sql_guard.py](src/security/sql_guard.py)): Parses every query into an Abstract Syntax Tree (no brittle regex), blocking `DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `PRAGMA`, `ATTACH`, multi-statement injection (`; DROP ...`), and unauthorized/system tables (`sqlite_master`).
- **Auto-LIMIT & Timeout Sandbox**: Automatically injects or clamps `LIMIT <= SQL_MAX_ROWS`, opens SQLite in `mode=ro` URI read-only mode, and enforces a strict query timeout via `set_progress_handler`.
- **Healthcare PII Redaction (HIPAA / PDPA)**: Automatically detects and masks sensitive columns (`patient_name`, `patient_phone`, etc.) *before* query rows reach either the LLM summarizer or the frontend UI.

### 4. Real-Time FastAPI SSE + Zero-Build Analytics UI + EX Evaluation
- **Server-Sent Events (`POST /api/query/stream`)**: Streams every LangGraph node transition (`start`, `step`, `done`) live to the zero-build dark-mode Web UI ([static/index.html](static/index.html)) with interactive tables, auto-generated bar charts, and one-click PII & SQL injection demos.
- **Execution-Accuracy (EX) Evaluation Suite** ([eval/run_sql_eval.py](eval/run_sql_eval.py)): Compares actual SQL query result sets against golden SQL answers across 10 MedOps cases (analytics, PII redaction compliance, and adversarial injection blocking).

---

## Built-In APAC MedOps Sample Database

Automatically seeded at `data/medops.db` ([src/db/seed_db.py](src/db/seed_db.py)):

| Table | Purpose |
|---|---|
| `clinics` | 5 APAC clinics (Singapore, Ho Chi Minh City, Kuala Lumpur, Shenzhen, Taipei) |
| `medical_devices` | 12 Imaging, IVD Analyzer, Patient Monitor, and Infusion Pump assets (Philips, Sysmex, Mindray, Siemens, GE) |
| `device_maintenance_logs` | Preventive/corrective/calibration tickets, downtime hours, cost USD, severity, root cause |
| `medical_consumables` | Reagents, sterile supplies, medications with stock qty, reorder levels, expiry dates, suppliers |
| `clinic_appointments` | Department schedules, wait time, no-shows, revenue, plus synthetic `patient_name` & `patient_phone` PII fields |

---

## Quick Start

### 1. Install Dependencies
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Launch FastAPI SSE Server & Web Console (Zero-Cost Demo Mode by Default)
```bash
# Optional: configure a real OpenAI-compatible LLM (Qwen / DeepSeek / Doubao / OpenAI)
cp .env.example .env

uvicorn src.api:app --reload --port 8000
# Open http://localhost:8000
```

### 3. Run Pytest Suite & Execution-Accuracy Evaluation
```bash
# Run all unit & integration tests (SQL AST guard, LangGraph self-correction, MCP tools, FastAPI SSE)
python -m pytest -v

# Run 10-case Execution-Accuracy + PII + Security benchmark
python -m eval.run_sql_eval
```

### 4. MCP Server Integration
Run standalone over `stdio` for any MCP-compatible client:
```bash
python -m src.mcp_server
```
Example MCP client config:
```json
{
  "mcpServers": {
    "medops-sql": {
      "command": "python",
      "args": ["-m", "src.mcp_server"]
    }
  }
}
```
