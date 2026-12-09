"""FastAPI application with real-time Server-Sent Events (SSE) for the MedOps SQL Agent."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from src.agent.graph import MedOpsSQLAgent
from src.config import PROJECT_ROOT, get_settings

settings = get_settings()
agent = MedOpsSQLAgent(settings=settings)

app = FastAPI(
    title="MedOps SQL MCP Agent",
    version="1.0.0",
    description="Healthcare & Medical Device Operations Text-to-SQL AI Agent (LangGraph + MCP + SQL AST Sandbox + SSE)",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_INDEX = PROJECT_ROOT / "static" / "index.html"


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000, description="Natural language analytics question")
    thread_id: str | None = Field(default=None, description="Optional LangGraph thread ID for checkpointing")


@app.get("/", include_in_schema=False)
def serve_ui():
    return FileResponse(STATIC_INDEX)


@app.get("/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "mode": "demo" if settings.is_demo_mode else "live_llm",
        "model": "deterministic-demo" if settings.is_demo_mode else settings.llm_model,
        "pii_redaction": settings.enable_pii_redaction,
        "tables": len(agent.repo.list_tables()),
    }


@app.get("/api/schema")
def get_schema() -> dict[str, Any]:
    return {
        "tables": agent.repo.list_tables(),
        "kpis": agent.repo.get_kpi_definitions(),
    }


@app.post("/api/query")
def run_query(req: QueryRequest) -> dict[str, Any]:
    """Synchronous query endpoint returning final SQL, rows, chart spec, and LangGraph trace."""
    tid = req.thread_id or str(uuid.uuid4())
    state = agent.run(req.question, thread_id=tid)
    return {
        "thread_id": tid,
        "question": state["question"],
        "sql": state["generated_sql"],
        "answer": state["answer"],
        "error": state["sql_error"],
        "error_category": state["error_category"],
        "attempts": state["attempt"],
        "query_result": state["query_result"],
        "chart_spec": state["chart_spec"],
        "steps_trace": state["steps_trace"],
    }


@app.post("/api/query/stream")
def stream_query(req: QueryRequest):
    """Real-time SSE endpoint streaming each LangGraph node transition as JSON events."""
    tid = req.thread_id or str(uuid.uuid4())

    def event_generator():
        yield f"event: start\ndata: {json.dumps({'thread_id': tid, 'question': req.question}, ensure_ascii=False)}\n\n"
        final_payload: dict[str, Any] = {
            "thread_id": tid,
            "question": req.question,
            "sql": "",
            "answer": "",
            "error": None,
            "error_category": None,
            "query_result": None,
            "chart_spec": None,
        }
        try:
            for update in agent.stream(req.question, thread_id=tid):
                for node_name, node_state in update.items():
                    if "generated_sql" in node_state:
                        final_payload["sql"] = node_state["generated_sql"]
                    if "query_result" in node_state:
                        final_payload["query_result"] = node_state["query_result"]
                    if "chart_spec" in node_state:
                        final_payload["chart_spec"] = node_state["chart_spec"]
                    if "answer" in node_state:
                        final_payload["answer"] = node_state["answer"]
                    if "sql_error" in node_state:
                        final_payload["error"] = node_state["sql_error"]
                    if "error_category" in node_state:
                        final_payload["error_category"] = node_state["error_category"]

                    step_event = {
                        "node": node_name,
                        "trace": node_state.get("steps_trace", []),
                    }
                    yield f"event: step\ndata: {json.dumps(step_event, ensure_ascii=False, default=str)}\n\n"

            yield f"event: done\ndata: {json.dumps(final_payload, ensure_ascii=False, default=str)}\n\n"
        except Exception as exc:
            yield f"event: error\ndata: {json.dumps({'error': str(exc)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
