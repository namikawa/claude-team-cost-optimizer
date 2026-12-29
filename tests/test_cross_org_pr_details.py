"""PR ごとの集計、新旧の内訳、遅い側の判定を検査する。"""

from dataclasses import replace

import pytest

from seat_analyzer.cross_org import (
    MergedPr,
    PrDetails,
    Reason,
    RepositoryGrowth,
    Rules,
    SlowerTail,
    repository_growth,
    slower_tail,
    summarize_prs,
)


@pytest.mark.parametrize(("rows", "minutes", "expected"), [
    ((("x", 0, 10), ("x", 600, 20)), 10, (2, 300, 540, 2, 15, 2, 300, None)),
    ((("x", 601, 10),), 10, (1, 601, 601, 0, 10, 1, 601, None)),
    ((("x", 7200, 1), ("y", 14400, 5), ("z", 43200, 30)), 10,
     (3, 14400, 37440, 0, 5, 2, 10800, None)),
    ((("z", 43200, 30),), 10, (1, 43200, 43200, 0, 30, 0, None, None)),
    ((), 10, (0, None, None, 0, None, 0, None, Reason.NO_PRS)),
    ((("x", 1860, 15),), 31, (1, 1860, 1860, 1, 15, 1, 1860, None)),
    ((("x", 1861, 15),), 31, (1, 1861, 1861, 0, 15, 1, 1861, None)),
], ids=["boundary", "above", "mixed", "new-only", "empty", "31-minutes",
        "above-31-minutes"])
def test_summarize_prs(rows, minutes, expected):
    """時間・速さ・追加行と、もとからの所の件数・時間を同じ PR から測る。"""
    prs = tuple(MergedPr("a", repo, seconds / 3600, additions) for repo, seconds, additions in rows)
    count, median, p90, quick, additions, existing, existing_median, reason = expected
    result = summarize_prs(prs, {"x", "y"}, minutes)
    assert (result.count, result.quick, result.additions_median, result.existing_count) == (
        count, quick, additions, existing,
    )
    for value, seconds in (
        (result.hours_median, median), (result.hours_p90, p90),
        (result.existing_hours_median, existing_median),
    ):
        assert value == (None if seconds is None else pytest.approx(seconds / 3600))
    assert result.reason is reason
    assert result.quick_rate == (quick / count if count else None)


def _details(count, existing):
    if count == 0:
        return PrDetails(0, None, None, 0, None, 0, None, Reason.NO_PRS)
    return PrDetails(count, 2, 4, 0, 5, existing, 3 if existing else None)


@pytest.mark.parametrize(("a", "m", "z", "k", "n", "growth", "share"), [
    (30, 3, 36, 27, 3, 0.9, 1.5),
    (40, 4, 36, 27, 3, 0.9, 1.5),
    (30, 3, 45, 20, 3, 2 / 3, 5 / 3),
    (30, 3, 36, 36, 3, 1.2, 0),
    (30, 3, 30, 20, 3, 2 / 3, None),
    (40, 4, 30, 30, 3, 1, None),
    (30, 3, 0, 0, 3, 0, None),
])
def test_repository_growth(a, m, z, k, n, growth, share):
    """期間が異なっても月あたりで比べ、新しい所の割合は増えたときだけ出す。"""
    actual = repository_growth(_details(a, a), m, _details(z, k), n)
    reason = Reason.NOT_INCREASED if share is None else None
    assert actual == RepositoryGrowth(growth, share, reason)


def _prs(rows):
    return tuple(
        MergedPr(author, "x", hours, 1)
        for author, count, hours in rows for _ in range(count)
    )


_EARLY = (("a", 10, 10), ("b", 10, 10), ("c", 10, 10))
_RECENT = (("a", 10, 20), ("b", 10, 20), ("c", 10, 20))
_LEAVE_OUT_BOUNDARY = (("a", 10, 15), ("b", 10, 15), ("c", 10, 20))


@pytest.mark.parametrize(("early", "recent", "settings", "result"), [
    (_EARLY, _RECENT, {}, SlowerTail(True)),
    (_EARLY, (*_RECENT[:2], ("c", 9, 20)), {}, SlowerTail(None, Reason.TOO_FEW_PRS)),
    ((*_EARLY[:2], ("c", 9, 10)), _RECENT, {}, SlowerTail(None, Reason.TOO_FEW_PRS)),
    (_EARLY, (("a", 10, 19), ("b", 10, 19), ("c", 10, 19)), {}, SlowerTail(False)),
    (_EARLY, _LEAVE_OUT_BOUNDARY, {}, SlowerTail(True)),
    (_EARLY, (("a", 10, 14), ("b", 10, 14), ("c", 10, 20)), {}, SlowerTail(False)),
    ((*_EARLY[:2], ("c", 10, 40)), (("a", 10, 30), ("b", 10, 30), ("c", 10, 80)),
     {}, SlowerTail(True)),
    ((("a", 10, 0), ("b", 10, 0), ("c", 10, 0)), _RECENT, {}, SlowerTail(None, Reason.NO_RATIO)),
    (_EARLY, (("c", 30, 20),), {}, SlowerTail(None, Reason.NO_RATIO)),
    ((("a", 10, 0), ("b", 10, 0), ("c", 20, 10)), _RECENT, {}, SlowerTail(None, Reason.NO_RATIO)),
    ((("a", 20, 10), ("b", 2, 40), ("c", 10, 10)), (("c", 30, 20),), {}, SlowerTail(False)),
    ((("c", 20, 10), ("b", 2, 40), ("a", 10, 10)), (("a", 30, 20),), {}, SlowerTail(False)),
    ((("a", 10, 0), ("b", 10, 0), ("c", 9, 0)), _RECENT, {}, SlowerTail(None, Reason.TOO_FEW_PRS)),
    (_EARLY, _RECENT, {"slow_ratio": 3}, SlowerTail(False)),
    (_EARLY, _RECENT, {"slow_min_prs": 31}, SlowerTail(None, Reason.TOO_FEW_PRS)),
    (_EARLY, _LEAVE_OUT_BOUNDARY, {"slow_without_one_ratio": 1.6}, SlowerTail(False)),
], ids=[
    "exact-ratio", "too-few-recent", "too-few-early", "below-ratio", "exact-without-author",
    "below-without-author", "remove-from-both", "zero-early-p90", "empty-without-author",
    "zero-without-author", "false-over-unknown", "false-after-unknown", "too-few-over-zero",
    "ratio-setting", "min-setting", "without-setting",
])
def test_slower_tail(cfg, early, recent, settings, result):
    """件数・倍率・1人ずつ外す条件を確かめ、入力の並びを逆にしても判定を保つ。"""
    rules = replace(Rules.from_config(cfg), **settings)
    before, after = _prs(early), _prs(recent)
    assert slower_tail(before, after, rules) == result
    assert slower_tail(before[::-1], after[::-1], rules) == result


@pytest.mark.parametrize("changes", [
    {"count": None}, {"count": 0}, {"count": -1}, {"quick": -1}, {"quick": 4},
    {"hours_median": None}, {"hours_p90": None}, {"quick": None}, {"additions_median": None},
    {"existing_count": None}, {"existing_count": 4}, {"existing_hours_median": None},
    {"existing_count": 0}, {"reason": Reason.NO_PRS},
])
def test_pr_details_rejects_inconsistent_fields(changes):
    """PR がある期間は、件数と要約がそろい欠けの理由を持たない組だけを許す。"""
    with pytest.raises(ValueError):
        replace(_details(3, 2), **changes)


@pytest.mark.parametrize(("zero", "changes"), [
    (True, {"reason": None}), (True, {"quick": None}), (True, {"existing_count": 1}),
    (True, {"hours_median": 1}), (True, {"additions_median": 0}),
    (False, {"reason": None}), (False, {"reason": Reason.NO_PRS}), (False, {"quick": 0}),
])
def test_pr_details_rejects_inconsistent_empty_fields(zero, changes):
    """期間の欠けと観測できた0件の欄を混ぜた組を拒む。"""
    details = _details(0, 0) if zero else PrDetails(
        None, None, None, None, None, None, None, Reason.MISSING_MATERIAL,
    )
    with pytest.raises(ValueError):
        replace(details, **changes)


@pytest.mark.parametrize(("share", "reason"), [
    (None, None), (None, Reason.NO_PRS), (0.5, Reason.NOT_INCREASED),
])
def test_repository_growth_rejects_inconsistent_reason(share, reason):
    """新しい所の割合が決まらないときだけ not_increased を持つ。"""
    with pytest.raises(ValueError):
        RepositoryGrowth(1, share, reason)


@pytest.mark.parametrize(("value", "reason"), [
    (None, None), (None, Reason.NO_PRS), (True, Reason.NO_RATIO), (False, Reason.TOO_FEW_PRS),
])
def test_slower_tail_rejects_inconsistent_reason(value, reason):
    """判定と判定できない理由の両方がある組や両方が欠ける組を拒む。"""
    with pytest.raises(ValueError):
        SlowerTail(value, reason)
