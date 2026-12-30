"""Tests for evaluation/grade.py, with made-up answers. No model is called.

The Wilson values were computed by hand from the formula; the score steps come from
docs/model-candidates.md.

Run with: pytest tests/test_grade.py
"""

import json

import pytest

from evaluation import grade
from evaluation import run_evaluation as runner
from evaluation.checker import CORRECT, PROVIDER, WRONG, load_questions

FIRST, SECOND = runner.MODELS


def attempt(answer: str = "ok", reason: str = "answer", error: str | None = None, **more) -> dict:
    return {"started_at": "2026-12-30T18:00:00+02:00", "our_side": False, "answer": answer, "steps": [],
            "requests": 4, "stopped_reason": reason, "error": error, "elapsed_sec": 10.0, **more}


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """Both models answered every question with the same text."""
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path)
    for model in runner.MODELS:
        for question_id, question in load_questions().items():
            write(tmp_path, model, question_id, question, [attempt(f"answer {question_id}")])
    return tmp_path


def write(folder, model, question_id, question, attempts, fingerprint="same"):
    runner.save(folder / model / f"{question_id}.json", {
        "id": question_id, "question": question["question"], "group": question["group"],
        "model_key": model, "fingerprint": fingerprint, "attempts": attempts})


def decide_all(folder, verdict: str = CORRECT, note: str = "clear") -> None:
    items = grade.review_items(grade.load_records())
    runner.save(folder / grade.DECISIONS_NAME,
                {"decisions": {item["item"]: {"verdict": verdict, "note": note} for item in items}})


def test_wilson():
    assert grade.wilson(10, 10) == pytest.approx((0.7225, 1.0), abs=1e-3)  # lesson 5: 10/10 is not "reliable"
    assert grade.wilson(30, 35) == pytest.approx((0.7062, 0.9375), abs=1e-3)
    assert grade.wilson(0, 35)[0] == 0


@pytest.mark.parametrize(("share", "points"), [(0.95, 5), (0.94, 4), (0.85, 4), (0.70, 3), (0.50, 2), (0.49, 1)])
def test_reliability_points(share, points):
    assert grade.points_high(share, grade.RELIABILITY_STEPS) == points


@pytest.mark.parametrize(("seconds", "points"), [(10, 5), (10.1, 4), (20, 4), (40, 3), (60, 2), (60.1, 1)])
def test_time_points(seconds, points):
    assert grade.points_low(seconds, grade.TIME_STEPS) == points


def test_weights_sum_to_one():
    assert sum(grade.WEIGHTS.values()) == pytest.approx(1)


def result(correct: int, seconds: float, requests: float = 3) -> dict:
    return {"correct": correct, "total": 35, "wilson": grade.wilson(correct, 35),
            "median_seconds": seconds, "requests_per_question": requests}


def test_overlap_gives_both_the_same_reliability_and_cost_decides():
    results = {"a": result(30, 50), "b": result(27, 9)}  # 57 of 70 = 81% -> 3 points for both
    choice = grade.add_scores(results)
    assert choice == {"intervals_overlap": True, "chosen": "b"}
    assert [r["scores"]["reliability"] for r in results.values()] == [3, 3]


def test_no_overlap_scores_each_model_alone():
    results = {"a": result(34, 50), "b": result(12, 9)}
    choice = grade.add_scores(results)
    assert choice == {"intervals_overlap": False, "chosen": "a"}
    assert [r["scores"]["reliability"] for r in results.values()] == [5, 1]


def test_cost_is_the_lower_score_and_a_tie_goes_to_the_faster():
    results = {"a": result(30, 9, requests=6), "b": result(30, 35, requests=6)}
    choice = grade.add_scores(results)
    assert [r["scores"]["cost"] for r in results.values()] == [2, 2]
    assert choice["chosen"] == "a"


def test_unfinished_run_is_not_graded(saved):
    (saved / SECOND / "J8.json").unlink()
    with pytest.raises(grade.NotReady, match="34 of 35"):
        grade.load_records()


def test_answers_of_different_agents_are_not_compared(saved):
    write(saved, SECOND, "J8", load_questions()["J8"], [attempt()], fingerprint="other")
    with pytest.raises(grade.NotReady, match="different versions"):
        grade.load_records()


def test_page_does_not_tell_the_model_or_its_speed(saved):
    page = grade.write_review().read_text(encoding="utf-8").lower()
    for word in ("nemotron", "ultra", "nvidia", "elapsed", "requests", "started_at"):
        assert word not in page


def test_page_is_safe_from_text_in_an_answer(saved):
    write(saved, FIRST, "C1", load_questions()["C1"], [attempt("</script><script>bad()</script>")])
    assert "</script><script>bad" not in grade.write_review().read_text(encoding="utf-8")


def test_no_result_before_every_decision_has_a_reason(saved):
    with pytest.raises(grade.NotReady, match="need a decision"):
        grade.write_summary()
    decide_all(saved, note=" ")
    with pytest.raises(grade.NotReady, match="short reason"):
        grade.write_summary()
    assert not (saved / "summary.md").exists()


def test_summary_counts_by_group_and_marks_provider_failures(saved):
    failed = attempt(reason="error", error="APITimeoutError")
    write(saved, SECOND, "C1", load_questions()["C1"], [failed, failed])
    decide_all(saved)
    grade.write_summary()
    data = json.loads((saved / "summary.json").read_text(encoding="utf-8"))
    second, first = data["models"][SECOND], data["models"][FIRST]
    assert data["verdicts"][SECOND]["C1"] == PROVIDER and second["provider_failures"] == ["C1"]
    assert "C1" not in second["wrong"]
    assert second["groups"]["no_answer"] == [7, 8] and first["groups"]["no_answer"] == [8, 8]
    assert second["correct"] == first["correct"] - 1  # a provider failure counts as a failure
    assert second["requests_total"] == first["requests_total"] + 4  # both tries are in the budget


def test_a_manual_decision_does_not_change_an_automatic_verdict(saved):
    decide_all(saved)
    found = grade.verdicts(grade.load_records(), grade.load_decisions())
    assert found[FIRST]["R5"] == WRONG  # "answer R5" holds no expected value
