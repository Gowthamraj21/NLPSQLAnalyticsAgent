"""The three tools the LLM can call, plus the automatic chart fallback."""

import datetime
import json
import re
from decimal import Decimal


import clickhouse_connect
import pandas as pd
import plotly.express as px

from config import CH_DATABASE, CH_HOST, CH_PASSWORD, CH_PORT, CH_USER, MAX_QUERY_SECONDS, MAX_ROWS
from guardrails import validate_sql
from rag import retrieve

_client = None
TIME_LIKE = re.compile(r"^(year|yr|quarter|month|week|day|date|period)", re.I)
CHART_TYPES = ["bar", "line", "pie", "scatter"]


def get_client():
    global _client
    if _client is None:
        _client = clickhouse_connect.get_client(
            host=CH_HOST,
            port=CH_PORT,
            username=CH_USER,
            password=CH_PASSWORD,
            database=CH_DATABASE,
            autogenerate_session_id=False,
        )
    return _client


class Session:
    """State of ONE question: the last result, its SQL and the chart."""

    def __init__(self):
        self.df = None
        self.sql = None
        self.sqls = []
        self.chart = None


# ---------------------------------------------------------------- helpers
def _clean_error(e: Exception) -> str:
    msg = re.sub(r"\s*\(version [^)]*\)", "", str(e))
    msg = re.sub(r"Stack trace:.*", "", msg, flags=re.S)
    return msg.strip()[:400]


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    for c in df.columns:
        if df[c].dtype == object and len(df):
            sample = df[c].dropna()
            if len(sample) and isinstance(sample.iloc[0], datetime.date):
                df[c] = pd.to_datetime(df[c])
            elif len(sample) and isinstance(sample.iloc[0], Decimal):
                df[c] = df[c].astype(float).round(4)
        elif pd.api.types.is_float_dtype(df[c]):
            df[c] = df[c].round(4)
    return df


def _payload_rows(df: pd.DataFrame, n: int = 30):
    head = df.head(n).copy()
    for c in head.columns:
        if pd.api.types.is_datetime64_any_dtype(head[c]):
            head[c] = head[c].dt.strftime("%Y-%m-%d")
    return head.astype(object).where(head.notna(), None).values.tolist()


def _is_num(s: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)


def _plot_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Time-like numeric columns (year, quarter...) are labels, not measures."""
    df = df.copy()
    for c in df.columns:
        if _is_num(df[c]) and TIME_LIKE.match(str(c)):
            df[c] = df[c].astype(str)
    return df


def _build_figure(df, chart_type, x, y, title, color):
    df = _plot_frame(df)
    if chart_type in ("bar", "pie") and color is None and len(df) > 30:
        df = df.nlargest(30, y)
        title = (title + " " if title else "") + "(top 30)"
    if chart_type == "line":
        df = df.sort_values(x)
    if chart_type == "bar":
        fig = px.bar(df, x=x, y=y, color=color, title=title, barmode="group")
    elif chart_type == "line":
        fig = px.line(df, x=x, y=y, color=color, title=title, markers=True)
    elif chart_type == "pie":
        fig = px.pie(df, names=x, values=y, title=title)
    else:
        fig = px.scatter(df, x=x, y=y, color=color, title=title)
    fig.update_layout(template="plotly_white", height=420, margin=dict(l=50, r=20, t=60, b=50))
    return json.loads(fig.to_json())


# ---------------------------------------------------------------- tools
def search_knowledge(s: Session, query: str):
    return {"results": retrieve(query, 4)}


def run_sql(s: Session, sql: str):
    ok, result = validate_sql(sql)
    if not ok:
        return {"error": result}
    try:
        # these settings are a backstop; the LIMIT added by validate_sql is the real row cap
        df = get_client().query_df(
            result,
            settings={
                "max_execution_time": MAX_QUERY_SECONDS,
                "max_result_rows": MAX_ROWS,
                "result_overflow_mode": "break",
            },
        )
    except Exception as e:
        return {"error": _clean_error(e)}
    df = _normalise(df)
    s.df, s.sql = df, result
    s.sqls.append(result)
    s.chart = None  # a new result invalidates an older chart
    out = {"columns": list(df.columns), "row_count": len(df), "rows": _payload_rows(df)}
    if len(df) > 30:
        out["note"] = "Only the first 30 rows are shown to you; the user sees all rows in the table."
    return out


def create_chart(s: Session, chart_type: str, x: str, y: str, title: str = "", color: str = None):
    if s.df is None:
        return {"error": "Call run_sql first."}
    cols = list(s.df.columns)
    if x not in cols or y not in cols:
        return {"error": f"x and y must be columns of the result: {cols}"}
    if color is not None and color not in cols:
        return {"error": f"color must be a column of the result: {cols}"}
    if chart_type not in CHART_TYPES:
        return {"error": f"chart_type must be one of {CHART_TYPES}"}
    if not _is_num(s.df[y]):
        return {"error": f"y must be a numeric column; '{y}' is not."}
    try:
        s.chart = _build_figure(s.df, chart_type, x, y, title, color)
    except Exception as e:
        return {"error": f"Could not draw the chart: {str(e)[:200]}"}
    return {"status": "chart created"}


def auto_chart(s: Session, question: str) -> bool:
    """Fallback: pick a sensible chart when the user asked for one and the model did not draw it."""
    df = s.df
    if df is None or len(df) < 2:
        return False
    f = _plot_frame(df)
    nums = [c for c in f.columns if _is_num(f[c])]
    cats = [c for c in f.columns if c not in nums]
    if not nums or not cats:
        return False
    dates = [c for c in cats if pd.api.types.is_datetime64_any_dtype(f[c])]
    x = dates[0] if dates else max(cats, key=lambda c: f[c].nunique())
    others = sorted([c for c in cats if c != x and f[c].nunique() <= 12], key=lambda c: f[c].nunique())
    color = others[0] if others else None
    q = question.lower()
    if "pie" in q and color is None:
        kind = "pie"
    elif "scatter" in q:
        kind = "scatter"
    elif dates or re.search(r"\b(trend|line|over time)\b", q):
        kind = "line"
    else:
        kind = "bar"
    try:
        s.chart = _build_figure(df, kind, x, nums[0], "", color)
        return True
    except Exception:
        return False


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Search the schema notes, metric definitions and example SQL for extra context.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": "Run ONE read-only ClickHouse SELECT on the furniture tables and get the rows.",
            "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_chart",
            "description": "Draw a chart from the LAST run_sql result. x, y and color must be result column names.",
            "parameters": {
                "type": "object",
                "properties": {
                    "chart_type": {"type": "string", "enum": CHART_TYPES},
                    "x": {"type": "string", "description": "category or date column"},
                    "y": {"type": "string", "description": "numeric column"},
                    "title": {"type": "string"},
                    "color": {
                        "type": "string",
                        "description": "optional second category column (one line/bar group per value)",
                    },
                },
                "required": ["chart_type", "x", "y"],
            },
        },
    },
]
DISPATCH = {"search_knowledge": search_knowledge, "run_sql": run_sql, "create_chart": create_chart}
