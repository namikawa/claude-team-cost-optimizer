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
    # その月の GitHub のキャッシュが無い
    NO_CACHE = "no_cache"
    # キャッシュに repository の一覧が無い
    NO_REPOSITORY_LIST = "no_repository_list"
    # その月の GitHub の収集が完了していない
    INCOMPLETE_CACHE = "incomplete_cache"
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
_COMPARISON_VALUES = ("compared", "prs")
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
    """

    month: str
    organization: str
    workspace: str | None
    material: Material
    affects: tuple[str, ...]
    reason: Reason
    source_date: str | None = None


@dataclass(frozen=True)
class Rules:
    """全組織で適用する比較条件。設定の検査を終えてから作る。

    roles は職種名（前後の空白を除き設定順）、min_people は集まりと比較の人数の下限。
    min_early_prs は早い時期の最初の2か月の PR 件数、min_pr_change は月あたりの差の下限。
    change_rate は増減の割合、check_rates は確かさを試す低い割合と高い割合の順。
    適用値を集計と出力で共有し、結果の比較条件を再現できるようにする。
    """

    roles: tuple[str, ...]
    min_people: int
    min_early_prs: int
    change_rate: int | float
    check_rates: tuple[int | float, int | float]
    min_pr_change: int

    @classmethod
    def from_config(cls, cfg: dict) -> Rules:
        """検査済みの共通設定から、職種名と各下限・割合を取り出す。"""
        section = cfg["cross_org"]
        low, high = section["check_rates"]
        return cls(
            tuple(role.strip() for role in section["roles"]),
            section["min_people"], section["min_early_prs"], section["change_rate"],
            (low, high), section["min_pr_change"],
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
    """ひと月の全員の合計と中央値。観測できない月は値の代わりに reason を持つ。"""

    month: str
    total: int | float | None
    median: int | float | None
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if (self.total is None) != (self.median is None) or (
            (self.total is None) != (self.reason is not None)
        ):
            raise ValueError(f"{self.month} の値と欠けの理由の組み合わせが不正です")


@dataclass(frozen=True)
class GroupPrs:
    """比べる人だけの PR の早い時期・前・直近、増減判定、年月順の月別値。"""

    early: PeriodValue
    previous: PeriodValue
    recent: PeriodValue
    change: Change
    months: tuple[MonthValue, ...]


@dataclass(frozen=True)
class Group:
    """組織内の集まりの種別・名前（組織全体は空文字）と、対象月の在席人数。

    比較できる集まりは compared に対象人数、prs にその人たちだけの値を持つ。
    人数が足りないときも compared は決まる。ほかの理由では人数を決められないため
    compared と prs は空。missing は材料不足のときだけ、足りない月と材料を持つ。
    """

    organization: str
    scope: adoption.GroupScope
    name: str
    people: int
    compared: int | None
    reason: Reason | None
    missing: tuple[MissingMaterial, ...]
    prs: GroupPrs | None

    def __post_init__(self) -> None:
        if self.reason is None:
            valid = self.compared is not None and self.prs is not None and not self.missing
        elif self.reason is Reason.TOO_FEW_PEOPLE:
            valid = self.compared is not None and self.prs is None and not self.missing
        else:
            valid = (
                any(self.reason is reason for reason in _UNAVAILABLE_GROUP_REASONS)
                and self.compared is None and self.prs is None
                and bool(self.missing) == (self.reason is Reason.MISSING_MATERIAL)
            )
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
class CrossOrgData:
    """対象月、適用した比較条件、組織（名前順）、集まり（ref 順）と注意。

    注意は月・組織・材料・スペース・理由順。出力に必要な集計値だけを持つ。
    """

    month: str
    rules: Rules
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
