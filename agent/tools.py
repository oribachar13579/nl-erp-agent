"""Deterministic tools the agent can call to query the Northwind SQLite database.

Every tool returns a JSON string. On failure a tool returns {"error": "..."}
and never raises, so the agent loop can pass the message back to the model.
"""

import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "northwind.db"

MAX_ROWS = 50            # maximum rows returned by run_select_query
SAMPLE_ROWS = 3          # sample rows returned by describe_table
QUERY_TIMEOUT_SEC = 10   # a query running longer than this is stopped

HIDDEN_TABLES = {"sqlite_sequence"}   # internal SQLite table, not business data
BINARY_COLUMNS = {"Picture", "Photo"} # image columns, useless to the model

# Defence in depth: the connection is already read-only (mode=ro),
# but we also reject anything that is not a single SELECT statement.
# REPLACE followed by "(" is the text function REPLACE(x, y, z); any other REPLACE is the
# write statement REPLACE INTO.
FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX"
    r"|REPLACE(?!\s*\())\b",
    re.IGNORECASE,
)
ALLOWED_START = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)

# Quote character -> the character that closes it. Inside ', " and ` a doubled closing
# character is an escaped quote ('it''s'); inside [...] there is no escape.
QUOTE_CLOSE = {"'": "'", '"': '"', "`": "`", "[": "]"}


# ---------- helpers ----------

def _connect() -> sqlite3.Connection:
    """Open the database in read-only mode. Raises if the file is missing."""
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Database file not found: {DB_PATH}")
    conn = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)

    # Stop queries that run too long (e.g. an accidental huge join).
    deadline = time.monotonic() + QUERY_TIMEOUT_SEC
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    return conn


def database_error_type() -> str | None:
    """The error type if the database file cannot be opened and read, else None."""
    # A tool's error text holds the file path and the model's SQL, so it is never logged.
    # Opening the database again tells a missing or broken file apart from a SQL mistake.
    try:
        with closing(_connect()) as conn:  # _connect raises FileNotFoundError for a missing file
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except (OSError, sqlite3.Error) as e:
        return type(e).__name__
    return None


def _mask_sql(sql: str) -> str:
    """Copy of the query for the safety checks: comments become a space, quoted content is removed."""
    # One pass from left to right, so a comment mark inside text is not a comment
    # and a quote inside a comment is not text. Unclosed comments or quotes run to the end.
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        two = sql[i:i + 2]
        if two == "--":
            end = sql.find("\n", i)
            i = n if end == -1 else end  # the line break itself is kept
            out.append(" ")  # a space, so the words around the comment never join
        elif two == "/*":
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
        elif sql[i] in QUOTE_CLOSE:
            close = QUOTE_CLOSE[sql[i]]
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if close != "]" and sql[j + 1:j + 2] == close:
                        j += 2  # doubled quote = an escaped quote inside the text
                        continue
                    break
                j += 1
            out.append(sql[i] + close)  # keep the quotes, drop what is between them
            i = j + 1
        else:
            out.append(sql[i])
            i += 1
    return "".join(out)


def _to_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _error(message: str) -> str:
    return _to_json({"error": message})


def _clean_value(value):
    """Binary values (images) are replaced by a short placeholder."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<binary data omitted>"
    return value


def _quote(name: str) -> str:
    """Quote an identifier for SQL, e.g. Order Details -> "Order Details"."""
    return '"' + name.replace('"', '""') + '"'


def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows if r[0] not in HIDDEN_TABLES]


def _match_table(names: list[str], table: str) -> str | None:
    """The name in `names` that `table` refers to, or None."""
    # Case-insensitive match, so "order details" finds "Order Details".
    # Quotes or brackets around the name are ignored, so '"Order Details"' works too.
    wanted = table.strip().strip("\"'`[]").strip().lower()
    return next((n for n in names if n.lower() == wanted), None)


def real_table_name(table: object) -> str | None:
    """The table's name as stored in the database, or None (no such table, bad input, DB error)."""
    # Used for progress messages: the app shows this name, never the model's text.
    if not isinstance(table, str) or not table.strip():
        return None
    try:
        with closing(_connect()) as conn:
            return _match_table(_table_names(conn), table)
    except Exception:  # not hidden: None is the answer, and the app then shows no table name
        return None


def _column_lines(conn: sqlite3.Connection, table: str) -> list[str]:
    """Describe each column of a table as "<name> <type>[ PK][ FK->Table.Column]"."""
    info = conn.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
    fks = conn.execute(f"PRAGMA foreign_key_list({_quote(table)})").fetchall()
    # PRAGMA foreign_key_list row: (id, seq, table, from, to, on_update, on_delete, match)
    targets = {fk[3]: f"{fk[2]}.{fk[4]}" for fk in fks}
    lines = []
    # PRAGMA table_info row: (cid, name, type, notnull, default, pk); pk > 0 means part of the key
    for _cid, name, col_type, _notnull, _default, pk in info:
        line = f"{name} {col_type}"
        if pk:
            line += " PK"
        if name in targets:
            line += f" FK->{targets[name]}"
        lines.append(line)
    return lines


# ---------- tools ----------

def list_tables() -> str:
    """Return every business table with its column lines (name, type, PK, FK)."""
    try:
        with closing(_connect()) as conn:
            return _to_json({
                "tables": {name: _column_lines(conn, name) for name in _table_names(conn)}
            })
    except Exception as e:
        return _error(f"Could not list tables: {type(e).__name__}: {e}")


def describe_table(table: str) -> str:
    """Return the columns of a table, its row count and a few sample rows."""
    try:
        if not isinstance(table, str) or not table.strip():
            return _error("Parameter 'table' is required.")

        with closing(_connect()) as conn:
            names = _table_names(conn)
            match = _match_table(names, table)
            if match is None:
                return _error(f"Table '{table}' does not exist. Available tables: {names}")

            info = conn.execute(f"PRAGMA table_info({_quote(match)})").fetchall()
            # PRAGMA table_info row: (cid, name, type, notnull, default, pk)
            columns = [
                {"name": c[1], "type": c[2], "primary_key": bool(c[5])}
                for c in info
            ]
            sample_cols = [
                c["name"] for c in columns
                if c["name"] not in BINARY_COLUMNS and c["type"].upper() != "BLOB"
            ]
            skipped = [c["name"] for c in columns if c["name"] not in sample_cols]

            col_sql = ", ".join(_quote(c) for c in sample_cols)
            sample = conn.execute(
                f"SELECT {col_sql} FROM {_quote(match)} LIMIT {SAMPLE_ROWS}"
            ).fetchall()
            row_count = conn.execute(f"SELECT COUNT(*) FROM {_quote(match)}").fetchone()[0]

        result = {
            "table": match,
            "row_count": row_count,
            "columns": columns,
            "sample_rows": [dict(zip(sample_cols, map(_clean_value, r), strict=True)) for r in sample],
        }
        if skipped:
            result["note"] = f"Binary columns not shown in samples: {skipped}"
        return _to_json(result)
    except Exception as e:
        return _error(f"Could not describe table: {type(e).__name__}: {e}")


def run_select_query(sql: str) -> str:
    """Run a single read-only SELECT query and return up to MAX_ROWS rows."""
    try:
        if not isinstance(sql, str) or not sql.strip():
            return _error("Parameter 'sql' is required.")

        # The checks read a masked copy, so text, quoted names and comments are not commands.
        # The database gets the original query, so text values and column names stay as written.
        # Semicolons at the end are removed: Python's sqlite3 rejects ";;" as a second statement.
        query = sql.strip().rstrip(";").strip()
        masked = _mask_sql(query).strip().rstrip(";").strip()
        if ";" in masked:
            return _error("Only one SQL statement is allowed.")
        if not ALLOWED_START.match(masked):
            return _error("Only SELECT queries are allowed. The database is read-only.")
        bad = FORBIDDEN_KEYWORDS.search(masked)
        if bad:
            return _error(f"Keyword '{bad.group(0).upper()}' is not allowed. The database is read-only.")

        with closing(_connect()) as conn:
            cursor = conn.execute(query)
            columns = [d[0] for d in cursor.description]
            rows = cursor.fetchmany(MAX_ROWS + 1)

        truncated = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        return _to_json({
            "sql": query,
            "columns": columns,
            "rows": [[_clean_value(v) for v in r] for r in rows],
            "row_count": len(rows),
            "truncated": truncated,
        })
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e):
            return _error(
                f"Query took longer than {QUERY_TIMEOUT_SEC} seconds and was stopped. "
                "Add filters or simplify the joins."
            )
        return _error(f"SQL error: {e}")
    except Exception as e:
        return _error(f"Could not run query: {type(e).__name__}: {e}")