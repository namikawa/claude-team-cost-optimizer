"""分析と入力検査が共有する暦上の月の計算。"""

from __future__ import annotations

import re

_MONTH_RE = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")


def previous_month(month: str) -> str:
    """YYYY-MM の暦上の直前月。"""
    year, mon = (int(part) for part in month.split("-"))
    return f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"


def judgment_window(month: str, n_months: int) -> tuple[str, ...]:
    """対象月から暦で遡る判定窓を昇順で返す（少なくとも対象月を含む）。"""
    found = [month]
    for _ in range(max(n_months - 1, 0)):
        found.append(previous_month(found[-1]))
    return tuple(reversed(found))


def is_month(value: object) -> bool:
    """半角の YYYY-MM で表された実在する年月か。"""
    return isinstance(value, str) and bool(_MONTH_RE.fullmatch(value)) and value[:4] != "0000"


def add_months(month: str, offset: int) -> str:
    """YYYY-MM を暦上で offset か月ずらす。負なら過去へ遡る。"""
    year, mon = (int(part) for part in month.split("-"))
    shifted_year, shifted_month = divmod(year * 12 + mon - 1 + offset, 12)
    return f"{shifted_year:04d}-{shifted_month + 1:02d}"


def month_range(first: str, last: str) -> tuple[str, ...]:
    """両端を含む暦月を昇順で返す。初月が末月より後なら空。"""
    months = []
    month = first
    while month <= last:
        months.append(month)
        if month == last:
            break
        month = add_months(month, 1)
    return tuple(months)
