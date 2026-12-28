"""
Synthetic workbook with the SAME structure as the real one and consistent with every data-quality rule.
Used by CI (so the real, private data never has to be in the repo) and by the ETL tests.

    python etl/sample_data.py sample.xlsx [rows]
"""

import sys

import numpy as np
import pandas as pd

PRODUCTS = [  # name, category, list price, unit cost
    ("Sofa", "Living Room", 1200, 744.00),
    ("Dining Table", "Dining Room", 1500, 870.00),
    ("Office Chair", "Office Furniture", 400, 260.00),
    ("Bed Frame", "Bedroom", 900, 540.00),
    ("Mattress", "Bedroom", 700, 385.00),
    ("Wardrobe", "Bedroom", 1400, 882.00),
    ("Bookshelf", "Storage", 350, 199.50),
    ("TV Unit", "Living Room", 450, 270.00),
    ("Coffee Table", "Living Room", 300, 156.00),
    ("Study Desk", "Office Furniture", 500, 305.00),
]
SEGMENTS = [("Retail", 0.00), ("Online", 0.05), ("Corporate", 0.08), ("Wholesale", 0.15)]
TEAMS = ["Team A", "Team B", "Team C", "Team D"]
REGIONS = ["East", "North", "South", "West"]


def make_sheets(rows: int = 3000, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    products = pd.DataFrame(
        [(f"PROD{i + 1:02d}", n, c, lp, uc) for i, (n, c, lp, uc) in enumerate(PRODUCTS)],
        columns=["ProductID", "ProductName", "Category", "ListPrice", "UnitCost"],
    )
    segments = pd.DataFrame(
        [(f"SEG{i + 1:02d}", n, d) for i, (n, d) in enumerate(SEGMENTS)],
        columns=["SegmentID", "SegmentName", "DiscountPct"],
    )
    teams = pd.DataFrame([(f"TEAM{i + 1:02d}", t) for i, t in enumerate(TEAMS)], columns=["TeamID", "TeamName"])
    execs = pd.DataFrame(
        [(f"EXEC{i + 1:03d}", f"Sales Executive {i + 1}", TEAMS[i % 4]) for i in range(50)],
        columns=["SalesExecutiveID", "SalesExecutiveName", "Team"],
    )
    customers = pd.DataFrame(
        [(f"CUST{i + 1:04d}", f"Customer {i + 1}", REGIONS[rng.integers(4)]) for i in range(500)],
        columns=["CustomerID", "CustomerName", "Region"],
    )

    days = pd.date_range("2025-01-01", "2026-12-31", freq="D")
    cust = customers.iloc[rng.integers(0, len(customers), rows)].reset_index(drop=True)
    ex = execs.iloc[rng.integers(0, len(execs), rows)].reset_index(drop=True)
    pr = products.iloc[rng.integers(0, len(products), rows)].reset_index(drop=True)
    seg = segments.iloc[rng.integers(0, len(segments), rows)].reset_index(drop=True)
    qty = rng.integers(1, 11, rows)
    unit = (pr.ListPrice * (1 - seg.DiscountPct)).round(2)
    sales = (qty * unit).round(2)
    total_cost = (qty * pr.UnitCost).round(2)
    sales_data = pd.DataFrame(
        {
            "OrderID": [f"ORD{i + 1:05d}" for i in range(rows)],
            "OrderDate": days[rng.integers(0, len(days), rows)],
            "CustomerName": cust.CustomerName,
            "Product": pr.ProductName,
            "Category": pr.Category,
            "Quantity": qty,
            "SalesAmount": sales,
            "CostPrice": pr.UnitCost,
            "Profit": (sales - total_cost).round(2),
            "Region": cust.Region,
            "Segment": seg.SegmentName,
            "Team": ex.Team,
            "SalesExecutive": ex.SalesExecutiveName,
            "UnitPrice": unit,
            "TotalCost": total_cost,
        }
    )
    return {
        "SalesData": sales_data,
        "Customers": customers,
        "Products": products,
        "Segments": segments,
        "Teams": teams,
        "SalesExecutives": execs,
    }


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "sample.xlsx"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 3000
    with pd.ExcelWriter(out) as w:
        for name, df in make_sheets(n).items():
            df.to_excel(w, sheet_name=name, index=False)
    print(f"wrote {out} ({n} sales rows)")
