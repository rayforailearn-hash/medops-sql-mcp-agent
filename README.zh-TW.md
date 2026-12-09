<div align="center">

![MedOps SQL MCP Agent Banner](docs/hero-banner.svg)

# MedOps SQL MCP Agent（智慧醫療／醫材營運 Text-to-SQL AI Agent）

**結合 LangGraph 自我修正迴圈、標準 MCP Server、sqlglot AST 唯讀安全沙盒、醫療 PII 脫敏與 FastAPI SSE 即時串流的數據分析平台**

[English](README.md) | **繁體中文**

</div>

---

## 專案概述

**MedOps SQL MCP Agent** 將自然語言營運問題轉換為經 AST 安全驗證的唯讀 SQL 查詢，內建 **APAC 多據點智慧醫療／醫材營運範例資料庫**（涵蓋新加坡、胡志明市、吉隆坡、深圳、台北 5 間診所據點、影像／檢驗儀器資產、停機維修紀錄、藥材耗材效期與低庫存預警、門診候診與營收排班）。

開箱即支援 **零 API Key 成本的 Demo 模式**（clone 下來 10 秒即可啟動 Web UI 與全套測試），填入 `.env` 即可無縫切換至 **Qwen / DeepSeek / 豆包（火山引擎）/ OpenAI** 等任何相容大模型。

---

## 核心架構

```mermaid
flowchart TD
    UI["Web 分析控制台 / API 呼叫方"] -->|POST /api/query/stream (SSE)| API["FastAPI SSE 服務"]
    API --> LG["LangGraph StateGraph (MemorySaver Checkpointer)"]
    LG --> N1["1. discover_schema（MCP 漸進式 Schema ＋ KPI 語義層）"]
    N1 --> N2["2. generate_sql（OpenAI 相容 LLM / Demo 路由）"]
    N2 --> N3["3. execute_sql（sqlglot AST 沙盒 ＋ 唯讀 SQLite ＋ 超時中斷 ＋ PII 脫敏）"]
    N3 -->|security_blocked| Refusal["safe_refusal（惡意攻擊立即熔斷，絕不重試）"]
    N3 -->|execution_error 且重試 < 3| N4["self_correct_sql（回傳 SQLite 報錯自動重寫）"]
    N4 --> N3
    N3 -->|成功| N5["4. summarize_answer（營運洞察摘要 ＋ 自動圖表規格）"]
    N5 --> END_NODE["SSE done 事件 → 即時表格與柱狀圖"]
```

---

## 核心工程亮點

1. **標準 MCP（Model Context Protocol）Server**（[src/mcp_server.py](src/mcp_server.py)）：
   - 基於 `FastMCP` 封裝 `list_tables`、`describe_table`、`get_kpi_definitions`、`execute_readonly_sql` 四個漸進式披露工具，可直接掛載至 Claude Desktop、Cursor 或 Antigravity。
2. **LangGraph 自我修正狀態圖**（[src/agent/graph.py](src/agent/graph.py)）：
   - 明確區分 **執行語法錯誤（自動進入 `self_correct_sql` 修正重試最多 3 次）** 與 **安全攔截（`security_blocked` 立即短路拒絕）**。
3. **sqlglot AST 安全沙盒與醫療 PII 脫敏**（[src/security/sql_guard.py](src/security/sql_guard.py)）：
   - 透過語法樹解析嚴格限制單條 `SELECT`／`CTE`，阻擋 `DROP/DELETE/UPDATE/INSERT/PRAGMA/ATTACH`、多語句注入與 `sqlite_master` 系統表探測；強制 `LIMIT` 與唯讀連線，並在資料回傳給 LLM 與前端前自動遮蔽 `patient_name` 與 `patient_phone`。
4. **FastAPI SSE 即時串流 ＋ Execution-Accuracy 評測**（[src/api.py](src/api.py)、[eval/run_sql_eval.py](eval/run_sql_eval.py)）：
   - 每個 LangGraph 節點狀態即時經 SSE 推播至深色分析介面（[static/index.html](static/index.html)），並附 10 條涵蓋執行結果比對、PII 合規與注入攔截的自動化評測腳本。

---

## 快速開始

```bash
# 1. 安裝依賴
python -m venv .venv
pip install -r requirements.txt

# 2. 啟動 FastAPI SSE 服務與互動分析頁（預設 Demo 模式免 API Key）
uvicorn src.api:app --reload --port 8000
# 瀏覽器開啟 http://localhost:8000

# 3. 執行單元／整合測試與 Execution-Accuracy 評測
python -m pytest -v
python -m eval.run_sql_eval

# 4. 單獨啟動標準 MCP Server (stdio)
python -m src.mcp_server
```
