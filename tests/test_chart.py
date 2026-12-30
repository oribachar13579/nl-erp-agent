"""Tests for evaluation/chart.py: the chart shows the numbers it was given.

Run with: pytest tests/test_chart.py
"""

import xml.etree.ElementTree as ElementTree

import pytest

from evaluation import chart


def summary(overlap: bool = True) -> dict:
    groups = {"regular": [9, 18], "edge": [9, 9], "no_answer": [0, 8]}
    model = {"correct": 18, "total": 35, "groups": groups}
    return {"models": dict.fromkeys(chart.NAMES, model), "intervals_overlap": overlap}


def test_chart_is_valid_svg_with_the_given_numbers():
    svg = chart.draw(summary())
    texts = [node.text for node in ElementTree.fromstring(svg).iter() if node.tag.endswith("text")]
    for expected in ("18/35  (51%)", "9/18  (50%)", "9/9  (100%)", "0/8  (0%)", *chart.NAMES.values()):
        assert expected in texts


def test_a_half_is_in_the_middle_of_the_axis():
    assert chart.x_position(0.5) == pytest.approx((chart.x_position(0) + chart.x_position(1)) / 2)


@pytest.mark.parametrize(("overlap", "words"), [(True, "overlap, so"), (False, "do not overlap")])
def test_the_note_says_if_the_intervals_overlap(overlap, words):
    assert words in chart.draw(summary(overlap))
