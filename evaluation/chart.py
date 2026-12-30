"""Draw the comparison chart from summary.json, as an SVG file with no extra packages.

Usage (from the project folder), after grade.py:
    python evaluation/chart.py     writes evaluation/results/comparison.svg

Each dot is the share of correct answers; the line is the 95% Wilson interval.
"""

import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evaluation import run_evaluation as runner  # noqa: E402
from evaluation.grade import wilson  # noqa: E402

NAMES = {"nemotron-ultra-nvidia": "Nemotron 3 Ultra", "nemotron-nvidia": "Nemotron 3.5 Lightning"}
COLORS = {"nemotron-ultra-nvidia": "#257de0", "nemotron-nvidia": "#f47230"}  # tested for color blindness
ROWS = {"regular": "Regular questions", "edge": "Edge cases", "no_answer": "No answer in the data"}

WIDTH, LEFT, RIGHT = 960, 230, 150       # the plot is between LEFT and WIDTH - RIGHT
TOP, ROW_HEIGHT, MODEL_GAP = 128, 78, 26  # pixels from the top, per row, and between the two models
INK, MUTED, GRID = "#191919", "#666666", "#e3e3e3"


def x_position(share: float) -> float:
    """Pixel of a share between 0 and 1."""
    return round(LEFT + share * (WIDTH - LEFT - RIGHT), 1)


def text(x: float, y: float, value: str, size: int = 15, color: str = INK, extra: str = "") -> str:
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{escape(value)}</text>'


def mark(correct: int, total: int, y: float, color: str) -> list:
    """One model in one row: the interval, the dot and the numbers."""
    low, high = (x_position(value) for value in wilson(correct, total))
    center = x_position(correct / total)
    return [
        f'<line x1="{low}" x2="{high}" y1="{y}" y2="{y}" stroke="{color}" stroke-width="3" stroke-linecap="round"/>',
        f'<circle cx="{center}" cy="{y}" r="7" fill="{color}" stroke="#ffffff" stroke-width="2"/>',
        text(WIDTH - RIGHT + 24, y + 5, f"{correct}/{total}  ({correct / total:.0%})"),
    ]


def draw(summary: dict) -> str:
    """Return the whole chart as SVG text."""
    models = {key: summary["models"][key] for key in NAMES}
    total = next(iter(models.values()))["total"]
    rows = {"all": f"All {total} questions", **ROWS}
    bottom = TOP + len(rows) * ROW_HEIGHT
    title = "Correct answers of two models on the same questions"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {bottom + 78}" role="img" '
        f'aria-label="{title}" font-family="Inter, Segoe UI, Arial, sans-serif">',
        f'<rect width="{WIDTH}" height="{bottom + 78}" fill="#ffffff"/>',
        text(24, 36, title, 21, extra='font-weight="600"'),
        text(24, 62, "Dot: share of correct answers. Line: 95% Wilson interval.", 14, MUTED),
    ]
    for i, (key, name) in enumerate(NAMES.items()):
        parts += [f'<circle cx="{32 + i * 190}" cy="88" r="6" fill="{COLORS[key]}"/>', text(46 + i * 190, 93, name, 14)]
    for share in (0, 0.25, 0.5, 0.75, 1):
        x = x_position(share)
        parts += [f'<line x1="{x}" x2="{x}" y1="{TOP - 8}" y2="{bottom - 8}" stroke="{GRID}"/>',
                  text(x, bottom + 14, f"{share:.0%}", 13, MUTED, 'text-anchor="middle"')]
    for i, (group, label) in enumerate(rows.items()):
        y = TOP + i * ROW_HEIGHT + 22
        parts.append(text(24, y + MODEL_GAP / 2 + 5, label, 15, extra='font-weight="600"' if group == "all" else ""))
        for j, (key, model) in enumerate(models.items()):
            correct, count = (model["correct"], total) if group == "all" else model["groups"][group]
            parts += mark(correct, count, y + j * MODEL_GAP, COLORS[key])
    note = ("The intervals of all questions overlap, so this set cannot show which model is more reliable."
            if summary["intervals_overlap"] else "The intervals of all questions do not overlap.")
    parts += [text(24, bottom + 52, note, 14), "</svg>"]
    return "\n".join(parts)


def main() -> None:
    path = runner.RESULTS_DIR / "comparison.svg"
    path.write_text(draw(runner.load(runner.RESULTS_DIR / "summary.json")), encoding="utf-8")
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
