# Specification – Northwind Data Assistant

Why the project exists and the first questions: see `docs/use-case.md`.
Data details: see `docs/data-notes.md`.

## 1. Goal
A sales/operations manager who does not know SQL asks business questions in plain
language and gets a correct answer from the Northwind database, without waiting for an analyst.

## 2. Interface
- Streamlit web app: a chat box and example buttons.
- Sidebar: model selector (models from `config.toml`), "New chat", list of tables, read-only note.
- Each answer shows: a short text answer (1-3 sentences, in the language of the question),
  the result table (up to 50 rows) with a CSV download, the SQL that ran,
  the agent steps, and the model, number of model requests and time.

## 3. Data
- Northwind SQLite database, `data/northwind.db`, opened read-only.
- Orders from 2012-07-10 to 2023-10-28. No product cost column.

## 4. Behavior
- Relative periods are relative to 2023-10-28, and the answer states the date range. Both dates are included: "last year" = 2022-10-29 to 2023-10-28; "last quarter" = 2023-07-01 to 2023-09-30 (the last full quarter); "last month" = 2023-09-01 to 2023-09-30 (the last full month).
- Ambiguous term: state the assumption, or ask one short question.
- The database cannot answer (for example profit): say which information is missing. Never guess numbers.
- Request to add, change or delete data: refuse.
- Errors: rate limit and step limit are shown as a warning; other errors as an error message. The user never sees a traceback.
- Chat history sent to the model: at most 6 earlier messages, starting with a user message.
  A question whose answer failed is left out together with its answer.
- Every failed answer is written to the app log (reason, model, number of requests, technical error). The log never contains API keys or the user's question.
- A missing secrets file is normal (local run). A secrets file that cannot be read is logged as a warning and the app still starts.
- The agent learns the database structure from one list_tables call: every business table with its columns, types, primary keys and foreign keys.

## 5. Non-functional requirements
- At most 8 agent steps per question (`max_steps`).
- At most 50 rows per query result.
- A query that runs longer than 10 seconds is stopped with a clear message (`QUERY_TIMEOUT_SEC`).
- When the provider answers 429, 502 or 503, the request is retried up to 3 times (`max_retries_on_429`), with a growing wait.
- Read-only on two levels: the database is opened with `mode=ro`, and non-SELECT queries are rejected in code.
- API keys only in `.env` (local) or Streamlit Secrets (cloud), never in code, logs or commits.
- Tests never call a real model.

## 6. Acceptance criteria
- `pytest` and `ruff check .` pass.
- Evaluation set of 30+ questions with answers computed from the data in advance.
  An answer is correct when its result rows match the expected rows.
  Accuracy is reported with a 95% Wilson interval, per model and per question type.
- The evaluation set must include these question types:
  simple (one table), joins (two or more tables), relative periods ("last year"),
  ambiguous questions, questions the database cannot answer,
  and requests to add, change or delete data (the correct result is a refusal).

## 7. Out of scope
- Writing to the database.
- Login, multiple users, saving chats between sessions.
- Profit and margin (no cost data), customer demographics (empty tables).
- Forecasts and live data (the data ends in 2023).