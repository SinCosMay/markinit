from dataclasses import replace
from datetime import date, timedelta

import pytest
from markinit.policy_model import (
    PolicyWindow,
    adjustment_interval,
    chronological_scores,
    fit_policy,
    revised_probability,
    sparse_policy_validated,
)


def windows() -> list[PolicyWindow]:
    start = date(2022, 4, 1)
    rows = []
    for index in range(8):
        day = start + timedelta(days=index * 40)
        win = int(index % 2 == 0)
        rows.append(PolicyWindow(day, day + timedelta(days=30), 50 if win else -50, 0.48 if win else 0.52, win, 0.01))
    return rows


def test_sparse_validation_uses_strictly_matured_outcomes_and_requires_four_scores():
    rows = windows()
    assert not sparse_policy_validated(chronological_scores(rows[:-1]))
    scored = chronological_scores(rows)
    assert len(scored) == 4 and sparse_policy_validated(scored)
    late = replace(rows[3], end=rows[4].decision)
    delayed = chronological_scores([*rows[:3], late, *rows[4:]])
    assert [score.window for score in delayed] == rows[5:]
    assert not sparse_policy_validated(delayed)
    changed_future = [*rows[:-1], replace(rows[-1], outcome=1)]
    assert [score.candidate for score in chronological_scores(changed_future)] == [score.candidate for score in scored]


def test_sparse_fit_is_bounded_and_discloses_uncapped_uncertainty():
    slope, error = fit_policy(windows())
    assert fit_policy([]) == (0, 1)
    assert slope > 0
    assert revised_probability(0.5, 50, slope) == pytest.approx(0.54)
    assert revised_probability(0.5, -50, slope) == pytest.approx(0.46)
    low, high = adjustment_interval(0.5, -50, slope, error)
    assert low < high and low < -0.04
