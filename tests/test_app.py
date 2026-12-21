"""Tests for the Streamlit UI in app.py, using streamlit.testing.v1.AppTest.

No real model calls and no network: the Agent class that app.py imports is
replaced (monkeypatch) by a fake that returns prepared AgentResult objects (a stub)
and records every question and history it gets (a spy).

The expected values come from the spec, not from running the code.

Run with: pytest
"""

import copy
import importlib
import json
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import agent.agent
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


@pytest.fixture
def fake_agent(monkeypatch):
    """Install a fake Agent returning the given results in order; returns the list of calls."""
    def install(*results: AgentResult) -> list:
        calls: list = []
        queue = list(results) or [make_result()]

        class FakeAgent:
            def __init__(self, model_key=None, config=None):
                self.model_key = model_key

            def ask(self, question, history=None):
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

    # When u3 was asked: the failed a2 is left out.
    assert calls[2]["history"] == [user("u1"), bot("a1"), user("u2")]

    # When u7 was asked: only successful messages, the most recent 6.
    last = calls[6]["history"]
    assert len(last) == HISTORY_LIMIT
    assert last == [bot("a3"), user("u4"), user("u5"), bot("a5"), user("u6"), bot("a6")]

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
