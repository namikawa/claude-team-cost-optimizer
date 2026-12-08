from pathlib import Path

import pandas as pd
import pytest

from seat_analyzer import analyze, ingest, pricing
from seat_analyzer.data_quality import inspect_input
from seat_analyzer.domain import IssueCode, Severity
from tests.conftest import spend_row


def test_normalize_header():
    assert ingest.normalize_header("  Total_Net-Spend  USD ") == "total net spend usd"


def test_read_csv_accepts_header_without_data_rows(tmp_path: Path):
    """ヘッダしかない CSV は列名つきの空の DataFrame として読める。"""
    path = tmp_path / "sample.csv"
    path.write_text("email,department,team\n", encoding="utf-8")

    df = ingest.read_csv(path)

    assert df.empty
    assert list(df.columns) == ["email", "department", "team"]


def test_read_csv_rejects_trailing_commas_in_all_data_rows(tmp_path: Path):
    """全データ行の末尾に余分なカンマがあればファイル名を含むエラーを返す。"""
    path = tmp_path / "sample.csv"
    path.write_text(
        "email,department,team\n"
        "a@example.com,架空推進3部,Nebula-AI,\n"
        "b@example.com,架空推進3部,Nebula-AI,\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="列の対応を決められません") as excinfo:
        ingest.read_csv(path)
    assert path.name in str(excinfo.value)


def test_read_csv_rejects_extra_field_only_in_first_data_row(tmp_path: Path):
    """ヘッダより列が多いのが最初のデータ行だけでも列ずれを拒む。"""
    path = tmp_path / "sample.csv"
    path.write_text(
        "email,department,team\n"
        "a@example.com,架空推進3部,Nebula-AI,確認済み\n"
        "b@example.com,架空推進3部,Nebula-AI\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="列の対応を決められません"):
        ingest.read_csv(path)


def test_read_csv_rejects_extra_field_after_cp932_fallback(tmp_path: Path):
    """cp932 で読み直した CSV でも列ずれを拒む。"""
    path = tmp_path / "sample.csv"
    path.write_text(
        "メールアドレス,部署,チーム\n"
        "a@example.com,架空推進3部,Nebula-AI,確認済み\n",
        encoding="cp932",
    )

    with pytest.raises(ValueError, match="列の対応を決められません"):
        ingest.read_csv(path)


@pytest.mark.parametrize(("first", "second"), [(0, 1), (5, 3)])
def test_read_csv_rejects_extra_fields_with_integer_first_column(tmp_path: Path, first, second):
    """先頭の列が整数の等差の並びでも列ずれを拒む。"""
    path = tmp_path / "sample.csv"
    path.write_text(
        "Lines with CC,Email\n"
        f"{first},a@example.com,\n"
        f"{second},b@example.com,\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="列の対応を決められません"):
        ingest.read_csv(path)


def test_discover_months_and_load_spend(cfg, make_input):
    input_dir = make_input({
        "2026-05": [spend_row("a@x.jp", 10.0)],
        "2026-06": [spend_row("a@x.jp", 20.0)],
    })
    assert ingest.discover_months(input_dir) == ["2026-05", "2026-06"]

    result = ingest.load_spend(input_dir, "2026-06", cfg)
    df = result.df
    assert {
        "email",
        "account_uuid",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "gross_spend",
        "net_spend",
    } <= set(df.columns)
    assert df["email"].iloc[0] == "a@x.jp"
    assert df["account_uuid"].iloc[0] == "uuid-x"
    assert df["gross_spend"].iloc[0] == pytest.approx(20.0)
    assert df["month"].iloc[0] == "2026-06"


def test_load_spend_rejects_trailing_commas_in_data_rows(cfg, make_input):
    """支出レポートの各データ行に余分なカンマがあれば列ずれエラーで止まる。"""
    input_dir = make_input({
        "2026-06": [spend_row("a@example.com", 10.0), spend_row("b@example.com", 20.0)],
    })
    path = input_dir / "spend" / "spend_2026-06.csv"
    header, *rows = path.read_text(encoding="utf-8").splitlines()
    path.write_text(header + "\n" + "".join(f"{row},\n" for row in rows), encoding="utf-8")

    with pytest.raises(ValueError, match="列の対応を決められません"):
        ingest.load_spend(input_dir, "2026-06", cfg)


def test_load_spend_maps_current_optional_columns(cfg, tmp_path: Path):
    path = tmp_path / "input" / "spend" / "spend_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "user_email,account_uuid,product,model,total_requests,total_prompt_tokens,"
        "total_completion_tokens,total_net_spend_usd,total_gross_spend_usd,user_id,"
        "total_web_search_count\n"
        "A@X.JP, 00001234 ,Claude Code,claude-sonnet-4-6,10,1000,100,1.25,2.50,"
        " 00123456 ,3\n",
        encoding="utf-8",
    )

    df = ingest.load_spend(tmp_path / "input", "2026-06", cfg).df

    assert df.loc[0, "email"] == "a@x.jp"
    assert df.loc[0, "account_uuid"] == "00001234"
    assert df.loc[0, "user_id"] == "00123456"
    assert df.loc[0, "gross_spend"] == pytest.approx(2.50)
    assert df.loc[0, "web_search_count"] == 3


def test_load_spend_preserves_id_with_missing_value_in_same_column(cfg, tmp_path: Path):
    path = tmp_path / "input" / "spend" / "spend_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Email,Model,Prompt Tokens,Completion Tokens,User ID\n"
        "a@x.jp,claude-sonnet-4-6,1000,100,00123456\n"
        "b@x.jp,claude-sonnet-4-6,2000,200,\n"
        'c@x.jp,claude-sonnet-4-6,3000,300,"   "\n',
        encoding="utf-8",
    )

    df = ingest.load_spend(tmp_path / "input", "2026-06", cfg).df

    assert df.loc[0, "user_id"] == "00123456"
    assert pd.isna(df.loc[1, "user_id"])
    assert pd.isna(df.loc[2, "user_id"])
    assert df["prompt_tokens"].tolist() == [1000, 2000, 3000]


def test_load_spend_adds_na_for_missing_new_optional_columns(cfg, tmp_path: Path):
    path = tmp_path / "input" / "spend" / "spend_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Email,Model,Prompt Tokens,Completion Tokens\n"
        "a@x.jp,claude-sonnet-4-6,1000,100\n",
        encoding="utf-8",
    )

    result = ingest.load_spend(tmp_path / "input", "2026-06", cfg)

    assert result.df[list(ingest.SPEND_OPTIONAL_COLUMNS)].isna().all().all()
    assert any("任意カラムなし" in warning for warning in result.warnings)
    assert not any(
        column in warning
        for column in ingest.SPEND_OPTIONAL_COLUMNS
        for warning in result.warnings
    )


def test_load_spend_warns_when_current_optional_columns_are_partially_missing(
    cfg, tmp_path: Path
):
    path = tmp_path / "input" / "spend" / "spend_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Email,Account UUID,User ID,Model,Prompt Tokens,Completion Tokens,"
        "Total Gross Spend USD\n"
        "a@x.jp,account-1,user-1,claude-sonnet-4-6,1000,100,2.50\n",
        encoding="utf-8",
    )

    result = ingest.load_spend(tmp_path / "input", "2026-06", cfg)

    assert any("web_search_count" in warning for warning in result.warnings)


def test_spend_optional_columns_do_not_change_v1_fields(cfg, tmp_path: Path):
    legacy = tmp_path / "legacy_2026-06.csv"
    current = tmp_path / "current_2026-06.csv"
    legacy.write_text(
        "Email,Product,Model,Request Count,Prompt Tokens,Completion Tokens,"
        "Total Net Spend USD\n"
        "a@x.jp,Claude Code,claude-sonnet-4-6,10,1000,100,1.25\n",
        encoding="utf-8",
    )
    current.write_text(
        "Email,Account UUID,User ID,Product,Model,Request Count,Prompt Tokens,"
        "Completion Tokens,Total Gross Spend USD,Total Net Spend USD,"
        "Total Web Search Count\n"
        "a@x.jp,account-1,user-1,Claude Code,claude-sonnet-4-6,10,1000,100,"
        "2.50,1.25,3\n",
        encoding="utf-8",
    )
    v1_columns = [
        "email",
        "product",
        "model",
        "requests",
        "prompt_tokens",
        "completion_tokens",
        "net_spend",
        "month",
    ]

    legacy_df = ingest.load_spend_file(legacy, "2026-06", cfg)
    current_df = ingest.load_spend_file(current, "2026-06", cfg)

    pd.testing.assert_frame_equal(
        legacy_df[v1_columns],
        current_df[v1_columns],
        check_dtype=True,
    )


def test_load_spend_missing_month(cfg, make_input):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 1.0)]})
    with pytest.raises(FileNotFoundError):
        ingest.load_spend(input_dir, "2026-04", cfg)


def test_missing_required_column_raises(cfg, tmp_path: Path):
    p = tmp_path / "input" / "spend" / "spend_2026-06.csv"
    p.parent.mkdir(parents=True)
    p.write_text("Email,Model\na@x.jp,claude-sonnet-4-6\n", encoding="utf-8")
    with pytest.raises(ValueError, match="必須カラム"):
        ingest.load_spend(tmp_path / "input", "2026-06", cfg)


def test_members_seat_normalization(cfg, make_input):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 1.0)]},
        members=["A@x.jp,Premium seat", "b@x.jp,standard", "c@x.jp,???"],
    )
    result = ingest.load_members(input_dir, "2026-06", cfg)
    seats = result.df.set_index("email")["seat_type"].to_dict()
    assert seats == {"a@x.jp": "premium", "b@x.jp": "standard", "c@x.jp": "unknown"}
    assert any("判別できない" in w for w in result.warnings)


def test_load_members_maps_current_optional_columns(cfg, tmp_path: Path):
    path = tmp_path / "input" / "members" / "members_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Email,Account UUID,User ID,Seat Tier,Status\n"
        "A@X.JP, 00001234 , 00123456 ,Premium,Active\n"
        'b@x.jp,"   ","   ",Standard,Awaiting verification\n'
        'c@x.jp,account-3,user-3,Standard,"   "\n',
        encoding="utf-8",
    )

    result = ingest.load_members(tmp_path / "input", "2026-06", cfg)
    df = result.df.set_index("email")

    assert df.loc["a@x.jp", "account_uuid"] == "00001234"
    assert df.loc["a@x.jp", "user_id"] == "00123456"
    assert df.loc["a@x.jp", "member_status"] == "Active"
    assert pd.isna(df.loc["b@x.jp", "account_uuid"])
    assert pd.isna(df.loc["b@x.jp", "user_id"])
    assert df.loc["b@x.jp", "member_status"] == "Awaiting verification"
    assert pd.isna(df.loc["c@x.jp", "member_status"])
    assert df["seat_type"].to_dict() == {
        "a@x.jp": "premium",
        "b@x.jp": "standard",
        "c@x.jp": "standard",
    }


def test_load_members_adds_na_for_missing_optional_columns(cfg, tmp_path: Path):
    path = tmp_path / "input" / "members" / "members_2026-06.csv"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Email,Seat Type\n"
        "a@x.jp,Premium\n",
        encoding="utf-8",
    )

    result = ingest.load_members(tmp_path / "input", "2026-06", cfg)

    assert result.df[list(ingest.MEMBERS_OPTIONAL_COLUMNS)].isna().all().all()
    assert not any(
        column in warning
        for column in ingest.MEMBERS_OPTIONAL_COLUMNS
        for warning in result.warnings
    )
    assert result.df["seat_type"].tolist() == ["premium"]


def test_members_optional_columns_do_not_change_v1_fields(cfg, tmp_path: Path):
    legacy = tmp_path / "members-legacy_2026-06.csv"
    current = tmp_path / "members-current_2026-06.csv"
    legacy.write_text(
        "Email,Seat Type\n"
        "a@x.jp,Premium\n",
        encoding="utf-8",
    )
    current.write_text(
        "Email,Account UUID,User ID,Seat Tier,Status\n"
        "a@x.jp,account-1,user-1,Premium,Active\n",
        encoding="utf-8",
    )

    legacy_df = ingest.load_members_file(legacy, cfg)
    current_df = ingest.load_members_file(current, cfg)

    pd.testing.assert_frame_equal(
        legacy_df[["email", "seat_type"]],
        current_df[["email", "seat_type"]],
        check_dtype=True,
    )


def test_members_fallback_to_earlier_month(cfg, make_input):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 1.0)]},
        members=["a@x.jp,premium"],
        members_month="2026-05",
    )
    result = ingest.load_members(input_dir, "2026-06", cfg)
    assert any("フォールバック" in w or "使用" in w for w in result.warnings)
    assert result.df["seat_type"].iloc[0] == "premium"


# --- 複数 workspace のレイアウト（1組織が複数の Team スペースを運用する形） ---


def test_discover_workspaces_lists_children_with_spend(make_input):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           org="org-x", workspace="second")
    make_input({"2026-06": [spend_row("a@x.jp", 12.0)]}, org="org-x", workspace="main")
    assert ingest.discover_workspaces(input_dir / "org-x") == ["main", "second"]


def test_discover_workspaces_ignores_children_without_spend(make_input):
    """workspace の判定は構造（spend/ を持つか）。名前では判定しない。"""
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x", workspace="main")
    org_input = input_dir / "org-x"
    for name in ("github-cache", "members", "admin", "code-analytics"):
        (org_input / name).mkdir(parents=True, exist_ok=True)
    (org_input / "members-info.csv").write_text("email\n", encoding="utf-8")
    assert ingest.discover_workspaces(org_input) == ["main"]


def test_discover_workspaces_is_empty_for_traditional_layout(make_input):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    assert ingest.discover_workspaces(input_dir / "org-x") == []


def test_workspace_layout_single_and_nested(make_input):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-y", workspace="main")
    assert ingest.workspace_layout(input_dir / "org-x") == "single"
    assert ingest.workspace_layout(input_dir / "org-y") == "nested"
    # 入力がまだ何も無い組織は従来レイアウト扱い（spend/ が無いことは doctor が検査する）
    (input_dir / "org-z").mkdir()
    assert ingest.workspace_layout(input_dir / "org-z") == "single"


def test_workspace_layout_rejects_mixed_layout(make_input, tmp_path):
    """直下と子ディレクトリの両方に spend/ がある形は、どちらとしても読めないので止める。"""
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x", workspace="second")

    with pytest.raises(ValueError) as excinfo:
        ingest.workspace_layout(input_dir / "org-x", "org-x")
    message = str(excinfo.value)
    assert "org-x" in message and "second" in message
    assert str(tmp_path) not in message      # 絶対パスを含めない

    # 例外を投げない検査用の経路は、混在も種別の1つとして返す
    assert ingest.detect_workspace_layout(input_dir / "org-x") == ("mixed", ["second"])


def test_discover_orgs_includes_nested_layout_orgs(make_input):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-a")
    make_input({"2026-06": [spend_row("b@x.jp", 10.0)]}, org="org-b", workspace="main")
    (input_dir / "not-an-org").mkdir()
    assert ingest.discover_orgs(input_dir) == ["org-a", "org-b"]


def test_workspace_settings_reads_config(cfg):
    assert ingest.workspace_settings(cfg, "org-x") == {}
    configured = {
        "organizations": {"org-x": {"workspaces": {"main": {"primary": True}}}},
    }
    assert ingest.workspace_settings(configured, "org-x") == {"main": {"primary": True}}
    assert ingest.workspace_settings(configured, "org-y") == {}


def test_compare_workspaces_reports_both_directions():
    """config と入力ディレクトリの食い違いは、向きを分けて昇順で返す。"""
    assert ingest.compare_workspaces(["main", "second"], ["main", "second"]) == ([], [])
    assert ingest.compare_workspaces(["main"], ["main", "second"]) == (["second"], [])
    assert ingest.compare_workspaces(["main", "second"], ["main"]) == ([], ["second"])
    assert ingest.compare_workspaces(["b", "a"], ["c"]) == (["c"], ["a", "b"])
    # 従来レイアウト（発見ゼロ）に設定だけがある場合は、すべて「ディレクトリが無い」側
    assert ingest.compare_workspaces([], ["main", "second"]) == (["main", "second"], [])


def test_empty_spend_has_the_canonical_columns():
    """利用が無かった月の明細は、行が無いだけで列の構成は実データと同じ。"""
    empty = ingest.empty_spend()
    assert empty.empty
    for column in (*ingest.REQUIRED_COLUMNS["spend"], "product", "requests",
                   "net_spend", "account_uuid", "user_id", "month"):
        assert column in empty.columns


# --- キャッシュ内訳の部分欠損 ---

_CACHE_HEADERS = {
    "uncached_input_tokens": "Total Uncached Input Tokens",
    "cache_read_tokens": "Total Cache Read Tokens",
    "cache_write_5m_tokens": "Total Cache Write 5m Tokens",
    "cache_write_1h_tokens": "Total Cache Write 1h Tokens",
}


def _write_cache_spend(base: Path, columns: tuple[str, ...]) -> Path:
    """キャッシュ内訳の列を指定した分だけ持つ spend（2026-06）と members を置く。"""
    path = base / "spend" / "spend_2026-06.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    header = ["Email", "Model", "Prompt Tokens", "Completion Tokens",
              *(_CACHE_HEADERS[c] for c in columns)]
    row = ["a@x.jp", "claude-sonnet-4-6", "1000000", "100000", *(["250000"] * len(columns))]
    path.write_text(",".join(header) + "\n" + ",".join(row) + "\n",
                    encoding="utf-8", newline="\n")
    members = base / "members" / "members_2026-06.csv"
    members.parent.mkdir(parents=True, exist_ok=True)
    members.write_text("Email,Seat Type\na@x.jp,Premium\n", encoding="utf-8", newline="\n")
    return path


def test_cache_columns_definition_matches_pricing():
    # pricing は同じ層の ingest を import できないので、同じ並びを持つことをここで固定する
    assert ingest.SPEND_CACHE_COLUMNS == pricing.CACHE_COLS


def test_partial_cache_columns_raise_with_file_and_missing_names(cfg, tmp_path: Path):
    path = _write_cache_spend(tmp_path / "input",
                              ("uncached_input_tokens", "cache_read_tokens"))
    with pytest.raises(ValueError) as excinfo:
        ingest.load_spend(tmp_path / "input", "2026-06", cfg)
    message = str(excinfo.value)
    assert "spend_2026-06.csv" in message
    assert "['cache_write_5m_tokens', 'cache_write_1h_tokens']" in message
    assert "config.yaml > columns > spend" in message
    # 月中差分の読み取り口（重複解決なし）も同じ規則で止まる
    with pytest.raises(ValueError, match="キャッシュ内訳"):
        ingest.load_spend_file(path, "2026-06", cfg)


@pytest.mark.parametrize("columns", [(), tuple(_CACHE_HEADERS)])
def test_cache_columns_all_or_nothing_load(cfg, tmp_path: Path, columns):
    _write_cache_spend(tmp_path / "input", columns)
    df = ingest.load_spend(tmp_path / "input", "2026-06", cfg).df
    assert all((c in df.columns) == bool(columns) for c in ingest.SPEND_CACHE_COLUMNS)


def test_partial_cache_columns_stop_analyze_preview_and_doctor(cfg, tmp_path: Path):
    base = tmp_path / "input" / "org-a"
    _write_cache_spend(base, ("cache_read_tokens",))
    with pytest.raises(ValueError, match="キャッシュ内訳"):
        analyze.analyze(base, "2026-06", cfg, org="org-a")
    with pytest.raises(ValueError, match="キャッシュ内訳"):
        analyze.preview(base, "2026-06", cfg, 10, "org-a")
    issues = inspect_input(base, "2026-06", cfg, "org-a")
    spend_errors = [i for i in issues
                    if i.code is IssueCode.MISSING_SPEND and i.severity is Severity.ERROR]
    assert len(spend_errors) == 1
    assert "キャッシュ内訳" in spend_errors[0].message
    # doctor の message に絶対パスを載せない
    assert str(tmp_path) not in spend_errors[0].message


# ------------------------------------------------------------------ code-analytics の LoC の列

_CODE_FILE = "claude_code_team_2026_10_01_to_2026_10_31.csv"


def _write_code(input_dir: Path, header: str, rows: list[str]) -> Path:
    path = input_dir / "code-analytics" / _CODE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    return path


def test_load_code_analytics_file_rejects_extra_fields_with_loc_first(cfg, tmp_path: Path):
    """LoC が先頭の code-analytics でも余分なカンマによる列ずれを拒む。"""
    path = _write_code(tmp_path, "Lines accepted,User", ["0,a@example.com,", "1,b@example.com,"])

    with pytest.raises(ValueError, match="列の対応を決められません"):
        ingest.load_code_analytics_file(path, cfg)


@pytest.mark.parametrize("header", ["User,Lines this Month", "User,Lines accepted"])
def test_code_analytics_reads_both_loc_labels(cfg, tmp_path: Path, header):
    # claude.ai のエクスポートの LoC の見出しは新旧どちらも loc_with_cc に写る（過去の月の
    # ファイルは旧い見出しのまま読む）。1,000 以上の値は桁区切りのカンマ入り
    _write_code(tmp_path, header, ['alice.morgan@x.jp,"51,282"', "bernard.holloway@y.jp,7"])
    result = ingest.load_code_analytics(tmp_path, "2026-10", cfg)
    assert result.df.set_index("email")["loc_with_cc"].to_dict() == {
        "alice.morgan@x.jp": 51282, "bernard.holloway@y.jp": 7}
    assert not any("LoC の列が見つからない" in w for w in result.warnings)


def test_code_analytics_warns_when_the_loc_column_is_unknown(cfg, tmp_path: Path):
    # 見出しがエイリアスに無くても読み込みは止めず、LoC を出力しないことを見出しつきで警告する
    _write_code(tmp_path, "User,Lines merged", ['alice.morgan@x.jp,"1,200"'])
    result = ingest.load_code_analytics(tmp_path, "2026-10", cfg)
    assert "loc_with_cc" not in result.df.columns
    assert (
        f"{_CODE_FILE}: LoC の列が見つからないため、Claude Code の LoC を出力しません"
        "（ヘッダ: ['User', 'Lines merged']。config.yaml > columns.code_analytics.loc_with_cc に"
        "エイリアスを追記してください）"
    ) in result.warnings
