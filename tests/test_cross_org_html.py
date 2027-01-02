"""横断分析の画面の値、図の座標、HTML への受け渡しを確かめる。"""

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path

import pytest

from seat_analyzer import cross_org as co
from seat_analyzer.adoption import GroupScope
from seat_analyzer.calendar_months import add_months, month_range
from seat_analyzer.config import load_config
from seat_analyzer.report import (
    cross_org_html as html,
    cross_org_issue_text,
    provisional_calendar_text,
    write_cross_org_html,
)

_TARGET = "2026-01"
_MONTHS = month_range("2025-03", _TARGET)
_RECENT = co.Period(_MONTHS[-3:])
_PREVIOUS = co.Period(_MONTHS[-6:-3])
_TEAM, _DEPT, _WHOLE = GroupScope.TEAM, GroupScope.DEPARTMENT, GroupScope.ORGANIZATION
_REASON = co.Reason
_CERTAIN = co.Change(4, 2, 1, (), (), ())
_UNCERTAIN = replace(_CERTAIN, changed_by=(co.Check.PERSON,))
_EMPTY = co.Period((), _REASON.BEFORE_USAGE_START)


def _organization(name="org-a", early=_MONTHS[:3], start="2025-04", previous=None):
    """対象月の比較期間と使う量の起点を持つ合成組織を作る。"""
    first = month_range(start, _TARGET)[:3] if start and start < _PREVIOUS.months[0] else ()
    prior = tuple(month for month in _PREVIOUS.months if start and month >= start)
    periods = co.Periods(
        co.Period(early, None if early else _REASON.EARLY_NOT_SET),
        co.Period(first, None if first else _REASON.NOT_BEFORE_PREVIOUS),
        previous or (co.Period(prior) if prior else _EMPTY), _PREVIOUS, _RECENT,
    )
    return co.Organization(name, None, start, start, periods, ())


def _period(months, median, mean, total, reason=_REASON.MISSING_MATERIAL):
    """採用月が空なら理由だけを持つ期間値を作る。"""
    if not months:
        return co.PeriodValue((), None, None, None, reason)
    return co.PeriodValue(tuple(months), total, median, mean)


def _pr_details(period, hours, p90, quick, additions):
    """PR が欠けた期間と0件だった期間を区別して内訳を作る。"""
    if period.reason is not None:
        return co.PrDetails(None, None, None, None, None, None, None, period.reason)
    if period.total == 0:
        return co.PrDetails(0, None, None, 0, None, 0, None, _REASON.NO_PRS)
    return co.PrDetails(period.total, hours, p90, quick, additions, 0, None)


def _request_details(period, share, lines, *, counted=None):
    """使う量の期間値に対応する割合と、行を数えられた月の内訳を作る。"""
    if period.reason is not None:
        per_request = co.LinesPerRequest((), None, None, period.reason)
        return co.RequestDetails(None, None, per_request, period.reason)
    per_request = co.LinesPerRequest(period.months if counted is None else counted, lines, 1000)
    return co.RequestDetails(9, share, per_request)


def _series(medians, *, months=_MONTHS, raw_scale=1, mean_scale=1.4, ratio_base=1):
    """月の中央値、平均、倍率に別の値を割り当てる。"""
    return tuple(
        co.MonthValue(month, 17, value * raw_scale, value * raw_scale * mean_scale,
                      None if ratio_base is None else value / ratio_base)
        if value is not None else
        co.MonthValue(month, None, None, None, reason=_REASON.MISSING_MATERIAL)
        for month, value in zip(months, medians, strict=True)
    )


def _prs(org, change, step, slower, *, previous_zero=False):
    """期間ごとに違う PR の件数と時間、大きさを持たせる。"""
    periods = org.periods
    early = _period(periods.early.months, 12, 15, 90)
    before = (
        _period(periods.previous.months, 0, 0, 0)
        if previous_zero else _period(periods.previous.months, 14, 16, 100)
    )
    recent = _period(periods.recent.months, 18, 25, 120)
    return co.GroupPrs(
        early, before, recent, change, _series((1, 2, 3, 4, 5, 6, 1, 2, 3, 4, 5), raw_scale=12),
        _pr_details(early, 0.5, 24, 21, 100),
        _pr_details(before, 1.2, 26, 34, 250),
        _pr_details(recent, 2.3, 60, 37, 770),
        co.RepositoryGrowth(0.95, None, _REASON.NOT_INCREASED),
        co.SlowerTail(slower, _REASON.TOO_FEW_PRS if slower is None else None),
        co.Trend(periods.early.months, 12, step),
    )


def _lines(org, change, base=1500):
    """行の期間値と、基準がある場合だけ倍率を持つ系列を作る。"""
    periods = org.periods
    early = periods.early.months if change is not None else ()
    trend = (
        co.Trend(early, base, None, _REASON.ZERO_BASE if base == 0 else None)
        if early else co.Trend((), None, None, _REASON.NO_COMMITS)
    )
    return co.GroupLines(
        _period(early, base, 1800, 15_000),
        _period(periods.previous.months, 2100, 2500, 30_000),
        _period(periods.recent.months, 2600, 4100, 45_000),
        change, _series((1.25,) * len(_MONTHS), raw_scale=1500,
                        ratio_base=1 if trend.adjusted_base else None), trend,
    )


def _use(org, *, skipped=(), month_values=None, step=None):
    """回数と、回数1回あたりの行に採用した月を持つ系列を作る。"""
    periods = org.periods
    first = _period(periods.first_use.months, 3000, 4100, 22_200, _REASON.NOT_BEFORE_PREVIOUS)
    before = _period(periods.previous.months, 5200, 6100, 33_300, _REASON.BEFORE_USAGE_START)
    recent = _period(periods.recent.months, 8800, 12_400, 44_400)
    base = month_range(org.usage_start, _TARGET)[:3] if org.usage_start else ()
    monthly = month_values or _series(tuple(range(2000, 7500, 500)), ratio_base=2900)
    return co.GroupRequests(
        first, before, recent,
        _request_details(first, 0.51, 600),
        _request_details(before, 0.45, 850, counted=tuple(m for m in before.months
                                                         if m not in skipped)),
        _request_details(recent, 0.39, 1200),
        monthly, co.Trend(base, 2900, step) if len(base) == 3
        else co.Trend((), None, None, _REASON.TOO_FEW_MONTHS),
        3, co.IncreasedPeople(0, 0, 0) if before.months else None,
    )


def _team(
    org, name="Comet", *, scope=_TEAM, people=9, change=_CERTAIN, line_change=_CERTAIN,
    step="2025-06", slower=False, line_base=1500,
):
    """集計の型から、並べ方と表示の条件を差し替えられる集まりを作る。"""
    return co.Group(
        org.name, scope, name, people, change.increased + change.small + change.decreased,
        None, (), _prs(org, change, step, slower), _lines(org, line_change, line_base),
        min(change.increased, line_change.increased) if line_change is not None else None,
        _use(org),
    )


def _other(org, name, reason, *, scope=_TEAM, compared=None, missing=()):
    """比べられない理由だけを持つ集まりを作る。"""
    return co.Group(org.name, scope, name, 5, compared, reason, missing, None, None, None, None)


def _nebula(org):
    """丸めの境目を各欄に持つ、構造と座標の検査用の集まりを作る。"""
    early, first = org.periods.early.months, org.periods.first_use.months
    before, recent = org.periods.previous.months, org.periods.recent.months
    pr_periods = (
        _period(early, 2.5, 3.4, 45), _period(before, 4.5, 5.6, 60),
        _period(recent, 12.5, 13.25, 200),
    )
    prs = co.GroupPrs(
        *pr_periods,
        co.Change(4, 2, 1, (co.Check.PERSON, co.Check.MONTH), ("2025-05", "2025-12"),
                  (co.Check.MONTH,)),
        _series((1, 0.5, 2, 4, None, 8, 9.5, 0.1, 1.5, 2, 3.65), raw_scale=2.5),
        _pr_details(pr_periods[0], 0.5, 24.5, 9, 46.5),
        _pr_details(pr_periods[1], 1.25, 72.4, 7, 62.4),
        _pr_details(pr_periods[2], 19.45, 100.5, 11, 1234.5),
        co.RepositoryGrowth(1.85, 0.145), co.SlowerTail(True), co.Trend(early, 2.5, "2025-11"),
    )
    lines = co.GroupLines(
        _period(early[1:], 234.5, 310.4, 5000), _period(before[1:], 987.5, 1234.4, 22_000),
        _period(recent, 5678.5, 6789.4, 70_000), co.Change(3, 1, 3, (co.Check.RATE,), (), ()),
        _series((None, 1.05, 1.05, None, 1.05, None, *(1.05,) * 5), raw_scale=100),
        co.Trend(early[1:], 100.5, "2025-12"),
    )
    use_periods = (
        _period(first, 4205.5, 5441.4, 30_000), _period(before, 9499.5, 11000.4, 39_000),
        _period(recent, 23434.5, 31000.4, 75_000),
    )
    monthly = (1000, 10_000, 100_000, 500, 2000, 3000, 4000, 5000, 6000, 9499)
    use = co.GroupRequests(
        *use_periods, _request_details(use_periods[0], 0.505, 125, counted=first[:2]),
        _request_details(use_periods[1], 0.285, 1005, counted=before[1:]),
        _request_details(use_periods[2], 0.335, 645),
        _series(monthly, months=_MONTHS[1:], ratio_base=1600),
        co.Trend(first, 1600, "2025-09"), 5, co.IncreasedPeople(3, 1, 0),
    )
    return co.Group(org.name, _TEAM, "Nebula-AI", 9, 7, None, (), prs, lines, 2, use)


def _data(orgs, groups, *, months=_MONTHS, provisional=(), issues=(), rules=None):
    """画面の入力に必要な集計結果だけを構成する。"""
    calendar = co.BusinessCalendar(tuple(co.BusinessMonth(month, 20) for month in months),
                                   provisional)
    return co.CrossOrgData(
        _TARGET, rules or co.Rules.from_config(load_config()), calendar, tuple(orgs),
        tuple(sorted(groups, key=lambda group: group.ref)), issues,
    )


def _row(org, group):
    """主表の1行を表示用の材料から取り出す。"""
    return next(row for section in html._view(_data([org], [group]))["sections"]
                for row in section["rows"])


@dataclass
class _Element:
    """HTML のタグ、属性、直下の文字と子要素。"""

    tag: str
    attrs: dict = field(default_factory=dict)
    content: list = field(default_factory=list)

    def children(self, tag=None):
        """対象のタグを持つ直下の子を返す。"""
        return [item for item in self.content
                if isinstance(item, _Element) and (tag is None or item.tag == tag)]

    def select(self, tag=None, cls=None):
        """タグとクラスに合う子孫を文書順で返す。"""
        for child in self.children():
            if (tag is None or child.tag == tag) and (
                cls is None or cls in child.attrs.get("class", "").split()
            ):
                yield child
            yield from child.select(tag, cls)

    def text(self):
        """子孫の文字列を順に連ねる。"""
        return "".join(item.text() if isinstance(item, _Element) else item
                       for item in self.content)


class _Page(HTMLParser):
    """HTML と SVG の要素を、テストで文書順に調べられる木にする。"""

    def __init__(self, source):
        """全文を読み、コメントと要素の木を保持する。"""
        super().__init__()
        self.root = _Element("document")
        self.stack = [self.root]
        self.comments = []
        self.feed(source)
        self.close()
        assert self.stack == [self.root]

    def handle_starttag(self, tag, attrs):
        """通常の要素と void 要素を区別して追加する。"""
        element = _Element(tag, dict(attrs))
        self.stack[-1].content.append(element)
        if tag not in {"meta", "link", "img", "br", "input", "hr"}:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        """SVG の自己終了タグを現在の要素に追加する。"""
        self.stack[-1].content.append(_Element(tag, dict(attrs)))

    def handle_endtag(self, tag):
        """閉じタグが直近の開始タグと対応することを確かめる。"""
        assert self.stack.pop().tag == tag

    def handle_data(self, data):
        """文字をタグから区別して保持する。"""
        self.stack[-1].content.append(data)

    def handle_comment(self, data):
        """コメントが出力に入り込んだ場合に検出できるよう保持する。"""
        self.comments.append(data)


def _series_counts(element):
    """折れ線、通常点、端の印、説明の円を系列ごとに数える。"""
    return (
        len(list(element.select("polyline"))), len(list(element.select("circle", "dot"))),
        len(list(element.select("path", "edge"))), len(list(element.select("circle", "hit"))),
    )


def test_order_increased():
    """確かさ、遅い側、行の確かさ、▼の順を使い、増加区分では比較人数を見ない。"""
    org = _organization()
    groups = [
        _team(org, "a9", change=_UNCERTAIN),
        _team(org, "g0", slower=True),
        _team(org, "g1", line_change=_UNCERTAIN, step="2025-09"),
        _team(org, "g2", line_change=None, step="2025-08"),
        _team(org, "g3", step=None),
        _team(org, "g4", people=20, change=replace(_CERTAIN, increased=8), step="2025-12"),
        _team(org, "g5", slower=None, step="2025-08"),
        _team(org, "g6", step="2025-07"),
        _team(org, "g7", line_change=_UNCERTAIN, step="2025-07"),
    ]
    assert [group.name for group in sorted(groups, key=html._order)] == [
        "g6", "g5", "g4", "g3", "g7", "g2", "g1", "g0", "a9",
    ]
    # 遅い側を優先し、行が確かなことでは飛び越えない。
    fast_uncertain = _team(org, "fast", line_change=_UNCERTAIN)
    assert html._order(fast_uncertain) < html._order(groups[1])


def test_order_ties_follow_ref():
    """ほかの条件が同じなら組織、種別、名前の順を使う。"""
    org_a, org_b = _organization(), _organization("org-b")
    groups = [
        _team(org_b, "x", scope=_DEPT), _team(org_a, "x"),
        _team(org_a, "", scope=_WHOLE), _team(org_a, "z", scope=_DEPT),
    ]
    assert [group.ref for group in sorted(groups, key=html._order)] == [
        ("org-a", "department", "z"), ("org-a", "organization", ""),
        ("org-a", "team", "x"), ("org-b", "department", "x"),
    ]


def test_order_mixed_compares_participants_first():
    """混在区分は比較人数を最優先し、ちょうど半数の集まりも含める。"""
    org = _organization()
    groups = [
        _team(org, name, people=people, change=change)
        for name, people, change in (
            ("a", 20, co.Change(1, 2, 1, (), (), ())),
            ("b", 9, co.Change(3, 2, 4, (co.Check.PERSON,), (), ())),
            ("c", 10, co.Change(3, 2, 4, (), (), ())),
            ("d", 4, co.Change(2, 1, 1, (co.Check.RATE,), (), ())),
        )
    ]
    mixed = html._view(_data([org], groups))["sections"][1]
    assert [row["name"] for row in mixed["rows"]] == ["c", "b", "a", "d"]


def test_all_sections_include_empty_headings():
    """該当が無い区分でも見出しと空欄の説明を表示する。"""
    org = _organization()
    page = _Page(html._render(_data([org], [_team(org)])))
    table = next(page.root.select("table", "teams"))
    headings = [element.children("th")[0].content[0] for element in table.select("tr", "group")]
    assert headings == [
        "増えた人が多い", "人によって分かれている", "減った人が多い",
    ]
    assert [element.text() for element in table.select("td", "empty")] == [
        "該当するチームはありません", "該当するチームはありません",
    ]


def test_sections_hold_teams_of_the_same_judgment():
    """判定ごとの区分に、見出しの説明と、名前順に並べた該当のチームだけを置く。"""
    org = _organization()
    half, decreased = co.Change(2, 1, 1, (), (), ()), co.Change(1, 1, 5, (), (), ())
    groups = [_team(org, name, change=change) for name, change in (
        ("Comet", _CERTAIN), ("Atlas", _CERTAIN), ("Lumen", half),
        ("Vega", decreased), ("Fork", decreased),
    )]
    table = next(_Page(html._render(_data([org], groups))).root.select("table", "teams"))
    sections = [body.children("tr") for body in table.children("tbody")]
    assert [
        (heading.text(), [next(row.select("th", "name")).content[0] for row in rows])
        for heading, *rows in sections
    ] == [
        ("増えた人が多いPR の増えた人が、比べる人の半分を超えています", ["Atlas", "Comet"]),
        ("人によって分かれている増えた人も減った人も、半分を超えていません（ちょうど半分を含みます）",
         ["Lumen"]),
        ("減った人が多いPR の減った人が、比べる人の半分を超えています", ["Fork", "Vega"]),
    ]


@pytest.mark.parametrize(("count", "last", "width"), [
    (1, "44.0", "300.0"), (2, "76.0", "300.0"), (3, "108.0", "300.0"),
    (5, "172.0", "300.0"), (8, "268.0", "324.0"), (11, "364.0", "420.0"),
    (12, "364.0", "420.0"), (17, "364.0", "420.0"), (18, "384.0", "440.0"),
])
def test_axis_spacing(count, last, width):
    """間隔の上下限と、理由の文に必要な図の最小幅を守る。"""
    months = [add_months("2025-03", index) for index in range(count)]
    axis, _ = html._axis(months)
    frame = html._chart_frame(axis)
    assert frame["heads"][0]["x"] == "44.0"
    assert frame["heads"][-1]["x"] == last
    assert frame["width"] == width
    assert (frame["x1"], frame["x2"], frame["height"], frame["middle"]) == (
        30, f"{float(last) + 5:.1f}", 206, 131,
    )


@pytest.mark.parametrize(("start", "expected"), [
    ("2025-11", [("11", "2025"), ("12", ""), ("1", "2026"), ("2", "")]),
    ("2026-01", [("1", "2026"), ("2", "")]),
])
def test_axis_labels(start, expected):
    """最初の月と年が変わった月の見出しに年を添える。"""
    axis, _ = html._axis(month_range(start, "2026-02"))
    assert [(head["label"], head["year"])
            for head in html._chart_frame(axis)["heads"]] == expected


def test_axis_is_shared_by_organizations():
    """早い時期が違う組織の行でも、同じ月を同じ座標に置く。"""
    first = _organization()
    later = _organization("org-b", early=_MONTHS[2:4])
    later_group = _team(later)
    later_prs = replace(later_group.prs, months=later_group.prs.months[2:])
    later_group = replace(later_group, prs=later_prs)
    data = _data([first, later], [_team(first), later_group])
    rows = html._view(data)["sections"][0]["rows"]
    positions = [
        {p["month"]: p["x"] for p in row["chart"]["series"]["pr"]["points"]} for row in rows
    ]
    assert positions[1] == {
        month: value for month, value in positions[0].items() if month >= _MONTHS[2]
    }
    assert positions[1][_MONTHS[2]] == "108.0"


def test_logarithmic_positions_match_ticks():
    """上下の対数目盛りの代表値が点と目盛り線で一致する。"""
    axis, _ = html._axis(_MONTHS)
    upper = html._series(axis, dict(zip(_MONTHS, (8, 4, 2, 1, 0.5, 0.25, 0.125))),
                         html._ratio_position)
    lower = html._series(axis, dict(zip(_MONTHS, (100_000, 10_000, 1000))), html._usage_position)
    upper_y = [point["y"] for point in upper["points"]]
    lower_y = [point["y"] for point in lower["points"]]
    assert upper_y == ["20.0", "36.0", "52.0", "68.0", "84.0", "100.0", "116.0"]
    assert lower_y == ["140.0", "168.0", "196.0"]
    ticks = html._chart_frame(axis)["ticks"]
    assert [tick["y"] for tick in ticks] == upper_y[1:-1] + lower_y
    assert [(tick["text"], tick["one"]) for tick in ticks] == [
        ("4倍", False), ("", False), ("1倍", True), ("", False), ("1/4", False),
        ("10万", False), ("1万", False), ("1千", False),
    ]


def test_gaps_split_lines_and_isolated_points_are_drawn():
    """欠けた月で線を切り、行と平均でも孤立した点だけは描く。"""
    org = _organization(start=_MONTHS[0])
    group = _team(org)
    medians = (1, 2, None, 3, 4, None, 2, None, 2, None, None)
    group = replace(
        group, lines=replace(group.lines, months=_series(medians, raw_scale=32)),
        primary_requests=replace(group.primary_requests,
                                 months=_series(medians, raw_scale=9000, ratio_base=2)),
    )
    view = _row(org, group)["chart"]["series"]
    page = _Page(html._render(_data([org], [group])))
    for name in ("line", "mean"):
        assert len(view[name]["segments"]) == 2
        assert [p["month"] for p in view[name]["points"] if p["alone"]] == ["2025-09", "2025-11"]
        assert "2025-05" not in {p["month"] for p in view[name]["points"]}
        element = next(page.root.select("g", name))
        assert _series_counts(element) == (2, 2, 0, 0)


def test_edges_keep_original_values_and_include_exact_limits():
    """範囲外の点を寄せ、範囲の両端は通常点、説明は元の値にする。"""
    org = _organization()
    group = _team(org)
    pr_months = _series((9.5, 0.1, 0, 8, 0.125, 2.5), months=_MONTHS[:6], raw_scale=12)
    group = replace(
        group, prs=replace(group.prs, months=pr_months),
        lines=replace(group.lines, months=_series((None,), months=_MONTHS[5:6])),
        primary_requests=replace(group.primary_requests, months=_series(
            (500, 120_000, 1000, 100_000), months=_MONTHS[1:5], ratio_base=19_000,
        )),
    )
    chart = _row(org, group)["chart"]
    pr = chart["series"]["pr"]
    assert [p["y"] for p in pr["outside"]] == ["20.0", "116.0", "116.0"]
    assert [p["tip"].split("PR ")[1].split("（")[0] for p in pr["outside"]] == [
        "9.5倍", "0.1倍", "0.0倍",
    ]
    assert [p["y"] for p in pr["points"][:2]] == ["20.0", "116.0"]
    assert pr["points"][2]["tip"] == (
        "2025年8月: PR 2.5倍（中央値 30件）・マージした行 —（中央値 —）"
    )
    use = chart["series"]["use"]
    assert [p["y"] for p in use["outside"]] == ["196.0", "140.0"]
    assert [p["y"] for p in use["points"]] == ["196.0", "140.0"]
    assert use["outside"][1]["tip"] == "2025年5月: 使う量の中央値 120,000回・平均 168,000回"


def test_steps_follow_pr_ratio_and_usage_median():
    """▼は行には付けず、PR と使う量の中央値の点の8px上に置く。"""
    org = _organization()
    chart = _row(org, _nebula(org))["chart"]
    assert chart["steps"] == [
        {"cls": "pr", "x": "300.0", "y": "50.6"},
        {"cls": "use", "x": "236.0", "y": "174.6"},
    ]
    for mark, month in zip(chart["steps"], ("2025-11", "2025-09"), strict=True):
        point = next(p for p in chart["series"][mark["cls"]]["points"] if p["month"] == month)
        assert float(mark["y"]) == pytest.approx(float(point["y"]) - 8)


@pytest.mark.parametrize("missing", [None, "pr", "use"])
def test_end_labels_use_target_value(missing):
    """対象月の値だけを書き、回数は平均でなく中央値を使う。"""
    org = _organization()
    group = _nebula(org)
    blank = co.MonthValue(_TARGET, None, None, None, reason=_REASON.MISSING_MATERIAL)
    if missing == "pr":
        group = replace(group, prs=replace(group.prs, months=(*group.prs.months[:-1], blank),
                                           trend=co.Trend(_MONTHS[:3], 2.5, None, blank.reason)))
    if missing == "use":
        use = group.primary_requests
        group = replace(group, primary_requests=replace(
            use, months=(*use.months[:-1], blank),
            trend=co.Trend(use.trend.base_months, 1600, None, blank.reason),
        ))
    chart = _row(org, group)["chart"]
    assert [entry["text"] for entry in chart["ends"]] == [
        label for kind, label in (("pr", "3.7 倍"), ("use", "9.5 千回")) if kind != missing
    ]
    for entry in chart["ends"]:
        series = chart["series"]["pr" if entry["cls"] == "v" else "use"]
        point = next(point for point in series["points"] if point["month"] == _TARGET)
        assert entry["x"] == "372.0"
        assert float(entry["y"]) == pytest.approx(float(point["y"]) + 4)


@pytest.mark.parametrize(("early", "previous", "expected"), [
    (_MONTHS[:3], _PREVIOUS, [("30.0", "92.0"), ("190.0", "92.0"), ("286.0", "92.0")]),
    (_MONTHS[:3], _EMPTY, [("30.0", "92.0"), ("286.0", "92.0")]),
    (_MONTHS[5:7], co.Period(_MONTHS[6:8]),
     [("190.0", "60.0"), ("222.0", "60.0"), ("286.0", "92.0")]),
])
def test_period_bands_include_overlaps(early, previous, expected):
    """空の期間は省き、1か月重なる期間は帯を別々に作る。"""
    org = _organization(early=early, previous=previous)
    assert [(band["x"], band["width"]) for band in _row(org, _team(org))["chart"]["bands"]] == (
        expected
    )


@pytest.mark.parametrize(("base", "expected"), [
    (0, "行は、早い時期の中央値が0のため倍率を出せません"),
    (None, "行は、早い時期の値がないため倍率を出せません"),
    (1500, ""),
])
def test_line_ratio_reason_depends_on_baseline(base, expected):
    """基準が無い場合だけ理由を表示し、対象月だけの欠けは代替文で「値なし」と示す。"""
    org = _organization()
    group = _team(org, line_base=base, line_change=None if base is None else _CERTAIN)
    if base == 1500:
        lines = group.lines
        blank = co.MonthValue(_TARGET, None, None, None, reason=_REASON.NO_COMMITS)
        group = replace(group, lines=replace(
            lines, trend=co.Trend(org.periods.early.months, base, None, _REASON.NO_COMMITS),
            months=(*lines.months[:-1], blank),
        ))
    chart = _row(org, group)["chart"]
    assert chart["blank"] == expected
    if expected:
        assert expected in chart["label"]
        assert "マージした行の倍率:" not in chart["label"]
        page = _Page(html._render(_data([org], [group])))
        plot = list(page.root.select("svg", "plot"))[-1]
        assert any(note.text() == expected and note.attrs["y"] == "131"
                   for note in plot.select("text"))
    else:
        assert "マージした行の倍率:" in chart["label"]
        assert "2026年1月 値なし" in chart["label"]


@pytest.mark.parametrize(("start", "count"), [
    ("2025-10", 4), ("2025-11", 3), ("2025-12", 2), ("2026-01", 1), ("2026-04", 0), (None, 0),
])
def test_usage_lines_start_at_usage_start(start, count):
    """線は起点から描き、線を省く場合も直近の期間値は引き続き表示する。"""
    org = _organization(start=start)
    row = _row(org, _team(org))
    chart = row["chart"]
    for name in ("use", "mean"):
        series = chart["series"][name]
        assert [p["month"] for p in series["points"] + series["outside"]] == (
            list(_MONTHS[-count:]) if count else []
        )
    assert any(end["cls"] == "w" for end in chart["ends"]) is bool(count)
    if count:
        assert "使う量の中央値:" in chart["label"]
        assert "使う量の平均:" in chart["label"]
        if count < 4:
            assert "2025年10月 5,500回" not in chart["label"]
    else:
        assert "使う量の中央値:" not in chart["label"]
        assert "使う量の平均:" not in chart["label"]
        assert "使う量の線は、使い始めの月がまだないため、描いていません" in chart["label"]
    assert row["numbers"][2]["main"].endswith("→ 8,800")
    assert row["numbers"][2]["side"].endswith("→ 12,400")


_NEBULA_NUMBERS = [
    ("PR（件）", "3 → 5 → 13", "平均 3 → 6 → 13"),
    ("マージした行（2025年3月・2025年8月を除く）", "235 → 988 → 5,679",
     "平均 310 → 1,234 → 6,789"),
    ("使う量（最初は2025年4〜6月）", "4,206 → 9,500 → 23,435", "平均 5,441 → 11,000 → 31,000"),
    ("同じ所での伸び", "1.9 倍", "増えた分の 15%は新しいリポジトリ"),
    ("マージまで", "30 分 → 1.3 時間 → 19.5 時間", "遅い1割の境目 25 → 72 → 101 時間"),
    ("10分以内にマージ", "20% → 12% → 6%", "1件の大きさ 47 → 62 → 1,235 行"),
    ("最も使う1人（行は2025年6月・2025年8月を除く）", "29% → 34%",
     "回数1回あたり 0.13 → 1.01 → 0.65 行"),
]


def _number_cells(row):
    """表示用の材料を、注記を含めた行名と中央と右の組にする。"""
    return [
        (cell["name"] + (f"（{cell['note']}）" if cell.get("note") else ""),
         cell["main"], cell["side"])
        for cell in row["numbers"]
    ]


def test_seven_number_rows():
    """欄ごとに違う集計値を、対応する7行の左右と注記に表示する。"""
    org = _organization()
    assert _number_cells(_row(org, _nebula(org))) == _NEBULA_NUMBERS


def test_no_increase_in_new_repositories_is_zero_percent():
    """増えた分がすべてもとからのリポジトリなら、値なしと区別して0%と書く。"""
    org = _organization()
    group = _team(org)
    group = replace(group, prs=replace(group.prs, repositories=co.RepositoryGrowth(1.5, 0)))
    assert _number_cells(_row(org, group))[3] == (
        "同じ所での伸び", "1.5 倍", "増えた分の 0%は新しいリポジトリ",
    )


@pytest.mark.parametrize("all_usage_missing", [False, True])
def test_number_rows_distinguish_zero_and_missing(all_usage_missing):
    """0件、値なし、未集計の月、注記が無い場合を書き分ける。"""
    org = _organization(early=("2025-08", "2025-09"), start="2025-09")
    group = _team(org, "Lumen", line_change=None)
    group = replace(
        group, prs=_prs(org, _CERTAIN, "2025-11", False, previous_zero=True),
        lines=replace(group.lines, previous=replace(group.lines.previous, months=("2025-10",))),
        primary_requests=_use(org, skipped=("2025-09",)),
    )
    if all_usage_missing:
        blank = _period((), None, None, None)
        detail = _request_details(blank, None, None)
        use = replace(group.primary_requests, first_use=blank, previous=blank, recent=blank,
                      first_use_details=detail, previous_details=detail, recent_details=detail,
                      used_every_recent_month=None, increased_people=None)
        group = replace(group, primary_requests=use)
    rows = _number_cells(_row(org, group))
    assert rows[0] == ("PR（件）", "12 → 0 → 18", "平均 15 → 0 → 25")
    assert rows[1] == (
        "マージした行（2025年8〜9月を除く）", "— → 2,100 → 2,600", "平均 — → 2,500 → 4,100",
    )
    assert rows[2] == (
        "使う量", "— → — → —" if all_usage_missing else "— → 5,200 → 8,800",
        "平均 — → — → —" if all_usage_missing else "平均 — → 6,100 → 12,400",
    )
    assert rows[3] == ("同じ所での伸び", "1.0 倍", "")
    assert rows[4] == ("マージまで", "30 分 → — → 2.3 時間", "遅い1割の境目 24 → — → 60 時間")
    assert rows[5] == ("10分以内にマージ", "23% → — → 31%", "1件の大きさ 100 → — → 770 行")
    assert rows[6] == (
        ("最も使う1人", "— → —", "回数1回あたり — → — → —") if all_usage_missing else
        ("最も使う1人（行は2025年9月を除く）", "45% → 39%", "回数1回あたり — → 0.85 → 1.20 行")
    )


@pytest.mark.parametrize(("changed", "months", "untestable", "expected"), [
    ((), (), (), "確か"),
    ((co.Check.PERSON,), (), (), "1人で変わる"),
    (tuple(co.Check), ("2025-12", _TARGET), (),
     "1人で変わる、ひと月で変わる: 2025年12月・1月、増減の目安で変わる"),
    ((), (), tuple(co.Check), "1人では試せない、ひと月では試せない、増減の目安では試せない"),
    ((co.Check.MONTH,), ("2025-05",), (co.Check.MONTH,),
     "ひと月で変わる: 2025年5月、ひと月では試せない"),
])
def test_certainty_and_people_counts(changed, months, untestable, expected):
    """PR と行の確かさを個別に示し、印の数にはPRの増減を使う。"""
    org = _organization()
    group = _team(
        org, change=co.Change(4, 2, 1, changed, months, untestable),
        line_change=co.Change(2, 1, 4, (co.Check.RATE,), (), ()),
    )
    row = _row(org, group)
    assert row["marks"] == {"up": 4, "flat": 2, "down": 1}
    assert row["counts"] == [
        {"people": "PR 増 4・小幅 2・減 1", "certainty": f"（{expected}）"},
        {"people": "行 増 2・小幅 1・減 4", "certainty": "（増減の目安で変わる）"},
    ]
    without_lines = _row(org, _team(org, line_change=None))
    assert without_lines["counts"][1] == {
        "people": "行 数えられる月が足りないため、比べられません", "certainty": "",
    }


def test_notes_follow_issue_order_then_calendar():
    """端末と同じ注意を同じ順で示し、暫定の年の注意を最後に加える。"""
    org = _organization()
    issues = (
        co.Issue("2025-05", org.name, "架空スペース", co.Material.MEMBERS, ("seats",),
                 _REASON.DISTANT_MEMBERS, "2025-07-01"),
        co.Issue(_TARGET, "org-b", None, co.Material.SPEND, ("organization",), _REASON.NO_SPEND),
    )
    data = _data([org], [_team(org)], provisional=("2026",), issues=issues)
    page = _Page(html._render(data))
    notes = next(page.root.select("div", "notes"))
    assert [item.text() for item in notes.select("li")] == [
        *(cross_org_issue_text(issue) for issue in issues),
        provisional_calendar_text(data.calendar),
    ]
    assert "材料の注意" not in html._render(replace(
        data, issues=(), calendar=replace(data.calendar, provisional_years=()),
    ))


def test_unlisted_groups_show_reasons_and_count_all_same_names():
    """組織と理由をまとめ、主表と同名でも種別を添え、不足する材料を示す。"""
    org_a, org_c, org_d, org_h, org_z = map(
        _organization, ("org-a", "org-c", "org-d", "org-h", "org-z"),
    )
    missing = (
        *(co.MissingMaterial(month, co.Material.GITHUB) for month in _MONTHS[:3]),
        co.MissingMaterial("2025-11", co.Material.SPEND),
        co.MissingMaterial("2025-12", co.Material.SPEND),
        co.MissingMaterial("2025-12", co.Material.GITHUB),
    )
    groups = (
        _team(org_a, "Comet"), _other(org_a, "Comet", _REASON.EARLY_NOT_SET, scope=_DEPT),
        _other(org_a, "Same", _REASON.TOO_FEW_PEOPLE, compared=2),
        _other(org_a, "Same", _REASON.TOO_FEW_PEOPLE, scope=_DEPT, compared=0),
        _other(org_a, "架空企画部", _REASON.NO_ROLE_OR_GITHUB_ID, scope=_DEPT),
        _other(org_c, "", _REASON.GITHUB_NOT_CONFIGURED, scope=_WHOLE),
        _other(org_h, "企画・開発", _REASON.MISSING_MATERIAL, missing=missing),
        _other(org_h, "Atlas", _REASON.MISSING_MATERIAL, missing=missing),
        _other(org_z, "Fork", _REASON.EARLY_OVERLAPS_RECENT),
    )
    page = _Page(html._render(_data([org_a, org_c, org_d, org_h, org_z], groups)))
    listed = next(page.root.select("div", "notes"))
    assert [item.text() for item in listed.select("li")] == [
        "org-a: 早い時期の指定がない — Comet（部署）",
        "org-a: 比べられる人が3人未満 — Same（部署・今は0人）、Same（チーム・今は2人）",
        "org-a: 職種か GitHub ID の記入がない — 架空企画部",
        "org-c: GitHub の設定がない — 組織全体",
        "org-d: 3人以上の集まりがない",
        (
            "org-h: 材料が足りない（2025-03〜2025-05・2025-12 の GitHub のキャッシュ、"
            "2025-11・2025-12 の支出レポート） — Atlas、企画・開発"
        ),
        "org-z: 早い時期と直近が重なる — Fork",
    ]


def test_unlisted_groups_use_configured_minimum():
    """集まりが無い組織と人数不足の集まりに、設定した人数の下限を示す。"""
    org_a, org_b = _organization(), _organization("org-b")
    data = _data([org_a, org_b], [_other(org_a, "Comet", _REASON.TOO_FEW_PEOPLE, compared=3)])
    page = _Page(html._render(replace(data, rules=replace(data.rules, min_people=4))))
    assert [item.text() for item in next(page.root.select("div", "notes")).select("li")] == [
        "org-a: 比べられる人が4人未満 — Comet（今は3人）", "org-b: 4人以上の集まりがない",
    ]


def test_no_comparable_groups_retains_notes_and_guide():
    """主表が空でも一覧、注意、主製品を含む読み方を残す。"""
    org = _organization()
    group = _other(org, "Comet", _REASON.EARLY_NOT_SET)
    issue = co.Issue(_TARGET, "org-b", None, co.Material.SPEND, ("organization",), _REASON.NO_SPEND)
    data = _data([org], [group], months=(), issues=(issue,))
    page = _Page(html._render(data))
    assert "比べられるチームがありません。" in page.root.text()
    assert not list(page.root.select("table"))
    assert "ここに載せていない集まり" in page.root.text()
    assert cross_org_issue_text(issue) in page.root.text()
    guide = next(page.root.select("div", "guide")).text()
    assert all(product in guide for product in data.rules.primary_products)


def test_rules_are_rendered_with_decimal_settings():
    """画面の目安と主製品名は集計結果の設定を参照する。"""
    org = _organization()
    data = _data([org], [_team(org)])
    rules = replace(
        data.rules, step_ratio=1.25, change_rate=0.145, check_rates=(0.05, 0.35),
        min_pr_change=2, min_line_change=1500, quick_minutes=15, large_commit_lines=12_000,
        min_people=4, min_early_prs=3, slow_ratio=2.5, slow_without_one_ratio=1.75,
        slow_min_prs=40, roles=("架空開発", "架空調査"), primary_products=("Nebula", "Comet"),
    )
    page = _Page(html._render(replace(data, rules=rules)))
    words = page.root.text()
    for expected in (
        "1.25倍を超え", "早い時期の14.5%以上", "目安を5%や35%に", "PR は2件、行は1,500行以上",
        "15分以内にマージ", "12,000行を超えて", "4人未満の集まりは載せません", "PR が3件以上",
        "早い時期の2.5倍以上で、どの1人を外しても1.75倍以上", "PR が40件",
        "職種が架空開発・架空調査",
    ):
        assert expected in words
    assert "Nebula・Comet の回数" in next(page.root.select("ul", "key")).text()
    assert "Nebula・Comet の、1人ずつの回数" in next(page.root.select("div", "guide")).text()


def test_html_structure_and_nebula_values():
    """区分と表の構造、7行、系列、▼と人数の印がテンプレート内で対応する。"""
    org = _organization()
    data = _data([org], [_nebula(org), _other(org, "Alt", _REASON.EARLY_NOT_SET)])
    page = _Page(html._render(data))
    table = next(page.root.select("table", "teams"))
    bodies = table.children("tbody")
    assert len(bodies) == 3
    assert all(body.children()[0].children()[0].attrs["scope"] == "rowgroup" for body in bodies)
    row = bodies[0].children("tr")[1]
    name = next(row.select("th", "name"))
    assert name.text() == (
        "Nebula-AIorg-a・チーム9人中7人を比べる"
        "2025年3〜5月 → 2025年8〜10月 → 2025年11月〜2026年1月 "
    )
    values = next(row.select("table", "numbers"))
    assert [tuple(cell.text() for cell in tr.children()) for tr in values.select("tr")] == (
        _NEBULA_NUMBERS
    )
    plot = next(row.select("svg", "plot"))
    assert {series.attrs["class"]: _series_counts(series) for series in plot.children("g")} == {
        "pr": (2, 8, 2, 10), "line": (2, 1, 0, 0), "use": (1, 9, 1, 10), "mean": (1, 0, 2, 0),
    }
    steps = [(step.attrs["class"], step.attrs["transform"]) for step in plot.select("path", "step")]
    assert steps == [
        ("step pr", "translate(300.0 50.6)"), ("step use", "translate(236.0 174.6)"),
    ]
    label = plot.attrs["aria-label"]
    assert label.startswith(
        "org-a・チーム「Nebula-AI」の月の動き。早い時期は2025年3〜5月、"
        "前の3か月は2025年8〜10月、直近の3か月は2025年11月〜2026年1月。"
    )
    assert next(plot.select("circle", "hit")).text() == (
        "2025年3月: PR 1.0倍（中央値 3件）・マージした行 —（中央値 —）"
    )
    assert "2025年4月: PR 0.5倍（中央値 1件）・マージした行 1.1倍（中央値 105行）" in [
        hit.text() for hit in plot.select("circle", "hit")
    ]
    assert next(page.root.select("h1")).text() == "組織をまたいだ活用の分析 — 2026-01"
    assert next(page.root.select("title")).text() == "組織をまたいだ活用の分析 2026-01"
    assert "2025年7月 値なし" in label
    assert "使う量の中央値: 2025年4月 1,000回" in label
    assert "PR の伸びは2025年11月から続いています" in label
    assert "使う量の伸びは2025年9月から続いています" in label
    judge = next(row.select("td", "judge"))
    assert judge.text() == (
        "PR 増 4・小幅 2・減 1（1人で変わる、ひと月で変わる: 2025年5月・2025年12月、"
        "ひと月では試せない）行 増 3・小幅 1・減 3（増減の目安で変わる）"
    )
    assert [mark.children()[0].attrs["class"] for mark in judge.select("svg", "mark")] == [
        "up", "up", "up", "up", "flat", "flat", "down",
    ]
    assert [tag.tag for tag in page.root.select() if tag.tag in {"h1", "h2", "h3"}] == [
        "h1", "h2", "h3", "h2",
    ]


def _written(nodes, *names):
    """要素ごとに、指定した属性と文字を並べる。"""
    return [(*(node.attrs[name] for name in names), node.text()) for node in nodes]


def test_template_places_every_mark():
    """表示用の材料の座標と文字を、月の見出しと、各行の図の対応する要素に書く。"""
    first, later = _organization(), _organization("org-b", early=_MONTHS[2:4])
    data = _data([first, later], [_nebula(first), _team(later, line_base=0)])
    view = html._view(data)
    frame = view["chart"]
    head, *plots = _Page(html._render(data)).root.select("svg", "plot")
    assert _written(head.select("text"), "x") == [
        (month["x"], label) for month in frame["heads"]
        for label in (month["year"], month["label"]) if label
    ]
    rows = [row for section in view["sections"] for row in section["rows"]]
    for row, plot in zip(rows, plots, strict=True):
        chart = row["chart"]
        assert _written(plot.select("rect", "band"), "x", "width") == [
            (band["x"], band["width"], "") for band in chart["bands"]
        ]
        assert _written(plot.select("line"), "class", "x1", "x2", "y1", "y2") == [
            ("one" if tick["one"] else "grid", "30", frame["x2"], tick["y"], tick["y"], "")
            for tick in frame["ticks"]
        ]
        texts = list(plot.select("text"))
        assert _written([text for text in texts if "text-anchor" in text.attrs], "x", "y") == [
            ("26", tick["y"], tick["text"]) for tick in frame["ticks"] if tick["text"]
        ]
        assert _written([text for text in texts if "class" in text.attrs], "class", "x", "y") == [
            (end["cls"], end["x"], end["y"], end["text"]) for end in chart["ends"]
        ]
        assert _written(plot.select("path", "step"), "class", "transform") == [
            (f"step {step['cls']}", f"translate({step['x']} {step['y']})", "")
            for step in chart["steps"]
        ]
        for name, series in chart["series"].items():
            drawn = next(plot.select("g", name))
            dots = [p for p in series["points"] if name in {"pr", "use"} or p["alone"]]
            tips = [p for p in series["points"] + series["outside"] if "tip" in p]
            assert _written(drawn.select("polyline"), "points") == [
                (segment, "") for segment in series["segments"]
            ]
            assert _written(drawn.select("circle", "dot"), "cx", "cy") == [
                (p["x"], p["y"], "") for p in dots
            ]
            assert _written(drawn.select("path", "edge"), "transform") == [
                (f"translate({p['x']} {p['y']})", "") for p in series["outside"]
            ]
            assert _written(drawn.select("circle", "hit"), "cx", "cy") == [
                (p["x"], p["y"], p["tip"]) for p in tips
            ]


@pytest.mark.parametrize(("scope", "name", "expected"), [
    (_DEPT, "架空開発部", "org-a・部署「架空開発部」の月の動き"),
    (_WHOLE, "", "org-a・組織全体の月の動き"),
])
def test_plot_description_names_the_scope(scope, name, expected):
    """代替の文で部署と組織全体をそれぞれの名前で呼ぶ。"""
    org = _organization()
    assert _row(org, _team(org, name, scope=scope))["chart"]["label"].startswith(expected)


def test_names_are_escaped_in_text_and_svg_description():
    """組織、チーム、職種、製品、スペースの名前をタグや式として解釈しない。"""
    payload = """<b>&"' </svg> {{ 7 * 7 }}"""
    org = _organization()
    data = _data([org], [_team(org), _other(org, "Alt", _REASON.EARLY_NOT_SET)])
    issue = co.Issue(
        _TARGET, org.name, "workspace", co.Material.SPEND, ("seats",), _REASON.NO_SPEND,
    )
    baseline = replace(data, issues=(issue,))
    named = replace(
        baseline, organizations=(replace(org, name=payload),),
        groups=tuple(
            replace(group, organization=payload, name=payload) for group in data.groups
        ),
        rules=replace(data.rules, roles=(payload,), primary_products=(payload,)),
        issues=(replace(issue, organization=payload, workspace=payload),),
    )
    source = html._render(named)
    page = _Page(source)
    assert [node.tag for node in page.root.select()] == [
        node.tag for node in _Page(html._render(baseline)).root.select()
    ]
    assert next(page.root.select("th", "name")).text().startswith(f"{payload}{payload}・チーム")
    notes, listed = page.root.select("div", "notes")
    assert f"{payload}（{payload}）" in notes.text()
    assert f"{payload}: 早い時期の指定がない — {payload}（チーム）" in listed.text()
    assert payload in next(page.root.select("ul", "key")).text()
    guide = next(page.root.select("div", "guide")).text()
    assert f"職種が{payload}で" in guide
    assert f"{payload} の、1人ずつの回数" in guide
    assert list(page.root.select("svg", "plot"))[-1].attrs["aria-label"].startswith(
        f"{payload}・チーム「{payload}」の月の動き"
    )
    assert "&lt;b&gt;&amp;&#34;&#39; &lt;/svg&gt;" in source


_TEMPLATE_DIR = Path(html.__file__).resolve().parent.parent / "templates"


def test_html_is_self_contained_and_uses_only_internal_links():
    """外部の読み込みや実行、コメント、固定の節以外のリンクを持たない。"""
    forbidden = ("<script", "<details", "<link", "<img", "style=", "src=", "<!--", "http:",
                 "https:", "url(", "@import")
    for asset in ("cross-org.html.j2", "cross-org.css"):
        source = (_TEMPLATE_DIR / asset).read_text(encoding="utf-8").lower()
        assert all(token not in source for token in forbidden)
    org = _organization()
    page = _Page(html._render(_data([org], [_nebula(org)])))
    assert not page.comments
    css = next(page.root.select("style")).text()
    assert "/*" not in css
    attributes = [attr for node in page.root.select() for attr in node.attrs.items()]
    assert not [name for name, _ in attributes if name in {"style", "src"} or name.startswith("on")]
    assert Counter(value for name, value in attributes if name == "id") == {"teams": 1, "guide": 1}
    assert Counter(value for name, value in attributes if name == "href") == {
        "#teams": 1, "#guide": 1,
    }


def test_wide_table_scrolls_inside_its_frame():
    """月の軸と全行を持つ表を、横に送れる枠の中に置く。"""
    org = _organization()
    page = _Page(html._render(_data([org], [_team(org)])))
    frame = next(page.root.select("div", "scroll"))
    assert list(frame.select("table", "teams")) == list(page.root.select("table", "teams"))
    assert ".scroll{overflow-x:auto}" in next(page.root.select("style")).text()


def test_colors_use_theme_variables():
    """明暗で同じ名前の変数を定義し、色は変数から取り、当たり判定は透明に保つ。"""
    org = _organization()
    page = _Page(html._render(_data([org], [_nebula(org)])))
    css = next(page.root.select("style")).text()
    assert "@media (prefers-color-scheme:dark){:root{" in css
    light, dark = (
        set(re.findall(r"--[a-z0-9]+(?=:)", block)) for block in re.findall(r":root\{([^}]*)\}", css)
    )
    assert set(re.findall(r"var\((--[a-z0-9]+)\)", css)) <= light == dark
    without_root = re.sub(r":root\{[^}]*\}", "", css)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", without_root)
    assert "transparent" in re.search(r"\.hit\{[^}]*\}", without_root)[0]


def test_writer_is_deterministic_and_normalizes_input_newlines(tmp_path):
    """保存先を作り、UTF-8・BOMなし・LF・末尾改行1つの同じバイト列を書く。"""
    org = _organization()
    group = _team(org, "Comet\r\nNorth\rSouth")
    data = _data([org], [group])
    one, two = (tmp_path / label / "summary" / "cross-org-202601.html" for label in ("one", "two"))
    write_cross_org_html(data, one)
    write_cross_org_html(data, two)
    saved = one.read_bytes()
    assert saved == two.read_bytes() == html._render(data).encode("utf-8")
    assert not saved.startswith(b"\xef\xbb\xbf")
    assert saved.endswith(b"</html>\n")
    assert b"\r" not in saved
    assert b"Comet\nNorth\nSouth" in saved
