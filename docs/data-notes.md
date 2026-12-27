# Data Notes – Northwind (SQLite)

## Source
- `jpwhite3/northwind-SQLite3` (MIT license), file `dist/northwind.db`
- Stored in `data/northwind.db` (~24.7 MB). Explore with `python data/explore_db.py`.

## Size
- 16,282 orders, 609,283 order lines, 93 customers, 77 products, 9 employees, 3 shippers, 29 suppliers.
- Order dates: 2012-07-10 to 2023-10-28.

## Findings that affect the agent
- "Last year / last quarter" must be relative to the latest order date (2023-10-28), not today.
- Dates include a time part (e.g. `2012-07-10 15:40:46`) – compare dates carefully.
- `Products` has no cost column → profit / margin questions cannot be answered.
- `CustomerDemographics` and `CustomerCustomerDemo` are empty → customer-type questions return nothing.
- Two customers share the CompanyName `IT` (CustomerID `VALON` and `Val2 ` with a trailing space), and both have no Country or City → group and count by `CustomerID`, not by name.
- Table name `Order Details` contains a space → must be quoted in SQL (`"Order Details"`).
- `sqlite_sequence` is an internal table → hide it in `list_tables`.
- `Picture` / `Photo` are binary columns → skip them in `describe_table` sample rows.
- Large tables → `run_select_query` returns at most 50 rows.

## Strengths (what the agent can answer well)
- Clear English table/column names → easy for the model to understand from one `list_tables` call
  (columns, types and keys of every table). `describe_table` is needed only for sample values or row counts.
- Well-known database → models write better SQL (but dates here go to 2023, not 1996–1998, so the agent must check the schema).
- Revenue = `UnitPrice * Quantity * (1 - Discount)` from `Order Details` (historical price at order time).
- 16K orders over 11 years → meaningful rankings and trends.
- Rich business questions: late shipments (`RequiredDate` vs `ShippedDate`), unshipped orders, freight per shipper,
  reorder needs (`UnitsInStock`, `ReorderLevel`, `UnitsOnOrder`), discontinued products, geography (`Country`),
  employee hierarchy (`ReportsTo`).
