"""比べる人の PR ごとの時間・大きさと、リポジトリの新旧を集計する。"""

from __future__ import annotations

from collections.abc import Sequence, Set as AbstractSet
from dataclasses import dataclass
from statistics import median

from .. import github_metrics
from .values import PrDetails, Reason, RepositoryGrowth, Rules, SlowerTail


@dataclass(frozen=True)
class MergedPr:
    """作成者の email、小文字のリポジトリ名、マージまでの時間、PR の追加行。

    email とリポジトリ名は照合のためだけに持ち、出力には集計した値だけを渡す。
    """

    email: str
    repository: str
    hours: float
    additions: int


def summarize_prs(
    prs: Sequence[MergedPr], existing: AbstractSet[str], quick_minutes: int,
) -> PrDetails:
    """期間の対象 PR の時間・大きさと、もとからのリポジトリの件数・中央値を返す。

    existing は早い時期に比べる人が使った小文字のリポジトリ名の集合。
    quick_minutes 分ちょうどを短時間に含め、0件では件数だけを0にする。
    """
    times = github_metrics.summarize_lead_times(pr.hours for pr in prs)
    if times is None:
        return PrDetails(0, None, None, 0, None, 0, None, Reason.NO_PRS)

    existing_hours = [pr.hours for pr in prs if pr.repository in existing]
    return PrDetails(
        times.count, times.median_hours, times.p90_hours,
        sum(pr.hours <= quick_minutes / 60 for pr in prs),
        median(pr.additions for pr in prs), len(existing_hours),
        median(existing_hours) if existing_hours else None,
    )


def repository_growth(
    early: PrDetails, early_months: int, recent: PrDetails, recent_months: int,
) -> RepositoryGrowth:
    """正の早い時期の件数と、直近の全件数・もとからの件数を月あたりで比べる。

    両期間の月数は正とし、境目で丸め誤差を出さないよう件数と月数を掛けてから割る。
    全体が増えたときだけ新しい所の割合が決まり、もとからの分が減れば1を超える。
    """
    if not early.count or recent.count is None or recent.existing_count is None:
        raise ValueError("リポジトリの伸びには早い時期と直近の件数が必要です")
    before = early.count * recent_months
    after = recent.count * early_months
    growth = recent.existing_count * early_months / before
    if after <= before:
        return RepositoryGrowth(growth, None, Reason.NOT_INCREASED)
    new_share = (recent.count - recent.existing_count) * early_months / (after - before)
    return RepositoryGrowth(growth, new_share)


def _p90(prs: Sequence[MergedPr], excluded: str | None = None) -> float | None:
    times = github_metrics.summarize_lead_times(pr.hours for pr in prs if pr.email != excluded)
    return times.p90_hours if times is not None else None


def slower_tail(
    early: Sequence[MergedPr], recent: Sequence[MergedPr], rules: Rules,
) -> SlowerTail:
    """早い時期と直近の P90 を、全員と同じ1人を外した場合で比べる。

    件数の下限は全員の場合だけに使う。倍率を下回る結果があれば False とし、そうでなく
    比を出せない場合は理由を返す。全員と全試行が目安以上なら True。
    """
    if min(len(early), len(recent)) < rules.slow_min_prs:
        return SlowerTail(None, Reason.TOO_FEW_PRS)

    before, after = _p90(early), _p90(recent)
    if not before or after is None:
        return SlowerTail(None, Reason.NO_RATIO)
    if after < before * rules.slow_ratio:
        return SlowerTail(False)

    authors = {pr.email for pr in early} | {pr.email for pr in recent}
    missing_ratio = False
    for author in sorted(authors):
        before, after = _p90(early, author), _p90(recent, author)
        if not before or after is None:
            missing_ratio = True
        elif after < before * rules.slow_without_one_ratio:
            return SlowerTail(False)
    return SlowerTail(None, Reason.NO_RATIO) if missing_ratio else SlowerTail(True)
