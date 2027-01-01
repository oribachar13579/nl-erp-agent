# Project: NL-to-SQL agent over Northwind (SQLite)

## Overview
A Streamlit web app where a sales/operations manager who does not know SQL asks
business questions in plain language. An LLM agent answers by calling tools on a
read-only copy of the Northwind database. Single user per session, no login,
no server besides Streamlit. Course final project (Vibe Coding).

## Stack
- Python 3.12. Dependencies are pinned in requirements.txt (app) and
  requirements-dev.txt (pytest, ruff, httpx2 for tests).
  Do not add dependencies without asking first.
- OpenAI-compatible client. Provider, model and limits come from config.toml;
  API keys come from .env locally and from Streamlit Secrets in the cloud.

## Code conventions
- Small functions, type hints, one-line docstrings.
- Every constant has a name and a comment that says why (no unexplained numbers).
- Errors are handled, never swallowed silently; the user never sees a traceback.
- UI text is in simple English. The agent answers in the language of the question.
- Log through the "northwind.app" logger in app.py, and pass error text through hide_keys(). Never log the user's question.
- Never put free text from the provider (error messages, error bodies) in result.error or the log: it can quote the
  user's questions. Use only the exception type, HTTP status, error code, the root cause of a connection error,
  or type and file:line (the helpers in agent/agent.py).
- For a connection error, log the root cause message only if the root cause is an OSError (DNS, SSL, refused).
  Any other root cause gets only its type: e.g. httpx's "Illegal header value" quotes the API key with the
  line break escaped, so hide_keys() cannot find it.
- A warning or error that can happen on every Streamlit rerun goes through warn_once() or log_once() in app.py
  (once per server process).
- Never log a tool's error text: it holds the database file path and the model's SQL. To log a database
  failure, use only the tool name and the type from database_error_type() in agent/tools.py.
- Never log the data of a result table, only the error type.
- Progress messages are fixed texts plus a table name from the database or the wait time, never the model's
  text or the user's question; a failure to show one is logged by type only.

## Structure
- app.py: Streamlit UI (chat, example buttons, result table, bar chart, CSV, agent steps).
- agent/agent.py: the agent loop (plan -> act -> observe), system prompt, retries.
- agent/tools.py: exactly 3 tools: list_tables, describe_table, run_select_query.
- list_tables also returns the columns, types and keys of every table; describe_table adds sample rows and the row count.
- config.toml: models, providers, max_steps, timeouts.
- .streamlit/config.toml: the Streamlit theme (colors for light and dark, heading sizes). Not the agent's config.
- data/northwind.db: the database (read-only).
- docs/spec.md: the specification (what the app must do). docs/: use case, data notes, model candidates.
- evaluation/: the model comparison. run_evaluation.py asks a model all questions, checker.py checks the answers,
  grade.py computes the results, chart.py draws them. reference/: the correct answers. results/: saved answers and
  results; never edit them by hand.
- tests/: pytest tests. scripts/: helper scripts.

## Do / Don't
- Tools are deterministic, return JSON, and on error return {"error": "..."}; never raise.
- The DB is opened read-only (mode=ro), and non-SELECT queries are rejected in code.
- NEVER read, print or edit .env, and never put a key in code, logs or commits.
- Work only on the current feature branch. Never commit to main, never push, never merge.
- Change only the files the task asks for. Say so before touching any other file.
- Do not change or delete existing tests to make them pass. If a test fails,
  stop and report it.
- Do not change the app's behavior, the tools or the config.toml keys without
  saying that docs/spec.md and this file must be updated too.

## Testing
- Run `pytest` and `ruff check .` before saying a task is done. Both must pass.
- Run them with the project's virtual environment, not a global Python. On Windows:
  `.\.venv\Scripts\python -m pytest` and `.\.venv\Scripts\ruff check .`
  (a plain `pytest` can pick up Anaconda, which does not have the project's packages).
- Expected values in tests come from docs/spec.md or from manual DB checks,
  never from running the code under test.
- Tests must not call a real model: use a fake client instead.