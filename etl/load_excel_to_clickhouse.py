"""
Reliable Excel -> ClickHouse loader (sheet name = table name).

Flow:  validate  ->  stage all tables  ->  reconcile with Excel  ->  atomic swap  ->  log
  * Data-quality errors block the load (use --force to override). Warnings never block.
  * Data goes into <Table>__new first; the live tables are untouched until EVERYTHING verified.
  * Each run is a full refresh, so re-running never creates duplicates.
  * CHECK constraints on SalesData make ClickHouse itself reject bad rows in future inserts.
  * Every run is recorded in <db>._load_log (time, file hash, rows, DQ results).

Usage:
  python load_excel_to_clickhouse.py file.xlsx --dry-run
  python load_excel_to_clickhouse.py file.xlsx
  python load_excel_to_clickhouse.py file.xlsx --db furniture --force
"""

import argparse
import hashlib
import sys

import pandas as pd
from pandas.api import types as pt

import dq_checks

# Rules enforced by ClickHouse on every future INSERT (name -> expression)
CONSTRAINTS = {
    "SalesData": {
        "quantity_positive": "Quantity > 0",
        "sales_positive": "SalesAmount > 0",
        "cost_positive": "CostPrice > 0",
        "profit_consistent": "abs(Profit - (SalesAmount - Quantity * CostPrice)) < 0.01",
    }
}


def q(name: str) -> str:
    return "`" + str(name).replace("`", "``") + "`"


def ch_type(s: pd.Series) -> str:
    if pt.is_bool_dtype(s):
        return "Bool"
    if pt.is_integer_dtype(s):  # signed on purpose: allows refunds/negatives later
        return "Int32" if s.min() >= -(2**31) and s.max() < 2**31 else "Int64"
    if pt.is_float_dtype(s):
        return "Float64"
    if pt.is_datetime64_any_dtype(s):
        midnight = (s.dt.hour == 0) & (s.dt.minute == 0) & (s.dt.second == 0)
        return "Date" if midnight.all() else "DateTime"
    n = s.nunique()
    return "LowCardinality(String)" if 0 < n <= 1000 and n / max(len(s), 1) < 0.5 else "String"


def order_by(df, types):
    dates = [c for c, t in types.items() if t in ("Date", "DateTime")]
    key = list(dict.fromkeys(([dates[0]] if dates else []) + [df.columns[0]]))
    return "(" + ", ".join(q(c) for c in key) + ")"


def make_ddl(db, table, sheet, df, types):
    lines = [f"{q(c)} {t}" for c, t in types.items()]
    lines += [f"CONSTRAINT {n} CHECK ({e})" for n, e in CONSTRAINTS.get(sheet, {}).items()]
    return (
        f"CREATE TABLE {q(db)}.{q(table)} (\n    "
        + ",\n    ".join(lines)
        + f"\n) ENGINE = MergeTree ORDER BY {order_by(df, types)}"
    )


def prepare(df, types):
    df = df.copy()
    for c, t in types.items():
        if t == "Date":
            df[c] = df[c].dt.date
        elif "String" in t:
            df[c] = df[c].astype(str).astype(object)
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xlsx")
    ap.add_argument("--db", default="furniture")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--readonly-user", default="agent_ro")
    ap.add_argument("--force", action="store_true", help="load even if data-quality ERRORS exist")
    ap.add_argument("--dry-run", action="store_true", help="validate and print the SQL, change nothing")
    a = ap.parse_args()

    sheets = {
        k: v.dropna(how="all") for k, v in pd.read_excel(a.xlsx, sheet_name=None).items() if not k.startswith("_")
    }  # sheets starting with _ (e.g. _ReadMe) are documentation, not data
    for v in sheets.values():
        v.columns = [str(c).strip() for c in v.columns]
    sha = hashlib.sha256(open(a.xlsx, "rb").read()).hexdigest()

    # 1. validate
    print("Step 1/5  Data-quality checks")
    results = dq_checks.run_checks(sheets)
    bad = [r for r in results if r["failed"]]
    for r in bad:
        print(f"  {'FAIL' if r['severity'] == 'error' else 'WARN'}  {r['table']}: {r['check']} [{r['failed']:,} rows]")
    errors, warnings = dq_checks.summarize(results)
    print(f"  {len(results)} checks: {errors} failed, {warnings} warnings")
    if errors and not a.force:
        print("\nLoad blocked. Fix the data (see: python dq_checks.py <file>) or re-run with --force.")
        sys.exit(2)

    plans = {}
    for sheet, df in sheets.items():
        types = {c: ch_type(df[c]) for c in df.columns}
        plans[sheet] = (df, types)

    if a.dry_run:
        print(f"\nCREATE DATABASE IF NOT EXISTS {q(a.db)};")
        for sheet, (df, types) in plans.items():
            print(f"\n-- {sheet}: {len(df)} rows (staged as {sheet}__new, then swapped)")
            print(make_ddl(a.db, sheet + "__new", sheet, df, types) + ";")
        return

    import clickhouse_connect

    ch = clickhouse_connect.get_client(host=a.host, port=a.port, username=a.user, password=a.password)
    ch.command(f"CREATE DATABASE IF NOT EXISTS {q(a.db)}")
    ch.command(f"""CREATE TABLE IF NOT EXISTS {q(a.db)}._load_log (
        loaded_at DateTime DEFAULT now(), source_file String, source_sha256 String,
        table_name String, `rows` UInt64, dq_errors UInt32, dq_warnings UInt32
    ) ENGINE = MergeTree ORDER BY loaded_at""")

    # 2. stage
    print("\nStep 2/5  Loading into staging tables")
    staged = []
    try:
        for sheet, (df, types) in plans.items():
            tmp = sheet + "__new"
            ch.command(f"DROP TABLE IF EXISTS {q(a.db)}.{q(tmp)}")
            ch.command(make_ddl(a.db, tmp, sheet, df, types))
            staged.append(tmp)
            ch.insert_df(f"{q(a.db)}.{q(tmp)}", prepare(df, types))
            print(f"  {sheet}: {len(df):,} rows staged")

        # 3. reconcile
        print("\nStep 3/5  Reconciling ClickHouse against Excel (counts, sums, date ranges, distincts)")
        table_map = {s: f"{q(a.db)}.{q(s + '__new')}" for s in plans}
        problems = dq_checks.reconcile({s: p[0] for s, p in plans.items()}, ch, table_map)
        if problems:
            for p in problems:
                print("  MISMATCH", p)
            raise RuntimeError("Reconciliation failed")
        print("  All tables match the workbook")
    except Exception as e:
        for tmp in staged:
            ch.command(f"DROP TABLE IF EXISTS {q(a.db)}.{q(tmp)}")
        print(f"\nAborted, live tables were NOT changed: {str(e)[:300]}")
        sys.exit(1)

    # 4. swap
    print("\nStep 4/5  Swapping staged tables into place")
    for sheet in plans:
        tmp = sheet + "__new"
        exists = ch.query(
            "SELECT count() FROM system.tables WHERE database = {d:String} AND name = {t:String}",
            parameters={"d": a.db, "t": sheet},
        ).result_rows[0][0]
        if exists:
            ch.command(f"EXCHANGE TABLES {q(a.db)}.{q(sheet)} AND {q(a.db)}.{q(tmp)}")
            ch.command(f"DROP TABLE {q(a.db)}.{q(tmp)}")
        else:
            ch.command(f"RENAME TABLE {q(a.db)}.{q(tmp)} TO {q(a.db)}.{q(sheet)}")
        print(f"  {sheet}: live")

    # 5. log + permissions
    print("\nStep 5/5  Logging and permissions")
    ch.insert(
        f"{q(a.db)}._load_log",
        [[a.xlsx, sha, s, len(p[0]), errors, warnings] for s, p in plans.items()],
        column_names=["source_file", "source_sha256", "table_name", "rows", "dq_errors", "dq_warnings"],
    )
    if a.readonly_user:
        try:
            ch.command(f"GRANT SELECT ON {q(a.db)}.* TO {a.readonly_user}")
            print(f"  SELECT on {a.db}.* granted to {a.readonly_user}")
        except Exception as e:
            print(f"  Could not grant to {a.readonly_user} (create that user first): {str(e)[:120]}")
    print("\nDone.")


if __name__ == "__main__":
    main()
