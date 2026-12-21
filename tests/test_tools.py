"""Tests for agent/tools.py, using the real Northwind database (no model calls).

The expected values come from the spec and from manual checks of the database,
not from running the code. Cases cover five categories: typical, boundary,
empty/missing, invalid, and business rules.

Run with: pytest
"""

import json

import pytest

from agent.tools import describe_table, list_tables, run_select_query


def call(tool, *args) -> dict:
    """Run a tool and parse its JSON result."""
    return json.loads(tool(*args))


# ---------- list_tables ----------

def test_list_tables_includes_business_tables():
    tables = call(list_tables)["tables"]
    assert {"Orders", "Order Details", "Customers"} <= set(tables)


def test_list_tables_hides_internal_sqlite_table():
    assert "sqlite_sequence" not in call(list_tables)["tables"]


# ---------- describe_table ----------

def test_describe_orders():
    result = call(describe_table, "Orders")
    assert result["table"] == "Orders"
    assert result["row_count"] == 16282
    assert len(result["sample_rows"]) == 3


@pytest.mark.parametrize("name", ["order details", '"Order Details"', "[Order Details]"])
def test_describe_table_name_is_forgiving(name):
    # Case and quotes/brackets around the name are ignored.
    assert call(describe_table, name)["table"] == "Order Details"


@pytest.mark.parametrize("name", ["", "   ", None])
def test_describe_table_missing_name_is_error(name):
    assert "error" in call(describe_table, name)


def test_describe_unknown_table_lists_real_tables():
    result = call(describe_table, "NoSuchTable")
    assert "error" in result
    assert "Orders" in result["error"]  # helps the model fix its mistake


def test_describe_hides_binary_picture_column():
    result = call(describe_table, "Categories")
    assert all("Picture" not in row for row in result["sample_rows"])
    assert "Picture" in result["note"]


# ---------- run_select_query: typical ----------

def test_orders_per_shipper():
    result = call(run_select_query, """
        SELECT s.CompanyName, COUNT(*)
        FROM Orders o JOIN Shippers s ON o.ShipVia = s.ShipperID
        GROUP BY s.CompanyName
    """)
    assert dict(result["rows"]) == {
        "United Package": 5486,
        "Federal Shipping": 5461,
        "Speedy Express": 5335,
    }


def test_count_order_details_table_with_space_in_name():
    result = call(run_select_query, 'SELECT COUNT(*) FROM "Order Details"')
    assert result["rows"][0][0] == 609283


# ---------- run_select_query: boundary (the 50-row limit) ----------

def test_exactly_50_rows_is_not_truncated():
    result = call(run_select_query, "SELECT OrderID FROM Orders LIMIT 50")
    assert result["row_count"] == 50
    assert result["truncated"] is False


def test_51_rows_is_cut_to_50_and_marked_truncated():
    result = call(run_select_query, "SELECT OrderID FROM Orders LIMIT 51")
    assert result["row_count"] == 50
    assert result["truncated"] is True


def test_zero_rows_is_not_an_error():
    result = call(run_select_query, "SELECT OrderID FROM Orders LIMIT 0")
    assert result["rows"] == []
    assert "error" not in result


# ---------- run_select_query: empty and invalid ----------

@pytest.mark.parametrize("sql", ["", "   ", None])
def test_missing_sql_is_error(sql):
    assert "error" in call(run_select_query, sql)


@pytest.mark.parametrize("sql", [
    "DELETE FROM Orders",
    "update Orders set Freight = 0",
    "SELECT 1; DROP TABLE Orders",
    "WITH x AS (SELECT 1) DELETE FROM Orders",
])
def test_write_statements_are_blocked(sql):
    assert "error" in call(run_select_query, sql)


def test_unknown_column_returns_sql_error_without_crashing():
    result = call(run_select_query, "SELECT NoSuchColumn FROM Orders")
    assert result["error"].startswith("SQL error")


# ---------- run_select_query: business rules ----------

def test_single_trailing_semicolon_is_allowed():
    result = call(run_select_query, "SELECT COUNT(*) FROM Orders;")
    assert result["rows"][0][0] == 16282


def test_order_dates_span_the_documented_range():
    # The system prompt tells the model that dates run from 2012-07-10 to 2023-10-28.
    result = call(run_select_query, "SELECT MIN(OrderDate), MAX(OrderDate) FROM Orders")
    first, last = result["rows"][0]
    assert first.startswith("2012-07-10")
    assert last.startswith("2023-10-28")


def test_known_limitation_keyword_inside_text_is_blocked():
    # Known limitation: the keyword filter also blocks a harmless SELECT when a
    # forbidden word appears inside a string. We accept this on purpose:
    # blocking a valid query is safer than letting a write through.
    result = call(run_select_query,
                  "SELECT ProductName FROM Products WHERE ProductName LIKE '%update%'")
    assert "error" in result