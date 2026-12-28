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
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
import streamlit as st
from openai import APIConnectionError, BadRequestError
from streamlit.runtime.secrets import Secrets
from streamlit.testing.v1 import AppTest

import agent.agent
import agent.tools
from agent.agent import Agent as RealAgent
from agent.agent import AgentResult

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")
APP_TIMEOUT_SEC = 30  # the first run imports pandas and streamlit, which can be slow

TITLE = "Northwind Data Assistant"
DEFAULT_MODEL = "nemotron-nvidia"  # default_model in config.toml
MODEL_LABELS = [  # labels of the 3 models in config.toml, in file order
    "Nemotron 3.5 Lightning (NVIDIA)",
    "GLM 5.3 Flash (NVIDIA)",
    "Nemotron 3.5 Lightning (OpenRouter, free)",
]
EXAMPLES = [  # (button label, full question it sends)
    ("Top 5 customers (last year)", "Who are the top 5 customers by revenue in the last year?"),
    ("Orders per shipper", "How many orders did each shipper ship?"),
    ("Best-selling category", "Which product category sold the most?"),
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
