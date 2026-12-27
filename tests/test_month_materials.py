"""月ごとの分析結果とキャッシュの材料を、出力の前にそろえる処理のテスト。"""

from collections import Counter

import pytest

from seat_analyzer import adoption, analyze, github_collect, month_materials
from seat_analyzer.config import load_config

from .conftest import spend_row
from .test_cli import (
    GH_ORG,
    _adoption_config,
    _adoption_otel_cache,
    _ann_pr,
    _mapping,
    _otel_cli_config,
    _three_months,
    _write_pr_cache,
)

ORG = "org-a"
MONTHS = ("2026-04", "2026-05", "2026-06")
TARGET = MONTHS[-1]


@pytest.fixture
def org_input(make_input):
    """3か月の spend とシート・GitHub ID の一覧を持つ組織。"""
    return _three_months(make_input) / ORG


@pytest.fixture
def github_cfg(tmp_path):
    """GitHub を設定し、コミットの重複除外に直前の1か月を読む設定。"""
    return load_config(_adoption_config(tmp_path, github={ORG: GH_ORG}, lookback=1))


def _caches(org_input):
    """この組織の PR キャッシュを共有して読む。"""
    return month_materials.PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, GH_ORG)


def _load_target(org_input, result, cfg, caches):
    """対象月の材料を、分析結果の対象者で集計する。"""
    return month_materials.load_github_month(
        org_input, result.month, cfg, caches, month_materials.github_subjects(result),
    )


def test_analyze_months_orders_months_and_reuses_target(make_input, org_input, monkeypatch):
    """対象月までを昇順に並べ、対象月の分析結果をそのまま使う。"""
    make_input({"2026-07": [spend_row("ann@x.jp", 5.0)]}, org=ORG)
    cfg = load_config()
    analyze_org = analyze.analyze_org
    result = analyze_org(org_input, TARGET, cfg, ORG)
    calls = []

    def record_call(*args, **kwargs):
        calls.append(args[1])
        assert not kwargs
        return analyze_org(*args, **kwargs)

    monkeypatch.setattr(analyze, "analyze_org", record_call)
    analyzed = month_materials.analyze_months(org_input, result, cfg)
    assert tuple(month.inputs.month for month in analyzed.months) == MONTHS
    assert tuple(month.result.month for month in analyzed.months) == MONTHS
    assert analyzed.months[-1].result is result
    assert calls == list(MONTHS[:-1])


@pytest.mark.parametrize(
    "error_type", [FileNotFoundError, ValueError, PermissionError, RuntimeError],
)
def test_analyze_months_skips_only_input_errors(org_input, monkeypatch, error_type):
    """分析の欠けと不整合は理由を記録して次の月へ進み、読み取りの拒否など他の例外は伝える。"""
    cfg = load_config()
    analyze_org = analyze.analyze_org
    result = analyze_org(org_input, TARGET, cfg, ORG)
    error = error_type("過去の入力を分析できません")

    def fail_in_may(directory, month, *args):
        if month == "2026-05":
            raise error
        return analyze_org(directory, month, *args)

    monkeypatch.setattr(analyze, "analyze_org", fail_in_may)
    if error_type in (PermissionError, RuntimeError):
        with pytest.raises(error_type) as exc:
            month_materials.analyze_months(org_input, result, cfg)
        assert exc.value is error
    else:
        analyzed = month_materials.analyze_months(org_input, result, cfg)
        assert analyzed.skipped == (("2026-05", str(error)),)
        assert [month.inputs.month for month in analyzed.months] == ["2026-04", TARGET]


def test_analyze_months_keeps_every_skipped_month_in_order(org_input, monkeypatch):
    """飛ばす月が続いても、それぞれの理由を月の昇順ですべて返す。"""
    cfg = load_config()
    result = analyze.analyze_org(org_input, TARGET, cfg, ORG)
    errors = {
        "2026-04": FileNotFoundError("入力がありません"),
        "2026-05": ValueError("入力が食い違っています"),
    }

    def fail_in_past_months(directory, month, *args):
        raise errors[month]

    monkeypatch.setattr(analyze, "analyze_org", fail_in_past_months)
    analyzed = month_materials.analyze_months(org_input, result, cfg)
    assert analyzed.skipped == (
        ("2026-04", "入力がありません"), ("2026-05", "入力が食い違っています"),
    )
    assert [month.inputs.month for month in analyzed.months] == [TARGET]


def test_analyze_months_propagates_damaged_past_pr_cache(org_input, github_cfg):
    """対象月の重複除外より前にある壊れた PR キャッシュの月も、黙って飛ばさない。"""
    damaged = _write_pr_cache(org_input.parent, month="2026-04", text="{")
    for month in MONTHS[1:]:
        _write_pr_cache(org_input.parent, month=month, entries=[_ann_pr(month, 1, "a" * 40)])
    result = analyze.analyze_org(org_input, TARGET, github_cfg, ORG)
    caches = _caches(org_input)
    target = _load_target(org_input, result, github_cfg, caches)

    with pytest.raises(ValueError, match=damaged.stem):
        month_materials.analyze_months(org_input, result, github_cfg, caches=caches, target=target)


def test_analyze_months_without_github_materials_does_not_read_github(
    org_input, github_cfg, monkeypatch,
):
    """設定やキャッシュがあっても、GitHub の材料を渡さなければ一切読まない。"""
    _write_pr_cache(org_input.parent, entries=[_ann_pr(TARGET, 1, "a" * 40)])
    result = analyze.analyze_org(org_input, TARGET, github_cfg, ORG)

    def unexpected(*args):
        pytest.fail("GitHub の材料を読んだ")

    monkeypatch.setattr(github_collect, "load_pr_cache", unexpected)
    monkeypatch.setattr(github_collect, "load_github_members", unexpected)
    analyzed = month_materials.analyze_months(org_input, result, github_cfg)
    assert tuple(month.inputs.month for month in analyzed.months) == MONTHS
    assert all(
        month.inputs.github_data is adoption.GithubData.NOT_CONFIGURED
        for month in analyzed.months
    )


@pytest.mark.parametrize("only", ["caches", "target"])
def test_analyze_months_requires_both_github_arguments(org_input, github_cfg, only):
    """対象月と過去の月の片方にだけ GitHub の材料がある呼び出しは拒む。"""
    result = analyze.analyze_org(org_input, TARGET, github_cfg, ORG)
    args = {"caches": _caches(org_input), "target": month_materials.GithubMonthLoad()}
    with pytest.raises(ValueError, match="caches と target"):
        month_materials.analyze_months(org_input, result, github_cfg, **{only: args[only]})


def test_analyze_months_reads_pr_cache_and_members_once_per_month(
    org_input, github_cfg, monkeypatch,
):
    """対象月の材料と過去の集計が重複除外で同じ月を使っても、月に1回だけ読む。"""
    for month, digit in zip(MONTHS, "abc", strict=True):
        _write_pr_cache(org_input.parent, month=month, entries=[_ann_pr(month, 1, digit * 40)])
    result = analyze.analyze_org(org_input, TARGET, github_cfg, ORG)
    read_cache = github_collect.load_pr_cache
    read_members = github_collect.load_github_members
    cache_reads = Counter()
    member_reads = Counter()

    def record_cache(directory, month, github_org):
        cache_reads[month] += 1
        return read_cache(directory, month, github_org)

    def record_members(directory, cfg, month):
        member_reads[month] += 1
        return read_members(directory, cfg, month)

    monkeypatch.setattr(github_collect, "load_pr_cache", record_cache)
    monkeypatch.setattr(github_collect, "load_github_members", record_members)
    caches = _caches(org_input)
    target = _load_target(org_input, result, github_cfg, caches)
    month_materials.analyze_months(org_input, result, github_cfg, caches=caches, target=target)
    assert cache_reads == Counter(MONTHS)
    assert member_reads == Counter(MONTHS)


def test_load_github_month_attributes_prs_and_commits_with_supplied_members(
    org_input, github_cfg, monkeypatch,
):
    """渡した対応表なら対象月の帰属、省けばその月の日付つき対応表での帰属になる。"""
    past = "2026-05"
    for month, email in ((past, "ben@x.jp"), (TARGET, "ann@x.jp")):
        (org_input / f"members-info-{month}-02.csv").write_text(
            f"email,GitHub ID\n{email},ann-dev\n", encoding="utf-8", newline="\n",
        )
    _write_pr_cache(org_input.parent, month=past, entries=[_ann_pr(past, 1, "a" * 40)])
    read_members = github_collect.load_github_members
    members = read_members(org_input, github_cfg, TARGET)
    reads = []

    def record_members(directory, cfg, month):
        reads.append(month)
        return read_members(directory, cfg, month)

    monkeypatch.setattr(github_collect, "load_github_members", record_members)
    inputs = org_input, past, github_cfg, _caches(org_input), frozenset({"ann@x.jp", "ben@x.jp"})
    fixed = month_materials.load_github_month(*inputs, members=members)
    assert reads == []
    assert fixed.members is members
    historical = month_materials.load_github_month(*inputs)
    assert reads == [past]
    assert historical.members.source == "members-info-2026-05-02.csv"
    for loaded, email in ((fixed, "ann@x.jp"), (historical, "ben@x.jp")):
        assert [(user.email, user.merged_pr_count) for user in loaded.metrics.users] == [(email, 1)]
        assert [(u.email, u.totals.commit_count) for u in loaded.commits.users] == [(email, 1)]


@pytest.mark.parametrize(
    ("write_cache", "state"),
    [(False, adoption.GithubData.NO_CACHE), (True, adoption.GithubData.NO_REPOSITORY_LIST)],
)
def test_github_month_reads_members_lazily_without_cache_or_repositories(
    org_input, github_cfg, monkeypatch, write_cache, state,
):
    """集計の無い月でも渡した対応表を使い、省いたときだけ表の材料を作る段階で読む。"""
    month = "2026-05"
    if write_cache:
        _write_pr_cache(
            org_input.parent, month=month, repositories=None, entries=[_ann_pr(month, 1, "a" * 40)],
        )
    read_members = github_collect.load_github_members
    members = read_members(org_input, github_cfg, TARGET)
    reads = []

    def record_members(directory, cfg, month):
        reads.append(month)
        return read_members(directory, cfg, month)

    monkeypatch.setattr(github_collect, "load_github_members", record_members)
    subjects = frozenset({"ann@x.jp"})
    args = org_input, month, github_cfg
    caches = _caches(org_input)
    fixed = month_materials.load_github_month(*args, caches, subjects, members=members)
    assert fixed.members is members
    fixed_github = month_materials.github_month(*args, fixed, subjects)
    assert fixed_github.state is state
    assert fixed_github.members is members
    assert reads == []

    historical = month_materials.load_github_month(*args, caches, subjects)
    assert historical.members is None
    assert reads == []
    assert month_materials.github_month(*args, historical, subjects).state is state
    assert reads == [month]


def test_load_github_month_counts_supplied_subject_without_a_seat(org_input, github_cfg):
    """その月にシートを持たない人でも、渡した対象者なら PR とコミットを数える。"""
    _mapping(org_input.parent, ORG, ("uma@x.jp,ann-dev",))
    for month, digit in zip(MONTHS[1:], "ab", strict=True):
        _write_pr_cache(org_input.parent, month=month, entries=[_ann_pr(month, 1, digit * 40)])
    result = analyze.analyze_org(org_input, TARGET, github_cfg, ORG)
    email = "uma@x.jp"
    assert email not in month_materials.github_subjects(result)

    subjects = frozenset({email})
    args = org_input, TARGET, github_cfg
    loaded = month_materials.load_github_month(*args, _caches(org_input), subjects)
    github = month_materials.github_month(*args, loaded, subjects)
    assert [(user.email, user.merged_pr_count) for user in github.metrics.users] == [(email, 1)]
    assert [(u.email, u.totals.commit_count) for u in github.commits.users] == [(email, 1)]
    assert [pr.email for pr in github.prs] == [email]


def test_analyze_months_returns_only_unreadable_otel_reasons(org_input, tmp_path):
    """OpenTelemetry の読み取り理由は壊れた月だけに入り、読めた月と不在の月は None。"""
    _adoption_otel_cache(org_input.parent, "2026-04")
    damaged = _adoption_otel_cache(org_input.parent, "2026-05", damaged=True)
    cfg = load_config(_otel_cli_config(tmp_path))
    result = analyze.analyze_org(org_input, TARGET, cfg, ORG)
    april, may, june = month_materials.analyze_months(org_input, result, cfg).months
    assert april.inputs.otel_data is adoption.OtelData.OK
    assert april.otel_unreadable is None
    assert may.inputs.otel_data is adoption.OtelData.UNREADABLE
    assert damaged.name in may.otel_unreadable
    assert june.inputs.otel_data is adoption.OtelData.NO_CACHE
    assert june.otel_unreadable is None
