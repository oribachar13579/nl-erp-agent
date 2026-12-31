"""Tests for the Streamlit UI in app.py, using streamlit.testing.v1.AppTest.

No real model calls and no network: the Agent class that app.py imports is
replaced (monkeypatch) by a fake that returns prepared AgentResult objects (a stub)
and records every question and history it gets (a spy).

The expected values come from the spec, not from running the code.

Run with: pytest
"""

import contextlib
import copy
import importlib
import json
import logging
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
import streamlit as st
from openai import APIConnectionError, BadRequestError
from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df
from streamlit.delta_generator import DeltaGenerator
from streamlit.runtime.secrets import Secrets
from streamlit.testing.v1 import AppTest

import agent.agent
import agent.tools
from agent.agent import Agent as RealAgent
from agent.agent import AgentResult

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")
APP_TIMEOUT_SEC = 30  # the first run imports pandas and streamlit, which can be slow

TITLE = "Northwind Data Assistant"
DEFAULT_MODEL = "nemotron-ultra-nvidia"  # default_model in config.toml
MODEL_LABELS = [  # labels of the 2 models in config.toml, in file order
    "Nemotron 3 Ultra (NVIDIA)",
    "Nemotron 3.5 Lightning (NVIDIA)",
]
EXAMPLES = [  # (button label, full question it sends)
    ("Top 5 customers (last year)", "Who are the top 5 customers by revenue in the last year?"),
    ("Products to reorder",
     "Which active (not discontinued) products are currently below their reorder level?"),
    ("Revenue drop in 2022",
     "Revenue fell from 2021 to 2022. Which product category contributed most to the drop, "
     "and by how much?"),
    ("Profit per product?", "What is the profit margin for each product?"),
]
HISTORY_LIMIT = 6  # spec: at most 6 earlier messages go to the agent
START_ERROR = "Something went wrong while starting the assistant"


# ---------- fake agent results ----------

def query_step(columns: list, rows: list, truncated: bool = False,
               sql: str = "SELECT 1") -> dict:
    """A run_select_query step shaped like the real tool output."""
    result = {"sql": sql, "columns": columns, "rows": rows,
              "row_count": len(rows), "truncated": truncated}
    return {"tool": "run_select_query", "arguments": {"sql": sql}, "result": json.dumps(result)}


LIST_TABLES_STEP = {
    "tool": "list_tables", "arguments": {},
    "result": json.dumps({"tables": ["Orders", "Order Details"]}),
}
DESCRIBE_STEP = {
    "tool": "describe_table", "arguments": {"table": "Shippers"},
    "result": json.dumps({"table": "Shippers", "columns": []}),
}
SHIPPER_SQL = "SELECT ShipVia, COUNT(*) FROM Orders GROUP BY ShipVia"
SHIPPER_ROWS = [[1, 100], [2, 200]]


def make_result(answer: str = "Fake answer.", steps: list | None = None,
                reason: str = "answer", requests: int = 1,
                elapsed: float = 0.5) -> AgentResult:
    """A prepared AgentResult for the fake agent to return."""
    return AgentResult(answer=answer, steps=steps or [], requests=requests,
                       stopped_reason=reason, model=DEFAULT_MODEL, elapsed_sec=elapsed)


# ---------- fixtures ----------

@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Default model comes from config.toml, and no cached values leak between tests."""
    monkeypatch.delenv("MODEL_NAME", raising=False)
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture(autouse=True)
def clean_logged_warnings():
    """Forget which warnings were logged: in the app it is per process, here per test."""
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.fixture
def fake_agent(monkeypatch):
    """Install a fake Agent returning the given results in order; returns the list of calls."""
    def install(*results: AgentResult) -> list:
        calls: list = []
        queue = list(results) or [make_result()]

        class FakeAgent:
            def __init__(self, model_key=None, config=None):
                self.model_key = model_key

            def ask(self, question, history=None, on_progress=None):
                calls.append({"question": question, "history": copy.deepcopy(history),
                              "model_key": self.model_key})
                return queue[min(len(calls) - 1, len(queue) - 1)]

        monkeypatch.setattr(agent.agent, "Agent", FakeAgent)
        return calls

    return install


def start_app() -> AppTest:
    """Load and run app.py once."""
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    at.run()
    return at


def ask(at: AppTest, question: str) -> None:
    """Type a question in the chat box and run the app."""
    at.chat_input[0].set_value(question).run()


def page_texts(at: AppTest) -> list[str]:
    """All visible text values on the page (main area and sidebar)."""
    texts = []
    for kind in ("title", "header", "subheader", "markdown", "caption",
                 "error", "warning", "info", "success", "code"):
        texts += [str(el.value) for el in at.get(kind)]
    return texts


def assert_no_traceback(at: AppTest) -> None:
    """No exception element, and no 'Traceback' text anywhere on the page."""
    assert not at.exception
    assert not any("Traceback" in t for t in page_texts(at))


def expander_labels(at: AppTest) -> list[str]:
    return [e.label for e in at.expander]


def download_labels(at: AppTest) -> list[str]:
    return [el.proto.label for el in at.get("download_button")]


# ---------- 1-4: page on start ----------

def test_app_starts_with_title(fake_agent):
    fake_agent()
    at = start_app()
    assert not at.exception
    assert TITLE in at.title[0].value


def test_model_selector_has_config_models_and_default(fake_agent):
    fake_agent()
    at = start_app()
    box = at.sidebar.selectbox[0]
    assert list(box.options) == MODEL_LABELS
    assert box.value == DEFAULT_MODEL


def test_sidebar_lists_tables(fake_agent):
    fake_agent()
    at = start_app()
    sidebar_text = "\n".join(m.value for m in at.sidebar.markdown)
    lines = [line.strip() for line in sidebar_text.splitlines()]
    assert "- Orders" in lines
    assert "- Order Details" in lines


def test_sidebar_warns_when_tables_cannot_be_loaded(fake_agent, monkeypatch):
    # list_tables returns {"error": ...}, for example when the database file is missing.
    fake_agent()
    monkeypatch.setattr(agent.tools, "list_tables", lambda: json.dumps({"error": "no database"}))
    at = start_app()
    assert_no_traceback(at)
    assert [w.value for w in at.sidebar.warning] == ["Could not load the table list."]


def test_four_example_buttons(fake_agent):
    fake_agent()
    at = start_app()
    assert [b.label for b in at.main.button] == [label for label, _ in EXAMPLES]


# ---------- 5-9: showing an answer ----------

def test_answer_with_query_shows_table_csv_sql_steps_caption(fake_agent):
    steps = [LIST_TABLES_STEP, DESCRIBE_STEP,
             query_step(["ShipVia", "Orders"], SHIPPER_ROWS, sql=SHIPPER_SQL)]
    fake_agent(make_result("Shipper 2 shipped the most orders.", steps,
                           requests=4, elapsed=1.5))
    at = start_app()
    ask(at, "How many orders did each shipper ship?")

    assert not at.exception
    assert any("Shipper 2 shipped the most orders." in m.value for m in at.markdown)
    assert len(at.dataframe) == 1
    assert at.dataframe[0].value.values.tolist() == SHIPPER_ROWS
    assert "Download CSV" in download_labels(at)
    assert "SQL that ran" in expander_labels(at)
    assert "How the agent found the answer (3 steps)" in expander_labels(at)
    assert any("4 model requests" in c.value and "1.5 s" in c.value for c in at.caption)


def test_truncated_result_shows_caption(fake_agent):
    steps = [query_step(["ShipVia", "Orders"], SHIPPER_ROWS, truncated=True)]
    fake_agent(make_result(steps=steps))
    at = start_app()
    ask(at, "Show all orders")
    assert "Showing the first 50 rows only." in [c.value for c in at.caption]


def test_duplicate_column_names_are_made_unique(fake_agent):
    steps = [query_step(["Name", "Name"], [["Alice", "Bob"]])]
    fake_agent(make_result(steps=steps))
    at = start_app()
    ask(at, "Customers and their contacts")
    assert list(at.dataframe[0].value.columns) == ["Name", "Name_2"]


@pytest.mark.parametrize("reason, kind", [
    ("rate_limit", "warning"),
    ("max_steps", "warning"),
    ("error", "error"),
])
def test_failed_answer_is_shown_as_warning_or_error(fake_agent, reason, kind):
    message = f"Fake {reason} message."
    fake_agent(make_result(message, reason=reason))
    at = start_app()
    ask(at, "Any question")
    assert [el.value for el in at.get(kind)] == [message]
    assert_no_traceback(at)


def test_answer_without_query_has_no_table_and_no_sql(fake_agent):
    fake_agent(make_result("There are 14 tables.", [LIST_TABLES_STEP]))
    at = start_app()
    ask(at, "How many tables are there?")
    assert len(at.dataframe) == 0
    assert "SQL that ran" not in expander_labels(at)


# ---------- 10-13: what the agent receives, new chat, start error ----------

@pytest.mark.parametrize("label, question", EXAMPLES)
def test_example_button_sends_full_question(fake_agent, label, question):
    calls = fake_agent()
    at = start_app()
    button = next(b for b in at.main.button if b.label == label)
    button.click().run()
    assert len(calls) == 1
    assert calls[0]["question"] == question


def test_new_chat_clears_conversation(fake_agent):
    fake_agent()
    at = start_app()
    ask(at, "First question")
    assert len(at.chat_message) == 2  # the question and the answer

    next(b for b in at.sidebar.button if b.label == "New chat").click().run()
    assert len(at.chat_message) == 0
    assert at.session_state["messages"] == []


def test_history_leaves_out_failed_answers_and_has_at_most_6(fake_agent):
    results = [
        make_result("a1"),
        make_result("a2 failed", reason="rate_limit"),
        make_result("a3"),
        make_result("a4 failed", reason="error"),
        make_result("a5"),
        make_result("a6"),
        make_result("a7"),
    ]
    calls = fake_agent(*results)
    at = start_app()
    for n in range(1, len(results) + 1):
        ask(at, f"u{n}")
    assert len(calls) == len(results)

    def user(text):
        return {"role": "user", "content": text}

    def bot(text):
        return {"role": "assistant", "content": text}

    # When u3 was asked: the failed a2 is left out together with its question u2.
    assert calls[2]["history"] == [user("u1"), bot("a1")]

    # When u7 was asked: only successful pairs, the most recent 6 messages.
    last = calls[6]["history"]
    assert len(last) == HISTORY_LIMIT
    assert last == [user("u3"), bot("a3"), user("u5"), bot("a5"), user("u6"), bot("a6")]

    for call in calls:
        assert len(call["history"]) <= HISTORY_LIMIT
        contents = [m["content"] for m in call["history"]]
        assert "a2 failed" not in contents
        assert "a4 failed" not in contents


def test_agent_constructor_error_shows_friendly_message(monkeypatch):
    class BrokenAgent:
        def __init__(self, model_key=None, config=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(agent.agent, "Agent", BrokenAgent)
    at = start_app()
    ask(at, "Any question")
    assert any(START_ERROR in el.value for el in at.error)
    assert_no_traceback(at)
    assert not any("boom" in t for t in page_texts(at))


# ---------- 14: helper functions ----------

@pytest.fixture(scope="module")
def app_module():
    """Import app.py as a module (Streamlit bare mode, no UI) to reach its helpers."""
    return importlib.import_module("app")


@pytest.mark.parametrize("columns, expected", [
    (["Name", "Name"], ["Name", "Name_2"]),
    (["Name", "Name", "Name"], ["Name", "Name_2", "Name_3"]),
    (["A", "B", "A"], ["A", "B", "A_2"]),
    (["A", "B"], ["A", "B"]),
    ([], []),
])
def test_unique_columns(app_module, columns, expected):
    assert app_module.unique_columns(columns) == expected


def test_last_query_result_picks_last_successful_query(app_module):
    first = query_step(["x"], [[1]], sql="SELECT 1")
    second = query_step(["y"], [[2]], sql="SELECT 2")
    failed = {"tool": "run_select_query", "arguments": {"sql": "DELETE"},
              "result": json.dumps({"error": "Only SELECT queries are allowed."})}
    data = app_module.last_query_result([LIST_TABLES_STEP, first, second, failed])
    assert data["sql"] == "SELECT 2"
    assert data["rows"] == [[2]]


@pytest.mark.parametrize("steps", [[], [LIST_TABLES_STEP, DESCRIBE_STEP]])
def test_last_query_result_none_without_query(app_module, steps):
    assert app_module.last_query_result(steps) is None


def test_last_query_result_none_when_only_failed_queries(app_module):
    failed = {"tool": "run_select_query", "arguments": {"sql": "DROP"},
              "result": json.dumps({"error": "not allowed"})}
    assert app_module.last_query_result([failed]) is None


@pytest.mark.parametrize("text, expected", [
    ('{"a": 1}', {"a": 1}),
    ("[1, 2]", [1, 2]),
    ("not json", "not json"),
    (None, None),
])
def test_parse_json(app_module, text, expected):
    assert app_module.parse_json(text) == expected


# ---------- 15: build_history (spec section 4) ----------

def user_msg(text: str) -> dict:
    """A user message as stored in st.session_state.messages."""
    return {"role": "user", "content": text}


def bot_msg(text: str, status: str = "answer") -> dict:
    """An assistant message as stored in the session (shaped like run_agent's output)."""
    return {"role": "assistant", "content": text, "status": status, "steps": [],
            "requests": 1, "elapsed": 0.5, "model": DEFAULT_MODEL}


def pairs(n: int) -> list:
    """n successful question/answer pairs: u1 a1 ... un an."""
    messages = []
    for i in range(1, n + 1):
        messages += [user_msg(f"u{i}"), bot_msg(f"a{i}")]
    return messages


def role_content(*texts: str) -> list:
    """Expected history: 'u..' texts are user messages, 'a..' texts are assistant ones."""
    return [{"role": "user" if t.startswith("u") else "assistant", "content": t}
            for t in texts]


MIXED_MESSAGES = [  # u2 and u4 got failed answers
    user_msg("u1"), bot_msg("a1"),
    user_msg("u2"), bot_msg("a2 failed", status="rate_limit"),
    user_msg("u3"), bot_msg("a3"),
    user_msg("u4"), bot_msg("a4 failed", status="error"),
    user_msg("u5"), bot_msg("a5"),
    user_msg("u6"), bot_msg("a6"),
]
ONE_FAILED_MESSAGES = [  # u2 got a failed answer
    user_msg("u1"), bot_msg("a1"),
    user_msg("u2"), bot_msg("a2 failed", status="error"),
    user_msg("u3"), bot_msg("a3"),
    user_msg("u4"), bot_msg("a4"),
]


def test_build_history_r1_short_chat_kept(app_module):
    result = app_module.build_history(pairs(2))
    assert result == role_content("u1", "a1", "u2", "a2")


def test_build_history_r2_keeps_last_6(app_module):
    result = app_module.build_history(pairs(5))
    assert result == role_content("u3", "a3", "u4", "a4", "u5", "a5")


def test_build_history_b1_exactly_3_pairs(app_module):
    result = app_module.build_history(pairs(3))
    assert result == role_content("u1", "a1", "u2", "a2", "u3", "a3")


def test_build_history_b2_failed_pair_left_out(app_module):
    result = app_module.build_history(ONE_FAILED_MESSAGES)
    assert result == role_content("u1", "a1", "u3", "a3", "u4", "a4")


def test_build_history_b3_odd_limit_starts_with_user(app_module):
    result = app_module.build_history(pairs(3), limit=5)
    assert result == role_content("u2", "a2", "u3", "a3")


def test_build_history_b4_zero_limit_returns_empty(app_module):
    # [-0:] would return the whole list, so limit=0 must be handled on purpose.
    assert app_module.build_history(pairs(3), limit=0) == []


def test_build_history_e1_empty(app_module):
    assert app_module.build_history([]) == []


def test_build_history_e2_question_without_answer(app_module):
    assert app_module.build_history([user_msg("u1")]) == []


def test_build_history_e3_all_answers_failed(app_module):
    messages = [user_msg("u1"), bot_msg("x1", status="rate_limit"),
                user_msg("u2"), bot_msg("x2", status="max_steps"),
                user_msg("u3"), bot_msg("x3", status="error")]
    assert app_module.build_history(messages) == []


def test_build_history_i1_missing_status_counts_as_failed(app_module):
    messages = [user_msg("u1"), bot_msg("a1"),
                user_msg("u2"), {"role": "assistant", "content": "no status"}]
    assert app_module.build_history(messages) == role_content("u1", "a1")


def test_build_history_i4_two_assistants_in_a_row_are_not_a_pair(app_module):
    # A broken session (assistant, assistant) must not turn an answer into a "question".
    messages = [bot_msg("a0"), bot_msg("a1"), user_msg("u2"), bot_msg("a2")]
    assert app_module.build_history(messages) == role_content("u2", "a2")


def test_build_history_i2_only_role_and_content(app_module):
    result = app_module.build_history(pairs(2))
    assert result
    assert all(set(m) == {"role", "content"} for m in result)


def test_build_history_i3_input_unchanged(app_module):
    messages = copy.deepcopy(MIXED_MESSAGES)
    app_module.build_history(messages)
    assert messages == MIXED_MESSAGES


@pytest.mark.parametrize("reason", ["rate_limit", "max_steps", "error"])
def test_build_history_br1_any_failure_drops_pair(app_module, reason):
    messages = [user_msg("u1"), bot_msg("a1"),
                user_msg("u2"), bot_msg("a2 failed", status=reason),
                user_msg("u3"), bot_msg("a3")]
    assert app_module.build_history(messages) == role_content("u1", "a1", "u3", "a3")


def test_build_history_br2_roles_alternate(app_module):
    roles = [m["role"] for m in app_module.build_history(MIXED_MESSAGES)]
    assert roles
    assert all(a != b for a, b in zip(roles, roles[1:], strict=False))


def test_build_history_br3_starts_with_user_ends_with_assistant(app_module):
    result = app_module.build_history(ONE_FAILED_MESSAGES)
    assert result[0]["role"] == "user"
    assert result[-1]["role"] == "assistant"


# ---------- 16: logging of failures and secrets (spec section 4) ----------

APP_LOGGER = "northwind.app"  # the app's logger name (CLAUDE.md, Code conventions)
FAKE_KEY = "nvapi-test-0123456789abcdef"  # a made-up key, never a real one
MASKED = "bad key ***"  # what "bad key <FAKE_KEY>" must look like in the log
FAILED_ANSWER = "Fake failed answer for the user."
PRIVATE_QUESTION = "What did Maria Anders (maria.anders@example.com) order?"  # personal data
TEST_VAR = "NW_TEST_SECRET"  # environment variables used only by these tests
TEST_NUMBER_VAR = "NW_TEST_NUMBER"
SUBPROCESS_TIMEOUT_SEC = 120  # a new Python process imports pandas and streamlit; slow on Windows


@pytest.fixture
def app_logs(caplog):
    """Return a function that gives only the records of the app's logger."""
    caplog.set_level(logging.WARNING, logger=APP_LOGGER)
    return lambda: [r for r in caplog.records if r.name == APP_LOGGER]


def fresh_env(monkeypatch, *names: str) -> None:
    """Remove the variables now, and again at teardown even if the code under test set them."""
    for name in names:
        monkeypatch.setenv(name, "placeholder")  # records the original state for undo
        monkeypatch.delenv(name)


def install_agent(monkeypatch, app_module, result=None, error=None) -> None:
    """Replace Agent in app.py: it returns `result`, or raises `error` when created."""
    class FakeAgent:
        def __init__(self, model_key=None, config=None):
            if error is not None:
                raise error

        def ask(self, question, history=None, on_progress=None):
            return result

    monkeypatch.setattr(app_module, "Agent", FakeAgent)


def failed_result(reason: str, error: str | None, requests: int = 3) -> AgentResult:
    """An AgentResult for an answer that did not succeed."""
    return AgentResult(answer=FAILED_ANSWER, requests=requests, stopped_reason=reason,
                       error=error, model=DEFAULT_MODEL, elapsed_sec=0.5)


def run_failure(monkeypatch, app_module, case: str, error_text: str,
                question: str = "Any question") -> dict:
    """Run run_agent so it fails: 'failed answer' (result.error) or 'crash' (exception)."""
    if case == "failed answer":
        install_agent(monkeypatch, app_module, result=failed_result("error", error_text))
    else:
        install_agent(monkeypatch, app_module, error=RuntimeError(error_text))
    return app_module.run_agent(question, [], DEFAULT_MODEL)


# --- run_agent ---

def test_log_r1_successful_answer_logs_nothing(app_module, monkeypatch, app_logs):
    install_agent(monkeypatch, app_module, result=make_result("All good."))
    reply = app_module.run_agent("Any question", [], DEFAULT_MODEL)
    assert reply["status"] == "answer"
    assert app_logs() == []


@pytest.mark.parametrize("reason", ["rate_limit", "error"])
def test_log_r2_failed_answer_one_warning(app_module, monkeypatch, app_logs, reason):
    error_text = "provider said: upstream failure 42"
    install_agent(monkeypatch, app_module, result=failed_result(reason, error_text))
    reply = app_module.run_agent("Any question", [], DEFAULT_MODEL)

    records = app_logs()
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    text = records[0].getMessage()
    assert reason in text
    assert DEFAULT_MODEL in text
    assert "requests=3" in text
    assert error_text in text
    assert reply["content"] == FAILED_ANSWER
    assert error_text not in reply["content"]


def test_log_e1_max_steps_without_error_one_warning(app_module, monkeypatch, app_logs):
    install_agent(monkeypatch, app_module, result=failed_result("max_steps", None))
    app_module.run_agent("Any question", [], DEFAULT_MODEL)
    records = app_logs()
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "max_steps" in records[0].getMessage()


def test_log_i1_exception_one_error_with_traceback(app_module, monkeypatch, app_logs):
    install_agent(monkeypatch, app_module, error=RuntimeError("boom"))
    reply = app_module.run_agent("Any question", [], DEFAULT_MODEL)

    records = app_logs()
    assert len(records) == 1
    assert records[0].levelno == logging.ERROR
    text = records[0].getMessage()
    assert "Traceback" in text
    assert "RuntimeError: boom" in text
    assert reply["content"].startswith(START_ERROR)
    assert "boom" not in reply["content"]


@pytest.mark.parametrize("case", ["failed answer", "crash"])
def test_log_br1_key_is_masked(app_module, monkeypatch, app_logs, case):
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    run_failure(monkeypatch, app_module, case, f"bad key {FAKE_KEY}")
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert MASKED in text
    assert FAKE_KEY not in text
    assert records[0].exc_info is None  # a traceback attached here would print the key unmasked


@pytest.mark.parametrize("case", ["failed answer", "crash"])
def test_log_br2_question_is_not_logged(app_module, monkeypatch, app_logs, case):
    run_failure(monkeypatch, app_module, case, "boom", question=PRIVATE_QUESTION)
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert PRIVATE_QUESTION not in text
    assert "maria.anders@example.com" not in text


def test_log_r3_warning_is_really_written_with_time_and_level():
    # A separate Python process: inside pytest the app's basicConfig does nothing,
    # because pytest installs its own log handlers first.
    result = subprocess.run(
        [sys.executable, "-c", "import app; app.logger.warning('hello log')"],
        cwd=Path(APP_PATH).parent, capture_output=True,
        encoding="utf-8", errors="replace", timeout=SUBPROCESS_TIMEOUT_SEC,
    )
    assert result.returncode == 0
    line = r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\S* WARNING northwind\.app: hello log$"
    assert re.search(line, result.stderr, re.MULTILINE)


# --- hide_keys ---

def test_hide_keys_b1_empty_key_leaves_text_unchanged(app_module, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    assert app_module.hide_keys("nothing secret here") == "nothing secret here"


def test_hide_keys_b2_longest_key_first(app_module, monkeypatch):
    # One key contains the other: the longer one must be masked whole, in either assignment.
    for nvidia, openrouter in [("fake-key", "fake-key-123"), ("fake-key-123", "fake-key")]:
        monkeypatch.setenv("NVIDIA_API_KEY", nvidia)
        monkeypatch.setenv("OPENROUTER_API_KEY", openrouter)
        assert app_module.hide_keys("bad key fake-key-123") == "bad key ***"


@pytest.mark.parametrize("stored", [
    f"  {FAKE_KEY}  ",  # spaces around the value, e.g. pasted into Streamlit Secrets
    f"{FAKE_KEY}\n",  # a newline at the end
    f"\t{FAKE_KEY}\r\n",  # tab and Windows line end
], ids=["spaces", "newline", "tab and CRLF"])
def test_hide_keys_b3_value_with_spaces_or_newline(app_module, monkeypatch, stored):
    # The provider and the error text use the key without the spaces around it.
    monkeypatch.setenv("NVIDIA_API_KEY", stored)
    assert app_module.hide_keys(f"bad key {FAKE_KEY}") == MASKED


def test_hide_keys_b4_value_of_only_spaces_leaves_text_unchanged(app_module, monkeypatch):
    # Stripped, this value is empty: masking "" would put *** between every character.
    monkeypatch.setenv("NVIDIA_API_KEY", "   ")
    assert app_module.hide_keys("nothing secret here") == "nothing secret here"


# --- the real agent, a provider error that quotes the questions, and the log ---

EARLIER_PRIVATE_QUESTION = "Show the phone number of Ana Trujillo"  # from the chat history
REAL_AGENT_KEY_ENV = "NW_TEST_AGENT_API_KEY"  # used only by this test, never a real key
REAL_AGENT_CONFIG = {  # the smallest config the real Agent accepts
    "agent": {"default_model": "fake", "max_steps": 2, "request_timeout_sec": 1,
              "max_retries_on_429": 0, "retry_wait_sec": 0, "temperature": 0},
    "providers": {"fake": {"base_url": "https://fake.test/v1", "api_key_env": REAL_AGENT_KEY_ENV}},
    "models": {"fake": {"label": "Fake", "provider": "fake", "model": "fake/model"}},
}


def test_log_br3_provider_error_quoting_questions_is_not_logged(app_module, monkeypatch,
                                                                app_logs):
    # Like a real HTTP 400: openai puts the whole body, with the quoted input, in the message.
    body = {"message": f"Bad input: {EARLIER_PRIVATE_QUESTION} | {PRIVATE_QUESTION}",
            "code": "invalid_request_error"}
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    error = BadRequestError(f"Error code: 400 - {body}",
                            response=httpx2.Response(400, request=request), body=body)

    def raise_error(**kwargs):
        raise error

    def make_agent(model_key=None, config=None):
        real = RealAgent(model_key="fake", config=REAL_AGENT_CONFIG)
        real.client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=raise_error)))
        return real

    monkeypatch.setenv(REAL_AGENT_KEY_ENV, "test-key")
    monkeypatch.setattr(app_module, "Agent", make_agent)
    history = [{"role": "user", "content": EARLIER_PRIVATE_QUESTION},
               {"role": "assistant", "content": "Here it is."}]
    reply = app_module.run_agent(PRIVATE_QUESTION, history, DEFAULT_MODEL)

    assert reply["status"] == "error"
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    for private in (PRIVATE_QUESTION, EARLIER_PRIVATE_QUESTION,
                    "maria.anders@example.com", "Ana Trujillo"):
        assert private not in text
    assert "400" in text  # the log is still useful


KEY_PART_1 = "nvapi-test-0123"  # a made-up key with a line break in the middle,
KEY_PART_2 = "456789abcdef"  # e.g. pasted badly into Streamlit Secrets
BROKEN_KEY = f"{KEY_PART_1}\n{KEY_PART_2}"


def test_log_br4_key_with_line_break_in_header_error_is_not_logged(app_module, monkeypatch,
                                                                   app_logs):
    # httpx refuses the header and quotes it with the line break escaped as \n,
    # so hide_keys() cannot find the key in the text.
    header = f"Bearer {BROKEN_KEY}".encode()
    request = httpx2.Request("POST", "https://fake.test/v1/chat/completions")
    try:
        try:
            raise httpx2.LocalProtocolError(f"Illegal header value {header!r}")
        except httpx2.LocalProtocolError as low:
            raise APIConnectionError(request=request) from low
    except APIConnectionError as e:
        error = e

    def raise_error(**kwargs):
        raise error

    def make_agent(model_key=None, config=None):
        real = RealAgent(model_key="fake", config=REAL_AGENT_CONFIG)
        real.client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=raise_error)))
        return real

    monkeypatch.setenv(REAL_AGENT_KEY_ENV, BROKEN_KEY)
    monkeypatch.setattr(app_module, "Agent", make_agent)
    reply = app_module.run_agent("Any question", [], DEFAULT_MODEL)

    assert reply["status"] == "error"
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert KEY_PART_1 not in text
    assert KEY_PART_2 not in text
    assert "LocalProtocolError" in text  # the log still says what kind of error it was


def test_log_br5_history_is_not_logged_when_agent_crashes(app_module, monkeypatch, app_logs):
    class CrashingAgent:
        def __init__(self, model_key=None, config=None):
            pass

        def ask(self, question, history=None, on_progress=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(app_module, "Agent", CrashingAgent)
    history = [{"role": "user", "content": EARLIER_PRIVATE_QUESTION},
               {"role": "assistant", "content": "Ana Trujillo: (5) 555-4729"}]
    reply = app_module.run_agent("Any question", history, DEFAULT_MODEL)

    assert reply["status"] == "error"
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert "RuntimeError: boom" in text
    assert EARLIER_PRIVATE_QUESTION not in text
    assert "Ana Trujillo" not in text
    assert "555-4729" not in text


# --- load_secrets ---

@pytest.fixture
def secrets_path(monkeypatch, tmp_path) -> Path:
    """Point Streamlit's secrets.files option to a file in tmp_path (not created here)."""
    path = tmp_path / "secrets.toml"
    real_get_option = st.config.get_option

    def fake_get_option(key, *args, **kwargs):
        if key == "secrets.files":
            return [str(path)]
        return real_get_option(key, *args, **kwargs)

    monkeypatch.setattr(st.config, "get_option", fake_get_option)
    return path


def test_secrets_r1_only_strings_are_copied(app_module, monkeypatch, app_logs):
    fresh_env(monkeypatch, TEST_NUMBER_VAR, TEST_VAR)
    app_module.load_secrets({TEST_NUMBER_VAR: 5, TEST_VAR: "from-secrets"})  # number first
    assert os.environ.get(TEST_VAR) == "from-secrets"
    assert TEST_NUMBER_VAR not in os.environ
    assert app_logs() == []


def test_secrets_r2_app_copies_secrets_on_start(fake_agent, monkeypatch):
    fake_agent()
    fresh_env(monkeypatch, TEST_VAR)
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    at.secrets[TEST_VAR] = "from-secrets"
    at.run()
    assert not at.exception
    assert os.environ.get(TEST_VAR) == "from-secrets"


def test_secrets_br1_existing_variable_not_overwritten(app_module, monkeypatch, app_logs):
    monkeypatch.setenv(TEST_VAR, "original")
    app_module.load_secrets({TEST_VAR: "from-secrets"})
    assert os.environ[TEST_VAR] == "original"
    assert app_logs() == []


def test_secrets_e1_no_file_logs_nothing(app_module, secrets_path, app_logs):
    assert not secrets_path.exists()
    app_module.load_secrets(Secrets())
    assert app_logs() == []


@pytest.mark.parametrize("content", [
    b'NW_TEST_SECRET = "no closing quote\n',  # valid UTF-8, invalid TOML
    b'NW_TEST_SECRET = "\xff\xfe"\n',  # bytes that are not UTF-8
], ids=["bad TOML", "not UTF-8"])
def test_secrets_i1_broken_file_one_warning(app_module, secrets_path, app_logs, content):
    secrets_path.write_bytes(content)
    app_module.load_secrets(Secrets())  # must not raise
    records = app_logs()
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "Could not read secrets" in records[0].getMessage()


BROKEN_TOML = b'NW_TEST_SECRET = "no closing quote\n'  # valid UTF-8, invalid TOML
RERUNS = 3  # Streamlit runs app.py again on every click: the warning must not repeat


def test_secrets_br3_broken_file_warns_once_over_reruns(fake_agent, secrets_path, monkeypatch,
                                                        app_logs):
    fake_agent()
    secrets_path.write_bytes(BROKEN_TOML)
    monkeypatch.setattr(st, "secrets", Secrets())  # a fresh object that reads the broken file
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    for _ in range(RERUNS):
        at.run()
        assert not at.exception
    records = [r for r in app_logs() if "Could not read secrets" in r.getMessage()]
    assert len(records) == 1


def test_secrets_br4_each_distinct_warning_once(app_module, monkeypatch, app_logs):
    class BrokenSecrets:
        def __init__(self, text):
            self.text = text

        def items(self):
            raise RuntimeError(self.text)

    for _ in range(RERUNS):
        app_module.load_secrets(BrokenSecrets("first problem"))
        app_module.load_secrets(BrokenSecrets("second problem"))
    texts = [r.getMessage() for r in app_logs()]
    assert len(texts) == 2
    assert "first problem" in texts[0]
    assert "second problem" in texts[1]


def test_secrets_br2_error_text_is_masked(app_module, monkeypatch, app_logs):
    class BrokenSecrets:
        def items(self):
            raise RuntimeError(f"bad key {FAKE_KEY}")

    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    app_module.load_secrets(BrokenSecrets())
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert "RuntimeError: bad key ***" in text
    assert FAKE_KEY not in text
    assert records[0].exc_info is None


# ---------- 17: config.toml problems ----------

REAL_CONFIG = Path(APP_PATH).parent / "config.toml"  # only read (copied), never changed
CONFIG_ERROR_LINES = [  # decided by us: the exact text the page shows when config.toml is bad
    "The app is not available right now.",
    "There is a problem with its settings. Please try again later.",
]
CONFIG_PROBLEMS = {  # file content for each problem; None means the file does not exist
    "missing": None,
    "not valid TOML": b'[agent]\ndefault_model = "no closing quote\n',
    "no [models] section": b'[agent]\ndefault_model = "nemotron-nvidia"\n',
}


@pytest.fixture
def config_path(monkeypatch, tmp_path) -> Path:
    """Point the app's config.toml to a file in tmp_path (not created here)."""
    path = tmp_path / "config.toml"
    monkeypatch.setattr(agent.agent, "CONFIG_PATH", path)
    return path


def write_config(path: Path, content: bytes | None) -> None:
    """Write content to the config file; None leaves it missing."""
    if content is not None:
        path.write_bytes(content)


def assert_config_error_page(at: AppTest) -> None:
    """The settings error message is shown, with no traceback and no chat input."""
    assert_no_traceback(at)
    texts = page_texts(at)
    for line in CONFIG_ERROR_LINES:
        assert any(line in t for t in texts), f"missing on the page: {line!r}"
    assert len(at.chat_input) == 0


@pytest.mark.parametrize("problem", list(CONFIG_PROBLEMS))
def test_config_i1_bad_config_shows_friendly_message(fake_agent, config_path, problem):
    fake_agent()
    write_config(config_path, CONFIG_PROBLEMS[problem])
    at = start_app()
    assert_config_error_page(at)


def test_config_i2_missing_config_logs_one_error_over_reruns(fake_agent, config_path, app_logs):
    fake_agent()
    assert not config_path.exists()
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    for _ in range(RERUNS):
        at.run()
    errors = [r for r in app_logs() if r.levelno == logging.ERROR]
    assert len(errors) == 1


def test_config_r1_valid_config_opens_normally(fake_agent, config_path):
    fake_agent()
    config_path.write_bytes(REAL_CONFIG.read_bytes())
    at = start_app()
    assert_no_traceback(at)
    assert len(at.chat_input) == 1
    texts = page_texts(at)
    for line in CONFIG_ERROR_LINES:
        assert not any(line in t for t in texts)


# ---------- 18: more config.toml problems (same friendly page as section 17) ----------

AGENT_SECTION = (  # a valid [agent] section, so only the problem under test is wrong
    b'[agent]\ndefault_model = "nemotron-nvidia"\nmax_steps = 8\nrequest_timeout_sec = 60\n'
    b'max_retries_on_429 = 3\nretry_wait_sec = 5\ntemperature = 0\n'
)
PROVIDERS_SECTION = (  # a valid provider, so only the problem under test is wrong
    b'[providers.nvidia]\nbase_url = "https://fake.test/v1"\napi_key_env = "NVIDIA_API_KEY"\n'
)
MODELS_SECTION = (  # one valid model, so only the problem under test is wrong
    b'[models.nemotron-nvidia]\nlabel = "Nemotron"\nprovider = "nvidia"\nmodel = "fake/model"\n'
)
MORE_CONFIG_PROBLEMS = {  # file content for each problem
    # The real, valid config, but saved as UTF-16 (with BOM) instead of UTF-8.
    "saved as UTF-16": REAL_CONFIG.read_text(encoding="utf-8").encode("utf-16"),
    # TOML: a top-level key must come before the first [section].
    "models is text": b'models = "nemotron-nvidia"\n' + AGENT_SECTION + PROVIDERS_SECTION,
    "agent is text": b'agent = "nemotron-nvidia"\n' + PROVIDERS_SECTION + MODELS_SECTION,
    "empty [models] section": AGENT_SECTION + PROVIDERS_SECTION + b"[models]\n",
}


@pytest.mark.parametrize("problem", list(MORE_CONFIG_PROBLEMS))
def test_config_i3_more_bad_configs_show_friendly_message(fake_agent, config_path, problem):
    fake_agent()
    write_config(config_path, MORE_CONFIG_PROBLEMS[problem])
    at = start_app()
    assert_config_error_page(at)


ONE_MODEL_IS_TEXT = (  # [models] holds one valid model table and one model that is only text
    AGENT_SECTION + PROVIDERS_SECTION + b'[models]\nglm-nvidia = "text"\n' + MODELS_SECTION
)


def test_config_i4_one_model_is_text_shows_friendly_message(fake_agent, config_path):
    fake_agent()
    write_config(config_path, ONE_MODEL_IS_TEXT)
    at = start_app()
    assert_config_error_page(at)


# ---------- 19: unique_columns fallback (decided by us) ----------

@pytest.mark.parametrize("columns, expected", [
    (["Name", "Name", "Name"], ["Name", "Name_2", "Name_3"]),
    (["City", "Country"], ["City", "Country"]),
    ([], []),
    # A real column is already called Name_2, so the second Name must skip to Name_3.
    (["Name", "Name", "Name_2"], ["Name", "Name_3", "Name_2"]),
], ids=["three Name", "already unique", "empty", "suffix already taken"])
def test_unique_columns_fallback(app_module, columns, expected):
    assert app_module.unique_columns(columns) == expected


# ---------- 20: a result table that cannot be drawn ----------

TABLE_ERROR = "The result table could not be displayed."  # decided by us
HUGE_INT = 2**70  # bigger than a 64-bit integer: the table library cannot convert it
HUGE_ANSWER = "The biggest number is very large."


def test_table_that_cannot_be_drawn_shows_message(fake_agent):
    fake_agent(make_result(HUGE_ANSWER, [query_step(["Big"], [[HUGE_INT]])]))
    at = start_app()
    ask(at, "Show the big number")
    assert_no_traceback(at)
    assert any(HUGE_ANSWER in m.value for m in at.markdown)
    assert any(TABLE_ERROR in t for t in page_texts(at))


def test_table_that_cannot_be_drawn_logs_type_once_over_reruns(fake_agent, app_logs):
    # Spec, section 4: only the error type is logged, once per server process, never the data.
    fake_agent(make_result(HUGE_ANSWER, [query_step(["Big"], [[HUGE_INT]])]))
    at = start_app()
    ask(at, "Show the big number")
    for _ in range(RERUNS):  # every rerun draws the saved answer again
        at.run()
        assert_no_traceback(at)
    texts = [r.getMessage() for r in app_logs()]
    assert texts == ["Could not draw the result table: StreamlitDataframeConversionError"]


# ---------- 21: database missing ----------

REAL_DB = Path(APP_PATH).parent / "data" / "northwind.db"  # only read (copied), never changed
TABLES_WARNING = "Could not load the table list."
MISSING_DB_SQL = "SELECT COUNT(*) AS OrderCount FROM Orders"
MISSING_DB_ANSWER = "I could not reach the database right now."


@pytest.fixture
def missing_db(monkeypatch, tmp_path) -> Path:
    """Point the tools to a database file in tmp_path that does not exist (yet)."""
    path = tmp_path / "gone" / "northwind.db"
    path.parent.mkdir()
    monkeypatch.setattr(agent.tools, "DB_PATH", path)
    return path


def sidebar_table_lines(at: AppTest) -> list[str]:
    """The lines of the sidebar markdown, e.g. '- Orders'."""
    text = "\n".join(m.value for m in at.sidebar.markdown)
    return [line.strip() for line in text.splitlines()]


def test_db_i1_missing_db_warns_in_sidebar_and_logs_once(fake_agent, missing_db, app_logs):
    fake_agent()
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    for _ in range(RERUNS):
        at.run()
        assert_no_traceback(at)
        assert [w.value for w in at.sidebar.warning] == [TABLES_WARNING]
    assert len(app_logs()) == 1  # nothing else logs on a normal start


def test_db_r1_table_list_comes_back_when_db_is_back(fake_agent, missing_db):
    fake_agent()
    at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
    at.run()
    assert [w.value for w in at.sidebar.warning] == [TABLES_WARNING]

    missing_db.write_bytes(REAL_DB.read_bytes())  # the database is back; no cache is cleared
    at.run()
    assert_no_traceback(at)
    assert len(at.sidebar.warning) == 0
    lines = sidebar_table_lines(at)
    assert "- Orders" in lines
    assert "- Order Details" in lines


def scripted_create(*items):
    """A fake chat.completions.create that returns the items in order."""
    queue = list(items)

    def create(**kwargs):
        return queue.pop(0)

    return create


def model_tool_call(name: str, arguments: dict, call_id: str) -> SimpleNamespace:
    """A model response that asks for one tool call."""
    function = SimpleNamespace(name=name, arguments=json.dumps(arguments))
    message = SimpleNamespace(content="", tool_calls=[SimpleNamespace(id=call_id, function=function)])
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def model_answer(text: str) -> SimpleNamespace:
    """A model response with a final answer and no tool calls."""
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


DB_AGENT_STEPS = 4  # enough for: wrong query, fixed query, answer (the shared config allows 2)
DB_AGENT_CONFIG = {**REAL_AGENT_CONFIG,
                   "agent": {**REAL_AGENT_CONFIG["agent"], "max_steps": DB_AGENT_STEPS}}


def install_real_agent(monkeypatch, app_module, *responses) -> None:
    """Replace Agent in app.py by the real Agent with a fake client giving these responses."""
    def make_agent(model_key=None, config=None):
        real = RealAgent(model_key="fake", config=DB_AGENT_CONFIG)
        real.client = SimpleNamespace(chat=SimpleNamespace(
            completions=SimpleNamespace(create=scripted_create(*responses))))
        return real

    monkeypatch.setenv(REAL_AGENT_KEY_ENV, "test-key")
    monkeypatch.setattr(app_module, "Agent", make_agent)


def test_db_i2_tool_failing_on_missing_db_is_logged(app_module, monkeypatch, missing_db,
                                                    app_logs):
    install_real_agent(monkeypatch, app_module,
                       model_tool_call("run_select_query", {"sql": MISSING_DB_SQL}, "call_1"),
                       model_answer(MISSING_DB_ANSWER))
    reply = app_module.run_agent(PRIVATE_QUESTION, [], DEFAULT_MODEL)

    assert reply["status"] == "answer"
    assert reply["content"] == MISSING_DB_ANSWER
    assert "error" in json.loads(reply["steps"][0]["result"])  # the tool really failed
    records = app_logs()
    assert len(records) == 1
    text = records[0].getMessage()
    assert "run_select_query" in text
    assert "FileNotFoundError" in text
    for private in (PRIVATE_QUESTION, "maria.anders@example.com", MISSING_DB_SQL,
                    str(missing_db), missing_db.as_posix(), str(missing_db.parent)):
        assert private not in text


def test_db_r2_normal_sql_mistake_is_not_logged(app_module, monkeypatch, app_logs):
    install_real_agent(monkeypatch, app_module,
                       model_tool_call("run_select_query",
                                       {"sql": "SELECT NoSuchColumn FROM Orders"}, "call_1"),
                       model_tool_call("run_select_query", {"sql": MISSING_DB_SQL}, "call_2"),
                       model_answer("There are many orders."))
    reply = app_module.run_agent("How many orders are there?", [], DEFAULT_MODEL)

    assert reply["status"] == "answer"
    assert "error" in json.loads(reply["steps"][0]["result"])  # the first query failed
    assert "rows" in json.loads(reply["steps"][1]["result"])  # the fixed query worked
    assert not any("run_select_query" in r.getMessage() for r in app_logs())


# ---------- 22: progress messages (approved feature: on_progress) ----------

THINKING = "Thinking about your question..."  # the first message, before any model request
CHECKING = "Checking what data is available..."
QUERYING = "Getting the numbers..."
OLD_SPINNER_TEXT = "Working on it"  # the spinner text before this feature
PROGRESS_QUESTION = "How many orders are there?"


def all_texts(at: AppTest) -> list[str]:
    """Every text on the page, whatever element shows it (also status labels)."""
    # Spinners are not included: AppTest skips them, so A2 records st.spinner instead.
    texts = page_texts(at)
    texts += [s.label for s in at.status]
    return texts


def install_progress_agent(monkeypatch, texts: list[str], result: AgentResult | None) -> None:
    """A fake Agent: ask() sends `texts` to on_progress, then returns `result` or calls st.stop().

    st.stop() freezes the page in the middle of an answer, so the live message can be seen.
    """
    class ProgressAgent:
        def __init__(self, model_key=None, config=None):
            pass

        def ask(self, question, history=None, on_progress=None):
            for text in texts:
                on_progress(text)
            if result is None:
                st.stop()
            return result

    monkeypatch.setattr(agent.agent, "Agent", ProgressAgent)


def test_progress_a1_live_message_is_replaced(monkeypatch):
    install_progress_agent(monkeypatch, [CHECKING, QUERYING], result=None)
    at = start_app()
    ask(at, PROGRESS_QUESTION)
    texts = all_texts(at)
    assert any(QUERYING in t for t in texts)
    assert not any(CHECKING in t for t in texts)  # one line, replaced, not a growing list
    assert_no_traceback(at)


def test_progress_a2_thinking_is_shown_before_the_agent_sends_anything(monkeypatch):
    spinner_texts: list[str] = []

    @contextlib.contextmanager
    def recording_spinner(text: str = "In progress...", *args, **kwargs):
        """Stands in for st.spinner (invisible to AppTest): records its text and yields."""
        spinner_texts.append(text)
        yield

    monkeypatch.setattr(st, "spinner", recording_spinner)
    install_progress_agent(monkeypatch, [], result=None)
    at = start_app()
    ask(at, PROGRESS_QUESTION)
    texts = all_texts(at)
    # First: the old spinner text is gone, from the page and from any spinner.
    assert not any(OLD_SPINNER_TEXT in t for t in texts + spinner_texts)
    assert any(THINKING in t for t in texts)
    assert_no_traceback(at)


@pytest.mark.parametrize("reason", ["answer", "rate_limit"])
def test_progress_a3_messages_are_gone_after_the_result(monkeypatch, reason):
    message = f"Fake {reason} result text."
    install_progress_agent(monkeypatch, [CHECKING, QUERYING],
                           result=make_result(message, reason=reason))
    at = start_app()
    ask(at, PROGRESS_QUESTION)
    texts = all_texts(at)
    assert any(message in t for t in texts)
    for progress in (THINKING, CHECKING, QUERYING):
        assert not any(progress in t for t in texts), f"still on the page: {progress!r}"
    assert_no_traceback(at)


def test_progress_a4_progress_error_is_logged_without_the_question(app_module, monkeypatch,
                                                                   app_logs):
    result = AgentResult(answer="There are 830 orders.", requests=2, stopped_reason="answer",
                         model=DEFAULT_MODEL, elapsed_sec=0.5, progress_error="RuntimeError")
    install_agent(monkeypatch, app_module, result=result)
    reply = app_module.run_agent(PRIVATE_QUESTION, [], DEFAULT_MODEL)

    assert reply["content"] == "There are 830 orders."
    assert reply["status"] == "answer"
    records = app_logs()
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    text = records[0].getMessage()
    assert "RuntimeError" in text
    assert PRIVATE_QUESTION not in text
    assert "maria.anders@example.com" not in text


# ---------- 23: design (spec section 2; expected-results table approved on 2026-12-30) ----------
# The row numbers in the comments are the rows of that table.

THEME_PATH = Path(APP_PATH).parent / ".streamlit" / "config.toml"
OPENING_QUESTION = "What would you like to know about your sales?"
PRIVACY_NOTE = "Please do not enter personal information."
FIRST_LOAD_NOTE = "the first load can take up to a minute"
READ_ONLY_NOTE = "Read-only"
DATA_DATES_NOTE = "July 2012 to October 2023"
DESCRIBED_TABLES = ["Orders", "Order Details", "Products", "Customers", "Employees"]
TABLE_COUNT = 13  # docs/data-notes.md: every table except the internal sqlite_sequence
TRY_AGAIN = "Try again"
STOPPED_NOTE = "This question was stopped before it was answered."
NO_ROWS_NOTE = "No matching rows were found."
FIRST_50_NOTE = "Showing the first 50 rows only."
CSV_50_NOTE = "The CSV file has the same 50 rows."
STEPS_LABEL = "How the agent found the answer"
MIN_TEXT_CONTRAST = 4.5  # WCAG 2.2 AA, normal text
MIN_FRAME_CONTRAST = 3.0  # WCAG 2.2 AA, the frame of an input or a button


def main_buttons(at: AppTest) -> list[str]:
    """Labels of the buttons in the main area (the CSV download is a different element)."""
    return [b.label for b in at.main.button]


def click_main(at: AppTest, label: str) -> None:
    """Click the only main-area button with this label and run the app."""
    [button] = [b for b in at.main.button if b.label == label]
    button.click().run()


def shows(at: AppTest, text: str) -> bool:
    """Is this text somewhere on the page?"""
    return any(text in t for t in all_texts(at))


def user_texts(at: AppTest) -> list[str]:
    """The questions shown in the chat, in order."""
    return [m.markdown[0].value for m in at.chat_message if m.name == "user"]


def table_texts(at: AppTest) -> list[list[str]]:
    """The cells of the result table as the user sees them (formatted), row by row."""
    styler = at.dataframe[0].proto.arrow_data.styler
    return convert_arrow_bytes_to_pandas_df(styler.display_values).values.tolist()


# --- rows 1-4: opening screen ---

def test_design_1_opening_screen(fake_agent):
    fake_agent()
    at = start_app()
    assert_no_traceback(at)
    assert at.title[0].value == TITLE
    for text in (OPENING_QUESTION, PRIVACY_NOTE, FIRST_LOAD_NOTE):
        assert shows(at, text), text
    assert main_buttons(at) == [label for label, _ in EXAMPLES]


@pytest.mark.parametrize("asked", [False, True])
def test_design_1_only_one_chat_box(fake_agent, asked):
    # In the opening screen the box is above the cards: at the bottom of the page Streamlit
    # would scroll down and hide the title on a phone. In a chat it is at the bottom.
    fake_agent()
    at = start_app()
    if asked:
        ask(at, "First question")
    assert len(at.chat_input) == 1
    assert len(at.main.chat_input) == (0 if asked else 1)


def test_design_1_question_of_only_spaces_is_not_sent(fake_agent):
    calls = fake_agent()
    at = start_app()
    ask(at, "   ")
    assert calls == []
    assert shows(at, OPENING_QUESTION)


def test_design_2_full_question_is_visible_without_hovering(fake_agent):
    fake_agent()
    at = start_app()
    for _, question in EXAMPLES:
        assert shows(at, question), question


@pytest.mark.parametrize("how", ["card", "typed"])
def test_design_3_opening_screen_is_gone_while_loading(monkeypatch, how):
    install_progress_agent(monkeypatch, [CHECKING], result=None)  # freezes while loading
    at = start_app()
    if how == "card":
        click_main(at, EXAMPLES[0][0])
    else:
        ask(at, PROGRESS_QUESTION)
    assert shows(at, CHECKING)
    assert main_buttons(at) == []
    assert not shows(at, OPENING_QUESTION)
    assert at.title[0].value == TITLE  # the app name stays


def test_design_3_card_question_is_shown_in_the_chat(fake_agent):
    fake_agent()
    at = start_app()
    label, question = EXAMPLES[1]
    click_main(at, label)
    assert user_texts(at) == [question]
    assert main_buttons(at) == []


def test_design_4_new_chat_brings_the_opening_screen_back(fake_agent):
    fake_agent()
    at = start_app()
    ask(at, "First question")
    assert main_buttons(at) == []
    next(b for b in at.sidebar.button if b.label == "New chat").click().run()
    assert main_buttons(at) == [label for label, _ in EXAMPLES]
    assert shows(at, OPENING_QUESTION)


# --- row 5: theme ---

def luminance(color: str) -> float:
    """Relative luminance of a #RRGGBB color (WCAG 2.2 definition)."""
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one: str, two: str) -> float:
    """Contrast ratio of two colors (WCAG 2.2 definition), from 1 to 21."""
    low, high = sorted((luminance(one), luminance(two)))
    return (high + 0.05) / (low + 0.05)


def test_design_5_contrast_helper():
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21)
    assert contrast("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)  # a known WCAG example


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_design_5_theme_contrast(mode):
    theme = tomllib.loads(THEME_PATH.read_text(encoding="utf-8"))["theme"][mode]
    page, side = theme["backgroundColor"], theme["secondaryBackgroundColor"]
    for background in (page, side):
        assert contrast(theme["textColor"], background) >= MIN_TEXT_CONTRAST
        assert contrast(theme["primaryColor"], background) >= MIN_TEXT_CONTRAST
        assert contrast(theme["borderColor"], background) >= MIN_FRAME_CONTRAST


def test_design_5_warning_contrast():
    light = tomllib.loads(THEME_PATH.read_text(encoding="utf-8"))["theme"]["light"]
    assert contrast(light["yellowTextColor"], light["yellowBackgroundColor"]) >= MIN_TEXT_CONTRAST


def test_design_5_main_color_is_the_approved_one():
    theme = tomllib.loads(THEME_PATH.read_text(encoding="utf-8"))["theme"]
    assert theme["light"]["primaryColor"].upper() == "#0B5A66"


def test_design_5_no_filled_buttons(fake_agent):
    # White text on the dark theme's main color has a contrast of only 1.9.
    fake_agent(make_result("Busy.", reason="rate_limit"))
    at = start_app()
    buttons = list(at.button)
    ask(at, "Any question")
    buttons += list(at.button)
    assert TRY_AGAIN in [b.label for b in buttons]
    assert all(b.proto.type != "primary" for b in buttons)


# --- rows 6-7: sidebar ---

def test_design_6_sidebar(fake_agent):
    fake_agent()
    at = start_app()
    assert [b.label for b in at.sidebar.button] == ["New chat"]
    assert len(at.sidebar.selectbox) == 1
    outside = "\n".join(m.value for m in at.sidebar.markdown)
    for table in DESCRIBED_TABLES:
        assert f"**{table}**" in outside, table
    [all_tables] = at.sidebar.expander
    assert all_tables.label == f"Show all {TABLE_COUNT} tables"
    assert not all_tables.proto.expanded
    lines = "\n".join(m.value for m in all_tables.markdown).splitlines()
    assert len(lines) == TABLE_COUNT
    notes = [c.value for c in at.sidebar.caption]
    assert any(READ_ONLY_NOTE in n for n in notes)
    assert any(DATA_DATES_NOTE in n for n in notes)


def test_design_7_missing_database_shows_only_the_warning(fake_agent, missing_db):
    fake_agent()
    at = start_app()
    assert [w.value for w in at.sidebar.warning] == [TABLES_WARNING]
    assert len(at.sidebar.expander) == 0
    assert not any(f"**{t}**" in m.value for t in DESCRIBED_TABLES for m in at.sidebar.markdown)


# --- row 8: loading ---

def test_design_8_loading_never_shows_function_names(fake_agent, monkeypatch):
    # st.cache_data shows "Running `get_tables()`." by default while it loads.
    shown: list[str] = []
    real_spinner = DeltaGenerator.spinner

    def recording_spinner(self, text, *args, **kwargs):
        shown.append(text)
        return real_spinner(self, text, *args, **kwargs)

    monkeypatch.setattr(DeltaGenerator, "spinner", recording_spinner)
    fake_agent()
    start_app()
    assert shown == []


# --- rows 9-13: failures, Try again, a stopped question ---

@pytest.mark.parametrize("reason, buttons", [
    ("rate_limit", [TRY_AGAIN]),
    ("error", [TRY_AGAIN]),
    ("max_steps", []),  # row 11: the message already asks for a simpler question
    ("answer", []),
])
def test_design_9_11_try_again_only_when_it_can_help(fake_agent, reason, buttons):
    fake_agent(make_result("Fake message.", reason=reason))
    at = start_app()
    ask(at, "Any question")
    assert main_buttons(at) == buttons


def test_design_9_crash_has_try_again(monkeypatch):
    class BrokenAgent:
        def __init__(self, model_key=None, config=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(agent.agent, "Agent", BrokenAgent)
    at = start_app()
    ask(at, "Any question")
    assert main_buttons(at) == [TRY_AGAIN]


def test_design_9_try_again_only_in_the_last_message(fake_agent):
    fake_agent(make_result("Busy.", reason="rate_limit"), make_result("Fine."))
    at = start_app()
    ask(at, "u1")
    assert main_buttons(at) == [TRY_AGAIN]
    ask(at, "u2")
    assert main_buttons(at) == []  # the failed answer is still in the chat, without a button
    assert shows(at, "Busy.")


def test_design_10_try_again_replaces_the_failed_answer(fake_agent):
    calls = fake_agent(make_result("Good."), make_result("Busy.", reason="rate_limit"),
                       make_result("Now it works."))
    at = start_app()
    ask(at, "u1")
    ask(at, "u2")
    at.sidebar.selectbox[0].set_value("nemotron-nvidia").run()
    click_main(at, TRY_AGAIN)

    assert [c["question"] for c in calls] == ["u1", "u2", "u2"]
    assert calls[2]["model_key"] == "nemotron-nvidia"  # the model that is selected now
    assert calls[2]["history"] == [{"role": "user", "content": "u1"},
                                   {"role": "assistant", "content": "Good."}]
    assert user_texts(at) == ["u1", "u2"]  # the question is not shown twice
    assert shows(at, "Now it works.")
    assert not shows(at, "Busy.")
    assert main_buttons(at) == []


def test_design_10_try_again_can_fail_again(fake_agent):
    calls = fake_agent(make_result("Busy.", reason="rate_limit"))
    at = start_app()
    ask(at, "u1")
    click_main(at, TRY_AGAIN)
    assert len(calls) == 2
    assert user_texts(at) == ["u1"]
    assert len(at.warning) == 1
    assert main_buttons(at) == [TRY_AGAIN]


def test_design_10_a_rerun_does_not_ask_again(fake_agent):
    calls = fake_agent(make_result("Busy.", reason="rate_limit"), make_result("Fine."))
    at = start_app()
    ask(at, "u1")
    click_main(at, TRY_AGAIN)
    at.run()
    assert len(calls) == 2


@pytest.mark.parametrize("reason", ["rate_limit", "error", "max_steps"])
def test_design_12_failed_answer_shows_no_table(fake_agent, reason):
    steps = [query_step(["ShipVia", "Orders"], SHIPPER_ROWS, sql=SHIPPER_SQL)]
    fake_agent(make_result("Could not finish.", steps, reason=reason))
    at = start_app()
    ask(at, "Any question")
    assert len(at.dataframe) == 0
    assert download_labels(at) == []
    assert [e.label for e in at.main.expander] == ["SQL that ran", f"{STEPS_LABEL} (1 step)"]


def test_design_13_stopped_question(monkeypatch):
    install_progress_agent(monkeypatch, [CHECKING], result=None)
    at = start_app()
    ask(at, PROGRESS_QUESTION)
    assert not shows(at, STOPPED_NOTE)  # still working
    at.sidebar.selectbox[0].set_value("nemotron-nvidia").run()  # stops the running question
    assert shows(at, STOPPED_NOTE)
    assert main_buttons(at) == [TRY_AGAIN]

    install_progress_agent(monkeypatch, [], result=make_result("Now it works."))
    click_main(at, TRY_AGAIN)
    assert user_texts(at) == [PROGRESS_QUESTION]
    assert shows(at, "Now it works.")
    assert not shows(at, STOPPED_NOTE)
    assert main_buttons(at) == []


def test_design_13_new_question_after_a_stopped_one(monkeypatch):
    install_progress_agent(monkeypatch, [CHECKING], result=None)
    at = start_app()
    ask(at, "u1")
    install_progress_agent(monkeypatch, [], result=make_result("Answer to u2."))
    ask(at, "u2")
    assert user_texts(at) == ["u1", "u2"]
    assert shows(at, STOPPED_NOTE)  # still true for u1
    assert main_buttons(at) == []  # but only the last message can be tried again


def test_design_13_csv_download_does_not_stop_a_running_question(fake_agent):
    fake_agent(make_result(steps=[query_step(["ShipVia", "Orders"], SHIPPER_ROWS)]))
    at = start_app()
    ask(at, "Any question")
    [button] = at.get("download_button")
    assert button.proto.ignore_rerun


# --- rows 14-18: the result ---

def test_design_14_no_rows(fake_agent):
    fake_agent(make_result("There are none.", [query_step(["Order ID"], [])]))
    at = start_app()
    ask(at, "Orders from 1990?")
    assert shows(at, NO_ROWS_NOTE)
    assert len(at.dataframe) == 0
    assert download_labels(at) == []
    assert "SQL that ran" in expander_labels(at)


# Rule (Uri, 2026-12-30): a thousands comma in every number, except in an ID column (ID or the
# Hebrew word for it) and in a year column (Year or the Hebrew word, and every value is a whole
# number from 1900 to 2100); at most 2 digits after the point.
NUMBER_CASES = {
    "big decimal": ("Revenue", 9240180.4, "9,240,180.4"),
    "whole number": ("Orders", 16282, "16,282"),
    "whole number stored as decimal": ("Revenue", 5000.0, "5,000"),
    "rounded to 2 digits": ("Revenue", 28587.6187, "28,587.62"),
    "small number": ("Share", 20.1, "20.1"),
    "zero": ("Orders", 0, "0"),
    "negative": ("Change", -854784.36, "-854,784.36"),
    "negative that rounds to zero": ("Change", -0.001, "0"),
    "infinity does not crash": ("Ratio", float("inf"), "inf"),
    "Year": ("Year", 2019, "2019"),
    "year inside a name": ("order_year", 2019, "2019"),
    "OrderYear": ("OrderYear", 2019, "2019"),
    "first year": ("Year", 1900, "1900"),
    "before the first year": ("Year", 1899, "1,899"),
    "last year": ("Year", 2100, "2100"),
    "after the last year": ("Year", 2101, "2,101"),
    "an amount with Year in its name": ("Revenue last year", 9240180.4, "9,240,180.4"),
    "a decimal in the range of years": ("Revenue last year", 2019.5, "2,019.5"),
    "Hebrew year": ("שנה", 2019, "2019"),
    "Hebrew amount with year in its name": ("הכנסה בשנה האחרונה", 9240180.4, "9,240,180.4"),
    "Hebrew ID": ("מזהה הזמנה", 10248, "10248"),
    "OrderID": ("OrderID", 10248, "10248"),
    "Order ID": ("Order ID", 10248, "10248"),
    "order_id": ("order_id", 10248, "10248"),
    "Id": ("Id", 10248, "10248"),
    "Order IDs": ("Order IDs", 10248, "10248"),
    "id inside a word is not an ID": ("Paid amount", 10248, "10,248"),
    "ID inside a word is not an ID": ("UNPAID ORDERS", 10248, "10,248"),
    "year number in the name": ("revenue_2019", 489448.53, "489,448.53"),
}


@pytest.mark.parametrize("case", list(NUMBER_CASES))
def test_design_15_numbers(fake_agent, case):
    column, value, expected = NUMBER_CASES[case]
    fake_agent(make_result(steps=[query_step([column], [[value]])]))
    at = start_app()
    ask(at, "Any question")
    assert table_texts(at) == [[expected]]
    assert at.dataframe[0].value.values.tolist() == [[value]]  # still sorted as a number


def test_design_15_empty_values_and_text_columns(fake_agent):
    rows = [["Beverages", 1234.5, "12345", 10248], [None, None, None, None], ["", -7, "2019", 1]]
    fake_agent(make_result(steps=[query_step(["Category", "Revenue", "Code", "Order ID"], rows)]))
    at = start_app()
    ask(at, "Any question")
    assert_no_traceback(at)
    texts = table_texts(at)
    assert texts[0] == ["Beverages", "1,234.5", "12345", "10248"]  # text digits stay as they are
    assert texts[1] == ["", "", "", ""]
    assert at.dataframe[0].proto.placeholder == ""  # an empty cell, not the word None
    assert texts[2] == ["", "-7", "2019", "1"]


@pytest.mark.parametrize("values, expected", [
    ([2019, None, 2020], ["2019", "", "2020"]),  # an empty value does not change the rule
    ([2019, 16282], ["2,019", "16,282"]),  # one value is not a year, so these are amounts
])
def test_design_15_year_rule_looks_at_the_whole_column(fake_agent, values, expected):
    fake_agent(make_result(steps=[query_step(["Orders last year"], [[v] for v in values])]))
    at = start_app()
    ask(at, "Any question")
    assert [row[0] for row in table_texts(at)] == expected


def test_design_15_column_of_only_empty_values(fake_agent):
    fake_agent(make_result(steps=[query_step(["Revenue"], [[None], [None]])]))
    at = start_app()
    ask(at, "Any question")
    assert_no_traceback(at)
    assert table_texts(at) == [[""], [""]]


def test_design_15_csv_keeps_the_full_value(fake_agent, monkeypatch):
    files: list[bytes] = []
    real_download = st.download_button

    def recording_download(label, data, *args, **kwargs):
        files.append(data)
        return real_download(label, data, *args, **kwargs)

    monkeypatch.setattr(st, "download_button", recording_download)
    fake_agent(make_result(steps=[query_step(["Order ID", "Revenue"], [[10248, 28587.6187]])]))
    at = start_app()
    ask(at, "Any question")
    assert files[-1].decode("utf-8-sig").split() == ["Order", "ID,Revenue", "10248,28587.6187"]


def test_design_16_long_result(fake_agent):
    rows = [[n] for n in range(50)]
    fake_agent(make_result(steps=[query_step(["Order ID"], rows, truncated=True)]),
               make_result(steps=[query_step(["Order ID"], rows, truncated=False)]))
    at = start_app()
    ask(at, "Show all orders")
    captions = [c.value for c in at.caption]
    assert FIRST_50_NOTE in captions
    assert CSV_50_NOTE in captions
    next(b for b in at.sidebar.button if b.label == "New chat").click().run()
    ask(at, "Exactly 50 rows")
    assert not shows(at, FIRST_50_NOTE)
    assert not shows(at, CSV_50_NOTE)


@pytest.mark.parametrize("requests, steps, request_text, step_text", [
    (1, 1, "1 model request ·", "(1 step)"),
    (2, 2, "2 model requests ·", "(2 steps)"),
])
def test_design_17_singular_and_plural(fake_agent, requests, steps, request_text, step_text):
    fake_agent(make_result(steps=[LIST_TABLES_STEP] * steps, requests=requests))
    at = start_app()
    ask(at, "Any question")
    assert any(request_text in c.value for c in at.caption)
    assert f"{STEPS_LABEL} {step_text}" in expander_labels(at)


@pytest.mark.parametrize("text, expected", [
    ("Beverages: $9,240,180 and $5 more.", r"Beverages: \$9,240,180 and \$5 more."),
    ("Revenue ($) and share ($)", r"Revenue (\$) and share (\$)"),
    (r"Already escaped: \$5 and \$6.", r"Already escaped: \$5 and \$6."),
    ("No dollar sign.", "No dollar sign."),
])
def test_design_18_dollar_signs_are_text_not_a_formula(fake_agent, text, expected):
    # In Streamlit markdown $...$ is a formula; \$ is a plain dollar sign.
    calls = fake_agent(make_result(text))
    at = start_app()
    ask(at, text)
    assert [m.markdown[0].value for m in at.chat_message] == [expected, expected]
    assert calls[0]["question"] == text  # the agent gets the question unchanged
    assert at.session_state["messages"][1]["content"] == text


# --- row 21: a normal answer, top to bottom ---

def test_design_21_order_of_a_normal_answer(fake_agent):
    steps = [LIST_TABLES_STEP, query_step(["ShipVia", "Orders"], SHIPPER_ROWS, sql=SHIPPER_SQL)]
    fake_agent(make_result("Shipper 2 shipped the most.", steps, requests=3, elapsed=1.5))
    at = start_app()
    ask(at, "How many orders did each shipper ship?")

    [body] = at.chat_message[1].children.values()  # one box that holds the whole answer
    parts = list(body.children.values())
    kinds = [p.type for p in parts]
    assert kinds == ["markdown", "dataframe", "download_button",
                     "expander", "expander", "caption"]
    assert parts[0].value == "Shipper 2 shipped the most."
    assert [p.label for p in parts[3:5]] == ["SQL that ran", f"{STEPS_LABEL} (2 steps)"]
    assert not any(p.proto.expanded for p in parts[3:5])  # both closed at first
    for text in (MODEL_LABELS[0], "3 model requests", "1.5 s"):
        assert text in parts[5].value
