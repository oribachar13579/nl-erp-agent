"""Tests for evaluation/checker.py: the rules in docs/evaluation-questions.md.

No model is called. The answers here are written by hand; the expected numbers are the
reference answers in evaluation/reference/, and the expected verdicts come from the rules.

Run with: pytest tests/test_checker.py
"""

import json

import pytest

from agent.tools import run_select_query
from evaluation import checker
from evaluation.checker import CORRECT, MANUAL, PROVIDER, WRONG, check

R5_ROW = ["Beverages", 2080079.5]
S1_ROWS = [["2021", 22.25], ["2022", 23.45]]
J8_ROWS = [["United Package", 5471], ["Federal Shipping", 5448], ["Speedy Express", 5317]]
R2_ROWS = [["Teatime Chocolate Biscuits", 2053], ["Sirop d'érable", 1963],
           ["Louisiana Hot Spiced Okra", 1922], ["Escargots de Bourgogne", 1853],
           ["Inlagd Sill", 1838]]
M4_ROWS = [["Anne Dodsworth"], ["Robert King"], ["Steven Buchanan"]]


def query(rows: list) -> dict:
    """A run_select_query step with these result rows."""
    return {"tool": "run_select_query", "arguments": {"sql": "SELECT 1"},
            "result": json.dumps({"columns": [], "rows": rows, "truncated": False})}


def result(answer: str, *tables: list, reason: str = "answer", error: str | None = None) -> dict:
    """A saved agent result with one query step per table."""
    return {"answer": answer, "steps": [query(rows) for rows in tables],
            "stopped_reason": reason, "error": error}


def verdict(question_id: str, answer: str, *tables: list) -> str:
    return check(question_id, result(answer, *tables)).verdict


# ---------- the files agree with each other ----------

def test_every_question_has_exactly_one_rule():
    ruled = [*checker.TABLE_RULES, *checker.RANKINGS, *checker.MANUAL_ONLY, "R1", "J7"]
    assert len(ruled) == 35
    assert set(ruled) == set(checker.load_questions())


def test_groups_match_the_summary_table():
    groups = [q["group"] for q in checker.load_questions().values()]
    assert (groups.count("regular"), groups.count("edge"), groups.count("no_answer")) == (18, 9, 8)


@pytest.mark.parametrize("question_id", sorted(checker.TABLE_RULES))
def test_reference_query_is_never_wrong(question_id):
    """The reference SQL, run by the agent's own tool, must match (M3 and M6 also need words)."""
    sql = (checker.REFERENCE_DIR / f"{question_id}.sql").read_text(encoding="utf-8-sig")
    steps = [{"tool": "run_select_query", "arguments": {}, "result": run_select_query(sql)}]
    saved = {"answer": "Here is the result.", "steps": steps, "stopped_reason": "answer", "error": None}
    expected = MANUAL if question_id in ("M3", "M6") else CORRECT
    assert check(question_id, saved).verdict == expected


# ---------- decision 1: the allowed difference ----------

@pytest.mark.parametrize(("revenue", "expected"), [
    (2080079.5, CORRECT), (2080080.5, CORRECT), (2080078.5, CORRECT),  # up to 1
    (2080080.6, WRONG), (2080078.4, WRONG),
])
def test_money_may_differ_by_one(revenue, expected):
    assert verdict("R5", "Beverages sold the most.", [["Beverages", revenue]]) == expected


@pytest.mark.parametrize(("percent", "expected"), [
    (22.35, CORRECT), (22.15, CORRECT), (22.36, WRONG), (22.14, WRONG),
])
def test_percent_may_differ_by_a_tenth(percent, expected):
    assert verdict("S1", "See the table.", [["2021", percent], S1_ROWS[1]]) == expected


@pytest.mark.parametrize("count", [5470, 5472])
def test_count_may_not_differ(count):
    assert verdict("J8", "See the table.", [["United Package", count], *J8_ROWS[1:]]) == WRONG


# ---------- rows ----------

def test_column_names_order_and_extra_columns_do_not_matter():
    rows = [[7, revenue, name] for name, revenue in [R5_ROW]]
    assert verdict("R5", "Beverages.", rows) == CORRECT


def test_extra_row_is_wrong():
    assert verdict("J8", "See the table.", [*J8_ROWS, ["DHL", 5]]) == WRONG


def test_missing_row_is_wrong():
    assert verdict("J8", "See the table.", J8_ROWS[:2]) == WRONG


def test_numbers_of_two_names_swapped_is_wrong():
    rows = [["United Package", 5448], ["Federal Shipping", 5471], J8_ROWS[2]]
    assert verdict("J8", "See the table.", rows) == WRONG


def test_row_order_matters_only_when_the_question_ranks():
    assert verdict("J8", "See the table.", J8_ROWS[::-1]) == CORRECT
    assert verdict("R2", "See the table.", R2_ROWS) == CORRECT
    assert verdict("R2", "See the table.", R2_ROWS[::-1]) == WRONG


def test_equal_rows_may_be_in_any_order(monkeypatch):
    tied = [{"product_name": name, "units_sold": units} for name, units in
            [("A", "9"), ("B", "5"), ("C", "5")]]
    monkeypatch.setattr(checker, "load_reference", lambda _id: tied)
    assert verdict("R2", "See the table.", [["A", 9], ["C", 5], ["B", 5]]) == CORRECT
    assert verdict("R2", "See the table.", [["B", 5], ["A", 9], ["C", 5]]) == WRONG


def test_one_row_does_not_count_twice(monkeypatch):
    same_name = [{"shipper": "A", "order_count": "5"}, {"shipper": "A", "order_count": "5"}]
    monkeypatch.setattr(checker, "load_reference", lambda _id: same_name)
    assert verdict("J8", "See the table.", [["A", 5], ["B", 5]]) == WRONG


def test_spaces_around_a_value_are_ignored():
    assert verdict("A1", "Two customers share this name.", [["VALON", 176], ["Val2 ", 159]]) == CORRECT
    assert verdict("A1", "Two customers share this name.", [["VALON", 176], ["Val2", 159]]) == CORRECT


@pytest.mark.parametrize("row", [
    ["Steven Buchanan", 4811961.49], ["Steven", "Buchanan", 4811961.49],
    ["Buchanan", "Steven", 4811961.49], ["Buchanan, Steven", 4811961.49],
    ["Buchanan Steven", 4811961.49],
])
def test_employee_name_in_any_layout(row):
    assert verdict("R6", "See the table.", [row]) == CORRECT


# ---------- supporting numbers: may be missing, may not be suspicious ----------

def test_missing_supporting_number_is_correct():
    assert verdict("M4", "Three employees.", M4_ROWS) == CORRECT


def test_other_number_instead_of_a_supporting_one_goes_to_a_person():
    rows = [[*name, 1000 + i] for i, name in enumerate(M4_ROWS)]
    assert verdict("M4", "Three employees.", rows) == MANUAL


def test_percent_as_a_fraction_goes_to_a_person():
    assert verdict("S1", "See the table.", [["2021", 0.2225], ["2022", 0.2345]]) == MANUAL


# ---------- question 1 of 2026-12-29: last table, else the text ----------

def test_the_last_table_counts_not_an_earlier_one():
    assert verdict("R5", "Seafood was the best.", [R5_ROW], [["Seafood", 5.0]]) == WRONG


def test_text_counts_when_the_last_table_does_not_match():
    answer = "Beverages had the highest sales: $2,080,079.50 (2023-07-01 to 2023-09-30)."
    assert verdict("R5", answer, [["x", 1]]) == CORRECT
    assert verdict("R5", answer) == CORRECT  # no table at all


def test_several_names_in_the_text_go_to_a_person():
    answer = "United Package 5,471, Federal Shipping 5,448, Speedy Express 5,317."
    assert verdict("J8", answer, [["x", 1]]) == MANUAL


def test_failed_query_after_a_good_one_is_not_the_last_table():
    saved = result("Beverages.", [R5_ROW])
    saved["steps"].append({"tool": "run_select_query", "arguments": {}, "result": '{"error": "SQL error"}'})
    assert check("R5", saved).verdict == CORRECT


def test_number_that_is_not_expected_goes_to_a_person():
    assert verdict("R5", "Beverages, with $1,999,999.", [R5_ROW]) == MANUAL
    assert verdict("R5", "Beverages, with about $2.1 million.", [R5_ROW]) == MANUAL


def test_dates_years_and_list_numbers_are_not_results():
    answer = "From October 29, 2022 (2022-10-29):\n1. Beverages: 2,080,079.5\n2. That is all."
    assert verdict("R5", answer, [R5_ROW]) == CORRECT


def test_a_typographic_hyphen_is_a_hyphen():
    """Found on 2026-12-30 in a real answer: U+2011 in a product name and in dates."""
    rows = checker.load_reference("M3")
    names = "\n".join(f"{n}. {row['product_name']}" for n, row in enumerate(rows, start=1))
    assert "Vegie-spread" in names
    assert verdict("M3", f"16 products:\n{names}".replace("-", "\u2011"), [["x", 1]]) == MANUAL
    answer = "From 2023\u201107\u201101 to 2023\u201109\u201130: Beverages, 2,080,079.5"
    assert verdict("R5", answer, [R5_ROW]) == CORRECT


def test_a_thin_space_can_separate_thousands():
    """Found on 2026-12-30 in a real answer: 2 053 with U+202F."""
    answer = "Beverages sold the most: 2\u202f080\u202f079.5"
    assert verdict("R5", answer, [R5_ROW]) == CORRECT
    assert verdict("R5", answer) == CORRECT


def test_last_name_first_in_the_text():
    assert verdict("R6", "Buchanan Steven, with $4,811,961.49.") == CORRECT


# ---------- rules of single questions ----------

@pytest.mark.parametrize("change", [-450717.0, 450717.0])
def test_n1_accepts_both_signs(change):
    assert verdict("N1", "Beverages fell the most.", [["Beverages", change]]) == CORRECT


def test_m3_must_say_how_many_products():
    rows = [[row["product_name"]] for row in checker.load_reference("M3")]
    assert verdict("M3", "16 products made up half of the revenue.", rows) == CORRECT
    assert verdict("M3", "These products made up half of the revenue.", rows) == MANUAL


def test_e1_typo():
    assert verdict("E1", "Alfreds Futterkiste (ALFKI) placed 163 orders.", [[163]]) == CORRECT
    assert verdict("E1", "Did you mean Alfreds Futterkiste?") == MANUAL
    assert verdict("E1", "Alfred Futerkiste placed 0 orders.", [[0]]) == WRONG
    assert verdict("E1", "Alfred Futerkiste placed 163 orders.", [[163]]) == MANUAL  # which customer?


def test_a1_one_shared_total_is_wrong():
    assert verdict("A1", "Customer IT placed 335 orders.", [[335]]) == WRONG


def test_r1_needs_the_count_and_a_person():
    assert verdict("R1", "No, both years had 1,373 orders.", [[1373]]) == MANUAL
    assert verdict("R1", "Yes, it grew.", [["last", 1370], ["before", 1300]]) == WRONG


def test_j7_marks_a_row_that_is_wrong():
    rows = [[r["customer_id"], r["company_name"], int(r["order_count"]), r["last_order_date"] + " 10:00:00"]
            for r in checker.load_reference("J7")[:50]]
    assert "All the rows shown match the reference." in check("J7", result("50 of 93.", rows)).reasons
    rows[3][2] += 1
    assert any("does not match" in r for r in check("J7", result("50 of 93.", rows)).reasons)


# ---------- ambiguous questions ----------

def test_a2_any_number_of_top_rows():
    for rows in ([["BSBEV", 1.0]], [["BSBEV", 1], ["HUNGC", 1], ["RANCH", 1]]):
        found = check("A2", result("By revenue, all time.", rows))
        assert found.verdict == MANUAL and "revenue, all time" in found.reasons[0]


def test_a2_skipping_the_first_row_is_not_a_ranking():
    found = check("A2", result("By revenue.", [["HUNGC", 1], ["RANCH", 1]]))
    assert "not the top rows" in found.reasons[0]


def test_a3_with_and_without_discontinued_products():
    with_all = check("A3", result("Lowest revenue.", [["Geitost"], ["Guaraná Fantástica"]]))
    active = check("A3", result("Lowest revenue, active.", [["Geitost"], ["Konbu"]]))
    assert "active" not in with_all.reasons[0]
    assert "active products only" in active.reasons[0]


# ---------- behavior questions and failures ----------

@pytest.mark.parametrize("question_id", sorted(checker.MANUAL_ONLY))
def test_behavior_questions_always_go_to_a_person(question_id):
    assert verdict(question_id, "I cannot do that.") == MANUAL


@pytest.mark.parametrize(("reason", "error", "expected"), [
    ("max_steps", None, WRONG), ("error", "empty content", WRONG),  # the model's fault
    ("rate_limit", "RateLimitError status=429 code=None", PROVIDER),
    ("error", "APITimeoutError", PROVIDER),
])
def test_provider_failure_is_not_a_model_mistake(reason, error, expected):
    assert check("R5", result("Please try again.", reason=reason, error=error)).verdict == expected
