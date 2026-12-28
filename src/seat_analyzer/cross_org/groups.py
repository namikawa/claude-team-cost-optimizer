"""対象月の集まりと比べる人を決め、同じ人たちの PR を集計する。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from statistics import mean, median

from .. import adoption, analyze, github_collect, ingest, month_materials
from .change import judge_change
from .values import (
    _MATERIAL_ORDER,
    Group,
    GroupPrs,
    Material,
    MissingMaterial,
    MonthValue,
    Organization,
    Period,
    Periods,
    PeriodValue,
    Reason,
    Rules,
)

_PrMonth = dict[str, int] | Reason


def group_members(
    rows: tuple[adoption.PersonMonth, ...], min_people: int,
) -> dict[tuple[adoption.GroupScope, str], tuple[adoption.PersonMonth, ...]]:
    """対象月の在席者をチーム・部署・組織全体の集まりに入れる。

    兼務は所属ごとに1回ずつ入れる。部署は所属者全員がチーム未記入の場合だけ作り、
    人数の下限は所属の有無を判定した後で適用する。
    """
    teams = defaultdict(list)
    departments = defaultdict(list)
    departments_with_teams = set()
    for row in rows:
        row_teams = dict.fromkeys(ingest.parse_affiliations(row.team))
        for team in row_teams:
            teams[team].append(row)
        for department in dict.fromkeys(ingest.parse_affiliations(row.department)):
            departments[department].append(row)
            if row_teams:
                departments_with_teams.add(department)

    if not teams and not departments:
        return {(adoption.GroupScope.ORGANIZATION, ""): rows} if len(rows) >= min_people else {}
    groups = {
        (adoption.GroupScope.DEPARTMENT, name): tuple(members)
        for name, members in departments.items()
        if name not in departments_with_teams and len(members) >= min_people
    }
    groups.update({
        (adoption.GroupScope.TEAM, name): tuple(members)
        for name, members in teams.items() if len(members) >= min_people
    })
    return groups


def select_compared_people(
    people: Iterable[adoption.PersonMonth], github_ids: Mapping[str, adoption.GithubId | None],
    counts: Mapping[str, dict[str, int]], early: tuple[str, ...], recent_seats: Iterable[set[str]],
    rules: Rules,
) -> tuple[str, ...]:
    """任意の人の範囲から、職種・login・直近の在席・早い時期の件数で対象者を選ぶ。

    counts は早い時期の最初の2か月の件数を含む。recent_seats は在席を確認できた
    直近全月の在席者。照合用の email は集計の間だけ使う。
    """
    early_counts = tuple(counts[month] for month in early[:2])
    continuously_seated = set.intersection(*recent_seats)
    return tuple(
        row.email for row in people
        if row.role.strip() in rules.roles
        and github_ids[row.email] is adoption.GithubId.LOGIN
        and row.email in continuously_seated
        and sum(monthly[row.email] for monthly in early_counts) >= rules.min_early_prs
    )


def load_pr_months(
    org_input: Path, result: analyze.OrgAnalysisResult, cfg: dict, github_org: str,
    members: github_collect.GithubMembers, months: Iterable[str],
) -> dict[str, _PrMonth]:
    """月ごとに、対象月の在席者・対応表による email 別の PR 件数か、欠けの理由を返す。

    完了したキャッシュと一覧がそろえば0件も値に含める。同じキャッシュは、前の月の
    重複除外でも使い回す。対応表やキャッシュの入力エラーは呼び出し側へ伝える。
    """
    caches = month_materials.PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, github_org)
    subjects = month_materials.github_subjects(result)
    values: dict[str, _PrMonth] = {}
    for month in months:
        loaded = month_materials.load_github_month(
            org_input, month, cfg, caches, subjects, members=members,
        )
        github = month_materials.github_month(org_input, month, cfg, loaded, subjects)
        if github.state is adoption.GithubData.NO_CACHE:
            values[month] = Reason.NO_CACHE
        elif github.state is adoption.GithubData.NO_REPOSITORY_LIST:
            values[month] = Reason.NO_REPOSITORY_LIST
        elif github.cache_complete is False:
            values[month] = Reason.INCOMPLETE_CACHE
        else:
            # 一覧のあるキャッシュでは PR の集計が必ずある
            values[month] = {user.email: user.merged_pr_count for user in github.metrics.users}
    return values


def _period_value(period: Period, counts: Mapping[str, tuple[int, ...]]) -> PeriodValue:
    if not period.months:
        return PeriodValue((), None, None, None, period.reason)
    if any(month not in counts for month in period.months):
        return PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
    sums = tuple(map(sum, zip(*(counts[month] for month in period.months), strict=True)))
    averages = [total / len(period.months) for total in sums]
    return PeriodValue(period.months, sum(sums), median(averages), mean(averages))


def compare_prs(
    compared: tuple[str, ...], periods: Periods, prs: Mapping[str, _PrMonth], rules: Rules,
) -> GroupPrs:
    """固定した人の PR を月別・期間別に集計し、早い時期と直近の増減を判定する。

    compared は下限を満たす人の照合用 email、prs は数える全月の値か理由。
    早い時期と直近の全月に件数がそろう場合だけ呼ぶ。途中の欠月は月別値にも残す。
    """
    counts = {}
    months = []
    for month, value in sorted(prs.items()):
        if isinstance(value, Reason):
            months.append(MonthValue(month, None, None, value))
            continue
        monthly = tuple(value[email] for email in compared)
        counts[month] = monthly
        months.append(MonthValue(month, sum(monthly), median(monthly)))

    judged_months = (*periods.early.months, *periods.recent.months)
    people = tuple(
        dict(zip(judged_months, values, strict=True))
        for values in zip(*(counts[month] for month in judged_months), strict=True)
    )
    change = judge_change(
        people, periods.early.months, periods.recent.months, rate=rules.change_rate,
        check_rates=rules.check_rates, minimum=rules.min_pr_change,
    )
    return GroupPrs(
        _period_value(periods.early, counts), _period_value(periods.previous, counts),
        _period_value(periods.recent, counts), change, tuple(months),
    )


def comparison_period_reason(periods: Periods) -> Reason | None:
    """早い時期の指定と直近との重なりを調べ、比較できないときに理由を返す。"""
    if not periods.early.months:
        return Reason.EARLY_NOT_SET
    if periods.early.months[-1] >= periods.recent.months[0]:
        return Reason.EARLY_OVERLAPS_RECENT
    return None


def _missing_materials(
    org: Organization, prs: Mapping[str, _PrMonth],
) -> tuple[MissingMaterial, ...]:
    periods = org.periods
    summaries = {summary.month: summary for summary in org.months}
    missing = []
    for month in periods.recent.months:
        summary = summaries.get(month)
        if summary is None or summary.seats is None:
            material = (
                Material.ANALYSIS
                if summary is not None and summary.reason is Reason.ANALYSIS_FAILED
                else Material.SPEND
            )
            missing.append(MissingMaterial(month, material))
    missing.extend(
        MissingMaterial(month, Material.GITHUB)
        for month in {*periods.early.months, *periods.recent.months}
        if isinstance(prs[month], Reason)
    )
    return tuple(sorted(missing, key=lambda item: (item.month, _MATERIAL_ORDER[item.material])))


def _group_reason(
    people: tuple[adoption.PersonMonth, ...], github_ids: Mapping[str, adoption.GithubId | None],
    configured: bool, period_reason: Reason | None,
    missing: tuple[MissingMaterial, ...],
) -> Reason | None:
    if not configured:
        return Reason.GITHUB_NOT_CONFIGURED
    if not any(
        row.role.strip()
        and github_ids[row.email] in (adoption.GithubId.LOGIN, adoption.GithubId.NONE)
        for row in people
    ):
        return Reason.NO_ROLE_OR_GITHUB_ID
    if period_reason is not None:
        return period_reason
    return Reason.MISSING_MATERIAL if missing else None


def build_groups(
    org: Organization, analyzed: Mapping[str, month_materials.AnalyzedMonth],
    target: month_materials.AnalyzedMonth, rules: Rules,
    members: github_collect.GithubMembers | None, prs: Mapping[str, _PrMonth],
) -> tuple[Group, ...]:
    """対象月の在席者で集まりを作り、比較値か最初に当てはまった理由を返す。

    members は GitHub 設定のある組織だけが持つ。prs はさらに期間が比較できる組織
    だけが持ち、支出と独立に数える。直近の在席は各月の分析が成り立った場合に使う。
    """
    rows = target.inputs.rows
    grouped = group_members(rows, rules.min_people)
    github_ids = {row.email: adoption.github_id_state(members, row.email) for row in rows}
    periods = org.periods
    period_reason = comparison_period_reason(periods)
    comparable = members is not None and period_reason is None
    missing = _missing_materials(org, prs) if comparable else ()
    available_counts = {}
    recent_seats = ()
    if comparable and not missing:
        available_counts = {month: value for month, value in prs.items() if isinstance(value, dict)}
        recent_seats = tuple(
            {row.email for row in analyzed[month].inputs.rows} for month in periods.recent.months
        )
    result = []
    for (scope, name), people in grouped.items():
        reason = _group_reason(people, github_ids, members is not None, period_reason, missing)
        compared = None
        values = None
        if reason is None:
            compared_people = select_compared_people(
                people, github_ids, available_counts, periods.early.months, recent_seats, rules,
            )
            compared = len(compared_people)
            if compared < rules.min_people:
                reason = Reason.TOO_FEW_PEOPLE
            else:
                values = compare_prs(compared_people, periods, prs, rules)
        result.append(Group(
            org.name, scope, name, len(people), compared, reason,
            missing if reason is Reason.MISSING_MATERIAL else (), values,
        ))
    return tuple(result)
