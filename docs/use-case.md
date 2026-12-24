# Use Case

## Target user
A sales / operations manager at Northwind Traders (a food distribution company).
They need numbers from the company database but do not write SQL,
so today they wait for an analyst.

## Task
Answer business questions in natural language by inspecting the database schema,
writing a read-only SELECT query, running it, and explaining the result
(summary sentence + result table + the SQL that was run).

## Why an agent (not a single prompt)
The model does not know the schema in advance. It must call tools to discover
tables and columns, run a query, read the result (or the error), and decide the next step.

## First 5 real questions
The agent first calls `list_tables`, which returns every table with its columns, types and keys.
That is usually enough to write the query. `describe_table` is optional: the agent calls it only
when it needs sample values or the row count of one table.

| # | Question | Tools expected |
|---|----------|----------------|
| 1 | Who are the top 5 customers by revenue in the last year of data? | list_tables, run_select_query |
| 2 | How many orders did each shipper deliver? | list_tables, run_select_query |
| 3 | Which product category had the highest sales in the last quarter of data? | list_tables, run_select_query |
| 4 | Which employee generated the most sales in the last year of data? | list_tables, run_select_query |
| 5 | Which products are currently below their reorder level? | list_tables, run_select_query |

## Notes
- "Last year / last quarter" = relative to the latest order date in the database, not today.
- These questions are the start of the evaluation set (≥30 questions, step 7),
  which will also include edge cases and questions with no answer in the DB.