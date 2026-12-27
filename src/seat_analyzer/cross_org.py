"""全組織の対象月までの月別集計と、期間・注意を作る（設計書 §28.3〜28.5・§28.11）。

読むのは入力の CSV と月ごとの材料集めが使う保存済みのキャッシュで、外部には問い合わせない。
ファイルも標準出力も書かず、注意の文も作らない。入力の誤りで止める例外の文はここで作る。
集計結果に人の名前・メール・入力のパスを入れない。分析できなかった月の理由は端末で
知らせるため、集計結果とは別に返す。
"""

from __future__ import annotations

import enum
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import analyze, calendar_months, ingest, month_materials
from .data_quality import MonthCoverage, month_coverage


@enum.unique
class Reason(enum.StrEnum):
    """値が無い理由と、集計に伴う注意の理由。"""

    # 支出レポートが無い
    NO_SPEND = "no_spend"
    # 支出レポートの期間が、暦の1か月に足りない
    PARTIAL_SPEND = "partial_spend"
    # 単日の日付の名前で、1か月分あるかを確かめられない
    UNCONFIRMED_SPEND = "unconfirmed_spend"
    # その月を対象にした分析が成り立たない（過去の月だけ）
    ANALYSIS_FAILED = "analysis_failed"
    # 回数の決まらない在席者がいる
    UNKNOWN_REQUESTS = "unknown_requests"
    # 在席者が0人（1席あたりの分母が無い）
    NO_SEATS = "no_seats"
    # 月末から離れたメンバー一覧で席を数えた（値はある）
    DISTANT_MEMBERS = "distant_members"
    # 早い時期の指定が無い
    EARLY_NOT_SET = "early_not_set"
    # 記録の初月が無く、使う量の起点が決まらない
    NO_USAGE_START = "no_usage_start"
    # 前の暦の3か月が、すべて使う量の起点より前
    BEFORE_USAGE_START = "before_usage_start"
    # 使う量の起点が、前の期間の先頭より早くない
    NOT_BEFORE_PREVIOUS = "not_before_previous"


@enum.unique
class Material(enum.StrEnum):
    """注意の対象となる材料。宣言順を注意の整列に使う。"""

    # 支出レポート
    SPEND = "spend"
    # メンバー一覧
    MEMBERS = "members"
    # その月の分析（どの入力が原因かは、端末に出す例外の文で分かる）
    ANALYSIS = "analysis"


@dataclass(frozen=True)
class Period:
    """比較に使う暦月の昇順の列。空のときだけ reason に比較できない理由を持つ。"""

    months: tuple[str, ...]
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if bool(self.months) == (self.reason is not None):
            raise ValueError("期間には比較する月か、月が無い理由のどちらかが必要です")


@dataclass(frozen=True)
class Periods:
    """早い時期、利用の最初、起点で切った前と暦どおりの前、直近の期間。"""

    early: Period
    first_use: Period
    previous: Period
    previous_calendar: Period
    recent: Period


_ALL_VALUES = ("seats", "requests", "requests_per_seat")
_REQUEST_VALUES = ("requests", "requests_per_seat")
_SPEND_REASONS = (Reason.NO_SPEND, Reason.PARTIAL_SPEND, Reason.UNCONFIRMED_SPEND)
_MISSING_MONTH_REASONS = (*_SPEND_REASONS, Reason.ANALYSIS_FAILED)


@dataclass(frozen=True)
class OrganizationMonth:
    """その月の在席者数と全製品の回数。欠けや分母ゼロを観測できたゼロと区別する。

    両方の値が決まれば reason は無く、0 席なら 0 回。在席者の回数が決まらないときは
    席と unknown_requests を持つ。支出の欠けや分析の失敗では理由だけを持つ。
    """

    month: str
    seats: int | None
    requests: float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if self.seats is None:
            valid = self.requests is None and any(
                self.reason is reason for reason in _MISSING_MONTH_REASONS
            )
        elif self.requests is None:
            valid = self.seats > 0 and self.reason is Reason.UNKNOWN_REQUESTS
        else:
            valid = self.reason is None and (
                self.seats > 0 or (self.seats == 0 and self.requests == 0)
            )
        if not valid:
            raise ValueError(f"{self.month} の席・回数・欠けの理由の組み合わせが不正です")

    @property
    def requests_per_seat(self) -> float | None:
        """在席者の回数を席数で割る。分母が0か値が欠けていれば None。"""
        if not self.seats or self.requests is None:
            return None
        return self.requests / self.seats

    @property
    def reasons(self) -> dict[str, Reason]:
        """値の無い欄と理由を、席・回数・1席あたりの回数の順で返す。"""
        if self.reason is not None:
            fields = _ALL_VALUES if self.seats is None else _REQUEST_VALUES
            return dict.fromkeys(fields, self.reason)
        if self.seats == 0:
            return {"requests_per_seat": Reason.NO_SEATS}
        return {}


@dataclass(frozen=True)
class Organization:
    """組織名、指定した導入月、記録の初月と利用の起点、比較期間、月ごとの値。

    months は最初の支出から対象月まで、欠けた月も含む昇順の列。periods は暦だけで
    決めるため、支出が始まる前の月など、months に行の無い月も含みうる。
    """

    name: str
    rollout: str | None
    record_start: str | None
    usage_start: str | None
    periods: Periods
    months: tuple[OrganizationMonth, ...]


@dataclass(frozen=True)
class Issue:
    """組織・月ごとの材料と影響する欄、注意の理由。

    workspace は入れ子の配置でスペースに固有の注意だけが持つ。組織を外す注意の
    affects は organization。離れた一覧の注意だけ、採用した一覧の日付を持つ。
    """

    month: str
    organization: str
    workspace: str | None
    material: Material
    affects: tuple[str, ...]
    reason: Reason
    source_date: str | None = None


@dataclass(frozen=True)
class CrossOrgData:
    """対象月、集計できた組織（名前順）、注意（月・組織・材料・スペース・理由順）。"""

    month: str
    organizations: tuple[Organization, ...]
    issues: tuple[Issue, ...]


@dataclass(frozen=True)
class AnalysisFailure:
    """分析できなかった組織と月、端末だけで知らせる例外の文。"""

    organization: str
    month: str
    message: str


@dataclass(frozen=True)
class CrossOrgBuild:
    """書き出す集計結果と、端末用の分析失敗の理由（組織・月順）。"""

    data: CrossOrgData
    failures: tuple[AnalysisFailure, ...]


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


def _build_organization(
    org: str, org_input: Path, month: str, cfg: dict,
    issues: list[Issue], failures: list[AnalysisFailure],
) -> Organization | None:
    """対象月がそろった組織だけを分析し、暦の欠月を含む月別の行を作る。"""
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
    record_start = None
    for current in calendar_months.month_range(org_months[0], month):
        spend_issues = (
            _spend_issues(org, workspaces, current, _ALL_VALUES) if current != month else []
        )
        if spend_issues:
            issues.extend(spend_issues)
            reason = next(
                reason for reason in _SPEND_REASONS
                if any(issue.reason is reason for issue in spend_issues)
            )
            summaries.append(OrganizationMonth(current, None, None, reason))
            continue
        if current in skipped:
            reason = Reason.ANALYSIS_FAILED
            issues.append(Issue(current, org, None, Material.ANALYSIS, _ALL_VALUES, reason))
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
    return Organization(org, rollout, record_start, start, periods, tuple(summaries))


_MATERIAL_ORDER = {material: index for index, material in enumerate(Material)}


def build(orgs: Iterable[tuple[str, Path]], month: str, cfg: dict) -> CrossOrgBuild:
    """全組織の席と利用を集計し、注意と端末用の失敗理由を決められた順で返す。

    対象月の分析が止まる入力の欠けや不整合は、組織名を添えて呼び出し側へ伝える。
    """
    organizations = []
    issues: list[Issue] = []
    failures: list[AnalysisFailure] = []
    for org, org_input in sorted(orgs, key=lambda item: item[0]):
        try:
            organization = _build_organization(org, org_input, month, cfg, issues, failures)
        except (FileNotFoundError, ValueError) as exc:
            raise ValueError(f"{org}: {exc}") from exc
        if organization is not None:
            organizations.append(organization)
    issues.sort(key=lambda issue: (
        issue.month, issue.organization, _MATERIAL_ORDER[issue.material],
        issue.workspace is not None, issue.workspace or "", issue.reason.value,
    ))
    return CrossOrgBuild(CrossOrgData(month, tuple(organizations), tuple(issues)), tuple(failures))
