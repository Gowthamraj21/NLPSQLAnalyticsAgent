"""
Accuracy check against hand-written reference SQL. NEEDS Ollama running (it asks the real model).
    python eval.py
Re-run it after changing the model, the prompt or the knowledge files, and keep adding your own cases.
"""

import math
import os
import sys
import uuid

import clickhouse_connect

from agent import run_agent
from config import CH_DATABASE, CH_HOST, CH_PASSWORD, CH_PORT, CH_USER

CASES = [
    ("What is the total revenue?", "SELECT sum(SalesAmount) FROM SalesData"),
    ("What is the total profit?", "SELECT sum(Profit) FROM SalesData"),
    ("How many orders are there?", "SELECT uniqExact(OrderID) FROM SalesData"),
    (
        "Which region has the highest revenue?",
        "SELECT Region FROM SalesData GROUP BY Region ORDER BY sum(SalesAmount) DESC LIMIT 1",
    ),
    ("What is the overall profit margin percentage?", "SELECT sum(Profit) / sum(SalesAmount) FROM SalesData"),
    (
        "Which product sold the most units?",
        "SELECT Product FROM SalesData GROUP BY Product ORDER BY sum(Quantity) DESC LIMIT 1",
    ),
    ("What was the revenue in 2025?", "SELECT sum(SalesAmount) FROM SalesData WHERE toYear(OrderDate) = 2025"),
    (
        "What is the average order value for the Wholesale segment?",
        "SELECT sum(SalesAmount) / uniqExact(OrderID) FROM SalesData WHERE Segment = 'Wholesale'",
    ),
    ("How many sales executives are in Team A?", "SELECT count() FROM SalesExecutives WHERE Team = 'Team A'"),
    (
        "Which team has the highest profit?",
        "SELECT Team FROM SalesData GROUP BY Team ORDER BY sum(Profit) DESC LIMIT 1",
    ),
]


def matches(expected, cells):
    if isinstance(expected, (int, float)):
        want = [float(expected), float(expected) * 100]  # a ratio may be answered as a percentage
        return any(
            isinstance(c, (int, float)) and any(math.isclose(c, w, rel_tol=0.005, abs_tol=0.01) for w in want)
            for c in cells
        )
    return expected in cells


def main():
    ch = clickhouse_connect.get_client(
        host=CH_HOST,
        port=CH_PORT,
        username=CH_USER,
        password=CH_PASSWORD,
        database=CH_DATABASE,
        autogenerate_session_id=False,
    )
    passed = 0
    for question, ref in CASES:
        expected = ch.query(ref).result_rows[0][0]
        out = run_agent(question, "eval-" + uuid.uuid4().hex[:6])
        cells = [v for row in (out["table"] or {"data": []})["data"] for v in row]
        ok = matches(expected, cells)
        passed += ok
        print(
            f"{'PASS' if ok else 'FAIL'}  {question}\n        expected={expected}  warnings={len(out['warnings'])}  {out['seconds']}s"
        )
    accuracy = passed / len(CASES)
    print(f"\n{passed}/{len(CASES)} correct ({accuracy:.0%})")
    minimum = float(os.getenv("EVAL_MIN_ACCURACY", "0"))  # CI sets e.g. 0.7 to fail the job below that
    sys.exit(0 if accuracy >= minimum else 1)


if __name__ == "__main__":
    main()
