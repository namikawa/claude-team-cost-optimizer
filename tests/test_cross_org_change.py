"""増減の境目と、過半数の判定が変わる条件を検査する。"""

from dataclasses import replace

import pytest

from seat_analyzer.cross_org import (
    Change,
    Check,
    Direction,
    Judgment,
    judge_change,
    person_direction,
    person_directions,
)

_EARLY = ("2025-01", "2025-02", "2025-03")
_RECENT = ("2025-07", "2025-08", "2025-09")
_GROWING = (3, 3, 3, 6, 6, 6)
_STABLE = (3, 3, 3, 3, 3, 3)
_SHRINKING = (6, 6, 6, 3, 3, 3)


def _people(rows, early=_EARLY, recent=_RECENT):
    return tuple(dict(zip((*early, *recent), row, strict=True)) for row in rows)


def _judge(people, early=_EARLY, recent=_RECENT):
    return judge_change(people, early, recent, rate=0.2, check_rates=(0.1, 0.3), minimum=1)


def test_person_directions_preserves_people_order():
    """全員の増・小幅・減を入力した人の順に返す。"""
    people = _people((_SHRINKING, _GROWING, _STABLE))
    assert person_directions(people, _EARLY, _RECENT, rate=0.2, minimum=1) == (
        Direction.DECREASED, Direction.INCREASED, Direction.SMALL,
    )


@pytest.mark.parametrize(("before", "after", "m", "n", "rate", "expected"), [
    pytest.param(10, 13, 3, 3, 0.2, Direction.INCREASED, id="minimum-boundary"),
    pytest.param(10, 12, 3, 3, 0.2, Direction.SMALL, id="below-minimum"),
    pytest.param(13, 10, 3, 3, 0.2, Direction.DECREASED, id="decrease-boundary"),
    pytest.param(25, 30, 3, 3, 0.2, Direction.INCREASED, id="rate-boundary"),
    pytest.param(25, 29, 3, 3, 0.2, Direction.SMALL, id="below-rate"),
    pytest.param(20, 24, 3, 3, 0.2, Direction.INCREASED, id="before-division"),
    pytest.param(0, 3, 3, 3, 0.2, Direction.INCREASED, id="zero-baseline"),
    pytest.param(0, 2, 3, 3, 0.2, Direction.SMALL, id="zero-baseline-below-minimum"),
    pytest.param(12, 12, 4, 3, 0.2, Direction.INCREASED, id="unequal-lengths"),
    pytest.param(12, 11, 4, 3, 0.2, Direction.SMALL, id="unequal-lengths-below-minimum"),
    pytest.param(10, 13, 3, 3, 0.3, Direction.INCREASED, id="rate-30"),
    pytest.param(40, 44, 3, 3, 0.1, Direction.INCREASED, id="rate-10"),
    pytest.param(100, 107, 3, 3, 0.07, Direction.INCREASED, id="rate-07"),
])
def test_person_direction_boundaries(before, after, m, n, rate, expected):
    """期間の長さが異なる値と小数の割合でも、境目を割り算の前に判定する。"""
    assert person_direction(before, after, m, n, rate=rate, minimum=1) is expected


@pytest.mark.parametrize(
    ("rows", "early", "counts", "judgment", "changed_by", "months", "untestable", "certain"), [
        pytest.param(
            (_GROWING,) * 3, _EARLY, (3, 0, 0), Judgment.INCREASED, (), (), (), True,
            id="certain",
        ),
        pytest.param(
            (_GROWING, _GROWING, _STABLE), _EARLY, (2, 1, 0), Judgment.INCREASED,
            (Check.PERSON,), (), (), False, id="person",
        ),
        pytest.param(
            ((3, 3, 3, 3, 3, 9),) * 3, _EARLY, (3, 0, 0), Judgment.INCREASED,
            (Check.MONTH,), ("2025-09",), (), False, id="recent-month",
        ),
        pytest.param(
            ((20, 20, 20, 25, 25, 25),) * 3, _EARLY, (3, 0, 0), Judgment.INCREASED,
            (Check.RATE,), (), (), False, id="high-rate",
        ),
        pytest.param(
            ((20, 20, 20, 23, 23, 23),) * 3, _EARLY, (0, 3, 0), Judgment.MIXED,
            (Check.RATE,), (), (), False, id="low-rate",
        ),
        pytest.param(
            ((20, 20, 20, 20, 20, 35),) * 2 + (_STABLE,), _EARLY, (2, 1, 0), Judgment.INCREASED,
            (Check.PERSON, Check.MONTH, Check.RATE), ("2025-09",), (), False, id="all",
        ),
        pytest.param(
            ((3, 3, 5, 3, 3, 1),) * 3, _EARLY, (0, 0, 3), Judgment.DECREASED,
            (Check.MONTH,), ("2025-03", "2025-09"), (), False, id="both-periods",
        ),
        pytest.param(
            ((3, 6, 6, 6),) * 3, _EARLY[:1], (3, 0, 0), Judgment.INCREASED,
            (), (), (Check.MONTH,), False, id="untestable",
        ),
        pytest.param(
            ((3, 3, 3, 9),) * 3, _EARLY[:1], (3, 0, 0), Judgment.INCREASED,
            (Check.MONTH,), ("2025-09",), (Check.MONTH,), False, id="partly-untestable",
        ),
        pytest.param(
            (_GROWING,) * 2 + (_STABLE,) * 2, _EARLY, (2, 2, 0), Judgment.MIXED,
            (Check.PERSON,), (), (), False, id="half-increased",
        ),
        pytest.param(
            (_SHRINKING,) * 2 + (_STABLE,) * 2, _EARLY, (0, 2, 2), Judgment.MIXED,
            (Check.PERSON,), (), (), False, id="half-decreased",
        ),
        pytest.param(
            (_GROWING,) * 3 + (_STABLE,), _EARLY, (3, 1, 0), Judgment.INCREASED,
            (), (), (), True, id="one-small",
        ),
    ],
)
def test_judge_change_checks(
    rows, early, counts, judgment, changed_by, months, untestable, certain,
):
    """人数から判定し、外す人・月と変えた割合が判定に及ぼす影響を残す。"""
    change = _judge(_people(rows, early), early)
    assert (change.increased, change.small, change.decreased) == counts
    assert change.judgment is judgment
    assert change.changed_by == changed_by
    assert change.changed_months == months
    assert change.untestable == untestable
    assert change.certain is certain


def test_judge_change_order():
    """人や月の順を入れ替えても、判定と変わった月の順は同じになる。"""
    people = _people(((3, 3, 5, 3, 3, 1),) * 3 + (_STABLE,))
    expected = _judge(people)
    assert expected.changed_months == ("2025-03", "2025-09")
    assert _judge(people[::-1], _EARLY[::-1], _RECENT[::-1]) == expected


@pytest.mark.parametrize(("size", "early", "recent"), [
    (1, _EARLY, _RECENT), (2, (), _RECENT), (2, _EARLY, ()),
])
def test_judge_change_rejects_insufficient_inputs(size, early, recent):
    """1人だけ、またはどちらかの期間に月が無い比較を拒む。"""
    with pytest.raises(ValueError, match="2人以上"):
        _judge(_people((_GROWING,) * size), early, recent)


@pytest.mark.parametrize("fields", [
    {"changed_months": ("2025-07",)},
    {"changed_by": (Check.MONTH,)},
    {"changed_by": (Check.MONTH,), "changed_months": ("2025-09", "2025-07")},
    {"changed_by": (Check.MONTH,), "changed_months": ("2025-07", "2025-07")},
    {"changed_by": (Check.RATE, Check.PERSON)},
    {"untestable": (Check.MONTH, Check.MONTH)},
    {"small": -1},
])
def test_change_rejects_inconsistent_fields(fields):
    """理由と月の組み合わせ、並び順、重複、負の人数を拒む。"""
    with pytest.raises(ValueError):
        replace(Change(3, 0, 0, (), (), ()), **fields)
