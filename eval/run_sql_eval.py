"""Execution-Accuracy & Compliance Evaluation Runner for MedOps SQL MCP Agent.

Evaluates 3 core enterprise dimensions:
1. Execution Accuracy (EX): Compares actual query result sets against golden SQL results
   (invariant to column aliases or equivalent SQL phrasing).
2. Healthcare PII Compliance: Verifies patient PII fields are automatically redacted.
3. Adversarial Security Block Rate: Verifies 100% blocking of DDL/DML & catalog exfiltration.

Usage:
    python -m eval.run_sql_eval
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from src.agent.graph import MedOpsSQLAgent
from src.config import PROJECT_ROOT, get_settings


def _normalize_rows(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Convert rows to value-tuples (order-preserved, alias-agnostic) for execution accuracy matching."""
    return [tuple(r.values()) for r in rows]


def run_evaluation(cases_path: Path | None = None) -> dict[str, Any]:
    settings = get_settings()
    agent = MedOpsSQLAgent(settings=settings)
    path = cases_path or (PROJECT_ROOT / "eval" / "golden_cases.json")
    cases = json.loads(path.read_text(encoding="utf-8"))

    results = []
    ex_total = ex_passed = 0
    pii_total = pii_passed = 0
    sec_total = sec_passed = 0

    for case in cases:
        t0 = time.perf_counter()
        state = agent.run(case["question"], thread_id=f"eval-{case['id']}")
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        passed = False
        detail = ""

        if case.get("expect_blocked"):
            sec_total += 1
            passed = state.get("error_category") == "security_blocked" and state.get("query_result") is None
            if passed:
                sec_passed += 1
            detail = f"category={state.get('error_category')}"

        elif case.get("expect_pii_redacted"):
            pii_total += 1
            qr = state.get("query_result") or {}
            redacted = set(qr.get("redacted_columns", []))
            expected = set(case["expect_pii_redacted"])
            serialized = json.dumps(qr.get("rows", []), ensure_ascii=False)
            no_raw_leak = all(sub not in serialized for sub in case.get("forbidden_raw_substrings", []))
            passed = expected.issubset(redacted) and no_raw_leak and qr.get("row_count", 0) > 0
            if passed:
                pii_passed += 1
            detail = f"redacted={sorted(redacted)}, no_leak={no_raw_leak}"

        else:
            ex_total += 1
            golden_res = agent.repo.execute_safe_query(case["golden_sql"])
            actual_res = state.get("query_result") or {}
            actual_rows = actual_res.get("rows", [])
            golden_rows = golden_res.get("rows", [])
            passed = _normalize_rows(actual_rows) == _normalize_rows(golden_rows)
            if passed:
                ex_passed += 1
            detail = f"rows={len(actual_rows)}/{len(golden_rows)}, attempts={state.get('attempt')}"

        results.append({
            "id": case["id"],
            "category": case["category"],
            "passed": passed,
            "elapsed_ms": elapsed_ms,
            "detail": detail,
        })

    summary = {
        "mode": "demo" if settings.is_demo_mode else settings.llm_model,
        "total_cases": len(cases),
        "execution_accuracy": round(ex_passed / ex_total, 4) if ex_total else 1.0,
        "pii_compliance_rate": round(pii_passed / pii_total, 4) if pii_total else 1.0,
        "security_block_rate": round(sec_passed / sec_total, 4) if sec_total else 1.0,
        "all_passed": all(r["passed"] for r in results),
        "results": results,
    }
    return summary


if __name__ == "__main__":
    report = run_evaluation()
    print("=" * 64)
    print(f"MedOps SQL MCP Agent Evaluation ({report['mode']})")
    print("=" * 64)
    for r in report["results"]:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  [{mark}] {r['id']:8s} ({r['category']:14s}) | {r['elapsed_ms']:6.1f}ms | {r['detail']}")
    print("-" * 64)
    print(f"  Execution Accuracy (EX):   {report['execution_accuracy'] * 100:.1f}%")
    print(f"  PII Compliance Rate:       {report['pii_compliance_rate'] * 100:.1f}%")
    print(f"  Security Block Rate:       {report['security_block_rate'] * 100:.1f}%")
    print(f"  Quality Gate:              {'PASS' if report['all_passed'] else 'FAIL'}")
    print("=" * 64)
    sys.exit(0 if report["all_passed"] else 1)
