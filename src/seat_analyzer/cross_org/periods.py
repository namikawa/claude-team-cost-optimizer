"""使う量の起点と、比較に使う期間を暦だけで決める。"""

from __future__ import annotations

from .. import calendar_months
from .values import Period, Periods, Reason


def usage_start(record_start: str | None, rollout: str | None) -> str | None:
    """記録の初月と導入月の遅い方。記録の初月が無ければ起点も無い。"""
    if record_start is None:
        return None
    return max(record_start, rollout) if rollout is not None else record_start


def compare_periods(
    month: str, *, early: tuple[str, str] | None, usage_start: str | None,
) -> Periods:
    """暦で比較期間を決める。前の期間からは利用の起点より古い月を除く。"""
    recent = Period(calendar_months.month_range(calendar_months.add_months(month, -2), month))
    previous_calendar = Period(calendar_months.month_range(
        calendar_months.add_months(month, -5), calendar_months.add_months(month, -3),
    ))
    if usage_start is None:
        previous = first_use = Period((), Reason.NO_USAGE_START)
    else:
        months = tuple(m for m in previous_calendar.months if m >= usage_start)
        if not months:
            previous = first_use = Period((), Reason.BEFORE_USAGE_START)
        else:
            previous = Period(months)
            if usage_start < months[0]:
                first_use = Period(calendar_months.month_range(
                    usage_start, calendar_months.add_months(usage_start, 2),
                ))
            else:
                first_use = Period((), Reason.NOT_BEFORE_PREVIOUS)
    early_period = (
        Period(calendar_months.month_range(*early)) if early is not None
        else Period((), Reason.EARLY_NOT_SET)
    )
    return Periods(early_period, first_use, previous, previous_calendar, recent)
