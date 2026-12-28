"""
Data-quality checks for the furniture workbook.

  python dq_checks.py Furniture_Sales_Data_10K_2025_2026_Corrected.xlsx

Severity:
  error   -> the load is blocked (the data is wrong or unusable)
  warning -> the data loads, but the finding is reported
Sheets whose name starts with "_" (e.g. _ReadMe) are documentation and are ignored.
"""

import datetime as dt
import json
import math
import sys

import pandas as pd
from pandas.api import types as pt

# ---------------------------------------------------------------- configuration
EXPECTED = {
    "SalesData": [
        "OrderID",
        "OrderDate",
        "CustomerName",
        "Product",
        "Category",
        "Quantity",
        "SalesAmount",
        "CostPrice",
        "Profit",
        "Region",
        "Segment",
        "Team",
        "SalesExecutive",
    ],
    "Customers": ["CustomerID", "CustomerName", "Region"],
    "Products": ["ProductID", "ProductName", "Category"],
    "Segments": ["SegmentID", "SegmentName"],
    "Teams": ["TeamID", "TeamName"],
    "SalesExecutives": ["SalesExecutiveID", "SalesExecutiveName", "Team"],
}
PRIMARY_KEYS = {
    "SalesData": ["OrderID"],
    "Customers": ["CustomerID"],
    "Products": ["ProductID"],
    "Segments": ["SegmentID"],
    "Teams": ["TeamID"],
    "SalesExecutives": ["SalesExecutiveID"],
}
# Natural keys that SalesData uses to point at the lookup sheets
UNIQUE_NAMES = {
    "Customers": "CustomerName",
    "Products": "ProductName",
    "Segments": "SegmentName",
    "Teams": "TeamName",
    "SalesExecutives": "SalesExecutiveName",
}
DATE_MIN, DATE_MAX = "2025-01-01", "2026-12-31"
PROFIT_TOLERANCE = 0.01


def _is_text(s: pd.Series) -> bool:
    return pt.is_string_dtype(s) or pt.is_object_dtype(s)


# ---------------------------------------------------------------- source checks
def run_checks(sheets: dict, today=None) -> list:
    today = pd.Timestamp(today or dt.date.today())
    results = []

    def add(name, table, severity, failed, total, note="", sample=None):
        results.append(
            dict(
                check=name,
                table=table,
                severity=severity,
                failed=int(failed),
                total=int(total),
                note=note,
                sample=sample or [],
            )
        )

    def rule(name, table, severity, bad: pd.Series, note=""):
        df = sheets[table]
        sample = df.loc[bad].head(3).astype(str).to_dict("records")
        add(name, table, severity, bad.sum(), len(df), note, sample)

    # 1. structure: sheets and columns must exist, otherwise nothing else can run
    for table, cols in EXPECTED.items():
        if table not in sheets:
            add("sheet exists", table, "error", 1, 1, "Sheet is missing from the workbook.")
        else:
            missing = [c for c in cols if c not in sheets[table].columns]
            add(
                "required columns present",
                table,
                "error",
                len(missing),
                len(cols),
                f"Missing: {missing}" if missing else "",
            )
    if any(r["severity"] == "error" and r["failed"] for r in results):
        return results

    # 2. generic checks on every table
    for table, df in sheets.items():
        if table not in EXPECTED:
            continue
        rule("no empty cells", table, "error", df.isna().any(axis=1))
        padded = pd.Series(False, index=df.index)
        for c in [c for c in df.columns if _is_text(df[c])]:
            s = df[c].astype(str)
            padded |= s != s.str.strip()
        rule("no leading/trailing spaces", table, "error", padded)
        rule("no fully duplicated rows", table, "error", df.duplicated(keep=False))
        rule(
            f"primary key unique ({', '.join(PRIMARY_KEYS[table])})",
            table,
            "error",
            df.duplicated(PRIMARY_KEYS[table], keep=False),
        )
        if table in UNIQUE_NAMES:
            rule(
                f"{UNIQUE_NAMES[table]} unique (it is used as a join key)",
                table,
                "error",
                df.duplicated(UNIQUE_NAMES[table], keep=False),
            )

    d = sheets["SalesData"]
    dim = {t: sheets[t] for t in UNIQUE_NAMES}

    # 3. SalesData value rules
    rule("OrderID matches ORD#####", "SalesData", "error", ~d.OrderID.astype(str).str.match(r"^ORD\d{5}$"))
    rule("Quantity > 0", "SalesData", "error", d.Quantity <= 0)
    rule("SalesAmount > 0", "SalesData", "error", d.SalesAmount <= 0)
    rule("CostPrice > 0", "SalesData", "error", d.CostPrice <= 0)
    rule(
        "Profit = SalesAmount - Quantity x CostPrice",
        "SalesData",
        "error",
        (d.Profit - (d.SalesAmount - d.Quantity * d.CostPrice)).abs() > PROFIT_TOLERANCE,
        "CostPrice is per unit, so total cost = Quantity x CostPrice.",
    )

    # pricing/cost sanity: catches data that is internally consistent but economically implausible
    rule(
        "CostPrice is a single value per product",
        "SalesData",
        "warning",
        d.groupby("Product").CostPrice.transform("nunique") > 1,
        "A product should have one unit cost. Many different costs per product means CostPrice "
        "is being derived from the sale price instead of coming from a cost list.",
    )
    margin = d.Profit / d.SalesAmount
    add(
        "Profit margin varies between rows",
        "SalesData",
        "warning",
        len(d) if margin.std() < 1e-6 else 0,
        len(d),
        "Every row has the same margin, which is not realistic sales data.",
    )
    unit = (d.SalesAmount / d.Quantity).round(2)
    rule(
        "Selling price is one value per Product + Segment",
        "SalesData",
        "warning",
        unit.groupby([d.Product, d.Segment]).transform("nunique") > 1,
        "The same product sold to the same segment at many different prices.",
    )
    rule("Profit > 0 (no loss-making rows)", "SalesData", "warning", d.Profit <= 0)
    if {"UnitPrice", "TotalCost"} <= set(d.columns):
        rule(
            "SalesAmount = Quantity x UnitPrice",
            "SalesData",
            "error",
            (d.SalesAmount - d.Quantity * d.UnitPrice).abs() > PROFIT_TOLERANCE,
        )
        rule(
            "TotalCost = Quantity x CostPrice",
            "SalesData",
            "error",
            (d.TotalCost - d.Quantity * d.CostPrice).abs() > PROFIT_TOLERANCE,
        )

    rule(f"OrderDate between {DATE_MIN} and {DATE_MAX}", "SalesData", "error", ~d.OrderDate.between(DATE_MIN, DATE_MAX))
    rule(
        "OrderDate is not in the future",
        "SalesData",
        "warning",
        d.OrderDate > today,
        f"Rows dated after {today.date()}. Either forecast/placeholder rows or wrong dates.",
    )

    # 4. referential integrity: every label in SalesData must exist in its lookup sheet
    for col, table in [
        ("CustomerName", "Customers"),
        ("Product", "Products"),
        ("Segment", "Segments"),
        ("Team", "Teams"),
        ("SalesExecutive", "SalesExecutives"),
    ]:
        rule(
            f"{col} exists in {table}.{UNIQUE_NAMES[table]}",
            "SalesData",
            "error",
            ~d[col].isin(dim[table][UNIQUE_NAMES[table]]),
        )

    # 5. cross-sheet consistency (all errors: one fact must have one value)
    def lookup(table, key, value):
        return dim[table].drop_duplicates(key).set_index(key)[value]

    rule(
        "Category agrees with Products sheet",
        "SalesData",
        "error",
        d.Product.map(lookup("Products", "ProductName", "Category")) != d.Category,
    )
    rule(
        "Team agrees with the executive's team (SalesExecutives sheet)",
        "SalesData",
        "error",
        d.SalesExecutive.map(lookup("SalesExecutives", "SalesExecutiveName", "Team")) != d.Team,
        "Rule: a sale's Team is its executive's team. Otherwise 'revenue by team' depends on which column is used.",
    )
    rule(
        "Region agrees with the customer's region (Customers sheet)",
        "SalesData",
        "error",
        d.CustomerName.map(lookup("Customers", "CustomerName", "Region")) != d.Region,
        "Rule: a sale's Region is its customer's region.",
    )
    return results


def summarize(results):
    errors = sum(1 for r in results if r["severity"] == "error" and r["failed"])
    warnings = sum(1 for r in results if r["severity"] == "warning" and r["failed"])
    return errors, warnings


def print_report(results):
    for r in results:
        status = "PASS" if not r["failed"] else ("FAIL" if r["severity"] == "error" else "WARN")
        line = f"  {status}  {r['table']:<16} {r['check']}"
        if r["failed"]:
            line += f"   [{r['failed']:,} of {r['total']:,} rows]"
        print(line)
        if r["failed"] and r["note"]:
            print(f"        -> {r['note']}")
    errors, warnings = summarize(results)
    print(f"\n  {len(results)} checks: {errors} failed, {warnings} warnings, {len(results) - errors - warnings} passed")


# ---------------------------------------------------------------- load reconciliation
def reconcile(sheets: dict, ch, table_map: dict) -> list:
    """Compare Excel against ClickHouse: row counts, column sums, date ranges, distinct counts."""
    problems = []
    for name, df in sheets.items():
        parts, expect, labels = ["count()"], [len(df)], ["row count"]
        for c in df.columns:
            s, qc = df[c], "`" + c.replace("`", "``") + "`"
            if pt.is_bool_dtype(s):
                continue
            if pt.is_numeric_dtype(s):
                parts.append(f"sum({qc})")
                labels.append(f"sum({c})")
                expect.append(int(s.sum()) if pt.is_integer_dtype(s) else float(s.sum()))
            elif pt.is_datetime64_any_dtype(s):
                parts += [f"min({qc})", f"max({qc})"]
                expect += [s.min(), s.max()]
                labels += [f"min({c})", f"max({c})"]
                if (s.dt.hour == 0).all() and (s.dt.minute == 0).all() and (s.dt.second == 0).all():
                    # checksum of all dates (days since 1970): catches one date moved inside the range
                    parts.append(f"sum(toInt64({qc}))")
                    expect.append(int(((s - pd.Timestamp(0)) // pd.Timedelta(days=1)).sum()))
                    labels.append(f"sum of days({c})")
            else:
                parts.append(f"uniqExact({qc})")
                expect.append(int(s.nunique()))
                labels.append(f"distinct({c})")
        got = ch.query(f"SELECT {', '.join(parts)} FROM {table_map[name]}").result_rows[0]
        for label, g, e in zip(labels, got, expect, strict=True):
            if isinstance(e, pd.Timestamp):
                same = pd.Timestamp(g) == e
            elif isinstance(e, int) and not isinstance(e, bool):
                same = int(g) == e  # counts and integer sums must match exactly
            else:  # float sums: only summation-order noise allowed
                same = math.isclose(float(g), float(e), rel_tol=1e-11, abs_tol=1e-6)
            if not same:
                problems.append(f"{name}: {label} excel={e} clickhouse={g}")
    return problems


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    path = sys.argv[1]
    sheets = {
        k: v.dropna(how="all") for k, v in pd.read_excel(path, sheet_name=None).items() if not k.startswith("_")
    }  # sheets starting with _ (e.g. _ReadMe) are documentation
    for v in sheets.values():
        v.columns = [str(c).strip() for c in v.columns]
    res = run_checks(sheets)
    print_report(res)
    with open("dq_report.json", "w") as f:
        json.dump(res, f, indent=2, default=str)
    print("\n  Full report with sample rows: dq_report.json")
    sys.exit(1 if summarize(res)[0] else 0)
