"""全組織を見られる運用者向けの画面を、横断分析の集計結果だけから作る。

表示の材料は辞書とリストで渡し、HTML と SVG のタグはテンプレートだけに書く。
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path

from ..adoption import GroupScope
from ..cross_org import (
    Change,
    Check,
    CrossOrgData,
    Group,
    GroupLines,
    GroupPrs,
    GroupRequests,
    Judgment,
    MonthValue,
    Organization,
    Period,
    Reason,
    Rules,
)
from .cross_org_format import (
    durations,
    month_runs,
    month_text,
    number,
    numbers,
    percent,
    percentages,
    period_text,
    setting,
    thousands,
)
from .cross_org_text import (
    cross_org_issue_text,
    group_reason_text,
    provisional_calendar_text,
)
from .csv_out import normalize_cell_newlines
from .document import _atomic_write
from .html import _HTML_ENV, _asset, _join_lines
from .minify import strip_css_comments

_SCOPES = {
    GroupScope.TEAM: "チーム",
    GroupScope.DEPARTMENT: "部署",
    GroupScope.ORGANIZATION: "組織全体",
}
_SECTIONS = (
    (Judgment.INCREASED, "増えた人が多い", "PR の増えた人が、比べる人の半分を超えています"),
    (
        Judgment.MIXED, "人によって分かれている",
        "増えた人も減った人も、半分を超えていません（ちょうど半分を含みます）",
    ),
    (Judgment.DECREASED, "減った人が多い", "PR の減った人が、比べる人の半分を超えています"),
)
_CHANGED_BY = {Check.PERSON: "1人で変わる", Check.RATE: "増減の目安で変わる"}
_UNTESTABLE = {
    Check.PERSON: "1人では試せない",
    Check.MONTH: "ひと月では試せない",
    Check.RATE: "増減の目安では試せない",
}
_NO_USAGE_LINE = "使う量の線は、使い始めの月がまだないため、描いていません"

# 月が増えたら間隔を詰め、詰め切ってから図を横に伸ばす。
_MIN_SPACING, _MAX_SPACING = 20, 32
_AXIS_SPAN, _FIRST_X = 320, 44
_GRID_LEFT, _GRID_TAIL = 30, 5
_CHART_TAIL, _MIN_WIDTH, _HEIGHT = 56, 300, 206
_LINE_NOTE_Y = 131
_BAND_PADDING = 7 / 16
_STEP_OFFSET, _END_OFFSET_X, _END_OFFSET_Y = 8, 8, 4

_RATIO_LIMITS, _RATIO_Y = (1 / 8, 8), (20, 116)
_USAGE_LIMITS, _USAGE_Y = (1000, 100_000), (140, 196)
_RATIO_TICKS = ((4, "4倍"), (2, ""), (1, "1倍"), (0.5, ""), (0.25, "1/4"))
_USAGE_TICKS = ((100_000, "10万"), (10_000, "1万"), (1000, "1千"))

_Axis = dict[str, float]
_MonthlyValues = dict[str, float | None]
_Position = Callable[[float], tuple[float, bool]]


def _axis(months: Sequence[str]) -> tuple[_Axis, float]:
    """全行が共有する月の x 座標と間隔を求める。"""
    spacing = min(_MAX_SPACING, max(_MIN_SPACING, _AXIS_SPAN / max(len(months) - 1, 1)))
    return {month: _FIRST_X + index * spacing for index, month in enumerate(months)}, spacing


def _scale(limits: tuple[float, float], area: tuple[int, int]) -> _Position:
    """値を対数目盛りへ写し、範囲の外にあったかも返す。"""
    low, high = limits
    top, bottom = area
    span = math.log(high / low)

    def position(value: float) -> tuple[float, bool]:
        """0以下も含め、対数を取る前に範囲内へ収める。"""
        clamped = min(max(value, low), high)
        fraction = math.log(clamped / low) / span
        return bottom - fraction * (bottom - top), clamped != value

    return position


_ratio_position = _scale(_RATIO_LIMITS, _RATIO_Y)
_usage_position = _scale(_USAGE_LIMITS, _USAGE_Y)


def _chart_frame(axis: _Axis) -> dict:
    """共通の幅、目盛り、月と年の見出しを組み立てる。"""
    last = max(axis.values(), default=_FIRST_X)
    return {
        "width": f"{max(last + _CHART_TAIL, _MIN_WIDTH):.1f}",
        "height": _HEIGHT,
        "x1": _GRID_LEFT,
        "x2": f"{last + _GRID_TAIL:.1f}",
        "middle": _LINE_NOTE_Y,
        "ticks": [
            *(
                {"y": f"{_ratio_position(value)[0]:.1f}", "text": label, "one": value == 1}
                for value, label in _RATIO_TICKS
            ),
            *(
                {"y": f"{_usage_position(value)[0]:.1f}", "text": label, "one": False}
                for value, label in _USAGE_TICKS
            ),
        ],
        "heads": [
            {
                "x": f"{month_x:.1f}",
                "label": str(int(month[5:])),
                "year": month[:4] if index == 0 or month[5:] == "01" else "",
            }
            for index, (month, month_x) in enumerate(axis.items())
        ],
    }


def _segments(
    axis: _Axis, values: _MonthlyValues, position: _Position,
) -> list[list[dict]]:
    """欠けた月で系列を切り、点に元の月と座標、端に寄せたかを持たせる。"""
    segments: list[list[dict]] = []
    segment: list[dict] = []
    for month, month_x in axis.items():
        value = values.get(month)
        if value is None:
            if segment:
                segments.append(segment)
                segment = []
            continue
        point_y, outside = position(value)
        segment.append({
            "x": f"{month_x:.1f}", "y": f"{point_y:.1f}", "month": month, "edge": outside,
        })
    if segment:
        segments.append(segment)
    return segments


def _series(
    axis: _Axis, values: _MonthlyValues, position: _Position,
    tooltip: Callable[[str], str] | None = None,
) -> dict:
    """折れ線と、範囲内の点、端の印をテンプレートへ渡す形にする。"""
    lines, inside, outside = [], [], []
    for segment in _segments(axis, values, position):
        if len(segment) > 1:
            lines.append(" ".join(f"{p['x']},{p['y']}" for p in segment))
        for point in segment:
            point["alone"] = len(segment) == 1
            if tooltip is not None:
                point["tip"] = tooltip(point["month"])
            (outside if point["edge"] else inside).append(point)
    return {"segments": lines, "points": inside, "outside": outside}


def _pr_tooltip(prs: GroupPrs, lines: GroupLines) -> Callable[[str], str]:
    """PR の点に PR と行の補正前の中央値と倍率を添える。"""
    pr_months = {value.month: value for value in prs.months}
    line_months = {value.month: value for value in lines.months}

    def describe(month: str) -> str:
        """線の端へ寄せる前の値で、同じ月の2系列を説明する。"""
        pr = pr_months[month]
        line = line_months.get(month)
        ratio = line.adjusted_ratio if line is not None else None
        median = line.median if line is not None else None
        return (
            f"{month_text(month, '')}: PR {number(pr.adjusted_ratio, 1, '倍')}"
            f"（中央値 {number(pr.median, unit='件')}）"
            f"・マージした行 {number(ratio, 1, '倍')}（中央値 {number(median, unit='行')}）"
        )

    return describe


def _usage_tooltip(median: _MonthlyValues, mean: _MonthlyValues) -> Callable[[str], str]:
    """使う量の点に補正前の中央値と平均を添える。"""
    def describe(month: str) -> str:
        """線の端へ寄せる前の回数を説明する。"""
        return (
            f"{month_text(month, '')}: 使う量の中央値 {number(median[month], unit='回')}"
            f"・平均 {number(mean[month], unit='回')}"
        )

    return describe


def _usage_months(use: GroupRequests, start: str | None) -> tuple[MonthValue, ...]:
    """図に描く、使い始めの月から後の月別値。使い始めが無いか対象月より後なら空。

    直近の期間値を出すため、月別値は使い始めより前の月も含むことがある。
    """
    if start is None:
        return ()
    return tuple(value for value in use.months if value.month >= start)


def _marks(
    axis: _Axis, target: str, pr: _MonthlyValues, median: _MonthlyValues,
    pr_step: str | None, usage_step: str | None,
) -> tuple[list[dict], list[dict]]:
    """PR と使う量の中央値に、伸び始めの印と対象月の値を付ける。"""
    steps, ends = [], []
    for kind, values, position, month in (
        ("pr", pr, _ratio_position, pr_step),
        ("use", median, _usage_position, usage_step),
    ):
        if month is not None:
            point_y, _ = position(values[month])
            steps.append({
                "cls": kind, "x": f"{axis[month]:.1f}", "y": f"{point_y - _STEP_OFFSET:.1f}",
            })

        value = values.get(target)
        if value is not None:
            point_y, _ = position(value)
            is_pr = kind == "pr"
            ends.append({
                "cls": "v" if is_pr else "w",
                "x": f"{axis[target] + _END_OFFSET_X:.1f}",
                "y": f"{point_y + _END_OFFSET_Y:.1f}",
                "text": number(value, 1, " 倍") if is_pr else thousands(value),
            })
    return steps, ends


def _bands(axis: _Axis, spacing: float, periods: Sequence[Period]) -> list[dict]:
    """月がある期間だけ、両端に余白を付けた帯を作る。"""
    padding = spacing * _BAND_PADDING
    return [
        {
            "x": f"{axis[period.months[0]] - padding:.1f}",
            "width": f"{axis[period.months[-1]] - axis[period.months[0]] + 2 * padding:.1f}",
        }
        for period in periods if period.months
    ]


def _line_note(lines: GroupLines) -> str:
    """対象月の欠けと区別し、早い時期の基準が無いか0の場合の理由を返す。"""
    base = lines.trend.adjusted_base
    if base is None:
        return "行は、早い時期の値がないため倍率を出せません"
    if base == 0:
        return "行は、早い時期の中央値が0のため倍率を出せません"
    return ""


def _described(axis: _Axis, values: _MonthlyValues, digits: int, unit: str) -> str:
    """月別の元の値を説明し、系列の開始前を省き、欠けた月だけ値なしと示す。"""
    return "、".join(
        f"{month_text(month, '')} "
        f"{number(values[month], digits, unit) if values[month] is not None else '値なし'}"
        for month in axis if month in values
    )


def _chart_label(
    group: Group, periods: Sequence[str], axis: _Axis, values: dict[str, _MonthlyValues],
    blank: str, steps: tuple[str | None, str | None],
) -> str:
    """図の期間、系列、欠け、伸び始めた月を代替の文にする。"""
    scope = _SCOPES[group.scope]
    subject = f"{scope}「{group.name}」" if group.name else scope
    early, previous, recent = periods
    descriptions = [
        (
            f"{group.organization}・{subject}の月の動き。"
            f"早い時期は{early}、前の3か月は{previous}、直近の3か月は{recent}"
        ),
        f"PR の倍率: {_described(axis, values['pr'], 1, '倍')}",
        blank or f"マージした行の倍率: {_described(axis, values['line'], 1, '倍')}",
    ]
    if values["use"]:
        descriptions.extend((
            f"使う量の中央値: {_described(axis, values['use'], 0, '回')}",
            f"使う量の平均: {_described(axis, values['mean'], 0, '回')}",
        ))
    else:
        descriptions.append(_NO_USAGE_LINE)
    descriptions.extend(
        f"{name}の伸びは{month_text(month, '')}から続いています"
        for name, month in zip(("PR ", "使う量"), steps, strict=True) if month is not None
    )
    return "。".join(descriptions)


def _chart(
    group: Group, org: Organization, axis: _Axis, spacing: float, periods: Sequence[str],
) -> dict:
    """1行分の図に系列、帯、印、代替の文をそろえる。"""
    prs, lines, use = group.prs, group.lines, group.primary_requests
    target = org.periods.recent.months[-1]
    used = _usage_months(use, org.usage_start)
    values = {
        "pr": {value.month: value.adjusted_ratio for value in prs.months},
        "line": {value.month: value.adjusted_ratio for value in lines.months},
        "use": {value.month: value.median for value in used},
        "mean": {value.month: value.mean for value in used},
    }
    series = {
        "pr": _series(axis, values["pr"], _ratio_position, _pr_tooltip(prs, lines)),
        "line": _series(axis, values["line"], _ratio_position),
        "use": _series(
            axis, values["use"], _usage_position, _usage_tooltip(values["use"], values["mean"]),
        ),
        "mean": _series(axis, values["mean"], _usage_position),
    }
    pr_step, usage_step = prs.trend.step_month, use.trend.step_month
    steps, ends = _marks(axis, target, values["pr"], values["use"], pr_step, usage_step)
    periods_for_bands = (org.periods.early, org.periods.previous, org.periods.recent)
    blank = _line_note(lines)
    return {
        "series": series, "steps": steps, "ends": ends,
        "bands": _bands(axis, spacing, periods_for_bands), "blank": blank,
        "label": _chart_label(group, periods, axis, values, blank, (pr_step, usage_step)),
    }


def _excluded(wanted: set[str], counted: set[str], year: str) -> str:
    """集計から外れた月を、続いている範囲ごとに示す。"""
    return "・".join(period_text(run, year) for run in month_runs(sorted(wanted - counted)))


def _certainty(change: Change, year: str) -> str:
    """判定が変わる条件を先に、試せない条件を後に示す。"""
    if change.certain:
        return "確か"
    changed = []
    for check in change.changed_by:
        if check is Check.MONTH:
            months = "・".join(month_text(month, year) for month in change.changed_months)
            changed.append(f"ひと月で変わる: {months}")
        else:
            changed.append(_CHANGED_BY[check])
    return "、".join([*changed, *(_UNTESTABLE[check] for check in change.untestable)])


def _people(name: str, change: Change | None, year: str) -> dict:
    """各指標の増・小幅・減の人数と、その判定の確かさを示す。"""
    if change is None:
        return {"people": f"{name} 数えられる月が足りないため、比べられません", "certainty": ""}
    return {
        "people": f"{name} 増 {change.increased}・小幅 {change.small}・減 {change.decreased}",
        "certainty": f"（{_certainty(change, year)}）",
    }


def _volumes(group: Group, org: Organization, year: str) -> list[dict]:
    """PR、行、使う量の中央値と平均と、採用した月の注記を並べる。"""
    prs, lines, use = group.prs, group.lines, group.primary_requests
    org_periods = (org.periods.early, org.periods.previous, org.periods.recent)
    line_periods = (lines.early, lines.previous, lines.recent)
    skipped = _excluded(
        {m for p in org_periods for m in p.months},
        {m for p in line_periods for m in p.months}, year,
    )
    first = org.periods.first_use.months
    return [
        {
            "name": name, "note": note,
            "main": numbers([p.median for p in periods]),
            "side": f"平均 {numbers([p.mean for p in periods])}",
        }
        for name, note, periods in (
            ("PR（件）", "", (prs.early, prs.previous, prs.recent)),
            ("マージした行", f"{skipped}を除く" if skipped else "", line_periods),
            ("使う量", f"最初は{period_text(first, year)}" if first else "",
             (use.first_use, use.previous, use.recent)),
        )
    ]


def _pr_detail_rows(prs: GroupPrs, quick_minutes: int) -> list[dict]:
    """リポジトリ、マージ時間、PR の大きさの3行を組み立てる。"""
    details = (prs.early_details, prs.previous_details, prs.recent_details)
    growth = prs.repositories
    share = growth.new_share
    return [
        {
            "name": "同じ所での伸び", "main": number(growth.existing_growth, 1, " 倍"),
            "side": f"増えた分の {percent(share)}は新しいリポジトリ" if share is not None else "",
        },
        {
            "name": "マージまで",
            "main": durations([d.hours_median for d in details], 1),
            "side": f"遅い1割の境目 {durations([d.hours_p90 for d in details], 0)}",
        },
        {
            "name": f"{number(quick_minutes)}分以内にマージ",
            "main": percentages([d.quick_rate for d in details]),
            "side": f"1件の大きさ {numbers([d.additions_median for d in details], unit='行')}",
        },
    ]


def _usage_detail_row(use: GroupRequests, year: str) -> dict:
    """最も使う1人の割合と回数あたりの行を、分母の月の注記とともに示す。"""
    periods = (use.first_use, use.previous, use.recent)
    details = (use.first_use_details, use.previous_details, use.recent_details)
    per_request = [detail.lines_per_request for detail in details]
    skipped = _excluded(
        {m for p in periods for m in p.months},
        {m for d in per_request for m in d.months}, year,
    )
    return {
        "name": "最も使う1人",
        "note": f"行は{skipped}を除く" if skipped else "",
        "main": percentages([d.top_share for d in details[1:]]),
        "side": f"回数1回あたり {numbers([d.value for d in per_request], 2, '行')}",
    }


def _order(group: Group) -> tuple:
    """区分内の順を決め、混在する場合に限り比較人数を先に見る。"""
    prs, lines = group.prs, group.lines
    size = -group.compared if prs.change.judgment is Judgment.MIXED else 0
    step = prs.trend.step_month
    return (
        size, not prs.change.certain, prs.slower.value is True,
        lines.change is None or not lines.change.certain, step is None, step or "", group.ref,
    )


def _title(group: Group) -> str:
    """一覧と主表で同じ集まりの名前を使う。"""
    return group.name or _SCOPES[GroupScope.ORGANIZATION]


def _row(
    group: Group, org: Organization, axis: _Axis, spacing: float, quick_minutes: int, year: str,
) -> dict:
    """主表の1行に図、7行の数値、人数と確かさを配置する。"""
    change = group.prs.change
    periods = (org.periods.early, org.periods.previous, org.periods.recent)
    labels = [period_text(period.months, year) for period in periods]
    return {
        "name": _title(group), "org": group.organization, "scope": _SCOPES[group.scope],
        "people": f"{group.people}人中{group.compared}人を比べる",
        "periods": labels,
        "chart": _chart(group, org, axis, spacing, labels),
        "numbers": [
            *_volumes(group, org, year), *_pr_detail_rows(group.prs, quick_minutes),
            _usage_detail_row(group.primary_requests, year),
        ],
        "marks": {"up": change.increased, "flat": change.small, "down": change.decreased},
        "counts": [_people("PR", change, year), _people("行", group.lines.change, year)],
    }


def _sections(data: CrossOrgData, axis: _Axis, spacing: float) -> list[dict]:
    """主表の行を判定の3区分に分け、区分ごとに並べる。"""
    by_judgment: dict[Judgment, list[Group]] = defaultdict(list)
    for group in data.groups:
        if group.reason is None:
            by_judgment[group.prs.change.judgment].append(group)
    organizations = {org.name: org for org in data.organizations}
    return [
        {
            "title": title, "note": note,
            "rows": [
                _row(group, organizations[group.organization], axis, spacing,
                     data.rules.quick_minutes, data.month[:4])
                for group in sorted(by_judgment[judgment], key=_order)
            ],
        }
        for judgment, title, note in _SECTIONS
    ]


def _absent_groups(groups: Sequence[Group], min_people: int) -> dict[str, list[str]]:
    """一覧に載る集まりを ref 順で見て、最初に出た理由の順にまとめる。"""
    names = Counter(group.name for group in groups)
    reasons: dict[str, list[str]] = {}
    for group in sorted(groups, key=lambda group: group.ref):
        if group.reason is None:
            continue
        notes = [_SCOPES[group.scope]] if names[group.name] > 1 else []
        if group.reason is Reason.TOO_FEW_PEOPLE:
            notes.append(f"今は{group.compared}人")
        reason = group_reason_text(group.reason, min_people, group.missing)
        note = f"（{'・'.join(notes)}）" if notes else ""
        reasons.setdefault(reason, []).append(_title(group) + note)
    return reasons


def _absent(data: CrossOrgData) -> list[str]:
    """主表に載せていない集まりを組織と理由ごとに1行にする。

    名前には「・」が入ることがあるので、集まりの間は読点で区切る。
    """
    by_org: dict[str, list[Group]] = defaultdict(list)
    for group in data.groups:
        by_org[group.organization].append(group)
    rows = []
    for org in data.organizations:
        groups = by_org[org.name]
        if not groups:
            rows.append(f"{org.name}: {data.rules.min_people}人以上の集まりがない")
        rows.extend(
            f"{org.name}: {reason} — {'、'.join(titles)}"
            for reason, titles in _absent_groups(groups, data.rules.min_people).items()
        )
    return rows


def _rules(rules: Rules) -> dict:
    """前書き、凡例、読み方に使う設定値を表示用にそろえる。"""
    return {
        "roles": "・".join(rules.roles),
        "products": "・".join(rules.primary_products),
        "min_people": number(rules.min_people),
        "min_early_prs": number(rules.min_early_prs),
        "rate": f"{setting(rules.change_rate, 100)}%",
        "checks": [f"{setting(rate, 100)}%" for rate in rules.check_rates],
        "prs": number(rules.min_pr_change),
        "lines": number(rules.min_line_change),
        "step": setting(rules.step_ratio),
        "large": number(rules.large_commit_lines),
        "quick": number(rules.quick_minutes),
        "slow": setting(rules.slow_ratio),
        "slow_without_one": setting(rules.slow_without_one_ratio),
        "slow_prs": number(rules.slow_min_prs),
    }


def _notes(data: CrossOrgData) -> list[str]:
    """集計の注意の後ろに、該当する場合は暫定の営業日の注意を置く。"""
    notes = [cross_org_issue_text(issue) for issue in data.issues]
    if data.calendar.provisional_years:
        notes.append(provisional_calendar_text(data.calendar))
    return notes


def _view(data: CrossOrgData) -> dict:
    """画面の材料をテンプレートの節ごとにまとめる。"""
    axis, spacing = _axis([month.month for month in data.calendar.months])
    sections = _sections(data, axis, spacing)
    return {
        "month": data.month, "notes": _notes(data), "sections": sections,
        "has_teams": any(section["rows"] for section in sections),
        "absent": _absent(data), "chart": _chart_frame(axis), "rules": _rules(data.rules),
    }


_CSS = strip_css_comments(_asset("cross-org.css"))
_TEMPLATE = _HTML_ENV.from_string(_join_lines(_asset("cross-org.html.j2")))


def _render(data: CrossOrgData) -> str:
    """画面全体を描画し、入力由来の改行も LF にそろえる。"""
    return normalize_cell_newlines(_TEMPLATE.render(css=_CSS, v=_view(data))) + "\n"


def write_cross_org_html(data: CrossOrgData, path: Path) -> None:
    """同じ集計結果から同じ UTF-8・LF の画面を書く。

    描画を先に済ませ、組み立てで失敗しても前のファイルを残す。
    """
    page = _render(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, page)
