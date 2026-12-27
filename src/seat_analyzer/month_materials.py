"""各月の分析と保存済みのキャッシュから、1組織の対象月までの材料を作る。

入力の CSV と保存済みのキャッシュだけを読み、gh・bq・ネットワークは呼ばない。
ファイルや標準出力への書き込みも、通知文の組み立ても行わない。飛ばした月とその理由、
読めなかったキャッシュの理由を値で返し、出力する側が自分の成果物の名前で通知文を作る。
飛ばすのは過去の月の分析が成り立たないときだけで、壊れた GitHub のキャッシュや対応表に
当たれば実行を止める（黙って値を落とさない）。設計書 §27.8・§28.3。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import (
    adoption,
    analyze,
    calendar_months,
    data_quality,
    github_collect,
    github_metrics,
    ingest,
    otel_collect,
    otel_metrics,
)


def github_subjects(result: analyze.OrgAnalysisResult) -> frozenset[str]:
    """GitHub の参考値の対象者（その月にこの組織でシートを持つ人）の email。

    分析が採用したメンバー一覧で standard / premium と確認できた人で、複数 workspace の
    組織は分析した workspace のどれかで持てば入る（分析から飛ばした workspace は見ない）。
    未割当・シート不明（members に居ない人を含む）は入れない。定義は人 × 月の表の行と
    同じ `adoption.seat_holders` が持つ（同じ判定を2か所に書かない）。
    """
    return frozenset(adoption.seat_holders(result))


class PrCaches:
    """1組織の PR キャッシュを、同じ実行の中で月ごとに1度だけ読む。

    github-summary の前の月の読み込みと、人 × 月の表の各月の読み込みが同じ月を指すので、
    読んだ結果を使い回す。読めないキャッシュの ValueError は覚えずにそのまま伝える
    （次に同じ月を読めばもう一度止まる）。
    """

    def __init__(self, cache_dir: Path, github_org: str) -> None:
        self._cache_dir = cache_dir
        self._github_org = github_org
        self._loaded: dict[str, github_collect.PrCache | None] = {}

    def get(self, month: str) -> github_collect.PrCache | None:
        """その月のキャッシュ（ファイルが無ければ None）。"""
        if month not in self._loaded:
            path = github_collect.pr_cache_path(self._cache_dir, month)
            self._loaded[month] = (
                github_collect.load_pr_cache(self._cache_dir, month, self._github_org)
                if path.is_file() else None
            )
        return self._loaded[month]


@dataclass(frozen=True)
class GithubMonthLoad:
    """GitHub の1か月分の材料（github-summary と人 × 月の表が共有する）。

    cache はその月のキャッシュで、ファイルが無ければ None。members は呼び出し側が対応表を
    渡すか、キャッシュが repository の一覧を持つときに値を持つ。metrics はキャッシュが
    repository の一覧を持つときだけ、commits はさらにキャッシュがコミットを持つときだけ
    値を持つ。lookback は前の月のキャッシュが揃わなかった月とその理由（月の
    昇順に並べる前の、読んだ順）で、github-summary の通知の材料。previous_readable は
    直前の月（暦で1つ前）のキャッシュを、月をまたぐ重複の除外に使えたか。
    """

    cache: github_collect.PrCache | None = None
    members: github_collect.GithubMembers | None = None
    metrics: github_metrics.GithubMetrics | None = None
    commits: github_metrics.CommitMetrics | None = None
    lookback: tuple[tuple[str, str], ...] = ()
    previous_readable: bool = False


def load_github_month(
    org_input: Path,
    month: str,
    cfg: dict,
    caches: PrCaches,
    subjects: frozenset[str],
    *,
    members: github_collect.GithubMembers | None = None,
) -> GithubMonthLoad:
    """GitHub の1か月分の材料を読み、PR とコミットを集計する。

    読むのは collect が保存したキャッシュと対応表だけで、gh もネットワークも呼ばない
    （同じキャッシュ・対応表・対象者・設定からは常に同じ内容になり、オフラインでも分析が
    完走する）。キャッシュが無い月と repository の一覧が無いキャッシュでは、対応表も
    読まずに集計の無い材料を返す。壊れたキャッシュは `load_pr_cache` の ValueError が
    そのまま伝わり、実行がエラーで止まる（黙って参考値を落とさない）。subjects は対象者の
    email（`github_subjects`）。members を渡すと、月ごとの対応表を読まずにその対応表で
    集計する。集計の無い月も、後から月ごとの対応表を読まずに済むように渡された対応表を返す。
    """
    cache = caches.get(month)
    if cache is None or cache.repositories is None:
        return GithubMonthLoad(cache=cache, members=members)

    if members is None:
        members = github_collect.load_github_members(org_input, cfg, month)
    metrics = github_metrics.pr_metrics(
        cache, members, cache.repositories, subjects
    )
    earlier: list[github_collect.PrCache] = []
    reasons: list[tuple[str, str]] = []
    if github_metrics.has_commits(cache):
        previous_month = month
        for _ in range(cfg["github"]["commit_lookback_months"]):
            previous_month = calendar_months.previous_month(previous_month)
            previous = caches.get(previous_month)
            if previous is None:
                reasons.append((previous_month, "無い"))
                continue
            if not github_metrics.has_commits(previous):
                reasons.append((previous_month, "コミットを持たない"))
                continue
            earlier.append(previous)
            if not previous.complete:
                reasons.append((previous_month, "収集が完了していない"))
    commits = github_metrics.commit_metrics(
        cache, members, cache.repositories, subjects, earlier=tuple(earlier),
        large_commit_lines=cfg["github"]["large_commit_lines"],
    )
    return GithubMonthLoad(
        cache=cache, members=members, metrics=metrics, commits=commits,
        lookback=tuple(reasons),
        previous_readable=calendar_months.previous_month(month)
        in {previous.month for previous in earlier},
    )


def github_month(
    org_input: Path,
    month: str,
    cfg: dict,
    loaded: GithubMonthLoad | None,
    subjects: frozenset[str],
) -> adoption.GithubMonth:
    """人 × 月・チーム × 月の表に写す、その月の GitHub の材料（loaded が None なら GitHub
    分析の無い組織）。

    キャッシュが無い月も、loaded が対応表を持たなければ読む（github_id の列は材料の
    状態によらず書くため）。
    コミットの集計は状態が ok の月だけ写す（直前の月が読めない月の値は github-summary には
    書くが、表には写さない。設計書 §27.8）。PR の集計がある月は、同じキャッシュ・対応表・
    対象者（subjects）から PR ごとの値も作る（チーム × 月の表の PR の大きさと lead time の
    材料。キャッシュは読み直さない）。
    """
    if loaded is None:
        return adoption.GITHUB_NOT_CONFIGURED
    cache = loaded.cache
    members = (
        loaded.members if loaded.members is not None
        else github_collect.load_github_members(org_input, cfg, month)
    )
    state = adoption.github_data_state(
        configured=True,
        has_cache=cache is not None,
        has_repository_list=cache is not None and cache.repositories is not None,
        has_commits=cache is not None and github_metrics.has_commits(cache),
        previous_readable=loaded.previous_readable,
        lookback_months=cfg["github"]["commit_lookback_months"],
    )
    prs = None
    if loaded.metrics is not None:
        prs = github_metrics.subject_prs(cache, members, cache.repositories, subjects)
    return adoption.GithubMonth(
        state=state,
        members=members,
        metrics=loaded.metrics,
        commits=loaded.commits if state is adoption.GithubData.OK else None,
        cache_complete=None if cache is None else cache.complete,
        prs=prs,
    )


def _otel_month(
    org_input: Path, result: analyze.OrgAnalysisResult, cfg: dict,
    target: otel_collect.OtelTarget | None,
) -> tuple[adoption.OtelMonth, str | None]:
    """doctor と同じ判定から月の材料と、キャッシュを読めない場合の理由を返す。"""
    if target is None:
        return adoption.OTEL_NOT_CONFIGURED, None
    workspaces = [org_input / name for name in result.workspaces] if result.nested else [org_input]
    checked = data_quality.otel_month_check(
        org_input, result.month, cfg, result.org, target, workspaces,
    )
    if not checked.spend_confirmed:
        return adoption.OtelMonth(adoption.OtelData.SPEND_UNCONFIRMED, None, None), None
    if checked.unreadable is not None:
        return adoption.OtelMonth(adoption.OtelData.UNREADABLE, None, None), checked.unreadable
    if checked.cache is None:
        return adoption.OtelMonth(adoption.OtelData.NO_CACHE, None, None), None
    return adoption.OtelMonth(
        adoption.OtelData.OK, otel_metrics.person_usage(checked.cache),
        {user.email: user.status for user in checked.coverage.users},
    ), None


@dataclass(frozen=True)
class AnalyzedMonth:
    """その月の分析結果と、出力に使う人 × 月の材料。

    result はその月を対象月とした分析結果（対象月は呼び出し側が渡した結果そのもの）。
    inputs は同じ月の材料。otel_unreadable は OpenTelemetry のキャッシュを読めなかった
    理由で、読めた月や読まなかった月では None。出力する側で通知文を作るために返す。
    """

    result: analyze.OrgAnalysisResult
    inputs: adoption.MonthInputs
    otel_unreadable: str | None


@dataclass(frozen=True)
class AnalyzedMonths:
    """分析できた各月の材料と、入力の欠けや不整合で分析できなかった月。

    months は月の昇順で、最後は必ず対象月。skipped は飛ばした月と例外の文の組を月の
    昇順で持ち、出力する側が行を作れなかった理由を知らせるために使う。
    """

    months: tuple[AnalyzedMonth, ...]
    skipped: tuple[tuple[str, str], ...]


def analyze_months(
    org_input: Path,
    result: analyze.OrgAnalysisResult,
    cfg: dict,
    *,
    caches: PrCaches | None = None,
    target: GithubMonthLoad | None = None,
) -> AnalyzedMonths:
    """対象月までの月ごとの分析結果と人 × 月の材料を集める。

    月は入力に spend がある月のうち対象月以前（対象月は常に含める）。対象月は分析済みの
    result と github-summary の材料 target を使い回し、過去の月はその月を対象月として
    分析し直す（判定の版に依らない値だけを使うので既定の引数で呼ぶ）。各月の対象者と
    GitHub の集計は、その月の分析結果から決める（その月の github-summary と同じ値になる）。
    管轄外の検知の連続月数には、昇順で作った材料のうち暦で1つ前の月だけを渡す
    （飛ばした月・入力に無い月で連続を途切れさせる）。

    過去の月の分析が入力の欠けや不整合（FileNotFoundError・ValueError）で止まったら、その月を
    飛ばした理由を記録し、残りの月を続ける。過去の月の分析の警告は再掲用に集めない。
    GitHub の材料は caches と target の両方を受け取ったときだけ作る。片方だけでは
    対象月と過去の月で扱いが食い違うのでエラーにする。
    """
    if (caches is None) != (target is None):
        raise ValueError("caches と target は両方を渡すか、両方を省いてください")

    org = result.org
    months = sorted(
        {m for m in ingest.discover_org_months(org_input) if m <= result.month}
        | {result.month}
    )
    analyzed: list[AnalyzedMonth] = []
    skipped: list[tuple[str, str]] = []
    otel_target = otel_collect.gated_orgs(cfg).get(org)
    for month in months:
        if month == result.month:
            month_result, loaded = result, target
        else:
            try:
                month_result = analyze.analyze_org(org_input, month, cfg, org)
            except (FileNotFoundError, ValueError) as exc:
                skipped.append((month, str(exc)))
                continue
        subjects = github_subjects(month_result)
        if month != result.month:
            loaded = None if caches is None else load_github_month(
                org_input, month, cfg, caches, subjects
            )
        github = github_month(org_input, month, cfg, loaded, subjects)
        otel, unreadable = _otel_month(org_input, month_result, cfg, otel_target)
        previous = (
            analyzed[-1].inputs
            if analyzed and analyzed[-1].inputs.month == calendar_months.previous_month(month)
            else None
        )
        inputs = adoption.month_inputs(
            month_result, github, otel=otel,
            outside_org_min_lines=cfg["adoption"]["outside_org_min_lines"], previous=previous,
        )
        analyzed.append(AnalyzedMonth(month_result, inputs, unreadable))

    return AnalyzedMonths(tuple(analyzed), tuple(skipped))
