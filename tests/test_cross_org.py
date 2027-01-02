"""横断分析の期間、組織ごとの値と注意、数値ファイルのテスト。"""

import hashlib
import json
import shutil
from dataclasses import replace

import pytest
import yaml

from seat_analyzer import adoption, analyze, calendar_months, cross_org, report
from seat_analyzer.cli import main
from seat_analyzer.cross_org import Issue, Material, OrganizationMonth, Period, Reason
from seat_analyzer.report.cross_org_text import group_reason_text

from .conftest import SPEND_HEADER, spend_row
from .test_cli import GH_ORG
from .test_cross_org_groups import (
    _PEOPLE,
    _RECENT,
    _write_caches,
    _write_seats,
    write_members_info,
    write_month_prs,
)

_EMAIL = "reader@x.jp"
_ALL = ("seats", "requests", "requests_per_seat")


def _org(cfg, input_dir, month, org="org-a"):
    return cross_org.build([(org, input_dir / org)], month, cfg)


def _workspace_config(cfg, *names):
    cfg["organizations"] = {"org-a": {
        "workspaces": {name: {"primary": index == 0} for index, name in enumerate(names)},
    }}


def _rename_spend(directory, month, new_period):
    old = directory / "spend" / f"spend_{month}.csv"
    path = old.with_name(f"spend_{new_period}.csv")
    path.write_text(old.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    old.unlink()


def _unknown_spend_row(email):
    row = dict(zip(SPEND_HEADER.split(","), spend_row(email, 1.0).split(","), strict=True))
    row["Request Count"] = ""
    return ",".join(row.values())


@pytest.mark.parametrize(("month", "previous", "recent", "first_use", "previous_calendar"), [
    (
        "2025-09", ("2025-05", "2025-06"), ("2025-07", "2025-08", "2025-09"),
        Period((), Reason.NOT_BEFORE_PREVIOUS), ("2025-04", "2025-05", "2025-06"),
    ),
    (
        "2025-12", ("2025-07", "2025-08", "2025-09"), ("2025-10", "2025-11", "2025-12"),
        Period(("2025-05", "2025-06", "2025-07")), ("2025-07", "2025-08", "2025-09"),
    ),
])
def test_compare_periods_design_example(month, previous, recent, first_use, previous_calendar):
    """設計書の9月と12月の例で、前の切り詰めと最初の期間の条件を確かめる。"""
    start = cross_org.usage_start("2025-02", "2025-05")
    assert start == "2025-05"
    periods = cross_org.compare_periods(month, early=None, usage_start=start)
    assert periods.previous == Period(previous)
    assert periods.recent == Period(recent)
    assert periods.first_use == first_use
    assert periods.previous_calendar == Period(previous_calendar)


@pytest.mark.parametrize("rollout", [None, "2025-01"])
def test_usage_start_uses_record_start_when_rollout_is_unset_or_earlier(rollout):
    """導入月が無いか記録より早ければ、記録の初月が利用の起点になる。"""
    assert cross_org.usage_start("2025-02", rollout) == "2025-02"


def test_periods_without_usage_start():
    """起点を決められなくても、暦で取る期間は残る。"""
    start = cross_org.usage_start(None, "2025-05")
    assert start is None
    periods = cross_org.compare_periods(
        "2025-09", early=("2024-11", "2025-02"), usage_start=start,
    )
    assert periods.early == Period(("2024-11", "2024-12", "2025-01", "2025-02"))
    assert periods.previous_calendar == Period(("2025-04", "2025-05", "2025-06"))
    assert periods.recent == Period(("2025-07", "2025-08", "2025-09"))
    assert periods.previous == periods.first_use == Period((), Reason.NO_USAGE_START)


def test_periods_with_late_usage_start():
    """起点が直近にある場合は、暦どおりの前だけが残る。"""
    periods = cross_org.compare_periods("2025-09", early=None, usage_start="2025-07")
    assert periods.previous == periods.first_use == Period((), Reason.BEFORE_USAGE_START)
    assert periods.early == Period((), Reason.EARLY_NOT_SET)
    assert periods.previous_calendar == Period(("2025-04", "2025-05", "2025-06"))
    assert periods.recent == Period(("2025-07", "2025-08", "2025-09"))


def test_first_spend_does_not_shorten_calendar_period(make_input, cfg):
    """月別の行は最初の支出で始まり、比較期間は暦のまま。"""
    input_dir = make_input(
        {"2025-09": [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Premium"], "2025-09", org="org-a",
    )
    result = _org(cfg, input_dir, "2025-09").data.organizations[0]
    assert result.months == (OrganizationMonth("2025-09", 1, 10),)
    assert result.periods.recent == Period(("2025-07", "2025-08", "2025-09"))


def test_count_all_products_once_per_seated_person_across_workspaces(make_input, cfg):
    """両スペースの全製品を足し、席だけの人を数え、席の無い利用を除く。"""
    _workspace_config(cfg, "main", "second")
    month = "2025-09"
    main_spend = [spend_row(_EMAIL, 1.0)] * 15 + [spend_row(_EMAIL, 1.0, product="Other")] * 5
    main_spend += [spend_row("unassigned@x.jp", 1.0)] * 3
    input_dir = make_input(
        {month: main_spend},
        [_EMAIL + ",Premium", "idle@x.jp,Standard", "unassigned@x.jp,Unassigned"],
        month, org="org-a", workspace="main",
    )
    make_input(
        {month: [spend_row(_EMAIL, 1.0)] * 10}, [_EMAIL + ",Standard"],
        month, org="org-a", workspace="second",
    )
    data = _org(cfg, input_dir, month).data
    row, = data.organizations[0].months
    assert row == OrganizationMonth(month, 2, 300)
    assert row.requests_per_seat == 150
    assert row.reasons == {}
    assert data.issues == ()


def test_zero_seats_has_no_denominator_and_no_issue(make_input, cfg):
    """0席では回数は0で、割り算の欄だけに理由を持つ。"""
    month = "2025-09"
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Unassigned"], month, org="org-a",
    )
    data = _org(cfg, input_dir, month).data
    row, = data.organizations[0].months
    assert row == OrganizationMonth(month, 0, 0)
    assert row.requests_per_seat is None
    assert row.reasons == {"requests_per_seat": Reason.NO_SEATS}
    assert data.issues == ()


@pytest.mark.parametrize("positive", [False, True])
def test_unknown_requests_keeps_seats_and_uses_known_people_for_start(make_input, cfg, positive):
    """回数が不明でも席を残し、記録の初月は個人の確定した回数で決める。"""
    month = "2025-09"
    spend = [_unknown_spend_row(_EMAIL)]
    if positive:
        spend.append(spend_row("other@x.jp", 1.0))
    input_dir = make_input(
        {month: spend}, [_EMAIL + ",Premium", "other@x.jp,Standard"],
        "2025-08", org="org-a",
    )
    data = _org(cfg, input_dir, month).data
    org, = data.organizations
    row, = org.months
    assert row == OrganizationMonth(month, 2, None, Reason.UNKNOWN_REQUESTS)
    assert row.requests_per_seat is None
    assert row.reasons == {
        "requests": Reason.UNKNOWN_REQUESTS, "requests_per_seat": Reason.UNKNOWN_REQUESTS,
    }
    assert org.record_start == (month if positive else None)
    assert data.issues == (
        Issue(month, "org-a", None, Material.SPEND, _ALL[1:], Reason.UNKNOWN_REQUESTS),
        Issue(month, "org-a", None, Material.MEMBERS, _ALL, Reason.DISTANT_MEMBERS, "2025-08"),
    )


@pytest.mark.parametrize(("period", "reason"), [
    (None, Reason.NO_SPEND),
    ("2025-09-01_to_2025-09-20", Reason.PARTIAL_SPEND),
    ("2025-09-30", Reason.UNCONFIRMED_SPEND),
])
def test_excludes_incomplete_target_without_analyzing(make_input, cfg, monkeypatch, period, reason):
    """外す組織はメンバー一覧がなくても分析せず、残る組織の結果を返す。"""
    month = "2025-09"
    input_dir = make_input({month if period else "2025-08": [spend_row(_EMAIL, 1.0)]},
                           org="org-a")
    if period:
        _rename_spend(input_dir / "org-a", month, period)
    make_input({month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], month, org="org-b")
    original = analyze.analyze_org

    def analyze_included_only(source, month, cfg, org):
        assert org == "org-b"
        return original(source, month, cfg, org)

    monkeypatch.setattr(analyze, "analyze_org", analyze_included_only)
    result = cross_org.build([(org, input_dir / org) for org in ("org-a", "org-b")], month, cfg)
    assert [org.name for org in result.data.organizations] == ["org-b"]
    assert result.data.issues == (Issue(month, "org-a", None, Material.SPEND,
                                        ("organization",), reason),)


def test_missing_target_workspace_stops(make_input, cfg):
    """対象月に開始済みの副だけ支出が無ければ、理由を添えて停止する。"""
    _workspace_config(cfg, "main", "second")
    month = "2025-09"
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], month,
        org="org-a", workspace="main",
    )
    make_input(
        {"2025-08": [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], "2025-08",
        org="org-a", workspace="second",
    )
    with pytest.raises(ValueError, match=r"^org-a: .*second.*2025-09.*0回") as exc:
        _org(cfg, input_dir, month)
    assert "--allow-missing-workspace" not in str(exc.value)
    assert str(exc.value).count("org-a: ") == 1
    assert isinstance(exc.value.__cause__, FileNotFoundError)


@pytest.mark.parametrize(("problem", "message"), [
    ("old_columns", "spend_2025-08.csv"),
    ("cross_month_range", "期間が月をまたぐ"),
    ("no_members", "メンバー一覧"),
])
def test_input_errors_stop_with_organization_prefix(make_input, cfg, problem, message):
    """対象月の分析を妨げる過去と現在の入力の誤りは、組織名を添えて伝える。"""
    month = "2025-09"
    members = None if problem == "no_members" else [_EMAIL + ",Standard"]
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)], "2025-08": [spend_row(_EMAIL, 1.0)]},
        members, month, org="org-a",
    )
    directory = input_dir / "org-a"
    if problem == "old_columns":
        (directory / "spend" / "spend_2025-08.csv").write_text(
            "Email\n" + _EMAIL + "\n", encoding="utf-8", newline="\n",
        )
    if problem == "cross_month_range":
        _rename_spend(directory, "2025-08", "2025-08-01_to_2025-09-01")

    with pytest.raises(ValueError, match=r"^org-a: ") as exc:
        _org(cfg, input_dir, month)
    assert message in str(exc.value)
    assert str(exc.value).count("org-a: ") == 1


def test_past_missing_partial_unconfirmed_and_failed_months(make_input, cfg, monkeypatch):
    """過去の月の欠けをひと月ずつ区別し、例外の文を別に返す。"""
    good_months = ("2025-02", "2025-07")
    spend_months = (*good_months, "2025-04", "2025-05", "2025-06")
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)] for month in spend_months},
        [_EMAIL + ",Standard"], "2025-07", org="org-a",
    )
    make_input({}, [_EMAIL + ",Standard"], "2025-02", org="org-a")
    _rename_spend(input_dir / "org-a", "2025-04", "2025-04-10_to_2025-04-30")
    _rename_spend(input_dir / "org-a", "2025-05", "2025-05-31")
    original = analyze.analyze_org

    def analyze_except_june(source, month, cfg, org):
        if month == "2025-06":
            raise ValueError("合成の分析エラー")
        return original(source, month, cfg, org)

    monkeypatch.setattr(analyze, "analyze_org", analyze_except_june)
    built = _org(cfg, input_dir, "2025-07")
    expected_reasons = {
        "2025-03": Reason.NO_SPEND,
        "2025-04": Reason.PARTIAL_SPEND,
        "2025-05": Reason.UNCONFIRMED_SPEND,
        "2025-06": Reason.ANALYSIS_FAILED,
    }
    org, = built.data.organizations
    assert org.months == (
        OrganizationMonth("2025-02", 1, 10),
        *(OrganizationMonth(m, None, None, r) for m, r in expected_reasons.items()),
        OrganizationMonth("2025-07", 1, 10),
    )
    assert [issue.reason for issue in built.data.issues] == list(expected_reasons.values())
    assert all(issue.affects == _ALL and issue.workspace is None for issue in built.data.issues)
    assert built.data.issues[-1].material is Material.ANALYSIS
    assert built.failures == (cross_org.AnalysisFailure("org-a", "2025-06", "合成の分析エラー"),)


def test_workspace_start_and_spend_issues_take_precedence_over_skipped(make_input, cfg):
    """開始後のスペースだけを調べ、欠けで説明できる月は分析失敗を重ねない。"""
    _workspace_config(cfg, "main", "second")
    for workspace, months in (
        ("main", ("2025-02", "2025-05", "2025-06", "2025-08")),
        ("second", ("2025-05", "2025-08")),
    ):
        for month in months:
            input_dir = make_input(
                {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], month,
                org="org-a", workspace=workspace,
            )
    _rename_spend(input_dir / "org-a" / "main", "2025-06", "2025-06-01_to_2025-06-20")

    built = _org(cfg, input_dir, "2025-08")
    org, = built.data.organizations
    assert org.months == (
        OrganizationMonth("2025-02", 1, 10),
        OrganizationMonth("2025-03", None, None, Reason.NO_SPEND),
        OrganizationMonth("2025-04", None, None, Reason.NO_SPEND),
        OrganizationMonth("2025-05", 1, 20),
        OrganizationMonth("2025-06", None, None, Reason.NO_SPEND),
        OrganizationMonth("2025-07", None, None, Reason.NO_SPEND),
        OrganizationMonth("2025-08", 1, 20),
    )
    assert [(i.month, i.workspace, i.reason) for i in built.data.issues] == [
        ("2025-03", "main", Reason.NO_SPEND),
        ("2025-04", "main", Reason.NO_SPEND),
        ("2025-06", "main", Reason.PARTIAL_SPEND),
        ("2025-06", "second", Reason.NO_SPEND),
        ("2025-07", "main", Reason.NO_SPEND),
        ("2025-07", "second", Reason.NO_SPEND),
    ]
    assert built.failures == ()


def test_single_nested_workspace_has_named_issues(make_input, cfg):
    """入れ子ではスペースが1つでも注意にフォルダ名を載せる。"""
    _workspace_config(cfg, "main")
    month = "2025-09"
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], "2025-08",
        org="org-a", workspace="main",
    )
    issue, = _org(cfg, input_dir, month).data.issues
    assert issue.workspace == "main"
    assert issue.reason is Reason.DISTANT_MEMBERS


@pytest.mark.parametrize(("selected", "source_date"), [
    ("2025-08", "2025-08"),
    ("2025-08-01_to_2025-08-31", "2025-08-31"),
    ("2025-10-08", "2025-10-08"),
    ("2025-10-07", None),
    ("2025-09-01", None),
])
def test_distant_members_uses_only_the_date(make_input, cfg, selected, source_date):
    """同月と翌月7日までを許し、離れた一覧は年月または末日だけを知らせる。"""
    month = "2025-09"
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], selected, org="org-a",
    )
    built = _org(cfg, input_dir, month)
    assert built.data.organizations[0].months == (OrganizationMonth(month, 1, 10),)
    assert built.data.issues == (
        (Issue(month, "org-a", None, Material.MEMBERS, _ALL, Reason.DISTANT_MEMBERS, source_date),)
        if source_date is not None else ()
    )


@pytest.mark.parametrize("partial", [False, True])
def test_record_start_skips_zero_and_partial_months(make_input, cfg, partial):
    """最初の月が全員0回か部分月なら、次の全月の正の利用を記録の初月にする。"""
    month = "2025-09"
    first_spend = [_EMAIL if partial else "nonmember@x.jp"]
    input_dir = make_input(
        {"2025-08": [spend_row(email, 1.0) for email in first_spend],
         month: [spend_row(_EMAIL, 1.0)]},
        [_EMAIL + ",Standard"], month, org="org-a",
    )
    make_input({}, [_EMAIL + ",Standard"], "2025-08", org="org-a")
    if partial:
        _rename_spend(input_dir / "org-a", "2025-08", "2025-08-01_to_2025-08-20")
    org, = _org(cfg, input_dir, month).data.organizations
    assert org.record_start == month
    assert org.months[0] == (
        OrganizationMonth("2025-08", None, None, Reason.PARTIAL_SPEND) if partial
        else OrganizationMonth("2025-08", 1, 0)
    )


def test_build_order_and_future_spend_do_not_change_result(make_input, cfg):
    """対象月より先の支出、設定と引数の組織順から集計結果を独立させる。"""
    month = "2025-09"
    cfg["organizations"] = {"org-a": {}, "org-b": {}}
    for name in cfg["organizations"]:
        input_dir = make_input(
            {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], month, org=name,
        )
    orgs = [(name, input_dir / name) for name in cfg["organizations"]]
    first = cross_org.build(orgs, month, cfg)
    make_input({"2025-10": [spend_row(_EMAIL, 1.0)] * 2}, org="org-a")
    cfg["organizations"] = dict(reversed(cfg["organizations"].items()))
    second = cross_org.build(reversed(orgs), month, cfg)
    assert second == first
    assert [org.name for org in second.data.organizations] == ["org-a", "org-b"]


def test_issues_are_sorted_by_month_before_organization(make_input, cfg):
    """注意は組織ごとにまとめず、月・組織の順に並べる。"""
    month = "2025-09"
    row = [spend_row(_EMAIL, 1.0)]
    make_input({month: row}, [_EMAIL + ",Standard"], "2025-08", org="org-a")
    input_dir = make_input(
        {"2025-07": row, month: row}, [_EMAIL + ",Standard"], month, org="org-b",
    )
    make_input({}, [_EMAIL + ",Standard"], "2025-07", org="org-b")
    built = cross_org.build([(org, input_dir / org) for org in ("org-a", "org-b")], month, cfg)
    assert [(i.month, i.organization, i.reason) for i in built.data.issues] == [
        ("2025-08", "org-b", Reason.NO_SPEND),
        (month, "org-a", Reason.DISTANT_MEMBERS),
    ]


def test_settings_apply_per_organization(make_input, cfg):
    """導入月と早い時期は組織ごとの設定を使う。"""
    month = "2025-09"
    for name in ("org-a", "org-b"):
        input_dir = make_input(
            {m: [spend_row(_EMAIL, 1.0)] for m in ("2025-02", month)},
            [_EMAIL + ",Standard"], month, org=name,
        )
        make_input({}, [_EMAIL + ",Standard"], "2025-02", org=name)
    cfg["organizations"] = {
        "org-a": {"cross_org": {"rollout": "2025-05", "early": ["2025-01", "2025-03"]}},
        "org-b": {"cross_org": {"rollout": "2025-03", "early": ["2025-02", "2025-03"]}},
    }
    orgs = [(name, input_dir / name) for name in cfg["organizations"]]
    a, b = cross_org.build(orgs, month, cfg).data.organizations
    assert a.record_start == b.record_start == "2025-02"
    assert a.rollout == a.usage_start == "2025-05"
    assert b.rollout == b.usage_start == "2025-03"
    assert a.periods.early.months == ("2025-01", "2025-02", "2025-03")
    assert b.periods.early.months == ("2025-02", "2025-03")
    assert a.periods.previous.months == ("2025-05", "2025-06")
    assert b.periods.previous.months == ("2025-04", "2025-05", "2025-06")


def test_cross_org_json_bytes_and_data_id(make_input, cfg, tmp_path):
    """数値の書式と印をバイトで固定し、置き場から独立し設定と回数に反応することを確認する。"""
    month = "2025-09"
    spend = {month: [spend_row(_EMAIL, 1.0)]}
    members = [_EMAIL + ",Standard", "other@x.jp,Standard", "idle@x.jp,Standard"]
    input_dir = make_input(spend, members, "2025-08", org="org-a")
    output = tmp_path / "reports" / "cross-org-data-202509.json"

    def write(source, path):
        report.write_cross_org_data(_org(cfg, source, month).data, path)
        return path.read_bytes()

    first = write(input_dir, output)
    expected = {
        "month": month,
        "rules": {
            "roles": ["エンジニア", "QA"], "min_people": 3, "min_early_prs": 1,
            "change_rate": 0.2, "check_rates": [0.1, 0.3], "min_pr_change": 1,
            "min_line_change": 100, "quick_minutes": 10, "slow_min_prs": 30,
            "slow_ratio": 2, "slow_without_one_ratio": 1.5,
            "commit_lookback_months": 3, "large_commit_lines": 5000,
            "min_request_change": 1000, "step_ratio": 1.3, "holidays": [],
            "primary_products": ["Claude Code"],
        },
        "calendar": {"months": [], "provisional_years": []},
        "organizations": [{
            "ref": ["org-a"],
            "rollout": None,
            "record_start": month,
            "usage_start": month,
            "periods": {
                "early": {"months": [], "reason": "early_not_set"},
                "first_use": {"months": [], "reason": "before_usage_start"},
                "previous": {"months": [], "reason": "before_usage_start"},
                "previous_calendar": {"months": ["2025-04", "2025-05", "2025-06"], "reason": None},
                "recent": {"months": ["2025-07", "2025-08", "2025-09"], "reason": None},
            },
            "months": [{
                "month": month, "seats": 3, "requests": 10,
                "requests_per_seat": 10 / 3, "reasons": {},
            }],
        }],
        "groups": [{
            "ref": ["org-a", "organization", ""], "table": "other", "people": 3,
            "compared": None, "reason": "github_not_configured", "missing": [], "prs": None,
            "lines": None, "prs_and_lines_increased": None, "primary_requests": None,
        }],
        "issues": [{
            "month": month, "ref": ["org-a"], "workspace": None, "material": "members",
            "affects": ["seats", "requests", "requests_per_seat"], "reason": "distant_members",
            "source_date": "2025-08", "source_months": [],
        }],
    }
    canonical = json.dumps(expected, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    expected["data_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert first == (json.dumps(expected, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    relocated = tmp_path / "another-input"
    shutil.copytree(input_dir, relocated)
    assert write(relocated, tmp_path / "another-output" / output.name) == first

    make_input({month: spend[month] * 2}, org="org-a")
    assert json.loads(write(input_dir, output))["data_id"] != expected["data_id"]
    make_input(spend, org="org-a")
    original_organizations = cfg["organizations"]
    cfg["organizations"] = {"org-a": {"cross_org": {"early": ["2025-01", "2025-03"]}}}
    assert json.loads(write(input_dir, output))["data_id"] != expected["data_id"]
    cfg["organizations"] = original_organizations
    cfg["cross_org"]["min_pr_change"] = 5
    with_new_rule = json.loads(write(input_dir, output))
    assert with_new_rule["rules"]["min_pr_change"] == 5
    assert with_new_rule["data_id"] != expected["data_id"]
    assert with_new_rule["organizations"] == expected["organizations"]
    assert with_new_rule["groups"] == expected["groups"]


def test_rules_use_configured_values(cfg):
    """比較条件には、既定値ではなく設定した値が入る。"""
    cfg["cross_org"].update({
        "roles": ["測定職"], "min_people": 4, "min_early_prs": 2, "change_rate": 0.25,
        "check_rates": [0.15, 0.4], "min_pr_change": 5, "min_line_change": 175,
        "quick_minutes": 17, "slow_min_prs": 45, "slow_ratio": 2.75, "slow_without_one_ratio": 1.25,
        "min_request_change": 450, "step_ratio": 1.75, "holidays": ["2025-05-06", "2025-01-01"],
    })
    cfg["product_policy"]["primary"] = [" Nebula CLI ", "Claude Code"]
    cfg["github"].update({"commit_lookback_months": 6, "large_commit_lines": 4100})
    assert cross_org.Rules.from_config(cfg) == cross_org.Rules(
        ("測定職",), 4, 2, 0.25, (0.15, 0.4), 5, 175, 17, 45, 2.75, 1.25, 6, 4100,
        450, 1.75, ("2025-01-01", "2025-05-06"), ("Nebula CLI", "Claude Code"),
    )


def test_cross_org_json_keeps_each_field_and_reason(tmp_path):
    """組織・集まり・PR と行の期間と月別値・比較条件と注意を取り違えずに書く。"""
    periods = cross_org.Periods(
        early=Period(("2025-01", "2025-02")),
        first_use=Period(("2025-05", "2025-06", "2025-07")),
        previous=Period(("2025-08", "2025-09")),
        previous_calendar=Period(("2025-07", "2025-08", "2025-09")),
        recent=Period(("2025-10", "2025-11", "2025-12")),
    )
    org = cross_org.Organization(
        "org-a", rollout="2025-04", record_start="2025-03", usage_start="2025-05",
        periods=periods, months=(
            OrganizationMonth("2025-10", None, None, Reason.PARTIAL_SPEND),
            OrganizationMonth("2025-11", 2, None, Reason.UNKNOWN_REQUESTS),
            OrganizationMonth("2025-12", 0, 0),
        ),
    )
    issue = Issue("2025-10", "org-a", "main", Material.SPEND, _ALL, Reason.PARTIAL_SPEND)
    prs = cross_org.GroupPrs(
        cross_org.PeriodValue(("2025-01", "2025-02"), 35, 2.5, 3.5),
        cross_org.PeriodValue(("2025-08", "2025-09"), 21, 1.5, 2.25),
        cross_org.PeriodValue(("2025-10", "2025-11", "2025-12"), 57, 4.5, 3.8),
        cross_org.Change(
            6, 5, 3, (cross_org.Check.PERSON, cross_org.Check.MONTH),
            ("2025-01", "2025-12"), (cross_org.Check.MONTH,),
        ),
        (
            cross_org.MonthValue("2025-01", 17, 2.5, 3.9, 0.8),
            cross_org.MonthValue("2025-08", None, None, None, reason=Reason.NO_CACHE),
            cross_org.MonthValue("2025-12", 23, 6, 5.7, 2.33),
        ),
        cross_org.PrDetails(35, 3.25, 12, 5, 46.5, 31, 2.75),
        cross_org.PrDetails(21, 4.25, 14, 7, 62.5, 17, 3.75),
        cross_org.PrDetails(57, 6.25, 22, 11, 73.5, 43, 4.75),
        cross_org.RepositoryGrowth(1.2, 0.35),
        cross_org.SlowerTail(True),
        cross_org.Trend(periods.early.months, 2.87, "2025-10"),
    )
    lines = cross_org.GroupLines(
        cross_org.PeriodValue(("2025-02",), 1920, 258, 320),
        cross_org.PeriodValue(("2025-09",), 2490, 381, 415),
        cross_org.PeriodValue(("2025-10", "2025-11", "2025-12"), 8622, 482, 479),
        cross_org.Change(8, 4, 2, (), (), (cross_org.Check.MONTH,)),
        (
            cross_org.MonthValue("2025-01", None, None, None, reason=Reason.NO_PREVIOUS_MONTH),
            cross_org.MonthValue("2025-02", 1920, 258, 321, 1.01),
            cross_org.MonthValue("2025-12", 2668, 445.5, 379, 1.73),
        ),
        cross_org.Trend(("2025-02",), 259, "2025-11"),
    )
    reason = Reason.MISSING_MATERIAL
    unavailable = cross_org.PeriodValue((), None, None, None, reason)
    requests = cross_org.GroupRequests(
        cross_org.PeriodValue(periods.first_use.months, 7001, 123, 234),
        cross_org.PeriodValue(periods.previous.months, 8345, 316, 402),
        cross_org.PeriodValue(periods.recent.months, 10987, 532, 476),
        cross_org.RequestDetails(3100, 0.44, cross_org.LinesPerRequest(("2025-05",), 3000, 2500)),
        cross_org.RequestDetails(4500, 0.54, cross_org.LinesPerRequest(("2025-08",), 2200, 4100)),
        cross_org.RequestDetails(6900, 0.63, cross_org.LinesPerRequest(("2025-12",), 2960, 5400)),
        (
            cross_org.MonthValue("2025-05", 3123, 189, 213, 1.07),
            cross_org.MonthValue("2025-12", 5345, 627, 551, 2.7),
        ),
        cross_org.Trend(periods.first_use.months, 187.2, "2025-09"), 9,
        cross_org.IncreasedPeople(4, 3, 2),
    )
    groups = (
        cross_org.Group(
            "org-a", adoption.GroupScope.TEAM, "Nebula-AI", 16, 14, None, (),
            prs, lines, 1, requests,
        ),
        cross_org.Group(
            "org-a", adoption.GroupScope.TEAM, "Comet", 15, 14, None, (),
            replace(
                prs, previous=unavailable,
                previous_details=cross_org.PrDetails(
                    None, None, None, None, None, None, None, Reason.MISSING_MATERIAL,
                ),
                repositories=cross_org.RepositoryGrowth(0.7, None, Reason.NOT_INCREASED),
                slower=cross_org.SlowerTail(None, Reason.TOO_FEW_PRS),
            ),
            replace(lines, early=unavailable, change=None), None,
            replace(
                requests, previous=unavailable, increased_people=None,
                previous_details=cross_org.RequestDetails(
                    None, None, cross_org.LinesPerRequest((), None, None, reason), reason,
                ),
            ),
        ),
        cross_org.Group(
            "org-b", adoption.GroupScope.DEPARTMENT, "架空推進3部", 4, None,
            Reason.MISSING_MATERIAL, (cross_org.MissingMaterial("2025-11", Material.GITHUB),), None,
            None, None, None,
        ),
    )
    rules = cross_org.Rules(
        ("測定職", "QA"), 4, 2, 0.25, (0.15, 0.4), 5, 175, 17, 45, 2.75, 1.25, 6, 4100,
        450, 1.75, ("2025-01-01", "2025-05-06"), ("Nebula CLI", "Claude Code"),
    )
    calendar = cross_org.BusinessCalendar((
        cross_org.BusinessMonth("2024-12", 22), cross_org.BusinessMonth("2025-02", 20),
    ), ("2024",))
    github_issue = cross_org.Issue(
        "2025-11", "org-a", None, Material.GITHUB, ("lines",), Reason.INCOMPLETE_LOOKBACK,
        source_months=("2025-07", "2025-09"),
    )
    issues = (issue, github_issue)
    path = tmp_path / "cross-org-data.json"
    report.write_cross_org_data(
        cross_org.CrossOrgData("2025-12", rules, calendar, (org,), groups, issues), path,
    )
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["rules"] == {
        "roles": ["測定職", "QA"], "min_people": 4, "min_early_prs": 2,
        "change_rate": 0.25, "check_rates": [0.15, 0.4], "min_pr_change": 5,
        "min_line_change": 175, "quick_minutes": 17, "slow_min_prs": 45,
        "slow_ratio": 2.75, "slow_without_one_ratio": 1.25,
        "commit_lookback_months": 6, "large_commit_lines": 4100,
        "min_request_change": 450, "step_ratio": 1.75, "holidays": ["2025-01-01", "2025-05-06"],
        "primary_products": ["Nebula CLI", "Claude Code"],
    }
    assert written["calendar"] == {
        "months": [
            {"month": "2024-12", "business_days": 22}, {"month": "2025-02", "business_days": 20},
        ],
        "provisional_years": ["2024"],
    }
    assert written["organizations"] == [{
        "ref": ["org-a"],
        "rollout": "2025-04",
        "record_start": "2025-03",
        "usage_start": "2025-05",
        "periods": {
            "early": {"months": ["2025-01", "2025-02"], "reason": None},
            "first_use": {"months": ["2025-05", "2025-06", "2025-07"], "reason": None},
            "previous": {"months": ["2025-08", "2025-09"], "reason": None},
            "previous_calendar": {"months": ["2025-07", "2025-08", "2025-09"], "reason": None},
            "recent": {"months": ["2025-10", "2025-11", "2025-12"], "reason": None},
        },
        "months": [
            {"month": "2025-10", "seats": None, "requests": None, "requests_per_seat": None,
             "reasons": dict.fromkeys(_ALL, "partial_spend")},
            {"month": "2025-11", "seats": 2, "requests": None, "requests_per_seat": None,
             "reasons": dict.fromkeys(_ALL[1:], "unknown_requests")},
            {"month": "2025-12", "seats": 0, "requests": 0, "requests_per_seat": None,
             "reasons": {"requests_per_seat": "no_seats"}},
        ],
    }]
    assert written["issues"] == [
        {
            "month": "2025-10", "ref": ["org-a"], "workspace": "main", "material": "spend",
            "affects": list(_ALL), "reason": "partial_spend", "source_date": None,
            "source_months": [],
        },
        {
            "month": "2025-11", "ref": ["org-a"], "workspace": None, "material": "github",
            "affects": ["lines"], "reason": "incomplete_lookback", "source_date": None,
            "source_months": ["2025-07", "2025-09"],
        },
    ]
    assert written["groups"][::2] == [
        {
            "ref": ["org-a", "team", "Nebula-AI"], "table": "main", "people": 16,
            "compared": 14, "reason": None, "missing": [],
            "prs": {
                "periods": {
                    "early": {
                        "months": ["2025-01", "2025-02"], "total": 35, "median": 2.5,
                        "mean": 3.5, "reason": None,
                        "details": {
                            "hours_median": 3.25, "hours_p90": 12, "quick": 5, "quick_rate": 5 / 35,
                            "additions_median": 46.5,
                            "existing": {"count": 31, "hours_median": 2.75},
                            "reason": None,
                        },
                    },
                    "previous": {
                        "months": ["2025-08", "2025-09"], "total": 21, "median": 1.5,
                        "mean": 2.25, "reason": None,
                        "details": {
                            "hours_median": 4.25, "hours_p90": 14, "quick": 7, "quick_rate": 7 / 21,
                            "additions_median": 62.5,
                            "existing": {"count": 17, "hours_median": 3.75},
                            "reason": None,
                        },
                    },
                    "recent": {
                        "months": ["2025-10", "2025-11", "2025-12"], "total": 57, "median": 4.5,
                        "mean": 3.8, "reason": None,
                        "details": {
                            "hours_median": 6.25, "hours_p90": 22,
                            "quick": 11, "quick_rate": 11 / 57, "additions_median": 73.5,
                            "existing": {"count": 43, "hours_median": 4.75},
                            "reason": None,
                        },
                    },
                },
                "change": {
                    "judgment": "mixed", "increased": 6, "small": 5, "decreased": 3,
                    "certain": False, "changed_by": ["person", "month"],
                    "changed_months": ["2025-01", "2025-12"], "untestable": ["month"],
                },
                "months": [
                    {"month": "2025-01", "total": 17, "median": 2.5, "mean": 3.9,
                     "adjusted_ratio": 0.8, "reason": None},
                    {"month": "2025-08", "total": None, "median": None, "mean": None,
                     "adjusted_ratio": None, "reason": "no_cache"},
                    {"month": "2025-12", "total": 23, "median": 6, "mean": 5.7,
                     "adjusted_ratio": 2.33, "reason": None},
                ],
                "trend": {"base_months": ["2025-01", "2025-02"], "adjusted_base": 2.87,
                          "step_month": "2025-10", "reason": None},
                "repositories": {"existing_growth": 1.2, "new_share": 0.35, "reason": None},
                "slower": {"value": True, "reason": None},
            },
            "lines": {
                "periods": {
                    "early": {
                        "months": ["2025-02"], "total": 1920, "median": 258, "mean": 320,
                        "reason": None,
                    },
                    "previous": {
                        "months": ["2025-09"], "total": 2490, "median": 381, "mean": 415,
                        "reason": None,
                    },
                    "recent": {
                        "months": ["2025-10", "2025-11", "2025-12"], "total": 8622, "median": 482,
                        "mean": 479, "reason": None,
                    },
                },
                "change": {
                    "judgment": "increased", "increased": 8, "small": 4, "decreased": 2,
                    "certain": False, "changed_by": [], "changed_months": [],
                    "untestable": ["month"],
                },
                "months": [
                    {"month": "2025-01", "total": None, "median": None, "mean": None,
                     "adjusted_ratio": None, "reason": "no_previous_month"},
                    {"month": "2025-02", "total": 1920, "median": 258, "mean": 321,
                     "adjusted_ratio": 1.01, "reason": None},
                    {"month": "2025-12", "total": 2668, "median": 445.5, "mean": 379,
                     "adjusted_ratio": 1.73, "reason": None},
                ],
                "trend": {"base_months": ["2025-02"], "adjusted_base": 259,
                          "step_month": "2025-11", "reason": None},
            },
            "prs_and_lines_increased": 1,
            "primary_requests": {
                "periods": {
                    "first_use": {
                        "months": ["2025-05", "2025-06", "2025-07"], "total": 7001,
                        "median": 123, "mean": 234, "reason": None,
                        "details": {
                            "top_requests": 3100, "top_share": 0.44, "reason": None,
                            "lines_per_request": {
                                "months": ["2025-05"], "lines": 3000, "requests": 2500,
                                "value": 1.2, "reason": None,
                            },
                        },
                    },
                    "previous": {
                        "months": ["2025-08", "2025-09"], "total": 8345, "median": 316,
                        "mean": 402, "reason": None,
                        "details": {
                            "top_requests": 4500, "top_share": 0.54, "reason": None,
                            "lines_per_request": {
                                "months": ["2025-08"], "lines": 2200, "requests": 4100,
                                "value": 2200 / 4100, "reason": None,
                            },
                        },
                    },
                    "recent": {
                        "months": ["2025-10", "2025-11", "2025-12"], "total": 10987,
                        "median": 532, "mean": 476, "reason": None,
                        "details": {
                            "top_requests": 6900, "top_share": 0.63, "reason": None,
                            "lines_per_request": {
                                "months": ["2025-12"], "lines": 2960, "requests": 5400,
                                "value": 2960 / 5400, "reason": None,
                            },
                        },
                    },
                },
                "months": [
                    {"month": "2025-05", "total": 3123, "median": 189, "mean": 213,
                     "adjusted_ratio": 1.07, "reason": None},
                    {"month": "2025-12", "total": 5345, "median": 627, "mean": 551,
                     "adjusted_ratio": 2.7, "reason": None},
                ],
                "trend": {"base_months": ["2025-05", "2025-06", "2025-07"], "adjusted_base": 187.2,
                          "step_month": "2025-09", "reason": None},
                "used_every_recent_month": 9,
                "increased_people": {"prs_increased": 4, "prs_small": 3, "prs_decreased": 2},
            },
        },
        {
            "ref": ["org-b", "department", "架空推進3部"], "table": "other", "people": 4,
            "compared": None, "reason": "missing_material",
            "missing": [{"month": "2025-11", "material": "github"}], "prs": None,
            "lines": None, "prs_and_lines_increased": None, "primary_requests": None,
        },
    ]
    partial = written["groups"][1]
    assert partial["ref"] == ["org-a", "team", "Comet"]
    empty = {"months": [], "total": None, "median": None, "mean": None,
             "reason": "missing_material"}
    assert partial["prs"]["periods"]["previous"] == {
        **empty, "details": {
            "hours_median": None, "hours_p90": None, "quick": None, "quick_rate": None,
            "additions_median": None, "existing": {"count": None, "hours_median": None},
            "reason": "missing_material",
        },
    }
    assert partial["prs"]["repositories"] == {
        "existing_growth": 0.7, "new_share": None, "reason": "not_increased",
    }
    assert partial["prs"]["slower"] == {"value": None, "reason": "too_few_prs"}
    assert partial["lines"]["periods"]["early"] == empty
    assert partial["lines"]["change"] is None and partial["prs_and_lines_increased"] is None
    partial_requests = partial["primary_requests"]
    assert partial_requests["periods"]["previous"] == {
        **empty, "details": {
            "top_requests": None, "top_share": None, "reason": "missing_material",
            "lines_per_request": {
                "months": [], "lines": None, "requests": None, "value": None,
                "reason": "missing_material",
            },
        },
    }
    assert partial_requests["increased_people"] is None
    content_id = written.pop("data_id")
    changed_group = replace(groups[0], people=17)
    changed = cross_org.CrossOrgData(
        "2025-12", rules, calendar, (org,), (changed_group, *groups[1:]), issues,
    )
    report.write_cross_org_data(changed, path)
    assert json.loads(path.read_text(encoding="utf-8"))["data_id"] != content_id


@pytest.mark.parametrize("requests", [float("nan"), float("inf"), float("-inf")])
def test_cross_org_json_rejects_nonfinite_numbers(make_input, cfg, tmp_path, requests):
    """非有限値はエラーになり、既存ファイルを置換しない。"""
    month = "2025-09"
    input_dir = make_input(
        {month: [spend_row(_EMAIL, 1.0)]}, [_EMAIL + ",Standard"], month, org="org-a",
    )
    data = _org(cfg, input_dir, month).data
    path = tmp_path / "report.json"
    report.write_cross_org_data(data, path)
    original = path.read_bytes()
    org, = data.organizations
    bad = replace(org, months=(OrganizationMonth(month, 1, requests),))
    with pytest.raises(ValueError, match="Out of range float"):
        report.write_cross_org_data(replace(data, organizations=(bad,)), path)
    assert path.read_bytes() == original


def test_cross_org_json_excludes_private_details(make_input, cfg, monkeypatch, tmp_path):
    """数値ファイルに個人情報・入力の場所・分析例外の文を入れない。"""
    month = "2025-09"
    input_dir = make_input(
        {m: [spend_row(_EMAIL, 1.0)] for m in ("2025-08", month)},
        [_EMAIL + ",Premium"], "2025-07", org="org-a",
    )
    people = tuple((f"synthetic-{i}@x.jp", f"fictional-login-{i}") for i in range(1, 4))
    recent = ("2025-07", "2025-08", month)
    make_input(
        {current: [spend_row(email, 1.0) for email, _ in people] for current in recent},
        [f"{email},Standard" for email, _ in people], month, org="org-b",
    )
    make_input({}, [f"{email},Standard" for email, _ in people], "2025-07", org="org-b")
    make_input({}, [f"{email},Standard" for email, _ in people], "2025-08", org="org-b")
    early = ("2025-01", "2025-02")
    cfg["organizations"]["org-b"] = {"github_org": GH_ORG, "cross_org": {"early": list(early)}}
    write_members_info(
        input_dir, "org-b", [(email, "", "Nebula-AI", "QA", login) for email, login in people],
    )
    with_prs = dict.fromkeys((login for _, login in people), 3)
    for current in calendar_months.month_range("2024-10", month):
        counts = with_prs if current in (*early, month) else {}
        write_month_prs(input_dir, current, counts, org="org-b")
    original = analyze.analyze_org
    problem = "合成の詳細エラー"

    def analyze_except_august(source, month, cfg, org):
        if org == "org-a" and month == "2025-08":
            raise ValueError(f"{problem} {input_dir} {_EMAIL}")
        return original(source, month, cfg, org)

    monkeypatch.setattr(analyze, "analyze_org", analyze_except_august)
    result = cross_org.build([(name, input_dir / name) for name in ("org-a", "org-b")], month, cfg)
    assert result.failures[0].message == f"{problem} {input_dir} {_EMAIL}"
    assert [issue.reason for issue in result.data.issues] == [
        Reason.ANALYSIS_FAILED, Reason.DISTANT_MEMBERS,
    ]
    group, = result.data.groups
    assert group.table == "main"
    assert group.compared >= 3 and group.prs.recent.total > 0
    data_path, html_path = tmp_path / "cross-org-data.json", tmp_path / "cross-org.html"
    report.write_cross_org_data(result.data, data_path)
    report.write_cross_org_html(result.data, html_path)
    private_people = tuple(value for email, login in people for value in (email, login))
    for path in (data_path, html_path):
        content = path.read_text(encoding="utf-8")
        assert "Nebula-AI" in content
        assert all(value not in content for value in (
            _EMAIL, _EMAIL.split("@")[0], str(input_dir), problem, *private_people, "repo-a", GH_ORG,
        ))


@pytest.mark.parametrize(("reason", "message"), [
    (Reason.NO_SPEND, "支出レポートがまだ無い"),
    (Reason.PARTIAL_SPEND, "支出レポートが1か月分に足りない"),
    (Reason.UNCONFIRMED_SPEND, "支出レポートが1か月分あるかをファイル名から確かめられない"),
])
def test_issue_text_for_excluded_organization(reason, message):
    """除外した組織の注意には、外したことと支出の状態を明記する。"""
    issue = Issue("2025-09", "org-a", None, Material.SPEND, ("organization",), reason)
    assert report.cross_org_issue_text(issue) == (
        f"org-a: 2025-09 の{message}ため、この組織を分析から外しました"
    )


@pytest.mark.parametrize(("reason", "material", "detail"), [
    (Reason.NO_SPEND, Material.SPEND, " の支出レポートが無いため、この月の席と利用の値を空欄にしました"),
    (Reason.PARTIAL_SPEND, Material.SPEND,
     " の支出レポートが1か月分に足りないため、この月の席と利用の値を空欄にしました"),
    (Reason.UNCONFIRMED_SPEND, Material.SPEND,
     " の支出レポートが1か月分あるかをファイル名から確かめられないため、この月の席と利用の値を空欄にしました"),
    (Reason.ANALYSIS_FAILED, Material.ANALYSIS, " を分析できないため、この月の席と利用の値を空欄にしました"),
    (Reason.UNKNOWN_REQUESTS, Material.SPEND, " は回数の決まらない人がいるため、この月の利用の値を空欄にしました"),
    (Reason.DISTANT_MEMBERS, Material.MEMBERS,
     " の席は 2025-08 のメンバー一覧で数えました（月末から離れているため、当時の席と違うことがあります）"),
    (Reason.NO_CACHE, Material.GITHUB, " の GitHub のキャッシュが無いため、"),
    (Reason.NO_REPOSITORY_LIST, Material.GITHUB,
     " の GitHub のキャッシュに repository の一覧が無いため、"),
    (Reason.INCOMPLETE_CACHE, Material.GITHUB, " の GitHub の収集が完了していないため、"),
    (Reason.NO_COMMITS, Material.GITHUB,
     " の GitHub のキャッシュがコミットを持たないため、この月のマージした行の値を空欄にしました"),
    (Reason.NO_PREVIOUS_MONTH, Material.GITHUB,
     (" の直前の月の GitHub のキャッシュが無いかコミットを持たないため、"
      "この月のマージした行の値を空欄にしました")),
    (Reason.INCOMPLETE_LOOKBACK, Material.GITHUB,
     (" のマージした行は、2025-07・2025-08 の GitHub のキャッシュがそろっていないため、"
      "前の月までに数えた行との重複を除き切れていないことがあります")),
    (Reason.TRUNCATED_COMMITS, Material.GITHUB,
     ("2025-07・2025-08 のマージした行は、コミットが250件を超える PR があるため、"
      "保存した250件までのコミットで数えました")),
    (Reason.LATER_MEMBERS_INFO, Material.MEMBERS_INFO,
     (" の所属・職種・GitHub ID は 2025-10-01 の members-info の記入を使いました"
      "（対象月の末日より後のため、当時と違うことがあります）")),
])
def test_issue_text_for_month(reason, material, detail):
    """各注意の文と、スペースがあるときの表示を確かめる。"""
    source_date = {
        Reason.DISTANT_MEMBERS: "2025-08", Reason.LATER_MEMBERS_INFO: "2025-10-01",
    }.get(reason)
    source_months = (
        ("2025-07", "2025-08")
        if reason in (Reason.INCOMPLETE_LOOKBACK, Reason.TRUNCATED_COMMITS) else ()
    )
    affects = {
        Reason.UNKNOWN_REQUESTS: _ALL[1:], Reason.LATER_MEMBERS_INFO: ("groups",),
        Reason.NO_COMMITS: ("lines",), Reason.NO_PREVIOUS_MONTH: ("lines",),
        Reason.INCOMPLETE_LOOKBACK: ("lines",), Reason.TRUNCATED_COMMITS: ("lines",),
    }.get(reason, ("prs", "lines") if material is Material.GITHUB else _ALL)
    issue = Issue("2025-09", "org-a", None, material, affects, reason, source_date, source_months)
    expected = detail
    if affects == ("prs", "lines"):
        expected += "この月の PR とマージした行の値を空欄にしました"
        assert report.cross_org_issue_text(replace(issue, affects=("compared", *affects))) == (
            f"org-a: 2025-09{detail}チームごとの変化を比べられません"
        )
    elif reason in (Reason.NO_SPEND, Reason.PARTIAL_SPEND, Reason.UNCONFIRMED_SPEND,
                    Reason.ANALYSIS_FAILED):
        compared = detail.replace(
            "この月の席と利用の値を空欄にしました",
            "この月の席と利用の値を空欄にし、チームごとの変化も比べられません",
        )
        changed = replace(issue, affects=(*_ALL, "compared", "prs", "lines"))
        assert report.cross_org_issue_text(changed) == f"org-a: 2025-09{compared}"
    month = "" if reason is Reason.TRUNCATED_COMMITS else "2025-09"
    assert report.cross_org_issue_text(issue) == f"org-a: {month}{expected}"
    if reason is Reason.DISTANT_MEMBERS:
        assert report.cross_org_issue_text(replace(issue, workspace="main")) == (
            f"org-a（main）: 2025-09{detail}"
        )


@pytest.mark.parametrize("reason", [
    Reason.EARLY_NOT_SET, Reason.NO_USAGE_START, Reason.BEFORE_USAGE_START,
    Reason.NOT_BEFORE_PREVIOUS, Reason.NO_SEATS,
    Reason.GITHUB_NOT_CONFIGURED, Reason.NO_ROLE_OR_GITHUB_ID, Reason.EARLY_OVERLAPS_RECENT,
    Reason.MISSING_MATERIAL, Reason.TOO_FEW_PEOPLE,
    Reason.NO_PRS, Reason.NOT_INCREASED, Reason.TOO_FEW_PRS, Reason.NO_RATIO,
    Reason.NO_REQUESTS, Reason.ZERO_BASE, Reason.TOO_FEW_MONTHS,
])
def test_issue_text_rejects_reasons_that_are_not_issues(reason):
    """期間・分母ゼロ・集まりだけの理由は注意の文にしない。"""
    with pytest.raises(ValueError, match="注意に使う理由ではありません"):
        report.cross_org_issue_text(Issue("2025-09", "org-a", None, Material.SPEND, _ALL, reason))


@pytest.mark.parametrize(("seats", "requests", "reason"), [
    (None, 10, None),
    (None, None, None),
    (None, None, Reason.UNKNOWN_REQUESTS),
    (0, None, Reason.UNKNOWN_REQUESTS),
    (0, 10, None),
    (0, 0, Reason.NO_SEATS),
    (1, None, None),
    (1, 10, Reason.UNKNOWN_REQUESTS),
    (-1, 0, None),
])
def test_organization_month_rejects_inconsistent_fields(seats, requests, reason):
    """欠けの理由と値の組が不正なら作成を拒む。"""
    with pytest.raises(ValueError, match="組み合わせが不正"):
        OrganizationMonth("2025-09", seats, requests, reason)


def test_issue_text_for_unknown_primary_requests():
    """主製品の回数だけに影響する注意にはチームの使う量と書く。"""
    issue = Issue(
        "2025-09", "org-a", None, Material.SPEND, ("primary_requests",), Reason.UNKNOWN_REQUESTS,
    )
    assert report.cross_org_issue_text(issue) == (
        "org-a: 2025-09 は主製品の回数の決まらない人がいるため、"
        "チームの使う量の値を空欄にしました"
    )


@pytest.mark.parametrize(("months", "expected"), [
    (("2025-03", "2025-04", "2025-05"), "2025-03〜2025-05"),
    (("2025-03", "2025-04"), "2025-03・2025-04"),
    (("2025-11", "2025-12", "2026-01"), "2025-11〜2026-01"),
    (("2025-03", "2025-05", "2025-06", "2025-07", "2025-10", "2025-11"),
     "2025-03・2025-05〜2025-07・2025-10・2025-11"),
])
@pytest.mark.parametrize("reason", [Reason.INCOMPLETE_LOOKBACK, Reason.TRUNCATED_COMMITS])
def test_issue_text_groups_source_months(months, expected, reason):
    """該当月が3か月以上続く場合だけ、注意に範囲で記す。"""
    issue = Issue("2026-02", "org-a", None, Material.GITHUB, ("lines",), reason,
                  source_months=months)
    text = report.cross_org_issue_text(issue)
    if reason is Reason.TRUNCATED_COMMITS:
        assert text.startswith(f"org-a: {expected} のマージした行は、")
    else:
        assert text.startswith(f"org-a: 2026-02 のマージした行は、{expected} の GitHub")


@pytest.mark.parametrize(("reason", "minimum", "expected"), [
    (Reason.GITHUB_NOT_CONFIGURED, 3, "GitHub の設定がない"),
    (Reason.NO_ROLE_OR_GITHUB_ID, 3, "職種か GitHub ID の記入がない"),
    (Reason.EARLY_NOT_SET, 3, "早い時期の指定がない"),
    (Reason.EARLY_OVERLAPS_RECENT, 3, "早い時期と直近が重なる"),
    (Reason.MISSING_MATERIAL, 3, "材料が足りない"),
    (Reason.TOO_FEW_PEOPLE, 3, "比べられる人が3人未満"),
    (Reason.TOO_FEW_PEOPLE, 4, "比べられる人が4人未満"),
])
def test_group_reason_text_uses_design_terms(reason, minimum, expected):
    """比べられない理由と設定に応じた人数を短い言葉で示す。"""
    assert group_reason_text(reason, minimum) == expected


def test_group_reason_text_groups_missing_materials():
    """同じ月に複数の材料が足りない場合も、材料の初出順に月をまとめる。"""
    missing = tuple(cross_org.MissingMaterial(month, material) for month, material in (
        ("2025-07", Material.SPEND), ("2025-07", Material.GITHUB),
        ("2025-08", Material.GITHUB), ("2025-09", Material.GITHUB),
        ("2025-09", Material.ANALYSIS),
    ))
    assert group_reason_text(Reason.MISSING_MATERIAL, 3, missing) == (
        "材料が足りない（2025-07 の支出レポート、2025-07〜2025-09 の GitHub のキャッシュ、"
        "2025-09 の分析結果）"
    )


@pytest.mark.parametrize(("years", "label"), [
    (("2025",), "2025"), (("2024", "2025"), "2024・2025"),
])
def test_provisional_calendar_text(years, label):
    """平日の休みが未指定の年を1行の注意に並べる。"""
    assert report.provisional_calendar_text(cross_org.BusinessCalendar((), years)) == (
        f"{label} 年は cross_org.holidays に平日の休みの指定が無いため、"
        "土日だけを除いて営業日を数えました（月ごとの伸びは暫定の値です）"
    )


@pytest.mark.parametrize(("early", "holidays", "other_notice", "provisional"), [
    (["2025-01", "2025-03"], [], False, True),
    (["2025-01", "2025-03"], [], True, True),
    (["2025-01", "2025-03"], ["2025-01-01"], False, False),
    ([], [], False, False),
])
def test_cli_prints_provisional_calendar_last(
    make_input, tmp_path, capsys, early, holidays, other_notice, provisional,
):
    """暫定の年があれば、ほかの注意の有無に関係なく注意欄の最後に出す。"""
    input_dir = _write_seats(make_input, _PEOPLE, _RECENT)
    write_members_info(input_dir, "org-a", _PEOPLE, date="2025-10-01" if other_notice else None)
    _write_caches(input_dir, _PEOPLE)
    config = tmp_path / "cross-org.yaml"
    config.write_text(yaml.safe_dump({
        "cross_org": {"holidays": holidays},
        "organizations": {"org-a": {"github_org": GH_ORG, "cross_org": {"early": early}}},
    }), encoding="utf-8", newline="\n")
    assert main([
        "cross-org", "--config", str(config), "--input-dir", str(input_dir),
        "--output-dir", str(tmp_path / "reports"), "--month", "2025-09",
    ]) == 0
    output = capsys.readouterr().out
    if provisional:
        notice = output.split("\n--- 注意 ---\n")[1].split("\n\n--- 出力 ---")[0].splitlines()
        assert len(notice) == 1 + other_notice
        assert notice[-1] == (
            "  ! 2025 年は cross_org.holidays に平日の休みの指定が無いため、"
            "土日だけを除いて営業日を数えました（月ごとの伸びは暫定の値です）"
        )
    else:
        assert "--- 注意 ---" not in output
