"""Tests for the data-quality rules and the loader's type logic. No database needed."""

import load_excel_to_clickhouse as loader
import pandas as pd
import pytest

import dq_checks
import sample_data

TODAY = "2026-12-20"


@pytest.fixture
def sheets():
    return sample_data.make_sheets(rows=400)


def failed(results, text, severity=None):
    return [
        r for r in results if text in r["check"] and r["failed"] and (severity is None or r["severity"] == severity)
    ]


def test_clean_sample_data_has_no_errors(sheets):
    res = dq_checks.run_checks(sheets, today=TODAY)
    assert dq_checks.summarize(res)[0] == 0, [r for r in res if r["failed"] and r["severity"] == "error"]


@pytest.mark.parametrize(
    "mutate,check",
    [
        (lambda d: d["SalesData"].loc.__setitem__((0, "Quantity"), -3), "Quantity > 0"),
        (
            lambda d: d["SalesData"].loc.__setitem__((1, "OrderID"), d["SalesData"].loc[2, "OrderID"]),
            "primary key unique",
        ),
        (lambda d: d["SalesData"].loc.__setitem__((3, "Product"), "Sofaa"), "Product exists in Products"),
        (lambda d: d["SalesData"].loc.__setitem__((4, "Region"), "North "), "no leading/trailing spaces"),
        (lambda d: d["SalesData"].loc.__setitem__((5, "Profit"), 9999.0), "Profit = SalesAmount"),
        (lambda d: d["SalesData"].loc.__setitem__((6, "SalesAmount"), None), "no empty cells"),
        (lambda d: d["SalesData"].loc.__setitem__((7, "Team"), "Team Z"), "Team exists in Teams"),
        (lambda d: d["SalesData"].loc.__setitem__((8, "OrderDate"), pd.Timestamp("2030-01-01")), "OrderDate between"),
    ],
)
def test_corruption_is_detected_as_an_error(sheets, mutate, check):
    mutate(sheets)
    assert failed(dq_checks.run_checks(sheets, today=TODAY), check, "error")


def test_team_and_region_must_follow_the_master_sheets(sheets):
    d = sheets["SalesData"]
    d.loc[0, "Team"] = next(t for t in sample_data.TEAMS if t != d.loc[0, "Team"])
    d.loc[1, "Region"] = next(r for r in sample_data.REGIONS if r != d.loc[1, "Region"])
    res = dq_checks.run_checks(sheets, today=TODAY)
    assert failed(res, "Team agrees", "error") and failed(res, "Region agrees", "error")


def test_implausible_pricing_is_warned_about(sheets):
    d = sheets["SalesData"]
    d.loc[0, "CostPrice"] = d.loc[0, "CostPrice"] + 1  # a product with two different costs
    res = dq_checks.run_checks(sheets, today=TODAY)
    assert failed(res, "CostPrice is a single value per product", "warning")


def test_missing_sheet_stops_everything(sheets):
    del sheets["Teams"]
    res = dq_checks.run_checks(sheets, today=TODAY)
    assert failed(res, "sheet exists", "error")


def test_loader_picks_sensible_clickhouse_types(sheets):
    d = sheets["SalesData"]
    assert loader.ch_type(d.Quantity) == "Int32"
    assert loader.ch_type(d.SalesAmount) == "Float64"
    assert loader.ch_type(d.OrderDate) == "Date"
    assert loader.ch_type(d.Region) == "LowCardinality(String)"
    assert loader.ch_type(d.OrderID) == "String"


def test_loader_ddl_carries_the_check_constraints(sheets):
    d = sheets["SalesData"]
    types = {c: loader.ch_type(d[c]) for c in d.columns}
    ddl = loader.make_ddl("furniture", "SalesData__new", "SalesData", d, types)
    assert "CONSTRAINT profit_consistent CHECK" in ddl and "ENGINE = MergeTree ORDER BY (`OrderDate`, `OrderID`)" in ddl
    assert "CONSTRAINT" not in loader.make_ddl(
        "furniture", "Teams__new", "Teams", sheets["Teams"], {c: "String" for c in sheets["Teams"].columns}
    )
