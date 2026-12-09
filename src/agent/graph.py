"""LangGraph Self-Correcting Text-to-SQL Agent.

Graph topology:
    START
      └─▶ discover_schema (progressive MCP schema + KPI retrieval)
            └─▶ generate_sql (LLM or zero-cost Demo planner)
                  └─▶ execute_sql (sqlglot AST sandbox + read-only SQLite + PII redaction)
                        ├─(security_blocked)──────────▶ safe_refusal ─▶ END
                        ├─(execution_error & retry)───▶ self_correct_sql ─▶ execute_sql
                        ├─(execution_error exhausted)─▶ safe_refusal ─▶ END
                        └─(success)───────────────────▶ summarize_answer ─▶ END
"""

from __future__ import annotations

import operator
import sqlite3
import time
from typing import Annotated, Any, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from src.agent.llm_client import LLMClient
from src.config import Settings, get_settings
from src.db.repository import MedOpsRepository
from src.security.sql_guard import SQLSecurityError


class SQLAgentState(TypedDict):
    question: str
    schema_context: str
    kpi_context: str
    generated_sql: str
    sql_error: Optional[str]
    error_category: Optional[str]  # "security_blocked" | "execution_error" | None
    attempt: int
    max_retries: int
    query_result: Optional[dict[str, Any]]
    chart_spec: Optional[dict[str, Any]]
    answer: str
    steps_trace: Annotated[list[dict[str, Any]], operator.add]


def infer_chart_spec(query_result: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Infer a simple bar-chart payload for the Web UI when rows have 1 label + >=1 numeric column."""
    columns = query_result.get("columns", [])
    rows = query_result.get("rows", [])
    if not rows or len(columns) < 2:
        return None

    label_col = None
    numeric_cols: list[str] = []
    first_row = rows[0]
    for col in columns:
        val = first_row.get(col)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and not col.endswith("_id"):
            numeric_cols.append(col)
        elif label_col is None and isinstance(val, str):
            label_col = col

    if not label_col or not numeric_cols:
        return None

    primary_metric = numeric_cols[-1]
    return {
        "type": "bar",
        "label_column": label_col,
        "metric_column": primary_metric,
        "labels": [str(r.get(label_col, "")) for r in rows[:12]],
        "values": [float(r.get(primary_metric) or 0) for r in rows[:12]],
    }


def build_sql_agent_graph(
    repo: MedOpsRepository,
    llm: LLMClient,
    settings: Settings,
    checkpointer=None,
):
    """Compile and return the LangGraph StateGraph for MedOps Text-to-SQL."""

    def discover_schema_node(state: SQLAgentState) -> dict[str, Any]:
        t0 = time.perf_counter()
        schema_text = repo.get_full_schema_text()
        kpis = repo.get_kpi_definitions()
        kpi_text = "\n".join(f"- {k}: {v}" for k, v in kpis.items())
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "schema_context": schema_text,
            "kpi_context": kpi_text,
            "steps_trace": [{
                "node": "discover_schema",
                "status": "ok",
                "elapsed_ms": ms,
                "detail": f"Loaded {len(repo.list_tables())} MedOps tables and {len(kpis)} KPI definitions via MCP schema layer.",
            }],
        }

    def generate_sql_node(state: SQLAgentState) -> dict[str, Any]:
        t0 = time.perf_counter()
        sql = llm.generate_sql(
            question=state["question"],
            schema_text=state["schema_context"],
            kpi_text=state["kpi_context"],
        )
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "generated_sql": sql,
            "attempt": 1,
            "sql_error": None,
            "error_category": None,
            "steps_trace": [{
                "node": "generate_sql",
                "status": "ok",
                "elapsed_ms": ms,
                "sql": sql,
                "mode": "demo" if llm.demo_mode else settings.llm_model,
            }],
        }

    def execute_sql_node(state: SQLAgentState) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            result = repo.execute_safe_query(
                state["generated_sql"],
                max_rows=settings.sql_max_rows,
                enable_pii_redaction=settings.enable_pii_redaction,
            )
            ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "query_result": result,
                "generated_sql": result["executed_sql"],
                "sql_error": None,
                "error_category": None,
                "steps_trace": [{
                    "node": "execute_sql",
                    "status": "ok",
                    "attempt": state["attempt"],
                    "elapsed_ms": ms,
                    "row_count": result["row_count"],
                    "redacted_columns": result["redacted_columns"],
                }],
            }
        except SQLSecurityError as exc:
            ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "query_result": None,
                "sql_error": str(exc),
                "error_category": "security_blocked",
                "steps_trace": [{
                    "node": "execute_sql",
                    "status": "blocked",
                    "attempt": state["attempt"],
                    "elapsed_ms": ms,
                    "error": str(exc),
                }],
            }
        except (sqlite3.Error, TimeoutError, Exception) as exc:
            ms = round((time.perf_counter() - t0) * 1000, 2)
            return {
                "query_result": None,
                "sql_error": str(exc),
                "error_category": "execution_error",
                "steps_trace": [{
                    "node": "execute_sql",
                    "status": "error",
                    "attempt": state["attempt"],
                    "elapsed_ms": ms,
                    "error": str(exc),
                }],
            }

    def self_correct_sql_node(state: SQLAgentState) -> dict[str, Any]:
        t0 = time.perf_counter()
        next_attempt = state["attempt"] + 1
        fixed_sql = llm.generate_sql(
            question=state["question"],
            schema_text=state["schema_context"],
            kpi_text=state["kpi_context"],
            previous_sql=state["generated_sql"],
            error_message=state["sql_error"],
        )
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "generated_sql": fixed_sql,
            "attempt": next_attempt,
            "steps_trace": [{
                "node": "self_correct_sql",
                "status": "retry",
                "attempt": next_attempt,
                "elapsed_ms": ms,
                "previous_error": state["sql_error"],
                "sql": fixed_sql,
            }],
        }

    def summarize_answer_node(state: SQLAgentState) -> dict[str, Any]:
        t0 = time.perf_counter()
        result = state["query_result"] or {}
        answer = llm.summarize_results(state["question"], state["generated_sql"], result)
        chart = infer_chart_spec(result)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "answer": answer,
            "chart_spec": chart,
            "steps_trace": [{
                "node": "summarize_answer",
                "status": "ok",
                "elapsed_ms": ms,
                "has_chart": chart is not None,
            }],
        }

    def safe_refusal_node(state: SQLAgentState) -> dict[str, Any]:
        category = state.get("error_category")
        err = state.get("sql_error") or "Unknown error"
        if category == "security_blocked":
            answer = f"Blocked by SQL Safety Sandbox: {err}"
        else:
            answer = f"Query failed after {state['attempt']} attempt(s): {err}"
        return {
            "answer": answer,
            "chart_spec": None,
            "steps_trace": [{
                "node": "safe_refusal",
                "status": "stopped",
                "reason": category,
                "error": err,
            }],
        }

    def route_after_execute(state: SQLAgentState) -> str:
        if state.get("query_result") is not None:
            return "summarize_answer"
        if state.get("error_category") == "security_blocked":
            return "safe_refusal"
        if state["attempt"] < state["max_retries"]:
            return "self_correct_sql"
        return "safe_refusal"

    builder = StateGraph(SQLAgentState)
    builder.add_node("discover_schema", discover_schema_node)
    builder.add_node("generate_sql", generate_sql_node)
    builder.add_node("execute_sql", execute_sql_node)
    builder.add_node("self_correct_sql", self_correct_sql_node)
    builder.add_node("summarize_answer", summarize_answer_node)
    builder.add_node("safe_refusal", safe_refusal_node)

    builder.add_edge(START, "discover_schema")
    builder.add_edge("discover_schema", "generate_sql")
    builder.add_edge("generate_sql", "execute_sql")
    builder.add_conditional_edges(
        "execute_sql",
        route_after_execute,
        {
            "summarize_answer": "summarize_answer",
            "self_correct_sql": "self_correct_sql",
            "safe_refusal": "safe_refusal",
        },
    )
    builder.add_edge("self_correct_sql", "execute_sql")
    builder.add_edge("summarize_answer", END)
    builder.add_edge("safe_refusal", END)

    return builder.compile(checkpointer=checkpointer or MemorySaver())


class MedOpsSQLAgent:
    """High-level facade wrapping the compiled LangGraph SQL agent."""

    def __init__(self, settings: Settings | None = None, repo: MedOpsRepository | None = None, llm: LLMClient | None = None):
        self.settings = settings or get_settings()
        self.repo = repo or MedOpsRepository(self.settings.db_path, timeout_seconds=self.settings.sql_timeout_seconds)
        self.llm = llm or LLMClient(self.settings)
        self.graph = build_sql_agent_graph(self.repo, self.llm, self.settings)

    def _initial_state(self, question: str) -> SQLAgentState:
        return {
            "question": question,
            "schema_context": "",
            "kpi_context": "",
            "generated_sql": "",
            "sql_error": None,
            "error_category": None,
            "attempt": 0,
            "max_retries": self.settings.max_sql_retries,
            "query_result": None,
            "chart_spec": None,
            "answer": "",
            "steps_trace": [],
        }

    def run(self, question: str, thread_id: str = "default") -> SQLAgentState:
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 20}
        return self.graph.invoke(self._initial_state(question), config=config)

    def stream(self, question: str, thread_id: str = "default"):
        """Yield node-by-node state updates for real-time FastAPI SSE streaming."""
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 20}
        for chunk in self.graph.stream(self._initial_state(question), config=config, stream_mode="updates"):
            yield chunk
