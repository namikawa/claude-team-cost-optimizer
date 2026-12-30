"""営業日の表と、営業日補正後の伸びの計算を検査する。"""

from datetime import date
from fractions import Fraction

import pytest

from seat_analyzer import calendar_months, cross_org
from seat_analyzer.cross_org import (
    BusinessCalendar,
    BusinessMonth,
    MonthValue,
    Reason,
    Trend,
)

_SPRING = ("2025-03-03", "2025-04-01", "2025-04-02", "2025-05-01", "2025-05-02", "2025-06-02")
_GAP = Reason.NO_COMMITS


@pytest.mark.parametrize(("month", "holidays", "expected"), [
    ("2025-02", (), 20), ("2025-05", (), 22), ("2025-12", (), 23),
    ("2025-05", ("2025-05-05", "2025-05-06"), 20),
    ("2025-05", ("2025-05-03", "2025-05-04", "2025-06-05", "2024-05-06"), 22),
    ("2025-12", ("2025-12-29", "2025-12-30", "2025-12-31"), 20),
])
def test_business_days(month, holidays, expected):
    """月〜金のうち、指定した月と年に属する休みだけを除く。"""
    assert cross_org.business_days(month, holidays) == expected


def test_business_days_rejects_zero():
    """補正の分母になる営業日が全休なら、月を添えて止める。"""
    days = tuple(f"2025-02-{day:02d}" for day in range(1, 29))
    with pytest.raises(ValueError, match=r"cross_org\.holidays.*2025-02"):
        cross_org.business_days("2025-02", days)


@pytest.mark.parametrize(("holidays", "december", "january", "years"), [
    ((), 22, 23, ("2024", "2025")),
    (("2024-12-28", "2025-01-01"), 22, 22, ("2024",)),
    (("2024-12-31", "2025-01-01"), 21, 22, ()),
])
def test_calendar_across_years(holidays, december, january, years):
    """営業日数を月順に並べ、平日の休みが1日も無い年を暫定にする。"""
    assert cross_org.build_calendar(("2025-02", "2024-12", "2025-01"), holidays) == (
        BusinessCalendar((
            BusinessMonth("2024-12", december), BusinessMonth("2025-01", january),
            BusinessMonth("2025-02", 20),
        ), years)
    )


def test_calendar_without_months():
    """数える月が無ければ表も暫定の年も空にする。"""
    assert cross_org.build_calendar((), ("2025-01-01",)) == BusinessCalendar((), ())


def test_trend_adjusts_for_business_days():
    """営業日あたりに直して同じになる2つの月の倍率は1になる。"""
    days = [date(2025, 2, day) for day in range(1, 29)]
    holidays = tuple(day.isoformat() for day in days if day.weekday() < 5)[:10]
    values = {"2025-02": (10, 20, 30), "2026-02": (20, 40, 60)}
    trend, ratios = cross_org.measure_trend(
        values, ("2025-02",), "2025-02", "2026-02", holidays, 1.3,
    )
    assert trend == Trend(("2025-02",), 40, None)
    assert ratios == {"2025-02": 1, "2026-02": 1}


@pytest.mark.parametrize(("value", "boundary", "step"), [
    (13, 1.3, None), (14, 1.3, "2025-05"), (14, 1.4, None),
])
def test_trend_excludes_exact_boundary(value, boundary, step):
    """22営業日の月どうしでちょうど境目の倍率になっても伸びの候補から外す。"""
    values = {"2025-04": (10,), "2025-05": (value,)}
    trend, ratios = cross_org.measure_trend(
        values, ("2025-04",), "2025-04", "2025-05", (), boundary,
    )
    assert trend == Trend(("2025-04",), float(Fraction(100, 11)), step)
    assert ratios == {"2025-04": 1, "2025-05": float(Fraction(value, 10))}


@pytest.mark.parametrize(("counts", "step", "reason", "base", "multiples"), [
    ((10, 14, 13, 14), "2025-06", None, 10, (1, 1.4, 1.3, 1.4)),
    ((10, 14, 14, 14), "2025-04", None, 10, (1, 1.4, 1.4, 1.4)),
    ((10, 14, 14, 13), None, None, 10, (1, 1.4, 1.4, 1.3)),
    ((10, 14, _GAP, 14), "2025-06", None, 10, (1, 1.4, None, 1.4)),
    ((10, 14, 14, _GAP), None, _GAP, 10, (1, 1.4, 1.4, None)),
    ((0, 14, 14, 14), None, Reason.ZERO_BASE, 0, ()),
    ((_GAP, 14, 14, 14), None, Reason.MISSING_MATERIAL, None, ()),
    ((0, 14, 14, _GAP), None, Reason.ZERO_BASE, 0, ()),
    ((_GAP, 14, 14, Reason.UNKNOWN_REQUESTS), None, Reason.MISSING_MATERIAL, None, ()),
])
def test_trend_continuity_and_missing_reasons(counts, step, reason, base, multiples):
    """対象月からたどる連続と、基準・対象月が欠ける場合の理由の順を検査する。"""
    months = calendar_months.month_range("2025-03", "2025-06")
    values = {
        month: count if isinstance(count, Reason) else (count,)
        for month, count in zip(months, counts, strict=True)
    }
    trend, ratios = cross_org.measure_trend(values, months[:1], months[0], months[-1], _SPRING, 1.3)
    assert trend == Trend(months[:1] if base is not None else (), base, step, reason)
    assert ratios == {month: ratio for month, ratio in zip(months, multiples) if ratio is not None}


def test_trend_base_is_median_of_person_means():
    """月ごとに人を並べ替えず、同じ人の月平均の中央値を基準にする。"""
    values = {"2025-03": (0, 30, 10), "2025-04": (60, 0, 10)}
    trend, ratios = cross_org.measure_trend(
        values, tuple(values), "2025-03", "2025-04", _SPRING, 1.3,
    )
    assert trend == Trend(tuple(values), 15, None)
    assert ratios == dict.fromkeys(values, float(Fraction(2, 3)))


def test_trend_stops_before_candidate_window():
    """候補より前の基準月にも倍率を出し、伸び始めた月は候補の中から選ぶ。"""
    months = calendar_months.month_range("2025-02", "2025-06")
    values = {month: (count,) for month, count in zip(months, (1, 1, 4, 4, 4), strict=True)}
    trend, ratios = cross_org.measure_trend(values, months[:3], months[2], months[-1], _SPRING, 1.3)
    assert trend == Trend(months[:3], 2, "2025-05")
    assert ratios == dict(zip(months, (0.5, 0.5, 2, 2, 2), strict=True))


@pytest.mark.parametrize(("months", "base", "step", "reason"), [
    ((), None, None, None), ((), None, None, Reason.ZERO_BASE),
    ((), None, "2025-05", Reason.MISSING_MATERIAL), ((), 0, None, Reason.MISSING_MATERIAL),
    (("2025-04",), None, None, None), (("2025-04",), 0, None, None),
    (("2025-04",), 0, "2025-05", Reason.ZERO_BASE), (("2025-04",), 0, None, _GAP),
    (("2025-04",), 1, None, Reason.ZERO_BASE), (("2025-04",), 1, "2025-05", _GAP),
])
def test_trend_rejects_inconsistent_fields(months, base, step, reason):
    """基準を出せるかと対象月を調べられるかに合わない組を拒む。"""
    with pytest.raises(ValueError, match="組み合わせが不正"):
        Trend(months, base, step, reason)


@pytest.mark.parametrize(("total", "median", "mean", "ratio", "reason"), [
    (1, 1, None, 1, None), (None, None, None, 1, _GAP),
    (None, None, None, None, None), (1, 1, 1, None, _GAP),
    (None, 1, None, None, _GAP), (None, None, 1, None, _GAP),
])
def test_month_value_rejects_inconsistent_fields(total, median, mean, ratio, reason):
    """値がある月の3値と、欠けた月の理由を組み合わせない。"""
    with pytest.raises(ValueError, match="組み合わせが不正"):
        MonthValue("2025-04", total, median, mean, ratio, reason)
