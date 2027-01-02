"""横断分析の画面で共有する数字と年月の表示。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, localcontext

from ..calendar_months import add_months

DASH = "—"
Number = int | float


def _scaled(value: Number, multiplier: Number) -> Decimal:
    """十進で掛け、積に必要な精度を確保する。"""
    decimal_value = Decimal(str(value))
    factor = Decimal(str(multiplier))
    with localcontext() as context:
        context.prec = len(decimal_value.as_tuple().digits) + len(factor.as_tuple().digits)
        return decimal_value * factor


def _rounded(value: Number, digits: int, multiplier: Number) -> Decimal:
    """十進で掛けてから指定した桁に四捨五入する。"""
    scaled = _scaled(value, multiplier)
    with localcontext() as context:
        context.prec = max(context.prec, scaled.adjusted() + digits + 2)
        return scaled.quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)


def number(
    value: Number | None, digits: int = 0, unit: str = "", multiplier: Number = 1,
) -> str:
    """表示時だけ四捨五入し、非ゼロの値が0になるときは最小表示単位未満と示す。"""
    if value is None:
        return DASH
    rounded = _rounded(value, digits, multiplier)
    sign = "−" if value < 0 else ""
    if rounded == 0 and value != 0:
        smallest = Decimal(1).scaleb(-digits)
        return f"{sign}{smallest:.{digits}f}{unit}未満"
    return f"{sign}{rounded.copy_abs():,.{digits}f}{unit}"


def percent(value: Number | None) -> str:
    """割合を整数の百分率として示す。"""
    return number(value, unit="%", multiplier=100)


def setting(value: Number, multiplier: Number = 1) -> str:
    """検算に使う設定の目安を、丸めず末尾の小数の0を落として示す。"""
    whole, dot, fractional = format(_scaled(value, multiplier), "f").partition(".")
    fractional = fractional.rstrip("0")
    return whole + dot + fractional if fractional else whole


def numbers(values: Sequence[Number | None], digits: int = 0, unit: str = "") -> str:
    """値を矢印でつなぎ、値があれば共通の単位を末尾に一度だけ添える。"""
    joined = " → ".join(number(value, digits) for value in values)
    return f"{joined} {unit}" if unit and any(value is not None for value in values) else joined


def percentages(values: Sequence[Number | None]) -> str:
    """各割合に百分率の単位を添え、矢印でつなぐ。"""
    return " → ".join(percent(value) for value in values)


def _duration(value: Number | None, digits: int) -> tuple[str, str]:
    """四捨五入した分が60に届くかで表示の単位を選ぶ。"""
    if value is None:
        return DASH, ""
    if _rounded(value, 0, 60) < 60:
        return number(value, multiplier=60), "分"
    return number(value, digits), "時間"


def durations(values: Sequence[Number | None], digits: int) -> str:
    """時間を矢印でつなぎ、同じ単位だけなら末尾に一度だけ添える。"""
    cells = [_duration(value, digits) for value in values]
    units = {unit for _, unit in cells if unit}
    if len(units) == 1:
        return " → ".join(label for label, _ in cells) + f" {units.pop()}"
    return " → ".join(f"{label} {unit}" if unit else label for label, unit in cells)


def thousands(value: Number) -> str:
    """図の回数を千回で示し、9,500回以上のときは整数にする。"""
    return number(value, 0 if value >= 9500 else 1, " 千回", 0.001)


def month_text(month: str, year: str) -> str:
    """年月を表示し、対象の年と同じなら年を省く。"""
    prefix = "" if month[:4] == year else f"{month[:4]}年"
    return f"{prefix}{int(month[5:])}月"


def period_text(months: Sequence[str], year: str) -> str:
    """期間の両端を示し、年をまたぐときは両端に年を添える。"""
    if not months:
        return DASH
    first, last = months[0], months[-1]
    if first == last:
        return month_text(first, year)
    if first[:4] != last[:4]:
        return f"{month_text(first, '')}〜{month_text(last, '')}"
    prefix = "" if first[:4] == year else f"{first[:4]}年"
    return f"{prefix}{int(first[5:])}〜{int(last[5:])}月"


def month_runs(months: Sequence[str]) -> list[list[str]]:
    """昇順の年月を暦の上で続いている月ごとに分ける。"""
    runs: list[list[str]] = []
    for month in months:
        if runs and add_months(runs[-1][-1], 1) == month:
            runs[-1].append(month)
        else:
            runs.append([month])
    return runs
