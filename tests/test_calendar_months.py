"""比較期間で使う暦月の検査と計算。"""

import pytest

from seat_analyzer.calendar_months import add_months, is_month, month_range


@pytest.mark.parametrize("month", ["2025-01", "2025-12"])
def test_is_month_accepts_calendar_month(month):
    """実在する半角の年月を受け付ける。"""
    assert is_month(month)


@pytest.mark.parametrize("month", [
    "2025-13", "2025-00", "2025-1", "202501", "2025-01-01", "２０２５-０１",
    "2025-01\n", 202501, None, "0000-01",
])
def test_is_month_rejects_invalid_values(month):
    """月の範囲と文字列の形を検査する。"""
    assert not is_month(month)


@pytest.mark.parametrize(("month", "offset", "expected"), [
    ("2025-01", -2, "2024-11"),
    ("2025-12", 2, "2026-02"),
    ("2025-01", 0, "2025-01"),
])
def test_add_months(month, offset, expected):
    """年をまたぐ両方向の移動とオフセット0を計算する。"""
    assert add_months(month, offset) == expected


def test_month_range_has_inclusive_endpoints():
    """年をまたぐ範囲、1か月、逆順を扱う。"""
    assert month_range("2024-11", "2025-02") == ("2024-11", "2024-12", "2025-01", "2025-02")
    assert month_range("2025-02", "2025-02") == ("2025-02",)
    assert month_range("2025-02", "2025-01") == ()
