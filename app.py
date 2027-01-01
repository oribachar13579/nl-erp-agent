"""Streamlit web app for the Northwind data agent.

Run locally:  streamlit run app.py
"""

import itertools
import json
import logging
import math
import os
import re
import threading
import tomllib
import traceback
from collections.abc import Callable
from functools import partial

import pandas as pd
import streamlit as st
from pandas.io.formats.style import Styler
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
AVATARS = {"user": ":material/person:", "assistant": ":material/smart_toy:"}
TABLE_ERROR = "The result table could not be displayed."  # shown instead of a table that fails to draw

EXAMPLES = [
    ("Top 5 customers (last year)", "Who are the top 5 customers by revenue in the last year?"),
    ("Products to reorder",
     "Which active (not discontinued) products are currently below their reorder level?"),
    ("Revenue drop in 2022",
     "Revenue fell from 2021 to 2022. Which product category contributed most to the drop, "
     "and by how much?"),
    ("Profit per product?", "What is the profit margin for each product?"),
]
CARDS_PER_ROW = 2  # two cards side by side leave room for the full question; phones show one

# What the main tables hold, in simple words. The other tables are only listed by name.
TABLE_HINTS = {
    "Orders": "Who ordered, when, and when it shipped",
    "Order Details": "Products, quantities, prices, discounts",
    "Products": "Stock, reorder level, category, supplier",
    "Customers": "Company, contact, city, country",
    "Employees": "Who handled each order",
}

RETRY_STATUSES = {"rate_limit", "error"}  # not max_steps: the same question would stop again
MAX_DECIMALS = 2  # digits after the point in the table; the CSV keeps the full value
MIN_CHART_ROWS = 2  # one bar compares nothing
MAX_CHART_ROWS = 20  # more bars than this are too thin to read next to their names

# Column names whose numbers are labels, not amounts, so they get no thousands comma.
# The Hebrew words are here because the model may name the columns in the user's language.
YEAR_NAME = re.compile(r"year|שנה", re.IGNORECASE)
FIRST_YEAR, LAST_YEAR = 1900, 2100  # other values in "Revenue last year" are amounts, not years
# "ID" as a word: ID, order_id, Order IDs, or at the end of OrderID. Not "Paid" or "UNPAID".
ID_NAME = re.compile(r"(?<![A-Za-z])ids?(?![A-Za-z])|(?-i:(?<=[a-z])I[Dd]s?(?![a-z]))|מזהה",
                     re.IGNORECASE)
UNESCAPED_DOLLAR = re.compile(r"(?<!\\)\$")  # a $ that markdown could read as a formula mark


# ---------- page setup ----------

SIDEBAR_WIDTH_PX = 340  # a little wider than the default (300), so long model names are not cut

st.set_page_config(page_title="Northwind Data Assistant", page_icon="📊", layout="centered",
                   initial_sidebar_state=SIDEBAR_WIDTH_PX)

# 1. Hebrew (or any right-to-left language) is shown right-to-left automatically, in the chat
#    and while typing.
# 2. Small notes: the default opacity (0.6) gives a contrast below 4.5.
# 3. Example cards: the whole card is clickable (the button's ::after covers it) and shows the
#    keyboard focus. Without this CSS the cards still work: the button is just smaller.
st.markdown(
    """
    <style>
    [data-testid="stChatMessage"] p,
    [data-testid="stChatMessage"] li,
    [data-testid="stChatInput"] textarea {
        unicode-bidi: plaintext;
        text-align: start;
    }
    [data-testid="stCaptionContainer"] { opacity: 0.9; }
    [class*="st-key-card_"] { position: relative; }
    [class*="st-key-card_"]:hover { border-color: currentColor; }
    [class*="st-key-card_"]:has(button:focus-visible) { outline: 2px solid currentColor; }
    [class*="st-key-card_"] button {
        border: none;
        background: none;
        padding: 0;
        min-height: 0;
        justify-content: flex-start;
        text-align: start;
        position: static;
    }
    [class*="st-key-card_"] [data-testid="stElementContainer"]:has(button) { position: static; }
    [class*="st-key-card_"] button p { font-weight: 600; }
    [class*="st-key-card_"] button::after { content: ""; position: absolute; inset: 0; z-index: 1; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- cached data ----------

@st.cache_data(show_spinner=False)  # its text is a function name, not for the user
def get_models() -> dict:
    return available_models()


@st.cache_data(show_spinner=False)  # its text is a function name, not for the user
def get_default_model() -> str:
    default = config_table(load_config(), "agent")["default_model"]  # read even with MODEL_NAME
    return os.getenv("MODEL_NAME") or default


class TablesUnavailable(Exception):
    """list_tables returned an error. Raised, not returned, so st.cache_data does not keep it."""


@st.cache_data(show_spinner=False)  # its text is a function name, not for the user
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


def plain_dollars(text: str) -> str:
    """Escape $ so that markdown shows it as a dollar sign, not as the start of a formula."""
    return UNESCAPED_DOLLAR.sub(r"\\$", text)


def count_text(count: int, noun: str) -> str:
    """A count with its noun: '1 step', '2 steps'."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def format_number(value: float, thousands: bool = True) -> str:
    """A number as shown in the table: '9,240,180.4', or '10248' without thousands commas."""
    if pd.isna(value):
        return ""
    if math.isinf(value):  # SQLite can return infinity, and int() fails on it
        return str(value)
    if value == int(value):  # whole numbers directly, so big ones lose no digits
        return f"{int(value):,}" if thousands else str(int(value))
    text = f"{value:,.{MAX_DECIMALS}f}" if thousands else f"{value:.{MAX_DECIMALS}f}"
    text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def is_label_column(name: str, values: pd.Series) -> bool:
    """True for a column of IDs or years: its numbers are names, not amounts."""
    if ID_NAME.search(name):
        return True
    known = values.dropna()
    return bool(YEAR_NAME.search(name)
                and known.between(FIRST_YEAR, LAST_YEAR).all() and (known % 1 == 0).all())


def format_table(df: pd.DataFrame) -> Styler:
    """The table with readable numbers. Only the display changes: sorting still uses the values."""
    formats = {
        column: partial(format_number, thousands=not is_label_column(str(column), df[column]))
        for column in df.select_dtypes("number")
    }
    return df.style.format(formats, na_rep="")


def chat_message(role: str):
    """A chat message box with the icon of this role."""
    return st.chat_message(role, avatar=AVATARS[role])


def ask_question(question: str) -> None:
    """Button callback: ask this question in the next run."""
    st.session_state.next_question = question


def ask_typed_question(key: str) -> None:
    """Chat box callback: ask the text that was typed in the box with this key."""
    text = st.session_state[key]
    if text.strip():  # only spaces: nothing to ask, so no model request is wasted
        ask_question(text)


def show_chat_box(key: str) -> None:
    """The box for typing a question."""
    st.chat_input("Ask a question about the data...", key=key,
                  on_submit=ask_typed_question, args=(key,))


def ask_last_again() -> None:
    """Button callback: remove the last question (and its failed answer) and ask it again."""
    messages = st.session_state.messages
    if messages[-1]["role"] == "assistant":
        messages.pop()
    ask_question(messages.pop()["content"])


def show_try_again() -> None:
    """The button that asks the last question again, with the model that is selected now."""
    st.button("Try again", key="try_again", on_click=ask_last_again)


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


def chart_columns(df: pd.DataFrame) -> tuple[str, str] | None:
    """The (names, amounts) columns of a table that fits a simple bar chart, else None."""
    if not MIN_CHART_ROWS <= len(df) <= MAX_CHART_ROWS:
        return None
    columns = [c for c in df.columns if not ID_NAME.search(str(c))]
    numbers = set(df[columns].select_dtypes("number"))
    amounts = [c for c in columns if c in numbers and not is_label_column(str(c), df[c])]
    names = [c for c in columns if c not in amounts]
    if len(names) != 1 or len(amounts) != 1:
        return None  # two amounts may have different units, and two names need more than one bar
    name, amount = names[0], amounts[0]
    if df[name].isna().any() or df[name].astype(str).duplicated().any():
        return None  # bars with the same name would be added together, e.g. the two customers "IT"
    if not df[amount].map(math.isfinite).all():
        return None
    return name, amount


def show_chart(df: pd.DataFrame) -> None:
    """Draw a simple bar chart of the result table, if it fits one."""
    columns = chart_columns(df)
    if columns is None:
        return
    name, amount = columns
    # Fixed column names: a dot or a bracket in the model's names has a meaning in the chart library.
    bars = pd.DataFrame({"name": df[name].astype(str), "amount": df[amount]})
    try:
        st.bar_chart(bars, x="name", y="amount", x_label=str(name), y_label=str(amount),
                     horizontal=True, sort=False,  # horizontal: long names stay readable
                     color="primary")  # the theme color, for light and dark mode
    except Exception as e:  # the chart is an extra, so it must never hide the answer
        log_once(logging.WARNING, f"Could not draw the chart: {type(e).__name__}")


def show_table(data: dict, index: int) -> None:
    """Draw the result table with its notes, the chart and the CSV download."""
    if not data["rows"]:
        st.caption("No matching rows were found.")
        return
    df = pd.DataFrame(data["rows"], columns=unique_columns(data["columns"]))
    try:
        st.dataframe(format_table(df), hide_index=True, placeholder="")
    except StreamlitDataframeConversionError as e:  # e.g. an integer too big for the table
        # Type only: the message can quote the data. Drawn again on every rerun, so log once.
        log_once(logging.WARNING, f"Could not draw the result table: {type(e).__name__}")
        st.warning(TABLE_ERROR)
    if data.get("truncated"):
        st.caption("Showing the first 50 rows only.")
        st.caption("The CSV file has the same 50 rows.")
    else:
        show_chart(df)
    st.download_button(
        "Download CSV",
        data=df.to_csv(index=False).encode("utf-8-sig"),  # utf-8-sig: opens well in Excel
        file_name="northwind_result.csv",
        mime="text/csv",
        key=f"csv_{index}",
        on_click="ignore",  # no rerun: it would stop a question that is still running
    )


def show_answer(msg: dict, index: int, is_last: bool):
    """Draw one assistant message: text, result table, SQL, agent steps."""
    status = msg["status"]
    text = plain_dollars(msg["content"])
    if status == "answer":
        st.markdown(text)
    elif status == "rate_limit":
        st.warning(text, icon="⏳")
    elif status == "max_steps":
        st.warning(text)
    else:
        st.error(text)
    if status in RETRY_STATUSES:
        try_again_place = st.empty()  # always there, so no old button stays while loading
        if is_last:
            with try_again_place:
                show_try_again()

    data = last_query_result(msg["steps"])
    if data and status == "answer":  # after a failure the last table is not the answer
        show_table(data, index)

    if data:
        with st.expander("SQL that ran"):
            st.code(data["sql"], language="sql")

    if msg["steps"]:
        with st.expander(f"How the agent found the answer ({count_text(len(msg['steps']), 'step')})"):
            for n, step in enumerate(msg["steps"], start=1):
                st.markdown(f"**Step {n}: `{step['tool']}`**")
                st.caption("Input")
                show_value(step["arguments"], expanded=True)
                st.caption("Output")
                show_value(parse_json(step["result"]), expanded=False)

    label = get_models().get(msg["model"], msg["model"])
    st.caption(f"{label} · {count_text(msg['requests'], 'model request')} · {msg['elapsed']} s")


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
    if st.button("New chat", width="stretch"):
        st.session_state.messages = []
        st.rerun()

    keys = list(models)
    model_key = st.selectbox(
        "Model",
        options=keys,
        index=keys.index(default) if default in keys else 0,
        format_func=lambda k: models[k],
        help="All models get the same tools and instructions. Only the model changes.",
    )

    st.subheader("What you can ask about")
    try:
        tables = get_tables()
    except TablesUnavailable:
        # The tool's error text holds the file path, so only the error type is logged.
        log_once(logging.ERROR, "Could not load the table list: "
                 f"database error={database_error_type() or 'none (the database opens)'}")
        tables = []
    if tables:
        for table, hint in TABLE_HINTS.items():
            if table in tables:
                st.markdown(f"**{table}**  \n{hint}")
        with st.expander(f"Show all {len(tables)} tables"):
            st.markdown("\n".join(f"- {t}" for t in tables))
    else:
        st.warning("Could not load the table list.")

    st.caption("Read-only: the assistant can look at the data, but it can never change it.")
    st.caption("Data: the Northwind sample database (orders from July 2012 to October 2023).")


# ---------- main area ----------

def show_opening_screen() -> None:
    """What a new user sees: what the app does, example questions and two notes."""
    st.header("What would you like to know about your sales?")
    st.write("Ask in plain words, in English or Hebrew. The assistant writes the SQL, "
             "runs it, and shows you the result.")
    with st.container():  # inside a container the box stays here, not at the bottom of the page
        show_chat_box("first_question")
    st.subheader("Try one of these")
    for first in range(0, len(EXAMPLES), CARDS_PER_ROW):
        columns = st.columns(CARDS_PER_ROW)
        row = EXAMPLES[first:first + CARDS_PER_ROW]
        for n, (label, question_text) in enumerate(row):
            # The key becomes the CSS class st-key-card_..., used in the page setup above.
            with columns[n].container(border=True, height="stretch", gap="xsmall",
                                      key=f"card_{first + n}"):
                st.button(label, on_click=ask_question, args=(question_text,))
                st.write(question_text)
    st.caption("Please do not enter personal information.")
    st.caption("If the app was asleep, the first load can take up to a minute.")


st.title("Northwind Data Assistant")

# Set by the callbacks of the chat box, the cards and "Try again". Callbacks run before the page
# is drawn, so the opening screen and old "Try again" buttons are gone while the agent works.
question = st.session_state.pop("next_question", None)

# While the agent works, the browser still shows what the last run drew in a place that this run
# has not used yet. So a part that can disappear has its own st.empty(): it clears the old one.
opening = st.empty()
if st.session_state.messages or question:
    show_chat_box("next_message")  # Streamlit keeps it at the bottom and scrolls the chat down
else:
    # A box at the bottom would scroll this page down too, and hide the title on small screens.
    with opening.container():
        show_opening_screen()

last_index = len(st.session_state.messages) - 1
for i, msg in enumerate(st.session_state.messages):
    is_last = i == last_index and not question
    with chat_message(msg["role"]):
        if msg["role"] == "assistant":
            with st.container():  # one box, like `body` below, so a new run can clear it at once
                show_answer(msg, i, is_last)
            continue
        st.markdown(plain_dollars(msg["content"]))
    # A question without an answer: the user changed something while the agent was working.
    if i == last_index or st.session_state.messages[i + 1]["role"] == "user":
        with chat_message("assistant"), st.container():
            st.warning("This question was stopped before it was answered.")
            try_again_place = st.empty()
            if is_last:
                with try_again_place:
                    show_try_again()

if question:
    # Earlier messages for context (spec section 4): a failed answer is left out together with its question.
    history = build_history(st.session_state.messages)

    st.session_state.messages.append({"role": "user", "content": question})
    with chat_message("user"):
        st.markdown(plain_dollars(question))

    with chat_message("assistant"):
        # One place for the live line and then the answer. It starts empty, so after "Try again"
        # the failed answer that was here is gone while the agent works.
        body = st.empty()
        body.status(PROGRESS_THINKING)

        def show_progress(text: str) -> None:
            """Replace the live line with the agent's latest progress message."""
            body.status(text)

        reply = run_agent(question, history, model_key, on_progress=show_progress)
        st.session_state.messages.append(reply)
        with body.container():  # replaces the live line
            show_answer(reply, len(st.session_state.messages) - 1, is_last=True)
