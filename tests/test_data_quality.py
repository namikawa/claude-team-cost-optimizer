import dataclasses
import json
import random
from pathlib import Path

import pandas as pd
import pytest

from seat_analyzer import ingest, otel_collect
from seat_analyzer.cli import main
from seat_analyzer.data_quality import (
    OtelCoverageStatus,
    _reason,
    github_config_issues,
    inspect_github,
    inspect_input,
    inspect_otel,
    issue_to_dict,
    issues_to_canonical_json,
    issues_to_json,
    members_info_issues,
    otel_coverage,
    otel_month_check,
    person_issues,
    sort_issues,
    workspace_config_issues,
    workspace_issues,
)
from seat_analyzer.domain import IssueCode, QualityIssue, Severity
from seat_analyzer.github_collect import GhFailure, GhResult, probe_github

from .conftest import CONFIG, SPEND_HEADER, requires_symlink, spend_row
from .test_otel_collect import MONTH as OTEL_MONTH, NOW, TARGET

EXPECTED_CODES = {
    # 入力
    "MISSING_SPEND",
    "MISSING_MEMBERS",
    "PARTIAL_MONTH",
    "MISSING_HISTORY_MONTH",
    "UNKNOWN_MODEL",
    "MODEL_PRICE_UNVERIFIED",
    "NUMERIC_PARSE_FAILED",
    "MEMBER_ROW_MISSING",
    "MEMBERS_INFO_UNREGISTERED",
    "MEMBERS_INFO_UNREADABLE",
    # Workspace
    "WORKSPACE_LAYOUT_MIXED",
    "WORKSPACE_CONFIG_MISMATCH",
    "WORKSPACE_PRIMARY_INVALID",
    "SECONDARY_ONLY_ACCOUNT",
    # Identity
    "IDENTITY_EMAIL_FALLBACK",
    "IDENTITY_CONFLICT",
    "GITHUB_MAPPING_MISSING",
    "GITHUB_MAPPING_DUPLICATE",
    # Seat/credit
    "SEAT_TYPE_UNKNOWN",
    "UNASSIGNED_WITH_USAGE",
    "SEAT_CHANGE_DETECTED",
    "RECENT_SEAT_CHANGE",
    "CREDIT_SETTING_UNKNOWN",
    "ADMIN_SNAPSHOT_STALE",
    # Browser
    "BROWSER_LOGIN_REQUIRED",
    "ADMIN_PAGE_CHANGED",
    "DOWNLOAD_FAILED",
    "DUPLICATE_DOWNLOAD",
    # GitHub
    "GH_NOT_AUTHENTICATED",
    "GH_ORG_NOT_ACCESSIBLE",
    "GH_PERMISSION_INCOMPLETE",
    "GH_RATE_LIMITED",
    "GH_PARTIAL_RESULT",
    "GITHUB_CONFIG_UNMATCHED",
    # OpenTelemetry
    "OTEL_COVERAGE_LOW",
    "OTEL_USER_MISSING",
    "OTEL_COVERAGE_UNAVAILABLE",
    # Policy
    "PROHIBITED_PRODUCT_OBSERVED",
    "CAPACITY_SIGNAL_UNAVAILABLE",
    "UNCLASSIFIED_PRODUCT_OBSERVED",
}


def test_issue_code_vocabulary_is_fixed():
    # __members__はaliasも列挙するため、別名の紛れ込みも検出できる
    members = IssueCode.__members__
    assert set(members) == EXPECTED_CODES
    assert len(members) == 40
    assert len(EXPECTED_CODES) == 40


def test_issue_code_value_equals_name():
    for name, member in IssueCode.__members__.items():
        assert name == member.name
        assert name == member.value


def _person_cfg(cfg):
    cfg["organizations"] = {"org-x": {"workspaces": {
        "main": {"primary": True}, "second": {"fixed_seat": "premium"},
    }}}
    return cfg


def test_history_gap_excludes_months_before_first_spend(cfg, make_input):
    root = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                      members=["a@x.jp,Premium"], org="org-x")
    issues = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    assert IssueCode.MISSING_HISTORY_MONTH not in {issue.code for issue in issues}
    make_input({"2026-04": [spend_row("a@x.jp", 10.0)]},
               org="org-x")
    issues = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    assert IssueCode.MISSING_HISTORY_MONTH in {issue.code for issue in issues}


@pytest.mark.parametrize(("hysteresis", "inside"), [(2, False), (3, True)])
def test_partial_month_warning_follows_judgment_window(cfg, make_input, hysteresis, inside):
    cfg["decision"]["version"] = "v1"
    cfg["decision"]["hysteresis_months"] = hysteresis
    root = make_input(
        {"2026-06": [spend_row("user@example.com", 10.0)]},
        members=["user@example.com,Premium"], org="org-x",
    )
    for month in ("04", "05", "06"):
        (root / "org-x" / "spend" / f"spend-2026-{month}-01-to-2026-{month}-15.csv").write_text(
            SPEND_HEADER + "\n" + spend_row("user@example.com", 10.0) + "\n",
            encoding="utf-8", newline="\n",
        )
    (root / "org-x" / "spend" / "spend_2026-06.csv").unlink()
    issues = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    partial = {issue.scope["month"]: issue for issue in issues
               if issue.code == IssueCode.PARTIAL_MONTH}
    assert set(partial) == {"2026-04", "2026-05", "2026-06"}
    for month, issue in partial.items():
        note = (
            "この月が判定窓に入るあいだは、正式分析で変更推奨を出しません"
            "（月中の一次判断は analyze --preview を使ってください）"
            if month != "2026-04" or inside else
            "判定窓の外の月なので、変更推奨の判定には使いません"
        )
        mon = month[-2:]
        days = 31 if mon == "05" else 30
        assert issue.message == (
            f"{month} は部分月データです（{mon}-01〜{mon}-15 の 15日分 / 暦上 {days}日）。{note}"
        )
        assert issue.severity == Severity.WARNING
        assert dict(issue.scope) == {
            "org": "org-x", "month": month, "days_observed": 15, "days_in_month": days,
        }


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_single_date_partial_month_warning_is_unchanged(cfg, make_input, version):
    cfg["decision"]["version"] = version
    root = make_input(
        {"2026-06": [spend_row("user@example.com", 10.0)]},
        members=["user@example.com,Premium"], org="org-x",
    )
    (root / "org-x" / "spend" / "spend_2026-06.csv").rename(
        root / "org-x" / "spend" / "spend-2026-06-15.csv")
    issues = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    partial = [issue for issue in issues if issue.code == IssueCode.PARTIAL_MONTH]
    assert len(partial) == 1
    assert partial[0].message == (
        "2026-06 のスペンドはファイル名が単日日付（06-15）のため、"
        "暦上 30日の全月データであることを確認できません。"
        "部分月であれば月額前提の判定で需要が過小評価されます"
        "（月中の一次判断は analyze --preview を使ってください）"
    )
    assert partial[0].severity == Severity.WARNING
    assert dict(partial[0].scope) == {
        "org": "org-x", "month": "2026-06", "snapshot_date": "2026-06-15", "days_in_month": 30,
    }


def test_person_issues_only_for_started_seated_secondary(cfg, make_input):
    cfg = _person_cfg(cfg)
    root = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                      members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("b@y.jp", 10.0)]},
               members=["b@y.jp,Premium", "c@y.jp,Unassigned"],
               org="org-x", workspace="second")
    issues = person_issues(root / "org-x", "2026-06", cfg, "org-x")
    assert len(issues) == 1
    assert issues[0].code == IssueCode.SECONDARY_ONLY_ACCOUNT
    assert issues[0].scope["workspace"] == "second"
    assert issues[0].scope["emails"] == ("b@y.jp",)
    assert "c@y.jp" not in issues[0].message
    assert person_issues(root / "org-x", None, cfg, "org-x") == []
    (root / "org-x" / "main" / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\na@x.jp,Premium\nb@y.jp,Standard\n",
        encoding="utf-8", newline="\n")
    assert person_issues(root / "org-x", "2026-06", cfg, "org-x") == []
    (root / "org-x" / "main" / "members" / "members_2026-06.csv").unlink()
    assert person_issues(root / "org-x", "2026-06", cfg, "org-x") == []


def test_person_issues_ignores_future_secondary_members(cfg, make_input):
    cfg = _person_cfg(cfg)
    root = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                      members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-07": [spend_row("b@y.jp", 10.0)]},
               members=["b@y.jp,Premium"], members_month="2026-07",
               org="org-x", workspace="second")
    assert person_issues(root / "org-x", "2026-06", cfg, "org-x") == []
    issues = inspect_input(root / "org-x" / "second", "2026-07", cfg, "org-x")
    assert IssueCode.MISSING_HISTORY_MONTH not in {issue.code for issue in issues}


def test_members_info_issues_include_started_union_without_workspace(cfg, make_input):
    cfg = _person_cfg(cfg)
    root = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                      members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("b@y.jp", 10.0)]},
               members=["b@y.jp,Premium"], org="org-x", workspace="second")
    org_input = root / "org-x"
    dirs = [org_input / "main", org_input / "second"]
    assert members_info_issues(org_input, "2026-06", cfg, "org-x", dirs) == []
    (org_input / "members-info.csv").write_text(
        "email,department\na@x.jp,架空部\n", encoding="utf-8", newline="\n")
    issues = members_info_issues(org_input, "2026-06", cfg, "org-x", dirs)
    assert len(issues) == 1
    assert issues[0].code == IssueCode.MEMBERS_INFO_UNREGISTERED
    assert issues[0].scope["emails"] == ("b@y.jp",)
    assert "workspace" not in issues[0].scope


def test_members_info_unreadable_is_issue_without_absolute_path(cfg, make_input):
    root = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                      members=["a@x.jp,Premium"], org="org-x")
    org_input = root / "org-x"
    (org_input / "members-info.csv").write_text(
        "department\n架空部\n", encoding="utf-8", newline="\n")
    issues = members_info_issues(org_input, "2026-06", cfg, "org-x", [org_input])
    assert len(issues) == 1 and issues[0].code == IssueCode.MEMBERS_INFO_UNREADABLE
    assert issues[0].severity == Severity.ERROR
    assert str(org_input) not in issues[0].message


def test_members_info_column_shift_is_unreadable_without_absolute_path(cfg, make_input):
    """members-info の列ずれを絶対パスを含まない読み取りエラー1件として報告する。"""
    root = make_input({"2026-06": [spend_row("a@example.com", 10.0)]},
                      members=["a@example.com,Premium"], org="org-x")
    org_input = root / "org-x"
    (org_input / "members-info.csv").write_text(
        "email,department,team\na@example.com,架空推進3部,Nebula-AI,確認済み\n",
        encoding="utf-8", newline="\n",
    )
    issues = members_info_issues(org_input, "2026-06", cfg, "org-x", [org_input])
    assert len(issues) == 1 and issues[0].code == IssueCode.MEMBERS_INFO_UNREADABLE
    assert issues[0].severity == Severity.ERROR
    assert "列の対応を決められません" in issues[0].message
    assert str(org_input) not in issues[0].message


def test_severity_has_only_error_and_warning():
    members = Severity.__members__
    assert list(members) == ["ERROR", "WARNING"]
    assert len(members) == 2
    for name, member in members.items():
        assert name == member.name
    assert [severity.value for severity in Severity] == ["error", "warning"]


def _issue(**kwargs):
    params = {
        "severity": Severity.WARNING,
        "code": IssueCode.PARTIAL_MONTH,
        "message": "部分月のデータです",
    }
    params.update(kwargs)
    return QualityIssue(**params)


def test_scope_is_optional_and_defaults_to_empty():
    assert dict(_issue().scope) == {}


def test_scope_rejects_nested_dict():
    with pytest.raises(TypeError) as excinfo:
        _issue(scope={"detail": {"count": 1}})

    assert "detail" in str(excinfo.value)
    assert "dict" in str(excinfo.value)


def test_scope_rejects_set():
    with pytest.raises(TypeError) as excinfo:
        _issue(scope={"emails": {"user1@example.com"}})

    assert "emails" in str(excinfo.value)
    assert "set" in str(excinfo.value)


def test_scope_rejects_non_scalar_element_in_list():
    with pytest.raises(TypeError) as excinfo:
        _issue(scope={"emails": ["user1@example.com", ["user2@example.com"]]})

    assert "emails" in str(excinfo.value)
    assert "list" in str(excinfo.value)


def test_scope_rejects_non_str_key():
    with pytest.raises(TypeError) as excinfo:
        _issue(scope={1: "one"})

    assert "int" in str(excinfo.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_scope_rejects_non_finite_float(value):
    with pytest.raises(ValueError) as excinfo:
        _issue(scope={"ratio": value})

    assert "ratio" in str(excinfo.value)


def test_scope_rejects_non_finite_float_in_list():
    with pytest.raises(ValueError) as excinfo:
        _issue(scope={"ratios": [0.5, float("nan")]})

    assert "ratios" in str(excinfo.value)


class _LyingFloat(float):
    """基底値は有限だが、変換フックが非有限値を返すfloatサブクラス。"""

    def __float__(self):
        return float("nan")


def test_scope_rejects_non_finite_float_from_conversion_hook():
    with pytest.raises(ValueError) as excinfo:
        _issue(scope={"ratio": _LyingFloat(2.5)})

    assert "ratio" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        _issue(scope={"ratios": [0.5, _LyingFloat(2.5)]})

    assert "ratios" in str(excinfo.value)


def test_scope_accepts_scalars_including_bool():
    issue = _issue(scope={"count": 3, "ratio": 0.5, "ok": True, "note": None})

    assert dict(issue.scope) == {"count": 3, "ratio": 0.5, "ok": True, "note": None}


def test_severity_and_code_must_be_enum_members():
    with pytest.raises(TypeError):
        _issue(severity="warning")
    with pytest.raises(TypeError):
        _issue(code="PARTIAL_MONTH")


def test_issue_is_frozen_and_scope_is_immutable():
    issue = _issue(scope={"emails": ["user1@example.com", "user2@example.com"]})

    assert dataclasses.is_dataclass(issue)
    assert issue.__dataclass_params__.frozen is True
    # listはtupleへ正準化される
    assert issue.scope["emails"] == ("user1@example.com", "user2@example.com")

    with pytest.raises(dataclasses.FrozenInstanceError):
        issue.message = "書き換え"
    with pytest.raises(TypeError):
        issue.scope["emails"] = ()
    with pytest.raises(TypeError):
        del issue.scope["emails"]


def test_source_mapping_change_does_not_affect_issue():
    source = {"emails": ["user1@example.com"]}
    issue = _issue(scope=source)
    source["emails"].append("user2@example.com")
    source["extra"] = 1

    assert dict(issue.scope) == {"emails": ("user1@example.com",)}


def test_equal_issues_are_hashable_and_equal():
    left = _issue(scope={"count": 2, "emails": ["user1@example.com"]})
    right = _issue(scope={"emails": ("user1@example.com",), "count": 2})

    assert left == right
    assert hash(left) == hash(right)
    assert len({left, right}) == 1


def _typed_scalar_issues(values):
    return [
        QualityIssue(
            severity=Severity.WARNING,
            code=IssueCode.NUMERIC_PARSE_FAILED,
            message="値の型で区別する",
            scope={"value": value},
        )
        for value in values
    ]


def test_scalar_types_are_distinguished_by_equality():
    true_issue, one_issue, float_issue = _typed_scalar_issues([True, 1, 1.0])

    assert true_issue != one_issue
    assert one_issue != float_issue
    assert true_issue != float_issue
    assert len({true_issue, one_issue, float_issue}) == 3


def test_dedup_by_set_keeps_json_deterministic():
    first = set(_typed_scalar_issues([True, 1, 1.0]))
    second = set(_typed_scalar_issues([1.0, 1, True]))

    text = issues_to_json(sort_issues(first))

    assert text == issues_to_json(sort_issues(second))
    # 型を明示して比較する（True == 1 == 1.0 のため値だけの比較では退行を検出できない）。
    # 並びはscopeのJSON文字列の辞書順で決まる（1.0 → 1 → true）
    decoded = [item["scope"]["value"] for item in json.loads(text)]
    assert [(type(value), value) for value in decoded] == [
        (float, 1.0),
        (int, 1),
        (bool, True),
    ]


def test_signed_zero_is_distinguished():
    positive, negative = _typed_scalar_issues([0.0, -0.0])

    assert positive != negative
    assert issues_to_json([positive]) != issues_to_json([negative])
    assert '"value": -0.0' in issues_to_json([negative])


class _UnhashableInt(int):
    __hash__ = None


class _TaggedStr(str):
    pass


def test_subclass_values_are_copied_to_builtin_types():
    issue = QualityIssue(
        severity=Severity.WARNING,
        code=IssueCode.NUMERIC_PARSE_FAILED,
        message=_TaggedStr("サブクラスのメッセージ"),
        scope={
            _TaggedStr("count"): _UnhashableInt(3),
            "values": [_UnhashableInt(1), _TaggedStr("x")],
        },
    )

    assert type(issue.message) is str
    assert [type(key) for key in issue.scope] == [str, str]
    assert type(issue.scope["count"]) is int
    assert [type(item) for item in issue.scope["values"]] == [int, str]
    # 組み込み型へ写しているので、ハッシュとJSON化が定義側の実装に左右されない
    assert isinstance(hash(issue), int)
    assert json.loads(issues_to_json([issue]))[0]["scope"] == {
        "count": 3,
        "values": [1, "x"],
    }


def test_issue_to_dict_key_order_and_scope_sorting():
    issue = _issue(
        severity=Severity.ERROR,
        code=IssueCode.IDENTITY_CONFLICT,
        scope={"emails": ["user2@example.com"], "affected": 1},
    )

    payload = issue_to_dict(issue)

    assert list(payload) == ["severity", "code", "message", "scope"]
    assert payload["severity"] == "error"
    assert payload["code"] == "IDENTITY_CONFLICT"
    assert list(payload["scope"]) == ["affected", "emails"]
    # tupleはJSON化のためlistへ戻す
    assert payload["scope"]["emails"] == ["user2@example.com"]


def _sample_issues(reverse_scope_keys=False):
    def scope(items):
        pairs = list(items.items())
        if reverse_scope_keys:
            pairs.reverse()
        return dict(pairs)

    return [
        QualityIssue(
            severity=Severity.WARNING,
            code=IssueCode.PARTIAL_MONTH,
            message="部分月のデータです",
            scope=scope({"month": "2026-06", "observed_days": 13}),
        ),
        QualityIssue(
            severity=Severity.ERROR,
            code=IssueCode.MISSING_SPEND,
            message="スペンドレポートがありません",
            scope=scope({"month": "2026-06", "org": "org-a"}),
        ),
        QualityIssue(
            severity=Severity.WARNING,
            code=IssueCode.PARTIAL_MONTH,
            message="部分月のデータです",
            scope=scope({"month": "2026-05", "observed_days": 20}),
        ),
        QualityIssue(
            severity=Severity.ERROR,
            code=IssueCode.IDENTITY_CONFLICT,
            message="Identityが競合しています",
            scope=scope({"affected": 2, "subject_ids": ["account:a1", "account:a2"]}),
        ),
    ]


def test_canonical_json_is_identical_regardless_of_input_order():
    first = _sample_issues()
    second = list(reversed(_sample_issues(reverse_scope_keys=True)))

    # 呼び出し側が整列しなくても、正準出力APIは入力順に依存しない
    assert issues_to_canonical_json(first) == issues_to_canonical_json(second)
    assert issues_to_canonical_json(first) == issues_to_json(sort_issues(first))


def test_issues_to_json_preserves_input_order():
    ordered = sort_issues(_sample_issues())
    reversed_issues = list(reversed(ordered))

    payload = json.loads(issues_to_json(reversed_issues))

    assert [item["code"] for item in payload] == [
        issue.code.value for issue in reversed_issues
    ]
    assert payload == [issue_to_dict(issue) for issue in reversed_issues]
    assert payload != json.loads(issues_to_json(ordered))


def test_sort_issues_is_stable_against_shuffling():
    expected = sort_issues(_sample_issues())
    rng = random.Random(0)

    for _ in range(10):
        shuffled = _sample_issues()
        rng.shuffle(shuffled)
        assert sort_issues(shuffled) == expected


def test_sort_issues_orders_error_before_warning():
    ordered = sort_issues(_sample_issues())

    assert [issue.severity for issue in ordered] == [
        Severity.ERROR,
        Severity.ERROR,
        Severity.WARNING,
        Severity.WARNING,
    ]
    # 同じseverityではcodeの文字列順、同じcodeではmessage・scopeの順になる
    assert [issue.code.value for issue in ordered] == [
        "IDENTITY_CONFLICT",
        "MISSING_SPEND",
        "PARTIAL_MONTH",
        "PARTIAL_MONTH",
    ]
    assert [issue.scope["month"] for issue in ordered[2:]] == ["2026-05", "2026-06"]


def test_json_keeps_japanese_message_unescaped():
    text = issues_to_json([_issue()])

    assert "部分月のデータです" in text
    assert "\\u" not in text


def test_identity_conflict_scope_round_trips_through_json():
    issue = QualityIssue(
        severity=Severity.ERROR,
        code=IssueCode.IDENTITY_CONFLICT,
        message="同一identityに複数のstable IDがあります",
        scope={
            "affected_count": 2,
            "emails": ["user1@example.com", "user2@example.com"],
            "subject_ids": ["account:a1", "user:u1"],
        },
    )

    payload = json.loads(issues_to_json([issue]))

    assert payload == [
        {
            "severity": "error",
            "code": "IDENTITY_CONFLICT",
            "message": "同一identityに複数のstable IDがあります",
            "scope": {
                "affected_count": 2,
                "emails": ["user1@example.com", "user2@example.com"],
                "subject_ids": ["account:a1", "user:u1"],
            },
        }
    ]


# --- 例外メッセージの正規化（doctor の message 決定性） ---


@pytest.mark.parametrize(
    ("input_dir", "text"),
    [
        (".", "data.csv: 列がありません"),
        ("a", "cannot parse header"),
        ("input", "spend.csv: 実ファイルのヘッダ: ['input tokens']"),
        ("入力", "入力ディレクトリの扱いを確認してください"),
    ],
)
def test_reason_keeps_relative_input_dir_text_intact(input_dir, text):
    # 相対指定はそれ自体が実行環境に依存しないため置換しない
    # （素朴な部分文字列置換だと無関係な語・ピリオドまで壊れる）
    assert _reason(ValueError(text), Path(input_dir)) == text


def test_reason_relativizes_absolute_paths(tmp_path):
    base = tmp_path / "input"
    reason = _reason(
        ValueError(f"{base}/spend/spend_2026-06.csv: 必須カラムが見つかりません"),
        base,
    )

    assert reason == "spend/spend_2026-06.csv: 必須カラムが見つかりません"
    assert str(base) not in reason


def test_reason_replaces_bare_absolute_path_with_fixed_label(tmp_path):
    base = tmp_path / "input"
    reason = _reason(FileNotFoundError(f"{base} に入力データがありません"), base)

    assert reason == "入力ディレクトリ に入力データがありません"


def test_reason_is_identical_across_different_absolute_locations(tmp_path):
    def _render(name: str) -> str:
        base = tmp_path / name / "input"
        return _reason(ValueError(f"{base}/spend: 読めません"), base)

    # 置換後に固定語が再置換されないことも兼ねて確認する
    assert _render("a") == _render("bbbbbbbbbb") == "spend: 読めません"


def test_reason_flattens_multiline_messages():
    assert _reason(ValueError("1行目\n  2行目\t3行目"), Path("input")) == "1行目 2行目 3行目"


@requires_symlink
def test_reason_relativizes_lexical_absolute_path_of_symlinked_input(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "link").symlink_to("data", target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    base = Path("link")
    # 相対symlinkでは absolute()（未解決）と resolve()（解決後）が一致しない
    assert str(base.absolute()) != str(base.resolve())

    for variant in (base.absolute(), base.resolve()):
        reason = _reason(ValueError(f"{variant}/spend/x.csv: 必須カラムなし"), base)
        assert reason == "spend/x.csv: 必須カラムなし"
        assert str(tmp_path) not in reason


def test_reason_relativizes_parent_relative_input_dir(tmp_path, monkeypatch):
    (tmp_path / "input").mkdir()
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    base = Path("../input")

    reason = _reason(ValueError(f"{base.absolute()}/spend: 読めません"), base)

    assert reason == "spend: 読めません"
    assert str(tmp_path) not in reason


# --- GitHub の検査（config で有効にした組織のみ） ---
#
# gh は一度も呼ばない。記録済みの応答を返す runner を差し込み、probe から issue までを
# 通して確かめる（probe の解釈と message の組み立ては、分かれていても1つの振る舞い）。

ORG = "org-a"
GH_ORG = "example-org"
MONTH = "2026-06"

# 正常な token の scope（PR の収集に必要な read:org と repo を含む）
GRANTED_SCOPES = "gist, read:org, repo, workflow"


def _api(status: int, headers: tuple[tuple[str, str], ...] = ()) -> GhResult:
    """`gh api -i` の応答（ヘッダ + 空行 + 本文）。"""
    lines = [f"HTTP/2.0 {status} -", *(f"{name}: {value}" for name, value in headers)]
    return GhResult(ok=200 <= status < 300, stdout="\n".join(lines) + "\n\n{}\n")


def _rate(core: int = 4999, graphql: int = 5000) -> GhResult:
    """`gh api rate_limit` の応答（残量を見るのは core と graphql の2区分）。"""
    payload = {
        "resources": {
            "core": {"limit": 5000, "remaining": core, "reset": 1700000000},
            "graphql": {"limit": 5000, "remaining": graphql, "reset": 1700003600},
            # 見ない区分（PR の検索は GraphQL で行うため REST の search は消費しない）
            "search": {"limit": 30, "remaining": 0, "reset": 1700003600},
        }
    }
    return GhResult(ok=True, stdout=json.dumps(payload))


class _FakeGh:
    """記録済みの応答を返す runner。呼び出しの並びを残す。"""

    def __init__(self, responses: dict[str, GhResult]):
        self._responses = responses
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, args):
        args = tuple(args)
        self.calls.append(args)
        # 引数の末尾（status / user / rate_limit / orgs/<名前>）で応答を引く
        return self._responses[args[-1]]

    @property
    def commands(self) -> list[str]:
        return [call[-1] for call in self.calls]


def _fake_gh(**overrides: GhResult) -> _FakeGh:
    """すべて正常な応答を返す runner（overrides で1つずつ差し替える）。

    キーは末尾の引数で、Organization は `orgs` で指す。
    """
    responses = {
        "status": GhResult(ok=True),
        "user": _api(200, (("X-Oauth-Scopes", GRANTED_SCOPES),)),
        "rate_limit": _rate(),
        f"orgs/{GH_ORG}": _api(200),
    }
    if "orgs" in overrides:
        responses[f"orgs/{GH_ORG}"] = overrides.pop("orgs")
    responses.update(overrides)
    return _FakeGh(responses)


def _members_csv(directory: Path, members: tuple[str, ...]) -> None:
    """メンバー一覧を置く（"email" だけなら Premium、"email,種別" ならその種別）。"""
    (directory / "members").mkdir(parents=True, exist_ok=True)
    (directory / "members" / f"members_{MONTH}.csv").write_text(
        "Email,Seat Type\n" + "".join(
            f"{row}\n" if "," in row else f"{row},Premium\n" for row in members
        ),
        encoding="utf-8", newline="\n",
    )


def _org_input(
    tmp_path: Path,
    members: tuple[str, ...] = ("a@x.jp",),
    mapping: tuple[str, ...] | None = ("a@x.jp,octo-example",),
    header: str = "email,GitHub ID",
) -> Path:
    """組織の入力ディレクトリ（メンバー一覧と、任意で members-info の対応表）。"""
    base = tmp_path / ORG
    _members_csv(base, members)
    if mapping is not None:
        (base / "members-info.csv").write_text(
            header + "\n" + "".join(f"{row}\n" for row in mapping),
            encoding="utf-8", newline="\n",
        )
    return base


def _inspect(input_dir: Path, cfg: dict, gh: _FakeGh,
             workspace_dirs: list[Path] | None = None) -> list[QualityIssue]:
    """GitHub の検査（workspace_dirs を省くと組織直下＝単一 workspace の組織）。"""
    probes = probe_github([GH_ORG], runner=gh)
    dirs = [input_dir] if workspace_dirs is None else workspace_dirs
    return inspect_github(input_dir, MONTH, cfg, ORG, GH_ORG, probes, dirs)


def _codes(issues) -> list[str]:
    return [issue.code.value for issue in issues]


def test_github_reports_nothing_when_everything_is_in_order(tmp_path, cfg):
    assert _inspect(_org_input(tmp_path), cfg, _fake_gh()) == []


def test_github_probes_are_called_once_each_in_a_fixed_order(tmp_path, cfg):
    """認証・scope・利用上限は token 単位なので1度ずつ。Organization は対象の分だけ。"""
    gh = _fake_gh()
    probe_github([GH_ORG, GH_ORG], runner=gh)

    assert gh.commands == ["status", "user", "rate_limit", f"orgs/{GH_ORG}"]


# --- 認証


@pytest.mark.parametrize(("result", "reason", "remedy"), [
    (GhResult(ok=False), "未認証", "gh auth login"),
    (GhResult(ok=False, failure=GhFailure.NOT_FOUND), "gh コマンドが見つかりません",
     "GitHub CLI を導入"),
    (GhResult(ok=False, failure=GhFailure.TIMEOUT), "制限時間内に応答がありません",
     "ネットワークの状態"),
    (GhResult(ok=False, failure=GhFailure.ERROR), "実行に失敗しました", "導入状態"),
])
def test_github_auth_failure_is_an_error(tmp_path, cfg, result, reason, remedy):
    issues = _inspect(_org_input(tmp_path), cfg, _fake_gh(status=result))

    assert _codes(issues) == ["GH_NOT_AUTHENTICATED"]
    assert issues[0].severity is Severity.ERROR
    assert reason in issues[0].message
    assert remedy in issues[0].message
    assert issues[0].scope["github_org"] == GH_ORG


def test_github_auth_failure_stops_the_other_probes(tmp_path, cfg):
    """根本原因1件だけを報告する（派生する参照失敗を並べない）。"""
    gh = _fake_gh(status=GhResult(ok=False))
    issues = _inspect(_org_input(tmp_path), cfg, gh)

    assert gh.commands == ["status"]
    assert _codes(issues) == ["GH_NOT_AUTHENTICATED"]


def test_github_mapping_is_checked_even_when_gh_is_unavailable(tmp_path, cfg):
    """対応表は gh と無関係なローカルの検査なので、認証できなくても見る。"""
    input_dir = _org_input(tmp_path, mapping=None)
    issues = _inspect(input_dir, cfg, _fake_gh(status=GhResult(ok=False)))

    assert _codes(issues) == ["GH_NOT_AUTHENTICATED", "GITHUB_MAPPING_MISSING"]


# --- Organization の参照


def test_github_org_not_found_is_an_error(tmp_path, cfg):
    issues = _inspect(_org_input(tmp_path), cfg, _fake_gh(orgs=_api(404)))

    assert _codes(issues) == ["GH_ORG_NOT_ACCESSIBLE"]
    assert issues[0].severity is Severity.ERROR
    assert "HTTP 404" in issues[0].message
    assert f"organizations.{ORG}.github_org" in issues[0].message


def test_github_org_forbidden_without_sso_header_is_not_accessible(tmp_path, cfg):
    issues = _inspect(_org_input(tmp_path), cfg, _fake_gh(orgs=_api(403)))

    assert _codes(issues) == ["GH_ORG_NOT_ACCESSIBLE"]
    assert "HTTP 403" in issues[0].message


def test_github_org_forbidden_with_sso_header_is_a_permission_issue(tmp_path, cfg):
    """SSO の未承認は権限の不足として区別する（綴りの確認を案内しない）。"""
    gh = _fake_gh(orgs=_api(403, (
        ("X-GitHub-SSO", "required; url=https://github.com/orgs/example-org/sso"),
    )))
    issues = _inspect(_org_input(tmp_path), cfg, gh)

    assert _codes(issues) == ["GH_PERMISSION_INCOMPLETE"]
    assert issues[0].severity is Severity.ERROR
    assert "SAML SSO" in issues[0].message


def test_github_sso_header_on_a_success_is_not_a_permission_issue(tmp_path, cfg):
    """同じヘッダは成功応答に partial-results として付くことがある。"""
    gh = _fake_gh(orgs=_api(200, (
        ("X-GitHub-SSO", "partial-results; organizations=1"),
    )))

    assert _inspect(_org_input(tmp_path), cfg, gh) == []


def test_github_org_probe_failure_names_the_classification_only(tmp_path, cfg):
    gh = _fake_gh(**{f"orgs/{GH_ORG}": GhResult(ok=False, failure=GhFailure.TIMEOUT)})
    issues = _inspect(_org_input(tmp_path), cfg, gh)

    assert _codes(issues) == ["GH_ORG_NOT_ACCESSIBLE"]
    assert "制限時間内に応答がありません" in issues[0].message


def test_github_unreadable_response_is_not_accessible(tmp_path, cfg):
    """応答として解釈できない出力を「参照できた」と読まない。"""
    gh = _fake_gh(orgs=GhResult(ok=True, stdout="なにかの出力\n"))
    issues = _inspect(_org_input(tmp_path), cfg, gh)

    assert _codes(issues) == ["GH_ORG_NOT_ACCESSIBLE"]


# --- scope


def test_github_missing_scope_is_an_error(tmp_path, cfg):
    gh = _fake_gh(user=_api(200, (("X-Oauth-Scopes", "gist, workflow"),)))
    issues = _inspect(_org_input(tmp_path), cfg, gh)

    assert _codes(issues) == ["GH_PERMISSION_INCOMPLETE"]
    assert issues[0].severity is Severity.ERROR
    assert "不足: read:org, repo" in issues[0].message
    assert list(issues[0].scope["missing_scopes"]) == ["read:org", "repo"]


def test_github_higher_scope_satisfies_the_required_one(tmp_path, cfg):
    """上位 scope だけを持つ token を権限不足と誤検出しない。"""
    gh = _fake_gh(user=_api(200, (("X-Oauth-Scopes", "admin:org, repo"),)))

    assert _inspect(_org_input(tmp_path), cfg, gh) == []


def test_github_without_the_scope_header_reports_nothing(tmp_path, cfg):
    """fine-grained PAT・GitHub App の token は scope を判定できない。"""
    gh = _fake_gh(user=_api(200))

    assert _inspect(_org_input(tmp_path), cfg, gh) == []


def test_github_empty_scope_header_is_a_permission_issue(tmp_path, cfg):
    """ヘッダが空なのは「scope が1つも無い」で、判定できないのとは別。"""
    gh = _fake_gh(user=_api(200, (("X-Oauth-Scopes", ""),)))

    assert _codes(_inspect(_org_input(tmp_path), cfg, gh)) == [
        "GH_PERMISSION_INCOMPLETE"
    ]


# --- 利用上限


def test_github_rate_limit_is_a_warning(tmp_path, cfg):
    issues = _inspect(_org_input(tmp_path), cfg, _fake_gh(rate_limit=_rate(core=0)))

    assert _codes(issues) == ["GH_RATE_LIMITED"]
    assert issues[0].severity is Severity.WARNING
    assert "core: 残り 0 / 上限 5000" in issues[0].message
    assert list(issues[0].scope["resources"]) == ["core"]


def test_github_rate_limit_message_has_no_reset_time(tmp_path, cfg):
    """回復時刻は実行のたびに変わるので message へ入れない。"""
    issues = _inspect(_org_input(tmp_path), cfg, _fake_gh(rate_limit=_rate(core=0)))

    assert "1700000000" not in issues[0].message
    assert "reset" not in issues[0].message


def test_github_rate_limit_covers_graphql(tmp_path, cfg):
    """PR の検索が使う graphql の残量も見る（収集が始められないため）。"""
    issues = _inspect(
        _org_input(tmp_path), cfg, _fake_gh(rate_limit=_rate(core=0, graphql=0)))

    assert list(issues[0].scope["resources"]) == ["core", "graphql"]


def test_github_rate_limit_ignores_the_rest_search_resource(tmp_path, cfg):
    """REST の search は使わないので、その区分が枯れていても報告しない。"""
    assert _inspect(_org_input(tmp_path), cfg, _fake_gh(rate_limit=_rate())) == []


def test_github_unreadable_rate_status_is_not_reported(tmp_path, cfg):
    """残量だけ読めない状況は通信の不調で、同じ原因が参照の検査で error になる。"""
    gh = _fake_gh(rate_limit=GhResult(ok=True, stdout="{}"))

    assert _inspect(_org_input(tmp_path), cfg, gh) == []


# --- 対応表


def test_github_mapping_file_missing_is_a_warning(tmp_path, cfg):
    issues = _inspect(_org_input(tmp_path, mapping=None), cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_MISSING"]
    assert issues[0].severity is Severity.WARNING
    assert "members-info.csv" in issues[0].message


def test_github_mapping_column_missing_is_a_warning(tmp_path, cfg):
    """members-info はあるが GitHub ID の列が無い状態は、列を足す案内にする。"""
    input_dir = _org_input(tmp_path, mapping=("a@x.jp,架空推進3部",), header="email,部署")
    issues = _inspect(input_dir, cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_MISSING"]
    assert issues[0].severity is Severity.WARNING
    assert "GitHub ID の列がありません" in issues[0].message


def test_github_legacy_mapping_file_is_an_error(tmp_path, cfg):
    """旧ファイルが残っていたら error（そこに書いた対応は読まれない）。"""
    input_dir = _org_input(tmp_path)
    (input_dir / "github-members.csv").write_text(
        "email,github_login\na@x.jp,octo-example\n", encoding="utf-8", newline="\n")
    issues = _inspect(input_dir, cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_DUPLICATE"]
    assert issues[0].severity is Severity.ERROR
    assert "github-members.csv" in issues[0].message
    assert str(input_dir) not in issues[0].message


def test_github_members_without_an_account_are_not_listed(tmp_path, cfg):
    """「なし」と書かれた人は、記入漏れの一覧に入れない。"""
    input_dir = _org_input(
        tmp_path, members=("a@x.jp", "b@x.jp"),
        mapping=("a@x.jp,octo-example", "b@x.jp,なし"),
    )

    assert _inspect(input_dir, cfg, _fake_gh()) == []


def test_github_members_without_a_login_are_warned_with_a_sample(tmp_path, cfg):
    input_dir = _org_input(
        tmp_path, members=("a@x.jp", "b@x.jp", "c@x.jp,Standard"),
        mapping=("a@x.jp,octo-example",),
    )
    issues = _inspect(input_dir, cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_MISSING"]
    assert issues[0].message == (
        "シートを持つメンバーのうち GitHub login に対応づかない人が 2 名います"
        "（例: b@x.jp, c@x.jp）。members-info.csv の GitHub ID 列に記入してください"
        "（対象の GitHub Organization で開発しない人は「なし」と書くとこの警告から"
        "外れます。対応づかない人の PR は、人ごとの行にも組織全体の件数にも入りません）"
    )
    assert list(issues[0].scope["emails"]) == ["b@x.jp", "c@x.jp"]
    assert issues[0].scope["members"] == 2


@pytest.mark.parametrize("seat", ["Unassigned", "Guest"])
def test_github_members_without_a_seat_are_not_listed(tmp_path, cfg, seat):
    """シートを持たない人（未割当・種別を確認できない）の空欄は警告しない。

    analyze の GitHub の参考値も、この人たちを対象者に入れないため。
    """
    input_dir = _org_input(
        tmp_path, members=("a@x.jp", f"b@x.jp,{seat}"),
        mapping=("a@x.jp,octo-example",),
    )

    assert _inspect(input_dir, cfg, _fake_gh()) == []


def _nested_org_input(tmp_path: Path, mapping: tuple[str, ...]) -> Path:
    """main / second の2 workspace を持つ組織（組織直下にメンバー一覧を置かない）。"""
    base = tmp_path / ORG
    base.mkdir(parents=True, exist_ok=True)
    (base / "members-info.csv").write_text(
        "email,GitHub ID\n" + "".join(f"{row}\n" for row in mapping),
        encoding="utf-8", newline="\n",
    )
    return base


def test_github_members_of_every_workspace_are_checked(tmp_path, cfg):
    """入れ子の組織は渡された workspace のメンバー一覧の和集合を照合する。

    組織直下にはメンバー一覧が無い（直下を読みに行くと見つからず、検査が黙って飛ぶ）。
    同じ人が主と副の両方に居ても1人として数え、副だけでシートを持つ人も対象に入る。
    """
    org_input = _nested_org_input(tmp_path, ("a@x.jp,octo-example",))
    _members_csv(org_input / "main", ("a@x.jp", "b@x.jp", "u@x.jp,Unassigned"))
    _members_csv(org_input / "second", ("a@x.jp", "b@x.jp", "c@x.jp,Standard"))

    issues = _inspect(org_input, cfg, _fake_gh(),
                      [org_input / "main", org_input / "second"])

    assert _codes(issues) == ["GITHUB_MAPPING_MISSING"]
    assert list(issues[0].scope["emails"]) == ["b@x.jp", "c@x.jp"]
    assert issues[0].scope["members"] == 2


def test_github_check_only_reads_the_given_workspaces(tmp_path, cfg):
    """渡されなかった workspace（未開始など）のメンバーは照合しない。"""
    org_input = _nested_org_input(tmp_path, ("a@x.jp,octo-example",))
    _members_csv(org_input / "main", ("a@x.jp",))
    _members_csv(org_input / "second", ("c@x.jp",))

    assert _inspect(org_input, cfg, _fake_gh(), [org_input / "main"]) == []


def test_github_unreadable_workspace_members_are_skipped(tmp_path, cfg):
    """メンバー一覧を読めない workspace は飛ばし、読める workspace は照合する。"""
    org_input = _nested_org_input(tmp_path, ("a@x.jp,octo-example",))
    _members_csv(org_input / "main", ("a@x.jp", "b@x.jp"))
    (org_input / "second").mkdir()     # members/ が無い（inspect_input が報告する）

    issues = _inspect(org_input, cfg, _fake_gh(),
                      [org_input / "main", org_input / "second"])

    assert list(issues[0].scope["emails"]) == ["b@x.jp"]


def test_github_loader_warning_becomes_an_issue(tmp_path, cfg):
    """login の空欄・読めない字句は loader の警告として上がってくる。"""
    input_dir = _org_input(
        tmp_path, members=("a@x.jp",), mapping=("a@x.jp,@octo-example",))
    issues = _inspect(input_dir, cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_MISSING", "GITHUB_MAPPING_MISSING"]
    assert any("解釈できません" in issue.message for issue in issues)
    assert all("members-info.csv" in issue.message for issue in issues)


def test_github_broken_mapping_is_an_error_without_absolute_paths(tmp_path, cfg):
    """取り違えに直結する不備は fail-closed（読めない対応表で集計を完走させない）。"""
    input_dir = _org_input(
        tmp_path, mapping=("a@x.jp,octo-example", "a@x.jp,other-example"))
    issues = _inspect(input_dir, cfg, _fake_gh())

    assert _codes(issues) == ["GITHUB_MAPPING_DUPLICATE"]
    assert issues[0].severity is Severity.ERROR
    assert str(input_dir) not in issues[0].message


def test_github_unmapped_check_is_skipped_when_members_are_unreadable(tmp_path, cfg):
    """メンバー一覧の不備は inspect_input が報告するので、ここでは二重に出さない。"""
    input_dir = _org_input(tmp_path)
    (input_dir / "members" / f"members_{MONTH}.csv").write_text(
        "Seat Type\nPremium\n", encoding="utf-8", newline="\n")

    assert _inspect(input_dir, cfg, _fake_gh()) == []


def test_github_unmapped_check_is_skipped_without_a_target_month(tmp_path, cfg):
    input_dir = _org_input(tmp_path, members=("a@x.jp", "b@x.jp"))
    probes = probe_github([GH_ORG], runner=_fake_gh())

    assert inspect_github(input_dir, None, cfg, ORG, GH_ORG, probes, [input_dir]) == []


# --- 決定性


def test_github_issues_are_identical_across_runs(tmp_path, cfg):
    """同じ probe 結果からは常に同じ JSON（絶対パス・時刻・乱数を含めない）。"""
    input_dir = _org_input(tmp_path, members=("a@x.jp", "b@x.jp"), mapping=())
    gh = _fake_gh(orgs=_api(404), rate_limit=_rate(core=0))

    first = issues_to_canonical_json(_inspect(input_dir, cfg, gh))
    second = issues_to_canonical_json(_inspect(input_dir, cfg, gh))

    assert first == second
    assert str(tmp_path) not in first


def test_github_issues_have_no_month_in_scope(tmp_path, cfg):
    """GitHub の検査結果は対象月に依存しない。"""
    issues = _inspect(_org_input(tmp_path, mapping=None), cfg, _fake_gh(orgs=_api(404)))

    assert issues
    for issue in issues:
        assert "month" not in issue.scope
        assert issue.scope["org"] == ORG


# --- 設定のキーと組織ディレクトリの突き合わせ


def _cfg_with_organizations(cfg: dict, **entries: str) -> dict:
    return {**cfg, "organizations": {
        org: {"github_org": github_org} for org, github_org in entries.items()
    }}


def test_config_key_without_a_matching_org_is_a_warning(cfg):
    issues = github_config_issues(
        _cfg_with_organizations(cfg, org_typo=GH_ORG), ["org-a", "org-b"])

    assert _codes(issues) == ["GITHUB_CONFIG_UNMATCHED"]
    assert issues[0].severity is Severity.WARNING
    assert "org_typo" in issues[0].message
    assert "org-a/org-b" in issues[0].message
    assert issues[0].scope["config_org"] == "org_typo"
    assert "org" not in issues[0].scope


def test_config_key_that_matches_an_org_is_silent(cfg):
    assert github_config_issues(
        _cfg_with_organizations(cfg, **{"org-a": GH_ORG}), ["org-a", "org-b"]) == []


def test_config_without_organizations_is_silent(cfg):
    assert github_config_issues(cfg, ["org-a"]) == []


# --- 複数 workspace の構造（レイアウト・config との突き合わせ）


def _cfg_with_workspaces(cfg: dict, org: str, workspaces: dict) -> dict:
    return {**cfg, "organizations": {org: {"workspaces": workspaces}}}


def test_workspace_issues_are_silent_for_traditional_layout(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    assert workspace_issues(input_dir / "org-x", cfg, "org-x") == []


def test_workspace_issues_report_mixed_layout(make_input, cfg, tmp_path):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x", workspace="second")

    issues = workspace_issues(input_dir / "org-x", cfg, "org-x")

    assert _codes(issues) == ["WORKSPACE_LAYOUT_MIXED"]
    assert issues[0].severity is Severity.ERROR
    assert "second" in issues[0].message
    assert str(tmp_path) not in issues[0].message   # 絶対パスを持ち込まない
    assert issues[0].scope["workspaces"] == ("second",)
    assert "month" not in issues[0].scope


def test_workspace_issues_report_nested_layout_without_config(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("b@x.jp", 10.0)]}, org="org-x", workspace="second")

    issues = workspace_issues(input_dir / "org-x", cfg, "org-x")

    assert _codes(issues) == ["WORKSPACE_CONFIG_MISMATCH"]
    assert "organizations.org-x.workspaces" in issues[0].message
    assert "main/second" in issues[0].message
    assert issues[0].scope["found"] == ("main", "second")


def test_workspace_issues_accept_matching_config(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("b@x.jp", 10.0)]}, org="org-x", workspace="second")
    configured = _cfg_with_workspaces(
        cfg, "org-x", {"main": {"primary": True}, "second": {}})

    assert workspace_issues(input_dir / "org-x", configured, "org-x") == []


def test_workspace_issues_report_directory_missing_for_configured_name(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="main")
    configured = _cfg_with_workspaces(
        cfg, "org-x", {"main": {"primary": True}, "second": {}})

    issues = workspace_issues(input_dir / "org-x", configured, "org-x")

    assert _codes(issues) == ["WORKSPACE_CONFIG_MISMATCH"]
    assert "config にあるがディレクトリが無い: second" in issues[0].message
    assert "ディレクトリがあるが config に無い" not in issues[0].message
    assert issues[0].scope["missing"] == ("second",)
    assert issues[0].scope["unexpected"] == ()


def test_workspace_issues_report_directory_absent_from_config(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("b@x.jp", 10.0)]}, org="org-x", workspace="second")
    configured = _cfg_with_workspaces(cfg, "org-x", {"main": {"primary": True}})

    issues = workspace_issues(input_dir / "org-x", configured, "org-x")

    assert _codes(issues) == ["WORKSPACE_CONFIG_MISMATCH"]
    assert "ディレクトリがあるが config に無い: second" in issues[0].message
    assert "config にあるがディレクトリが無い" not in issues[0].message
    assert issues[0].scope["unexpected"] == ("second",)


def test_workspace_issues_report_primary_without_a_directory(make_input, cfg):
    """主が実在しないと、どのシート・設定を主として読むかが決まらない。"""
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="second")
    configured = _cfg_with_workspaces(
        cfg, "org-x", {"main": {"primary": True}, "second": {}})

    issues = workspace_issues(input_dir / "org-x", configured, "org-x")

    assert _codes(issues) == ["WORKSPACE_CONFIG_MISMATCH", "WORKSPACE_PRIMARY_INVALID"]
    primary = issues[1]
    assert primary.severity is Severity.ERROR
    assert "main" in primary.message
    assert primary.scope["primary"] == "main"
    assert primary.scope["found"] == ("second",)


def test_inspect_input_adds_workspace_to_scope(make_input, cfg):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="main")

    issues = inspect_input(
        input_dir / "org-x" / "main", "2026-06", cfg, org="org-x", workspace="main")

    assert "MISSING_MEMBERS" in _codes(issues)
    for issue in issues:
        assert issue.scope["workspace"] == "main"
        assert issue.scope["org"] == "org-x"


def test_inspect_input_without_workspace_keeps_scope_unchanged(make_input, cfg):
    """従来レイアウトの出力は変わらない（workspace のキーが増えない）。"""
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")

    issues = inspect_input(input_dir / "org-x", "2026-06", cfg, org="org-x")

    assert "MISSING_MEMBERS" in _codes(issues)
    for issue in issues:
        assert "workspace" not in issue.scope


def test_workspace_config_issues_report_an_org_without_a_directory(cfg):
    """組織ディレクトリごと無い設定は、組織ごとの検査に現れないのでここで報告する。"""
    configured = _cfg_with_workspaces(
        cfg, "org-missing", {"main": {"primary": True}, "second": {}})

    issues = workspace_config_issues(configured, ["org-a", "org-b"])

    assert _codes(issues) == ["WORKSPACE_CONFIG_MISMATCH"]
    assert issues[0].severity is Severity.ERROR
    assert "org-missing" in issues[0].message
    assert "main/second" in issues[0].message
    assert "org-a/org-b" in issues[0].message
    assert issues[0].scope["config_org"] == "org-missing"
    assert issues[0].scope["workspaces"] == ("main", "second")
    assert "org" not in issues[0].scope and "month" not in issues[0].scope


def test_workspace_config_issues_are_silent_when_the_org_exists(cfg):
    configured = _cfg_with_workspaces(cfg, "org-a", {"main": {"primary": True}})
    assert workspace_config_issues(configured, ["org-a"]) == []


def test_workspace_config_issues_ignore_organizations_without_workspaces(cfg):
    """workspaces を書いていない組織は GitHub 側の検査（有効なら）の担当。"""
    configured = {**cfg, "organizations": {"org-missing": {"github_org": "example-org"}}}
    assert workspace_config_issues(configured, ["org-a"]) == []
    assert workspace_config_issues(cfg, ["org-a"]) == []


def test_workspace_config_issues_are_ordered_by_name(cfg):
    configured = {**cfg, "organizations": {
        "org-z": {"workspaces": {"main": {"primary": True}}},
        "org-m": {"workspaces": {"main": {"primary": True}}},
    }}
    issues = workspace_config_issues(configured, [])

    assert [i.scope["config_org"] for i in issues] == ["org-m", "org-z"]
    assert "存在する組織: なし" in issues[0].message


@pytest.mark.parametrize("hysteresis", [2, 3])
def test_v2_partial_month_notes_and_scope(cfg, make_input, hysteresis):
    root = make_input({"2026-06": [spend_row("user@example.com", 10)]},
                      members=["user@example.com,Premium"], org="org-x")
    cfg["decision"]["hysteresis_months"] = hysteresis
    directory = root / "org-x" / "spend"
    (directory / "spend_2026-06.csv").unlink()
    for month in ("04", "06"):
        (directory / f"spend-2026-{month}-01-to-2026-{month}-15.csv").write_text(
            SPEND_HEADER + "\n" + spend_row("user@example.com", 10) + "\n",
            encoding="utf-8", newline="\n",
        )
    cfg["decision"]["version"] = "v1"
    v1 = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    cfg["decision"]["version"] = "v2"
    v2 = inspect_input(root / "org-x", "2026-06", cfg, "org-x")
    assert [(i.code, i.scope, i.severity) for i in v1] == [(i.code, i.scope, i.severity) for i in v2]
    partial = {i.scope["month"]: i.message for i in v2 if i.code == IssueCode.PARTIAL_MONTH}
    assert partial["2026-06"].endswith(
        "対象月が部分月なので、正式分析は判定を保留します"
        "（月中の一次判断は analyze --preview を使ってください）")
    assert partial["2026-04"].endswith(
        "部分月は完全月に数えません（判定に要る完全月が足りない人は判定を保留します）")
    gap, = [i for i in v2 if i.code == IssueCode.MISSING_HISTORY_MONTH]
    assert gap.message == (
        f"直近 {hysteresis} ヶ月のうち 2026-05 のスペンドレポートがありません。"
        "欠月より前の月は判定の履歴に入らないため、判定に要る完全月が足りない人は"
        "「要観察（データ蓄積待ち）」になります")
    assert any("ヒステリシス判定" in i.message for i in v1)


def test_doctor_defaults_to_v2_partial_month_and_gap_notes(make_input, capsys):
    """版を指定しない doctor は、部分月と欠月を V2 の履歴の扱いで説明する。"""
    root = make_input({"2026-06": [spend_row("user@example.com", 10)]},
                      members=["user@example.com,Premium"], org="org-x")
    directory = root / "org-x" / "spend"
    (directory / "spend_2026-06.csv").unlink()
    for month in ("04", "06"):
        (directory / f"spend-2026-{month}-01-to-2026-{month}-15.csv").write_text(
            SPEND_HEADER + "\n" + spend_row("user@example.com", 10) + "\n",
            encoding="utf-8", newline="\n",
        )
    assert main([
        "doctor", "--config", CONFIG, "--input-dir", str(root),
        "--org", "org-x", "--month", "2026-06", "--format", "json",
    ]) == 0
    issues = json.loads(capsys.readouterr().out)
    partial = {i["scope"]["month"]: i["message"] for i in issues if i["code"] == "PARTIAL_MONTH"}
    assert "対象月が部分月なので、正式分析は判定を保留します" in partial["2026-06"]
    assert "部分月は完全月に数えません" in partial["2026-04"]
    gap, = [i for i in issues if i["code"] == "MISSING_HISTORY_MONTH"]
    assert "欠月より前の月は判定の履歴に入らない" in gap["message"]
    assert "要観察（データ蓄積待ち）" in gap["message"]


# --- OpenTelemetry の網羅率 ---

_COVERAGE_PRODUCTS = ("Claude Code", "Cowork")
_ALICE = "alice@example.com"


def _coverage_spend_row(email, output, product="Claude Code"):
    """費用から逆算せず、出力トークンと product を指定した spend の行を作る。"""
    row = {
        "Email": email, "Account UUID": "uuid-x", "Product": product,
        "Model": "claude-sonnet-4-6", "Model Family": "claude-sonnet",
        "Request Count": 10, "Prompt Tokens": 3000, "Completion Tokens": output,
        "Total Gross Spend USD": 1.0, "Total Net Spend USD": 1.0,
    }
    return ",".join(str(row[column]) for column in SPEND_HEADER.split(","))


def _coverage_spend_frame(*rows, month=OTEL_MONTH):
    """load_spend が返す形の明細を組み立てる。"""
    frame = pd.DataFrame(rows, columns=["email", "product", "completion_tokens"])
    return frame.assign(month=month)


def _api_request(email, output, day="01"):
    """出力トークンを指定して、読み戻せる api_request の行を作る。"""
    attrs = {
        "terminal": "interactive", "model": "claude-sonnet-4-6", "origin": "main", "effort": "none",
        "agent": False, "skill": False, "mcp": False, "plugin": False,
    }
    return otel_collect.EventRow(email, f"{OTEL_MONTH}-{day}", "api_request",
                                 tuple(sorted(attrs.items())), 3, 11, output, 17, 19)


def _coverage_cache(*rows, absent=(), sessions=()):
    """組織・月・取得元を固定し、イベントと除外の件数をそろえる。"""
    return otel_collect.OtelCache(
        "org-a", OTEL_MONTH, TARGET.source, TARGET.organization_ids, sum(row.count for row in rows),
        tuple((kind, 0) for kind in otel_collect.EXCLUDED_KINDS), absent, 100,
        NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), rows, sessions,
    )


def _write_coverage_cache(directory, *rows, absent=()):
    """実際の書き込み経路で、読み戻しできる合成キャッシュを置く。"""
    path = otel_collect.otel_cache_path(directory / otel_collect.OTEL_CACHE_DIRNAME, OTEL_MONTH)
    path.parent.mkdir(parents=True, exist_ok=True)
    otel_collect._write_cache(path, _coverage_cache(*rows, absent=absent))
    return path


@pytest.mark.parametrize(("rows", "output", "status", "spend", "ratio"), [
    pytest.param([("Claude Code", 200000)], 190000, OtelCoverageStatus.OK, 200000, 0.95,
                 id="enough"),
    pytest.param([("Claude Code", 200000)], 140000, OtelCoverageStatus.OK, 200000, 0.7,
                 id="exact-ratio"),
    pytest.param([("Claude Code", 200000)], 139999, OtelCoverageStatus.LOW, 200000, 0.699995,
                 id="below-ratio"),
    pytest.param([("Claude Code", 200000)], None, OtelCoverageStatus.MISSING, 200000, 0.0,
                 id="no-events"),
    pytest.param([("Claude Code", 100000)], 0, OtelCoverageStatus.LOW, 100000, 0.0,
                 id="exact-minimum"),
    pytest.param([("Claude Code", 99999)], None, OtelCoverageStatus.NOT_JUDGED, 99999, None,
                 id="below-minimum"),
    pytest.param([("Chat", 200000)], None, OtelCoverageStatus.NOT_JUDGED, 0, None,
                 id="chat-only"),
    pytest.param([], 5000, OtelCoverageStatus.NOT_JUDGED, 0, None, id="cache-only"),
    pytest.param([("Claude Code", 100000)], 150000, OtelCoverageStatus.OK, 100000, 1.5,
                 id="above-one"),
    pytest.param([("Claude Code", 200000), ("", 10)], 200000, OtelCoverageStatus.UNKNOWN,
                 None, None, id="empty-product"),
    pytest.param([("Claude Code", 200000), ("  ", 10)], 200000, OtelCoverageStatus.UNKNOWN,
                 None, None, id="blank-product"),
    pytest.param([("Claude Code", 200000), (None, 10)], 200000, OtelCoverageStatus.UNKNOWN,
                 None, None, id="missing-product"),
    pytest.param([("Claude Code", 200000), ("Claude Code", None)], 200000,
                 OtelCoverageStatus.UNKNOWN, None, None, id="unreadable-target"),
    pytest.param([("Claude Code", 200000), ("Chat", None)], 200000,
                 OtelCoverageStatus.OK, 200000, 1.0, id="unreadable-other"),
    pytest.param([("Chat", None)], None, OtelCoverageStatus.NOT_JUDGED, 0, None,
                 id="unreadable-chat-only"),
])
def test_otel_coverage_classifies_user(rows, output, status, spend, ratio):
    """人の状態は出力トークンとイベントの有無に応じ、境界を含めて排他的に決まる。"""
    frame = _coverage_spend_frame(*[(_ALICE, *row) for row in rows])
    events = () if output is None else (_api_request(_ALICE, output),)
    result = otel_coverage([frame], _coverage_cache(*events), _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.month == OTEL_MONTH
    assert result.output_tokens_absent is False
    user, = result.users
    assert user.email == _ALICE
    assert user.status is status
    assert user.spend_output_tokens == spend
    assert user.otel_output_tokens == (0 if output is None else output)
    assert user.ratio == ratio


def test_otel_coverage_uses_events_for_presence_and_api_requests_for_tokens():
    """tool_decision は観測を示し、sessions だけではイベントが届いたと扱わない。"""
    bob = "bob@example.com"
    frame = _coverage_spend_frame((_ALICE, "Claude Code", 200000), (bob, "Claude Code", 200000))
    tool = otel_collect.EventRow(_ALICE, f"{OTEL_MONTH}-01", "tool_decision", (), 7)
    session = otel_collect.SessionRow(bob, f"{OTEL_MONTH}-01", "interactive", 4)
    session_only = otel_collect.SessionRow(
        "carol@example.com", f"{OTEL_MONTH}-01", "interactive", 4,
    )
    result = otel_coverage([frame], _coverage_cache(tool, sessions=(session, session_only)),
                           _COVERAGE_PRODUCTS, 0.7, 100000)
    alice, bob_user = result.users
    assert alice.status is OtelCoverageStatus.LOW
    assert alice.otel_output_tokens == 0
    assert alice.ratio == 0.0
    assert bob_user.status is OtelCoverageStatus.MISSING


def test_otel_coverage_uses_configured_products_and_normalizes_names():
    """既定は Claude Code と Cowork を数え、対象名の表記ゆれを吸収する。"""
    frame = _coverage_spend_frame((_ALICE, " claude code ", 100000),
                                  (_ALICE, "Cowork", 100000), (_ALICE, "Chat", 300000))
    cache = _coverage_cache(_api_request(_ALICE, 150000))
    both = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    code = otel_coverage([frame], cache, ("Claude Code",), 0.7, 100000)
    assert both.users[0].status is OtelCoverageStatus.OK
    assert both.users[0].spend_output_tokens == 200000
    assert both.users[0].ratio == 0.75
    assert code.users[0].spend_output_tokens == 100000
    assert code.users[0].ratio == 1.5


def test_otel_coverage_combines_workspaces_and_normalizes_email():
    """表記違いのメールを同一人へそろえ、明細とイベントの順序によらず合算する。"""
    bob = "bob@example.com"
    first = _coverage_spend_frame((bob, "Claude Code", 200000),
                                  (" ALICE@example.com ", "Claude Code", 100000),
                                  ("org-service", "Claude Code", 900000))
    second = _coverage_spend_frame((_ALICE, "Cowork", 100000))
    rows = (_api_request(bob, 200000), _api_request(_ALICE, 80000, "02"),
            _api_request(" Alice@Example.com ", 70000))
    result = otel_coverage([first, second], _coverage_cache(*rows),
                           _COVERAGE_PRODUCTS, 0.7, 100000)
    reversed_result = otel_coverage([second, first.iloc[::-1]], _coverage_cache(*reversed(rows)),
                                    _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result == reversed_result
    assert tuple(user.email for user in result.users) == (_ALICE, bob)
    assert result.users[0].status is OtelCoverageStatus.OK
    assert result.users[0].spend_output_tokens == 200000
    assert result.users[0].otel_output_tokens == 150000
    assert result.users[0].ratio == 0.75
    assert result.spend_output_tokens == 400000
    assert result.otel_output_tokens == 350000
    assert result.ratio == 0.875


def test_otel_coverage_missing_product_column_only_affects_users_in_that_frame():
    """product 列が無い明細の利用者は、別の明細に対象 product の行があっても判定不能になる。"""
    bob, carol = "bob@example.com", "carol@example.com"
    first = _coverage_spend_frame((_ALICE, "Claude Code", 200000), (bob, "Claude Code", 200000))
    second = _coverage_spend_frame((_ALICE, "", 1), (carol, "", 100000)).drop(columns="product")
    cache = _coverage_cache(*[_api_request(email, 200000) for email in (_ALICE, bob, carol)])
    result = otel_coverage([first, second], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    alice, bob_user, carol_user = result.users
    assert alice.status is OtelCoverageStatus.UNKNOWN
    assert alice.spend_output_tokens is None
    assert bob_user.status is OtelCoverageStatus.OK
    assert carol_user.status is OtelCoverageStatus.UNKNOWN
    assert carol_user.spend_output_tokens is None
    assert result.spend_output_tokens == result.otel_output_tokens == 200000
    assert result.ratio == 1.0


def test_otel_coverage_absent_output_marks_all_users_unknown():
    """出力トークン属性が無い場合はキャッシュだけにいる人も含めて判定不能になる。"""
    frame = _coverage_spend_frame((_ALICE, "Claude Code", 200000))
    cache = _coverage_cache(_api_request("bob@example.com", 0), absent=("output_tokens",))
    result = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.output_tokens_absent is True
    assert len(result.users) == 2
    for user in result.users:
        assert user.status is OtelCoverageStatus.UNKNOWN
        assert user.spend_output_tokens is user.otel_output_tokens is user.ratio is None
    assert result.spend_output_tokens == result.otel_output_tokens == 0
    assert result.ratio is None


def test_otel_coverage_organization_uses_same_users_for_both_totals():
    """spend にいる出力が正の人だけを、判定下限にかかわらず組織合計に含める。"""
    bob = "bob@example.com"
    frame = _coverage_spend_frame((_ALICE, "Claude Code", 200000))
    cache = _coverage_cache(_api_request(bob, 200000))
    result = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.users[0].status is OtelCoverageStatus.MISSING
    assert result.users[1].status is OtelCoverageStatus.NOT_JUDGED
    assert result.spend_output_tokens == 200000
    assert result.otel_output_tokens == 0
    assert result.ratio == 0.0

    frame = _coverage_spend_frame((bob, "Claude Code", 50000))
    result = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.users[0].status is OtelCoverageStatus.NOT_JUDGED
    assert result.spend_output_tokens == 50000
    assert result.otel_output_tokens == 200000
    assert result.ratio == 4.0


def test_otel_coverage_with_no_eligible_spend_has_no_organization_ratio():
    """判定不能の利用とキャッシュにだけある利用では組織の比を計算しない。"""
    frame = _coverage_spend_frame((_ALICE, "", 200000))
    cache = _coverage_cache(_api_request(_ALICE, 200000), _api_request("bob@example.com", 200000))
    result = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.spend_output_tokens == result.otel_output_tokens == 0
    assert result.ratio is None


def test_otel_coverage_minimum_zero_skips_only_zero_spend():
    """下限が 0 のときも出力が 0 なら比を出さず、出力が 1 なら判定する。"""
    bob = "bob@example.com"
    frame = _coverage_spend_frame((_ALICE, "Claude Code", 0), (bob, "Claude Code", 1))
    cache = _coverage_cache(_api_request(_ALICE, 1), _api_request(bob, 1))
    result = otel_coverage([frame], cache, _COVERAGE_PRODUCTS, 0.7, 0)
    alice, bob_user = result.users
    assert alice.status is OtelCoverageStatus.NOT_JUDGED
    assert alice.ratio is None
    assert bob_user.status is OtelCoverageStatus.OK
    assert bob_user.ratio == 1.0


def test_otel_coverage_requires_expected_argument_types():
    """キャッシュと各明細が期待する型でなければ TypeError にする。"""
    with pytest.raises(TypeError, match="OtelCache"):
        otel_coverage([], {}, _COVERAGE_PRODUCTS, 0.7, 100000)
    with pytest.raises(TypeError, match="DataFrame"):
        otel_coverage([{}], _coverage_cache(), _COVERAGE_PRODUCTS, 0.7, 100000)


@pytest.mark.parametrize("column", ["email", "completion_tokens", "month"])
def test_otel_coverage_requires_spend_columns(column):
    """純粋関数が使う spend の列が無ければ ValueError にする。"""
    frame = _coverage_spend_frame().drop(columns=column)
    with pytest.raises(ValueError, match=column):
        otel_coverage([frame], _coverage_cache(), _COVERAGE_PRODUCTS, 0.7, 100000)


@pytest.mark.parametrize("other_month", ["2026-11", pd.NA])
def test_otel_coverage_rejects_wrong_spend_month(other_month):
    """別月や月不明の行が混ざる明細は ValueError にする。"""
    frame = _coverage_spend_frame((_ALICE, "Claude Code", 100000), month=OTEL_MONTH)
    frame = pd.concat([frame, frame.assign(month=other_month)], ignore_index=True)
    with pytest.raises(ValueError, match="キャッシュと異なる月"):
        otel_coverage([frame], _coverage_cache(), _COVERAGE_PRODUCTS, 0.7, 100000)


def test_otel_coverage_accepts_empty_spend_frame():
    """必須列を持つ空の明細はキャッシュの月に使える。"""
    result = otel_coverage([_coverage_spend_frame()], _coverage_cache(),
                           _COVERAGE_PRODUCTS, 0.7, 100000)
    assert result.users == ()
    assert result.ratio is None


def _unexpected_otel_call(*_args, **_kwargs):
    pytest.fail("この経路からは呼ばれません")


@pytest.fixture
def inspect_otel_month(cfg, monkeypatch):
    """ローカル入力だけで、組織と月を固定して網羅率を検査する。"""
    monkeypatch.setattr(otel_collect, "run_bq", _unexpected_otel_call)

    def inspect(directory, *workspaces):
        return inspect_otel(directory, OTEL_MONTH, cfg, "org-a", TARGET, workspaces or [directory])

    return inspect


def test_inspect_otel_has_no_issue_without_cache(make_input, inspect_otel_month):
    """spend が全月でも、キャッシュが無ければ issue を出さない。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    assert inspect_otel_month(root) == []


@pytest.mark.parametrize(("filename", "workspace_selection"), [
    ("spend-2026-10-01-to-2026-10-15.csv", "single"),
    ("spend-2026-10-15.csv", "single"),
    ("spend_2026-10.csv", "missing"),
    ("spend_2026-10.csv", "empty"),
])
def test_otel_month_check_requires_full_spend_before_reading_cache(
    cfg, make_snapshots, monkeypatch, filename, workspace_selection,
):
    """全月を確かめられないときは、壊れたキャッシュがあっても読まない。"""
    root = make_snapshots(
        OTEL_MONTH, {}, extra_files={filename: [_coverage_spend_row(_ALICE, 200000)]},
    )
    _write_coverage_cache(root).write_text("{", encoding="utf-8", newline="\n")
    monkeypatch.setattr(otel_collect, "load_otel_cache", _unexpected_otel_call)
    dirs = {
        "single": [root],
        "missing": [root, root / "second"],
        "empty": [],
    }[workspace_selection]
    checked = otel_month_check(root, OTEL_MONTH, cfg, "org-a", TARGET, dirs)
    assert checked.spend_confirmed is False
    assert checked.unreadable is checked.cache is checked.coverage is None


def test_otel_month_check_with_and_without_cache(cfg, make_input):
    """全月の spend があり、キャッシュを読めた場合だけ網羅率を持つ。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    checked = otel_month_check(root, OTEL_MONTH, cfg, "org-a", TARGET, [root])
    assert checked.spend_confirmed is True
    assert checked.unreadable is checked.cache is checked.coverage is None

    event = _api_request(_ALICE, 180000)
    _write_coverage_cache(root, event)
    checked = otel_month_check(root, OTEL_MONTH, cfg, "org-a", TARGET, [root])
    assert checked.spend_confirmed is True and checked.unreadable is None
    assert checked.cache == _coverage_cache(event)
    settings = cfg["otel"]
    expected = otel_coverage(
        [ingest.load_spend(root, OTEL_MONTH, cfg).df], checked.cache, settings["coverage_products"],
        settings["coverage_warning_ratio"], settings["coverage_min_output_tokens"],
    )
    assert checked.coverage == expected


@pytest.mark.parametrize("damage", ["json", "permission"])
def test_otel_month_check_unreadable_reason_matches_doctor(
    cfg, make_input, inspect_otel_month, monkeypatch, damage,
):
    """JSON の不正と権限エラーのどちらも、doctor と同じ理由を返す。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    path = _write_coverage_cache(root)
    if damage == "json":
        path.write_text("{", encoding="utf-8", newline="\n")
    else:
        def permission_error(*_args):
            raise PermissionError(13, "Permission denied", str(path))

        monkeypatch.setattr(otel_collect, "load_otel_cache", permission_error)
    checked = otel_month_check(root, OTEL_MONTH, cfg, "org-a", TARGET, [root])
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_UNAVAILABLE
    prefix = "OpenTelemetry のキャッシュを読めないため、届いている割合を確かめられません: "
    assert issue.message.startswith(prefix)
    assert checked.unreadable == issue.message.removeprefix(prefix)
    assert checked.spend_confirmed is True
    assert checked.cache is checked.coverage is None
    assert str(root) not in checked.unreadable


@pytest.mark.parametrize(("filename", "judged"), [
    ("spend-2026-10-01-to-2026-10-15.csv", False),
    ("spend-2026-10-15.csv", False),
    ("spend_2026-10.csv", True),
    ("spend-2026-10-01-to-2026-10-31.csv", True),
])
def test_inspect_otel_requires_full_month_spend(make_snapshots, inspect_otel_month, filename,
                                                judged):
    """期間が全月か月のみの命名の spend でだけ網羅率を検査する。"""
    root = make_snapshots(
        OTEL_MONTH, {}, extra_files={filename: [_coverage_spend_row(_ALICE, 200000)]},
    )
    _write_coverage_cache(root)
    issues = inspect_otel_month(root)
    if judged:
        issue, = issues
        assert issue.code is IssueCode.OTEL_USER_MISSING
    else:
        assert issues == []


@pytest.mark.parametrize("second_state", ["missing", "partial", "full"])
def test_inspect_otel_requires_all_workspace_inputs(make_input, inspect_otel_month, second_state):
    """各 workspace が全月であることを求め、そろえば組織の spend を合算する。"""
    row = _coverage_spend_row(_ALICE, 100000)
    root = make_input({OTEL_MONTH: [row]}, org="org-a", workspace="main") / "org-a"
    make_input({"2026-09" if second_state == "missing" else OTEL_MONTH: [row]},
               org="org-a", workspace="second")
    second = root / "second"
    if second_state == "partial":
        spend = second / "spend" / f"spend_{OTEL_MONTH}.csv"
        spend.rename(spend.with_name("spend-2026-10-01-to-2026-10-15.csv"))
    _write_coverage_cache(root, _api_request(_ALICE, 100000))
    issues = inspect_otel_month(root, root / "main", second)
    if second_state == "full":
        issue, = issues
        assert issue.code is IssueCode.OTEL_COVERAGE_LOW
        assert issue.scope["ratios"] == (0.5,)
    else:
        assert issues == []


def test_inspect_otel_checks_spend_before_cache(make_snapshots, inspect_otel_month):
    """部分月で止める場合は壊れたキャッシュについても issue を出さない。"""
    root = make_snapshots(OTEL_MONTH, {"2026-10-15": [_coverage_spend_row(_ALICE, 200000)]})
    path = _write_coverage_cache(root)
    path.write_text("{", encoding="utf-8", newline="\n")
    assert inspect_otel_month(root) == []


def test_inspect_otel_skips_unreadable_or_unconfirmed_spend(
    cfg, make_input, inspect_otel_month, monkeypatch,
):
    """spend が読めない場合やファイルの期間を得られない場合は検査を保留する。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    _write_coverage_cache(root)

    for failure in (ValueError("spend"), OSError("spend")):
        def unreadable(*_args, exc=failure):
            raise exc

        with monkeypatch.context() as patch:
            patch.setattr(ingest, "load_spend", unreadable)
            assert inspect_otel_month(root) == []

    result = ingest.load_spend(root, OTEL_MONTH, cfg)
    monkeypatch.setattr(ingest, "load_spend",
                        lambda *_: dataclasses.replace(result, source=Path("unknown.csv")))
    assert inspect_otel_month(root) == []


@pytest.mark.parametrize("damage", ["json", "organization_ids", "schema"])
def test_inspect_otel_reports_unreadable_cache(make_input, inspect_otel_month, damage):
    """JSON・UUID・schema が不正なキャッシュを、相対パスで取り直すように伝える。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    path = _write_coverage_cache(root)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if damage == "json":
        body = "{"
    else:
        payload[damage] = (
            ["00000000-0000-4000-8000-000000000002"] if damage == "organization_ids" else 2
        )
        body = json.dumps(payload)
    path.write_text(body, encoding="utf-8", newline="\n")

    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_UNAVAILABLE
    assert issue.severity is Severity.WARNING
    assert dict(issue.scope) == {"org": "org-a", "month": OTEL_MONTH, "reason": "cache_unreadable"}
    assert str(root.parent) not in issue.message
    assert "otel-2026-10.json: キャッシュを読めません" in issue.message
    assert "collect --source otel" in issue.message


def test_inspect_otel_preserves_relative_cache_path(make_input, inspect_otel_month, monkeypatch):
    """相対指定されたキャッシュの例外は相対の表記を保つ。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    _write_coverage_cache(root).write_text("{", encoding="utf-8", newline="\n")
    monkeypatch.chdir(root.parent)
    issue, = inspect_otel_month(Path(root.name))
    assert f"{Path(root.name) / 'otel-cache' / 'otel-2026-10.json'}:" in issue.message
    assert str(root.parent) not in issue.message


def test_inspect_otel_reports_cache_permission_error_without_os_path(
    make_input, inspect_otel_month, monkeypatch,
):
    """キャッシュを開けない文は権限と相対名を伝え、入力の置き場所で変わらない。"""
    for org_dir in ("first/org-a", "second/org-a"):
        root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]}, org=org_dir)

    def permission_error(cache_dir, month, *_args):
        path = otel_collect.otel_cache_path(cache_dir, month)
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(otel_collect, "load_otel_cache", permission_error)
    issue, = inspect_otel_month(root / "first" / "org-a")
    other, = inspect_otel_month(root / "second" / "org-a")
    assert issue.code is IssueCode.OTEL_COVERAGE_UNAVAILABLE
    assert issue.scope["reason"] == "cache_unreadable"
    assert "otel-cache/otel-2026-10.json を開けません" in issue.message
    assert issue == other


def test_inspect_otel_reports_only_absent_output_warning(make_input, inspect_otel_month):
    """出力トークン属性が無い月は、人別の状態にかかわらず理由を1件だけ伝える。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000),
                               _coverage_spend_row("bob@example.com", 200000, "")]})
    _write_coverage_cache(root, _api_request(_ALICE, 0), absent=("output_tokens",))
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_UNAVAILABLE
    assert issue.severity is Severity.WARNING
    assert dict(issue.scope) == {
        "org": "org-a", "month": OTEL_MONTH, "reason": "output_tokens_absent",
    }


def test_inspect_otel_groups_warnings_with_deterministic_examples(make_input, inspect_otel_month):
    """3種の警告だけを整列し、例の順と組織の比を message と scope でそろえる。"""
    root = make_input({OTEL_MONTH: [
        _coverage_spend_row(_ALICE, 200000), _coverage_spend_row("bob@example.com", 200000),
        _coverage_spend_row("carol@example.com", 200000),
        _coverage_spend_row("dave@example.com", 200000, " "),
        _coverage_spend_row("ed@example.com", 200000),
        _coverage_spend_row("fay@example.com", 10000), _coverage_spend_row("dave@example.com", "x"),
    ]})
    _write_coverage_cache(root, _api_request(_ALICE, 120000),
                          _api_request("bob@example.com", 100000),
                          _api_request("ed@example.com", 200000),
                          _api_request("dave@example.com", 200000))
    issues = inspect_otel_month(root)
    assert issues == inspect_otel_month(root) == sort_issues(issues)
    low, unavailable, missing = issues
    assert low.code is IssueCode.OTEL_COVERAGE_LOW
    assert unavailable.code is IssueCode.OTEL_COVERAGE_UNAVAILABLE
    assert missing.code is IssueCode.OTEL_USER_MISSING
    assert all(issue.severity is Severity.WARNING for issue in issues)
    assert dict(low.scope) == {
        "org": "org-a", "month": OTEL_MONTH, "users": 2, "emails": ("bob@example.com", _ALICE),
        "ratios": (0.5, 0.6), "warning_ratio": 0.7, "organization_ratio": 0.51,
    }
    assert "bob@example.com（0.50）, alice@example.com（0.60）" in low.message
    assert "組織全体の比は 0.51" in low.message
    assert "Claude Code・Cowork" in low.message
    assert dict(unavailable.scope) == {
        "org": "org-a", "month": OTEL_MONTH, "reason": "spend_rows_unreadable",
        "users": 1, "emails": ("dave@example.com",),
    }
    assert dict(missing.scope) == {
        "org": "org-a", "month": OTEL_MONTH, "users": 1, "emails": ("carol@example.com",),
        "organization_ratio": 0.51,
    }
    for issue in issues:
        assert tuple(issue.scope)[:2] == ("org", "month")
        assert "ed@example.com" not in issue.message
        assert "fay@example.com" not in issue.message


@pytest.mark.parametrize(("output", "display"), [(139999, 0.69), (114000, 0.57)])
def test_inspect_otel_truncates_ratios_from_token_totals(make_input, inspect_otel_month,
                                                         output, display):
    """比の表示は四捨五入をせず、浮動小数の積による 0.01 のずれも避ける。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    _write_coverage_cache(root, _api_request(_ALICE, output))
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_LOW
    assert issue.scope["ratios"] == (display,)
    assert issue.scope["organization_ratio"] == display
    assert f"{_ALICE}（{display:.2f}）" in issue.message
    assert f"組織全体の比は {display:.2f}" in issue.message
    assert "0.70" not in issue.message


def test_inspect_otel_examples_use_unrounded_ratios_and_limit(make_input, inspect_otel_month):
    """例は切り捨て前の比と email で並べて5人まで載せ、人数は全員を数える。"""
    emails = tuple(f"{letter}@example.com" for letter in "abcdef")
    root = make_input({
        OTEL_MONTH: [_coverage_spend_row(email, 200000) for email in reversed(emails)],
    })
    outputs = (119999, 118000, 117000, 116000, 116000, 100000)
    _write_coverage_cache(root, *[_api_request(email, output)
                                  for email, output in zip(emails, outputs)])
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_LOW
    assert issue.scope["users"] == 6
    assert issue.scope["emails"] == tuple(emails[index] for index in (5, 3, 4, 2, 1))
    assert emails[0] not in issue.message


def test_inspect_otel_uses_configured_warning_ratio(cfg, make_input, inspect_otel_month):
    """同じ比でも設定の閾値を上げると警告が出て、その値を丸めずに伝える。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    _write_coverage_cache(root, _api_request(_ALICE, 150000))
    assert inspect_otel_month(root) == []
    for threshold in (0.8, 0.8000001):
        cfg["otel"]["coverage_warning_ratio"] = threshold
        issue, = inspect_otel_month(root)
        assert issue.code is IssueCode.OTEL_COVERAGE_LOW
        assert issue.scope["warning_ratio"] == threshold
        assert f"{threshold} 未満" in issue.message


def test_inspect_otel_uses_configured_minimum_tokens(cfg, make_input, inspect_otel_month):
    """同じ利用でも出力トークン下限を上げると警告の対象から外れる。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 200000)]})
    _write_coverage_cache(root, _api_request(_ALICE, 100000))
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_LOW
    cfg["otel"]["coverage_min_output_tokens"] = 200001
    assert inspect_otel_month(root) == []


def test_inspect_otel_uses_configured_products(cfg, make_input, inspect_otel_month):
    """対象 product の設定を変えると分母が変わり、同じキャッシュでも警告が消える。"""
    root = make_input({OTEL_MONTH: [_coverage_spend_row(_ALICE, 100000),
                               _coverage_spend_row(_ALICE, 100000, "Cowork")]})
    _write_coverage_cache(root, _api_request(_ALICE, 100000))
    issue, = inspect_otel_month(root)
    assert issue.code is IssueCode.OTEL_COVERAGE_LOW
    assert issue.scope["ratios"] == (0.5,)
    cfg["otel"]["coverage_products"] = ["Claude Code"]
    assert inspect_otel_month(root) == []


@pytest.mark.parametrize(("month", "has_workspaces"), [(None, True), (OTEL_MONTH, False)])
def test_inspect_otel_requires_month_and_workspaces(cfg, tmp_path, monkeypatch,
                                                    month, has_workspaces):
    """月か workspace が無いときは、ファイルを開かずに終了する。"""
    monkeypatch.setattr(otel_collect, "run_bq", _unexpected_otel_call)
    monkeypatch.setattr(otel_collect, "load_otel_cache", _unexpected_otel_call)
    monkeypatch.setattr(ingest, "load_spend", _unexpected_otel_call)
    assert inspect_otel(tmp_path, month, cfg, "org-a", TARGET,
                        [tmp_path] if has_workspaces else []) == []
