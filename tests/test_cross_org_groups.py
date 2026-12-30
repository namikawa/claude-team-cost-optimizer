"""組織横断の集まりと PR の材料・値を、入力から組み立てて検査する。"""

import csv
import json
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from fractions import Fraction

import pytest

from seat_analyzer import (
    adoption,
    analyze,
    calendar_months,
    cross_org,
    github_collect,
    month_materials,
)
from seat_analyzer.cross_org import (
    Check,
    Group,
    Issue,
    Judgment,
    Material,
    MissingMaterial,
    MonthValue,
    PeriodValue,
    PrDetails,
    Reason,
)

from .conftest import SPEND_HEADER, spend_row
from .test_cli import GH_ORG, _commit_entry, _pr_entry, _write_pr_cache

_TARGET = "2025-09"
_EARLY = ("2025-01", "2025-03")
_RECENT = ("2025-07", "2025-08", _TARGET)
_MONTHS = calendar_months.month_range(_EARLY[0], _TARGET)
_LOOKBACK = ("2024-10", "2024-11", "2024-12")
_AFFECTS = ("compared", "prs", "lines", "primary_requests")
_SEAT_AFFECTS = ("seats", "requests", "requests_per_seat", *_AFFECTS)
_TEAM = adoption.GroupScope.TEAM
_DEPARTMENT = adoption.GroupScope.DEPARTMENT
_ORGANIZATION = adoption.GroupScope.ORGANIZATION


def write_members_info(input_dir, org, rows, *, date=None):
    """所属・職種・GitHub ID の列を持つ合成の members-info を置く。"""
    filename = "members-info.csv" if date is None else f"members-info-{date}.csv"
    path = input_dir / org / filename
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("email", "department", "team", "role", "GitHub ID"))
        writer.writerows(rows)
    return path


def write_month_prs(input_dir, month, counts, *, org="org-a", **kwargs):
    """login ごとの件数に対応する、作成・マージ日時が月内のキャッシュを置く。"""
    entries = []
    for login, count in counts.items():
        for _ in range(count):
            entry = _pr_entry(number=len(entries) + 1, login=login, merged=f"{month}-03T12:00:00Z")
            entries.append(dict(entry, created_at=f"{month}-01T00:00:00Z"))
    return _write_pr_cache(input_dir, month=month, entries=entries, org=org, **kwargs)


def _person(index, department="", team="", role="エンジニア"):
    return f"person-{index}@x.jp", department, team, role, f"login-{index}"


_PEOPLE = tuple(_person(index, "開発部", "Nebula-AI") for index in range(1, 4))


def _set_org(cfg, org="org-a", *, early=_EARLY, configured=True, nested=False):
    entry = {"cross_org": {"early": list(early)}}
    if configured:
        entry["github_org"] = GH_ORG
    if nested:
        entry["workspaces"] = {"main": {"primary": True}, "second": {"primary": False}}
    cfg["organizations"][org] = entry


def _write_seats(make_input, people, months, *, org="org-a", workspace=None):
    spend = [spend_row(person[0], 1.0) for person in people]
    members = [f"{person[0]},Standard" for person in people]
    for month in months:
        input_dir = make_input({month: spend}, members, month, org=org, workspace=workspace)
    return input_dir


def _write_caches(input_dir, people, *, org="org-a", changes=None, missing=()):
    changes = changes or {}
    baseline = {person[4]: 1 for person in people if person[4] not in ("", "なし")}
    for month in (*_LOOKBACK, *_MONTHS):
        if month not in missing:
            write_month_prs(
                input_dir, month, changes.get(month, baseline if month == _MONTHS[0] else {}),
                org=org,
            )


def _fail_analysis(monkeypatch, month):
    original = analyze.analyze_org

    def fail_month(directory, target, config, org):
        if target == month:
            raise ValueError("合成の分析エラー")
        return original(directory, target, config, org)

    monkeypatch.setattr(analyze, "analyze_org", fail_month)


def _build(cfg, input_dir, *names):
    return cross_org.build(((name, input_dir / name) for name in names or ("org-a",)), _TARGET, cfg)


@pytest.fixture
def comparable(make_input, cfg):
    """3人の同じチームと、すべての PR の材料がそろった組織。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _RECENT)
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE, changes={_TARGET: {"login-1": 3}})
    return input_dir


def test_group_memberships(make_input, cfg):
    """兼務・重複・同名・チームの有無を部署ごとに扱い、下限未満の集まりを除く。"""
    people = (
        _person(1, "開発部", "Nebula-AI; 同名；Nebula-AI"),
        _person(2, "開発部", "Nebula-AI；同名"),
        _person(3, "開発部", "Nebula-AI; 同名"),
        _person(4, "開発部; 同名；同名"),
        _person(5, "同名"),
        _person(6, "同名"),
        _person(7, "開発部"),
        _person(8, "小規模部", "小規模"),
        _person(9, "小規模部", "小規模"),
        _person(10, "小規模部"),
        _person(11, "小規模部"),
        _person(12, "小規模部"),
        _person(13),
    )
    input_dir = _write_seats(make_input, people, (_TARGET,))
    write_members_info(input_dir, "org-a", people)
    assert [(g.scope, g.name, g.people) for g in _build(cfg, input_dir).data.groups] == [
        (_DEPARTMENT, "同名", 3), (_TEAM, "Nebula-AI", 3), (_TEAM, "同名", 3),
    ]


@pytest.mark.parametrize("size", [2, 3])
def test_group_organization_fallback(make_input, cfg, size):
    """所属が全員未記入のときは、下限を満たす組織全体を1つだけ作る。"""
    input_dir = _write_seats(make_input, _PEOPLE[:size], (_TARGET,))
    expected = [(_ORGANIZATION, "", 3)] if size == 3 else []
    assert [(g.scope, g.name, g.people) for g in _build(cfg, input_dir).data.groups] == expected


def test_small_groups_do_not_fall_back_to_organization(make_input, cfg):
    """下限未満の集まりをすべて除いた後で、組織全体の集まりに戻さない。"""
    people = (*_PEOPLE[:2], _person(3, "小規模部"))
    input_dir = _write_seats(make_input, people, (_TARGET,))
    write_members_info(input_dir, "org-a", people)
    assert _build(cfg, input_dir).data.groups == ()


def test_compared_people(make_input, cfg):
    """対象職種・login、直近の在席、早い時期の最初の2か月の件数で人を選ぶ。"""
    roles = (" QA ", "QA", "測定職", "qa", "QA 補助", "QA", "QA", "QA", "QA", "QA")
    people = [
        _person(index, team="Nebula-AI", role=role) for index, role in enumerate(roles, 1)
    ]
    people[8] = (*people[8][:4], "なし")
    people[9] = (*people[9][:4], "")
    _set_org(cfg, nested=True)
    for month in _RECENT:
        main = [person for person in people if person is not people[6]]
        if month == "2025-08":
            main.remove(people[5])
        if month == "2025-07":
            main.append(people[6])
        input_dir = _write_seats(make_input, main, (month,), workspace="main")
        second = (people[0],) if month == "2025-07" else (people[0], people[6])
        _write_seats(make_input, second, (month,), workspace="second")
    write_members_info(input_dir, "org-a", people)
    changes = {
        "2025-01": {people[i][4]: 1 for i in (0, 2, 3, 4, 5, 6)},
        "2025-02": {"login-2": 1},
        "2025-03": {"login-8": 1},
        _TARGET: {person[4]: index for index, person in enumerate(people[:8], 1)},
    }
    _write_caches(input_dir, people, changes=changes)
    before, = _build(cfg, input_dir).data.groups
    assert (before.people, before.compared, before.prs.months[-1].total) == (10, 3, 10)
    cfg["cross_org"]["roles"] = [" 測定職 ", "QA"]
    after, = _build(cfg, input_dir).data.groups
    assert (after.compared, after.prs.months[-1].total) == (4, 13)


def test_target_members_info_applies_to_older_prs(make_input, cfg, monkeypatch):
    """支出が始まる前も、対象月に訂正した login と異動後の所属で集計する。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _RECENT)
    previous = [(*person[:2], "旧チーム", person[3], f"old-{person[4]}") for person in _PEOPLE]
    write_members_info(input_dir, "org-a", previous, date="2025-07-31")
    write_members_info(input_dir, "org-a", _PEOPLE, date="2025-09-30")
    _write_caches(input_dir, _PEOPLE)
    original = github_collect.load_github_members
    read = []

    def record_members(directory, config, month):
        read.append(month)
        return original(directory, config, month)

    monkeypatch.setattr(github_collect, "load_github_members", record_members)
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert built.data.organizations[0].months[0].month == "2025-07"
    assert (group.name, group.compared, group.prs.months[0].total) == ("Nebula-AI", 3, 3)
    assert group.prs.early.total == 3
    assert read == [_TARGET]


@pytest.mark.parametrize(("configured", "early", "record", "missing", "reason", "compared"), [
    pytest.param(False, (), "paired", False, Reason.GITHUB_NOT_CONFIGURED, None, id="github-first"),
    pytest.param(True, (), "split", False, Reason.NO_ROLE_OR_GITHUB_ID, None, id="pair-first"),
    pytest.param(True, (), "paired", True, Reason.EARLY_NOT_SET, None, id="no-early"),
    pytest.param(
        True, ("2025-06", "2025-07"), "paired", True, Reason.EARLY_OVERLAPS_RECENT, None,
        id="one-overlap",
    ),
    pytest.param(True, _EARLY, "none", False, Reason.TOO_FEW_PEOPLE, 0, id="none-is-documented"),
    pytest.param(True, _EARLY, "none", True, Reason.MISSING_MATERIAL, None, id="missing-first"),
])
def test_group_reason_precedence(make_input, cfg, configured, early, record, missing,
                                 reason, compared):
    """適用できない理由が重なっても、指定の順で最初の理由だけを残す。"""
    _set_org(cfg, configured=configured, early=early)
    people = _PEOPLE
    if record == "split":
        people = ((*people[0][:4], ""), (*people[1][:3], " ", people[1][4]),
                  (*people[2][:3], "QA", "invalid login"))
    elif record == "none":
        people = tuple((*person[:4], "なし") for person in people)
    input_dir = _write_seats(make_input, people, _RECENT)
    write_members_info(input_dir, "org-a", people)
    _write_caches(input_dir, people, missing=(_TARGET,) if missing else ())
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert group.reason is reason
    assert (group.table, group.compared, group.prs) == ("other", compared, None)
    assert group.missing == (
        (MissingMaterial(_TARGET, Material.GITHUB),) if reason is Reason.MISSING_MATERIAL else ()
    )
    assert all(issue.reason is not reason for issue in built.data.issues)


@pytest.mark.parametrize("month", ["2025-01", _TARGET])
@pytest.mark.parametrize(("problem", "reason"), [
    ("absent", Reason.NO_CACHE), ("no-list", Reason.NO_REPOSITORY_LIST),
    ("incomplete", Reason.INCOMPLETE_CACHE), ("no-list-and-incomplete", Reason.NO_REPOSITORY_LIST),
])
def test_required_github_material(comparable, cfg, month, problem, reason):
    """早い時期と直近の控えの欠けを区別し、集まりと注意の両方に残す。"""
    counts = {"login-1": 3, "login-2": 3, "login-3": 3}
    if problem == "absent":
        _write_pr_cache(comparable, month=month, entries=[]).unlink()
    else:
        kwargs = {"repositories": None} if "no-list" in problem else {}
        write_month_prs(comparable, month, counts, complete="incomplete" not in problem, **kwargs)
    built = _build(cfg, comparable)
    group, = built.data.groups
    assert group.reason is Reason.MISSING_MATERIAL
    assert group.missing == (MissingMaterial(month, Material.GITHUB),)
    assert built.data.issues == (Issue(month, "org-a", None, Material.GITHUB, _AFFECTS, reason),)


@pytest.mark.parametrize(("problem", "material", "reason"), [
    ("spend", Material.SPEND, Reason.NO_SPEND),
    ("analysis", Material.ANALYSIS, Reason.ANALYSIS_FAILED),
])
def test_required_seat_material(comparable, cfg, monkeypatch, problem, material, reason):
    """直近の欠けた在席は材料不足とし、既存の注意の影響欄を広げる。"""
    month = "2025-08"
    if problem == "spend":
        (comparable / "org-a" / "spend" / f"spend_{month}.csv").unlink()
    else:
        _fail_analysis(monkeypatch, month)
    built = _build(cfg, comparable)
    group, = built.data.groups
    assert group.reason is Reason.MISSING_MATERIAL
    assert group.missing == (MissingMaterial(month, material),)
    assert built.data.issues == (Issue(month, "org-a", None, material, _SEAT_AFFECTS, reason),)


def test_spend_gap_before_recent_keeps_comparison(make_input, cfg):
    """直近より前の月の支出の欠けは、席と使う量に影響し、PR の比較は続く。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[4:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE)
    month = "2025-06"
    (input_dir / "org-a" / "spend" / f"spend_{month}.csv").unlink()
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert group.table == "main"
    assert built.data.issues == (
        Issue(month, "org-a", None, Material.SPEND, _REQUEST_AFFECTS, Reason.NO_SPEND),
    )


def test_required_seat_material_across_workspaces(make_input, cfg):
    """同じ月の支出の欠けはスペース別に注意し、比較に足りない材料は1件にまとめる。"""
    _set_org(cfg, nested=True)
    input_dir = _write_seats(make_input, _PEOPLE, _RECENT, workspace="main")
    _write_seats(make_input, _PEOPLE, (_RECENT[0], _TARGET), workspace="second")
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE)
    spend = input_dir / "org-a" / "main" / "spend"
    (spend / "spend_2025-08.csv").rename(spend / "spend_2025-08-01_to_2025-08-25.csv")
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert group.missing == (MissingMaterial("2025-08", Material.SPEND),)
    assert built.data.issues == (
        Issue("2025-08", "org-a", "main", Material.SPEND, _SEAT_AFFECTS, Reason.PARTIAL_SPEND),
        Issue("2025-08", "org-a", "second", Material.SPEND, _SEAT_AFFECTS, Reason.NO_SPEND),
    )


@pytest.mark.parametrize("github_missing", [False, True])
def test_required_seats_before_spend_starts(make_input, cfg, github_missing):
    """支出開始前の直近月に、存在しない支出の注意を足さず GitHub の欠けは知らせる。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _RECENT[1:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    month = "2025-07"
    _write_caches(input_dir, _PEOPLE, missing=(month,) if github_missing else ())
    built = _build(cfg, input_dir)
    group, = built.data.groups
    additional = (MissingMaterial(month, Material.GITHUB),) if github_missing else ()
    assert group.missing == (MissingMaterial(month, Material.SPEND), *additional)
    assert built.data.issues == (
        (Issue(month, "org-a", None, Material.GITHUB, _AFFECTS, Reason.NO_CACHE),)
        if github_missing else ()
    )


@pytest.mark.parametrize("seat_state", ["zero", "unknown-requests", "distant-members"])
def test_existing_seats_are_observed(comparable, cfg, seat_state):
    """0席や回数不明、月末から離れた一覧でも在席を確認できる。"""
    org_input = comparable / "org-a"
    month = "2025-08"
    members = org_input / "members" / f"members_{month}.csv"
    if seat_state == "zero":
        members.write_text("Email,Seat Type\n" + "\n".join(
            f"{person[0]},Unassigned" for person in _PEOPLE
        ) + "\n", encoding="utf-8", newline="\n")
    elif seat_state == "unknown-requests":
        rows = []
        for person in _PEOPLE:
            fields = dict(zip(SPEND_HEADER.split(","), spend_row(person[0], 1.0).split(","),
                              strict=True))
            fields["Request Count"] = ""
            rows.append(",".join(fields.values()))
        (org_input / "spend" / f"spend_{month}.csv").write_text(
            "\n".join((SPEND_HEADER, *rows, "")), encoding="utf-8", newline="\n",
        )
    else:
        members.unlink()
        (members.parent / "members_2025-09.csv").rename(
            members.with_name("members_2025-09-30.csv")
        )
    built = _build(cfg, comparable)
    group, = built.data.groups
    assert group.missing == ()
    if seat_state == "zero":
        assert (group.compared, group.reason) == (0, Reason.TOO_FEW_PEOPLE)
    else:
        assert (group.compared, group.reason) == (3, None)
        issues = [issue for issue in built.data.issues if issue.month == month]
        if seat_state == "unknown-requests":
            assert issues == [
                Issue(month, "org-a", None, Material.SPEND, ("requests", "requests_per_seat"),
                      Reason.UNKNOWN_REQUESTS),
                Issue(month, "org-a", None, Material.SPEND, ("primary_requests",),
                      Reason.UNKNOWN_REQUESTS),
            ]
        else:
            issue, = issues
            assert issue.reason is Reason.DISTANT_MEMBERS
            assert "compared" not in issue.affects


@pytest.mark.parametrize(("missing", "reason"), [
    ("2025-05", Reason.NO_CACHE), ("2025-04", Reason.NO_CACHE),
    ("2025-05", Reason.INCOMPLETE_CACHE),
])
def test_gap_outside_comparison_periods(make_input, cfg, missing, reason):
    """前の期間かその外だけが欠けても、早い時期と直近の比較は続く。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[4:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE, missing=(missing,))
    if reason is Reason.INCOMPLETE_CACHE:
        shared = _line_commit("2025-05", 1, 700, oid="a" * 40)
        _write_pr_cache(
            input_dir, month=missing, complete=False, entries=[
                _sample_pr(missing, 1, commits=[shared]),
            ],
        )
        _write_pr_cache(input_dir, month="2025-06", entries=[
            _sample_pr("2025-06", 1, commits=[shared, _line_commit("2025-06", 1, 90)]),
        ])
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert group.table == "main"
    missing_value = MonthValue(missing, None, None, None, reason=reason)
    assert group.prs.months[_MONTHS.index(missing)] == missing_value
    assert group.lines.months[_MONTHS.index(missing)] == missing_value
    if missing == "2025-04":
        assert group.prs.previous == PeriodValue(("2025-05", "2025-06"), 0, 0, 0)
    else:
        assert group.prs.previous == PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
        assert group.prs.previous_details.reason is Reason.MISSING_MATERIAL
    next_month, *later = _MONTHS[_MONTHS.index(missing) + 1:_MONTHS.index(missing) + 4]
    expected = [Issue(missing, "org-a", None, Material.GITHUB, ("prs", "lines"), reason)]
    if reason is Reason.NO_CACHE:
        expected.append(_line_issue(next_month, Reason.NO_PREVIOUS_MONTH))
    else:
        later.insert(0, next_month)
    expected.extend(_line_issue(month, Reason.INCOMPLETE_LOOKBACK, missing) for month in later)
    assert built.data.issues == tuple(expected)
    if missing == "2025-04":
        assert group.lines.previous == PeriodValue(("2025-06",), 0, 0, 0)
    elif reason is Reason.NO_CACHE:
        assert group.lines.previous == PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
    else:
        assert group.lines.previous == PeriodValue(("2025-06",), 90, 0, 30)


def test_gap_in_early_and_previous_periods(make_input, cfg):
    """前の期間に含まれる月でも、早い時期の件数が無ければ比べられない。"""
    _set_org(cfg, early=("2025-05", "2025-06"))
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[3:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    missing = "2025-05"
    _write_caches(input_dir, _PEOPLE, missing=(missing,))
    built = _build(cfg, input_dir)
    group, = built.data.groups
    assert group.reason is Reason.MISSING_MATERIAL
    assert group.missing == (MissingMaterial(missing, Material.GITHUB),)
    assert built.data.issues == (
        Issue(missing, "org-a", None, Material.GITHUB, _AFFECTS, Reason.NO_CACHE),
    )


def test_complete_pr_months_without_commits_or_previous_cache(comparable, cfg):
    """形式1、前月の控え無し、完了した0件は件数があり、本当の欠けと区別する。"""
    write_month_prs(comparable, "2025-02", {"login-1": 1}, schema=1)
    _write_pr_cache(comparable, month="2025-04", entries=[]).unlink()
    write_month_prs(comparable, "2025-05", {"login-1": 4})
    group, = _build(cfg, comparable).data.groups
    assert group.prs.months[:6] == (
        MonthValue("2025-01", 3, 1, 1, 3), MonthValue("2025-02", 1, 0, 1 / 3, 0),
        MonthValue("2025-03", 0, 0, 0, 0),
        MonthValue("2025-04", None, None, None, reason=Reason.NO_CACHE),
        MonthValue("2025-05", 4, 0, 4 / 3, 0), MonthValue("2025-06", 0, 0, 0, 0),
    )


@pytest.mark.parametrize(("early_end", "start", "previous_months", "previous_reason"), [
    ("2025-02", "2025-05", ("2025-05", "2025-06"), None),
    ("2025-04", "2025-06", ("2025-06",), None),
    ("2025-04", "2025-07", (), Reason.BEFORE_USAGE_START),
])
def test_group_pr_values(make_input, cfg, early_end, start, previous_months, previous_reason):
    """偶数人の中央値と平均、起点で短くなる前の期間を人ごとの月平均から求める。"""
    people = (*_PEOPLE, _person(4, "開発部", "Nebula-AI"))
    _set_org(cfg, early=(_EARLY[0], early_end))
    input_dir = _write_seats(make_input, people, _MONTHS[_MONTHS.index(start):])
    write_members_info(input_dir, "org-a", people)
    logins = tuple(person[4] for person in people)
    changes = {
        "2025-01": dict(zip(logins, (1, 2, 4, 9), strict=True)),
        "2025-06": dict(zip(logins, (1, 2, 4, 9), strict=True)),
        "2025-07": dict(zip(logins, (0, 4, 10, 22), strict=True)),
        _TARGET: dict(zip(logins, (9, 8, 2, 5), strict=True)),
    }
    _write_caches(input_dir, people, changes=changes)
    built = _build(cfg, input_dir)
    group, = built.data.groups
    early = calendar_months.month_range(_EARLY[0], early_end)
    assert group.prs.early == PeriodValue(early, 16, 3 / len(early), 4 / len(early))
    assert group.prs.recent == PeriodValue(_RECENT, 60, 4, 5)
    assert group.prs.months[-1] == MonthValue(
        _TARGET, 24, 6.5, 6, float(Fraction(13 * 23 * len(early), 6 * 22)),
    )
    previous = (
        PeriodValue(previous_months, 16, 3 / len(previous_months), 4 / len(previous_months))
        if previous_months else PeriodValue((), None, None, None, previous_reason)
    )
    assert group.prs.previous == previous
    assert group.prs.previous.reason is built.data.organizations[0].periods.previous.reason


def test_counting_starts_at_previous_when_earlier(make_input, cfg):
    """前の初月が早い時期の初月より前なら、その月から PR を数える。"""
    _set_org(cfg, early=("2025-05", "2025-06"))
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[3:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE, changes={
        "2025-04": {"login-1": 5}, "2025-05": {person[4]: 2 for person in _PEOPLE},
    })
    group, = _build(cfg, input_dir).data.groups
    assert group.prs.months[0] == MonthValue("2025-04", 5, 0, 5 / 3, 0)
    assert group.prs.previous.months == ("2025-04", "2025-05", "2025-06")
    assert group.prs.previous.total == 11


@pytest.mark.parametrize("problem", ["broken-cache", "wrong-org", "wrong-month", "duplicate-login"])
def test_invalid_pr_input_stops(comparable, cfg, problem):
    """読んだキャッシュや対象月の対応表の誤りには集計の組織名が付く。"""
    if problem == "broken-cache":
        _write_pr_cache(comparable, month="2025-01", text="{")
    elif problem == "wrong-org":
        _write_pr_cache(comparable, month="2025-01", entries=[], github_org="example-other")
    elif problem == "wrong-month":
        path = _write_pr_cache(comparable, month="2025-01", entries=[])
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(dict(data, month="2025-02")), encoding="utf-8", newline="\n")
    else:
        write_members_info(comparable, "org-a", (*_PEOPLE, (*_person(4)[:4], _PEOPLE[0][4])))
    with pytest.raises(ValueError, match=r"^org-a: "):
        _build(cfg, comparable)


@pytest.mark.parametrize("early", [(), ("2025-06", "2025-07")])
def test_noncomparable_period_does_not_read_cache(comparable, cfg, early):
    """早い時期が未指定か直近と重なる組織では、壊れたキャッシュを読まない。"""
    _set_org(cfg, early=early)
    _write_pr_cache(comparable, month=_TARGET, text="{")
    group, = _build(cfg, comparable).data.groups
    expected = Reason.EARLY_OVERLAPS_RECENT if early else Reason.EARLY_NOT_SET
    assert group.reason is expected


@pytest.mark.parametrize("problem", ["mapping", "cache", "both"])
def test_excluded_organization_does_not_read_github(comparable, cfg, problem):
    """対象月の支出が無い組織では、壊れた対応表とキャッシュを読まない。"""
    if problem in ("mapping", "both"):
        write_members_info(comparable, "org-a", (*_PEOPLE, _PEOPLE[0]))
    if problem in ("cache", "both"):
        _write_pr_cache(comparable, month=_TARGET, text="{")
    (comparable / "org-a" / "spend" / f"spend_{_TARGET}.csv").unlink()
    built = _build(cfg, comparable)
    assert built.data.organizations == built.data.groups == ()
    assert built.data.issues == (
        Issue(_TARGET, "org-a", None, Material.SPEND, ("organization",), Reason.NO_SPEND),
    )


def test_github_disabled_does_not_read_github(comparable, cfg, monkeypatch):
    """GitHub 未設定の組織では、対応表とキャッシュの読み込みを呼ばない。"""
    _set_org(cfg, configured=False)

    def unexpected(*args, **kwargs):
        pytest.fail("GitHub 未設定の組織で GitHub の材料を読みました")

    monkeypatch.setattr(github_collect, "load_github_members", unexpected)
    monkeypatch.setattr(github_collect, "load_pr_cache", unexpected)
    group, = _build(cfg, comparable).data.groups
    assert group.reason is Reason.GITHUB_NOT_CONFIGURED


def test_github_reads_each_month_once(comparable, cfg, monkeypatch):
    """対象月の対応表と各月のキャッシュを、重複除外で使う古い月も含めて1度だけ読む。"""
    caches = []
    tables = []
    load_cache = github_collect.load_pr_cache
    load_members = github_collect.load_github_members

    def cache(directory, month, org):
        caches.append(month)
        return load_cache(directory, month, org)

    def members(directory, config, month):
        tables.append(month)
        return load_members(directory, config, month)

    monkeypatch.setattr(github_collect, "load_pr_cache", cache)
    monkeypatch.setattr(github_collect, "load_github_members", members)
    assert _build(cfg, comparable).data.groups[0].table == "main"
    assert Counter(caches) == dict.fromkeys((*_LOOKBACK, *_MONTHS), 1)
    assert tables == [_TARGET]


def test_group_pr_count_matches_month_inputs(comparable, cfg):
    """比べる人が全員の集まりの対象月は、人 × 月の merged_pr_count の和と一致する。"""
    org_input = comparable / "org-a"
    result = analyze.analyze_org(org_input, _TARGET, cfg, "org-a")
    caches = month_materials.PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, GH_ORG)
    subjects = month_materials.github_subjects(result)
    loaded = month_materials.load_github_month(org_input, _TARGET, cfg, caches, subjects)
    github = month_materials.github_month(org_input, _TARGET, cfg, loaded, subjects)
    inputs = adoption.month_inputs(
        result, github, otel=adoption.OTEL_NOT_CONFIGURED,
        outside_org_min_lines=cfg["adoption"]["outside_org_min_lines"],
    )
    group, = _build(cfg, comparable).data.groups
    assert group.compared == len(inputs.rows) == 3
    assert group.prs.months[-1].total == sum(row.merged_pr_count for row in inputs.rows) > 0


@pytest.mark.parametrize("changes", [
    {"compared": 3}, {"prs": object()}, {"reason": None}, {"reason": Reason.TOO_FEW_PEOPLE},
    {"reason": Reason.MISSING_MATERIAL}, {"reason": Reason.NO_CACHE},
    {"missing": (MissingMaterial(_TARGET, Material.GITHUB),)},
    {"lines": object()}, {"prs_and_lines_increased": 0}, {"primary_requests": object()},
])
def test_group_rejects_inconsistent_fields(changes):
    """集まりには比較人数・値・理由・材料不足の許された組だけを持たせる。"""
    group = Group(
        "org-a", _TEAM, "Nebula-AI", 4, None, Reason.EARLY_NOT_SET, (), None, None, None, None,
    )
    with pytest.raises(ValueError, match="組み合わせが不正"):
        replace(group, **changes)


@pytest.mark.parametrize("period", [False, True])
@pytest.mark.parametrize(("months", "total", "median", "reason"), [
    ((_TARGET,), None, 0, None), ((_TARGET,), 0, None, None), ((), None, None, None),
    ((), 0, 0, Reason.NO_CACHE), ((_TARGET,), 0, 0, Reason.NO_CACHE),
])
def test_group_values_reject_inconsistent_fields(period, months, total, median, reason):
    """ひと月と期間の値のどちらも、値と欠けの理由が食い違う組を拒む。"""
    with pytest.raises(ValueError, match="組み合わせが不正"):
        if period:
            PeriodValue(months, total, median, total, reason)
        else:
            MonthValue(_TARGET, total, median, total, reason=reason)


def test_group_and_org_order_ignores_input_order(make_input, cfg):
    """引数・設定・members-info の行の順を変えても ref の昇順で同じ値を返す。"""
    people = (*_PEOPLE, *(_person(index, "別部門") for index in range(4, 7)))
    for org, early in (("org-b", ("2024-12", "2025-02")), ("org-a", _EARLY)):
        _set_org(cfg, org, early=early)
        input_dir = _write_seats(make_input, people, _RECENT, org=org)
        write_members_info(input_dir, org, people)
        _write_caches(input_dir, people, org=org)
    first = _build(cfg, input_dir, "org-b", "org-a").data
    cfg["organizations"] = dict(reversed(tuple(cfg["organizations"].items())))
    for org in ("org-a", "org-b"):
        write_members_info(input_dir, org, people[::-1])
    second = _build(cfg, input_dir, "org-a", "org-b").data
    assert first == second
    assert [org.name for org in first.organizations] == ["org-a", "org-b"]
    assert [group.ref for group in first.groups] == [
        (org, scope.value, name) for org in ("org-a", "org-b")
        for scope, name in ((_DEPARTMENT, "別部門"), (_TEAM, "Nebula-AI"))
    ]
    assert first.calendar.months[0].month == "2024-12"


def test_min_people_filters_groups_and_compared_people(make_input, cfg):
    """人数の下限を4にすると、集まりの人数と比較人数の両方に効く。"""
    people = (*_PEOPLE, _person(4, "開発部", "Nebula-AI"),
              *(_person(index, team="Comet") for index in range(5, 8)))
    _set_org(cfg)
    input_dir = _write_seats(make_input, people, _RECENT)
    write_members_info(input_dir, "org-a", people)
    _write_caches(input_dir, people, changes={"2025-01": {person[4]: 1 for person in _PEOPLE}})
    assert [(g.name, g.people, g.compared) for g in _build(cfg, input_dir).data.groups] == [
        ("Comet", 3, 0), ("Nebula-AI", 4, 3),
    ]
    cfg["cross_org"]["min_people"] = 4
    group, = _build(cfg, input_dir).data.groups
    assert (group.name, group.people, group.compared, group.reason) == (
        "Nebula-AI", 4, 3, Reason.TOO_FEW_PEOPLE,
    )


def test_min_early_prs_changes_compared_people(comparable, cfg):
    """早い時期の下限を2にすると、最初の2か月の合計が2件の人は残り、1件の人は外れる。"""
    write_month_prs(comparable, "2025-02", {"login-1": 1, "login-2": 1})
    assert _build(cfg, comparable).data.groups[0].compared == 3
    cfg["cross_org"]["min_early_prs"] = 2
    group, = _build(cfg, comparable).data.groups
    assert (group.compared, group.reason) == (2, Reason.TOO_FEW_PEOPLE)


@pytest.mark.parametrize(
    ("settings", "early_value", "recent_value", "base", "changed", "changed_by"), [
        pytest.param({"min_pr_change": 2}, 1, 2, Judgment.INCREASED, Judgment.MIXED, (),
                     id="minimum"),
        pytest.param({"change_rate": 0.25, "check_rates": [0.21, 0.3]}, 20, 24,
                     Judgment.INCREASED, Judgment.MIXED, (), id="rate"),
        pytest.param({"check_rates": [0.15, 0.21]}, 20, 25, Judgment.INCREASED,
                     Judgment.INCREASED, (), id="checks"),
    ],
)
def test_rules_change_pr_judgment(comparable, cfg, settings, early_value, recent_value,
                                  base, changed, changed_by):
    """設定の下限・割合・試す割合が、同じ PR の増減の判定と確かさに効く。"""
    for month, count in [
        *((month, early_value) for month in _MONTHS[:3]),
        *((month, recent_value) for month in _RECENT),
    ]:
        write_month_prs(comparable, month, {person[4]: count for person in _PEOPLE})
    before = _build(cfg, comparable).data.groups[0].prs.change
    assert before.judgment is base
    assert before.changed_by == ((Check.RATE,) if "check_rates" in settings else ())
    cfg["cross_org"].update(settings)
    after = _build(cfg, comparable).data.groups[0].prs.change
    assert after.judgment is changed
    assert after.changed_by == changed_by
    assert after.certain


@pytest.mark.parametrize("source_date", ["2025-10-01", "2025-09-30", None])
def test_later_members_info_issue(make_input, cfg, source_date):
    """対象月の末日より新しい記入を使った場合だけ、スペースをまたいで1件知らせる。"""
    _set_org(cfg, nested=True, configured=False)
    input_dir = _write_seats(make_input, _PEOPLE, (_TARGET,), workspace="main")
    _write_seats(make_input, _PEOPLE, (_TARGET,), workspace="second")
    write_members_info(input_dir, "org-a", _PEOPLE, date=source_date)
    built = _build(cfg, input_dir)
    assert built.data.issues == (
        (Issue(_TARGET, "org-a", None, Material.MEMBERS_INFO, ("groups",),
               Reason.LATER_MEMBERS_INFO, source_date),) if source_date == "2025-10-01" else ()
    )


def _sample_pr(month, number, person=1, *, repo="repo-a", hours=2, commits=None):
    merged = datetime.fromisoformat(f"{month}-03T12:00:00+00:00")
    created = merged - timedelta(hours=hours)
    entry = _pr_entry(
        number=number, repository=repo, login=f"login-{person}",
        merged=merged.strftime("%Y-%m-%dT%H:%M:%SZ"), commits=commits,
    )
    return dict(entry, created_at=created.strftime("%Y-%m-%dT%H:%M:%SZ"))


def _line_commit(month, person, lines, *, oid=None, **fields):
    key = int(month.replace("-", "")) * 1000 + person
    return _commit_entry(
        oid or f"{key:040x}", committed_at=f"{month}-02T00:00:00Z", additions=lines,
        **{"author_login": f"login-{person}", **fields},
    )


def _write_line_prs(input_dir, month, lines, counts=(1, 1, 1)):
    entries = []
    for person, (total, count) in enumerate(zip(lines, counts, strict=True), 1):
        for index in range(count):
            commits = [_line_commit(month, person, total)] if index == 0 else None
            entries.append(_sample_pr(month, len(entries) + 1, person, commits=commits))
    _write_pr_cache(input_dir, month=month, entries=entries)


def _line_issue(month, reason, *sources):
    return Issue(month, "org-a", None, Material.GITHUB, ("lines",), reason, source_months=sources)


def _remove_caches(input_dir, months):
    cache = input_dir / "org-a" / github_collect.PR_CACHE_DIRNAME
    for month in months:
        github_collect.pr_cache_path(cache, month).unlink()


def test_lines_period_uses_only_observed_months(comparable, cfg):
    """欠けた月を外し、人ごとの月平均から期間の中央値と平均を出す。"""
    _remove_caches(comparable, _LOOKBACK)
    for month, lines in zip(
        _MONTHS[:3], [(900, 900, 900), (100, 600, 900), (300, 200, 800)], strict=True,
    ):
        _write_line_prs(comparable, month, lines)
    data = _build(cfg, comparable).data
    group, = data.groups
    assert group.lines.early == PeriodValue(("2025-02", "2025-03"), 2900, 400, 1450 / 3)
    assert group.lines.months[:3] == (
        MonthValue("2025-01", None, None, None, reason=Reason.NO_PREVIOUS_MONTH),
        MonthValue("2025-02", 1600, 600, 1600 / 3, float(Fraction(126, 83))),
        MonthValue("2025-03", 1300, 300, 1300 / 3, float(Fraction(60, 83))),
    )
    assert group.prs.early.months == _MONTHS[:3]
    assert data.issues == (
        _line_issue("2025-01", Reason.NO_PREVIOUS_MONTH),
        _line_issue("2025-02", Reason.INCOMPLETE_LOOKBACK, "2024-11", "2024-12"),
        _line_issue("2025-03", Reason.INCOMPLETE_LOOKBACK, "2024-12"),
    )


def test_lines_change_with_one_early_month(comparable, cfg):
    """使える月が1つでも増減を比べ、月を外す試行はできないと記録する。"""
    _set_org(cfg, early=("2025-01", "2025-02"))
    _remove_caches(comparable, _LOOKBACK)
    _write_line_prs(comparable, "2025-02", (100, 100, 300))
    for month in _RECENT:
        _write_line_prs(comparable, month, (300, 300, 300))
    group, = _build(cfg, comparable).data.groups
    assert group.lines.early.months == ("2025-02",)
    assert group.lines.change == cross_org.Change(2, 1, 0, (Check.PERSON,), (), (Check.MONTH,))
    assert group.lines.change.certain is False


def test_lines_missing_for_all_early_months_keeps_prs(comparable, cfg):
    """早い時期にコミットが無くても PR の値と主表への掲載を保つ。"""
    logins = dict.fromkeys((person[4] for person in _PEOPLE), 1)
    for month in _MONTHS[:3]:
        write_month_prs(comparable, month, logins)
    before, = _build(cfg, comparable).data.groups
    for month in _MONTHS[:3]:
        write_month_prs(comparable, month, logins, schema=1)
    data = _build(cfg, comparable).data
    group, = data.groups
    assert group.table == "main"
    assert group.lines.early == PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
    assert group.lines.change is None and group.prs_and_lines_increased is None
    assert group.prs == before.prs
    assert data.issues == (
        *(_line_issue(month, Reason.NO_COMMITS) for month in _MONTHS[:3]),
        _line_issue("2025-04", Reason.NO_PREVIOUS_MONTH),
        _line_issue("2025-05", Reason.INCOMPLETE_LOOKBACK, "2025-02", "2025-03"),
        _line_issue("2025-06", Reason.INCOMPLETE_LOOKBACK, "2025-03"),
    )


def test_counts_people_who_increased_in_both(comparable, cfg):
    """PR と行で増えた人数を別々に数え、共通する人だけを両方の増加に数える。"""
    # 1人目の行は2割を超えて増えるが、差が月100行に届かない
    for month in _MONTHS[:3]:
        _write_line_prs(comparable, month, (200, 1000, 1000), (2, 2, 2))
    for month in _RECENT:
        _write_line_prs(comparable, month, (260, 2000, 2000), (4, 4, 2))
    group, = _build(cfg, comparable).data.groups
    assert (group.prs.change.increased, group.lines.change.increased) == (2, 2)
    assert group.prs_and_lines_increased == 1


def test_lines_missing_in_part_of_recent_keeps_pr_months(comparable, cfg):
    """直近の一部で行だけが欠けても、PR は全月、行は使える月で増減を決める。"""
    for month in _MONTHS[:3]:
        _write_line_prs(comparable, month, (0, 0, 0))
    for month in _RECENT[:2]:
        _write_line_prs(comparable, month, (100, 100, 100))
    logins = dict.fromkeys((person[4] for person in _PEOPLE), 4)
    write_month_prs(comparable, _TARGET, logins, schema=1)
    group, = _build(cfg, comparable).data.groups
    assert group.prs.recent == PeriodValue(_RECENT, 18, 2, 2)
    assert group.lines.recent == PeriodValue(_RECENT[:2], 600, 100, 100)
    assert group.prs_and_lines_increased == 3


@pytest.mark.parametrize("lookback", [0, 3])
def test_lines_keep_values_when_lookback_is_disabled_or_incomplete(comparable, cfg, lookback):
    """月数0では前月を求めず、集めかけの前月からは使える分を使う。"""
    cfg["github"]["commit_lookback_months"] = lookback
    if lookback == 0:
        _remove_caches(comparable, _LOOKBACK)
    else:
        write_month_prs(comparable, "2024-12", {}, complete=False)
    _write_line_prs(comparable, "2025-01", (10, 20, 30))
    data = _build(cfg, comparable).data
    group, = data.groups
    assert all(month.reason is None for month in group.lines.months)
    assert group.lines.months[0] == MonthValue("2025-01", 60, 20, 20, 3)
    assert data.issues == (
        tuple(_line_issue(month, Reason.INCOMPLETE_LOOKBACK, "2024-12") for month in _MONTHS[:3])
        if lookback else ()
    )


def test_truncated_commits_issue_combines_months(comparable, cfg):
    """保存分だけを数えた PR が複数月にあっても、対象月の1件にまとめる。"""
    truncated = ("2025-02", "2025-08")
    for month in truncated:
        commits = [
            _line_commit(month, 1, 2, oid=f"{int(month.replace('-', '')) * 1000 + index:040x}")
            for index in range(250)
        ]
        entry = dict(_sample_pr(month, 1, commits=commits), commit_count=251)
        _write_pr_cache(comparable, month=month, entries=[entry])
    data = _build(cfg, comparable).data
    assert data.issues == (_line_issue(_TARGET, Reason.TRUNCATED_COMMITS, *truncated),)
    group, = data.groups
    assert [row.total for row in group.lines.months if row.month in truncated] == [500, 500]


def test_line_issues_require_a_comparable_group(comparable, cfg):
    """比べる人が2人で行の値を載せない組織には、行だけの注意を出さない。"""
    _remove_caches(comparable, _LOOKBACK)
    write_month_prs(comparable, "2025-01", {"login-1": 1, "login-2": 1})
    data = _build(cfg, comparable).data
    group, = data.groups
    assert group.reason is Reason.TOO_FEW_PEOPLE
    assert group.compared == 2 and group.lines is None
    assert data.issues == ()


def test_existing_repositories_use_each_groups_early_prs(make_input, cfg):
    """もとからの所を各集まりの早い時期だけで決め、名前の大小文字をそろえる。"""
    comet = tuple(_person(index, team="Comet") for index in range(4, 7))
    people = (*_PEOPLE, *comet)
    _set_org(cfg)
    input_dir = _write_seats(make_input, people, _MONTHS[4:])
    write_members_info(input_dir, "org-a", people)
    _write_caches(input_dir, people)
    repos = {"names": ["repo-a", "Repo-B", "repo-c", "repo-d"], "excluded": 0}
    for month, specifications in (
        ("2025-01", [(i, "repo-a" if i <= 3 else "repo-b", 2) for i in range(1, 7)]),
        ("2025-03", [(3, "repo-d", 2)]),
        ("2025-05", [(1, "repo-c", 6)]),
        (_TARGET, [(1, "REPO-A", 4), (1, "repo-b", 12), (2, "repo-c", 12), (2, "repo-a", 2),
                   (3, "repo-d", 2), (4, "repo-b", 1)]),
    ):
        entries = [
            _sample_pr(month, n, person, repo=repo, hours=hours)
            for n, (person, repo, hours) in enumerate(specifications, 1)
        ]
        _write_pr_cache(input_dir, month=month, entries=entries, repositories=repos)
    comet, nebula = _build(cfg, input_dir).data.groups
    assert nebula.prs.recent_details == PrDetails(5, 4, 12, 0, 10, 3, 2)
    assert nebula.prs.repositories == cross_org.RepositoryGrowth(3 / 4, 2)
    assert nebula.prs.previous_details == PrDetails(1, 6, 6, 0, 10, 0, None)
    assert comet.prs.previous_details == PrDetails(0, None, None, 0, None, 0, None, Reason.NO_PRS)
    assert comet.prs.recent_details.existing_count == 1


def test_slower_tail_does_not_need_previous_prs(make_input, cfg):
    """前の期間が0件でも、早い時期と直近の PR だけで遅い側を判定する。"""
    _set_org(cfg)
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[4:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE)
    for month, hours in (("2025-01", 2), (_TARGET, 4)):
        _write_pr_cache(input_dir, month=month, entries=[
            _sample_pr(month, number, (number - 1) // 10 + 1, hours=hours)
            for number in range(1, 31)
        ])
    group, = _build(cfg, input_dir).data.groups
    assert group.prs.previous_details.reason is Reason.NO_PRS
    assert group.prs.slower == cross_org.SlowerTail(True)


def test_lines_match_month_inputs_for_compared_people(make_input, cfg):
    """重複・帰属・マージ・上限を人 × 月と共有し、比べる人の行だけを足す。"""
    _set_org(cfg)
    people = (*_PEOPLE, _person(4, team="Comet"))
    input_dir = _write_seats(make_input, people, _RECENT)
    write_members_info(input_dir, "org-a", people)
    _write_caches(input_dir, people)
    duplicate = _line_commit("2025-08", 1, 7, oid=f"{1:040x}")
    _write_pr_cache(input_dir, month="2025-08", entries=[
        _sample_pr("2025-08", 1, commits=[duplicate]),
    ])
    specs = [
        (20, {"is_merge": True}), (5000, {}), (5001, {}),
        (30, {"author_login": "claude"}), (40, {"author_login": None}),
        (50, {"author_login": "outsider"}), (60, {"author_login": "LOGIN-2"}),
        (80, {"author_login": "login-4"}), (9, {}),
    ]
    commits = [duplicate, *(
        _line_commit(_TARGET, 1, lines, oid=f"{index:040x}", **fields)
        for index, (lines, fields) in enumerate(specs, 2)
    )]
    _write_pr_cache(input_dir, month=_TARGET, entries=[
        _sample_pr(_TARGET, 1, 3, commits=commits),
        dict(_sample_pr(_TARGET, 2), merge_commit_oid=commits[-1]["oid"]),
        dict(
            _sample_pr(_TARGET, 3, commits=[_line_commit(_TARGET, 1, 70)]),
            author_login="example-bot", author_type="Bot",
        ),
    ])
    org_input = input_dir / "org-a"
    result = analyze.analyze_org(org_input, _TARGET, cfg, "org-a")
    caches = month_materials.PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, GH_ORG)
    subjects = month_materials.github_subjects(result)
    loaded = month_materials.load_github_month(org_input, _TARGET, cfg, caches, subjects)
    github = month_materials.github_month(org_input, _TARGET, cfg, loaded, subjects)
    inputs = adoption.month_inputs(
        result, github, otel=adoption.OTEL_NOT_CONFIGURED,
        outside_org_min_lines=cfg["adoption"]["outside_org_min_lines"],
    )
    group, = _build(cfg, input_dir).data.groups
    compared_emails = {person[0] for person in _PEOPLE}
    assert group.lines.months[-1].total == 5200
    assert group.lines.months[-1].total == sum(
        row.lines_added_capped for row in inputs.rows if row.email in compared_emails
    )
    assert sum(row.lines_added_capped for row in inputs.rows) == 5280
    assert sum(
        user.totals.lines_added for user in github.commits.users if user.email in compared_emails
    ) == 10201


@pytest.mark.parametrize(("minimum", "judgment"), [
    (100, Judgment.INCREASED), (101, Judgment.MIXED),
])
def test_min_line_change_controls_judgment(comparable, cfg, minimum, judgment):
    """月100行の増加を、月あたりの行の下限が100なら増、101なら小幅と数える。"""
    cfg["cross_org"]["min_line_change"] = minimum
    for month in _RECENT:
        _write_line_prs(comparable, month, (100, 100, 100))
    group, = _build(cfg, comparable).data.groups
    assert group.lines.change.judgment is judgment


@pytest.mark.parametrize(("component", "changes"), [
    ("prs", {"early_details": PrDetails(1, 1, 1, 0, 1, 1, 1)}),
    ("prs", {"previous_details": PrDetails(None, None, None, None, None, None, None,
                                          Reason.MISSING_MATERIAL)}),
    ("lines", {"change": None}),
    ("lines", {"early": PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)}),
    ("group", {"lines": None}),
    ("group", {"primary_requests": None}),
    ("group", {"prs_and_lines_increased": None}),
    ("group", {"prs_and_lines_increased": -1}),
    ("group", {"prs_and_lines_increased": 1}),
])
def test_comparable_values_reject_inconsistent_fields(comparable, cfg, component, changes):
    """比べられる集まりの各期間、判定、両方が増えた人数の食い違いを拒む。"""
    group, = _build(cfg, comparable).data.groups
    value = group if component == "group" else getattr(group, component)
    with pytest.raises(ValueError):
        replace(value, **changes)


def test_existing_repositories_with_overlapping_periods(make_input, cfg):
    """早い時期と前の期間で重なる月をそれぞれで数え、新旧は早い時期で決める。"""
    _set_org(cfg, early=("2025-05", "2025-06"))
    input_dir = _write_seats(make_input, _PEOPLE, _MONTHS[3:])
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE)
    repos = {"names": ["repo-a", "repo-b", "repo-c"], "excluded": 0}
    for month, specifications in (
        ("2025-04", [(1, "repo-c")]),
        ("2025-05", [(1, "repo-a"), (2, "repo-b")]),
        ("2025-06", [(3, "repo-a")]),
        (_TARGET, [(1, "repo-a"), (1, "repo-c"), (2, "repo-b"), (3, "repo-c")]),
    ):
        entries = [
            _sample_pr(month, n, person, repo=repo)
            for n, (person, repo) in enumerate(specifications, 1)
        ]
        _write_pr_cache(input_dir, month=month, entries=entries, repositories=repos)
    group, = _build(cfg, input_dir).data.groups
    details = (group.prs.early_details, group.prs.previous_details, group.prs.recent_details)
    assert [(period.count, period.existing_count) for period in details] == [(3, 3), (4, 3), (4, 2)]
    assert group.prs.repositories == cross_org.RepositoryGrowth(4 / 9, None, Reason.NOT_INCREASED)


def test_pr_details_use_quick_setting_and_additions(comparable, cfg):
    """短時間の設定と PR の追加行が、件数・割合・大きさに反映される。"""
    cfg["cross_org"]["quick_minutes"] = 120
    _write_pr_cache(comparable, month=_TARGET, entries=[
        dict(_sample_pr(_TARGET, number, hours=hours), additions=additions)
        for number, (hours, additions) in enumerate(((4, 10), (12, 20), (12, 60), (2, 100)), 1)
    ])
    group, = _build(cfg, comparable).data.groups
    details = group.prs.recent_details
    assert (details.quick, details.quick_rate, details.additions_median) == (1, 0.25, 40)


_PREVIOUS = _MONTHS[3:6]
_REQUEST_MONTHS = _MONTHS[3:]
_REQUEST_AFFECTS = (*_SEAT_AFFECTS[:3], "primary_requests")


def _request_row(email, count, product="Claude Code"):
    fields = dict(zip(SPEND_HEADER.split(","), spend_row(email, 1.0).split(","), strict=True))
    fields.update({"Request Count": str(count), "Product": product})
    return ",".join(fields.values())


def _write_request_month(
    make_input, month, counts, *, people=_PEOPLE, seats=None, extra=(), workspace=None,
):
    members = [f"{person[0]},Standard" for person in (people if seats is None else seats)]
    rows = [
        _request_row(person[0], count)
        for person, count in zip(people, counts, strict=True) if count is not None
    ]
    return make_input({month: rows + list(extra)}, members, month, org="org-a", workspace=workspace)


@pytest.fixture
def request_input(make_input, cfg):
    """使う量を指定し、固定した人と保存済みの PR で比較できる入力を作る。"""
    def write(counts=None, *, people=_PEOPLE, early=_EARLY, changes=None, start="2025-04"):
        _set_org(cfg, early=early)
        counts = counts or {}
        for month in calendar_months.month_range(start, _TARGET):
            input_dir = _write_request_month(
                make_input, month, counts.get(month, (1000,) * len(people)), people=people,
            )
        write_members_info(input_dir, "org-a", people)
        _write_caches(input_dir, people, changes=changes)
        return input_dir
    return write


def test_requests_include_unseated_people_and_zero_for_missing_rows(make_input, cfg, request_input):
    """固定した人の明細を席に関係なく合計し、行がない月も月平均に含める。"""
    input_dir = request_input(
        dict(zip(_PREVIOUS, ((300, 100, 900), (None, 100, 900), (600, 100, 900)), strict=True)),
    )
    _write_request_month(make_input, "2025-04", (300, 100, 900), seats=_PEOPLE[1:])
    data = _build(cfg, input_dir).data
    requests = data.groups[0].primary_requests
    assert requests.previous == PeriodValue(_PREVIOUS, 3900, 300, 1300 / 3)
    assert requests.months[:3] == (
        MonthValue("2025-04", 1300, 300, 1300 / 3, float(Fraction(63, 65))),
        MonthValue("2025-05", 1000, 100, 1000 / 3, float(Fraction(21, 65))),
        MonthValue("2025-06", 1600, 600, 1600 / 3, float(Fraction(132, 65))),
    )
    assert data.organizations[0].months[0] == cross_org.OrganizationMonth("2025-04", 2, 1000)
    reason = Reason.NOT_BEFORE_PREVIOUS
    assert requests.first_use == PeriodValue((), None, None, None, reason)
    assert requests.first_use_details == cross_org.RequestDetails(
        None, None, cross_org.LinesPerRequest((), None, None, reason), reason,
    )


@pytest.mark.parametrize(("primary", "total"), [
    (["Claude Code"], 3 * 990), ([" Claude Code ", "Nebula CLI"], 3 * 1020),
])
def test_requests_use_all_workspaces_and_configured_products(make_input, cfg, primary, total):
    """全スペースの主製品だけを、前後の空白と大文字小文字をそろえて数える。"""
    _set_org(cfg, nested=True)
    cfg["product_policy"]["primary"] = primary
    email = _PEOPLE[0][0]
    for month in _RECENT:
        input_dir = _write_request_month(
            make_input, month, (500, 10, 10), workspace="main", extra=(
                _request_row(email, 5000, "Chat"), _request_row(email, 70, " claude code "),
                _request_row(email, 30, "Nebula CLI"),
            ),
        )
        _write_request_month(make_input, month, (400, None, None), workspace="second")
    write_members_info(input_dir, "org-a", _PEOPLE)
    _write_caches(input_dir, _PEOPLE)
    data = _build(cfg, input_dir).data
    assert data.groups[0].primary_requests.recent.total == total
    assert data.rules.primary_products == tuple(value.strip() for value in primary)


@pytest.mark.parametrize("reason", [
    Reason.NO_SPEND, Reason.PARTIAL_SPEND, Reason.UNCONFIRMED_SPEND, Reason.ANALYSIS_FAILED,
])
def test_requests_without_usable_past_month(request_input, cfg, monkeypatch, reason):
    """回数を数えられない月があると最初と前の値と基準が欠け、直近の値は残る。"""
    input_dir = request_input(start="2025-03")
    spend = input_dir / "org-a" / "spend" / "spend_2025-05.csv"
    if reason is Reason.NO_SPEND:
        spend.unlink()
    elif reason is Reason.ANALYSIS_FAILED:
        _fail_analysis(monkeypatch, "2025-05")
    else:
        days = "2025-05-01_to_2025-05-20" if reason is Reason.PARTIAL_SPEND else "2025-05-31"
        spend.rename(spend.with_name(f"spend_{days}.csv"))
    data = _build(cfg, input_dir).data
    requests = data.groups[0].primary_requests
    missing = PeriodValue((), None, None, None, Reason.MISSING_MATERIAL)
    assert requests.first_use == requests.previous == missing
    assert requests.first_use_details == requests.previous_details == cross_org.RequestDetails(
        None, None, cross_org.LinesPerRequest((), None, None, Reason.MISSING_MATERIAL),
        Reason.MISSING_MATERIAL,
    )
    assert requests.months[2] == MonthValue("2025-05", None, None, None, reason=reason)
    assert requests.increased_people is None
    assert requests.trend == cross_org.Trend((), None, None, Reason.MISSING_MATERIAL)
    assert all(month.adjusted_ratio is None for month in requests.months)
    assert requests.recent.total == 9000 and requests.used_every_recent_month == 3
    material = Material.ANALYSIS if reason is Reason.ANALYSIS_FAILED else Material.SPEND
    assert data.issues == (Issue("2025-05", "org-a", None, material, _REQUEST_AFFECTS, reason),)


def test_requests_unknown_product_keeps_organization_total(make_input, request_input, cfg):
    """製品名が欠ける月はチームの主製品の集計だけを空欄にする。"""
    input_dir = request_input()
    month = "2025-08"
    _write_request_month(
        make_input, month, (1000, 1000, 1000), extra=(_request_row(_PEOPLE[0][0], 5, ""),),
    )
    data = _build(cfg, input_dir).data
    requests = data.groups[0].primary_requests
    assert data.organizations[0].months[-2] == cross_org.OrganizationMonth(month, 3, 3005)
    assert requests.months[-2] == MonthValue(
        month, None, None, None, reason=Reason.UNKNOWN_REQUESTS,
    )
    assert requests.recent.reason is requests.recent_details.reason is Reason.MISSING_MATERIAL
    assert requests.used_every_recent_month is requests.increased_people is None
    assert requests.trend == cross_org.Trend(_PREVIOUS, float(Fraction(640000, 693)), None)
    assert data.issues == (
        Issue(month, "org-a", None, Material.SPEND, ("primary_requests",), Reason.UNKNOWN_REQUESTS),
    )


@pytest.mark.parametrize(("minimum", "rate", "expected"), [
    (1000, 0.2, (3, 2, 1)), (900, 0.2, (4, 2, 1)), (1001, 0.2, (0, 0, 0)),
    (1000, 0.25, (0, 0, 0)),
])
def test_requests_increases_by_pr_direction(request_input, cfg, minimum, rate, expected):
    """回数の増加者を、PR の判定で使う3つの向きに分けて数える。"""
    people = (*_PEOPLE, *(_person(index, team="Nebula-AI") for index in range(4, 8)))
    logins = [person[4] for person in people]
    changes = {month: dict.fromkeys(logins, 4) for month in _MONTHS[:3]}
    changes.update({
        month: dict(zip(logins, (8, 8, 8, 8, 4, 4, 1), strict=True)) for month in _RECENT
    })
    counts = dict.fromkeys(_PREVIOUS, (5000, 5000, 5000, 3000, 5000, 5000, 5000))
    counts.update(dict.fromkeys(_RECENT, (6000, 6000, 6000, 3900, 6000, 6000, 6000)))
    input_dir = request_input(counts, people=people, changes=changes)
    cfg["cross_org"].update(min_request_change=minimum, change_rate=rate)
    group, = _build(cfg, input_dir).data.groups
    change = group.prs.change
    assert (change.increased, change.small, change.decreased) == (4, 2, 1)
    assert group.primary_requests.increased_people == cross_org.IncreasedPeople(*expected)


def test_requests_top_person_is_measured_over_period(request_input, cfg):
    """期間で最多の1人を求め、月ごとの最多の人をつなぎ合わせない。"""
    counts = ((900, 0, 0), (0, 900, 0), (300, 0, 900), (0, 0, 0), (0, 0, 500), (100, 0, 400))
    input_dir = request_input(dict(zip(_REQUEST_MONTHS, counts, strict=True)))
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    previous = requests.previous_details
    assert (previous.top_requests, previous.top_share) == (1200, 0.4)
    assert (requests.recent_details.top_requests, requests.recent_details.top_share) == (900, 0.9)
    assert requests.used_every_recent_month == 0


def test_requests_zero_total_keeps_top_numerator(request_input, cfg):
    """回数0の分母を、行が0でも回数がある場合と区別する。"""
    counts = dict.fromkeys(_PREVIOUS, (5, 5, 5)) | dict.fromkeys(_RECENT, (0, 0, 0))
    requests = _build(cfg, request_input(counts)).data.groups[0].primary_requests
    assert requests.recent.total == 0
    assert requests.recent_details == cross_org.RequestDetails(
        0, None, cross_org.LinesPerRequest(_RECENT, 0, 0, Reason.NO_REQUESTS), Reason.NO_REQUESTS,
    )
    previous = requests.previous_details.lines_per_request
    assert previous == cross_org.LinesPerRequest(_PREVIOUS, 0, 45)
    assert previous.value == 0 and requests.recent_details.lines_per_request.value is None


def test_requests_used_every_recent_month(request_input, cfg):
    """明細の無い月や0回の月があれば、毎月使った人数から外れる。"""
    counts = ((5, None, 5), (5, 5, 0), (5, 5, 5))
    input_dir = request_input(dict(zip(_RECENT, counts, strict=True)))
    assert _build(cfg, input_dir).data.groups[0].primary_requests.used_every_recent_month == 1


@pytest.mark.parametrize("missing", [_PREVIOUS[:1], _PREVIOUS[:2]])
def test_requests_lines_per_request_uses_only_shared_months(request_input, cfg, missing):
    """行がある月と同じ月の回数を分母にし、行が無ければ割合だけを残す。"""
    counts = dict(zip(_PREVIOUS, ((500, 300, 200), (500, 300, 200), (100, 100, 100)), strict=True))
    input_dir = request_input(counts)
    _write_line_prs(input_dir, "2025-06", (100, 200, 300))
    _remove_caches(input_dir, missing)
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    details = requests.previous_details
    assert requests.previous.total == 2300 and details.top_share == 1100 / 2300
    if len(missing) == 1:
        assert details.lines_per_request == cross_org.LinesPerRequest(("2025-06",), 600, 300)
        assert details.lines_per_request.value == 2
    else:
        assert details.lines_per_request == cross_org.LinesPerRequest(
            (), None, None, Reason.MISSING_MATERIAL,
        )


def test_requests_lines_per_request_zero_in_shared_month(request_input, cfg):
    """期間に回数があっても、行を数えた月だけでは分母が0になりうる。"""
    input_dir = request_input({"2025-04": (5, 5, 5), "2025-05": (5, 5, 5), "2025-06": (0, 0, 0)})
    _write_line_prs(input_dir, "2025-06", (100, 200, 300))
    _remove_caches(input_dir, ("2025-04",))
    details = _build(cfg, input_dir).data.groups[0].primary_requests.previous_details
    assert details.lines_per_request == cross_org.LinesPerRequest(
        ("2025-06",), 600, 0, Reason.NO_REQUESTS,
    )
    assert details.top_share == 1 / 3 and details.reason is None


def test_requests_first_period_extends_github_and_calendar(request_input, cfg):
    """早い時期より前の使う量の最初の期間にも、同じ月の行を付ける。"""
    months = ("2025-02", "2025-03", "2025-04")
    counts = dict.fromkeys(_MONTHS[1:], (100, 200, 300))
    input_dir = request_input(
        counts, start=months[0], early=("2025-05", "2025-06"),
        changes={"2025-05": {person[4]: 1 for person in _PEOPLE}},
    )
    _write_line_prs(input_dir, months[0], (100, 200, 600))
    data = _build(cfg, input_dir).data
    group, = data.groups
    assert group.prs.months[0].month == group.lines.months[0].month == months[0]
    assert group.primary_requests.first_use == PeriodValue(months, 1800, 200, 200)
    per_request = group.primary_requests.first_use_details.lines_per_request
    assert per_request == cross_org.LinesPerRequest(months, 900, 1800)
    assert per_request.value == 0.5
    assert data.calendar.months[0] == cross_org.BusinessMonth("2025-02", 20)
    assert data.issues == ()


def test_requests_first_and_previous_periods_can_overlap(request_input, cfg):
    """重なる月を含め、それぞれの期間の全月で集計する。"""
    months = _MONTHS[2:6]
    counts = ((100, 200, 300), (400, 500, 600), (700, 800, 900), (1000, 1100, 1200))
    input_dir = request_input(
        dict(zip(months, counts, strict=True)), start=months[0], early=("2025-01", "2025-02"),
    )
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    assert requests.first_use == PeriodValue(months[:3], 4500, 500, 500)
    assert requests.previous == PeriodValue(months[1:], 7200, 800, 800)


@pytest.mark.parametrize("rollout", ["2025-07", "2025-08", "2025-12"])
def test_requests_keep_all_recent_months_before_late_start(request_input, cfg, rollout):
    """利用起点が遅くても直近の値と3か月の基準を保ち、起点より前の欠けは影響しない。"""
    input_dir = request_input(dict.fromkeys(_REQUEST_MONTHS, (100, 200, 300)))
    (input_dir / "org-a" / "spend" / "spend_2025-05.csv").unlink()
    cfg["organizations"]["org-a"]["cross_org"]["rollout"] = rollout
    data = _build(cfg, input_dir).data
    requests = data.groups[0].primary_requests
    assert tuple(month.month for month in requests.months) == _RECENT
    assert requests.recent == PeriodValue(_RECENT, 1800, 200, 200)
    assert requests.first_use.reason is requests.previous.reason is Reason.BEFORE_USAGE_START
    assert requests.increased_people is None
    assert data.calendar.months[0].month == _EARLY[0]
    assert data.issues == (
        Issue("2025-05", "org-a", None, Material.SPEND, _SEAT_AFFECTS[:3], Reason.NO_SPEND),
    )
    if rollout == _RECENT[0]:
        assert requests.trend.base_months == _RECENT and requests.trend.reason is None
    else:
        assert requests.trend == cross_org.Trend((), None, None, Reason.TOO_FEW_MONTHS)


def test_requests_without_usage_start_keep_recent_zeros(request_input, cfg):
    """一度も使わなかった人たちの直近は0回とし、起点の欠けを区別する。"""
    input_dir = request_input(dict.fromkeys(_REQUEST_MONTHS, (0, 0, 0)))
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    assert requests.months == tuple(MonthValue(month, 0, 0, 0) for month in _RECENT)
    assert requests.first_use.reason is requests.previous.reason is Reason.NO_USAGE_START
    assert requests.trend == cross_org.Trend((), None, None, Reason.NO_USAGE_START)
    assert requests.recent == PeriodValue(_RECENT, 0, 0, 0)


def test_requests_step_can_start_within_baseline(request_input, cfg):
    """最初の期間を出さなくても、基準の2か月目を伸びの候補に含める。"""
    input_dir = request_input({"2025-04": (10, 10, 10)})
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    assert requests.trend == cross_org.Trend(_PREVIOUS, float(Fraction(432100, 693)), "2025-05")
    assert requests.months[0].median == 10


def test_holidays_and_step_ratio_change_only_adjusted_values(request_input, cfg):
    """休みと倍率の境目を変えても、3つの系列の補正前の値と判定は同じになる。"""
    input_dir = request_input()
    for month in (*_MONTHS[:3], _TARGET):
        _write_line_prs(input_dir, month, (200, 200, 200))
    data = _build(cfg, input_dir).data
    original, = data.groups
    assert data.calendar.provisional_years == ("2025",)
    assert original.primary_requests.months[-1].adjusted_ratio == float(Fraction(63, 64))

    cfg["cross_org"]["holidays"] = [
        f"2025-09-{day:02d}" for day in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 15)
    ]
    data = _build(cfg, input_dir).data
    adjusted, = data.groups
    assert data.calendar.provisional_years == ()
    assert data.calendar.months[-1] == cross_org.BusinessMonth(_TARGET, 11)
    cfg["cross_org"]["step_ratio"] = 2
    high_bar, = _build(cfg, input_dir).data.groups
    for name in ("prs", "lines", "primary_requests"):
        before = getattr(original, name)
        *earlier, last = before.months
        doubled = replace(
            before, months=(*earlier, replace(last, adjusted_ratio=2 * last.adjusted_ratio)),
        )
        assert before.trend.step_month is None and before.trend.reason is None
        assert getattr(adjusted, name) == replace(
            doubled, trend=replace(before.trend, step_month=_TARGET),
        )
        assert getattr(high_bar, name) == doubled


def test_pr_trend_uses_early_period_and_lines_zero_baseline(request_input, cfg):
    """PR の候補を早い時期の後に限り、行の基準0は専用の理由で残す。"""
    changes = {
        month: {person[4]: 1 if month in _MONTHS[:2] else 4 for person in _PEOPLE}
        for month in _MONTHS
    }
    group, = _build(cfg, request_input(changes=changes)).data.groups
    assert group.prs.trend == cross_org.Trend(_MONTHS[:3], float(Fraction(2743, 1449)), "2025-04")
    assert group.lines.trend == cross_org.Trend(_MONTHS[:3], 0, None, Reason.ZERO_BASE)
    assert all(month.adjusted_ratio is None for month in group.lines.months)


@pytest.mark.parametrize("missing_target", [False, True])
def test_lines_trend_uses_only_observed_early_months(request_input, cfg, missing_target):
    """行に使える早い時期の月で基準を作って後の月と比べ、対象月だけ欠けても基準を残す。"""
    input_dir = request_input()
    _remove_caches(input_dir, _LOOKBACK)
    for month, lines in zip(_MONTHS, (900, 50, 150, 200, 200, 200, 200, 200, 200), strict=True):
        _write_line_prs(input_dir, month, (lines,) * 3)
    if missing_target:
        write_month_prs(input_dir, _TARGET, {}, schema=1)
    group, = _build(cfg, input_dir).data.groups
    assert group.lines.trend == cross_org.Trend(
        _MONTHS[1:3], float(Fraction(675, 7)), None if missing_target else "2025-04",
        Reason.NO_COMMITS if missing_target else None,
    )
    assert group.lines.months[0].adjusted_ratio is None
    if missing_target:
        assert group.lines.months[-1] == MonthValue(
            _TARGET, None, None, None, reason=Reason.NO_COMMITS,
        )


@pytest.mark.parametrize("early", [_EARLY, ()])
def test_calendar_depends_on_comparable_groups(request_input, cfg, early):
    """比較できる集まりがある場合だけ、その計算に使う範囲の営業日を出す。"""
    data = _build(cfg, request_input(start="2025-01", early=early)).data
    assert tuple(month.month for month in data.calendar.months) == (_MONTHS if early else ())
    assert data.calendar.provisional_years == (("2025",) if early else ())


@pytest.mark.parametrize(("rate", "increased"), [(0.2, 3), (0.25, 0)])
def test_requests_uses_actual_length_of_previous_period(request_input, cfg, rate, increased):
    """前の期間が2か月なら、2か月の月平均を使って向きを決める。"""
    counts = dict.fromkeys(_PREVIOUS[1:], (5000, 5000, 5000)) | dict.fromkeys(_RECENT, (6000,) * 3)
    input_dir = request_input(counts, start="2025-05")
    cfg["cross_org"]["change_rate"] = rate
    requests = _build(cfg, input_dir).data.groups[0].primary_requests
    assert requests.previous == PeriodValue(_PREVIOUS[1:], 30000, 5000, 5000)
    assert requests.trend.base_months == _MONTHS[4:7]
    assert requests.increased_people == cross_org.IncreasedPeople(0, increased, 0)


def test_requests_increases_even_without_lines_change(request_input, cfg):
    """行の増減を調べられないときも、回数増加と PR の向きは組み合わせる。"""
    counts = dict.fromkeys(_RECENT, (3000,) * 3)
    input_dir = request_input(counts)
    for month in _MONTHS[:3]:
        write_month_prs(input_dir, month, {person[4]: 1 for person in _PEOPLE}, schema=1)
    group, = _build(cfg, input_dir).data.groups
    assert group.lines.change is group.prs_and_lines_increased is None
    assert group.lines.trend == cross_org.Trend((), None, None, Reason.MISSING_MATERIAL)
    assert group.primary_requests.increased_people == cross_org.IncreasedPeople(0, 0, 3)


def test_unknown_requests_only_affect_groups_containing_that_person(make_input, request_input, cfg):
    """兼務する人の欠けは両方に反映し、他チームと全製品の回数の欠けからは独立させる。"""
    teams = (
        "Nebula-AI", "Nebula-AI", "Nebula-AI;Comet", "Comet", "Comet", "Lumen", "Lumen", "Lumen",
    )
    people = tuple(_person(index, team=team) for index, team in enumerate(teams, 1))
    input_dir = request_input(dict.fromkeys(_REQUEST_MONTHS, (100,) * 8), people=people)
    month = "2025-08"
    _write_request_month(make_input, month, (100,) * 8, people=people, extra=(
        _request_row(people[2][0], 5, ""), _request_row(people[5][0], "", "Chat"),
    ))
    data = _build(cfg, input_dir).data
    month_values = {group.name: group.primary_requests.months[-2] for group in data.groups}
    missing = MonthValue(month, None, None, None, reason=Reason.UNKNOWN_REQUESTS)
    assert month_values == {
        "Comet": missing, "Nebula-AI": missing,
        "Lumen": MonthValue(month, 300, 100, 100, float(Fraction(33, 32))),
    }
    assert data.issues == (
        Issue(month, "org-a", None, Material.SPEND, ("requests", "requests_per_seat"),
              Reason.UNKNOWN_REQUESTS),
        Issue(month, "org-a", None, Material.SPEND, ("primary_requests",), Reason.UNKNOWN_REQUESTS),
    )


@pytest.mark.parametrize(("months", "lines", "requests", "reason"), [
    ((), None, None, None), ((), None, None, Reason.NO_REQUESTS), ((), 1, 2, Reason.NO_CACHE),
    ((_TARGET,), None, 1, None), ((_TARGET,), 1, None, None), ((_TARGET,), 1, 0, None),
    ((_TARGET,), 1, 2, Reason.NO_REQUESTS),
])
def test_lines_per_request_rejects_inconsistent_fields(months, lines, requests, reason):
    """同じ月の両方の値があるか、分母を使えない理由がある組だけを許す。"""
    with pytest.raises(ValueError):
        cross_org.LinesPerRequest(months, lines, requests, reason)


@pytest.mark.parametrize(("share", "reason"), [(1, Reason.NO_REQUESTS), (None, None)])
def test_request_details_rejects_inconsistent_fields(share, reason):
    """最多の人の割合は、値と理由のどちらか一方を持つ。"""
    with pytest.raises(ValueError):
        cross_org.RequestDetails(
            0, share, cross_org.LinesPerRequest((), None, None, Reason.MISSING_MATERIAL), reason,
        )


@pytest.mark.parametrize("field", [
    "missing_top", "missing_reason", "missing_lines_reason", "present_top", "present_reason",
    "outside_month", "used_none", "used_without_recent", "increases_none",
    "increases_without_previous",
])
def test_group_requests_rejects_inconsistent_fields(request_input, cfg, field):
    """期間の値・内訳・人数の有無と、行を使う月が食い違う組を拒む。"""
    requests = _build(cfg, request_input()).data.groups[0].primary_requests
    present = requests.previous_details
    absent = requests.first_use_details
    changes = {
        "missing_top": {"first_use_details": replace(absent, top_requests=10)},
        "missing_reason": {"first_use_details": replace(absent, reason=Reason.NO_USAGE_START)},
        "missing_lines_reason": {
            "first_use_details": replace(
                absent, lines_per_request=replace(absent.lines_per_request, reason=Reason.NO_CACHE),
            ),
        },
        "present_top": {"previous_details": replace(present, top_requests=None)},
        "present_reason": {
            "previous_details": replace(present, top_share=None, reason=Reason.NO_REQUESTS),
        },
        "outside_month": {
            "previous_details": replace(present, lines_per_request=cross_org.LinesPerRequest(
                (_TARGET,), 10, 10,
            )),
        },
        "used_none": {"used_every_recent_month": None},
        "used_without_recent": {
            "recent": requests.first_use, "recent_details": absent, "increased_people": None,
        },
        "increases_none": {"increased_people": None},
        "increases_without_previous": {"previous": requests.first_use, "previous_details": absent},
    }
    with pytest.raises(ValueError):
        replace(requests, **changes[field])


@pytest.mark.parametrize(("used", "increased"), [
    (-1, (0, 0, 0)), (4, (0, 0, 0)), (3, (-1, 0, 0)), (3, (1, 0, 0)),
    (3, (0, -1, 0)), (3, (0, 4, 0)), (3, (0, 0, -1)), (3, (0, 0, 1)),
])
def test_group_rejects_out_of_range_request_counts(request_input, cfg, used, increased):
    """毎月使った人数と PR の向きごとの利用増加人数を元の人数の範囲に収める。"""
    group, = _build(cfg, request_input()).data.groups
    requests = replace(
        group.primary_requests, used_every_recent_month=used,
        increased_people=cross_org.IncreasedPeople(*increased),
    )
    with pytest.raises(ValueError):
        replace(group, primary_requests=requests)
