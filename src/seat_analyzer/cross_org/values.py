"""横断分析の値の型と、値が無い理由・注意の種類、比較条件。"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from .. import adoption
from .change import Change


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
    # 回数の決まらない在席者か、主製品の回数の決まらない比較対象者がいる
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
    # その月の GitHub のキャッシュが無い
    NO_CACHE = "no_cache"
    # キャッシュに repository の一覧が無い
    NO_REPOSITORY_LIST = "no_repository_list"
    # その月の GitHub の収集が完了していない
    INCOMPLETE_CACHE = "incomplete_cache"
    # その月のキャッシュがコミットを持たない
    NO_COMMITS = "no_commits"
    # 直前の月のキャッシュが無いか、コミットを持たない
    NO_PREVIOUS_MONTH = "no_previous_month"
    # 重複を除くための前の月のキャッシュがそろっていない（値はある）
    INCOMPLETE_LOOKBACK = "incomplete_lookback"
    # コミットが250件を超え、保存分だけを数えた PR がある（値はある）
    TRUNCATED_COMMITS = "truncated_commits"
    # 期間の PR が0件で時間・割合・大きさを出せない
    NO_PRS = "no_prs"
    # PR の月あたりの件数が増えておらず、増えた分の割合を出せない
    NOT_INCREASED = "not_increased"
    # 早い時期か直近の PR が slow_min_prs 件未満
    TOO_FEW_PRS = "too_few_prs"
    # 遅い側の境目の比を出せない
    NO_RATIO = "no_ratio"
    # 主製品の回数が0で、割合や1回あたりの行を出せない
    NO_REQUESTS = "no_requests"
    # 月ごとの伸びの基準が0で、倍率を出せない
    ZERO_BASE = "zero_base"
    # 使う量の起点から対象月までが3か月に足りない
    TOO_FEW_MONTHS = "too_few_months"
    # GitHub 分析を有効にしていない組織
    GITHUB_NOT_CONFIGURED = "github_not_configured"
    # 職種と GitHub ID の両方を記入した人が、集まりに1人もいない
    NO_ROLE_OR_GITHUB_ID = "no_role_or_github_id"
    # 早い時期の末月が、直近の初月より前でない
    EARLY_OVERLAPS_RECENT = "early_overlaps_recent"
    # 比べるのに要る月の材料が足りない
    MISSING_MATERIAL = "missing_material"
    # 比べられる人が min_people 人未満
    TOO_FEW_PEOPLE = "too_few_people"
    # 対象月より後の日付の members-info を使った（値はある）
    LATER_MEMBERS_INFO = "later_members_info"


@enum.unique
class Material(enum.StrEnum):
    """注意の対象となる材料。宣言順を注意の整列に使う。"""

    # 支出レポート
    SPEND = "spend"
    # メンバー一覧
    MEMBERS = "members"
    # その月の分析（どの入力が原因かは、端末に出す例外の文で分かる）
    ANALYSIS = "analysis"
    # GitHub の PR キャッシュ
    GITHUB = "github"
    # 所属・職種と GitHub ID の記入
    MEMBERS_INFO = "members_info"


_MATERIAL_ORDER = {material: index for index, material in enumerate(Material)}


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
_COMPARISON_VALUES = ("compared", "prs", "lines", "primary_requests")
_UNAVAILABLE_GROUP_REASONS = (
    Reason.GITHUB_NOT_CONFIGURED, Reason.NO_ROLE_OR_GITHUB_ID, Reason.EARLY_NOT_SET,
    Reason.EARLY_OVERLAPS_RECENT, Reason.MISSING_MATERIAL,
)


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
    affects は organization。離れた一覧と対象月より後の members-info の注意は、
    採用したファイルの日付を source_date に持つ。
    source_months は原因になった月の昇順で、month（影響する月）と区別する。
    incomplete_lookback では重複除外の材料がそろわなかった前の月、truncated_commits では
    保存分だけを数えた PR がある月を持ち、ほかの注意では空にする。
    """

    month: str
    organization: str
    workspace: str | None
    material: Material
    affects: tuple[str, ...]
    reason: Reason
    source_date: str | None = None
    source_months: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rules:
    """全組織で適用する比較条件。設定の検査を終えてから作る。

    roles は職種名（前後の空白を除き設定順）、min_people は集まりと比較の人数の下限。
    min_early_prs は早い時期の最初の2か月の PR 件数の下限。
    min_pr_change・min_line_change・min_request_change は PR・行・主製品の回数の月差の下限。
    change_rate は増減の割合、check_rates は確かさを試す低い割合と高い割合の順。
    quick_minutes は短時間と数える分数、slow_min_prs は遅い側の判定の件数の下限。
    slow_ratio と slow_without_one_ratio は P90 の倍率の下限（全員、同じ1人を除いた場合）。
    commit_lookback_months と large_commit_lines は重複除外の月数と、大きな変更を除く境目。
    step_ratio は伸びが続いたと数える倍率の境目、holidays は休みの日付の昇順。
    primary_products は前後の空白を除いた主製品名の設定順。
    適用値を集計と出力で共有し、結果の比較条件を再現できるようにする。
    """

    roles: tuple[str, ...]
    min_people: int
    min_early_prs: int
    change_rate: int | float
    check_rates: tuple[int | float, int | float]
    min_pr_change: int
    min_line_change: int
    quick_minutes: int
    slow_min_prs: int
    slow_ratio: int | float
    slow_without_one_ratio: int | float
    commit_lookback_months: int
    large_commit_lines: int
    min_request_change: int
    step_ratio: int | float
    holidays: tuple[str, ...]
    primary_products: tuple[str, ...]

    @classmethod
    def from_config(cls, cfg: dict) -> Rules:
        """検査済みの共通設定から、職種名と各下限・割合を取り出す。"""
        section = cfg["cross_org"]
        github = cfg["github"]
        low, high = section["check_rates"]
        return cls(
            tuple(role.strip() for role in section["roles"]),
            section["min_people"], section["min_early_prs"], section["change_rate"],
            (low, high), section["min_pr_change"],
            section["min_line_change"], section["quick_minutes"], section["slow_min_prs"],
            section["slow_ratio"], section["slow_without_one_ratio"],
            github["commit_lookback_months"], github["large_commit_lines"],
            section["min_request_change"], section["step_ratio"],
            tuple(sorted(section["holidays"])),
            tuple(name.strip() for name in cfg["product_policy"]["primary"]),
        )


@dataclass(frozen=True)
class MissingMaterial:
    """比較に必要な材料 material が足りない暦月 month。"""

    month: str
    material: Material


@dataclass(frozen=True)
class PeriodValue:
    """採用月、全員の期間合計と、人ごとの月平均の中央値・算術平均。

    採用月が無いときは reason だけを持ち、観測できた0と区別する。
    """

    months: tuple[str, ...]
    total: int | float | None
    median: int | float | None
    mean: int | float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        values = (self.total, self.median, self.mean)
        if self.months:
            valid = self.reason is None and all(value is not None for value in values)
        else:
            valid = self.reason is not None and all(value is None for value in values)
        if not valid:
            raise ValueError("期間の採用月・値・欠けの理由の組み合わせが不正です")


@dataclass(frozen=True)
class MonthValue:
    """ひと月の全員の合計・中央値・算術平均と、営業日補正後の基準に対する倍率。

    観測できない月は値の代わりに reason を持ち、観測できた0と区別する。
    値がある月でも、基準が無いか0なら adjusted_ratio は None。基準は Trend が持つ。
    """

    month: str
    total: int | float | None
    median: int | float | None
    mean: int | float | None
    adjusted_ratio: float | None = None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        values = (self.total, self.median, self.mean)
        if self.reason is None:
            valid = all(value is not None for value in values)
        else:
            valid = all(value is None for value in values) and self.adjusted_ratio is None
        if not valid:
            raise ValueError(f"{self.month} の値と欠けの理由の組み合わせが不正です")


@dataclass(frozen=True)
class Trend:
    """基準に使った月、20営業日あたりの基準、伸びが続き始めた月。

    基準が無い場合は理由だけを持ち、基準が0なら採用月と zero_base も残す。
    基準が0以外でも対象月の値が無ければ理由を持つ。調べられた場合は理由なしで、
    step_month が空なら、続いた伸びが無かったと分かる。
    """

    base_months: tuple[str, ...]
    adjusted_base: float | None
    step_month: str | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if not self.base_months:
            valid = (
                self.adjusted_base is None and self.step_month is None
                and self.reason is not None and self.reason is not Reason.ZERO_BASE
            )
        elif self.adjusted_base == 0:
            valid = self.step_month is None and self.reason is Reason.ZERO_BASE
        else:
            valid = (
                self.adjusted_base is not None and self.reason is not Reason.ZERO_BASE
                and (self.reason is None or self.step_month is None)
            )
        if not valid:
            raise ValueError("伸びの基準月・基準・伸び始めた月・理由の組み合わせが不正です")


@dataclass(frozen=True)
class LinesPerRequest:
    """マージした行を数えられた月と、同じ人・月の行と主製品の回数の合計。

    使える月が無ければ理由だけを持つ。月があれば検算用に両方の合計を持ち、
    回数が0の場合だけ no_requests で、観測できた比の0と区別する。
    """

    months: tuple[str, ...]
    lines: int | None
    requests: int | float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if self.months:
            expected = Reason.NO_REQUESTS if self.requests == 0 else None
            valid = self.lines is not None and self.requests is not None and self.reason is expected
        else:
            valid = (
                self.lines is None and self.requests is None
                and self.reason is not None and self.reason is not Reason.NO_REQUESTS
            )
        if not valid:
            raise ValueError("回数1回あたりの行の採用月・合計・理由の組み合わせが不正です")

    @property
    def value(self) -> float | None:
        """同じ月の行の合計を回数の合計で割る。割れない場合は値なし。"""
        if self.reason is not None:
            return None
        return self.lines / self.requests


@dataclass(frozen=True)
class RequestDetails:
    """期間で最も使う1人の合計と割合、回数1回あたりの行。

    割合が無いときだけ理由を持つ。分母が0でも期間に値があれば本人の合計は残す。
    行の値を使える月は lines_per_request が別に持つ。
    """

    top_requests: int | float | None
    top_share: float | None
    lines_per_request: LinesPerRequest
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if (self.top_share is None) != (self.reason is not None):
            raise ValueError("最も使う1人の割合と欠けの理由の組み合わせが不正です")


@dataclass(frozen=True)
class IncreasedPeople:
    """使う量が増えた人数を、PR の増・小幅・減の向きごとに持つ。

    PR の各人数を超えないことは、PR の集計値を持つ Group が確かめる。
    """

    prs_increased: int
    prs_small: int
    prs_decreased: int


@dataclass(frozen=True)
class GroupRequests:
    """比べる人の主製品の回数の3期間と内訳、年月順の月別値と伸び。

    欠けた期間と内訳は理由をそろえる。値がある期間では最も使う1人の合計を持ち、
    使った月の範囲をそろえて行と回数を比べる。直近に毎月使った人数は直近の値がある
    とき、PR の向きごとの利用増加人数は前と直近の値がそろうときだけ持つ。
    """

    first_use: PeriodValue
    previous: PeriodValue
    recent: PeriodValue
    first_use_details: RequestDetails
    previous_details: RequestDetails
    recent_details: RequestDetails
    months: tuple[MonthValue, ...]
    trend: Trend
    used_every_recent_month: int | None
    increased_people: IncreasedPeople | None

    def __post_init__(self) -> None:
        for period, details in (
            (self.first_use, self.first_use_details), (self.previous, self.previous_details),
            (self.recent, self.recent_details),
        ):
            if period.reason is not None:
                valid = (
                    details.top_requests is None and details.reason is period.reason
                    and details.lines_per_request.reason is period.reason
                )
            else:
                expected = Reason.NO_REQUESTS if period.total == 0 else None
                valid = (
                    details.top_requests is not None and details.reason is expected
                    and set(details.lines_per_request.months).issubset(period.months)
                )
            if not valid:
                raise ValueError("使う量の期間値と内訳の組み合わせが不正です")
        if (self.used_every_recent_month is None) != (self.recent.reason is not None) or (
            (self.increased_people is None)
            != (self.previous.reason is not None or self.recent.reason is not None)
        ):
            raise ValueError("使う量の人数の有無は前と直近の期間値に合わせてください")


@dataclass(frozen=True)
class PrDetails:
    """期間の全 PR の件数、マージまでの時間の中央値・P90、短時間の件数と追加行の中央値。

    existing_count と existing_hours_median はもとからのリポジトリだけの件数と時間の中央値。
    期間に値が無ければ reason だけを持つ。観測できた0件は、3つの件数を0とし、中央値と P90
    が決まらないため no_prs を持つ。1件以上なら reason は無く、もとからの PR が0件の
    ときだけ、その時間の中央値を欠く。短時間ともとからの件数は全件数を超えない。
    """

    count: int | None
    hours_median: float | None
    hours_p90: float | None
    quick: int | None
    additions_median: int | float | None
    existing_count: int | None
    existing_hours_median: float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        counts = (self.count, self.quick, self.existing_count)
        if any(
            count is not None and (isinstance(count, bool) or not isinstance(count, int))
            for count in counts
        ):
            raise TypeError("PR の件数は整数が必要です")
        summaries = (self.hours_median, self.hours_p90, self.additions_median)
        all_summaries = (*summaries, self.existing_hours_median)
        if self.count is None:
            valid = (
                self.reason is not None and self.reason is not Reason.NO_PRS
                and all(value is None for value in (*counts, *all_summaries))
            )
        elif self.count == 0:
            valid = (
                self.reason is Reason.NO_PRS and self.quick == self.existing_count == 0
                and all(value is None for value in all_summaries)
            )
        else:
            valid = (
                self.reason is None and self.quick is not None and self.existing_count is not None
                and 0 <= self.quick <= self.count and 0 <= self.existing_count <= self.count
                and all(value is not None for value in summaries)
                and (self.existing_hours_median is None) == (self.existing_count == 0)
            )
        if not valid:
            raise ValueError("期間の PR の件数・時間・大きさ・理由の組み合わせが不正です")

    @property
    def quick_rate(self) -> float | None:
        """短時間の件数を全件数で割る。分母が無いときは None。"""
        if not self.count or self.quick is None:
            return None
        return self.quick / self.count


@dataclass(frozen=True)
class RepositoryGrowth:
    """もとからの所での伸びと、増えた分のうち新しい所の割合。

    全体の月あたりの件数が増えず割合の分母が無いときだけ not_increased を持つ。
    """

    existing_growth: float
    new_share: float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        expected = Reason.NOT_INCREASED if self.new_share is None else None
        if self.reason is not expected:
            raise ValueError("新しいリポジトリの割合と理由の組み合わせが不正です")


@dataclass(frozen=True)
class SlowerTail:
    """遅い1割の境目が延びたかと、判定できない場合の理由。

    件数が少ないか比を出せないときは理由だけを持ち、延びなかった場合と区別する。
    """

    value: bool | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if self.value is not None and not isinstance(self.value, bool):
            raise TypeError("遅い側の判定は真偽値が必要です")
        valid = (
            self.reason is Reason.TOO_FEW_PRS or self.reason is Reason.NO_RATIO
            if self.value is None else self.reason is None
        )
        if not valid:
            raise ValueError("遅い側の判定と理由の組み合わせが不正です")


@dataclass(frozen=True)
class GroupPrs:
    """比べる人だけの PR の早い時期・前・直近、増減判定、年月順の月別値。

    各期間の details は件数や欠けの理由が期間値と一致する。repositories は新旧の内訳、
    slower は遅い側の判定、trend は早い時期を基準にした伸び。すべて同じ PR から計算した
    値を持つ。
    """

    early: PeriodValue
    previous: PeriodValue
    recent: PeriodValue
    change: Change
    months: tuple[MonthValue, ...]
    early_details: PrDetails
    previous_details: PrDetails
    recent_details: PrDetails
    repositories: RepositoryGrowth
    slower: SlowerTail
    trend: Trend

    def __post_init__(self) -> None:
        for period, details in (
            (self.early, self.early_details), (self.previous, self.previous_details),
            (self.recent, self.recent_details),
        ):
            if details.count != period.total or (
                period.reason is not None and details.reason is not period.reason
            ):
                raise ValueError("PR の期間合計と詳細の件数・欠けの理由が一致しません")


@dataclass(frozen=True)
class GroupLines:
    """比べる人のマージした行の早い時期・前・直近、増減判定、年月順の月別値。

    期間値は使える月だけで求め、月別値には欠けた月も残す。早い時期と直近に使える月が
    ある場合だけ change を持ち、判定できない場合を区別する。trend は早い時期に
    値がある月を基準にした伸び。
    """

    early: PeriodValue
    previous: PeriodValue
    recent: PeriodValue
    change: Change | None
    months: tuple[MonthValue, ...]
    trend: Trend

    def __post_init__(self) -> None:
        if (self.change is not None) != bool(self.early.months and self.recent.months):
            raise ValueError("行の判定は早い時期と直近に使える月がある場合だけ必要です")


@dataclass(frozen=True)
class Group:
    """組織内の集まりの種別・名前（組織全体は空文字）と、対象月の在席人数。

    比較できる集まりは compared に対象人数、prs・lines・primary_requests にその人たち
    だけの値を持つ。行の判定がある場合だけ PR と行の両方が増えた人数を持ち、それぞれで
    増えた人数を超えない。使う量を毎月使った人数は compared を、使う量が増えた人数は
    PR の向きごとの人数を超えない。
    人数が足りないときも compared は決まる。ほかの理由では人数を決められないため
    compared は空。比較できない集まりでは値を持たず、材料不足のときだけ missing に
    足りない月と材料を持つ。
    """

    organization: str
    scope: adoption.GroupScope
    name: str
    people: int
    compared: int | None
    reason: Reason | None
    missing: tuple[MissingMaterial, ...]
    prs: GroupPrs | None
    lines: GroupLines | None
    prs_and_lines_increased: int | None
    primary_requests: GroupRequests | None

    def __post_init__(self) -> None:
        both = self.prs_and_lines_increased
        requests = self.primary_requests
        if both is not None and (isinstance(both, bool) or not isinstance(both, int)):
            raise TypeError("PR と行の両方が増えた人数は整数が必要です")
        if self.reason is None:
            valid = (
                self.compared is not None and self.prs is not None and self.lines is not None
                and requests is not None and not self.missing
            )
            if valid and self.lines.change is not None:
                valid = both is not None and 0 <= both <= min(
                    self.prs.change.increased, self.lines.change.increased,
                )
            else:
                valid = valid and both is None
            if valid:
                used = requests.used_every_recent_month
                valid = used is None or 0 <= used <= self.compared
                increased = requests.increased_people
                if increased is not None:
                    change = self.prs.change
                    valid = valid and (
                        0 <= increased.prs_increased <= change.increased
                        and 0 <= increased.prs_small <= change.small
                        and 0 <= increased.prs_decreased <= change.decreased
                    )
        elif self.reason is Reason.TOO_FEW_PEOPLE:
            valid = self.compared is not None and self.prs is None and not self.missing
        else:
            valid = (
                any(self.reason is reason for reason in _UNAVAILABLE_GROUP_REASONS)
                and self.compared is None and self.prs is None
                and bool(self.missing) == (self.reason is Reason.MISSING_MATERIAL)
            )
        if self.reason is not None:
            valid = valid and self.lines is None and both is None and requests is None
        if not valid:
            raise ValueError("集まりの比較人数・値・比べられない理由の組み合わせが不正です")

    @property
    def ref(self) -> tuple[str, str, str]:
        """同名でも組織や種別が違う集まりを区別する参照。"""
        return self.organization, self.scope.value, self.name

    @property
    def table(self) -> str:
        """比較できる集まりは main、比べられない集まりは other。"""
        return "main" if self.reason is None else "other"


@dataclass(frozen=True)
class BusinessMonth:
    """暦月とその月の正の営業日数。補正の分母が0になる月は集計時に止める。"""

    month: str
    business_days: int


@dataclass(frozen=True)
class BusinessCalendar:
    """補正に使う範囲の月と、平日の休みが未指定の年（ともに昇順）。

    対象の月が無ければ両方とも空。暫定の年を持ち、土日だけで数えた年を伝える。
    """

    months: tuple[BusinessMonth, ...]
    provisional_years: tuple[str, ...]


@dataclass(frozen=True)
class CrossOrgData:
    """対象月、適用した比較条件と営業日の表、組織（名前順）、集まり（ref 順）と注意。

    注意は月・組織・材料・スペース・理由順。出力に必要な集計値だけを持つ。
    """

    month: str
    rules: Rules
    calendar: BusinessCalendar
    organizations: tuple[Organization, ...]
    groups: tuple[Group, ...]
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
