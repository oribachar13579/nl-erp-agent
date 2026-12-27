"""The agent loop: plan -> act (call a tool) -> observe (read the result) -> repeat.

Provider, model and limits come from config.toml. API keys come from .env.
"""

import json
import os
import re
import time
import tomllib
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAI,
)

# database_error_type is imported here so app.py can keep importing it from agent.agent.
from agent.tools import (
    database_error_type,
    describe_table,
    list_tables,
    real_table_name,
    run_select_query,
)

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.toml"

load_dotenv(ROOT / ".env")


# ---------- tools the model may call ----------

TOOL_FUNCTIONS = {
    "list_tables": list_tables,
    "describe_table": describe_table,
    "run_select_query": run_select_query,
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": (
                "List all tables in the Northwind database with their columns, types, "
                "primary keys (PK) and foreign keys (FK->Table.Column)."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_table",
            "description": (
                "Get 3 sample rows, the row count and the column types of one table. "
                "Use it only when list_tables is not enough, for example to see how values look."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "table": {"type": "string", "description": "Exact table name, e.g. Orders or Order Details."}
                },
                "required": ["table"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_select_query",
            "description": (
                "Run one read-only SQLite SELECT query and get up to 50 rows. "
                "Any other statement is rejected."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "A single SQLite SELECT query."}
                },
                "required": ["sql"],
            },
        },
    },
]

SYSTEM_PROMPT = """\
You are a data assistant for a sales and operations manager at Northwind Traders who does not know SQL.
You answer business questions using ONLY the Northwind SQLite database, through your tools.

How to work:
1. If you do not already know the tables and columns, call list_tables first: it returns every table with its columns, types and keys. Never guess table or column names. Call describe_table only when you need sample values or the row count of one table.
2. Write one SQLite SELECT query and run it with run_select_query.
3. If the tool returns an error, read it, fix the query and try again.
4. Answer only from tool results. Never invent numbers.

Database facts:
- The table "Order Details" has a space in its name: in SQL, always write it in double quotes. When you call describe_table, pass the plain name: Order Details.
- Revenue of an order line = UnitPrice * Quantity * (1 - Discount), from "Order Details".
- Order dates run from 2012-07-10 to 2023-10-28. Relative periods are relative to 2023-10-28 (the latest order date), not to today. Use exactly these ranges, including both dates: "last year" = 2022-10-29 to 2023-10-28; "last quarter" = 2023-07-01 to 2023-09-30 (the last full quarter); "last month" = 2023-09-01 to 2023-09-30 (the last full month). Always state the date range you used.
- Dates are stored as text like '2023-10-28 00:09:48'. Use strftime() or string comparison.
- Because dates include a time, for an end date compare with the NEXT day: OrderDate < '2023-10-29' (not OrderDate <= '2023-10-28', which misses orders on the last day).
- There is no product cost column, so profit and margin cannot be calculated.
- Some customers share the same CompanyName (for example "IT"). When you list customers, also show CustomerID.
- Query results are limited to 50 rows. For "top N" questions use ORDER BY and LIMIT.

Rules:
- You have read-only access. If asked to add, change or delete data, refuse and say so.
- If the database cannot answer the question, say which information is missing. Do not guess.
- If a term is ambiguous (for example "big customer"), state the assumption you used, or ask one short clarifying question.
- Give every result column a clear, unique name that says what it holds. For example, write AS "Customer name" and AS "Employee name" instead of two columns called Name.
- Answer in the same language as the user's question. Be short: one to three sentences with the key numbers. Do not repeat the SQL in your answer; the app shows it.
"""


# ---------- result object ----------

@dataclass
class AgentResult:
    answer: str                                  # text shown to the user
    steps: list = field(default_factory=list)    # [{"tool", "arguments", "result"}]
    requests: int = 0                            # model requests sent, including retries
    stopped_reason: str = "answer"               # answer | max_steps | rate_limit | error
    error: str | None = None                     # technical detail for logs, not for the user
    db_errors: list = field(default_factory=list)  # ["tool: ErrorType"] when the DB failed, for logs
    model: str = ""
    elapsed_sec: float = 0.0
    progress_error: str | None = None            # type of the first on_progress failure, for logs


class RateLimitExhausted(Exception):
    """Raised when the provider keeps answering 429 after all retries."""


# ---------- progress messages (spec section 4) ----------
# Fixed texts, plus only a table name from the database or the wait time:
# never the model's text or the user's question.

PROGRESS_THINKING = "Thinking about your question..."      # before the first model request
PROGRESS_CHECKING = "Checking what data is available..."   # before list_tables, or no real table
PROGRESS_LOOKING = "Looking at the table {table}..."       # before describe_table, real name
PROGRESS_QUERYING = "Getting the numbers..."               # before run_select_query
PROGRESS_FAILED = "That did not work. Trying another way..."  # after a tool returned an error
PROGRESS_READING = "Reading the results..."                # after any other tool result
PROGRESS_BUSY = "The model is busy. Trying again in {seconds:g} seconds..."  # before a retry wait


class Progress:
    """Sends progress messages to a callback; a failing callback never stops the answer."""

    def __init__(self, callback: Callable[[str], object] | None):
        self.callback = callback
        self.last: str | None = None   # sent again after a retry wait
        self.error: str | None = None  # type name of the first failure, never its text

    def send(self, text: str, remember: bool = True) -> None:
        """Send one message; on an Exception keep its type (BaseException passes through)."""
        if remember:
            self.last = text
        if self.callback is None:
            return
        try:
            self.callback(text)
        except Exception as e:  # not BaseException: Streamlit stops a run with one
            if self.error is None:
                self.error = type(e).__name__

    def repeat(self) -> None:
        """Send the last remembered message again (after a retry wait)."""
        if self.last is not None:
            self.send(self.last)


def tool_start_message(name: str, raw_arguments: str) -> str | None:
    """The message before a tool runs; None for an unknown tool."""
    if name == "list_tables":
        return PROGRESS_CHECKING
    if name == "run_select_query":
        return PROGRESS_QUERYING
    if name != "describe_table":
        return None
    try:
        arguments = json.loads(raw_arguments)
    except (ValueError, TypeError, RecursionError):  # not JSON: the tool call will fail
        return PROGRESS_CHECKING
    if not isinstance(arguments, dict) or set(arguments) != {"table"}:
        return PROGRESS_CHECKING  # wrong arguments: the tool call will fail
    table = real_table_name(arguments["table"])
    return PROGRESS_CHECKING if table is None else PROGRESS_LOOKING.format(table=table)


def tool_end_message(result: str) -> str:
    """The message after a tool ran: failed for {"error": ...}, else reading."""
    try:
        data = json.loads(result)
    except (ValueError, TypeError, RecursionError):
        return PROGRESS_FAILED
    return PROGRESS_FAILED if isinstance(data, dict) and "error" in data else PROGRESS_READING


# ---------- error text for the log (never the user's words) ----------
# Provider error text can quote the request, i.e. the user's questions, so it is never
# copied into result.error. Only fixed facts are kept: type, HTTP status, error code.

SAFE_CODE = re.compile(r"[A-Za-z0-9_.\-]{1,64}")  # a real error code is a short token, not prose
UNSAFE_CODE = "<not a code>"  # logged when the "code" field holds free text
MAX_ROOT_CAUSE_CHARS = 200  # enough for an OS/SSL message, short enough for one log line
MAX_CAUSE_DEPTH = 10  # stop following __cause__ links after this many (guards against loops)


def safe_code(code: object) -> str | None:
    """Return the provider error code if it looks like a code, else a placeholder."""
    if code is None:
        return None
    text = str(code)
    return text if SAFE_CODE.fullmatch(text) else UNSAFE_CODE


def status_error_text(e: APIStatusError) -> str:
    """Type, HTTP status and error code of a provider error, without its message."""
    return f"{type(e).__name__} status={e.status_code} code={safe_code(e.code)}"


def root_cause(e: BaseException) -> BaseException:
    """Follow __cause__ (or __context__) to the lowest exception, e.g. a DNS or SSL error."""
    for _ in range(MAX_CAUSE_DEPTH):
        nxt = e.__cause__ or e.__context__
        if nxt is None or nxt is e:
            break
        e = nxt
    return e


def connection_error_text(e: APIConnectionError) -> str:
    """Type of the error plus the root cause type; its message only for an OSError."""
    root = root_cause(e)
    if root is e:
        return type(e).__name__
    text = f"{type(e).__name__} root={type(root).__name__}"
    # Only OS errors (DNS, SSL, refused, timed out) have messages without request data.
    # Others may quote it: httpx's LocalProtocolError quotes a bad header, i.e. the API key,
    # escaped so that hide_keys() cannot find it.
    if isinstance(root, OSError):
        text += f": {str(root)[:MAX_ROOT_CAUSE_CHARS]}"
    return text


def unexpected_error_text(e: BaseException) -> str:
    """Type and file:line of the place that raised, without the exception message."""
    frames = traceback.extract_tb(e.__traceback__)
    if not frames:
        return type(e).__name__
    last = frames[-1]
    return f"{type(e).__name__} at {Path(last.filename).name}:{last.lineno}"


def error_body_code(response: object) -> str | None:
    """The error code from an HTTP 200 response that carries an "error" body, if any."""
    error = getattr(response, "error", None)
    if error is None:
        return None
    code = error.get("code") if isinstance(error, dict) else getattr(error, "code", None)
    return safe_code(code)


# ---------- config ----------

class ConfigError(ValueError):
    """config.toml is valid TOML but has the wrong structure (e.g. [models] is text or empty)."""


def load_config() -> dict:
    with open(CONFIG_PATH, "rb") as f:
        return tomllib.load(f)


def config_table(config: dict, name: str) -> dict:
    """Return the [name] section of the config; raise ConfigError if it is not a non-empty table."""
    table = config[name]  # KeyError when the section is missing
    if not isinstance(table, dict) or not table:
        raise ConfigError(f"[{name}] must be a table with at least one entry")
    return table


def available_models(config: dict | None = None) -> dict:
    """Return {model_key: label}, for the app's model selector."""
    config = config or load_config()
    models = config_table(config, "models")
    for key, m in models.items():
        if not isinstance(m, dict):
            raise ConfigError(f"[models.{key}] must be a table")
    return {key: m.get("label", key) for key, m in models.items()}


# ---------- the agent ----------

class Agent:
    def __init__(self, model_key: str | None = None, config: dict | None = None):
        self.config = config or load_config()
        settings = self.config["agent"]

        # Priority: argument > MODEL_NAME in .env > default_model in config.toml
        self.model_key = model_key or os.getenv("MODEL_NAME") or settings["default_model"]
        if self.model_key not in self.config["models"]:
            raise ValueError(
                f"Unknown model '{self.model_key}'. "
                f"Choose one of: {list(self.config['models'])}"
            )
        model_cfg = self.config["models"][self.model_key]
        provider_cfg = self.config["providers"][model_cfg["provider"]]

        self.model = model_cfg["model"]
        self.provider = model_cfg["provider"]
        self.api_key_env = provider_cfg["api_key_env"]
        self.max_steps = settings["max_steps"]
        self.max_retries = settings["max_retries_on_429"]
        self.retry_wait = settings["retry_wait_sec"]
        self.temperature = settings.get("temperature", 0)

        api_key = os.getenv(self.api_key_env)
        self.client = None
        if api_key:
            self.client = OpenAI(
                base_url=provider_cfg["base_url"],
                api_key=api_key,
                timeout=settings["request_timeout_sec"],
                max_retries=0,  # we do our own retries, so every request is counted
            )

    # ----- one model request, with retries on 429 -----

    def _call_model(self, messages: list, counter: list, progress: Progress | None = None) -> object:
        progress = progress or Progress(None)
        for attempt in range(self.max_retries + 1):
            counter[0] += 1
            try:
                return self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=TOOL_SCHEMAS,
                    tool_choice="auto",
                    temperature=self.temperature,
                )
            except APIStatusError as e:
                # 429 = too many requests; 502/503 = provider overloaded. Worth retrying.
                if e.status_code in (429, 502, 503) and attempt < self.max_retries:
                    wait = self.retry_wait * (2 ** attempt)
                    progress.send(PROGRESS_BUSY.format(seconds=wait), remember=False)
                    time.sleep(wait)
                    progress.repeat()  # back to what was shown before the wait
                    continue
                if e.status_code == 429:
                    raise RateLimitExhausted(status_error_text(e)) from e
                raise

    # ----- run a tool requested by the model -----

    @staticmethod
    def _run_tool(name: str, raw_arguments: str) -> tuple[dict | str, str]:
        """Return (arguments, result_json). Never raises."""
        try:
            arguments = json.loads(raw_arguments) if raw_arguments else {}
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as e:
            return raw_arguments, json.dumps({"error": f"Invalid tool arguments: {e}"})

        func = TOOL_FUNCTIONS.get(name)
        if func is None:
            return arguments, json.dumps(
                {"error": f"Unknown tool '{name}'. Available tools: {list(TOOL_FUNCTIONS)}"}
            )
        try:
            return arguments, func(**arguments)
        except TypeError as e:  # wrong or missing argument names
            return arguments, json.dumps({"error": f"Wrong arguments for {name}: {e}"})

    @staticmethod
    def _note_db_error(name: str, result: str, db_errors: list) -> None:
        """If a real tool failed because the database cannot be read, add "name: ErrorType"."""
        if name not in TOOL_FUNCTIONS:
            return  # the error came from _run_tool (unknown tool), not from the database
        data = json.loads(result)  # our tools and _run_tool always return JSON
        if not (isinstance(data, dict) and "error" in data):
            return
        error_type = database_error_type()  # None: the DB is fine, e.g. a normal SQL mistake
        entry = f"{name}: {error_type}"
        if error_type is not None and entry not in db_errors:
            db_errors.append(entry)

    # ----- the loop -----

    def ask(self, question: str, history: list | None = None,
            on_progress: Callable[[str], object] | None = None) -> AgentResult:
        """Answer one question. history = earlier [{"role": "user"|"assistant", "content": str}]."""
        start = time.monotonic()
        counter = [0]  # a list, so _call_model can update it
        steps: list = []
        db_errors: list = []  # filled by _note_db_error
        progress = Progress(on_progress)

        def finish(answer, reason="answer", error=None) -> AgentResult:
            return AgentResult(
                answer=answer, steps=steps, requests=counter[0], stopped_reason=reason,
                error=error, db_errors=db_errors, model=self.model_key,
                elapsed_sec=round(time.monotonic() - start, 2),
                progress_error=progress.error,
            )

        if self.client is None:
            return finish(
                f"The API key is missing. Set {self.api_key_env} in the .env file.",
                "error", f"missing env var {self.api_key_env}",
            )

        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages += history or []
        messages.append({"role": "user", "content": question})

        progress.send(PROGRESS_THINKING)
        try:
            for _ in range(self.max_steps):
                response = self._call_model(messages, counter, progress)
                if not response.choices:
                    code = error_body_code(response)
                    detail = "no choices in response"
                    if code is not None:
                        detail += f", error body code={code}"
                    return finish("The model returned an empty response. Please try again.",
                                  "error", detail)
                message = response.choices[0].message

                # No tool calls -> this is the final answer.
                if not message.tool_calls:
                    answer = (message.content or "").strip()
                    if not answer:
                        return finish("The model returned an empty answer. Please try again.",
                                      "error", "empty content")
                    return finish(answer)

                # The model asked for tools: record its request, run each tool, send back results.
                messages.append({
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.function.name,
                                         "arguments": tc.function.arguments},
                        }
                        for tc in message.tool_calls
                    ],
                })
                for tc in message.tool_calls:
                    start_message = tool_start_message(tc.function.name, tc.function.arguments)
                    if start_message is not None:  # an unknown tool has no start message
                        progress.send(start_message)
                    arguments, result = self._run_tool(tc.function.name, tc.function.arguments)
                    steps.append({"tool": tc.function.name, "arguments": arguments, "result": result})
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
                    self._note_db_error(tc.function.name, result, db_errors)
                    progress.send(tool_end_message(result))

            return finish(
                f"I could not finish within {self.max_steps} steps. "
                "Try asking a simpler or more specific question.",
                "max_steps",
            )

        except RateLimitExhausted as e:
            return finish(
                "The model provider is busy right now (rate limit). "
                "Please wait a minute and try again, or choose another model.",
                "rate_limit", str(e),
            )
        except AuthenticationError as e:
            return finish(f"The API key for {self.provider} was rejected. Check {self.api_key_env} in .env.",
                          "error", status_error_text(e))
        except APITimeoutError as e:
            return finish("The model took too long to respond. Please try again.",
                          "error", connection_error_text(e))
        except APIConnectionError as e:
            return finish("Could not connect to the model provider. Check your internet connection.",
                          "error", connection_error_text(e))
        except APIStatusError as e:
            return finish(f"The model provider returned an error ({e.status_code}). Please try again.",
                          "error", status_error_text(e))
        except Exception as e:  # last resort: never show a traceback to the user
            return finish("Something went wrong while answering. Please try again.",
                          "error", unexpected_error_text(e))