"""Streamlit web app for the Northwind data agent.

Run locally:  streamlit run app.py
"""

import itertools
import json
import logging
import os
import threading
import tomllib
import traceback
from collections.abc import Callable

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitDataframeConversionError, StreamlitSecretNotFoundError

LOGGER_NAME = "northwind.app"  # one named logger for the whole app (CLAUDE.md rule)
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"  # time, level, logger, message
API_KEY_SUFFIX = "_API_KEY"  # every provider key in config.toml is named like NVIDIA_API_KEY
KEY_MASK = "***"  # what a key value is replaced by in logs
# Streamlit raises StreamlitSecretNotFoundError both for a missing and for a broken secrets file.
# Only a missing file (normal when running locally) has this error_id.
NO_SECRETS_ERROR_ID = "no-secrets-found"

logging.basicConfig(level=logging.WARNING, format=LOG_FORMAT)
logger = logging.getLogger(LOGGER_NAME)


def hide_keys(text: str) -> str:
    """Replace the value of every *_API_KEY environment variable in text by ***."""
    # strip(): a value pasted with spaces or a newline around it is sent (and quoted) without them.
    keys = {value.strip() for name, value in os.environ.items() if name.endswith(API_KEY_SUFFIX)}
    keys.discard("")  # replacing "" would put *** between every character
    for key in sorted(keys, key=len, reverse=True):  # longest first: a key may contain another
        text = text.replace(key, KEY_MASK)
    return text


@st.cache_resource
def logged_warnings() -> tuple[set[str], threading.Lock]:
    """Warnings already logged by this server process, shared by all reruns and sessions."""
    # Streamlit runs app.py again on every rerun, so a module variable would start empty each time.
    return set(), threading.Lock()


def log_once(level: int, message: str) -> None:
    """Log a message at level the first time this exact text is seen in this server process."""
    seen, lock = logged_warnings()
    with lock:  # sessions run in parallel threads
        if message in seen:
            return
        seen.add(message)
    logger.log(level, "%s", message)


def warn_once(message: str) -> None:
    """Log a warning the first time this exact text is seen in this server process."""
    log_once(logging.WARNING, message)


def load_secrets(secrets) -> None:
    """Copy string secrets into environment variables, without overwriting existing ones."""
    try:
        for name, value in secrets.items():
            if isinstance(value, str):
                os.environ.setdefault(name, value)
    except Exception as e:
        if isinstance(e, StreamlitSecretNotFoundError) and e.error_id == NO_SECRETS_ERROR_ID:
            return  # no secrets file: normal when running locally
        warn_once(f"Could not read secrets: {type(e).__name__}: {hide_keys(str(e))}")


# On Streamlit Community Cloud the API keys are stored in "Secrets".
# Copy them into environment variables BEFORE the agent is imported,
# so os.getenv() finds them. Locally there are no secrets and the keys come from .env.
load_secrets(st.secrets)

from agent.agent import (  # noqa: E402
    PROGRESS_THINKING,
    Agent,
    ConfigError,
    available_models,
    config_table,
    database_error_type,
    load_config,
)
from agent.tools import list_tables  # noqa: E402

HISTORY_LIMIT = 6  # how many earlier chat messages are sent to the model
TABLE_ERROR = "The result table could not be displayed."  # shown instead of a table that fails to draw

EXAMPLES = [
    ("Top 5 customers (last year)", "Who are the top 5 customers by revenue in the last year?"),
    ("Orders per shipper", "How many orders did each shipper ship?"),
    ("Best-selling category", "Which product category sold the most?"),
    ("Profit per product?", "What is the profit margin for each product?"),
]


# ---------- page setup ----------

st.set_page_config(page_title="Northwind Data Assistant", page_icon="📊", layout="wide")

# Answers in Hebrew (or any right-to-left language) are shown right-to-left automatically.
st.markdown(
    """
    <style>
    [data-testid="stChatMessage"] p,
    [data-testid="stChatMessage"] li {
        unicode-bidi: plaintext;
        text-align: start;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- cached data ----------

@st.cache_data
def get_models() -> dict:
    return available_models()


@st.cache_data
def get_default_model() -> str:
    default = config_table(load_config(), "agent")["default_model"]  # read even with MODEL_NAME
    return os.getenv("MODEL_NAME") or default


class TablesUnavailable(Exception):
    """list_tables returned an error. Raised, not returned, so st.cache_data does not keep it."""


@st.cache_data
def get_tables() -> list[str]:
    """Return the table names for the sidebar (list_tables also returns columns, not shown here)."""
    data = json.loads(list_tables())
    if "error" in data:
        raise TablesUnavailable
    return list(data.get("tables", {}))


# ---------- helpers ----------

def parse_json(text):
    """Turn a JSON string into a dict/list. If it is not JSON, return it unchanged."""
    try:
        return json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return text


def last_query_result(steps: list):
    """The result of the last successful run_select_query, or None."""
    for step in reversed(steps):
        if step["tool"] == "run_select_query":
            data = parse_json(step["result"])
            if isinstance(data, dict) and "rows" in data:
                return data
    return None


def unique_columns(columns: list) -> list:
    """Make column names unique (e.g. two 'Name' columns -> 'Name', 'Name_2')."""
    taken = set(columns)  # a new name must not clash with any original name, earlier or later
    kept = set()  # originals already used once: the first one keeps its name
    last_suffix = {}  # highest suffix tried per name, so the search does not start over
    result = []
    for col in columns:
        if col not in kept:
            kept.add(col)
            result.append(col)
            continue
        n = last_suffix.get(col, 1) + 1
        while f"{col}_{n}" in taken:
            n += 1
        last_suffix[col] = n
        taken.add(f"{col}_{n}")
        result.append(f"{col}_{n}")
    return result


def build_history(messages: list, limit: int = HISTORY_LIMIT) -> list:
    """Last `limit` messages of successful (question, answer) pairs, starting with a question."""
    history = []
    for question, answer in itertools.pairwise(messages):
        if (question["role"] == "user" and answer["role"] == "assistant"
                and answer.get("status") == "answer"):
            history += [{"role": "user", "content": question["content"]},
                        {"role": "assistant", "content": answer["content"]}]
    history = history[-limit:] if limit > 0 else []  # [-0:] would return everything
    if history and history[0]["role"] == "assistant":
        history = history[1:]  # spec: history starts with a user message
    return history


def show_value(value, expanded: bool):
    if isinstance(value, (dict, list)):
        st.json(value, expanded=expanded)
    else:
        st.code(str(value))


def run_agent(question: str, history: list, model_key: str,
              on_progress: Callable[[str], object] | None = None) -> dict:
    """Ask the agent and return a chat message (a dict saved in the session)."""
    try:
        result = Agent(model_key=model_key).ask(question, history=history,
                                                on_progress=on_progress)
    except Exception:
        # Not logger.exception / exc_info: those would print the traceback with keys unmasked.
        logger.error("Agent crashed (model=%s):\n%s",
                     model_key, hide_keys(traceback.format_exc()))
        return {
            "role": "assistant",
            "content": "Something went wrong while starting the assistant. Please try again.",
            "status": "error", "steps": [], "requests": 0, "elapsed": 0.0, "model": model_key,
        }
    if result.stopped_reason != "answer":
        # The question is never logged: it may hold personal data.
        logger.warning("Answer failed: reason=%s model=%s requests=%s error=%s",
                       result.stopped_reason, result.model, result.requests,
                       hide_keys(str(result.error)))
    if result.db_errors:
        # Only tool names and error types: never the question, the SQL or the file path.
        logger.error("Database problem in tools: %s (model=%s)",
                     hide_keys(", ".join(result.db_errors)), result.model)
    if result.progress_error:
        # Only the error type: its text could hold anything that was on the page.
        logger.warning("Could not show a progress message: %s (model=%s)",
                       hide_keys(result.progress_error), result.model)
    return {
        "role": "assistant",
        "content": result.answer,
        "status": result.stopped_reason,
        "steps": result.steps,
        "requests": result.requests,
        "elapsed": result.elapsed_sec,
        "model": result.model,
    }


def show_answer(msg: dict, index: int):
    """Draw one assistant message: text, result table, SQL, agent steps."""
    status = msg["status"]
    if status == "answer":
        st.markdown(msg["content"])
    elif status == "rate_limit":
        st.warning(msg["content"], icon="⏳")
    elif status == "max_steps":
        st.warning(msg["content"])
    else:
        st.error(msg["content"])

    data = last_query_result(msg["steps"])
    if data and data["rows"]:
        df = pd.DataFrame(data["rows"], columns=unique_columns(data["columns"]))
        try:
            st.dataframe(df, hide_index=True)
        except StreamlitDataframeConversionError as e:  # e.g. an integer too big for the table
            # Type only: the message can quote the data. Drawn again on every rerun, so log once.
            log_once(logging.WARNING, f"Could not draw the result table: {type(e).__name__}")
            st.warning(TABLE_ERROR)
        if data.get("truncated"):
            st.caption("Showing the first 50 rows only.")
        st.download_button(
            "Download CSV",
            data=df.to_csv(index=False).encode("utf-8-sig"),  # utf-8-sig: opens well in Excel
            file_name="northwind_result.csv",
            mime="text/csv",
            key=f"csv_{index}",
        )

    if data:
        with st.expander("SQL that ran"):
            st.code(data["sql"], language="sql")

    if msg["steps"]:
        with st.expander(f"How the agent found the answer ({len(msg['steps'])} steps)"):
            for n, step in enumerate(msg["steps"], start=1):
                st.markdown(f"**Step {n}: `{step['tool']}`**")
                st.caption("Input")
                show_value(step["arguments"], expanded=True)
                st.caption("Output")
                show_value(parse_json(step["result"]), expanded=False)

    label = get_models().get(msg["model"], msg["model"])
    st.caption(f"{label} · {msg['requests']} model requests · {msg['elapsed']} s")


# ---------- state ----------

if "messages" not in st.session_state:
    st.session_state.messages = []

# config.toml missing, not UTF-8, not valid TOML, without a needed section or key,
# or with a section that is not a table or is empty (ConfigError).
# st.cache_data does not cache an exception, so a fixed file works on the next page load.
CONFIG_ERRORS = (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, KeyError, ConfigError)
try:
    models = get_models()
    default = get_default_model()
except CONFIG_ERRORS as e:
    log_once(logging.ERROR, f"Could not use config.toml: {type(e).__name__}: {hide_keys(str(e))}")
    st.error("The app is not available right now.\n\n"
             "There is a problem with its settings. Please try again later.")
    st.stop()


# ---------- sidebar ----------

with st.sidebar:
    st.header("Settings")

    keys = list(models)
    model_key = st.selectbox(
        "Model",
        options=keys,
        index=keys.index(default) if default in keys else 0,
        format_func=lambda k: models[k],
        help="All models get the same tools and instructions. Only the model changes.",
    )

    if st.button("New chat"):
        st.session_state.messages = []
        st.rerun()

    st.divider()
    st.subheader("Tables you can ask about")
    try:
        tables = get_tables()
    except TablesUnavailable:
        # The tool's error text holds the file path, so only the error type is logged.
        log_once(logging.ERROR, "Could not load the table list: "
                 f"database error={database_error_type() or 'none (the database opens)'}")
        tables = []
    if tables:
        st.markdown("\n".join(f"- {t}" for t in tables))
    else:
        st.warning("Could not load the table list.")

    st.divider()
    st.caption("Read-only: the assistant can look at the data, but it can never change it.")
    st.caption("Data: the Northwind sample database (orders from July 2012 to October 2023).")


# ---------- main area ----------

st.title("📊 Northwind Data Assistant")
st.caption(
    "Ask a question about sales in plain words. The assistant writes the SQL, "
    "runs it, and shows you the result. "
    "If the app was asleep, the first load can take up to a minute."
)

st.write("**Try a question:**")
clicked = None
for col, (label, question_text) in zip(st.columns(len(EXAMPLES)), EXAMPLES, strict=True):
    if col.button(label, help=question_text):
        clicked = question_text

for i, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            show_answer(msg, i)

question = st.chat_input("Ask a question about the data...") or clicked

if question:
    # Earlier messages for context (spec section 4): a failed answer is left out together with its question.
    history = build_history(st.session_state.messages)

    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        # One live line, replaced by each progress message (an st.status inside st.empty).
        progress_line = st.empty()
        progress_line.status(PROGRESS_THINKING)

        def show_progress(text: str) -> None:
            """Replace the live line with the agent's latest progress message."""
            progress_line.status(text)

        reply = run_agent(question, history, model_key, on_progress=show_progress)
        progress_line.empty()  # gone before the answer is drawn
        st.session_state.messages.append(reply)
        show_answer(reply, len(st.session_state.messages) - 1)