# Project: NL-to-SQL agent over Northwind (SQLite)
- Python 3.11, Streamlit UI, OpenAI-compatible client.
- Exactly 3 tools: list_tables, describe_table, run_select_query.
- Tools are deterministic, return JSON, on error return {"error": "..."} – never raise.
- DB opened read-only (mode=ro). Non-SELECT queries are rejected in code.
- Model/provider/key come from config/.env only – never hardcode keys.
- Never commit .env. Small functions, docstrings, type hints.