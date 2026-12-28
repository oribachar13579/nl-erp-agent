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
- Every failed answer is written to the app log (reason, model, number of requests, technical error). The log never contains API keys or the user's question, neither the current one nor one from the history.
  Provider error text may quote the request, so it is never logged. The technical error is only: for an HTTP error, the exception type, HTTP status and error code; for a connection error or timeout, the exception type and the type of the root cause, plus the root cause message only when the root cause is an OS error (DNS, SSL, connection refused, timed out), so a DNS error and an SSL error look different. Other root causes may quote the request, for example a rejected header with the API key in it, so for them only the type is logged; for an HTTP 200 response with an "error" body, its error code; for any other exception, the type and file:line.
- Key masking also finds a key whose stored value has spaces or a newline around it.
- A missing secrets file is normal (local run). A secrets file that cannot be read is logged as a warning and the app still starts. Each distinct warning is logged once per server process, not on every rerun.
- If config.toml cannot be used (missing, not UTF-8, not valid TOML, a needed section such as [models] or [agent] missing, a section that is not a table, or an empty [models] section), the page shows only "The app is not available right now. There is a problem with its settings. Please try again later." and stops (no chat input). One error with the exception type and text (keys masked) is logged once per server process. The failure is not cached: once the file is fixed, the next page load works.
- The agent learns the database structure from one list_tables call: every business table with its columns, types, primary keys and foreign keys.
- The agent gives every result column a clear, unique name that says what it holds (for example AS "Customer name" and AS "Employee name", not two columns called Name).
- If result columns still share a name, the table keeps the first one and gives the others a suffix: Name, Name_2, Name_3. A new name never clashes with an existing column name, and existing names are never changed: [Name, Name, Name_2] becomes [Name, Name_3, Name_2].
- If the result table cannot be drawn (for example a number too big for the table), the answer text stays, the page shows "The result table could not be displayed." instead of the table, and the SQL and the agent steps are still shown. Only the error type is logged (once per server process), never the data.
- If the table list for the sidebar cannot be loaded (for example the database file is missing), the sidebar shows "Could not load the table list." and one error with the database error type is logged once per server process. The failure is not cached: once the database is back, the next page load shows the tables.
- When a tool fails because the database file is missing or cannot be read, one error is logged with the tool name and the error type, even if the model still gives an answer. It never contains the question, the SQL, the tool arguments or the file path. A normal SQL mistake that the model fixes is not logged.
- Progress messages: while the agent works, the chat shows one line that is replaced by each new message, and is gone before the answer is shown. The messages are:
  - "Thinking about your question..." before the first model request (shown from the start).
  - "Checking what data is available..." before list_tables.
  - "Looking at the table Orders..." before describe_table, with the table name as it is in the database, never the model's text. If there is no such table, the arguments are invalid, or the database cannot be read: "Checking what data is available..." instead.
  - "Getting the numbers..." before run_select_query.
  - "That did not work. Trying another way..." after a tool returned an error.
  - "Reading the results..." after any other tool result, also 0 rows.
  - "The model is busy. Trying again in 5 seconds..." before a retry wait, with the real wait time. After the wait, the message shown before it is shown again.
- Every tool call shows its own start message before the tool runs and its own end message after it. An unknown tool has no start message, only "That did not work...". Without an API key no messages are shown.
- The messages never change what is sent to the model. If showing a message fails, the answer still arrives, later messages are still tried, and one warning with only the error type of the first failure and the model is logged.

## 5. Non-functional requirements
- At most 8 agent steps per question (`max_steps`).
- At most 50 rows per query result.
- A query that runs longer than 10 seconds is stopped with a clear message (`QUERY_TIMEOUT_SEC`).
- When the provider answers 429, 502 or 503, the request is retried up to 3 times (`max_retries_on_429`), with a growing wait.
- Read-only on two levels: the database is opened with `mode=ro`, and non-SELECT queries are rejected in code.
  The code checks (one statement, starts with SELECT or WITH, no forbidden keyword) read a cleaned copy of the query:
  comments (`--`, `/* */`) and the content of quoted text and quoted names (`'...'`, `"..."`, `[...]`, `` `...` ``)
  do not count as commands. So comments are allowed, and a keyword or `;` inside text or a quoted name is allowed.
  The database runs the original query, unchanged. `REPLACE INTO` is blocked; the text function `REPLACE(...)` is allowed.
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