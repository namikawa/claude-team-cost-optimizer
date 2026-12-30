"""対象月の集まりと比べる人を決め、同じ人たちの PR・行・主製品の回数を集計する。"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median

from .. import (
    adoption,
    analyze,
    calendar_months,
    github_collect,
    github_metrics,
    ingest,
    month_materials,
)
from .change import Direction, judge_change, person_directions
from .pr_details import MergedPr, repository_growth, slower_tail, summarize_prs
from .trend import measure_trend
from .values import (
    _MATERIAL_ORDER,
    Group,
    GroupLines,
    GroupPrs,
    GroupRequests,
    IncreasedPeople,
    LinesPerRequest,
    Material,
    MissingMaterial,
    MonthValue,
    Organization,
    Period,
    Periods,
    PeriodValue,
    PrDetails,
    Reason,
    RequestDetails,
    Rules,
    Trend,
)

_MonthlyValues = dict[str, int] | Reason
_PersonValues = tuple[dict[str, int | float], ...]


@dataclass(frozen=True)
class GithubGroupMonth:
    """対象月の在席者に帰属する email 別の PR 件数と行、またはそれぞれの欠けの理由。

    details は PR を数えられる月だけに持つ。lookback は行を数えた月の重複除外に
    不足した月の昇順、truncated は保存分だけを数えた PR があったかを示す。
    """

    prs: _MonthlyValues
    lines: _MonthlyValues
    details: tuple[MergedPr, ...] = ()
    lookback: tuple[str, ...] = ()
    truncated: bool = False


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


def load_github_months(
    org_input: Path, result: analyze.OrgAnalysisResult, cfg: dict, github_org: str,
    members: github_collect.GithubMembers, months: Iterable[str],
) -> dict[str, GithubGroupMonth]:
    """対象月の在席者と対応表で、月ごとの PR と行、または欠けの理由を返す。

    完了したキャッシュと一覧がそろえば0件も値に含める。同じキャッシュは、前の月の
    重複除外でも使い回す。対応表やキャッシュの入力エラーは呼び出し側へ伝える。
    """
    caches = month_materials.PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, github_org)
    subjects = month_materials.github_subjects(result)
    values: dict[str, GithubGroupMonth] = {}
    for month in months:
        loaded = month_materials.load_github_month(
            org_input, month, cfg, caches, subjects, members=members,
        )
        github = month_materials.github_month(org_input, month, cfg, loaded, subjects)
        reason = None
        if github.state is adoption.GithubData.NO_CACHE:
            reason = Reason.NO_CACHE
        elif github.state is adoption.GithubData.NO_REPOSITORY_LIST:
            reason = Reason.NO_REPOSITORY_LIST
        elif github.cache_complete is False:
            reason = Reason.INCOMPLETE_CACHE
        if reason is not None:
            values[month] = GithubGroupMonth(reason, reason)
            continue

        # 一覧のあるキャッシュでは PR の集計が必ずある
        prs = {user.email: user.merged_pr_count for user in github.metrics.users}
        details = tuple(
            MergedPr(email, pr.repository.lower(), github_metrics.lead_time_hours(pr), pr.additions)
            for email, pr in github_metrics.attributed_prs(
                loaded.cache, members, loaded.cache.repositories, subjects,
            )
        )
        commits = github.commits
        if commits is None:
            values[month] = GithubGroupMonth(prs, Reason(github.state.value), details)
        else:
            lines = {user.email: user.totals.lines_added_capped for user in commits.users}
            values[month] = GithubGroupMonth(
                prs, lines, details, tuple(sorted(month for month, _ in loaded.lookback)),
                commits.truncated_prs > 0,
            )
    return values


def _period_value(
    period: Period, people: _PersonValues, *, allow_partial: bool = False,
) -> PeriodValue:
    if not period.months:
        return PeriodValue((), None, None, None, period.reason)
    months = tuple(month for month in period.months if month in people[0])
    if not months or (not allow_partial and months != period.months):
        return PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
    sums = [sum(person[month] for month in months) for person in people]
    averages = [total / len(months) for total in sums]
    return PeriodValue(months, sum(sums), median(averages), mean(averages))


def _people_values(
    compared: tuple[str, ...], values: Mapping[str, Mapping[str, int | float] | Reason],
) -> _PersonValues:
    known = {month: counts for month, counts in values.items() if isinstance(counts, dict)}
    return tuple({month: counts[email] for month, counts in known.items()} for email in compared)


def _monthly_series(
    values: Mapping[str, Mapping[str, int | float] | Reason], people: _PersonValues,
    base_months: tuple[str, ...], after: str, target: str, rules: Rules,
    *, no_base: Reason | None = None,
) -> tuple[tuple[MonthValue, ...], Trend]:
    series = {
        month: value if isinstance(value, Reason) else tuple(person[month] for person in people)
        for month, value in sorted(values.items())
    }
    if no_base is not None:
        trend, ratios = Trend((), None, None, no_base), {}
    else:
        trend, ratios = measure_trend(
            series, base_months, after, target, rules.holidays, rules.step_ratio,
        )
    months = []
    for month, value in series.items():
        if isinstance(value, Reason):
            months.append(MonthValue(month, None, None, None, reason=value))
        else:
            months.append(MonthValue(
                month, sum(value), median(value), mean(value), ratios.get(month),
            ))
    return tuple(months), trend


def compare_prs(
    compared: tuple[str, ...], periods: Periods, github: Mapping[str, GithubGroupMonth],
    rules: Rules,
) -> tuple[GroupPrs, tuple[Direction, ...]]:
    """固定した人の PR を月別・期間別に集計し、早い時期と直近の増減を判定する。

    compared は下限を満たす人の照合用 email、github は数える全月の PR と行の材料。
    早い時期と直近の全月に件数がそろう場合だけ呼ぶ。途中の欠月は月別値にも残す。
    行と使う量の人数を集計するため、元の PR の向きも compared の順で返す。
    """
    values = {month: value.prs for month, value in github.items()}
    people = _people_values(compared, values)
    early = _period_value(periods.early, people)
    previous = _period_value(periods.previous, people)
    recent = _period_value(periods.recent, people)
    change = judge_change(
        people, early.months, recent.months, rate=rules.change_rate,
        check_rates=rules.check_rates, minimum=rules.min_pr_change,
    )
    directions = person_directions(
        people, early.months, recent.months, rate=rules.change_rate, minimum=rules.min_pr_change,
    )
    subjects = set(compared)

    def period_prs(period: PeriodValue) -> tuple[MergedPr, ...]:
        return tuple(
            pr for month in period.months for pr in github[month].details if pr.email in subjects
        )

    early_prs = period_prs(early)
    recent_prs = period_prs(recent)
    existing = {pr.repository for pr in early_prs}
    early_details = summarize_prs(early_prs, existing, rules.quick_minutes)
    previous_details = (
        summarize_prs(period_prs(previous), existing, rules.quick_minutes)
        if previous.reason is None
        else PrDetails(None, None, None, None, None, None, None, previous.reason)
    )
    recent_details = summarize_prs(recent_prs, existing, rules.quick_minutes)
    months, trend = _monthly_series(
        values, people, early.months, periods.early.months[-1], recent.months[-1], rules,
    )
    return GroupPrs(
        early, previous, recent, change, months,
        early_details, previous_details, recent_details,
        repository_growth(early_details, len(early.months), recent_details, len(recent.months)),
        slower_tail(early_prs, recent_prs, rules),
        trend,
    ), directions


def compare_lines(
    compared: tuple[str, ...], periods: Periods, github: Mapping[str, GithubGroupMonth],
    rules: Rules,
) -> GroupLines:
    """同じ人のマージした行を、各期間で値がある月だけで比べる。

    compared と github は PR の比較と同じ人・月の材料。早い時期と直近のどちらかに
    使える月が無ければ判定を出さず、月別値には欠けの理由を残す。
    """
    values = {month: value.lines for month, value in github.items()}
    people = _people_values(compared, values)
    early = _period_value(periods.early, people, allow_partial=True)
    previous = _period_value(periods.previous, people, allow_partial=True)
    recent = _period_value(periods.recent, people, allow_partial=True)
    change = None
    if early.months and recent.months:
        change = judge_change(
            people, early.months, recent.months, rate=rules.change_rate,
            check_rates=rules.check_rates, minimum=rules.min_line_change,
        )
    months, trend = _monthly_series(
        values, people, early.months, periods.early.months[-1], periods.recent.months[-1], rules,
    )
    return GroupLines(early, previous, recent, change, months, trend)


def _increased_in_both(
    compared: tuple[str, ...], pr_directions: tuple[Direction, ...], lines: GroupLines,
    github: Mapping[str, GithubGroupMonth], rules: Rules,
) -> int:
    line_people = _people_values(compared, {
        month: github[month].lines for month in (*lines.early.months, *lines.recent.months)
    })
    line_directions = person_directions(
        line_people, lines.early.months, lines.recent.months,
        rate=rules.change_rate, minimum=rules.min_line_change,
    )
    return sum(
        pr is Direction.INCREASED and line is Direction.INCREASED
        for pr, line in zip(pr_directions, line_directions, strict=True)
    )


def _request_values(
    org: Organization, analyzed: Mapping[str, month_materials.AnalyzedMonth],
    compared: tuple[str, ...],
) -> dict[str, dict[str, float] | Reason]:
    recent = org.periods.recent.months
    first = min(org.usage_start or recent[0], recent[0])
    summaries = {summary.month: summary for summary in org.months}
    values = {}
    for month in calendar_months.month_range(first, recent[-1]):
        summary = summaries[month]
        if summary.seats is None:
            values[month] = summary.reason
            continue
        counts = adoption.primary_requests(analyzed[month].result, compared)
        known = {email: count for email, count in counts.items() if count is not None}
        values[month] = known if len(known) == len(counts) else Reason.UNKNOWN_REQUESTS
    return values


def _request_details(
    period: PeriodValue, people: _PersonValues, line_totals: Mapping[str, int],
) -> RequestDetails:
    if period.reason is not None:
        return RequestDetails(
            None, None, LinesPerRequest((), None, None, period.reason), period.reason,
        )
    top = max(sum(person[month] for month in period.months) for person in people)
    share = top / period.total if period.total else None
    months = tuple(month for month in period.months if month in line_totals)
    if months:
        lines = sum(line_totals[month] for month in months)
        requests = sum(person[month] for person in people for month in months)
        reason = None if requests else Reason.NO_REQUESTS
        per_request = LinesPerRequest(months, lines, requests, reason)
    else:
        per_request = LinesPerRequest((), None, None, Reason.MISSING_MATERIAL)
    return RequestDetails(top, share, per_request, None if period.total else Reason.NO_REQUESTS)


def _increased_requests(
    people: _PersonValues, previous: PeriodValue, recent: PeriodValue,
    pr_directions: tuple[Direction, ...], rules: Rules,
) -> IncreasedPeople | None:
    if not previous.months or not recent.months:
        return None
    directions = person_directions(
        people, previous.months, recent.months,
        rate=rules.change_rate, minimum=rules.min_request_change,
    )
    counts = Counter(
        pr for pr, request in zip(pr_directions, directions, strict=True)
        if request is Direction.INCREASED
    )
    return IncreasedPeople(
        counts[Direction.INCREASED], counts[Direction.SMALL], counts[Direction.DECREASED],
    )


def _compare_requests(
    org: Organization, analyzed: Mapping[str, month_materials.AnalyzedMonth],
    compared: tuple[str, ...], lines: GroupLines, pr_directions: tuple[Direction, ...],
    rules: Rules,
) -> GroupRequests:
    values = _request_values(org, analyzed, compared)
    people = _people_values(compared, values)
    periods = org.periods
    first_use = _period_value(periods.first_use, people)
    previous = _period_value(periods.previous, people)
    recent = _period_value(periods.recent, people)
    line_totals = {month.month: month.total for month in lines.months if month.total is not None}
    used_every_month = (
        sum(all(person[month] > 0 for month in recent.months) for person in people)
        if recent.months else None
    )
    target = periods.recent.months[-1]
    start = org.usage_start
    base_months = ()
    no_base = None
    if start is None:
        no_base = Reason.NO_USAGE_START
    elif (last := calendar_months.add_months(start, 2)) > target:
        no_base = Reason.TOO_FEW_MONTHS
    else:
        base_months = calendar_months.month_range(start, last)
    months, trend = _monthly_series(
        values, people, base_months, start or target, target, rules, no_base=no_base,
    )
    return GroupRequests(
        first_use, previous, recent,
        _request_details(first_use, people, line_totals),
        _request_details(previous, people, line_totals),
        _request_details(recent, people, line_totals),
        months, trend, used_every_month,
        _increased_requests(people, previous, recent, pr_directions, rules),
    )


def comparison_period_reason(periods: Periods) -> Reason | None:
    """早い時期の指定と直近との重なりを調べ、比較できないときに理由を返す。"""
    if not periods.early.months:
        return Reason.EARLY_NOT_SET
    if periods.early.months[-1] >= periods.recent.months[0]:
        return Reason.EARLY_OVERLAPS_RECENT
    return None


def _missing_materials(
    org: Organization, github: Mapping[str, GithubGroupMonth],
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
        if isinstance(github[month].prs, Reason)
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
    members: github_collect.GithubMembers | None, github: Mapping[str, GithubGroupMonth],
) -> tuple[Group, ...]:
    """対象月の在席者で集まりを作り、比較値か最初に当てはまった理由を返す。

    members は GitHub 設定のある組織だけが持つ。github はさらに期間が比較できる組織
    だけが持ち、支出と独立に数える。直近の在席は各月の分析が成り立った場合に使う。
    """
    rows = target.inputs.rows
    grouped = group_members(rows, rules.min_people)
    github_ids = {row.email: adoption.github_id_state(members, row.email) for row in rows}
    periods = org.periods
    period_reason = comparison_period_reason(periods)
    comparable = members is not None and period_reason is None
    missing = _missing_materials(org, github) if comparable else ()
    available_counts = {}
    recent_seats = ()
    if comparable and not missing:
        available_counts = {
            month: value.prs for month, value in github.items() if isinstance(value.prs, dict)
        }
        recent_seats = tuple(
            {row.email for row in analyzed[month].inputs.rows} for month in periods.recent.months
        )
    result = []
    for (scope, name), people in grouped.items():
        reason = _group_reason(people, github_ids, members is not None, period_reason, missing)
        compared = None
        prs = lines = both = requests = None
        if reason is None:
            compared_people = select_compared_people(
                people, github_ids, available_counts, periods.early.months, recent_seats, rules,
            )
            compared = len(compared_people)
            if compared < rules.min_people:
                reason = Reason.TOO_FEW_PEOPLE
            else:
                prs, pr_directions = compare_prs(compared_people, periods, github, rules)
                lines = compare_lines(compared_people, periods, github, rules)
                if lines.change is not None:
                    both = _increased_in_both(compared_people, pr_directions, lines, github, rules)
                requests = _compare_requests(
                    org, analyzed, compared_people, lines, pr_directions, rules,
                )
        result.append(Group(
            org.name, scope, name, len(people), compared, reason,
            missing if reason is Reason.MISSING_MATERIAL else (), prs, lines, both, requests,
        ))
    return tuple(result)
