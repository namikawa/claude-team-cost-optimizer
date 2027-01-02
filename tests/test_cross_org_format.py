"""横断分析の画面で使う字句の境目を検査する。"""

import pytest

from seat_analyzer.report import cross_org_format as fmt


@pytest.mark.parametrize(("value", "digits", "unit", "expected"), [
    (2.5, 0, "", "3"),
    (0.4, 0, "", "1未満"),
    (0.5, 0, "", "1"),
    (0, 0, "", "0"),
    (1234.5, 0, "", "1,235"),
    (1.25, 1, " 倍", "1.3 倍"),
    (0.04, 1, " 倍", "0.1 倍未満"),
    (1.005, 2, "", "1.01"),
    (0.0049, 2, "", "0.01未満"),
    (-0.4, 0, "", "−1未満"),
    (-0.5, 0, "", "−1"),
    (-1234.5, 0, "", "−1,235"),
    (None, 2, " 倍", "—"),
])
def test_number(value, digits, unit, expected):
    """十進で四捨五入し、符号と単位を保って最小表示単位未満を示す。"""
    assert fmt.number(value, digits, unit) == expected


@pytest.mark.parametrize(("value", "expected"), [(0.145, "15%"), (0.004, "1%未満"), (0, "0%")])
def test_percent(value, expected):
    """割合は十進で100倍してから整数に丸める。"""
    assert fmt.percent(value) == expected


@pytest.mark.parametrize(("value", "factor", "expected"), [
    (0.145, 100, "14.5"), (0.2, 100, "20"), (0.003, 100, "0.3"),
    (0.1997, 100, "19.97"), (1, 100, "100"),
    (1.3, 1, "1.3"), (2, 1, "2"), (2.0, 1, "2"), (1.000001, 1, "1.000001"), (10, 1, "10"),
])
def test_setting(value, factor, expected):
    """設定の目安は丸めず、小数の末尾の0だけを落とす。"""
    assert fmt.setting(value, factor) == expected


@pytest.mark.parametrize(("values", "expected"), [
    ((0.5, 0.75, 0.1), "30 → 45 → 6 分"),
    ((1.25, 2, 3), "1.3 → 2.0 → 3.0 時間"),
    ((0.5, 1.25, 19.45), "30 分 → 1.3 時間 → 19.5 時間"),
    ((0.5, None, 2), "30 分 → — → 2.0 時間"),
    ((None, 0.5, None), "— → 30 → — 分"),
    ((None, None, None), "— → — → —"),
    ((0.991,), "59 分"), ((0.992,), "1.0 時間"), ((0.004,), "1未満 分"), ((0,), "0 分"),
])
def test_durations(values, expected):
    """四捨五入した分で単位を決め、同じ単位なら末尾だけに付ける。"""
    assert fmt.durations(values, 1) == expected


@pytest.mark.parametrize(("value", "expected"), [
    (0, "0.0 千回"), (40, "0.1 千回未満"), (400, "0.4 千回"),
    (9499.9, "9.5 千回"), (9500, "10 千回"), (123456, "123 千回"),
])
def test_thousands(value, expected):
    """9,500回から千回の整数表記に切り替える。"""
    assert fmt.thousands(value) == expected


@pytest.mark.parametrize(("month", "expected"), [("2026-05", "5月"), ("2025-05", "2025年5月")])
def test_month_text(month, expected):
    """対象月と年が異なる場合に年を添える。"""
    assert fmt.month_text(month, "2026") == expected


@pytest.mark.parametrize(("months", "expected"), [
    (("2026-03",), "3月"),
    (("2026-03", "2026-04", "2026-05"), "3〜5月"),
    (("2025-03", "2025-04", "2025-05"), "2025年3〜5月"),
    (("2025-03",), "2025年3月"),
    (("2025-11", "2025-12", "2026-01"), "2025年11月〜2026年1月"),
    ((), "—"),
])
def test_period_text(months, expected):
    """年をまたぐときは両端に年を添え、空の期間はダッシュで示す。"""
    assert fmt.period_text(months, "2026") == expected


@pytest.mark.parametrize(("months", "expected"), [
    (("2025-11", "2025-12", "2026-01", "2026-03", "2026-05", "2026-06"),
     [["2025-11", "2025-12", "2026-01"], ["2026-03"], ["2026-05", "2026-06"]]),
    ((), []),
])
def test_month_runs(months, expected):
    """年をまたいでも連続していれば同じ並びにする。"""
    assert fmt.month_runs(months) == expected


def test_number_and_percentage_sequences():
    """表示する値のある数列だけに単位を添え、百分率は値ごとに付ける。"""
    assert fmt.numbers((None, 62, 1234.5), unit="行") == "— → 62 → 1,235 行"
    assert fmt.numbers((None, None), unit="行") == "— → —"
    assert fmt.percentages((0.2, 0.12, 0.06)) == "20% → 12% → 6%"
