"""Turn the saved answers into results: check them, collect manual decisions, compare the models.

Usage (from the project folder), after both models finished:
    python evaluation/grade.py review     write review.html, the page for the manual decisions
    python evaluation/grade.py            write summary.md and summary.json

The review page never shows which model answered. No result is shown before every manual
decision is made, so nobody decides while knowing the score.
"""

import argparse
import csv
import hashlib
import json
import statistics
import sys
from math import sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evaluation import run_evaluation as runner  # noqa: E402
from evaluation.checker import (  # noqa: E402
    CORRECT,
    MANUAL,
    PROVIDER,
    REFERENCE_DIR,
    WRONG,
    check,
    last_table,
    load_questions,
)

TEMPLATE_PATH = Path(__file__).resolve().parent / "review_template.html"
DECISIONS_NAME = "manual_decisions.json"
GROUPS = ("regular", "edge", "no_answer")
MAX_REFERENCE_ROWS = 15  # enough to compare; A4 has more than 1,300 rows

Z_95 = 1.96  # normal quantile for a 95% interval

# docs/model-candidates.md, "Selection weights", set on 2026-12-28 before the run.
WEIGHTS = {"reliability": 0.7, "cost": 0.2, "integration": 0.1, "autonomy": 0.0}
RELIABILITY_STEPS = (0.95, 0.85, 0.70, 0.50)  # share correct for 5, 4, 3, 2 points
TIME_STEPS = (10, 20, 40, 60)                 # median seconds per question
REQUEST_STEPS = (3.5, 4.5, 5.5, 6.5)          # average requests per question
INTEGRATION_SCORE = 5  # both models are only a change in config.toml


class NotReady(Exception):
    """Something must be done first. The message says what."""


# ---------- statistics ----------

def wilson(correct: int, total: int, z: float = Z_95) -> tuple:
    """95% Wilson interval for a success rate."""
    rate, base = correct / total, 1 + z * z / total
    middle = (rate + z * z / (2 * total)) / base
    half = z * sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / base
    return max(0.0, middle - half), min(1.0, middle + half)


def overlap(first: tuple, second: tuple) -> bool:
    """True if two intervals share at least one point."""
    return first[0] <= second[1] and second[0] <= first[1]


def points_high(value: float, steps: tuple) -> int:
    """5 to 1 points when more is better."""
    return next((5 - i for i, step in enumerate(steps) if value >= step), 1)


def points_low(value: float, steps: tuple) -> int:
    """5 to 1 points when less is better."""
    return next((5 - i for i, step in enumerate(steps) if value <= step), 1)


# ---------- reading ----------

def load_records() -> dict:
    """Return {model: [record, ...]}. Stops if a model has not finished."""
    records = {}
    for model in runner.MODELS:
        paths = [runner.RESULTS_DIR / model / f"{question_id}.json" for question_id in load_questions()]
        done = [runner.load(path) for path in paths if path.exists()]
        done = [record for record in done if runner.is_done(record)]
        if len(done) < len(paths):
            raise NotReady(f"{model} has {len(done)} of {len(paths)} answers. Run it to the end first.")
        records[model] = done
    if len({record["fingerprint"] for done in records.values() for record in done}) != 1:
        raise NotReady("The answers come from different versions of the agent, so they cannot be compared.")
    return records


def final_attempt(record: dict) -> dict:
    return runner.counted(record)[-1]


def item_id(record: dict) -> str:
    """A code for one answer that does not tell which model gave it."""
    attempt = final_attempt(record)
    text = "|".join([record["model_key"], record["id"], attempt["started_at"], attempt["answer"]])
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def load_decisions() -> dict:
    path = runner.RESULTS_DIR / DECISIONS_NAME
    return runner.load(path)["decisions"] if path.exists() else {}


# ---------- the page for manual decisions ----------

def reference_for_page(question_id: str) -> dict | None:
    """The first reference rows, and the conclusion if there is one."""
    path = REFERENCE_DIR / f"{question_id}.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8-sig", newline="") as file:
        header, *rows = csv.reader(file)
    conclusion = REFERENCE_DIR / f"{question_id}_conclusion.txt"
    return {"columns": header, "rows": rows[:MAX_REFERENCE_ROWS], "total": len(rows),
            "conclusion": conclusion.read_text(encoding="utf-8-sig") if conclusion.exists() else ""}


def last_columns(attempt: dict) -> list:
    """Column names of the last result table."""
    for step in reversed(attempt["steps"]):
        try:
            data = json.loads(step["result"])
        except (TypeError, ValueError):
            continue
        if step["tool"] == "run_select_query" and isinstance(data, dict) and "rows" in data:
            return data["columns"]
    return []


def review_items(records: dict) -> list:
    """The answers a person must decide on: by question, and in a hidden order inside it."""
    questions, items = load_questions(), []
    for record in (record for done in records.values() for record in done):
        attempt = final_attempt(record)
        found = check(record["id"], attempt)
        if found.verdict != MANUAL:
            continue
        items.append({
            "item": item_id(record), "id": record["id"], "question": record["question"],
            "rule": questions[record["id"]]["correct_answer"], "check": found.reasons,
            "reference": reference_for_page(record["id"]), "answer": attempt["answer"],
            "columns": last_columns(attempt), "rows": last_table(attempt["steps"])})
    order = list(questions)
    return sorted(items, key=lambda item: (order.index(item["id"]), item["item"]))


def write_review() -> Path:
    items = review_items(load_records())
    data = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")  # no tag can close the script
    page = TEMPLATE_PATH.read_text(encoding="utf-8").replace("__ITEMS__", data)
    path = runner.RESULTS_DIR / "review.html"
    path.write_text(page, encoding="utf-8")
    print(f"{len(items)} answers need a decision.")
    return path


# ---------- results ----------

def verdicts(records: dict, decisions: dict) -> dict:
    """Return {model: {question id: verdict}}. Stops if a manual decision is missing."""
    result, missing = {}, 0
    for model, done in records.items():
        result[model] = {}
        for record in done:
            verdict = check(record["id"], final_attempt(record)).verdict
            if verdict == MANUAL:
                decision = decisions.get(item_id(record), {})
                verdict = decision.get("verdict")
                if verdict not in (CORRECT, WRONG) or not decision.get("note", "").strip():
                    missing += 1
            result[model][record["id"]] = verdict
    if missing:
        raise NotReady(f"{missing} answers still need a decision and a short reason. "
                       "Run: python evaluation/grade.py review")
    return result


def model_result(done: list, verdict: dict) -> dict:
    """Counts, intervals, time and requests of one model."""
    right = {record["id"]: verdict[record["id"]] == CORRECT for record in done}
    groups = {group: [right[r["id"]] for r in done if r["group"] == group] for group in GROUPS}
    seconds = [sum(a["elapsed_sec"] for a in runner.counted(record)) for record in done]
    requests = [sum(a["requests"] for a in runner.counted(record)) for record in done]
    correct, total = sum(right.values()), len(right)
    return {
        "correct": correct, "total": total, "wilson": wilson(correct, total),
        "groups": {group: [sum(values), len(values)] for group, values in groups.items()},
        "provider_failures": [q for q, v in verdict.items() if v == PROVIDER],
        "wrong": [q for q, v in verdict.items() if v == WRONG],
        "median_seconds": round(statistics.median(seconds), 1),
        "requests_per_question": round(statistics.mean(requests), 2),
        "requests_total": sum(requests),
    }


def add_scores(results: dict) -> dict:
    """Add the 1-5 scores and return the choice, by the rules set before the run."""
    first, second = results.values()
    same = overlap(first["wilson"], second["wilson"])
    pooled = (first["correct"] + second["correct"]) / (first["total"] + second["total"])
    for result in results.values():
        rate = pooled if same else result["correct"] / result["total"]
        scores = {
            "reliability": points_high(rate, RELIABILITY_STEPS),
            "cost": min(points_low(result["median_seconds"], TIME_STEPS),
                        points_low(result["requests_per_question"], REQUEST_STEPS)),
            "integration": INTEGRATION_SCORE,
        }
        result["scores"] = scores
        result["weighted"] = round(sum(WEIGHTS[name] * score for name, score in scores.items()), 2)
    chosen = max(results, key=lambda m: (results[m]["weighted"], -results[m]["median_seconds"]))
    return {"intervals_overlap": same, "chosen": chosen}


def percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def summary_text(results: dict, choice: dict) -> str:
    """The results as Markdown tables, for the repository and the report."""
    lines = ["# Evaluation results", "",
             "Made by `evaluation/grade.py` from the saved answers. Do not edit by hand.", "",
             "| Model | c/R | Wilson 95% | regular | edge | no_answer | provider failures |",
             "|---|---|---|---|---|---|---|"]
    for model, r in results.items():
        groups = " | ".join(f"{c}/{n}" for c, n in r["groups"].values())
        low, high = r["wilson"]
        lines.append(f"| {model} | {r['correct']}/{r['total']} | {percent(low)} - {percent(high)} "
                     f"| {groups} | {len(r['provider_failures'])} |")
    lines += ["", "| Model | Median seconds | Requests per question (M) | Requests in total |", "|---|---|---|---|"]
    lines += [f"| {m} | {r['median_seconds']} | {r['requests_per_question']} | {r['requests_total']} |"
              for m, r in results.items()]
    lines += ["", "| Criterion | Weight | " + " | ".join(results) + " |", "|---|---|" + "---|" * len(results)]
    for name, weight in WEIGHTS.items():
        cells = " | ".join(str(r["scores"].get(name, "not relevant")) for r in results.values())
        lines.append(f"| {name} | {weight} | {cells} |")
    lines.append("| **weighted total** | 1 | " + " | ".join(str(r["weighted"]) for r in results.values()) + " |")
    if choice["intervals_overlap"]:
        meaning = ("The intervals overlap, so with this set we cannot say which model is more reliable. "
                   "Both get the reliability score of their combined result, and the other criteria decide.")
    else:
        meaning = "The intervals do not overlap, so the difference in reliability is clear."
    lines += ["", meaning, "", f"Chosen model: **{choice['chosen']}**", ""]
    lines += [f"Wrong answers of {m}: {', '.join(r['wrong']) or 'none'}. "
              f"Provider failures: {', '.join(r['provider_failures']) or 'none'}.\n" for m, r in results.items()]
    return "\n".join(lines)


def write_summary() -> str:
    records = load_records()
    found = verdicts(records, load_decisions())
    results = {model: model_result(done, found[model]) for model, done in records.items()}
    choice = add_scores(results)
    text = summary_text(results, choice)
    (runner.RESULTS_DIR / "summary.md").write_text(text, encoding="utf-8")
    runner.save(runner.RESULTS_DIR / "summary.json", {"models": results, **choice, "verdicts": found})
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the saved answers and compare the models.")
    parser.add_argument("step", nargs="?", choices=["review", "summary"], default="summary")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if parser.parse_args().step == "review":
            print(f"Open this file in the browser: {write_review()}")
        else:
            print(write_summary())
    except NotReady as error:
        print(f"Not ready. {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
