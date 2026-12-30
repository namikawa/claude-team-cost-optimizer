"""入力の CSV と保存済みのキャッシュから、組織ごとの月別の値・集まり・注意を組み立てる。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path

from .. import analyze, calendar_months, github_collect, ingest, month_materials
from ..data_quality import MonthCoverage, month_coverage
from . import groups
from .periods import compare_periods, usage_start
from .trend import build_calendar
from .values import (
    _ALL_VALUES,
    _COMPARISON_VALUES,
    _MATERIAL_ORDER,
    _REQUEST_VALUES,
    _SPEND_REASONS,
    AnalysisFailure,
    CrossOrgBuild,
    CrossOrgData,
    Group,
    Issue,
    Material,
    Organization,
    OrganizationMonth,
    Reason,
    Rules,
)


def _spend_issues(
    org: str, workspaces: tuple[tuple[str | None, Path], ...], month: str,
    affects: tuple[str, ...],
) -> list[Issue]:
    """開始済みの各スペースで、暦の1か月分の支出があるかを確かめる。"""
    issues = []
    for workspace, directory in workspaces:
        if not ingest.workspace_started(directory, month):
            continue
        period = ingest.spend_file_period(directory, month)
        if period is None:
            reason = Reason.NO_SPEND
        else:
            coverage = month_coverage(period, month)
            if coverage is MonthCoverage.FULL:
                continue
            reason = (
                Reason.PARTIAL_SPEND if coverage is MonthCoverage.PARTIAL
                else Reason.UNCONFIRMED_SPEND
            )
        issues.append(Issue(month, org, workspace, Material.SPEND, affects, reason))
    return issues


def _member_issues(result: analyze.OrgAnalysisResult) -> Iterable[Issue]:
    """採用した一覧のうち、集計月の末日から離れたものを知らせる。"""
    for name, workspace in result.workspaces.items():
        source = workspace.sources["members"]
        if ingest.members_match_month(source, result.month):
            continue
        period = ingest.file_period(source)
        if period is None:
            raise ValueError(f"{source}: 採用したメンバー一覧の年月を読み取れません")
        yield Issue(
            result.month, result.org, name if result.nested else None,
            Material.MEMBERS, _ALL_VALUES, Reason.DISTANT_MEMBERS,
            period.end.isoformat() if period.end is not None else period.month,
        )


def _later_members_info_issue(result: analyze.OrgAnalysisResult) -> Issue | None:
    """対象月の所属・職種・GitHub ID に、月末より後の記入を使った場合に知らせる。"""
    workspace = next(iter(result.workspaces.values()))
    source = workspace.sources.get("members_info")
    if source is None:
        return None
    period = ingest.file_period(source)
    if period is not None and period.end is not None and period.month > result.month:
        return Issue(
            result.month, result.org, None, Material.MEMBERS_INFO, ("groups",),
            Reason.LATER_MEMBERS_INFO, period.end.isoformat(),
        )
    return None


def _line_issues(
    org: str, target_month: str, github: Mapping[str, groups.GithubGroupMonth],
) -> Iterable[Issue]:
    """行だけの欠けと集計の制約を知らせ、取得上限に達した月は1件にまとめる。"""
    truncated = []
    for month, value in sorted(github.items()):
        if value.lines is Reason.NO_COMMITS or value.lines is Reason.NO_PREVIOUS_MONTH:
            yield Issue(month, org, None, Material.GITHUB, ("lines",), value.lines)
        if value.lookback:
            yield Issue(
                month, org, None, Material.GITHUB, ("lines",), Reason.INCOMPLETE_LOOKBACK,
                source_months=value.lookback,
            )
        if value.truncated:
            truncated.append(month)
    if truncated:
        yield Issue(
            target_month, org, None, Material.GITHUB, ("lines",), Reason.TRUNCATED_COMMITS,
            source_months=tuple(truncated),
        )


def _build_organization(
    org: str, org_input: Path, month: str, cfg: dict,
    issues: list[Issue], failures: list[AnalysisFailure],
    rules: Rules, github_org: str | None,
) -> tuple[Organization, tuple[Group, ...]] | None:
    """対象月がそろった組織の月別の行と、対象月の集まりを作る。"""
    org_months = ingest.discover_org_months(org_input)
    if month not in org_months:
        issues.append(Issue(
            month, org, None, Material.SPEND, ("organization",), Reason.NO_SPEND,
        ))
        return None

    workspaces = (
        ((None, org_input),)
        if ingest.workspace_layout(org_input) == ingest.WORKSPACE_LAYOUT_SINGLE
        else tuple((name, org_input / name) for name in ingest.discover_workspaces(org_input))
    )
    target_issues = _spend_issues(org, workspaces, month, ("organization",))
    for issue in target_issues:
        if issue.reason is Reason.NO_SPEND:
            raise FileNotFoundError(
                f"workspace {issue.workspace} に {month} の支出レポートがありません。"
                "横断分析では支出レポートの無い workspace を0回として続けられません"
            )
    if target_issues:
        issues.extend(target_issues)
        return None

    result = analyze.analyze_org(org_input, month, cfg, org)
    materials = month_materials.analyze_months(org_input, result, cfg)
    analyzed = {item.result.month: item for item in materials.months}
    skipped = dict(materials.skipped)
    summaries = []
    unavailable = []
    record_start = None
    for current in calendar_months.month_range(org_months[0], month):
        spend_issues = (
            _spend_issues(org, workspaces, current, _ALL_VALUES) if current != month else []
        )
        if spend_issues:
            unavailable.extend(spend_issues)
            reason = next(
                reason for reason in _SPEND_REASONS
                if any(issue.reason is reason for issue in spend_issues)
            )
            summaries.append(OrganizationMonth(current, None, None, reason))
            continue
        if current in skipped:
            reason = Reason.ANALYSIS_FAILED
            unavailable.append(Issue(current, org, None, Material.ANALYSIS, _ALL_VALUES, reason))
            failures.append(AnalysisFailure(org, current, skipped[current]))
            summaries.append(OrganizationMonth(current, None, None, reason))
            continue

        analyzed_month = analyzed[current]
        counts = [row.total_requests for row in analyzed_month.inputs.rows]
        known = [count for count in counts if count is not None]
        if record_start is None and any(count > 0 for count in known):
            record_start = current
        if len(known) == len(counts):
            summaries.append(OrganizationMonth(current, len(counts), sum(known, 0.0)))
        else:
            reason = Reason.UNKNOWN_REQUESTS
            issues.append(Issue(current, org, None, Material.SPEND, _REQUEST_VALUES, reason))
            summaries.append(OrganizationMonth(current, len(counts), None, reason))
        issues.extend(_member_issues(analyzed_month.result))

    comparison = cfg.get("organizations", {}).get(org, {}).get("cross_org", {})
    early = comparison.get("early")
    rollout = comparison.get("rollout") or None
    start = usage_start(record_start, rollout)
    periods = compare_periods(month, early=tuple(early) if early else None, usage_start=start)
    organization = Organization(org, rollout, record_start, start, periods, tuple(summaries))
    later = _later_members_info_issue(result)
    if later is not None:
        issues.append(later)

    members = None
    github = {}
    if github_org is not None:
        members = github_collect.load_github_members(org_input, cfg, month)
        if groups.comparison_period_reason(periods) is None:
            first = min(
                periods.early.months[:1] + periods.first_use.months[:1]
                + periods.previous.months[:1]
            )
            months = calendar_months.month_range(first, month)
            github = groups.load_github_months(org_input, result, cfg, github_org, members, months)
            compared_months = set(periods.early.months) | set(periods.recent.months)
            issues.extend(
                Issue(
                    current, org, None, Material.GITHUB,
                    _COMPARISON_VALUES if current in compared_months else ("prs", "lines"),
                    value.prs,
                )
                for current, value in github.items() if isinstance(value.prs, Reason)
            )
            unavailable = [
                replace(issue, affects=(*issue.affects, *_COMPARISON_VALUES))
                if issue.month in periods.recent.months else issue for issue in unavailable
            ]
    org_groups = groups.build_groups(
        organization, analyzed, materials.months[-1], rules, members, github,
    )
    request_series = [
        group.primary_requests.months for group in org_groups if group.primary_requests is not None
    ]
    request_months = {value.month for series in request_series for value in series}
    issues.extend(
        replace(issue, affects=(*issue.affects, "primary_requests"))
        if issue.month in request_months and "primary_requests" not in issue.affects else issue
        for issue in unavailable
    )
    unknown_months = {
        value.month for series in request_series for value in series
        if value.reason is Reason.UNKNOWN_REQUESTS
    }
    issues.extend(
        Issue(current, org, None, Material.SPEND, ("primary_requests",), Reason.UNKNOWN_REQUESTS)
        for current in sorted(unknown_months)
    )
    if request_series:
        issues.extend(_line_issues(org, month, github))
    return organization, org_groups


def build(orgs: Iterable[tuple[str, Path]], month: str, cfg: dict) -> CrossOrgBuild:
    """全組織の席と利用、集まりの PR・行・主製品の回数と伸びを集計する。

    営業日の表は比べられる組織の補正に使う範囲を持つ。注意と失敗理由を別々に返し、
    対象月の分析が止まる入力の欠けや不整合は、組織名を添えて呼び出し側へ伝える。
    """
    rules = Rules.from_config(cfg)
    github_orgs = github_collect.gated_orgs(cfg)
    organizations = []
    group_values: list[Group] = []
    issues: list[Issue] = []
    failures: list[AnalysisFailure] = []
    for org, org_input in sorted(orgs, key=lambda item: item[0]):
        try:
            built = _build_organization(
                org, org_input, month, cfg, issues, failures, rules, github_orgs.get(org),
            )
        except (FileNotFoundError, ValueError) as exc:
            raise ValueError(f"{org}: {exc}") from exc
        if built is not None:
            organization, org_groups = built
            organizations.append(organization)
            group_values.extend(org_groups)
    issues.sort(key=lambda issue: (
        issue.month, issue.organization, _MATERIAL_ORDER[issue.material],
        issue.workspace is not None, issue.workspace or "", issue.reason.value,
    ))
    group_values.sort(key=lambda group: group.ref)
    comparable = {group.organization for group in group_values if group.reason is None}
    starts = [
        min(org.periods.early.months[0], org.usage_start or month)
        for org in organizations if org.name in comparable
    ]
    months = calendar_months.month_range(min(starts), month) if starts else ()
    calendar = build_calendar(months, rules.holidays)
    data = CrossOrgData(
        month, rules, calendar, tuple(organizations), tuple(group_values), tuple(issues),
    )
    return CrossOrgBuild(data, tuple(failures))
