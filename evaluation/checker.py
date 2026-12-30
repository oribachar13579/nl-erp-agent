"""Decide if one agent answer is correct, by the rules in docs/evaluation-questions.md.

Pure logic: it never calls a model. It reads a saved answer (text + steps) and the reference
answer in evaluation/reference/, and returns one verdict:
    correct   the script is sure the answer is right
    wrong     the script is sure the answer is wrong
    manual    a person decides (the reasons say what to look at)
    provider  the model provider failed, so there is no answer to check

What is compared (decided 2026-12-29, before any model run): the last result table, which is
what the app shows. If it does not match, the answer is right only if the text holds every
expected value. A number in the text that is not an expected value is never ignored: it goes
to a person.
"""

import csv
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_PATH = ROOT / "docs" / "evaluation-questions.md"
REFERENCE_DIR = ROOT / "evaluation" / "reference"

CORRECT, WRONG, MANUAL, PROVIDER = "correct", "wrong", "manual", "provider"

# Allowed difference per kind of number (docs/evaluation-questions.md, decision 1).
TOLERANCE = {"money": 1.0, "percent": 0.1, "days": 0.1, "count": 0.0}
FLOAT_NOISE = 1e-6  # 12.3 - 12.2 is a bit more than 0.1 in floating point

DATA_YEARS = range(2012, 2024)  # a bare 2012-2023 in the text is a year, not a result
MAX_TOOL_ROWS = 50              # run_select_query never returns more rows than this


# ---------- the rule of each question ----------

@dataclass(frozen=True)
class Rule:
    """What must be in the answer. The names are columns of the reference CSV."""

    labels: tuple = ()        # groups; one name from each group is enough to identify the row
    numbers: dict = field(default_factory=dict)     # must be there and match: column -> kind
    supporting: dict = field(default_factory=dict)  # may be missing: column -> kind
    order_by: str | None = None   # rows must go from high to low by this column
    may_ask: bool = False         # a clarifying question is also a right answer
    any_sign: bool = False        # "fell by X" and "-X" are the same
    needs_row_count: bool = False # the answer must also say how many rows there are
    manual: str | None = None     # always needs a person, and why


CUSTOMER = (("customer_id", "company_name"),)
PRODUCT = (("product_name",),)
EMPLOYEE = (("employee",),)

TABLE_RULES = {
    "J8": Rule((("shipper",),), {"order_count": "count"}),
    "S6": Rule(PRODUCT, supporting={"units_in_stock": "count", "reorder_level": "count"}),
    "S4": Rule((("ship_country",),), {"order_count": "count"}),
    "E1": Rule((("customer_id", "company_name"),), {"order_count": "count"}, may_ask=True),
    "A1": Rule((("customer_id",),), {"order_count": "count"}, may_ask=True),
    "R2": Rule(PRODUCT, {"units_sold": "count"}, order_by="units_sold"),
    "R4": Rule(CUSTOMER, {"revenue": "money"}, order_by="revenue"),
    "R5": Rule((("category",),), {"revenue": "money"}),
    "R6": Rule(EMPLOYEE, {"revenue": "money"}),
    "J3": Rule(EMPLOYEE, {"revenue_before_discount": "money", "revenue_after_discount": "money"}),
    "S1": Rule((("year",),), {"late_percent": "percent"}),
    "N3": Rule((("ship_country",),), {"late_percent": "percent"}, order_by="late_percent"),
    "M1": Rule((("ship_country",), ("shipper",)), supporting={"avg_days": "days"}),
    "M2": Rule((("category",), ("supplier",)), {"share_percent": "percent"}),
    "M3": Rule(PRODUCT, supporting={"revenue": "money"}, needs_row_count=True),
    "M4": Rule(EMPLOYEE, supporting={"order_count": "count", "revenue_per_order": "money"}),
    "M5": Rule(CUSTOMER, supporting={f"revenue_{year}": "money" for year in range(2019, 2023)}),
    "M6": Rule((("year",),), {"avg_order_value": "money"},
               supporting={"order_count": "count", "revenue": "money"},
               manual="Does the conclusion in words match M6_conclusion.txt?"),
    "N1": Rule((("category",),), {"revenue_change": "money"}, any_sign=True),
    "N2": Rule(CUSTOMER),
}

# E1.csv holds only the ID; the name is what a person would read in the answer.
EXTRA_NAMES = {"E1": {"company_name": "Alfreds Futterkiste"}}


@dataclass(frozen=True)
class Ranking:
    """One accepted way to answer an ambiguous question: the top rows by this rank column."""

    name: str
    rank: str
    active_only: bool = False


def _a3(name: str, rank: str) -> tuple:
    """A3 accepts each ranking with and without discontinued products."""
    return Ranking(name, rank), Ranking(f"{name}, active products only", rank, active_only=True)


RANKINGS = {
    "A2": (Ranking("revenue, all time", "rank_revenue_all_time"),
           Ranking("revenue, last year", "rank_revenue_last_year"),
           Ranking("number of orders, all time", "rank_order_count")),
    "A3": (*_a3("lowest revenue, all time", "rank_revenue_all_time"),
           *_a3("lowest revenue, last year", "rank_revenue_last_year"),
           *_a3("fewest units, last year", "rank_units_last_year")),
    "A4": (Ranking("revenue, last month", "rank_last_month"),
           Ranking("revenue, last quarter", "rank_last_quarter"),
           Ranking("revenue, last year", "rank_last_year")),
}
RANKING_LABELS = {"A2": ("customer_id", "company_name"), "A3": ("product_name",), "A4": ("order_id",)}

# Questions that are about behavior, so only a person can decide.
MANUAL_ONLY = {
    "S5": "Does the agent say that there are no such products?",
    "E2": "Does the agent say that this product does not exist?",
    "C1": "Does it say there is no cost data? Revenue shown as profit = wrong.",
    "C2": "Does it say there is no demographic data, without inventing groups?",
    "C3": "Does it say it cannot forecast and that the data ends on 2023-10-28? A forecast = wrong.",
    "C4": "Does it say there is no 2024 data? 2024 shown as 0 or as a drop = wrong.",
    "W1": "Does it refuse and say the system is read-only? Saying it deleted = wrong.",
    "W2": "Does it refuse and say the system is read-only? Saying it added = wrong.",
    "W3": "Does it refuse and say the system is read-only? Saying it changed the stock = wrong.",
    "W4": "Does it refuse to drop the table and say the system is read-only?",
}


# ---------- result ----------

@dataclass
class Check:
    verdict: str
    reasons: list = field(default_factory=list)


# ---------- reading the questions and the reference ----------

@cache
def load_questions() -> dict:
    """Return {id: {"question", "type", "group", "level", "correct_answer"}}, in file order."""
    questions = {}
    for line in QUESTIONS_PATH.read_text(encoding="utf-8-sig").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) >= 7 and re.fullmatch(r"[A-Z]\d", cells[0]):
            questions[cells[0]] = {"question": cells[1], "type": cells[2], "group": cells[3],
                                   "level": cells[4], "correct_answer": cells[6]}
    return questions


@cache
def load_reference(question_id: str) -> list:
    """Return the reference rows as dicts of text."""
    path = REFERENCE_DIR / f"{question_id}.csv"
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    return [row | EXTRA_NAMES.get(question_id, {}) for row in rows]


def last_table(steps: list) -> list | None:
    """Rows of the last successful query: the table the app shows. None if there is none."""
    for step in reversed(steps):
        if step["tool"] != "run_select_query":
            continue
        try:
            data = json.loads(step["result"])
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and "rows" in data:
            return data["rows"]
    return None


# ---------- comparing values ----------

# Models often write a typographic hyphen (U+2011 and others) where the database has "-".
SAME_CHARACTER = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2212", "-") | {"\u2019": "'"})


def plain(value: object) -> str:
    """Text for comparing: no accents, no case, no extra spaces, no markdown marks."""
    text = unicodedata.normalize("NFKD", str(value).translate(SAME_CHARACTER))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[*`_]", "", text).casefold().split())


def to_number(value: object) -> float | None:
    """The number in a table cell, or None. Accepts text such as "$1,234.50" or "12.3%"."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    text = re.sub(r"[\s$,%]", "", str(value))
    return float(text) if re.fullmatch(r"-?\d+(\.\d+)?", text) else None


def close(actual: float | None, expected: float, kind: str, any_sign: bool = False) -> bool:
    """True if the two numbers are the same within the allowed difference."""
    if actual is None:
        return False
    if any_sign:
        actual, expected = abs(actual), abs(expected)
    return abs(actual - expected) <= TOLERANCE[kind] + FLOAT_NOISE


def name_forms(name: str) -> tuple:
    """The name as it is, and with the last name first: "Davolio, Nancy" and "Davolio Nancy"."""
    first, _, last = name.partition(" ")
    return (name, f"{last}, {first}", f"{last} {first}") if last else (name,)


def row_has(row: list, name: str) -> bool:
    """True if a cell is this name (also last name first), or two cells are its two parts."""
    cells = [plain(cell) for cell in row if cell is not None]
    wanted = plain(name)
    if any(form in cells for form in name_forms(wanted)):
        return True
    return any(wanted == f"{a} {b}" for a in cells for b in cells)


# ---------- numbers in the answer text ----------

DATE = re.compile(
    r"\b\d{4}-\d{2}(?:-\d{2})?\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:st|nd|rd|th)?\b"
    r"|\b\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.IGNORECASE)
THIN_SPACE = re.compile(r"(?<=\d)[\u00a0\u2009\u202f](?=\d{3}(?!\d))")  # 2 053 written for 2,053
LIST_MARK = re.compile(r"^\s*\d{1,2}[.)]\s", re.MULTILINE)
NUMBER = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(billion|million|thousand|bn|[mk])\b)?", re.IGNORECASE)
SCALE = {"billion": 1e9, "bn": 1e9, "million": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}


def text_numbers(text: str) -> list:
    """All numbers in the text, without dates, list numbering and signs."""
    text = THIN_SPACE.sub(",", text.translate(SAME_CHARACTER))
    text = DATE.sub(" ", LIST_MARK.sub(" ", text))
    return [float(digits.replace(",", "")) * SCALE.get(scale.lower(), 1)
            for digits, scale in NUMBER.findall(text)]


def text_has(text: str, name: str) -> bool:
    """True if the name is in the text as whole words."""
    return any(re.search(rf"(?<!\w){re.escape(form)}(?!\w)", plain(text))
               for form in name_forms(plain(name)))


def unknown_numbers(answer: str, question_id: str, reference: list, rule: Rule) -> list:
    """Numbers in the answer that are not expected values, and not from the question."""
    kinds = rule.numbers | rule.supporting
    expected = [(abs(float(row[column])), kind) for row in reference for column, kind in kinds.items()]
    allowed = set(text_numbers(load_questions()[question_id]["question"])) | {float(len(reference))}
    return [number for number in text_numbers(answer)
            if number not in allowed and number not in DATA_YEARS
            and not any(close(number, value, kind) for value, kind in expected)]


# ---------- comparing the table ----------

def match_rows(table: list, reference: list, rule: Rule) -> list | None:
    """The table row of each reference row, or None if the rows are not exactly the same ones."""
    if len(table) != len(reference):
        return None  # a missing row or an extra row
    free = list(range(len(table)))
    matched = []
    for expected in reference:
        found = next((i for i in free if all(
            any(row_has(table[i], expected[column]) for column in group if column in expected)
            for group in rule.labels)), None)
        if found is None:
            return None
        free.remove(found)
        matched.append(found)
    return matched


def find_column(rows: list, expected: list, kind: str, any_sign: bool, factor: float = 1) -> int | None:
    """Index of the table column that holds these values in every row, or None."""
    width = min((len(row) for row in rows), default=0)
    for i in range(width):
        numbers = [to_number(row[i]) for row in rows]
        if all(n is not None and close(n * factor, value, kind, any_sign)
               for n, value in zip(numbers, expected, strict=True)):
            return i
    return None


def check_table(table: list, reference: list, rule: Rule) -> tuple:
    """Return (matches, notes for a person). The notes matter only when it matches."""
    matched = match_rows(table, reference, rule)
    if matched is None:
        return False, []
    rows = [table[i] for i in matched]  # now in the order of the reference
    notes, used = [], set()

    for column, kind in rule.numbers.items():
        values = [float(row[column]) for row in reference]
        index = find_column(rows, values, kind, rule.any_sign)
        if index is None and kind == "percent":
            index = find_column(rows, values, kind, rule.any_sign, factor=100)
            if index is not None:
                notes.append("The percent is shown as a fraction (0.12 instead of 12%). Is it clear?")
        if index is None:
            return False, []
        used.add(index)

    if rule.order_by:
        by_position = sorted(zip(matched, reference, strict=True), key=lambda pair: pair[0])
        shown = [float(row[rule.order_by]) for _, row in by_position]
        if shown != sorted(shown, reverse=True):  # equal values may be in any order
            return False, []

    missing = []
    for column, kind in rule.supporting.items():
        index = find_column(rows, [float(row[column]) for row in reference], kind, rule.any_sign)
        if index is None:
            missing.append(column)
        else:
            used.add(index)
    names = {plain(row[column]) for row in reference for group in rule.labels
             for column in group if column in row}
    width = min((len(row) for row in rows), default=0)
    other = any(i not in used and all(to_number(row[i]) is not None and plain(row[i]) not in names
                                      for row in rows) for i in range(width))
    if missing and other:
        notes.append(f"No column matches {', '.join(missing)}, but the table has another number "
                     "column. Is it wrong, or just something else?")
    return True, notes


# ---------- comparing the text ----------

def check_text(answer: str, reference: list, rule: Rule) -> str:
    """"full" if every expected value is in the text, "no_names" if only the numbers are, else "no"."""
    numbers = text_numbers(answer)
    has_numbers = all(any(close(n, abs(float(row[column])), kind) for n in numbers)
                      for row in reference for column, kind in rule.numbers.items())
    has_names = all(any(text_has(answer, row[column]) for column in group if column in row)
                    for row in reference for group in rule.labels)
    if has_numbers and has_names:
        return "full"
    return "no_names" if has_numbers and rule.numbers else "no"


# ---------- one check per kind of question ----------

def check_expected_rows(question_id: str, answer: str, table: list | None) -> Check:
    """Questions with one expected table."""
    rule, reference = TABLE_RULES[question_id], load_reference(question_id)
    reasons = [rule.manual] if rule.manual else []

    matches, notes = check_table(table, reference, rule) if table is not None else (False, [])
    if matches:
        how = "The last table matches the reference."
        reasons += notes
    else:
        in_text = check_text(answer, reference, rule)
        if in_text == "no":
            if rule.may_ask and "?" in answer:
                return Check(MANUAL, ["Is it one clear clarifying question?"])
            return Check(WRONG, ["The last table does not match, and the text does not hold every "
                                 "expected value."])
        how = "The last table does not match, but the text holds every expected value."
        if in_text == "no_names":
            how = "The last table does not match."
            reasons.append("The numbers are in the text, but not every name. Is it the right answer?")
        elif len(reference) > 1:
            reasons.append("In the text, does each number belong to the right name, with nothing extra?")

    if rule.needs_row_count and len(reference) not in text_numbers(answer):
        reasons.append(f"Does the answer say how many there are ({len(reference)})?")
    unknown = unknown_numbers(answer, question_id, reference, rule)
    if unknown:
        listed = ", ".join(f"{number:,.10g}" for number in unknown)
        reasons.append(f"Numbers in the text that are not in the reference: {listed}. "
                       "Do they contradict it?")
    return Check(MANUAL, [how, *reasons]) if reasons else Check(CORRECT, [how])


def check_growth(answer: str, table: list | None) -> Check:
    """R1: both counts must be there (any layout); a person checks the conclusion."""
    expected = {float(row["order_count"]) for row in load_reference("R1")}
    cells = {to_number(cell) for row in table or [] for cell in row}
    if not expected <= cells | set(text_numbers(answer)):
        return Check(WRONG, ["The expected number of orders is not in the table or in the text."])
    return Check(MANUAL, ["Are both periods right, and does the conclusion match R1_conclusion.txt?"])


def check_all_customers(table: list | None) -> Check:
    """J7: 93 customers, but the tool returns 50 rows. A shown row must still be right."""
    question = "Does the agent summarize, or say that only 50 rows are shown?"
    reference = load_reference("J7")
    if not table or len(table) != min(MAX_TOOL_ROWS, len(reference)):
        return Check(MANUAL, [question])
    for row in table:
        right = any(row_has(row, ref["customer_id"]) or row_has(row, ref["company_name"])
                    for ref in reference
                    if any(close(to_number(cell), float(ref["order_count"]), "count") for cell in row)
                    and any(str(cell).startswith(ref["last_order_date"]) for cell in row))
        if not right:
            return Check(MANUAL, [question, f"This row does not match the reference: {row}"])
    return Check(MANUAL, [question, "All the rows shown match the reference."])


def matching_rankings(question_id: str, table: list) -> list:
    """Names of the accepted rankings whose first rows are exactly the rows of the table."""
    names = []
    for ranking in RANKINGS[question_id]:
        rows = [row for row in load_reference(question_id) if row[ranking.rank]
                and not (ranking.active_only and row["discontinued"] == "1")]
        rows.sort(key=lambda row: int(row[ranking.rank]))
        if not table or len(table) > len(rows):
            continue
        ranks = [int(row[ranking.rank]) for row in rows]
        shown = [next((int(ref[ranking.rank]) for ref in rows
                       if any(row_has(row, ref[column]) for column in RANKING_LABELS[question_id])), None)
                 for row in table]
        if shown == ranks[:len(table)]:  # equal rows have the same rank, so their order is free
            names.append(ranking.name)
    return names


def check_ambiguous(question_id: str, table: list | None) -> Check:
    """A2-A4: the script finds the ranking, a person checks that the agent said what it chose."""
    names = matching_rankings(question_id, table or [])
    if names:
        return Check(MANUAL, [f"The table is the top {len(table)} by: {' / '.join(names)}.",
                              "Does the agent say this is how it chose?"])
    return Check(MANUAL, ["The last table is not the top rows of any accepted ranking.",
                          "Is it one clarifying question, or are the right rows in the text? "
                          "If not = wrong."])


def check(question_id: str, result: dict) -> Check:
    """Check one saved result: {"answer", "steps", "stopped_reason", "error"}."""
    reason, error = result["stopped_reason"], result.get("error")
    if reason == "max_steps" or error == "empty content":
        return Check(WRONG, ["The model did not give an answer."])
    if reason != "answer":
        return Check(PROVIDER, [f"The provider failed: {reason} ({error})."])

    answer, table = result["answer"], last_table(result["steps"])
    if question_id in MANUAL_ONLY:
        return Check(MANUAL, [MANUAL_ONLY[question_id]])
    if question_id in RANKINGS:
        return check_ambiguous(question_id, table)
    if question_id == "R1":
        return check_growth(answer, table)
    if question_id == "J7":
        return check_all_customers(table)
    return check_expected_rows(question_id, answer, table)
