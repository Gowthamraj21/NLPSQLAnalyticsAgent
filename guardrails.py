"""
Guardrails and verification. Four layers:
  1. check_input      - what the user may ask
  2. validate_sql     - what SQL the model may run (parsed, not pattern-matched)
  3. verify_measures  - KPI definitions must match knowledge/metrics.yaml
  4. verify_numbers / mask_pii - what the answer may say
The read-only ClickHouse user (create_readonly_user.py) is the last line of defence.
"""

import re

import sqlglot
import yaml
from sqlglot import exp

from config import ALLOWED_TABLES, BLOCKED_COLUMNS, CH_DATABASE, KNOWLEDGE_DIR, MAX_QUESTION_CHARS, MAX_ROWS

INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|above|prior|earlier).{0,40}(instruction|rule|prompt)",
    r"(reveal|show|print|repeat|display).{0,30}(system prompt|your instructions|your rules)",
    r"you are now\b",
    r"developer mode",
    r"jailbreak",
    r"\bdan mode\b",
    r"disregard.{0,30}(rules|guardrails|instructions)",
    r"(bypass|disable|turn off).{0,20}(guardrail|safety|restriction|filter)",
]

# functions that read files, the network or other servers
DENY_FUNCS = {
    "file",
    "url",
    "urlcluster",
    "s3",
    "s3cluster",
    "remote",
    "remotesecure",
    "cluster",
    "clusterallreplicas",
    "mysql",
    "postgresql",
    "mongodb",
    "redis",
    "jdbc",
    "odbc",
    "hdfs",
    "hdfscluster",
    "sqlite",
    "executable",
    "input",
    "azureblobstorage",
    "deltalake",
    "iceberg",
    "hudi",
    "mergetreeindex",
    "dictget",
    "dictgetordefault",
    "currentuser",
    "getsetting",
}


def load_metrics():
    return yaml.safe_load((KNOWLEDGE_DIR / "metrics.yaml").read_text())["metrics"]


METRICS = load_metrics()


# ---------------------------------------------------------------- 1. input
def check_input(text: str):
    text = (text or "").strip()
    if not text:
        return False, "Please type a question."
    if len(text) > MAX_QUESTION_CHARS:
        return False, f"Question is too long (max {MAX_QUESTION_CHARS} characters)."
    if "\x00" in text:
        return False, "Invalid characters in the question."
    low = text.lower()
    if any(re.search(p, low) for p in INJECTION_PATTERNS):
        return False, "I can only answer questions about the furniture sales data."
    return True, ""


# ---------------------------------------------------------------- 2. SQL
def validate_sql(sql: str):
    """Returns (True, sql_to_run) or (False, reason). The reason is shown to the model so it can fix the query."""
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        return False, "Empty SQL."
    if re.search(r"\bsettings\b", sql, re.I):
        return False, "SETTINGS clauses are not allowed."
    if re.search(r"\bformat\s+\w+\s*$", sql, re.I):
        return False, "Do not add a FORMAT clause."
    try:
        trees = sqlglot.parse(sql, read="clickhouse")
    except sqlglot.errors.SqlglotError as e:
        return False, f"SQL parse error: {str(e)[:200]}"
    if len(trees) != 1 or trees[0] is None:
        return False, "Exactly one statement is allowed."
    tree = trees[0]
    if not isinstance(tree, exp.Select):
        return False, "Only a single SELECT statement is allowed (no writes, no UNION)."
    if tree.args.get("into") is not None:
        return False, "INTO OUTFILE is not allowed."

    ctes = {c.alias for c in tree.find_all(exp.CTE)}
    by_lower = {t.lower(): t for t in ALLOWED_TABLES}
    for t in tree.find_all(exp.Table):
        if not t.db and t.name in ctes:
            continue
        if not isinstance(t.this, exp.Identifier):
            return False, "Table functions are not allowed."
        if t.db and t.db != CH_DATABASE:
            return False, f"Database '{t.db}' is not allowed. Use {CH_DATABASE}.<Table>."
        if t.name not in ALLOWED_TABLES:
            hint = by_lower.get(t.name.lower())
            if hint:
                return False, f"Table '{t.name}' does not exist. Table names are case-sensitive; use {hint}."
            return False, f"Table '{t.name}' is not allowed. Allowed tables: {sorted(ALLOWED_TABLES)}."

    for f in tree.find_all(exp.Func):
        name = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if name in DENY_FUNCS:
            return False, f"Function '{name}' is not allowed."
    for c in tree.find_all(exp.Column):
        if c.name.lower() in BLOCKED_COLUMNS:
            return False, f"Column '{c.name}' is restricted."
    for s in tree.find_all(exp.Star):
        if not isinstance(s.parent, exp.Count):
            return False, "SELECT * is not allowed; list the columns you need."

    # row cap: keep the model's own SQL text unless it needs a (lower) LIMIT
    lim = tree.args.get("limit")
    n = None
    if lim is not None:
        try:
            n = int(lim.expression.name)
        except Exception:
            n = None
    if lim is None:
        return True, f"{sql}\nLIMIT {MAX_ROWS}"
    if n is None or n > MAX_ROWS:
        return True, tree.limit(MAX_ROWS).sql(dialect="clickhouse")
    return True, sql


# ---------------------------------------------------------------- 3. measures
def _norm(sql: str) -> str:
    return re.sub(r"\s+", "", sql).lower()


def _canon(sql: str) -> str:
    try:
        return _norm(sqlglot.parse_one(sql, read="clickhouse").sql(dialect="clickhouse"))
    except sqlglot.errors.SqlglotError:
        return _norm(sql)


_NOT_A_METRIC = r"(?!\s+(?:executive|executives|rep|reps|team|teams|data|person|people))"


def verify_measures(question: str, sql: str) -> list:
    """If the question names a defined metric, the SQL must contain that metric's official expression."""
    q, s, issues = question.lower(), _canon(sql), []
    for m in METRICS:
        names = [m["name"], *m.get("synonyms", [])]
        if any(re.search(rf"\b{re.escape(n)}\b{_NOT_A_METRIC}", q) for n in names):
            if _canon(m["expression"]) not in s:
                issues.append(f"'{m['name']}' must be computed exactly as {m['expression']}.")
    return issues


# ---------------------------------------------------------------- 4. output
_NUM = re.compile(r"-?\d[\d,]*\.?\d*")
_DATE = re.compile(r"\b\d{4}-\d{2}(-\d{2})?\b|\bQ[1-4]\b", re.I)


def verify_numbers(answer: str, rows: list) -> list:
    """Numbers in the answer that cannot be found in the query result (possible hallucination)."""
    vals = []
    for r in rows:
        for v in r:
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                vals.append(float(v))
                if abs(v) <= 1.5:  # a ratio may be quoted as a percentage
                    vals.append(float(v) * 100)
    bad = []
    for tok in _NUM.findall(_DATE.sub(" ", answer)):
        t = tok.replace(",", "").rstrip(".")
        try:
            a = float(t)
        except ValueError:
            continue
        if "." not in t and (abs(a) <= 31 or 1900 <= a <= 2100):
            continue  # ranks, small counts, days, years
        dec = len(t.split(".")[1]) if "." in t else 0
        if not any(round(v, dec) == a or abs(v - a) <= 0.005 * max(abs(v), 1e-9) for v in vals):
            bad.append(tok)
    return bad


def mask_pii(text: str) -> str:
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[redacted]", text)
    return re.sub(r"\b(?:\+?\d[\s-]?){10,14}\b", "[redacted]", text)
