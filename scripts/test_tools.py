"""Quick checks for agent/tools.py, without calling any model.

Usage (from the project folder):
    python scripts/test_tools.py
"""

import json
import sys
from pathlib import Path

# Make the project folder importable, so "from agent.tools import ..." works.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.tools import describe_table, list_tables, run_select_query  # noqa: E402

passed = 0
failed = 0


def check(name: str, result_json: str, condition) -> None:
    global passed, failed
    result = json.loads(result_json)
    ok = condition(result)
    if ok:
        passed += 1
    else:
        failed += 1
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    if not ok:
        print("       got:", result_json[:300])


print("--- list_tables() ---")
print(list_tables())
print()
print('--- describe_table("Orders") ---')
print(describe_table("Orders"))
print()
print("--- checks ---")

check("list_tables hides sqlite_sequence",
      list_tables(), lambda r: "Orders" in r["tables"] and "sqlite_sequence" not in r["tables"])
check("describe_table is case-insensitive",
      describe_table("order details"), lambda r: r.get("table") == "Order Details")
check("describe_table skips Picture column",
      describe_table("Categories"),
      lambda r: all("Picture" not in row for row in r["sample_rows"]))
check("describe_table unknown table -> error",
      describe_table("NoSuchTable"), lambda r: "error" in r)
check("simple SELECT",
      run_select_query("SELECT ShipperID, CompanyName FROM Shippers"),
      lambda r: r.get("row_count", 0) > 0)
check('table name with a space ("Order Details")',
      run_select_query('SELECT COUNT(*) AS n FROM "Order Details"'),
      lambda r: r["rows"][0][0] == 609283)
check("Orders count is 16,282",
      run_select_query("SELECT COUNT(*) FROM Orders;"),
      lambda r: r["rows"][0][0] == 16282)
check("large result is cut to 50 rows",
      run_select_query("SELECT * FROM Orders"),
      lambda r: r["row_count"] == 50 and r["truncated"] is True)
check("DELETE is blocked",
      run_select_query("DELETE FROM Orders"), lambda r: "error" in r)
check("second statement is blocked",
      run_select_query("SELECT 1; DROP TABLE Orders"), lambda r: "error" in r)
check("DELETE inside WITH is blocked",
      run_select_query("WITH x AS (SELECT 1) DELETE FROM Orders"), lambda r: "error" in r)
check("bad column -> SQL error, no crash",
      run_select_query("SELECT NoSuchColumn FROM Orders"),
      lambda r: r.get("error", "").startswith("SQL error"))

print()
print(f"{passed} passed, {failed} failed")