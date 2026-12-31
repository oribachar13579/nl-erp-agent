"""Tests for the bar chart under the result table (docs/spec.md, section 2).

The expected values come from the spec, not from running the code. The model is a fake.

Run with: pytest
"""

import json
import logging

import pytest
import streamlit as st
from streamlit.dataframe_util import convert_arrow_bytes_to_pandas_df
from streamlit.delta_generator import DeltaGenerator
from streamlit.testing.v1 import AppTest

import agent.agent
from agent.agent import AgentResult
from tests.test_app import APP_PATH, APP_TIMEOUT_SEC, ask, query_step

CHART = "vega_lite_chart"  # the element type that Streamlit uses for st.bar_chart
TOP_COLUMNS = ["CustomerID", "Customer name", "Revenue"]
TOP_ROWS = [["B-1", "Zeta", 300.5], ["A-7", "Alpha", 200], ["C-3", "Mid", 100]]


@pytest.fixture(autouse=True)
def clean_caches(monkeypatch):
    """No cached values and no logged warnings leak between tests."""
    monkeypatch.delenv("MODEL_NAME", raising=False)
    st.cache_data.clear()
    st.cache_resource.clear()
    yield
    st.cache_data.clear()
    st.cache_resource.clear()


@pytest.fixture
def show(monkeypatch):
    """Run the app with a fake agent that returns this table; returns the app."""
    def run(columns: list, rows: list, truncated: bool = False, reason: str = "answer") -> AppTest:
        result = AgentResult(answer="Fake answer.", steps=[query_step(columns, rows, truncated)],
                             requests=1, stopped_reason=reason, model="nemotron-ultra-nvidia")

        class FakeAgent:
            def __init__(self, model_key=None, config=None):
                pass

            def ask(self, question, history=None, on_progress=None):
                return result

        monkeypatch.setattr(agent.agent, "Agent", FakeAgent)
        at = AppTest.from_file(APP_PATH, default_timeout=APP_TIMEOUT_SEC)
        at.run()
        ask(at, "Any question")
        assert not at.exception
        return at
    return run


def bars(at: AppTest) -> list[tuple]:
    """The (name, amount) pairs of the only chart on the page, in the order they are drawn."""
    [chart] = at.get(CHART)
    spec = json.loads(chart.proto.spec)
    data = convert_arrow_bytes_to_pandas_df(chart.proto.datasets[0].data.data)
    fields = {c["field"]: c["type"] for c in (spec["encoding"]["x"], spec["encoding"]["y"])}
    amount = next(f for f, kind in fields.items() if kind == "quantitative")
    name = next(f for f in fields if f != amount)
    return list(zip(data[name], data[amount], strict=True))


# ---------- when there is a chart ----------

def test_names_and_amounts_are_drawn_in_table_order(show):
    at = show(TOP_COLUMNS, TOP_ROWS)
    assert bars(at) == [("Zeta", 300.5), ("Alpha", 200), ("Mid", 100)]  # not sorted by name
    spec = json.loads(at.get(CHART)[0].proto.spec)
    sorts = [spec["encoding"][axis].get("sort", "missing") for axis in ("x", "y")]
    assert None in sorts  # Vega sorts names by the alphabet unless sort is null


def test_axes_have_the_column_names_of_the_table(show):
    encoding = json.loads(show(TOP_COLUMNS, TOP_ROWS).get(CHART)[0].proto.spec)["encoding"]
    titles = {encoding[axis]["type"]: encoding[axis]["title"] for axis in ("x", "y")}
    assert titles.pop("quantitative") == "Revenue"
    assert list(titles.values()) == ["Customer name"]


def test_years_are_names(show):
    at = show(["Year", "Orders"], [[2021, 1400], [2022, 1373]])
    assert bars(at) == [("2021", 1400), ("2022", 1373)]


def test_chart_is_between_the_table_and_the_csv(show):
    at = show(TOP_COLUMNS, TOP_ROWS)
    [body] = at.chat_message[1].children.values()  # one box that holds the whole answer
    kinds = [p.type for p in body.children.values()]
    assert kinds.index("dataframe") < kinds.index(CHART) < kinds.index("download_button")


@pytest.mark.parametrize("count", [2, 20])
def test_smallest_and_largest_chart(show, count):
    at = show(["Product", "Units"], [[f"P{n}", n] for n in range(count)])
    assert len(bars(at)) == count


def test_names_with_special_characters(show):
    rows = [["Côte: a.b[0]", 5], ["Uncle Bob's \\ pears", 7]]
    assert bars(show(["Product: name.x[1]", "Units (2021): a.b"], rows)) == [tuple(r) for r in rows]


def test_zero_and_negative_amounts(show):
    rows = [["Beverages", -450717], ["Produce", 0]]
    assert bars(show(["Category", "Change"], rows)) == [tuple(r) for r in rows]


# ---------- when there is no chart ----------

@pytest.mark.parametrize(("columns", "rows"), [
    pytest.param(["Product", "Units"], [["Chai", 5]], id="one row"),
    pytest.param(["Product", "Units"], [[f"P{n}", n] for n in range(21)], id="21 rows"),
    pytest.param(["Product", "Units"], [], id="no rows"),
    pytest.param(["Product", "Units", "Reorder level"], [["A", 1, 2], ["B", 3, 4]], id="two amounts"),
    pytest.param(["Product", "Country", "Units"], [["A", "x", 1], ["B", "y", 3]], id="two names"),
    pytest.param(["Year", "Category", "Units"], [[2021, "x", 1], [2022, "x", 3]], id="year and name"),
    pytest.param(["CustomerID", "Orders"], [["ALFKI", 1], ["QUICK", 3]], id="only an ID as a name"),
    pytest.param(["Customer", "Orders"], [["IT", 176], ["IT", 159]], id="the same name twice"),
    pytest.param(["Customer", "Orders"], [["IT", 176], [None, 159]], id="empty name"),
    pytest.param(["Customer", "Orders"], [["A", 176], ["B", None]], id="empty amount"),
    pytest.param(["Customer", "Orders"], [["A", 176], ["B", float("inf")]], id="infinity"),
    pytest.param(["Customer", "City"], [["A", "x"], ["B", "y"]], id="no amounts"),
    pytest.param(["Minimum", "Maximum"], [[1, 2], [3, 4]], id="no names"),
])
def test_no_chart(show, columns, rows):
    at = show(columns, rows)
    assert len(at.get(CHART)) == 0
    assert len(at.dataframe) == (1 if rows else 0)  # the table is still shown


def test_no_chart_for_a_cut_result(show):
    assert len(show(TOP_COLUMNS, TOP_ROWS, truncated=True).get(CHART)) == 0


@pytest.mark.parametrize("reason", ["max_steps", "rate_limit", "error"])
def test_no_chart_after_a_failed_answer(show, reason):
    assert len(show(TOP_COLUMNS, TOP_ROWS, reason=reason).get(CHART)) == 0


def test_a_chart_that_fails_does_not_hide_the_answer(show, monkeypatch, caplog):
    def fail(*args, **kwargs):
        raise ValueError("secret table data")

    monkeypatch.setattr(DeltaGenerator, "bar_chart", fail)
    monkeypatch.setattr(st, "bar_chart", fail)
    with caplog.at_level(logging.WARNING, logger="northwind.app"):
        at = show(TOP_COLUMNS, TOP_ROWS)
        at.run()  # drawn again: still logged only once
    assert len(at.dataframe) == 1
    assert len(at.get("download_button")) == 1
    logged = [r.getMessage() for r in caplog.records if "chart" in r.getMessage()]
    assert len(logged) == 1
    assert "ValueError" in logged[0]
    assert "secret table data" not in caplog.text
