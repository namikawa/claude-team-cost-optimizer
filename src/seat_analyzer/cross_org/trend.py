"""月ごとの営業日数と、同じ人たちの営業日補正後の伸びを求める。"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Collection, Iterable, Mapping, Sequence
from fractions import Fraction
from statistics import mean, median

from .. import calendar_months
from .values import BusinessCalendar, BusinessMonth, Reason, Trend

_ADJUSTED_DAYS = 20


def business_days(month: str, holidays: Collection[str]) -> int:
    """暦月の月〜金から YYYY-MM-DD で指定した休みを除いた日数を返す。

    数える月が0営業日なら、補正の分母にできないため停止する。
    """
    year, number = map(int, month.split("-"))
    last_day = calendar.monthrange(year, number)[1]
    days = (dt.date(year, number, day) for day in range(1, last_day + 1))
    count = sum(day.weekday() < 5 and day.isoformat() not in holidays for day in days)
    if count == 0:
        raise ValueError(f"cross_org.holidays の指定で {month} の営業日数が0日になります")
    return count


def build_calendar(months: Iterable[str], holidays: Collection[str]) -> BusinessCalendar:
    """指定された月の営業日数と、平日の休みが未指定の年を昇順で返す。

    holidays は検査済みの日付。土日の休みだけの年も、土日だけを除いた暫定値になる。
    """
    holiday_set = set(holidays)
    rows = tuple(
        BusinessMonth(month, business_days(month, holiday_set)) for month in sorted(set(months))
    )
    years_with_weekday_holidays = {
        day[:4] for day in holiday_set if dt.date.fromisoformat(day).weekday() < 5
    }
    provisional = tuple(sorted({row.month[:4] for row in rows} - years_with_weekday_holidays))
    return BusinessCalendar(rows, provisional)


def measure_trend(
    values: Mapping[str, Sequence[int | float] | Reason], base_months: tuple[str, ...],
    after: str, target: str, holidays: Collection[str], step_ratio: float,
) -> tuple[Trend, dict[str, float]]:
    """固定した順の人別の月次値、または欠けの理由から、伸びと月ごとの倍率を返す。

    基準は補正後の人別月平均の中央値。基準の全月がそろい基準が0以外の場合だけ、
    値のある月の倍率を持つ。after より後で、対象月まで倍率が境目を超え続けた最初の月を
    記録する。補正・中央値・判定は十進表記から作る分数で計算し、丸め誤差を防ぐ。
    """
    if not base_months or any(
        isinstance(values.get(month, Reason.MISSING_MATERIAL), Reason) for month in base_months
    ):
        return Trend((), None, None, Reason.MISSING_MATERIAL), {}
    holiday_set = set(holidays)
    adjusted = {}
    for month, people in values.items():
        if isinstance(people, Reason):
            continue
        days = business_days(month, holiday_set)
        adjusted[month] = tuple(
            Fraction(str(value)) / days * _ADJUSTED_DAYS for value in people
        )
    base = median(mean(person) for person in zip(
        *(adjusted[month] for month in base_months), strict=True,
    ))
    if base == 0:
        return Trend(base_months, 0.0, None, Reason.ZERO_BASE), {}

    ratios = {month: median(people) / base for month, people in adjusted.items()}
    boundary = Fraction(str(step_ratio))
    step_month = None
    current = target
    while current > after and current in ratios and ratios[current] > boundary:
        step_month = current
        current = calendar_months.add_months(current, -1)
    target_value = values.get(target, Reason.MISSING_MATERIAL)
    reason = target_value if isinstance(target_value, Reason) else None
    trend = Trend(base_months, float(base), step_month, reason)
    return trend, {month: float(ratio) for month, ratio in ratios.items()}
