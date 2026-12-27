"""Tests for agent/tools.py, using the real Northwind database (no model calls).

The expected values come from the spec and from manual checks of the database,
not from running the code. Cases cover five categories: typical, boundary,
empty/missing, invalid, and business rules.

Run with: pytest
"""

import json
import sqlite3
from contextlib import closing

import pytest

import agent.tools as tools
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


def tables_with_columns() -> dict:
    """Return list_tables' {"table": [column lines]} dict, after checking it is a dict."""
    tables = call(list_tables)["tables"]
    assert isinstance(tables, dict)  # checked first, so an old list fails with AssertionError
    return tables


def test_list_tables_shippers_columns():
    assert tables_with_columns()["Shippers"] == [
        "ShipperID INTEGER PK", "CompanyName TEXT", "Phone TEXT",
    ]


def test_list_tables_orders_columns():
    orders = tables_with_columns()["Orders"]
    assert len(orders) == 14
    assert "ShipVia INTEGER FK->Shippers.ShipperID" in orders
    assert "OrderDate DATETIME" in orders


def test_list_tables_order_details_composite_key():
    # Boundary: two-column primary key, and both key columns are also foreign keys.
    assert tables_with_columns()["Order Details"] == [
        "OrderID INTEGER PK FK->Orders.OrderID",
        "ProductID INTEGER PK FK->Products.ProductID",
        "UnitPrice NUMERIC",
        "Quantity INTEGER",
        "Discount REAL",
    ]


def test_list_tables_empty_table_still_has_columns():
    # CustomerDemographics has no rows, but its columns are still listed.
    assert tables_with_columns()["CustomerDemographics"] == [
        "CustomerTypeID TEXT PK", "CustomerDesc TEXT",
    ]


def test_list_tables_thirteen_tables_all_with_columns():
    tables = tables_with_columns()
    assert len(tables) == 13
    assert all(isinstance(cols, list) and cols for cols in tables.values())


def test_list_tables_missing_db_is_error(monkeypatch, tmp_path):
    monkeypatch.setattr(tools, "DB_PATH", tmp_path / "missing.db")
    assert "Could not list tables" in call(list_tables)["error"]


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
    # The error must say which parameter is missing, so the model can fix the call.
    assert "'table'" in call(describe_table, name)["error"]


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
    # The error must say which parameter is missing, so the model can fix the call.
    assert "'sql'" in call(run_select_query, sql)["error"]


@pytest.mark.parametrize("sql, reason", [
    ("DELETE FROM Orders", "Only SELECT queries are allowed"),
    ("update Orders set Freight = 0", "Only SELECT queries are allowed"),
    ("SELECT 1; DROP TABLE Orders", "Only one SQL statement is allowed"),
    ("WITH x AS (SELECT 1) DELETE FROM Orders", "Keyword 'DELETE' is not allowed"),
])
def test_write_statements_are_blocked_in_code(sql, reason):
    # Spec, section 5: layer 1 of 2. The code must reject the statement itself,
    # before it reaches the database. "SQL error" would mean the database stopped it.
    error = call(run_select_query, sql)["error"]
    assert not error.startswith("SQL error")
    assert reason in error


def test_database_connection_is_read_only():
    # Spec, section 5: layer 2 of 2. Even without the code checks,
    # the connection itself must refuse to write.
    with closing(tools._connect()) as conn:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM Orders")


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


def test_long_query_is_stopped_with_a_clear_message(monkeypatch):
    # A query longer than QUERY_TIMEOUT_SEC is stopped. With the limit set to 0,
    # any query over the large "Order Details" table (609,283 rows) is stopped at once.
    monkeypatch.setattr(tools, "QUERY_TIMEOUT_SEC", 0)
    result = call(run_select_query, 'SELECT SUM(Quantity) FROM "Order Details"')
    assert result["error"].startswith("Query took longer than")


# ---------- run_select_query: comments, text and REPLACE (decided by us) ----------

ORDER_COUNT = 16282  # rows in Orders (manual DB check, same as test_describe_orders)
REPLACE_WRITE = "INTO Shippers (ShipperID, CompanyName) SELECT 9, 'x'"  # a write after REPLACE


@pytest.mark.parametrize("sql", [
    f"WITH x AS (SELECT 1) REPLACE {REPLACE_WRITE}",
    f"WITH x AS (SELECT 1) REPLACE\n{REPLACE_WRITE}".lower(),
], ids=["upper case", "lower case with line break"])
def test_replace_statement_is_blocked_in_code(sql):
    # REPLACE is a write. The code must stop it, not the read-only database ("SQL error").
    error = call(run_select_query, sql).get("error", "")
    assert not error.startswith("SQL error")
    assert "REPLACE" in error
    assert "is not allowed" in error


def test_replace_function_is_allowed():
    # The text function REPLACE() is not the REPLACE statement.
    result = call(run_select_query, "SELECT REPLACE('a-b', '-', '+')")
    assert result.get("rows") == [["a+b"]]


@pytest.mark.parametrize("sql", [
    "-- count orders\nSELECT COUNT(*) FROM Orders",
    "/* count orders */ SELECT COUNT(*) FROM Orders",
], ids=["-- before", "/* */ before"])
def test_comment_before_query_is_allowed(sql):
    assert call(run_select_query, sql).get("rows") == [[ORDER_COUNT]]


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM Orders -- a; b",
    "SELECT COUNT(*) FROM Orders /* a; b */",
    "SELECT COUNT(*) FROM Orders -- delete old rows",
    "SELECT COUNT(*) FROM Orders; -- done",
], ids=["-- with semicolon", "/* */ with semicolon", "-- with keyword", "after semicolon"])
def test_comment_after_query_is_allowed(sql):
    assert call(run_select_query, sql).get("rows") == [[ORDER_COUNT]]


@pytest.mark.parametrize("sql, value", [
    ("SELECT 'a;b'", "a;b"),
    ("SELECT 'update'", "update"),
], ids=["semicolon in text", "keyword in text"])
def test_text_is_not_a_command(sql, value):
    assert call(run_select_query, sql).get("rows") == [[value]]


def test_keyword_in_quoted_column_name_is_not_a_command():
    result = call(run_select_query, 'SELECT COUNT(*) AS "Last update" FROM Orders')
    assert result.get("rows") == [[ORDER_COUNT]]
    assert result.get("columns") == ["Last update"]


@pytest.mark.parametrize("sql", [
    "SELECT 1; DROP TABLE Orders",
    "SELECT '--'; DROP TABLE Orders",
    "SELECT 'it''s'; DROP TABLE Orders",
    "SELECT 1 /* x */; DROP TABLE Orders",
    "SELECT '/*'; DELETE FROM Orders; SELECT '*/'",
], ids=["plain", "-- in text", "escaped quote", "comment before semicolon",
        "comment marks in text"])
def test_second_statement_is_still_rejected(sql):
    assert "Only one SQL statement is allowed" in call(run_select_query, sql).get("error", "")


@pytest.mark.parametrize("sql", [
    "-- clean up\nDELETE FROM Orders",
    "/* clean up */ DELETE FROM Orders",
], ids=["after --", "after /* */"])
def test_write_after_comment_is_still_rejected(sql):
    assert "Only SELECT queries are allowed" in call(run_select_query, sql).get("error", "")


@pytest.mark.parametrize("sql", ["-- only a comment", "/* only a comment */"],
                         ids=["--", "/* */"])
def test_only_a_comment_is_rejected_in_code(sql):
    error = call(run_select_query, sql).get("error")
    assert error
    assert not error.startswith("SQL error")


def test_two_trailing_semicolons_are_allowed():
    assert call(run_select_query, "SELECT COUNT(*) FROM Orders;;").get("rows") == [[ORDER_COUNT]]


@pytest.mark.parametrize("sql", [
    "SELECT [a;b] FROM (SELECT 7 AS [a;b])",
    "SELECT `a;b` FROM (SELECT 7 AS `a;b`)",
], ids=["[...]", "`...`"])
def test_semicolon_in_quoted_name_is_not_a_second_statement(sql):
    assert call(run_select_query, sql).get("rows") == [[7]]


def test_replace_with_comment_before_into_is_blocked_in_code():
    # The comment becomes a space in the checked copy, so REPLACE INTO is still found.
    error = call(run_select_query, f"WITH x AS (SELECT 1) REPLACE/**/{REPLACE_WRITE}").get("error", "")
    assert not error.startswith("SQL error")
    assert "REPLACE" in error
    assert "is not allowed" in error


# ---------- missing database and limits (spec sections 4 and 5) ----------

@pytest.mark.parametrize("tool, arg", [
    (describe_table, "Orders"),
    (run_select_query, "SELECT COUNT(*) FROM Orders"),
], ids=["describe_table", "run_select_query"])
def test_missing_db_is_error_not_exception(monkeypatch, tmp_path, tool, arg):
    monkeypatch.setattr(tools, "DB_PATH", tmp_path / "missing.db")
    assert "error" in call(tool, arg)


def test_limits_match_the_spec():
    # Spec, section 5: at most 50 rows, and a query is stopped after 10 seconds.
    assert tools.MAX_ROWS == 50
    assert tools.QUERY_TIMEOUT_SEC == 10