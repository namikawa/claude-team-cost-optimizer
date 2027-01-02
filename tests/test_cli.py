"""CLI のマルチ組織対応（組織解決・--org・横断サマリ・旧レイアウトの拒否）と doctor のテスト。"""

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import urllib.parse
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from seat_analyzer import (
    adoption,
    analyze,
    claude_export,
    claude_receipts,
    cross_org,
    data_quality,
    decision_evidence,
    github_collect,
    ingest,
    otel_collect,
    report,
    seat_changes,
)
from seat_analyzer.analyze import pipeline
from seat_analyzer.claude_export import list_chrome_pids
from seat_analyzer.cli import _byte_size, main
from seat_analyzer.config import load_config
from seat_analyzer.domain import ReasonCode
from seat_analyzer.github_collect import (
    PR_CACHE_DIRNAME,
    PR_CACHE_SCHEMA,
    month_windows,
)
from seat_analyzer.ingest import discover_orgs
from seat_analyzer.product_usage import FEATURE_COLUMNS
from seat_analyzer.report import (
    ADOPTION_PEOPLE,
    ADOPTION_REPORT,
    ADOPTION_TEAMS,
    CROSS_ORG_DATA,
    CROSS_ORG_HTML,
    DASHBOARD,
    DECISION_EVIDENCE,
    DETAILS,
    GITHUB_SUMMARY,
    PREVIEW,
    PREVIEW_DASHBOARD,
    RECOMMENDATIONS,
    REPORT,
    SUMMARY_DIRNAME,
    USAGE_SUMMARY,
)
from seat_analyzer.report.format import _fmt_usd

from .conftest import CONFIG, REPO_ROOT, SPEND_HEADER, out_file, spend_row
from .test_data_quality import (
    _api_request,
    _coverage_spend_row,
    _unexpected_otel_call,
    _write_coverage_cache,
)
from .test_decision_evidence import _with_uuid, _write_info
from .test_otel_collect import NOW, fixture, renumber, reply, result_rows, stub


def _run(input_dir: Path, tmp_path: Path, *extra: str) -> tuple[int, Path]:
    output_dir = tmp_path / "reports"
    rc = main([
        "analyze", "--config", CONFIG,
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
        *extra,
    ])
    return rc, output_dir


def _make_two_orgs(make_input) -> Path:
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    make_input(
        {"2026-06": [spend_row("b@y.jp", 300.0, net=250.0)]},
        members=["b@y.jp,Standard"], org="org-b",
    )
    return input_dir


def test_discover_orgs(make_input):
    input_dir = _make_two_orgs(make_input)
    assert discover_orgs(input_dir) == ["org-a", "org-b"]
    assert discover_orgs(input_dir / "none") == []


def test_all_orgs_analyzed_with_summary(make_input, tmp_path):
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06")
    assert rc == 0
    assert out_file(out, REPORT).exists()
    assert out_file(out, DASHBOARD, org="org-b").exists()
    summary = (out / "summary" / "2026-06.md").read_text(encoding="utf-8")
    assert "org-a" in summary and "org-b" in summary and "合計" in summary


def test_org_option_selects_single_org(make_input, tmp_path):
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06", "--org", "org-b")
    assert rc == 0
    assert out_file(out, REPORT, org="org-b").exists()
    assert not (out / "org-a").exists()
    # 単一組織のみの分析では横断サマリは作らない
    assert not (out / "summary").exists()


def test_org_name_in_report_title(make_input, tmp_path):
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06", "--org", "org-a")
    assert rc == 0
    md = out_file(out, REPORT).read_text(encoding="utf-8")
    assert "org-a — 2026-06" in md.splitlines()[0]


def _usage_rows(path: Path) -> list[list[str]]:
    text = path.read_bytes().decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def test_analyze_writes_usage_summary(make_input, tmp_path, cfg, capsys):
    """usage-summary.csv が成果物として生成され、出力一覧に載る。"""
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06", "--org", "org-a")
    assert rc == 0
    path = out_file(out, USAGE_SUMMARY)
    assert f"usage: {path}" in capsys.readouterr().out

    rows = _usage_rows(path)
    assert rows[0] == ["email", *FEATURE_COLUMNS]
    # 内容は分析結果が持つ特徴量そのもの（CSV 側で読み直し・再計算をしていない）
    features = analyze.analyze(input_dir / "org-a", "2026-06", cfg, org="org-a") \
        .product_usage.features
    assert [r[0] for r in rows[1:]] == list(features.index)
    values = dict(zip(rows[0], rows[1]))
    assert values["total_demand_usd"] == f"{float(features.iloc[0, 0]):.2f}"
    assert values["code_demand_share"] == "1.0000"     # 明細は Claude Code のみ


def _prohibited_config(tmp_path: Path, product: str) -> str:
    """指定した product を禁止扱いにする上書き設定（他のキーは既定のまま）。"""
    path = tmp_path / "config.yaml"
    path.write_text(f'product_policy:\n  prohibited: ["{product}"]\n',
                    encoding="utf-8", newline="\n")
    return str(path)


def _run_with_config(input_dir: Path, tmp_path: Path, config: str) -> tuple[int, Path]:
    output_dir = tmp_path / "reports"
    rc = main([
        "analyze", "--config", config, "--input-dir", str(input_dir),
        "--output-dir", str(output_dir), "--month", "2026-06",
    ])
    return rc, output_dir


# email に "@" を含まない行は、シート判定の対象外の組織サービス利用として扱われる
ORG_SERVICE_EMAIL = "(org service usage)"

# ユーザ向けの警告（人数で数える）と組織サービス向けの警告（行数で数える）の目印
USER_PROHIBITED = "product の利用行があります"
ORG_PROHIBITED = "product の組織サービス利用行があります"
UNCLASSIFIED_WARNING = "product_policy の分類に無い product の明細があります"


def test_prohibited_product_is_warned(make_input, tmp_path, capsys):
    """禁止指定した product の利用行があれば実行時に警告する。"""
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0, product="Chat")]},
        members=["a@x.jp,Standard"], org="org-a",
    )
    assert _run_with_config(input_dir, tmp_path, _prohibited_config(tmp_path, "Chat"))[0] == 0
    out = capsys.readouterr().out
    assert "--- 警告 ---" in out
    assert USER_PROHIBITED in out and "Chat" in out


def test_prohibited_warning_absent_without_observation(make_input, tmp_path, capsys):
    """同じ設定でも、その product の利用行が無ければ警告しない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0, product="Claude Code")]},
        members=["a@x.jp,Standard"], org="org-a",
    )
    assert _run_with_config(input_dir, tmp_path, _prohibited_config(tmp_path, "Chat"))[0] == 0
    assert "禁止指定された product" not in capsys.readouterr().out


def test_prohibited_product_in_org_service_rows_is_warned(make_input, tmp_path, capsys):
    """禁止 product が組織サービス利用の行にしか無くても警告する。

    特徴量はシート判定の対象になるユーザ行だけで計算するため、この行は
    usage-summary.csv には現れない。警告が唯一の経路になる。
    """
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0, product="Claude Code"),
                     spend_row(ORG_SERVICE_EMAIL, 3.0, product="Code Review")]},
        members=["a@x.jp,Standard"], org="org-a",
    )
    config = _prohibited_config(tmp_path, "Code Review")
    rc, out_dir = _run_with_config(input_dir, tmp_path, config)
    assert rc == 0
    out = capsys.readouterr().out
    assert ORG_PROHIBITED in out and "Code Review" in out and "1 行" in out
    assert USER_PROHIBITED not in out          # ユーザは誰も使っていない

    # ユーザ単位の特徴量は組織サービス利用行の影響を受けない
    rows = _usage_rows(out_file(out_dir, USAGE_SUMMARY))
    assert [r[0] for r in rows[1:]] == ["a@x.jp"]
    assert dict(zip(rows[0], rows[1]))["prohibited_observed"] == "False"


def test_prohibited_product_warned_for_users_and_org_service_separately(
    make_input, tmp_path, capsys
):
    """ユーザ行と組織サービス利用行の両方にあれば、単位の違う警告が両方出る。"""
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0, product="Code Review"),
                     spend_row(ORG_SERVICE_EMAIL, 3.0, product="Code Review")]},
        members=["a@x.jp,Standard"], org="org-a",
    )
    config = _prohibited_config(tmp_path, "Code Review")
    assert _run_with_config(input_dir, tmp_path, config)[0] == 0
    out = capsys.readouterr().out
    assert USER_PROHIBITED in out and "1 名" in out
    assert ORG_PROHIBITED in out and "1 行" in out


def test_unclassified_product_warns_only_in_cli_output(make_input, tmp_path, capsys):
    """正式分析の警告に表記と人数を示し、終了コードと成果物には反映しない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("alice@x.jp", 10.0, product="Prototype Console")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    rc, out_dir = _run_with_config(input_dir, tmp_path, CONFIG)
    assert rc == 0
    out = capsys.readouterr().out
    warnings = out.partition("--- 警告 ---\n")[2].partition("\n--- 出力 ---")[0]
    assert f"{UNCLASSIFIED_WARNING}: Prototype Console（1 名）" in warnings
    assert "config.yaml > product_policy" in warnings

    assert out_file(out_dir, REPORT).is_file()
    marker = UNCLASSIFIED_WARNING.encode("utf-8")
    for path in out_dir.rglob("*"):
        if path.is_file():
            assert marker not in path.read_bytes(), path


def test_prohibited_and_unclassified_warnings_exclude_blank_names(make_input, tmp_path, capsys):
    """禁止指定だけの名前は両方の警告に出て、名前が空の行の issue は出ない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("alice@x.jp", 10.0, product="Prototype Console"),
                     spend_row("alice@x.jp", 5.0, product="")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    config = _prohibited_config(tmp_path, "Prototype Console")
    assert _run_with_config(input_dir, tmp_path, config)[0] == 0
    out = capsys.readouterr().out
    warnings = out.partition("--- 警告 ---\n")[2].partition("\n--- 出力 ---")[0]
    assert warnings.count(f"{USER_PROHIBITED}: Prototype Console（1 名）") == 1
    assert warnings.count(f"{UNCLASSIFIED_WARNING}: Prototype Console（1 名）") == 1
    assert "product 名が空の明細行が" not in out


def test_unclassified_product_in_org_service_rows_is_not_warned(make_input, tmp_path, capsys):
    """組織サービス利用にだけ現れる新しい名前は分類の警告に出ない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("alice@x.jp", 10.0),
                     spend_row(ORG_SERVICE_EMAIL, 3.0, product="Prototype Console")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    assert _run_with_config(input_dir, tmp_path, CONFIG)[0] == 0
    assert UNCLASSIFIED_WARNING not in capsys.readouterr().out


def test_unclassified_product_in_unused_snapshot_is_not_warned(make_snapshots, tmp_path, capsys):
    """同月の主データに採用しなかったスナップショットの名前は報告しない。"""
    input_dir = make_snapshots(
        "2026-06", {"2026-06-10": [spend_row("alice@x.jp", 5.0, product="Prototype Console")],
                    "2026-06-30": [spend_row("alice@x.jp", 10.0)]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    assert _run_with_config(input_dir, tmp_path, CONFIG)[0] == 0
    assert UNCLASSIFIED_WARNING not in capsys.readouterr().out


def test_preview_does_not_warn_about_unclassified_products(make_input, tmp_path, capsys):
    """速報では分類に無い名前の警告を出さない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("alice@x.jp", 10.0, product="Prototype Console")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    assert _run_with(input_dir, tmp_path / "reports", CONFIG, "--preview", "--days", "10") == 0
    assert UNCLASSIFIED_WARNING not in capsys.readouterr().out


@pytest.mark.parametrize("extra", [(), ("--format", "json")], ids=["text", "json"])
def test_doctor_does_not_warn_about_unclassified_products(make_input, capsys, extra):
    """doctor のテキストと JSON のどちらにも分類に無い名前の警告は出ない。"""
    input_dir = make_input(
        {"2026-06": [spend_row("alice@x.jp", 10.0, product="Prototype Console")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06", *extra) == 0
    out = capsys.readouterr().out
    assert UNCLASSIFIED_WARNING not in out
    assert "UNCLASSIFIED_PRODUCT_OBSERVED" not in out


def test_example_analysis_does_not_warn_about_unclassified_products(tmp_path, capsys):
    """サンプルの対象月を両組織で分析し、分類に無い名前の警告が無いことを確かめる。"""
    examples = REPO_ROOT / "examples"
    assert _analyze_nested(str(examples / "config.yaml"), examples / "input", tmp_path,
                           "--month", "2026-08", "--org", "org-b", "--org", "org-c") == 0
    out = capsys.readouterr().out
    assert "=== org-b 2026-08" in out
    assert "=== org-c 2026-08" in out
    assert UNCLASSIFIED_WARNING not in out


def test_unknown_org_errors(make_input, tmp_path, capsys):
    input_dir = _make_two_orgs(make_input)
    rc, _ = _run(input_dir, tmp_path, "--org", "nope")
    assert rc == 1
    assert "組織が見つかりません" in capsys.readouterr().err


def test_month_missing_in_one_org_is_skipped(make_input, tmp_path, capsys):
    input_dir = _make_two_orgs(make_input)  # org-b は 2026-05 が無い
    rc, out = _run(input_dir, tmp_path, "--month", "2026-05")
    assert rc == 0
    assert out_file(out, REPORT, month="2026-05").exists()
    assert not (out / "org-b").exists()
    assert "スキップした組織: org-b" in capsys.readouterr().out


def _assert_migration_guidance(err: str) -> None:
    """旧レイアウトを検出したときの案内（何をどこへ移すか）が出ていること。

    spend/ だけを移しても分析は始まらないため、移す対象を漏れなく挙げていることまで
    確かめる（members/ が無い状態は analyze のエラーになる）。
    """
    assert "旧レイアウト" in err
    assert "init-org" in err and "<組織名>" in err
    for item in ("spend/", "members/", "code-analytics/", "members-info"):
        assert item in err
    assert "docs/setup.md" in err


def test_flat_layout_errors_with_migration_guidance(make_input, tmp_path, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0)]}, members=["a@x.jp,Standard"],
    )
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06")
    assert rc == 1
    _assert_migration_guidance(capsys.readouterr().err)
    # 黙って無視も部分的な出力もしない
    assert not out.exists()


def test_flat_layout_errors_with_org_option(make_input, tmp_path, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0)]}, members=["a@x.jp,Standard"],
    )
    rc, _ = _run(input_dir, tmp_path, "--org", "org-a")
    assert rc == 1
    _assert_migration_guidance(capsys.readouterr().err)


def test_flat_layout_beside_orgs_errors(make_input, tmp_path, capsys):
    input_dir = _make_two_orgs(make_input)
    make_input({"2026-06": [spend_row("c@z.jp", 5.0)]})  # 直下にも spend/ を作る
    rc, out = _run(input_dir, tmp_path)
    assert rc == 1
    # 組織ディレクトリがあっても、直下のデータを黙って無視して分析を進めない
    _assert_migration_guidance(capsys.readouterr().err)
    assert not out.exists()


def test_flat_layout_errors_in_discuss(make_input, tmp_path, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0)]}, members=["a@x.jp,Standard"],
    )
    rc = main([
        "discuss", "--config", CONFIG, "--dry-run",
        "--input-dir", str(input_dir), "--output-dir", str(tmp_path / "reports"),
    ])
    assert rc == 1
    _assert_migration_guidance(capsys.readouterr().err)


# --- --decision-version（V2 判定の主成果物と根拠） ---
#
# 判定そのものは tests/test_decision_evidence.py が固定する。ここで確かめるのは
# 「V2 の結論を主成果物へ写すこと」と「V1 の成果物が変わらないこと」。

# V1 の主成果物5種（decision-evidence は含まない）
_V1_ARTIFACTS = (REPORT, DETAILS, DASHBOARD, RECOMMENDATIONS, USAGE_SUMMARY)


def _v2_config(tmp_path: Path) -> str:
    """判定の版 v2 を明示した上書き設定（他のキーは既定のまま）。"""
    path = tmp_path / "config.yaml"
    path.write_text("decision:\n  version: v2\n", encoding="utf-8", newline="\n")
    return str(path)


def _run_with(input_dir: Path, output_dir: Path, config: str, *extra: str) -> int:
    return main([
        "analyze", "--config", config,
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
        "--month", "2026-06", *extra,
    ])


def test_default_writes_evidence_and_explicit_v1_does_not(make_input, tmp_path, capsys):
    """既定の V2 は根拠を出力一覧に載せ、V1 は根拠も残存の通知も出さない。"""
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06", "--org", "org-a")
    assert rc == 0
    path = out_file(out, DECISION_EVIDENCE)
    assert path.is_file()
    assert f"evidence: {path}" in capsys.readouterr().out
    rc, out = _run(input_dir, tmp_path / "v1", "--month", "2026-06", "--org", "org-a",
                   "--decision-version", "v1")
    assert rc == 0
    assert not out_file(out, DECISION_EVIDENCE).exists()
    printed = capsys.readouterr().out
    assert "evidence:" not in printed
    assert f"{out_file(out, DECISION_EVIDENCE).name} は今回の実行では更新されません" not in printed


def test_decision_version_v2_writes_the_evidence(make_input, tmp_path, capsys):
    """--decision-version v2 で根拠 CSV を書き、出力一覧と内訳を出す。"""
    input_dir = _make_two_orgs(make_input)
    rc, out = _run(input_dir, tmp_path, "--month", "2026-06", "--org", "org-a",
                   "--decision-version", "v2")
    assert rc == 0
    path = out_file(out, DECISION_EVIDENCE)
    assert path.is_file()
    printed = capsys.readouterr().out
    assert f"evidence: {path}" in printed
    assert "V2判定:" in printed
    assert f"{path.name} は今回の実行では更新されません" not in printed


def _assert_v2_artifacts(out, org="org-a"):
    """V2 の列構成とサマリを確認する。"""
    rows = _csv_rows(out_file(out, RECOMMENDATIONS, org=org))
    columns = list(rows[0])
    assert "reason" in columns
    assert columns[columns.index("confidence") + 1] == "reason"
    assert not {"cost_if_standard_usd", "cost_if_premium_usd", "rec_low", "rec_high",
                "cap_suspected"}.intersection(columns)
    assert "上限到達疑い（Standard）" not in out_file(out, REPORT, org=org).read_text(encoding="utf-8")


def _csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _assert_same_artifacts(actual, expected):
    for artifact in _V1_ARTIFACTS:
        assert out_file(actual, artifact).read_bytes() == out_file(expected, artifact).read_bytes()


def test_default_matches_explicit_v2_and_v1_keeps_its_artifacts(make_input, tmp_path):
    """既定は明示した V2 と全ファイルが一致し、明示した V1 は従来の列と節を保つ。"""
    input_dir = _make_two_orgs(make_input)
    default, v1, v2 = (tmp_path / name for name in ("default", "v1", "v2"))
    for out, args in ((default, ()), (v1, ("--decision-version", "v1")),
                      (v2, ("--decision-version", "v2"))):
        assert _run_with(input_dir, out, CONFIG, "--org", "org-a", *args) == 0
    default_dir, v2_dir = (out / "org-a" / "2026-06" for out in (default, v2))
    assert {p.name: p.read_bytes() for p in default_dir.iterdir()} == {
        p.name: p.read_bytes() for p in v2_dir.iterdir()}
    _assert_v2_artifacts(default)
    columns = set(_csv_rows(out_file(v1, RECOMMENDATIONS))[0])
    assert {"cost_if_standard_usd", "cost_if_premium_usd", "rec_low", "rec_high",
            "cap_suspected"} <= columns
    assert "reason" not in columns
    assert "上限到達疑い（Standard）" in out_file(v1, REPORT).read_text(encoding="utf-8")
    names = {a.name("2026-06", "org-a") for a in _V1_ARTIFACTS}
    assert {p.name for p in (v1 / "org-a" / "2026-06").iterdir()} == names
    assert {p.name for p in default_dir.iterdir()} == names | {
        DECISION_EVIDENCE.name("2026-06", "org-a")}


def test_config_selects_v1_and_the_flag_overrides_v2(make_input, tmp_path):
    """設定の V1 と、V2 設定への CLI の V1 指定は、明示した V1 と一致する。"""
    input_dir = _make_two_orgs(make_input)
    config = _v2_config(tmp_path)
    enabled, back, v1, configured = (tmp_path / name for name in ("on", "off", "v1", "configured"))
    assert _run_with(input_dir, enabled, config, "--org", "org-a") == 0
    _assert_v2_artifacts(enabled)
    assert out_file(enabled, DECISION_EVIDENCE).is_file()
    assert _run_with(input_dir, back, config, "--org", "org-a", "--decision-version", "v1") == 0
    assert not out_file(back, DECISION_EVIDENCE).exists()
    assert _run_with(input_dir, v1, CONFIG, "--org", "org-a", "--decision-version", "v1") == 0
    _assert_same_artifacts(back, v1)
    Path(config).write_text("decision:\n  version: v1\n", encoding="utf-8", newline="\n")
    assert _run_with(input_dir, configured, config, "--org", "org-a") == 0
    assert not out_file(configured, DECISION_EVIDENCE).exists()
    _assert_same_artifacts(configured, v1)


def test_v1_run_warns_about_a_leftover_evidence_file(make_input, tmp_path, capsys):
    """V1 への再生成は残存根拠を保ち、主成果物だけを V1 に戻す。"""
    input_dir = _make_two_orgs(make_input)
    out, reference = tmp_path / "reports", tmp_path / "reference"
    assert _run_with(input_dir, out, CONFIG, "--org", "org-a", "--decision-version", "v2") == 0
    path = out_file(out, DECISION_EVIDENCE)
    before = path.read_bytes()
    capsys.readouterr()
    assert _run_with(input_dir, out, CONFIG, "--org", "org-a", "--decision-version", "v1") == 0
    printed = capsys.readouterr().out
    notice = (f"{path.name} は今回の実行では更新されません"
              "（今回の主成果物は V1 判定で、このファイルは前回の V2 判定の根拠です。"
              "--decision-version v2 で再実行すると主成果物も V2 判定になります。"
              "V1 と V2 を並べて比べるときは、別の --output-dir へ出力してください）")
    assert notice in printed
    assert path.read_bytes() == before
    assert _run_with(input_dir, reference, CONFIG, "--org", "org-a", "--decision-version", "v1") == 0
    _assert_same_artifacts(out, reference)
    for artifact in _V1_ARTIFACTS:
        assert notice not in out_file(out, artifact).read_text(encoding="utf-8-sig")


def test_v2_after_v1_does_not_warn_about_stale_evidence(make_input, tmp_path, capsys):
    input_dir = _make_two_orgs(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, CONFIG, "--org", "org-a", "--decision-version", "v1") == 0
    capsys.readouterr()
    assert _run_with(input_dir, out, CONFIG, "--org", "org-a", "--decision-version", "v2") == 0
    path = out_file(out, DECISION_EVIDENCE)
    printed = capsys.readouterr().out
    assert f"evidence: {path}" in printed
    assert f"{path.name} は今回の実行では更新されません" not in printed


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_decision_version_cannot_be_combined_with_preview(
    make_input, tmp_path, capsys, version
):
    """速報モードは V2 判定を行わないので、判定の版を指定させない。"""
    input_dir = _make_two_orgs(make_input)
    rc = _run_with(input_dir, tmp_path / "reports", CONFIG, "--preview", "--days", "10",
                   "--decision-version", version)
    assert rc == 1
    assert "--decision-version" in capsys.readouterr().err


def test_preview_with_the_config_enabled_says_v2_is_skipped(make_input, tmp_path, capsys):
    """設定で有効にした V2 を速報で黙って無視しない（組織ごとに1行知らせる）。"""
    input_dir = _make_two_orgs(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _v2_config(tmp_path), "--org", "org-a",
                     "--preview", "--days", "10") == 0
    assert "速報モードでは V2 判定を行いません" in capsys.readouterr().out
    assert not out_file(out, DECISION_EVIDENCE).exists()


def test_v2_writes_one_evidence_file_per_org(make_input, tmp_path):
    """複数組織の実行では組織ごとに根拠 CSV を書く。"""
    input_dir = _make_two_orgs(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, CONFIG, "--decision-version", "v2") == 0
    for org in ("org-a", "org-b"):
        assert out_file(out, DECISION_EVIDENCE, org=org).is_file()


def _counting(monkeypatch, module, name: str) -> list[int]:
    """module.name の呼び出し回数を数える（元の実装はそのまま呼ぶ）。"""
    calls: list[int] = []
    original = getattr(module, name)

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


def test_v1_run_adds_no_extra_computation(make_input, tmp_path, monkeypatch):
    """V1 の実行では対象月の product 特徴量だけを計算し、シート変更の検出もしない。

    V2 の結線で V1 の実行に計算・読み取りが増えていないことを固定する（増えても
    出力は変わらないため、他のテストでは気づけない）。
    """
    input_dir = _make_two_orgs(make_input)      # org-a は 2026-05・2026-06 の2ヶ月
    features = _counting(monkeypatch, pipeline, "compute_product_usage")
    detect = _counting(monkeypatch, seat_changes, "detect_from_input")
    evaluate = _counting(monkeypatch, decision_evidence, "evaluate_org")
    apply = _counting(monkeypatch, decision_evidence, "apply")

    assert _run_with(input_dir, tmp_path / "reports", CONFIG, "--org", "org-a",
                     "--decision-version", "v1") == 0
    assert len(features) == 1     # 対象月のみ（過去月の特徴量は計算しない）
    assert detect == []
    assert evaluate == []
    assert apply == []


def test_v2_run_computes_only_target_month_features_and_detects_changes(
    make_input, tmp_path, monkeypatch
):
    """V2 の実行でも対象月の特徴量だけを計算し、シート変更の検出を組織ごとに1度行う。"""
    input_dir = _make_two_orgs(make_input)
    features = _counting(monkeypatch, pipeline, "compute_product_usage")
    detect = _counting(monkeypatch, seat_changes, "detect_from_input")
    evaluate = _counting(monkeypatch, decision_evidence, "evaluate_org")
    apply = _counting(monkeypatch, decision_evidence, "apply")

    assert _run_with(input_dir, tmp_path / "reports", CONFIG,
                     "--decision-version", "v2") == 0
    assert len(features) == 2     # org-a・org-b の対象月だけ（過去月は計算しない）
    assert len(detect) == 2       # 組織ごとに1度
    assert len(evaluate) == 2
    assert len(apply) == 2


def _v2_cli_input(make_input, write_member_snapshots, org="org-a"):
    """昇格・降格・要観察・履歴不足・維持・対象外を持つ単一 workspace。"""
    names = ("upgrade", "idle", "grant", "review", "keep", "excluded", "observe", "conflict")
    emails = [f"{name}@example.com" for name in names]
    seats = ("Standard", "Premium", "Standard", "Standard", "Standard", "Unassigned",
             "Premium", "Standard")
    months = {
        month: [_with_uuid(email, 10, f"id-{i}", net=0) for i, email in enumerate(emails)]
        for month in ("2026-04", "2026-05")}
    months["2026-06"] = [
        _with_uuid(email, cost, f"id-{i}", net=net)
        for i, (email, cost, net) in enumerate(zip(
            emails, (720, 0, 720, 680, 10, 0, 430, 100), (160, 0, 0, 0, 0, 0, 0, 0), strict=True))]
    months["2026-06"].append(_with_uuid("conflict@example.com", 100, "other-id", net=0))
    root = make_input(months, org=org)
    members = [f"{email},{seat}" for email, seat in zip(emails, seats, strict=True)]
    write_member_snapshots(root, {
        "2026-05-10": members,
        "2026-05-20": [*members, "joined@example.com,Premium"],
        "2026-06-30": [*members, "joined@example.com,Premium"],
    }, org=org)
    _write_info(root / org, [f"{email},,,,{cap}," for email, cap in zip(
        [*emails, "joined@example.com"], (200, 0, 0, "", 0, 0, 0, 0, 0), strict=True)])
    return root


def test_v2_recommendations_match_evidence(make_input, write_member_snapshots, tmp_path):
    """主 workspace の結論・金額・確度・理由が根拠 CSV と対応する。"""
    root = _v2_cli_input(make_input, write_member_snapshots)
    out = tmp_path / "reports"
    assert _run_with(root, out, CONFIG, "--decision-version", "v2") == 0
    rows = _csv_rows(out_file(out, RECOMMENDATIONS))
    evidence = {r["email"]: r for r in _csv_rows(out_file(out, DECISION_EVIDENCE))}
    # 行が無くて対応の検査が素通りしないよう、結論の種類を先に固定する。
    assert {analyze.STATUS_CHANGE, analyze.STATUS_WATCH, analyze.STATUS_WATCH_WAIT,
            analyze.STATUS_KEEP, analyze.STATUS_EXCLUDED} <= {r["status"] for r in rows}
    assert {"upgrade_to_premium", "downgrade_to_standard"} <= {
        r["seat_action"] for r in evidence.values()}
    assert evidence["conflict@example.com"]["status"] == "no_decision"
    assert evidence["conflict@example.com"]["reason_codes"] == "IDENTITY_CONFLICT"
    assert evidence["joined@example.com"]["status"] == "no_decision"
    assert evidence["joined@example.com"]["reason_codes"] == "INSUFFICIENT_HISTORY"
    cfg = load_config(CONFIG)
    gap = cfg["seats"]["premium"]["price_usd"] - cfg["seats"]["standard"]["price_usd"]
    no_decision = {
        "CURRENT_SEAT_UNKNOWN": analyze.STATUS_UNKNOWN,
        "IDENTITY_CONFLICT": analyze.STATUS_WATCH,
        "PARTIAL_MONTH": analyze.STATUS_WATCH_WAIT,
        "INSUFFICIENT_HISTORY": analyze.STATUS_WATCH_WAIT,
    }
    confidence = {"3": "高", "2": "中", "1": "低", "": "—"}
    for row in rows:
        ev = evidence[row["email"]]
        seat = row["current_seat"]
        # 表は実装の変換関数を呼ばず、公開 CSV の対応規則を表す。
        actions = {
            "upgrade_to_premium": (analyze.STATUS_CHANGE, "premium",
                                   round(float(ev["billed_extra_usd"]) - gap, 2)),
            "downgrade_to_standard": (analyze.STATUS_CHANGE, "standard", gap),
        }
        statuses = {
            "excluded": (analyze.STATUS_EXCLUDED if seat == "unassigned"
                         else analyze.STATUS_FIXED_SEAT, seat, None),
            "no_decision": (no_decision.get(ev["reason_codes"]), seat, None),
            "observe": (analyze.STATUS_WATCH, seat, None),
        }
        status, recommended, saving = statuses.get(ev["status"], actions.get(
            ev["seat_action"], (analyze.STATUS_KEEP, seat, 0)))
        assert (row["status"], row["recommended_seat"]) == (status, recommended)
        if saving is None:
            assert row["monthly_saving_usd"] == ""
        else:
            assert float(row["monthly_saving_usd"]) == saving
        assert row["confidence"] == confidence[ev["policy_stability"]]
        assert row["reason"] == "; ".join(
            decision_evidence.REASON_LABELS[ReasonCode(code)]
            for code in ev["reason_codes"].split(";") if code)


def _recommendation_totals(rows):
    changes = [r for r in rows if r["status"] == analyze.STATUS_CHANGE]
    return (len(changes), round(sum(float(r["monthly_saving_usd"]) for r in changes), 2),
            sum(r["status"].startswith("要観察") for r in rows))


def _assert_report_totals(out, org, totals):
    changes, saving, watching = totals
    source = out_file(out, REPORT, org=org).read_text(encoding="utf-8")
    assert f"| **変更推奨** | **{changes} 名（削減見込み {_fmt_usd(saving)} /月）** |" in source
    assert f"| 要観察 | {watching} 名 |" in source


def test_v2_summaries_match_recommendations(make_input, write_member_snapshots, tmp_path):
    root = _v2_cli_input(make_input, write_member_snapshots, "org-a")
    _v2_cli_input(make_input, write_member_snapshots, "org-b")
    out = tmp_path / "reports"
    assert _run_with(root, out, CONFIG, "--decision-version", "v2") == 0
    summary = (out / "summary" / "2026-06.md").read_text(encoding="utf-8")
    for org in ("org-a", "org-b"):
        totals = _recommendation_totals(_csv_rows(out_file(out, RECOMMENDATIONS, org=org)))
        assert totals[2] > 0
        _assert_report_totals(out, org, totals)
        line = next(line for line in summary.splitlines() if line.startswith(f"| [{org}]"))
        assert line.endswith(f"| {totals[0]} 名 | {_fmt_usd(totals[1])} |")


def test_nested_v2_report_matches_all_workspace_recommendations(make_input, tmp_path):
    root, config = _nested_ready(make_input, tmp_path)
    out = tmp_path / "reports"
    assert _run_with(root, out, config, "--decision-version", "v2") == 0
    rows = _csv_rows(out_file(out, RECOMMENDATIONS, org="org-x"))
    assert {r["workspace"] for r in rows} == {"main", "second"}
    _assert_report_totals(out, "org-x", _recommendation_totals(rows))


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("version", ["v1", "v2"])
def test_cli_prints_cap_suspicion_only_for_v1(make_input, tmp_path, capsys, nested, version):
    if nested:
        root, config = _nested_ready(make_input, tmp_path)
    else:
        root, config = _make_two_orgs(make_input), CONFIG
    assert _run_with(root, tmp_path / "reports", config, "--decision-version", version) == 0
    printed = capsys.readouterr().out
    assert "要観察:" in printed
    assert ("上限到達疑い" in printed) is (version == "v1")
    assert ("V2判定:" in printed) is (version == "v2")


# --- github-summary（GitHub 由来の参考値） ---
#
# 要約そのものは tests/test_github_metrics.py が、CSV の形は tests/test_github_csv.py が
# 固定する。ここで確かめるのは「どの実行で github-summary を書くか」「書けないときに
# 何を伝えるか」「V1 の成果物が変わらないこと」「analyze が gh を呼ばないこと」。

# GitHub 分析を有効にするときの Organization 名（doctor・collect の検査でも使う）
GH_ORG = "example-org"

# キャッシュに載せる repository の一覧（analyze はこれを集計の対象として読む）
CACHE_REPOSITORIES = {"names": ["repo-a"], "excluded": 1}


def _gh_config(tmp_path: Path, **entries: str) -> str:
    """organizations だけを書いた上書き設定を作り、そのパスを返す。"""
    lines = ["organizations:"]
    for org, github_org in entries.items():
        lines += [f"  {org}:", f"    github_org: {github_org}"]
    path = tmp_path / "gh-config.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return str(path)


def _mapping(input_dir: Path, org: str, rows: tuple[str, ...]) -> None:
    """email → GitHub login の対応表（members-info の GitHub ID 列）。"""
    (input_dir / org / "members-info.csv").write_text(
        "email,GitHub ID\n" + "".join(f"{row}\n" for row in rows),
        encoding="utf-8", newline="\n",
    )


def _pr_entry(number: int = 12, repository: str = "repo-a", login: str = "alice-dev",
              author_type: str = "User", merged: str = "2026-06-03T12:00:00Z",
              commits: list[dict] | None = None) -> dict:
    """キャッシュに保存された merged PR 1件（schema 2）。"""
    return {
        "repository": repository, "number": number,
        "author_login": login, "author_type": author_type,
        "created_at": "2026-06-01T00:00:00Z", "merged_at": merged,
        "additions": 10, "deletions": 2, "is_draft": False,
        "merge_commit_oid": None, "commit_count": len(commits or []), "commits": commits or [],
    }


def _write_pr_cache(input_dir: Path, *, org: str = "org-a", month: str = "2026-06",
                    entries: list[dict] | None = None,
                    repositories: dict | None = CACHE_REPOSITORIES,
                    github_org: str = GH_ORG, text: str | None = None,
                    schema: int = PR_CACHE_SCHEMA, complete: bool = True) -> Path:
    """collect が書いたキャッシュ相当のファイルを直接置く。

    analyze は gh もネットワークも呼ばずこのファイルだけを読むので、収集の経路を
    通さずに参考値の出力を組み立てられる。text を渡すとその字句をそのまま書く
    （読めないキャッシュを表すため）。
    """
    path = input_dir / org / PR_CACHE_DIRNAME / f"prs-{month}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is not None:
        path.write_text(text, encoding="utf-8", newline="\n")
        return path
    found = [_pr_entry()] if entries is None else entries
    payload = {
        "schema": schema,
        "github_org": github_org,
        "month": month,
        "complete_windows": [
            [window.start.isoformat(), window.end.isoformat()]
            for window in month_windows(month)
        ] if complete else [],
        "prs": {f"{e['repository']}#{e['number']}": e for e in found},
    }
    if schema == 1:
        for entry in payload["prs"].values():
            for key in ("commits", "commit_count", "merge_commit_oid"):
                entry.pop(key)
    if repositories is not None:
        payload["repositories"] = repositories
    path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
    return path


def test_github_summary_is_written_for_a_gated_org(make_input, tmp_path, capsys):
    """有効にした組織で対象月のキャッシュがあれば参考値を書き、出力一覧と要約を出す。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir)
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    path = out_file(out, GITHUB_SUMMARY)
    assert path.is_file()
    printed = capsys.readouterr().out
    assert f"github: {path}" in printed
    assert "GitHub（参考値）: シートを持つ人の PR 1 件（PR あり 1 名 / 対象 1 名）" in printed
    assert "lead time（組織全体・シートを持つ人の PR）: median 60.0h" in printed


def _summary_rows(path: Path) -> list[dict[str, str]]:
    """github-summary.csv を行ごとの辞書で読む（BOM を除く）。"""
    text = path.read_bytes().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def test_github_summary_counts_only_seat_holders(make_input, tmp_path, capsys):
    """人ごとの行と組織全体の件数は、その月にシートを持つ人（standard / premium）だけ。

    未割当の人・spend にだけ居る人（シート不明）・メンバー一覧に居ない人は、対応表に
    login があっても行を持たず、その PR は対象者に当たらない作成者の件数へ入る。
    """
    input_dir = make_input(
        {"2026-06": [spend_row("p@x.jp", 10.0), spend_row("s@x.jp", 5.0),
                     spend_row("k@x.jp", 3.0)]},
        members=["p@x.jp,Premium", "s@x.jp,Standard", "u@x.jp,Unassigned",
                 "t@x.jp,Standard", "n@x.jp,Premium"],
        org="org-a",
    )
    _mapping(input_dir, "org-a", (
        "p@x.jp,premium-dev", "s@x.jp,standard-dev", "u@x.jp,unassigned-dev",
        "k@x.jp,spend-only-dev", "g@x.jp,gone-dev", "t@x.jp,", "n@x.jp,なし",
    ))
    _write_pr_cache(input_dir, entries=[
        _pr_entry(1, login="premium-dev"), _pr_entry(2, login="premium-dev"),
        _pr_entry(3, login="standard-dev"), _pr_entry(4, login="unassigned-dev"),
        _pr_entry(5, login="spend-only-dev"), _pr_entry(6, login="gone-dev"),
        _pr_entry(7, login="outsider-dev"),
    ])
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}),
                     "--org", "org-a") == 0
    rows = _summary_rows(out_file(out, GITHUB_SUMMARY))
    users = [(row["email"], row["merged_pr_count"]) for row in rows
             if row["scope"] == "user"]
    assert users == [("p@x.jp", "2"), ("s@x.jp", "1")]
    organization = rows[-1]
    assert organization["scope"] == "organization"
    # 組織全体の件数 = 人ごとの行の合計（シートを持たない人の PR は入らない）
    assert organization["merged_pr_count"] == "3"
    assert (organization["unmapped_authors"], organization["unmapped_prs"],
            organization["total_prs"]) == ("4", "4", "7")
    assert organization["lead_time_median_hours"] == "60.0"
    printed = capsys.readouterr().out
    assert "シートを持つ人の PR 3 件（PR あり 2 名 / 対象 2 名）" in printed
    # login の無い対象者は email で知らせる（「なし」の人は出さない）
    assert "シートを持つ人のうち GitHub login に対応づかない人 1 名: ['t@x.jp']" in printed
    assert "シートを持つ人の login に当たらない作成者 4 人による PR 4 件" in printed
    for login in ("unassigned-dev", "spend-only-dev", "gone-dev", "outsider-dev"):
        assert login not in printed


def test_github_summary_does_not_change_the_v1_artifacts(make_input, tmp_path):
    """参考値の併記は V1 の成果物を1バイトも変えない。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir)
    plain, gated = tmp_path / "plain", tmp_path / "gated"

    assert _run_with(input_dir, plain, CONFIG, "--org", "org-a", "--decision-version", "v1") == 0
    assert _run_with(input_dir, gated, _gh_config(tmp_path, **{"org-a": GH_ORG}),
                     "--org", "org-a", "--decision-version", "v1") == 0
    for artifact in _V1_ARTIFACTS:
        assert out_file(gated, artifact).read_bytes() == \
            out_file(plain, artifact).read_bytes()
    # 増えるのは参考値の1ファイルだけ
    assert {p.name for p in (gated / "org-a" / "2026-06").iterdir()} - \
        {p.name for p in (plain / "org-a" / "2026-06").iterdir()} == \
        {GITHUB_SUMMARY.name("2026-06", "org-a")}


def test_an_org_without_the_gate_gets_no_summary_and_no_notice(
    make_input, tmp_path, capsys
):
    """設定に無い組織は GitHub 関連の処理と通知の一切から外れる。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-b", ("b@y.jp,bob-42",))
    _write_pr_cache(input_dir, org="org-b")
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-b") == 0
    assert not out_file(out, GITHUB_SUMMARY, org="org-b").exists()
    printed = capsys.readouterr().out
    assert "github" not in printed and "GitHub" not in printed


def test_a_gated_org_without_a_cache_says_what_to_run(make_input, tmp_path, capsys):
    """キャッシュが無い月は書かずに次の一手を案内する（GitHub 無しでも成功する）。"""
    input_dir = _make_two_orgs(make_input)
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    assert not out_file(out, GITHUB_SUMMARY).exists()
    printed = capsys.readouterr().out
    assert "github-summary は書きません" in printed
    assert "collect --org org-a --source github --month 2026-06" in printed


def test_a_cache_without_a_repository_listing_says_to_collect_again(
    make_input, tmp_path, capsys
):
    """一覧を持たない旧いキャッシュは材料にならない（再収集で一覧が付く）。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir, repositories=None)
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    assert not out_file(out, GITHUB_SUMMARY).exists()
    printed = capsys.readouterr().out
    assert "repository の一覧が無いため" in printed
    assert "再実行すると一覧が保存されます" in printed


def test_preview_says_the_summary_is_skipped(make_input, tmp_path, capsys):
    """有効にした GitHub 分析を速報で黙って無視しない（組織ごとに1行知らせる）。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir)
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a",
                     "--preview", "--days", "10") == 0
    assert not out_file(out, GITHUB_SUMMARY).exists()
    assert "速報モードでは github-summary を書きません" in capsys.readouterr().out


def test_a_broken_cache_stops_the_run(make_input, tmp_path, capsys):
    """読めないキャッシュで黙って参考値を落とさない（エラーで止める）。"""
    input_dir = _make_two_orgs(make_input)
    path = _write_pr_cache(input_dir, text='{"schema":')
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}),
                     "--org", "org-a") == 1
    err = capsys.readouterr().err
    assert "JSON として読めません" in err and path.name in err
    assert not out_file(out, GITHUB_SUMMARY).exists()


def test_analyze_never_calls_gh(make_input, tmp_path, monkeypatch, capsys):
    """参考値の材料はキャッシュだけ（オフラインでも同じ結果になる）。"""
    def fail(args):
        raise AssertionError(f"analyze が gh を呼びました: {tuple(args)}")

    monkeypatch.setattr(github_collect, "run_gh", fail)
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir)
    out = tmp_path / "reports"

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    assert out_file(out, GITHUB_SUMMARY).is_file()
    assert "GitHub（参考値）" in capsys.readouterr().out


def _with_a_leftover_summary(make_input, tmp_path, capsys) -> tuple[Path, Path, bytes]:
    """参考値を1度書いた状態を作る（入力ディレクトリ・出力ディレクトリ・その中身）。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    _write_pr_cache(input_dir)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    before = out_file(out, GITHUB_SUMMARY).read_bytes()
    capsys.readouterr()
    return input_dir, out, before


def test_a_leftover_summary_is_reported_when_it_cannot_be_written(
    make_input, tmp_path, capsys
):
    """有効な組織で書けなかった実行では、残っている参考値の時点を知らせる（消さない）。"""
    input_dir, out, before = _with_a_leftover_summary(make_input, tmp_path, capsys)
    path = out_file(out, GITHUB_SUMMARY)
    # キャッシュを取り除くと、この実行では参考値を書けない
    (input_dir / "org-a" / PR_CACHE_DIRNAME / "prs-2026-06.json").unlink()

    assert _run_with(input_dir, out, _gh_config(tmp_path, **{"org-a": GH_ORG}), "--org", "org-a") == 0
    printed = capsys.readouterr().out
    assert f"{path.name} は今回の実行では更新されません" in printed
    assert path.read_bytes() == before      # 旧い成果物はツールが動かさない


def test_a_leftover_summary_is_not_mentioned_once_the_gate_is_removed(
    make_input, tmp_path, capsys
):
    """設定から外した組織では、残っている参考値にも触れない（設計書 §15.1）。

    毎月同じ通知が出続けると、対処すべき警告がその中に埋もれる。
    """
    input_dir, out, before = _with_a_leftover_summary(make_input, tmp_path, capsys)
    path = out_file(out, GITHUB_SUMMARY)

    assert _run_with(input_dir, out, CONFIG, "--org", "org-a") == 0
    printed = capsys.readouterr().out
    assert path.name not in printed and "GitHub" not in printed
    assert path.read_bytes() == before      # 触れないが消さない


# --- doctor（既存入力の検査） ---


def _doctor(input_dir: Path, *extra: str) -> int:
    return main(["doctor", "--config", CONFIG, "--input-dir", str(input_dir), *extra])


def _clean_org(make_input) -> Path:
    """問題の無い入力: 対象月とその前月のスペンド + 対象月のメンバー一覧。"""
    return make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )


def test_doctor_reports_nothing_for_clean_input(make_input, capsys):
    input_dir = _clean_org(make_input)
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "問題は見つかりませんでした" in out
    assert "エラー 0 件 / 警告 0 件" in out


def test_doctor_errors_on_missing_spend_month(make_input, capsys):
    input_dir = _clean_org(make_input)
    assert _doctor(input_dir, "--month", "2026-04") == 1
    out = capsys.readouterr().out
    assert "[error] MISSING_SPEND" in out
    assert "2026-05/2026-06" in out  # 存在する月を示す


def test_doctor_errors_on_missing_members(make_input, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-a")
    assert _doctor(input_dir, "--month", "2026-06") == 1
    assert "[error] MISSING_MEMBERS" in capsys.readouterr().out


def test_doctor_errors_on_unreadable_spend_without_leaking_path(make_input, tmp_path, capsys):
    input_dir = _clean_org(make_input)
    # 必須カラム（tokens 列）が無い CSV に差し替える
    (input_dir / "org-a" / "spend" / "spend_2026-06.csv").write_text(
        "Email,Model\na@x.jp,claude-sonnet-4-6\n", encoding="utf-8")
    assert _doctor(input_dir, "--month", "2026-06") == 1
    out = capsys.readouterr().out
    assert "[error] MISSING_SPEND" in out
    assert "必須カラムが見つかりません" in out
    # message は実行環境に依存しない（入力ディレクトリからの相対表記になる）。
    # 区切りはその OS のもの（Windows なら "\"）で、決定性は同一環境での一致を指す
    assert str(input_dir) not in out
    assert os.path.join("spend", "spend_2026-06.csv") in out


def test_doctor_warns_partial_month_and_exits_zero(make_snapshots, capsys):
    input_dir = make_snapshots(
        "2026-06", {"2026-06-15": [spend_row("a@x.jp", 10.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    # 警告だけなら exit 0
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] PARTIAL_MONTH" in out
    assert "15日分 / 暦上 30日" in out


def test_doctor_warns_missing_history_month(make_input, capsys):
    input_dir = make_input(
        {"2026-04": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] MISSING_HISTORY_MONTH" in out
    assert "2026-05" in out


def test_doctor_warns_unknown_model(make_input, capsys):
    row = spend_row("a@x.jp", 10.0).replace("claude-sonnet-4-6", "claude-mystery-1")
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [row]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] UNKNOWN_MODEL" in out
    assert "claude-mystery-1" in out


def test_doctor_warns_unverified_model_price(make_input, capsys):
    """単価パターンに一致する照合前のモデルを、単価と名前付きで警告する。"""
    row = spend_row("a@x.jp", 7.5, model="claude-opus-9-1")
    input_dir = make_input(
        {"2026-06": [row]}, members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] MODEL_PRICE_UNVERIFIED" in out
    assert "claude-opus-9-1" in out
    assert "入力 $5" in out

    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 0
    issues = json.loads(capsys.readouterr().out)
    assert all(issue["code"] != "UNKNOWN_MODEL" for issue in issues)
    unverified = [issue for issue in issues if issue["code"] == "MODEL_PRICE_UNVERIFIED"]
    assert len(unverified) == 1
    assert unverified[0]["scope"]["models"] == ["claude-opus-9-1"]


def test_doctor_skips_blank_model_for_unverified_price_warning(make_input, capsys):
    """モデル名が空の行には UNKNOWN_MODEL だけを出す。"""
    row = spend_row("a@x.jp", 10.0).replace(",claude-sonnet-4-6,", ",,")
    input_dir = make_input(
        {"2026-06": [row]}, members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] UNKNOWN_MODEL" in out
    assert "MODEL_PRICE_UNVERIFIED" not in out


def test_doctor_warns_numeric_parse_failure(make_input, capsys):
    broken = "a@x.jp,uuid-x,Claude Code,claude-sonnet-4-6,claude,10,N/A,1000,0.0,0.0"
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [broken]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] NUMERIC_PARSE_FAILED" in out
    assert "prompt_tokens 1行" in out


def test_doctor_warns_spend_user_missing_from_members(make_input, capsys):
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)],
         "2026-06": [spend_row("a@x.jp", 10.0), spend_row("b@y.jp", 20.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] MEMBER_ROW_MISSING" in out
    assert "b@y.jp" in out


def test_doctor_warns_unrecognized_seat_type(make_input, capsys):
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Enterprise"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    assert "[warning] SEAT_TYPE_UNKNOWN" in capsys.readouterr().out


def test_doctor_warns_unassigned_seat_with_usage(make_input, capsys):
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Unassigned"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] UNASSIGNED_WITH_USAGE" in out
    assert "a@x.jp" in out


def test_doctor_warns_members_month_fallback(make_input, capsys):
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Premium"], members_month="2026-05", org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] MISSING_MEMBERS" in out
    assert "2026-06 月末時点のメンバー一覧が無いため 2026-05 のファイルを使用しています" in out


def test_doctor_members_message_when_target_month_file_exists(
    make_input, write_member_snapshots, capsys
):
    """対象月のファイルが在っても末日から遠ければ別の月を採るので、そう書かない。"""
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        org="org-a",
    )
    write_member_snapshots(input_dir, {
        "2026-06-01": ["a@x.jp,Premium"],   # 対象月のファイルは在る（末日から29日前）
        "2026-07-08": ["a@x.jp,Premium"],   # 採用されるが通常運用の幅の外
    }, org="org-a")
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "2026-06 月末時点のメンバー一覧が無いため 2026-07 のファイルを使用しています" in out
    assert "2026-06 のメンバー一覧が無いため" not in out


@pytest.mark.parametrize(("date", "warns"), [
    ("2026-07-01", False),   # 月末までのデータを翌月の最初の営業日に取得する通常運用
    ("2026-07-07", False),   # 通常運用の幅ちょうど（末日の7日後）
    ("2026-07-08", True),    # 幅を超えると当時の構成と違いうるので従来どおり警告する
])
def test_doctor_members_snapshot_after_month_end(
    make_input, write_member_snapshots, capsys, date, warns
):
    """対象月末より後の members を、通常運用の範囲かどうかで出し分ける。"""
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        org="org-a",
    )
    write_member_snapshots(input_dir, {date: ["a@x.jp,Premium"]}, org="org-a")
    assert _doctor(input_dir, "--month", "2026-06") == 0
    assert ("[warning] MISSING_MEMBERS" in capsys.readouterr().out) is warns


def test_doctor_json_output_is_pure_json(make_input, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0), spend_row("b@y.jp", 20.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    # --month 未指定でも stdout は JSON のみ（対象月の通知は stderr へ）
    assert _doctor(input_dir, "--format", "json") == 0
    captured = capsys.readouterr()
    assert "対象月未指定" in captured.err
    issues = json.loads(captured.out)
    assert {i["code"] for i in issues} == {"MEMBER_ROW_MISSING"}
    for issue in issues:
        assert set(issue) == {"severity", "code", "message", "scope"}
        assert issue["severity"] == "warning"
        assert issue["scope"]["org"] == "org-a"
        assert issue["scope"]["month"] == "2026-06"


def test_doctor_json_covers_all_orgs(make_input, capsys):
    input_dir = _clean_org(make_input)
    make_input({"2026-06": [spend_row("b@y.jp", 20.0)]}, org="org-b")  # members なし
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)
    # org-a は問題なし。org-b は members 欠損（初月より前は欠月にしない）
    assert [(i["scope"]["org"], i["severity"], i["code"]) for i in issues] == [
        ("org-b", "error", "MISSING_MEMBERS"),
    ]


def test_doctor_rejects_flat_layout(make_input, capsys):
    # 使い方の誤りは構造化 issue ではなく stderr + exit 1（doctor 既定の扱い）
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0)]}, members=["a@x.jp,Premium"],
    )
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    captured = capsys.readouterr()
    _assert_migration_guidance(captured.err)
    assert captured.out == ""


def test_doctor_output_is_deterministic(make_input, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0), spend_row("b@y.jp", 20.0)]},
        members=["a@x.jp,Enterprise"], org="org-a",
    )
    outputs = []
    for _ in range(2):
        assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 0
        outputs.append(capsys.readouterr().out)
    assert outputs[0] == outputs[1]
    assert str(input_dir) not in outputs[0]


def test_doctor_history_gap_message_matches_analyze_behavior(make_input, cfg, tmp_path, capsys):
    # V1 の analyze は判定窓（対象月から暦で遡る N か月）に欠月があると変更推奨を出さず、
    # 推奨が現シートと違うユーザを「要観察（データ蓄積待ち）」にする。v1 の設定の doctor の
    # 案内もこの挙動と一致させる
    input_dir = make_input(
        {"2026-04": [spend_row("a@x.jp", 10.0)], "2026-06": [spend_row("a@x.jp", 12.0)]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    # analyze 側の実挙動を同じ入力で固定する（将来 analyze が変わればこのテストが落ちる）
    result = analyze.analyze(input_dir / "org-a", "2026-06", cfg, org="org-a")
    assert result.months_used == ["2026-04", "2026-06"]      # 2026-05 は欠月
    assert result.users.iloc[0]["recommended_seat"] == "standard"
    assert result.users.iloc[0]["status"] == "要観察（データ蓄積待ち）"

    config = tmp_path / "v1.yaml"
    config.write_text("decision:\n  version: v1\n", encoding="utf-8", newline="\n")
    assert _doctor(input_dir, "--config", str(config), "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] MISSING_HISTORY_MONTH" in out
    assert "2026-05" in out
    assert "変更推奨を出さず" in out
    assert "要観察（データ蓄積待ち）" in out


def test_doctor_inspects_org_without_spend_dir(make_input, capsys):
    input_dir = _clean_org(make_input)
    (input_dir / "org-b" / "members").mkdir(parents=True)
    (input_dir / "org-b" / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\nb@y.jp,Premium\n", encoding="utf-8")
    # 全組織モードで spend/ の無い組織を黙って除外しない
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)
    assert [(i["scope"]["org"], i["code"]) for i in issues] == [("org-b", "MISSING_SPEND")]
    # --org での明示指定でもエラー終了せず JSON を返す
    assert _doctor(input_dir, "--month", "2026-06", "--org", "org-b", "--format", "json") == 1
    assert json.loads(capsys.readouterr().out)[0]["code"] == "MISSING_SPEND"


def test_doctor_errors_on_members_with_no_rows(make_input, capsys):
    input_dir = _clean_org(make_input)
    (input_dir / "org-a" / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\n", encoding="utf-8")
    assert _doctor(input_dir, "--month", "2026-06") == 1
    out = capsys.readouterr().out
    assert "[error] MISSING_MEMBERS" in out
    assert "データ行がありません" in out
    # 空のメンバー一覧との突き合わせ（全員が「members に居ない」）は行わない
    assert "MEMBER_ROW_MISSING" not in out


def test_doctor_reports_unreadable_csv_as_structured_issue(make_input, capsys):
    input_dir = _clean_org(make_input)
    # .csv という名前のディレクトリ（read_csv が OSError を投げる）
    (input_dir / "org-a" / "spend" / "spend_2026-07.csv").mkdir()
    assert _doctor(input_dir, "--month", "2026-07", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)  # traceback で落ちず JSON が出る
    assert next((i["severity"], i["code"]) for i in issues) == ("error", "MISSING_SPEND")
    assert "読めません" in issues[0]["message"]


def test_doctor_json_order_is_independent_of_org_option_order(make_input, capsys):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 10.0)]},
        members=["a@x.jp,Enterprise"], org="org-a",   # warning のみ
    )
    make_input({"2026-06": [spend_row("b@y.jp", 20.0)]}, org="org-b")  # members なし=error
    outputs = []
    for orgs in (("org-a", "org-b"), ("org-b", "org-a")):
        args = [a for org in orgs for a in ("--org", org)]
        assert _doctor(input_dir, "--month", "2026-06", "--format", "json", *args) == 1
        outputs.append(capsys.readouterr().out)
    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0])[0]["severity"] == "error"


def test_doctor_warns_blank_model_cell(make_input, capsys):
    blank = "a@x.jp,uuid-x,Claude Code,,,10,1000000,100000,0.0,0.0"
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [blank]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 0
    issue = next(i for i in json.loads(capsys.readouterr().out) if i["code"] == "UNKNOWN_MODEL")
    assert "model が空の 1行" in issue["message"]
    assert issue["scope"]["blank_model_rows"] == 1
    assert issue["scope"]["models"] == []


def test_doctor_checks_members_even_without_target_month(make_input, tmp_path, capsys):
    input_dir = tmp_path / "input"
    (input_dir / "org-a" / "spend").mkdir(parents=True)   # 空の spend/、members/ なし
    assert _doctor(input_dir, "--format", "json") == 1
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == [
        "MISSING_MEMBERS", "MISSING_SPEND",
    ]


def test_doctor_checks_members_content_without_target_month(tmp_path, capsys):
    # 対象月が決まらない経路でも、ヘッダのみのメンバー一覧を error にする
    input_dir = tmp_path / "input"
    (input_dir / "org-a" / "spend").mkdir(parents=True)
    members = input_dir / "org-a" / "members"
    members.mkdir(parents=True)
    (members / "members_2026-06.csv").write_text("Email,Seat Type\n", encoding="utf-8")
    assert _doctor(input_dir, "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)
    assert [i["code"] for i in issues] == ["MISSING_MEMBERS", "MISSING_SPEND"]
    assert "データ行がありません" in issues[0]["message"]


def test_doctor_uses_latest_month_when_month_is_omitted(make_input, cfg):
    from seat_analyzer import data_quality
    input_dir = _clean_org(make_input)
    # month=None は「最新月を対象にする」意味。月が存在するのに MISSING_SPEND にしない
    issues = data_quality.inspect_input(input_dir / "org-a", None, cfg, org="org-a")
    assert issues == []


def test_doctor_reports_unreadable_input_dir_as_json(tmp_path, capsys):
    missing = tmp_path / "nope"
    assert _doctor(missing, "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)   # stdout は JSON のまま
    assert [i["code"] for i in issues] == ["MISSING_SPEND"]
    assert "org" not in issues[0]["scope"]         # 組織を特定できない
    # 入力ディレクトリの絶対パスを message へ持ち込まない
    assert str(missing) not in issues[0]["message"]


def test_doctor_input_dir_message_is_environment_independent(tmp_path, capsys):
    messages = []
    for name in ("a", "bbbbbbbbbb"):     # 長さの違う別パスでも同じ message になる
        target = tmp_path / name / "input"
        assert _doctor(target, "--format", "json") == 1
        issue = json.loads(capsys.readouterr().out)[0]
        messages.append(issue["message"])
        assert str(target) not in issue["message"]
        assert str(tmp_path) not in issue["message"]
    assert messages[0] == messages[1]


def test_doctor_reports_missing_input_dir_with_org_option(tmp_path, capsys):
    # 入力ディレクトリが無い場合は組織名の検証より先に構造化 issue にする
    assert _doctor(tmp_path / "nope", "--org", "org-a", "--format", "json") == 1
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == ["MISSING_SPEND"]


def test_doctor_reports_input_without_org_dirs_as_issue(tmp_path, capsys):
    # 組織ディレクトリが1つも無い入力（spend/ 以外の残骸だけ）は構造化 issue にする。
    # 検査すべき組織を1つも解決できないので、組織単位の検査結果は出さない
    (tmp_path / "input" / "members").mkdir(parents=True)
    assert _doctor(tmp_path / "input", "--format", "json") == 1
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == ["MISSING_SPEND"]


def test_doctor_heading_without_org_and_month(tmp_path, capsys):
    assert _doctor(tmp_path / "nope") == 1
    assert "=== 入力検査 ===" in capsys.readouterr().out


def test_doctor_rejects_hand_made_org_named_spend(tmp_path, capsys):
    # 組織名 spend は init-org が作らせないが、手で作られたものは実行時に止める
    # （直下 spend/ と区別できないため analyze と同じ旧レイアウト扱いにする）
    org = tmp_path / "input" / "spend"
    (org / "spend").mkdir(parents=True)
    (org / "spend" / "spend_2026-06.csv").write_text(
        "Email,Model,Prompt Tokens,Completion Tokens\na@x.jp,claude-sonnet-4-6,1000,100\n",
        encoding="utf-8")
    assert _doctor(tmp_path / "input", "--month", "2026-06") == 1
    _assert_migration_guidance(capsys.readouterr().err)


def test_doctor_picks_latest_members_snapshot_without_target_month(
    tmp_path, write_member_snapshots, capsys
):
    # 同一月に複数ある場合、ファイル名順ではなくスナップショット日付の新しい方を採る
    input_dir = tmp_path / "input"
    (input_dir / "org-a" / "spend").mkdir(parents=True)
    members = input_dir / "org-a" / "members"
    members.mkdir(parents=True)
    (members / "members-z-2026-06-01.csv").write_text("Email,Seat Type\n", encoding="utf-8")
    (members / "members-a-2026-06-30.csv").write_text(
        "Email,Seat Type\na@x.jp,Premium\n", encoding="utf-8")
    assert _doctor(input_dir, "--format", "json") == 1
    # 新しい 06-30 にはデータ行があるため MISSING_MEMBERS は出ない
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == ["MISSING_SPEND"]


def test_doctor_accepts_org_named_like_input_subdir(tmp_path, capsys):
    # 組織名が members でも旧レイアウトと誤認しない（analyze は組織として扱える）
    org = tmp_path / "input" / "members"
    (org / "spend").mkdir(parents=True)
    (org / "spend" / "spend_2026-06.csv").write_text(
        "Email,Model,Prompt Tokens,Completion Tokens\na@x.jp,claude-sonnet-4-6,1000,100\n",
        encoding="utf-8")
    (org / "members").mkdir(parents=True)
    (org / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\na@x.jp,Premium\n", encoding="utf-8")
    assert _doctor(tmp_path / "input", "--month", "2026-06", "--format", "json") == 0
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == []


def test_doctor_rejects_invalid_org_name_like_analyze(make_input, capsys):
    input_dir = _clean_org(make_input)
    (input_dir / ".hidden" / "spend").mkdir(parents=True)   # 入力構造を持つ不正名
    assert _doctor(input_dir, "--month", "2026-06") == 1
    assert "組織名が不正です" in capsys.readouterr().err


def test_doctor_distinguishes_unresolvable_filenames_from_absence(make_input, capsys):
    input_dir = _clean_org(make_input)
    # 月をまたぐ期間のファイル名（ingest はエラーにする）。--month は省略する
    (input_dir / "org-a" / "spend" / "spend-2026-06-01-to-2026-07-05.csv").write_text(
        "Email,Seat Type\n", encoding="utf-8")
    assert _doctor(input_dir, "--format", "json") == 1
    issue = next(i for i in json.loads(capsys.readouterr().out) if i["code"] == "MISSING_SPEND")
    assert "ファイル名から解決できません" in issue["message"]
    assert "期間が月をまたぐ" in issue["message"]


def test_doctor_warns_single_date_named_spend(make_input, tmp_path, capsys):
    input_dir = _clean_org(make_input)
    spend = input_dir / "org-a" / "spend"
    (spend / "spend_2026-06.csv").rename(spend / "spend-report-2026-06-15.csv")
    assert _doctor(input_dir, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    assert "[warning] PARTIAL_MONTH" in out
    assert "全月データであることを確認できません" in out


def test_doctor_numeric_failure_counts_affected_rows(make_input, capsys):
    both = "a@x.jp,uuid-x,Claude Code,claude-sonnet-4-6,claude,10,N/A,bad,0.0,0.0"
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 10.0)], "2026-06": [both]},
        members=["a@x.jp,Premium"], org="org-a",
    )
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 0
    issue = next(
        i for i in json.loads(capsys.readouterr().out) if i["code"] == "NUMERIC_PARSE_FAILED"
    )
    # 1行で2列とも失敗しても影響行数は1（セル数は別キー）
    assert issue["scope"]["rows"] == 1
    assert issue["scope"]["cells"] == 2


def _tree_state(root: Path) -> list[tuple]:
    """ツリーの状態（パス・種類・サイズ・更新時刻・内容ハッシュ）。読み取り専用の検証用。"""
    state = []
    for path in sorted(root.rglob("*")):
        stat = path.stat()
        digest = (
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        )
        state.append((
            str(path.relative_to(root)), path.is_dir(),
            stat.st_size, stat.st_mtime_ns, digest,
        ))
    return state


def test_doctor_writes_no_files(make_input, tmp_path):
    input_dir = _clean_org(make_input)
    before = _tree_state(tmp_path)
    assert _doctor(input_dir, "--month", "2026-06") == 0
    # ファイルの増減だけでなく、既存ファイルの内容・更新時刻も変わらない
    assert _tree_state(tmp_path) == before


def test_doctor_ignores_leftover_input_subdir_when_orgs_exist(make_input, capsys):
    input_dir = _clean_org(make_input)
    (input_dir / "members").mkdir()          # 移行し損ねた入力サブディレクトリの残骸
    # 直下 spend/ が無ければ analyze は組織を処理する。doctor も同じ入力で止まらない
    assert _doctor(input_dir, "--month", "2026-06") == 0
    assert "問題は見つかりませんでした" in capsys.readouterr().out


def test_doctor_reports_spend_rescan_failure_as_issue(make_input, monkeypatch, capsys):
    input_dir = _clean_org(make_input)

    def _boom(*_args, **_kwargs):
        # 月の一覧を得た後にファイルが差し替わった状況を再現する
        raise ValueError("spend: 2026-06 のCSVが複数あり期間から優先順を判断できません")

    monkeypatch.setattr("seat_analyzer.ingest.spend_file_period", _boom)
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)   # traceback で落ちず JSON が出る
    assert ("error", "MISSING_SPEND") in [(i["severity"], i["code"]) for i in issues]
    assert any("再確認できません" in i["message"] for i in issues)


def test_doctor_reports_vanished_history_month_as_issue(make_input, monkeypatch, capsys):
    input_dir = _clean_org(make_input)
    original = ingest.spend_file_period

    def _vanished(directory, month):
        # 対象月は正常、過去月だけ引き当てられない（検査中に消えた）状況を再現する
        return None if month == "2026-05" else original(directory, month)

    monkeypatch.setattr("seat_analyzer.ingest.spend_file_period", _vanished)
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    errors = [i for i in json.loads(capsys.readouterr().out) if i["severity"] == "error"]
    assert [(i["code"], i["scope"]["month"]) for i in errors] == [
        ("MISSING_SPEND", "2026-05"),
    ]


def test_init_org_creates_scaffold(tmp_path):
    input_dir, output_dir = tmp_path / "input", tmp_path / "reports"
    rc = main([
        "init-org", "org-x", "org-y",
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
    ])
    assert rc == 0
    for org in ("org-x", "org-y"):
        for sub in ("spend", "members", "code-analytics"):
            assert (input_dir / org / sub).is_dir()
        assert (output_dir / org).is_dir()
        # members-info.csv はヘッダ行のみの雛形が作られる。人が Excel で開くファイルなので
        # BOM 付き（BOM 無しだと Windows の Excel が日本語ヘッダを化けさせる）
        info = input_dir / org / "members-info.csv"
        assert info.read_bytes().startswith(b"\xef\xbb\xbf")
        assert info.read_text(encoding="utf-8-sig") == (
            "email,部署,チーム,職種,追加クレジット上限,備考,GitHub ID\n"
        )
    assert discover_orgs(input_dir) == ["org-x", "org-y"]


def test_init_org_points_out_flat_layout_data(tmp_path, capsys):
    # 旧レイアウトからの移行の入口。analyze が拒否するデータの置き場を雛形作成時に知らせる
    input_dir = tmp_path / "input"
    (input_dir / "spend").mkdir(parents=True)
    assert main(["init-org", "org-x", "--input-dir", str(input_dir),
                 "--output-dir", str(tmp_path / "reports")]) == 0
    out = capsys.readouterr().out
    assert "旧レイアウト" in out and "<組織名>" in out
    for item in ("spend/", "members/", "code-analytics/", "members-info"):
        assert item in out
    assert "docs/setup.md" in out


def test_init_org_rejects_org_named_spend(tmp_path, capsys):
    # 作れてしまうと、雛形が旧レイアウトの目印と重なり分析できないワークスペースになる。
    # 大文字小文字を無視して拒否する（既定の Windows / macOS では同じディレクトリになる）
    input_dir, output_dir = tmp_path / "input", tmp_path / "reports"
    for bad in ("spend", "Spend"):
        rc = main([
            "init-org", bad, "--input-dir", str(input_dir), "--output-dir", str(output_dir),
        ])
        assert rc == 1
        assert "予約" in capsys.readouterr().err
    # 1つでも不正なら1つも作らない（正当な名前と併記した場合も含む）
    assert main([
        "init-org", "org-x", "spend",
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
    ]) == 1
    assert not input_dir.exists()
    # 正当な組織名は従来どおり作れる
    assert main([
        "init-org", "org-x", "--input-dir", str(input_dir), "--output-dir", str(output_dir),
    ]) == 0
    assert (input_dir / "org-x" / "spend").is_dir()


def test_init_org_does_not_overwrite_filled_members_info(tmp_path):
    input_dir, output_dir = tmp_path / "input", tmp_path / "reports"
    args = ["init-org", "org-x", "--input-dir", str(input_dir), "--output-dir", str(output_dir)]
    assert main(args) == 0
    # ユーザが記入した状態を再 init-org しても上書きしない
    info = input_dir / "org-x" / "members-info.csv"
    info.write_text("email,部署,チーム,職種,備考\na@x.jp,開発,基盤,エンジニア,\n", encoding="utf-8")
    assert main(args) == 0
    assert "a@x.jp" in info.read_text(encoding="utf-8")


def test_init_org_rejects_reserved_and_invalid_names(tmp_path, capsys):
    # summary=予約 / a/b=パス区切り / .hidden=先頭ドット / org|x=Markdown を壊す文字
    # NUL=Windows のデバイス名 / org.=Windows が末尾のドットを落とす / a:b=NTFS で不可
    for bad, fragment in (
        ("summary", "予約"),
        ("a/b", "使えない文字"),
        (".hidden", "不正"),
        ("org|x", "使えない文字"),
        ("NUL", "予約デバイス名"),
        ("org.", "末尾のドット"),
        ("a:b", "使えない文字"),
    ):
        rc = main([
            "init-org", bad,
            "--input-dir", str(tmp_path / "input"), "--output-dir", str(tmp_path / "reports"),
        ])
        assert rc == 1
        assert fragment in capsys.readouterr().err
    assert not (tmp_path / "input").exists()


# --- doctor の GitHub 検査（config で有効にした組織のみ） ---
#
# gh は差し替えて一度も実行しない。ここで見るのは結線（どの組織を対象にするか・
# gh を何回呼ぶか・出力のどこへ出すか）で、issue の中身は tests/test_data_quality.py。


def _stub_gh(monkeypatch, *, authenticated: bool = True) -> list[tuple[str, ...]]:
    """gh の呼び出しを記録して固定の応答を返す（実際の gh は呼ばない）。"""
    from seat_analyzer.github_collect import GhResult

    calls: list[tuple[str, ...]] = []
    rate = json.dumps({"resources": {
        "core": {"limit": 5000, "remaining": 4999},
        "graphql": {"limit": 5000, "remaining": 5000},
    }})

    def _run(args):
        args = tuple(args)
        calls.append(args)
        if args[-1] == "status":
            return GhResult(ok=authenticated)
        if args[-1] == "rate_limit":
            return GhResult(ok=True, stdout=rate)
        return GhResult(
            ok=True, stdout="HTTP/2.0 200 OK\nX-Oauth-Scopes: read:org, repo\n\n{}\n")

    monkeypatch.setattr("seat_analyzer.github_collect.run_gh", _run)
    return calls


def _doctor_with(config: str, input_dir: Path, *extra: str) -> int:
    return main(["doctor", "--config", config, "--input-dir", str(input_dir), *extra])


def test_doctor_does_not_touch_gh_without_the_config(make_input, monkeypatch, capsys):
    """github_org を設定していない組織は GitHub の処理と警告から一切除外される。"""
    input_dir = _clean_org(make_input)
    calls = _stub_gh(monkeypatch)

    assert _doctor(input_dir, "--month", "2026-06") == 0

    assert calls == []
    assert "GITHUB" not in capsys.readouterr().out


def test_doctor_checks_github_for_a_configured_org(make_input, tmp_path, monkeypatch, capsys):
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    calls = _stub_gh(monkeypatch)

    # 対応表が無いだけなので warning（exit 0）
    assert _doctor_with(config, input_dir, "--month", "2026-06") == 0

    out = capsys.readouterr().out
    assert "[warning] GITHUB_MAPPING_MISSING" in out
    assert [call[-1] for call in calls] == [
        "status", "user", "rate_limit", f"orgs/{GH_ORG}"]


def test_doctor_reports_nothing_when_the_mapping_is_complete(
    make_input, tmp_path, monkeypatch, capsys
):
    input_dir = _clean_org(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,octo-example",))
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_gh(monkeypatch)

    assert _doctor_with(config, input_dir, "--month", "2026-06") == 0
    assert "問題は見つかりませんでした" in capsys.readouterr().out


def test_doctor_github_error_sets_the_exit_code(make_input, tmp_path, monkeypatch, capsys):
    input_dir = _clean_org(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,octo-example",))
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_gh(monkeypatch, authenticated=False)

    assert _doctor_with(config, input_dir, "--month", "2026-06") == 1
    assert "[error] GH_NOT_AUTHENTICATED" in capsys.readouterr().out


def test_doctor_probes_gh_once_for_several_orgs(make_input, tmp_path, monkeypatch, capsys):
    """認証・scope・利用上限は組織数ぶん叩かず、1回の結果を使い回す。"""
    input_dir = _clean_org(make_input)
    make_input(
        {"2026-05": [spend_row("b@y.jp", 10.0)], "2026-06": [spend_row("b@y.jp", 12.0)]},
        members=["b@y.jp,Premium"], org="org-b",
    )
    config = _gh_config(tmp_path, **{"org-a": GH_ORG, "org-b": "another-example"})
    calls = _stub_gh(monkeypatch, authenticated=False)

    assert _doctor_with(config, input_dir, "--month", "2026-06") == 1

    assert [call[-1] for call in calls] == ["status"]
    # 認証の失敗は、有効にした各組織の issue として出る（組織別に読んで完結する）
    issues = [line for line in capsys.readouterr().out.splitlines()
              if "GH_NOT_AUTHENTICATED" in line]
    assert len(issues) == 2


def test_doctor_limits_github_checks_to_the_selected_orgs(
    make_input, tmp_path, monkeypatch, capsys
):
    input_dir = _clean_org(make_input)
    make_input(
        {"2026-05": [spend_row("b@y.jp", 10.0)], "2026-06": [spend_row("b@y.jp", 12.0)]},
        members=["b@y.jp,Premium"], org="org-b",
    )
    config = _gh_config(tmp_path, **{"org-b": GH_ORG})
    calls = _stub_gh(monkeypatch)

    assert _doctor_with(config, input_dir, "--month", "2026-06", "--org", "org-a") == 0

    assert calls == []
    assert "GITHUB" not in capsys.readouterr().out


def test_doctor_warns_about_a_config_key_without_an_org(
    make_input, tmp_path, monkeypatch, capsys
):
    """綴り違いで GitHub の検査が黙って全部飛ぶ状態を、独立したセクションで知らせる。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-typo": GH_ORG})
    calls = _stub_gh(monkeypatch)

    assert _doctor_with(config, input_dir, "--month", "2026-06") == 0

    out = capsys.readouterr().out
    assert calls == []
    assert "=== 設定検査 ===" in out
    assert "[warning] GITHUB_CONFIG_UNMATCHED" in out
    assert "org-typo" in out
    # 組織別のセクションの後に出す
    assert out.index("=== org-a") < out.index("=== 設定検査 ===")


def test_doctor_config_warning_uses_all_orgs_not_the_selection(
    make_input, tmp_path, monkeypatch, capsys
):
    """--org で選ばなかった組織を「一致しない」と言わない。"""
    input_dir = _clean_org(make_input)
    make_input(
        {"2026-06": [spend_row("b@y.jp", 12.0)]}, members=["b@y.jp,Premium"], org="org-b")
    config = _gh_config(tmp_path, **{"org-b": GH_ORG})
    _stub_gh(monkeypatch)

    assert _doctor_with(config, input_dir, "--month", "2026-06", "--org", "org-a") == 0
    assert "GITHUB_CONFIG_UNMATCHED" not in capsys.readouterr().out


def test_doctor_config_warning_is_in_the_json_output(
    make_input, tmp_path, monkeypatch, capsys
):
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-typo": GH_ORG})
    _stub_gh(monkeypatch)

    assert _doctor_with(config, input_dir, "--month", "2026-06", "--format", "json") == 0

    issues = json.loads(capsys.readouterr().out)
    assert [i["code"] for i in issues] == ["GITHUB_CONFIG_UNMATCHED"]
    assert issues[0]["scope"] == {"config_org": "org-typo", "known_orgs": ["org-a"]}


def test_doctor_does_not_blame_the_config_when_the_input_is_unreadable(
    tmp_path, monkeypatch, capsys
):
    """入力を読めていないだけの状態で、設定側の綴りを疑わせない。"""
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_gh(monkeypatch)

    assert _doctor_with(config, tmp_path / "nope", "--format", "json") == 1
    assert [i["code"] for i in json.loads(capsys.readouterr().out)] == ["MISSING_SPEND"]


# --- collect --source github（PR メタデータの収集） ---
#
# gh は差し替えて一度も実行しない。ここで見るのは結線（opt-in の判定・キャッシュの置き場所・
# 表示と終了コード）で、収集そのものは tests/test_github_collect.py。

COLLECT_MONTH = "2026-08"

# 対象月の全窓が完了する日（月末 + 2日）。収集は「今日」を見るため固定する
COLLECT_TODAY = dt.date(2026, 9, 2)


def _repo(name: str, archived: bool = False, fork: bool = False) -> dict:
    """repository 一覧の1要素（発見が読む fork・is_template と、読まない archived を持つ）。"""
    return {"name": name, "archived": archived, "fork": fork, "is_template": False}


def _graphql(call: tuple[str, ...]) -> bool:
    """その呼び出しが PR 検索（GraphQL）か。repository の発見は REST。"""
    return call[:3] == ("api", "-i", "graphql")


def _stub_search(monkeypatch, response=None, today: dt.date = COLLECT_TODAY,
                 repos: list[dict] | None = None,
                 listing_status: int = 200) -> list[tuple[str, ...]]:
    """repository の発見と PR 検索の応答、そして「今日」を差し替える。

    既定は repository 1件の一覧と 0 件の検索結果。response は PR 検索にだけ適用する
    （発見が先に走るので両方へ適用すると検索の分岐に届かない）。発見そのものを失敗
    させる場合は listing_status を 200 以外にする。

    今日を固定するのは、窓の完了判定が実行日で変わらないようにするため。
    """
    from seat_analyzer.github_collect import GhResult

    payload = json.dumps({"data": {"search": {
        "issueCount": 0,
        "pageInfo": {"hasNextPage": False, "endCursor": None},
        "nodes": [],
    }}})
    normal = GhResult(ok=True, stdout=f"HTTP/2.0 200 OK\n\n{payload}\n")
    listing = json.dumps([_repo("repo-a")] if repos is None else repos)
    found = GhResult(
        ok=200 <= listing_status < 300,
        stdout=f"HTTP/2.0 {listing_status} -\n\n{listing}\n",
    )
    calls: list[tuple[str, ...]] = []

    def _run(args):
        args = tuple(args)
        calls.append(args)
        if not _graphql(args):
            return found
        return normal if response is None else response

    monkeypatch.setattr("seat_analyzer.github_collect.run_gh", _run)
    monkeypatch.setattr("seat_analyzer.github_collect._today", lambda: today)
    return calls


def _collect(config: str, input_dir: Path, *extra: str) -> int:
    return main([
        "collect", "--source", "github", "--config", config,
        "--input-dir", str(input_dir), "--month", COLLECT_MONTH, *extra,
    ])


def _cache_path(input_dir: Path, org: str = "org-a") -> Path:
    return input_dir / org / "github-cache" / f"prs-{COLLECT_MONTH}.json"


def test_collect_requires_the_github_opt_in(make_input, tmp_path, monkeypatch, capsys):
    """github_org を設定していない組織では収集しない（gh を呼ばない）。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-b": GH_ORG})
    calls = _stub_search(monkeypatch)

    assert _collect(config, input_dir, "--org", "org-a") == 1

    err = capsys.readouterr().err
    assert "組織 org-a は GitHub 分析が有効ではありません" in err
    assert "organizations.org-a.github_org" in err
    assert calls == []
    assert not _cache_path(input_dir).exists()


def test_collect_writes_the_cache_and_prints_one_line(
    make_input, tmp_path, monkeypatch, capsys
):
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    calls = _stub_search(monkeypatch)

    assert _collect(config, input_dir, "--org", "org-a") == 0

    out = capsys.readouterr().out
    path = _cache_path(input_dir)
    progress = [
        f"org-a {COLLECT_MONTH}: {window.start}〜{window.end} を取得しています（{i}/5）"
        for i, window in enumerate(month_windows(COLLECT_MONTH), start=1)
    ]
    assert out.splitlines() == [
        *progress,
        f"org-a {COLLECT_MONTH}: merged PR 0 件・コミット 0 件（今回 0 件を更新）→ {path}",
        "  対象 repository 1 件（fork / template を除外 0 件）",
    ]
    assert json.loads(path.read_text(encoding="utf-8"))["github_org"] == GH_ORG
    # 窓の数だけ検索する（対象月は5窓）。その前に repository の一覧を1回読む
    assert len([call for call in calls if _graphql(call)]) == 5
    assert len(calls) == 6


def test_collect_notes_the_window_it_will_refetch(
    make_input, tmp_path, monkeypatch, capsys
):
    """対象月が終わっていない期間は次回も取り直すことを伝える。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch, today=dt.date(2026, 8, 10))

    assert _collect(config, input_dir, "--org", "org-a") == 0
    assert "次回の実行で再取得します" in capsys.readouterr().out


def test_collect_reports_an_interrupted_collection(
    make_input, tmp_path, monkeypatch, capsys
):
    from seat_analyzer.github_collect import GhResult

    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch, response=GhResult(
        ok=False, stdout="HTTP/2.0 429 Too Many Requests\nRetry-After: 60\n\n{}\n"))

    assert _collect(config, input_dir, "--org", "org-a") == 1

    captured = capsys.readouterr()
    assert "merged PR 0 件" in captured.out
    assert "収集を中断しました: 2026-08-01〜2026-08-07 で" in captured.err
    assert "GitHub API の利用上限に達しました" in captured.err
    assert "再実行すると続きから収集します" in captured.err


def test_collect_names_the_status_of_an_unreadable_response(
    make_input, tmp_path, monkeypatch, capsys
):
    from seat_analyzer.github_collect import GhResult

    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch, response=GhResult(
        ok=False, stdout="HTTP/2.0 500 Internal Server Error\n\n{}\n"))

    assert _collect(config, input_dir, "--org", "org-a") == 1

    err = capsys.readouterr().err
    assert "GitHub API の応答を解釈できませんでした（HTTP 500）" in err


def test_collect_does_not_show_the_raw_gh_output(
    make_input, tmp_path, monkeypatch, capsys
):
    """gh の生出力・token・ヘッダの値は表示しない。"""
    from seat_analyzer.github_collect import GhResult

    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch, response=GhResult(
        ok=False,
        stdout=("HTTP/2.0 403 Forbidden\n"
                "X-GitHub-SSO: required; url=https://example.invalid\n"
                "\n"
                '{"message": "gh の診断の文言"}\n'),
    ))

    assert _collect(config, input_dir, "--org", "org-a") == 1

    captured = capsys.readouterr()
    assert "診断" not in captured.out + captured.err
    assert "example.invalid" not in captured.out + captured.err


def test_collect_asks_for_a_login_when_gh_is_not_authenticated(
    make_input, tmp_path, monkeypatch, capsys
):
    """gh は動くが未ログイン（終了コード 4）のとき、認証の案内まで届く。

    ここだけ subprocess を差し替えるのは、終了コードの分類から表示までを通すため。
    未ログインは最初の呼び出し（repository の発見）で分かるので、そこで止まる。
    """
    from seat_analyzer.github_collect import GH_EXIT_AUTH_REQUIRED

    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    monkeypatch.setattr("seat_analyzer.github_collect.shutil.which", lambda _: "gh")
    monkeypatch.setattr(
        "seat_analyzer.github_collect.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=GH_EXIT_AUTH_REQUIRED, stdout=b""),
    )
    monkeypatch.setattr("seat_analyzer.github_collect._today", lambda: COLLECT_TODAY)

    assert _collect(config, input_dir, "--org", "org-a") == 1

    err = capsys.readouterr().err
    assert "gh の認証がありません（gh auth login を実行してください）" in err
    assert "repository の一覧を取得できませんでした" in err
    assert not _cache_path(input_dir).exists()


def test_collect_saves_the_repository_listing(
    make_input, tmp_path, monkeypatch, capsys
):
    """収集は PR と一緒に repository の一覧も保存し、対象と除外の件数を出す。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch, repos=[
        _repo("repo-a"), _repo("old", archived=True), _repo("copy", fork=True),
    ])

    assert _collect(config, input_dir, "--org", "org-a") == 0

    assert "対象 repository 2 件（fork / template を除外 1 件）" in capsys.readouterr().out
    payload = json.loads(_cache_path(input_dir).read_text(encoding="utf-8"))
    assert payload["repositories"] == {"names": ["old", "repo-a"], "excluded": 1}


def test_collect_stops_when_the_repository_listing_fails(
    make_input, tmp_path, monkeypatch, capsys
):
    """一覧を得られなければ PR の検索へ進まず、キャッシュも書かない。

    部分的な一覧で集計すると、一覧に載らなかった repository の PR が「対象外」へ
    流れて参考指標が黙って小さく出る。
    """
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    calls = _stub_search(monkeypatch, listing_status=403)

    assert _collect(config, input_dir, "--org", "org-a") == 1

    err = capsys.readouterr().err
    assert "repository の一覧を取得できませんでした（HTTP 403）" in err
    assert not _cache_path(input_dir).exists()
    assert not any(_graphql(call) for call in calls)


def test_collect_rejects_an_unknown_org(make_input, tmp_path, monkeypatch, capsys):
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch)

    assert _collect(config, input_dir, "--org", "org-x") == 1
    assert "組織が見つかりません" in capsys.readouterr().err


@pytest.mark.parametrize("month", ["2026-13", "202608", "2026-8", "../2026-08"])
def test_collect_rejects_a_bad_month(make_input, tmp_path, monkeypatch, capsys, month):
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    calls = _stub_search(monkeypatch)

    rc = main([
        "collect", "--source", "github", "--config", config,
        "--input-dir", str(input_dir), "--org", "org-a", "--month", month,
    ])

    assert rc == 1
    assert "対象月の形式が不正です" in capsys.readouterr().err
    assert calls == []


@pytest.mark.parametrize("args", [
    ["collect", "--org", "org-a", "--month", COLLECT_MONTH],            # --source なし
    ["collect", "--source", "browser", "--org", "org-a",
     "--month", COLLECT_MONTH],                                        # 未対応の収集元
    ["collect", "--source", "github", "--month", COLLECT_MONTH],        # --org なし
    ["collect", "--source", "github", "--org", "org-a"],                # --month なし
    ["collect", "--source", "github", "--org", "org-a", "--org", "org-b",
     "--month", COLLECT_MONTH],                                        # github は1組織ずつ
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--profile", "corp"],                   # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--keep-browser"],                      # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--timeout", "5"],                      # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--import", "corp-current-20261007-110009"],  # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--setup", "corp"],                     # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--finish-setup", "corp"],              # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--login", "corp"],                     # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--list-orgs", "corp"],                 # claude 専用
    ["collect", "--source", "github", "--org", "org-a",
     "--month", COLLECT_MONTH, "--check-login"],                       # claude 専用
    ["collect", "--source", "claude", "--timeout", "0"],               # 1 分以上
    ["collect", "--source", "claude", "--timeout", "x"],               # 整数
    # --setup・--finish-setup・--login・--list-orgs・--import は単独で使う
    ["collect", "--source", "claude", "--setup", "corp", "--login", "corp"],
    ["collect", "--source", "claude", "--setup", "corp", "--org", "org-a"],
    ["collect", "--source", "claude", "--setup", "corp", "--month", "2026-10"],
    ["collect", "--source", "claude", "--setup", "corp", "--dry-run"],
    ["collect", "--source", "claude", "--setup", "corp", "--keep-browser"],
    ["collect", "--source", "claude", "--setup", "corp", "--timeout", "5"],
    ["collect", "--source", "claude", "--setup", "corp", "--profile", "corp"],
    ["collect", "--source", "claude", "--setup", "corp", "--finish-setup", "corp"],
    ["collect", "--source", "claude", "--finish-setup", "corp", "--org", "org-a"],
    ["collect", "--source", "claude", "--finish-setup", "corp", "--dry-run"],
    ["collect", "--source", "claude", "--finish-setup", "corp", "--keep-browser"],
    ["collect", "--source", "claude", "--finish-setup", "corp", "--timeout", "5"],
    ["collect", "--source", "claude", "--finish-setup", "corp", "--import", "x"],
    ["collect", "--source", "claude", "--login", "corp", "--keep-browser"],
    ["collect", "--source", "claude", "--list-orgs", "corp", "--org", "org-a"],
    ["collect", "--source", "claude", "--list-orgs", "corp", "--dry-run"],
    ["collect", "--source", "claude", "--list-orgs", "corp", "--import", "x"],
    ["collect", "--source", "claude", "--import", "x", "--dry-run"],
    ["collect", "--source", "claude", "--import", "x", "--org", "org-a"],
    ["collect", "--source", "claude", "--import", "x", "--month", "2026-10"],
    ["collect", "--source", "claude", "--import", "x", "--keep-browser"],
    # --check-login も単独で使う（--timeout・--keep-browser だけは併用できる）
    ["collect", "--source", "claude", "--check-login", "--org", "org-a"],
    ["collect", "--source", "claude", "--check-login", "corp", "--profile", "corp"],
    ["collect", "--source", "claude", "--check-login", "--month", "2026-10"],
    ["collect", "--source", "claude", "--check-login", "--dry-run"],
    ["collect", "--source", "claude", "--check-login", "--list-orgs", "corp"],
    ["collect", "--source", "claude", "--check-login", "corp", "--login", "corp"],
    ["collect", "--source", "claude", "--check-login", "--import", "x"],
])
def test_collect_requires_its_options(args):
    """必須オプションと収集元の選択肢は argparse が弾く（収集元ごとの組み合わせも同じ扱い）。"""
    with pytest.raises(SystemExit) as excinfo:
        main(args)
    assert excinfo.value.code == 2


def test_collect_github_rejects_dry_run(capsys):
    """GitHub での dry-run は専用の理由を表示して終了コード2にする。"""
    with pytest.raises(SystemExit) as excinfo:
        main(["collect", "--source", "github", "--org", "org-a",
              "--month", COLLECT_MONTH, "--dry-run"])
    assert excinfo.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1].endswith(
        "--dry-run は --source github では使えません")


def test_collect_failure_text_covers_every_failure():
    """中断の理由はどの GhFailure でも表示の文言を持つ（語彙が増えたとき引き当てで落ちない）。"""
    from seat_analyzer.cli import _COLLECT_FAILURE_TEXT
    from seat_analyzer.github_collect import GhFailure

    assert set(_COLLECT_FAILURE_TEXT) == set(GhFailure)


# --- collect --source claude --dry-run（claude.ai の CSV 取得の計画） ---
#
# ブラウザは起動しない。ここで見るのは opt-in の判定・絞り込み・計画の表示と終了コードで、
# 計画そのものは tests/test_claude_export.py。

CLAUDE_UUID1 = "00000000-0000-4000-8000-000000000001"
CLAUDE_UUID2 = "00000000-0000-4000-8000-000000000002"
CLAUDE_UUID3 = "00000000-0000-4000-8000-000000000003"
CLAUDE_UUID4 = "00000000-0000-4000-8000-000000000004"

# 当月 2026-10・前月 2026-09 になる「今日」
CLAUDE_TODAY = dt.date(2026, 10, 7)


def _claude_config(tmp_path: Path, *, organizations: str | None = None,
                   chrome: Path | str | None = None) -> str:
    """Chrome・プロファイル・staging を tmp_path に向けた上書き設定を作り、そのパスを返す。

    organizations を省くと、単一スペースの example（corp）・org-a（group）と、
    入れ子レイアウトの example2（main・second とも corp）を書く。
    """
    if organizations is None:
        organizations = (
            "organizations:\n"
            "  example:\n"
            "    claude_export:\n"
            "      profile: corp\n"
            f"      org_id: {CLAUDE_UUID1}\n"
            "  org-a:\n"
            "    claude_export:\n"
            "      profile: group\n"
            f"      org_id: {CLAUDE_UUID4}\n"
            "      kinds: [spend]\n"
            "  example2:\n"
            "    workspaces:\n"
            "      main:\n"
            "        primary: true\n"
            "        claude_export:\n"
            "          profile: corp\n"
            f"          org_id: {CLAUDE_UUID2}\n"
            "      second:\n"
            "        claude_export:\n"
            "          profile: corp\n"
            f"          org_id: {CLAUDE_UUID3}\n"
        )
    chrome = tmp_path / "chrome-bin" if chrome is None else chrome
    path = tmp_path / "claude-config.yaml"
    path.write_text(
        organizations
        + "claude_export:\n"
        f"  chrome_path: {json.dumps(str(chrome))}\n"
        f"  profiles_dir: {json.dumps(str(tmp_path / 'profiles'))}\n"
        f"  staging_dir: {json.dumps(str(tmp_path / 'exports'))}\n",
        encoding="utf-8", newline="\n",
    )
    return str(path)


def _claude_input(tmp_path: Path) -> Path:
    """example・org-a・example2/main の組織ディレクトリだけを作る（second は未作成）。"""
    input_dir = tmp_path / "input"
    for rel in ("example", "org-a", "example2/main"):
        (input_dir / rel).mkdir(parents=True)
    return input_dir


def _dry_run(config: str, input_dir: Path, monkeypatch, *extra: str) -> int:
    monkeypatch.setattr(
        "seat_analyzer.claude_export.local_today", lambda: CLAUDE_TODAY)
    monkeypatch.setattr("seat_analyzer.claude_export.utc_now", lambda: CLAUDE_NOW)
    monkeypatch.setattr("seat_analyzer.claude_export.local_timezone", lambda: CLAUDE_TZ)
    return main([
        "collect", "--source", "claude", "--dry-run", "--config", config,
        "--input-dir", str(input_dir), *extra,
    ])


def test_collect_claude_dry_run_prints_the_plan(tmp_path, monkeypatch, capsys):
    chrome = tmp_path / "chrome-bin"
    chrome.write_bytes(b"")
    config = _claude_config(tmp_path, chrome=chrome)
    input_dir = _claude_input(tmp_path)
    (tmp_path / "profiles" / "group").mkdir(parents=True)

    assert _dry_run(config, input_dir, monkeypatch, "--month", "2026-09") == 0

    sep = os.sep
    all_dirs = "{members,spend,code-analytics}"
    missing = "  組織ディレクトリがありません（init-org で作成）"
    assert capsys.readouterr().out.splitlines() == [
        f"Chrome: {chrome}",
        f"staging: {tmp_path / 'exports'}",
        (f"profile corp: 前月モード（2026-09）  プロファイル {tmp_path / 'profiles' / 'corp'}"
         "（未作成。--setup corp が必要）"),
        (f"  example          {CLAUDE_UUID1}  members, spend, code"
         f"  → {input_dir / 'example'}{sep}{all_dirs}{sep}"),
        (f"  example2/main    {CLAUDE_UUID2}  members, spend, code"
         f"  → {input_dir / 'example2' / 'main'}{sep}{all_dirs}{sep}"),
        (f"  example2/second  {CLAUDE_UUID3}  members, spend, code"
         f"  → {input_dir / 'example2' / 'second'}{sep}{all_dirs}{sep}{missing}"),
        f"profile group: 前月モード（2026-09）  プロファイル {tmp_path / 'profiles' / 'group'}",
        f"  org-a            {CLAUDE_UUID4}  spend  → {input_dir / 'org-a'}{sep}spend{sep}",
    ]
    # 計画を表示するだけで、何も作らない
    assert not (tmp_path / "exports").exists()
    assert not (tmp_path / "profiles" / "corp").exists()
    assert not (input_dir / "example" / "spend").exists()


def test_collect_claude_dry_run_defaults_to_the_current_month(tmp_path, monkeypatch, capsys):
    config = _claude_config(tmp_path)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch) == 0
    assert "profile corp: 当月モード（2026-10）" in capsys.readouterr().out


def test_collect_claude_dry_run_narrows_by_org_and_profile(tmp_path, monkeypatch, capsys):
    config = _claude_config(tmp_path)
    input_dir = _claude_input(tmp_path)

    assert _dry_run(config, input_dir, monkeypatch, "--org", "example2",
                    "--org", "org-a") == 0
    out = capsys.readouterr().out
    assert "example2/main" in out and "example2/second" in out and "org-a" in out
    assert "  example  " not in out and CLAUDE_UUID1 not in out

    assert _dry_run(config, input_dir, monkeypatch, "--profile", "group") == 0
    out = capsys.readouterr().out
    assert "profile group:" in out and "profile corp:" not in out


def test_collect_claude_dry_run_names_a_missing_chrome(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "no-chrome"
    config = _claude_config(tmp_path, chrome=missing)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        f"Chrome: {missing} が見つかりません（claude_export.chrome_path を確認してください）")


def test_collect_claude_dry_run_without_a_chrome_setting(tmp_path, monkeypatch, capsys):
    """Chrome の場所が未設定で見つからない場合も従来の案内を先頭に出す。"""
    config = _claude_config(tmp_path, chrome="")
    monkeypatch.setattr(claude_export, "find_chrome", lambda _: None)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "Chrome: 見つかりません。claude_export.chrome_path を設定してください"
    )


RECEIPT_TODAY = dt.date(2026, 12, 2)


@pytest.fixture
def receipt_cli(tmp_path, monkeypatch):
    """領収書の今日とカレントディレクトリを固定し、入力を作らないことを確認する。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(claude_export, "local_today", lambda: RECEIPT_TODAY)
    yield
    assert not (tmp_path / "input").exists()


@pytest.mark.parametrize(("extra", "message"), [
    ([], "--month か --date のどちらか一方"),
    (["--month", "2026-11", "--date", "2026-11-18"], "--month か --date のどちらか一方"),
    (["--month", "2026-13"], "--month '2026-13' は YYYY-MM 形式"),
    pytest.param(["--month", "2027-01"], "先の月は指定できません", id="future-month"),
    (["--date", "2026-02-30"], "実在する日付ではありません"),
    (["--date", "2026-12-03"], "先の日は指定できません"),
    (["--timeout", "0"], "--timeout は 1 以上の分数を指定してください"),
])
def test_collect_receipt_rejects_invalid_period_or_timeout(receipt_cli, capsys, extra, message):
    """期間と待機時間の誤りは終了コード 2 で示す。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", "receipt", "--output-dir", "receipts", *extra])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("output", [[], ["--output-dir", ""]])
def test_collect_receipt_requires_output_dir(receipt_cli, capsys, output):
    """保存先には省略時の値を持たず、空の指定も拒む。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", "receipt", "--month", "2026-11", *output])
    assert exc.value.code == 2
    assert "--source receipt では --output-dir が必要です" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [
    ["--import", "corp"], ["--setup", "corp"], ["--finish-setup", "corp"],
    ["--login", "corp"], ["--list-orgs", "corp"], ["--check-login"],
    ["--input-dir", "input"],
])
def test_collect_receipt_rejects_inapplicable_options(receipt_cli, capsys, extra):
    """プロファイル操作・CSV の取り込み・入力先の指定を拒む。"""
    with pytest.raises(SystemExit) as exc:
        main([
            "collect", "--source", "receipt", "--month", "2026-11",
            "--output-dir", "output", *extra,
        ])
    assert exc.value.code == 2
    assert f"{extra[0]} は --source receipt では使えません" in capsys.readouterr().err


@pytest.mark.parametrize("source", ["claude", "github", "otel"])
@pytest.mark.parametrize("extra", [["--date", "2026-11-18"], ["--output-dir", "output"]])
def test_collect_rejects_receipt_only_options_for_other_sources(capsys, source, extra):
    """日付と保存先は receipt だけに指定できる。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", source, "--org", "example", "--month", "2026-11", *extra])
    assert exc.value.code == 2
    assert f"{extra[0]} は --source receipt でだけ使えます" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [["--profile", "corp"], ["--keep-browser"], ["--timeout", "1"]])
def test_collect_github_rejects_derived_browser_options(capsys, extra):
    """GitHub には専用ブラウザのオプションを指定できない。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", "github", "--org", "example", "--month", "2026-11", *extra])
    assert exc.value.code == 2
    assert f"{extra[0]} は --source claude か receipt でだけ使えます" in capsys.readouterr().err


def test_collect_receipt_dry_run_prints_the_plan(receipt_cli, tmp_path, capsys):
    """対象と保存名をプロファイルごとに表示し、必要なディレクトリは作らない。"""
    chrome = tmp_path / "chrome-bin"
    chrome.write_bytes(b"")
    config = _claude_config(tmp_path, chrome=chrome)
    profiles = tmp_path / "profiles"
    (profiles / "group").mkdir(parents=True)

    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--month", "2026-11", "--output-dir", "output",
    ]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"Chrome: {chrome}",
        f"staging: {tmp_path / 'exports'}",
        "期間: 2026-11-01〜2026-11-30",
        f"保存先: {tmp_path / 'output'}（無ければ配置のときに作る）",
        (f"profile corp: プロファイル {profiles / 'corp'}"
         "（未作成。collect --source claude --setup corp が必要）"),
        f"  example          {CLAUDE_UUID1}  → <日付>_example_<元のファイル名>",
        f"  example2/main    {CLAUDE_UUID2}  → <日付>_example2-main_<元のファイル名>",
        f"  example2/second  {CLAUDE_UUID3}  → <日付>_example2-second_<元のファイル名>",
        f"profile group: プロファイル {profiles / 'group'}",
        f"  org-a            {CLAUDE_UUID4}  → <日付>_org-a_<元のファイル名>",
    ]
    for path in (tmp_path / "output", tmp_path / "exports", profiles / "corp"):
        assert not path.exists()


def test_collect_receipt_dry_run_accepts_current_month(receipt_cli, tmp_path, capsys):
    """当月の計画を出し、保存先とプロファイルを新規作成しない。"""
    config = _claude_config(tmp_path)
    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--month", "2026-12", "--output-dir", "output", "--keep-browser", "--timeout", "1",
    ]) == 0
    assert "期間: 2026-12-01〜2026-12-31" in capsys.readouterr().out
    for name in ("output", "exports", "profiles"):
        assert not (tmp_path / name).exists()


@pytest.mark.parametrize(("selection", "expected"), [
    (["--org", "example2"], [CLAUDE_UUID2, CLAUDE_UUID3]),
    (["--profile", "group"], [CLAUDE_UUID4]),
])
def test_collect_receipt_dry_run_filters_one_day_plan(
    receipt_cli, tmp_path, capsys, selection, expected,
):
    """日単位の計画を組織やプロファイルで絞り、既存の保存先を表示する。"""
    config = _claude_config(tmp_path)
    (tmp_path / "output").mkdir()
    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--date", "2026-11-18", "--output-dir", "output", *selection,
    ]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[2:4] == ["期間: 2026-11-18", f"保存先: {tmp_path / 'output'}"]
    assert [line.split()[1] for line in lines if line.startswith("  ")] == expected
    assert list((tmp_path / "output").iterdir()) == []


@pytest.mark.parametrize("single", ["a-b", "A-B"])
def test_collect_receipt_dry_run_rejects_conflicting_names(receipt_cli, tmp_path, capsys, single):
    """完全一致と大小文字だけの違いで重なるスペース名はエラーにする。"""
    config = _claude_config(tmp_path, organizations=(
        "organizations:\n"
        f"  {single}:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID1}\n"
        "  a:\n"
        "    workspaces:\n"
        "      b:\n"
        "        primary: true\n"
        "        claude_export:\n"
        "          profile: corp\n"
        f"          org_id: {CLAUDE_UUID2}\n"
    ))
    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--date", "2026-11-18", "--output-dir", "output",
    ]) == 1
    assert (
        f"エラー: {single} と a/b のスペース名が重なります（a-b）"
        in capsys.readouterr().err
    )
    assert not (tmp_path / "output").exists()


def test_collect_receipt_dry_run_requires_configured_targets(receipt_cli, tmp_path, capsys):
    """対象が無いときは CSV と同じ設定案内を出す。"""
    config = _claude_config(tmp_path, organizations="")
    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--date", "2026-11-18", "--output-dir", "output",
    ]) == 1
    assert "claude_export を設定した組織がありません" in capsys.readouterr().err


def test_collect_receipt_dry_run_rejects_unknown_profile(receipt_cli, tmp_path, capsys):
    """該当するプロファイルが無いときは CSV と同じ案内を出す。"""
    config = _claude_config(tmp_path)
    assert main([
        "collect", "--source", "receipt", "--dry-run", "--config", config,
        "--date", "2026-11-18", "--output-dir", "output", "--profile", "extra",
    ]) == 1
    assert "--profile extra を使う claude_export の対象がありません" in capsys.readouterr().err


def test_collect_receipt_requires_a_period_before_loading_config(receipt_cli, tmp_path, capsys):
    """設定ファイルが無くても、期間の指定が無ければ引数エラーにする。"""
    with pytest.raises(SystemExit) as exc:
        main([
            "collect", "--source", "receipt", "--config", str(tmp_path / "missing.yaml"),
            "--output-dir", "output",
        ])
    assert exc.value.code == 2
    assert "--month か --date のどちらか一方" in capsys.readouterr().err
    for name in ("output", "exports", "profiles"):
        assert not (tmp_path / name).exists()


def test_collect_claude_requires_the_opt_in(tmp_path, monkeypatch, capsys):
    """claude_export を書いた組織が無ければ何もせず終了コード 1。"""
    config = _claude_config(tmp_path, organizations="")
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "claude_export を設定した組織がありません" in captured.err
    assert "organizations.<組織名>.claude_export" in captured.err


def test_collect_claude_rejects_an_org_without_the_opt_in(tmp_path, monkeypatch, capsys):
    config = _claude_config(tmp_path)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch, "--org", "org-x") == 1
    assert "組織 org-x は claude_export が設定されていません" in capsys.readouterr().err


def test_collect_claude_rejects_an_unknown_profile(tmp_path, monkeypatch, capsys):
    config = _claude_config(tmp_path)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch,
                    "--org", "org-a", "--profile", "corp") == 1
    assert "--profile corp を使う claude_export の対象がありません" in capsys.readouterr().err


def test_collect_claude_rejects_org_names_that_differ_only_in_case(
    tmp_path, monkeypatch, capsys
):
    """大文字小文字だけが違う組織名は計画の段階で止め、何も表示しない。"""
    config = _claude_config(tmp_path, organizations=(
        "organizations:\n"
        "  org-a:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID1}\n"
        "  Org-A:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID2}\n"
    ))
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "claude_export を設定した組織名が衝突しています" in captured.err


@pytest.mark.parametrize("month,fragment", [
    ("2026-08", "取得できるのは当月と前月だけです（当月 2026-10・前月 2026-09）"),
    ("2026-9", "対象月の形式が不正です"),
])
def test_collect_claude_rejects_a_month_it_cannot_fetch(
    tmp_path, monkeypatch, capsys, month, fragment
):
    config = _claude_config(tmp_path)
    assert _dry_run(config, _claude_input(tmp_path), monkeypatch, "--month", month) == 1
    assert fragment in capsys.readouterr().err


# --- collect --source claude（Chrome の起動 → manifest の待機 → 検証・配置 → 終了） ---
#
# 実際の Chrome は起動しない。起動・プロセスの列挙・終了の関数を差し替え、偽の拡張機能
# （_FakeExtension）が起動のコマンドから実行内容を読んで staging に結果を書く。待機の時計と
# sleep も差し替え、待ち時間を実時間に依らせない。

CLAUDE_PID = 4242
CLAUDE_HEADERS = {
    "members": "Email,Seat Tier,Status",
    "spend": "user_email,model,product,total_prompt_tokens,total_completion_tokens",
    "code": "User,Lines this month,PRs with CC",
}
CLAUDE_KIND_DIRS = {"members": "members", "spend": "spend", "code": "code-analytics"}
# ログインの期限の判定に使う「今」と、期限を表示するローカルのタイムゾーン（UTC+9）
CLAUDE_NOW = dt.datetime(2026, 10, 7, 3, 0, tzinfo=dt.UTC)
CLAUDE_TZ = dt.timezone(dt.timedelta(hours=9))
# 取得の時刻（run_id・run.json の created_at）。取得日はこの UTC の日付 2026-10-07
CLAUDE_LOCAL_NOW = dt.datetime(2026, 10, 7, 12, 0, tzinfo=CLAUDE_TZ)
# 合成の Cookie の期限: 14 日と 5 時間 45 秒後（表示は 2026-10-21 17:00）と、1 日と 21 時間後
# （表示は 2026-10-09 09:00。既定の login_warning_days 3 を下回る）
CLAUDE_EXPIRES_LATER = "2026-10-21T08:00:45.000Z"
CLAUDE_EXPIRES_SOON = "2026-10-09T00:00:00.000Z"
CLAUDE_API_OK = {"ok": True, "status": 200, "organizations": 1}

RECEIPT_PDF = b"%PDF-1.7\nsynthetic\n%%EOF\n"
RECEIPT_FILENAME = "Receipt-0000-0000-0000.pdf"
RECEIPT_SECOND_FILENAME = "Receipt-0000-0000-0001.pdf"
RECEIPT_DATE = "2026-11-18"
RECEIPT_NOW = dt.datetime.combine(RECEIPT_TODAY, dt.time(10, 15), tzinfo=CLAUDE_TZ)
RECEIPT_MARKERS = ("MARKERTOKEN", "https://invoice.stripe.com/i/synthetic?test=1", "¥1,234")


def _claude_filename(kind: str, uuid: str) -> str:
    """当月（2026-10・今日 2026-10-07）に取得したときの元のファイル名。"""
    return {
        "members": f"members-{uuid}-2026-10-07.csv",
        "spend": f"spend-report-{uuid}-2026-10-01-to-2026-10-06.csv",
        "code": f"claude-code-{uuid}-2026-10-01-to-2026-10-31.csv",
    }[kind]


def _claude_placed_name(kind: str, uuid: str, fetched_on: str = "2026-10-07") -> str:
    """当月モードで配置される名前（Claude Code analytics だけ終了日が取得日になる）。"""
    if kind == "code":
        return f"claude-code-{uuid}-2026-10-01-to-{fetched_on}.csv"
    return _claude_filename(kind, uuid)


class _FakeClock:
    """待機に使う時計。sleep で進み、そのたびに登録した処理を呼ぶ。"""

    def __init__(self):
        self.now = 0.0
        self.on_sleep = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for hook in list(self.on_sleep):
            hook()


class _FakeExtension:
    """偽の拡張機能。起動のコマンドの URL から実行内容を読み、staging に結果を書く。

    outcomes は (dir, kind) → "ok"（正しい CSV）・{"ok": False, "reason": ...}（拡張機能の
    失敗）・{"header": ...}（ok だが中身の違う CSV）。names は (dir, kind) → 保存する
    ファイル名（省略時は対象の UUID を含む元の名前）。manifest="later" なら最初の sleep で
    manifest を書き（起動時は progress だけ）、manifest=None なら書かない。

    session はログインの確認（action "check-login"）で書く session.json の内容、
    export_session は取得で manifest の前に書く session.json の内容（どちらも run_id は
    実行のものを補う。文字列ならそのまま書き、None なら書かない）。再ログイン（action
    "login"）は実行内容を記録するだけで何も書かない。

    receipt_outcomes は dir → スペースの結果（省略時は領収書 1 件に成功）。成功した
    領収書ごとに content と size を指定でき、content が None ならファイルを作らない。
    receipt_progress_steps は sleep ごとに途中経過へ書くスペース数で、その後に結果を書く。
    """

    def __init__(self, staging: Path, clock: _FakeClock):
        self.staging = staging
        self.clock = clock
        self.commands: list[list[str]] = []
        self.specs: list[dict] = []
        self.outcomes: dict = {}
        self.manifest: str | None = "now"
        self.manifest_run_id: str | None = None
        self.orgs: object = None
        self.names: dict = {}
        self.session: dict | str | None = None
        self.export_session: dict | str | None = None
        self.receipt_outcomes: dict[str, dict] = {}
        self.receipt_progress_steps: tuple[int, ...] = ()
        self.receipt_log: list[str] = []

    @staticmethod
    def _write_session(run_dir: Path, run_id: str, session: dict | str) -> None:
        text = session if isinstance(session, str) else json.dumps({"run_id": run_id, **session})
        (run_dir / "session.json").write_text(text, encoding="utf-8")

    def launch(self, command, **kwargs) -> None:
        self.commands.append(list(command))
        url = command[-1]
        if not url.startswith(claude_export.TRIGGER_PREFIX):
            return
        spec = json.loads(urllib.parse.unquote(url[len(claude_export.TRIGGER_PREFIX):]))
        self.specs.append(spec)
        run_dir = self.staging / spec["run_id"]
        if spec.get("action") == "list-orgs":
            if self.orgs is not None:
                (run_dir / "orgs.json").write_text(json.dumps(self.orgs), encoding="utf-8")
            return
        if spec.get("action") == "check-login":
            if self.session is not None:
                self._write_session(run_dir, spec["run_id"], self.session)
            return
        if spec.get("action") == "login":
            return
        if spec.get("action") == claude_receipts.ACTION:
            self._export_receipts(run_dir, spec)
            return
        results = [self._export(run_dir, org, kind) for org in spec["orgs"] for kind in org["kinds"]]
        body = {"run_id": self.manifest_run_id or spec["run_id"], "mode": spec["mode"],
                "finished_at": "2026-10-07T02:00:49.000Z", "results": results, "log": []}
        (run_dir / "progress.json").write_text(
            json.dumps({**body, "status": "running"}), encoding="utf-8")
        if self.export_session is not None:
            self._write_session(run_dir, spec["run_id"], self.export_session)
        self._finish_manifest(run_dir, body)

    def _finish_manifest(self, run_dir: Path, body: dict) -> None:
        if self.manifest == "now":
            (run_dir / "manifest.json").write_text(
                json.dumps(body), encoding="utf-8", newline="\n",
            )
        elif self.manifest == "later":
            def finish():
                (run_dir / "manifest.json").write_text(
                    json.dumps(body), encoding="utf-8", newline="\n",
                )
                self.clock.on_sleep.remove(finish)
            self.clock.on_sleep.append(finish)

    def _export_receipts(self, run_dir: Path, spec: dict) -> None:
        finished_at = "2026-12-02T01:16:40.000Z"
        results = [self._receipt_space(run_dir, org["dir"]) for org in spec["orgs"]]
        body = {key: spec[key] for key in ("run_id", "action", "from", "to")}
        body["log"] = self.receipt_log
        final = {**body, "run_id": self.manifest_run_id or spec["run_id"],
                 "finished_at": finished_at, "orgs": results}

        def progress(count: int) -> None:
            snapshot = {**body, "status": "running",
                        "updated_at": finished_at, "orgs": results[:count]}
            (run_dir / "progress.json").write_text(
                json.dumps(snapshot), encoding="utf-8", newline="\n",
            )

        if self.export_session is not None:
            self._write_session(run_dir, spec["run_id"], self.export_session)
        if not self.receipt_progress_steps:
            progress(len(results))
            self._finish_manifest(run_dir, final)
            return

        steps = iter(self.receipt_progress_steps)

        def advance():
            count = next(steps, None)
            if count is None:
                self.clock.on_sleep.remove(advance)
                self._finish_manifest(run_dir, final)
            else:
                progress(count)

        self.clock.on_sleep.append(advance)

    def _receipt_space(self, run_dir: Path, directory: str) -> dict:
        outcome = self.receipt_outcomes.get(
            directory, {"ok": True, "rows": 24, "receipts": [_receipt_download()]},
        )
        if not outcome["ok"]:
            return {"dir": directory, **outcome}
        receipts = []
        for item in outcome["receipts"]:
            record = item.copy()
            if record["ok"]:
                content = record.pop("content", RECEIPT_PDF)
                record.setdefault("size", len(content) if content is not None else len(RECEIPT_PDF))
                if content is not None:
                    path = run_dir / directory / "receipts" / record["filename"]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(content)
            receipts.append(record)
        return {"dir": directory, **outcome, "matched": len(receipts), "receipts": receipts}

    def _export(self, run_dir: Path, org: dict, kind: str) -> dict:
        outcome = self.outcomes.get((org["dir"], kind), "ok")
        if isinstance(outcome, dict) and outcome.get("ok") is False:
            return {"dir": org["dir"], "kind": kind, **outcome}
        header = outcome["header"] if isinstance(outcome, dict) else CLAUDE_HEADERS[kind]
        name = self.names.get((org["dir"], kind)) or _claude_filename(kind, org["uuid"])
        target = run_dir.joinpath(*org["dir"].split("/"), CLAUDE_KIND_DIRS[kind], name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{header}\nuser1@example.com,x,y\n", encoding="utf-8")
        return {"dir": org["dir"], "kind": kind, "ok": True, "filename": name}


@pytest.fixture
def claude_env(tmp_path, monkeypatch):
    """合成の設定・入力・プロファイル（corp は設定済み）と、偽の Chrome・拡張機能。"""
    env = _fake_claude_env(tmp_path, monkeypatch)
    env.input_dir = _claude_input(tmp_path)
    return env


def _fake_claude_env(tmp_path, monkeypatch):
    """CSV と領収書のテストで共有する Chrome・拡張機能・プロファイルを作る。"""
    chrome = tmp_path / "chrome-bin"
    chrome.write_bytes(b"")
    config = _claude_config(tmp_path, chrome=chrome)
    staging = tmp_path / "exports"
    profiles = tmp_path / "profiles"
    _write_preferences(profiles / "corp", staging)

    clock = _FakeClock()
    ext = _FakeExtension(staging, clock)
    env = SimpleNamespace(
        tmp_path=tmp_path, chrome=chrome, config=config,
        staging=staging, profiles=profiles, clock=clock, ext=ext,
        pids=[CLAUDE_PID], listed=[], terminated=[], process_args=[],
    )

    def list_pids(profile_dir, **kwargs):
        env.listed.append(Path(profile_dir))
        env.process_args.append(("list", kwargs))
        return list(env.pids) if not callable(env.pids) else env.pids()

    def terminate(pids, **kwargs):
        env.terminated.append(list(pids))
        env.process_args.append(("terminate", kwargs))

    monkeypatch.setattr("seat_analyzer.claude_export.local_today", lambda: CLAUDE_TODAY)
    monkeypatch.setattr("seat_analyzer.claude_export.utc_now", lambda: CLAUDE_NOW)
    monkeypatch.setattr("seat_analyzer.claude_export.local_now", lambda: CLAUDE_LOCAL_NOW)
    monkeypatch.setattr("seat_analyzer.claude_export.local_timezone", lambda: CLAUDE_TZ)
    monkeypatch.setattr("seat_analyzer.claude_export.launch_chrome", ext.launch)
    monkeypatch.setattr("seat_analyzer.claude_export.list_chrome_pids", list_pids)
    monkeypatch.setattr("seat_analyzer.claude_export.terminate_chrome", terminate)
    monkeypatch.setattr("seat_analyzer.cli._monotonic", clock.monotonic)
    monkeypatch.setattr("seat_analyzer.cli._sleep", clock.sleep)
    return env


def _write_raw_preferences(profile_dir: Path, prefs: dict,
                           name: str = "Preferences") -> None:
    path = profile_dir / "Default" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(prefs), encoding="utf-8", newline="\n")


def _loaded_extension(path: Path | str, **fields) -> dict:
    """拡張機能を path から読み込んだプロファイルの設定（Chrome が書く形の一部）。"""
    return {"extensions": {"settings": {claude_export.EXTENSION_ID: {"path": str(path), **fields}}}}


def _write_preferences(profile_dir: Path, staging: Path) -> None:
    """--setup と --finish-setup を済ませたプロファイルの Preferences。"""
    prefs = _loaded_extension(claude_export.extension_dir().resolve())
    prefs.update(download={"default_directory": str(staging)}, other=1)
    _write_raw_preferences(profile_dir, prefs)


def _collect_claude(env, *extra: str) -> int:
    return main([
        "collect", "--source", "claude", "--config", env.config,
        "--input-dir", str(env.input_dir), *extra,
    ])


def _placed(env, rel: str, kind: str, name: str | None = None) -> Path:
    """配置先のパス。name を省くと当月モード（取得日 2026-10-07）で配置される名前。"""
    uuid = {"example": CLAUDE_UUID1, "example2/main": CLAUDE_UUID2,
            "example2/second": CLAUDE_UUID3, "org-a": CLAUDE_UUID4}[rel]
    return env.input_dir.joinpath(*rel.split("/"), CLAUDE_KIND_DIRS[kind],
                                  name or _claude_placed_name(kind, uuid))


@pytest.mark.parametrize("month,code,fragment", [
    (None, 0, "当月（2026-11）はまだ取得できません"),
    ("2026-11", 1, "当月（2026-11）はまだ取得できません"),
    ("2026-10", 1, "前月（2026-10）はまだ取得できません"),
])
@pytest.mark.parametrize("dry_run", [False, True])
def test_collect_claude_before_ready_time(
    claude_env, monkeypatch, capsys, month, code, fragment, dry_run
):
    """時期の前は計画や取得を始めず、明示した月を取れないときだけエラーにする。"""
    env = claude_env
    monkeypatch.setattr(claude_export, "local_today", lambda: dt.date(2026, 11, 1))
    monkeypatch.setattr(claude_export, "utc_now",
                        lambda: dt.datetime(2026, 10, 31, 17, tzinfo=dt.UTC))

    def unexpected_chrome_search(*args, **kwargs):
        pytest.fail("時期の前には Chrome の検索も行わない")

    monkeypatch.setattr(claude_export, "find_chrome", unexpected_chrome_search)
    extra = (["--month", month] if month is not None else []) + (["--dry-run"] if dry_run else [])
    assert _collect_claude(env, *extra) == code
    captured = capsys.readouterr()
    shown = captured.out if month is None else captured.err
    assert fragment in shown
    assert ("2026-11-01 09:00" if month == "2026-10" else "2026-11-02 09:00") in shown
    assert (captured.err if month is None else captured.out) == ""
    assert not any(line.startswith(("Chrome:", "staging:", "profile "))
                   for line in shown.splitlines())
    assert env.ext.commands == []
    assert not env.staging.exists()
    assert list(env.input_dir.rglob("*.csv")) == []


@pytest.mark.parametrize("offset,start,end,month,fragment", [
    (-8, "2026-10-31T15:59", "2026-10-31T16:01", None, "UTC ではすでに 2026-11"),
    (-8, "2026-10-31T15:59", "2026-10-31T16:01", "2026-09", "手動でダウンロード"),
    (9, "2026-10-31T23:59", "2026-11-01T00:01", None, "計画した対象（当月 2026-10）"),
    (9, "2026-10-31T23:59", "2026-11-01T00:01", "2026-09", "計画した対象（前月 2026-09）"),
    (0, "2026-10-31T23:59", "2026-11-01T00:01", "2026-09", "再実行してください"),
])
def test_collect_claude_rechecks_before_each_profile(
    claude_env, monkeypatch, capsys, offset, start, end, month, fragment
):
    """最初の取得中に月の境界を越えても、次のプロファイルは副作用の前に止める。"""
    env = claude_env
    tz = dt.timezone(dt.timedelta(hours=offset))
    moments = [dt.datetime.fromisoformat(value).replace(tzinfo=tz) for value in (start, end)]
    moment = moments[0]
    monkeypatch.setattr(claude_export, "local_today", lambda: moment.date())
    monkeypatch.setattr(claude_export, "local_now", lambda: moment)
    monkeypatch.setattr(claude_export, "utc_now", lambda: moment.astimezone(dt.UTC))
    monkeypatch.setattr(claude_export, "local_timezone", lambda: tz)
    _write_preferences(env.profiles / "group", env.staging)

    def launch_then_advance(command, **kwargs):
        nonlocal moment
        env.ext.launch(command, **kwargs)
        moment = moments[1]

    monkeypatch.setattr(claude_export, "launch_chrome", launch_then_advance)
    # 最初の取得は期間の検証も通し、次のプロファイルだけが失敗することを確認する
    if month is not None:
        for rel, uuid in [("example", CLAUDE_UUID1), ("example2/main", CLAUDE_UUID2),
                          ("example2/second", CLAUDE_UUID3), ("org-a", CLAUDE_UUID4)]:
            env.ext.names[(rel, "spend")] = (
                f"spend-report-{uuid}-2026-09-01-to-2026-09-30.csv")
            env.ext.names[(rel, "code")] = "claude_code_team_2026_09_01_to_2026_09_30.csv"
    extra = [] if month is None else ["--month", month]
    assert _collect_claude(env, "--org", "example", "--org", "org-a", *extra) == 1
    captured = capsys.readouterr()
    assert fragment in captured.err
    assert all(line.startswith("  ") for line in captured.err.splitlines())
    assert "profile group:" in captured.out
    assert len(env.ext.commands) == 1
    assert [spec["run_id"].split("-")[0] for spec in env.ext.specs] == ["corp"]
    assert "  配置 3 件・失敗 0 件" in captured.out
    assert not (env.staging / "group.lock").exists()
    assert len(list(env.staging.glob("*/run.json"))) == 1
    assert not (env.input_dir / "org-a" / "spend").exists()
    assert env.terminated == [[CLAUDE_PID]]


def test_collect_claude_places_every_file_and_closes_chrome(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--org", "example") == 0

    # 起動: 専用プロファイルの Chrome にトリガー URL を渡す
    [command] = env.ext.commands
    [spec] = env.ext.specs
    run_id = spec["run_id"]
    assert command[:2] == [str(env.chrome), f"--user-data-dir={env.profiles / 'corp'}"]
    assert command[-1].startswith(claude_export.TRIGGER_PREFIX)
    assert re.fullmatch(r"corp-current-\d{8}-\d{6}", run_id)
    assert spec == {"run_id": run_id, "mode": "current", "orgs": [
        {"uuid": CLAUDE_UUID1, "dir": "example", "kinds": ["members", "spend", "code"]}]}

    # run.json: --import が計画を組み直すための記録
    record = json.loads((env.staging / run_id / "run.json").read_text(encoding="utf-8"))
    assert {key: record[key] for key in ("run_id", "profile", "mode", "month", "spec")} == {
        "run_id": run_id, "profile": "corp", "mode": "current", "month": "2026-10",
        "spec": spec}
    assert dt.datetime.fromisoformat(record["created_at"]).tzinfo is not None

    # 配置: 入力の種別ディレクトリへ（当月モードの Claude Code analytics だけ終了日を取得日に）
    for kind in ("members", "spend", "code"):
        assert _placed(env, "example", kind).read_text(encoding="utf-8").startswith(
            CLAUDE_HEADERS[kind])
    # 終了: そのプロファイルを起動した実行ファイルの Chrome だけを終了させる
    assert env.listed == [env.profiles / "corp"]
    assert env.terminated == [[CLAUDE_PID]]
    assert env.process_args == [
        ("list", {"chrome": env.chrome}),
        ("terminate", {"profile_dir": env.profiles / "corp", "chrome": env.chrome}),
    ]
    # プロファイルのロックは終わったら外れる（もう一度取れる）
    with claude_export.profile_lock(env.staging, "corp"):
        pass

    out = capsys.readouterr().out
    assert "profile corp: 当月モード（2026-10）" in out
    assert f"  配置: {_placed(env, 'example', 'spend')}" in out.splitlines()
    assert "  配置 3 件・失敗 0 件" in out
    assert "Chrome を終了しました" in out


def test_collect_claude_does_not_place_a_file_of_another_org(claude_env, capsys):
    """拡張機能の確認をすり抜けた別組織のファイル（名前の UUID が違う）は配置しない。"""
    env = claude_env
    env.ext.names = {("example", "spend"): _claude_filename("spend", CLAUDE_UUID4)}
    assert _collect_claude(env, "--org", "example") == 1
    lines = capsys.readouterr().out.splitlines()
    [spend_line] = [line for line in lines if line.startswith("  失敗: example spend ")]
    assert "支出レポートのファイル名の組織 UUID が設定の org_id と違います" in spend_line
    assert not (env.input_dir / "example" / "spend").exists()
    assert _placed(env, "example", "members").is_file()


@pytest.mark.parametrize("command", [
    ["--org", "example"],
    ["--list-orgs", "corp"],
    ["--check-login", "corp"],
    ["--finish-setup", "corp"],
])
def test_collect_claude_refuses_a_profile_in_use(claude_env, capsys, command):
    """同じプロファイルを別の実行が使っていれば、Chrome に触れずに止める。"""
    env = claude_env
    with claude_export.profile_lock(env.staging, "corp"):
        assert _collect_claude(env, *command) == 1
    err = capsys.readouterr().err
    assert ("プロファイル corp は別の実行が使用中です（同じプロファイルの取得・組織一覧・"
            "ログインの確認・--finish-setup・--import のいずれか）。その実行が終わってから再実行して"
            "ください") in err
    assert env.ext.commands == [] and env.listed == [] and env.terminated == []


def test_collect_claude_runs_with_an_old_lock_file_left(claude_env):
    """中身の残った古い形式のロックファイルがあっても取得できる（ファイルは残る）。"""
    env = claude_env
    lock = claude_export.lock_path(env.staging, "corp")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"pid": 12345, "run_id": "corp-current-old"}), encoding="utf-8")
    assert _collect_claude(env, "--org", "example") == 0
    assert lock.exists()


def test_collect_claude_releases_the_lock_after_a_timeout(claude_env):
    """時間切れで終わった後も、プロファイルのロックを取り直せる。"""
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    with claude_export.profile_lock(env.staging, "corp"):
        pass


def test_collect_claude_reports_each_failure_and_places_the_rest(claude_env, capsys):
    env = claude_env
    env.ext.outcomes = {
        ("example", "spend"): {"ok": False, "reason": "spend report unavailable"},
        # 支出レポートのヘッダの CSV を Claude Code analytics として受け取った
        ("example", "code"): {"header": CLAUDE_HEADERS["spend"]},
    }
    # example2/second の組織ディレクトリは無い（配置先を作らない）
    assert _collect_claude(env, "--profile", "corp") == 1

    run_id = env.ext.specs[0]["run_id"]
    run_dir = env.staging / run_id
    staged_code = run_dir / "example" / "code-analytics" / _claude_filename("code", CLAUDE_UUID1)
    staged_second = (run_dir / "example2" / "second" / "members"
                     / _claude_filename("members", CLAUDE_UUID3))
    lines = capsys.readouterr().out.splitlines()
    assert f"  失敗: example spend spend report unavailable（{run_dir}）" in lines
    [code_line] = [line for line in lines if line.startswith("  失敗: example code ")]
    assert "Claude Code analyticsのヘッダに loc_with_cc に当たる列がありません" in code_line
    assert code_line.endswith(f"（{staged_code}）")
    [second_line] = [line for line in lines
                     if line.startswith("  失敗: example2/second members ")]
    assert "配置先のディレクトリがありません" in second_line
    assert "  配置 4 件・失敗 5 件" in lines

    # 通ったものは配置し、落ちたものは配置せず staging に残す
    assert _placed(env, "example", "members").is_file()
    assert _placed(env, "example2/main", "code").is_file()
    assert not _placed(env, "example", "spend").exists()
    assert not _placed(env, "example", "code").exists()
    assert staged_code.is_file() and staged_second.is_file()
    assert not (env.input_dir / "example2" / "second").exists()
    # 失敗があっても取得は終わっているので Chrome は終了させる
    assert env.terminated == [[CLAUDE_PID]]


def test_collect_claude_runs_each_profile_in_turn(claude_env, capsys):
    """プロファイルごとに順に起動し、設定の済んでいないプロファイルはその実行だけ失敗にする。"""
    env = claude_env
    assert _collect_claude(env) == 1
    # corp だけが起動し、group は Preferences が無いので起動しない
    assert [spec["run_id"].split("-")[0] for spec in env.ext.specs] == ["corp"]
    captured = capsys.readouterr()
    assert "profile group: 当月モード（2026-10）" in captured.out
    assert ("プロファイル group の設定が済んでいません。先に collect --source claude "
            "--setup group を実行し、ブラウザの操作の後に --finish-setup group を"
            "実行してください") in captured.err


def test_collect_claude_places_partial_run_and_continues_with_another_profile(claude_env, capsys):
    """取得失敗の理由を出し、取得済みのCSVを配置して別プロファイルも実行する。"""
    env = claude_env
    _write_preferences(env.profiles / "group", env.staging)
    unexpected_source = "unexpected download source"
    env.ext.outcomes = {
        ("example", "code"): {"ok": False, "reason": "download did not start"},
        **{(rel, kind): {"ok": False, "reason": unexpected_source}
           for rel in ("example2/main", "example2/second") for kind in CLAUDE_KIND_DIRS},
    }
    assert _collect_claude(env) == 1
    assert [spec["run_id"].split("-")[0] for spec in env.ext.specs] == ["corp", "group"]
    out = capsys.readouterr().out
    assert "失敗: example code download did not start" in out
    for rel in ("example2/main", "example2/second"):
        for kind in CLAUDE_KIND_DIRS:
            assert f"失敗: {rel} {kind} {unexpected_source}" in out
            assert not _placed(env, rel, kind).exists()
    assert "配置 2 件・失敗 7 件" in out
    assert "配置 1 件・失敗 0 件" in out
    assert not _placed(env, "example", "code").exists()
    assert _placed(env, "example", "members").is_file()
    assert _placed(env, "example", "spend").is_file()
    assert _placed(env, "org-a", "spend").is_file()


def test_collect_claude_shows_progress_while_waiting(claude_env, capsys):
    env = claude_env
    env.ext.manifest = "later"
    env.ext.outcomes = {("example", "spend"): {"ok": False, "reason": "spend report unavailable"}}
    assert _collect_claude(env, "--org", "example") == 1

    lines = capsys.readouterr().out.splitlines()
    progress = ["  example members: ok", "  example spend: 失敗 spend report unavailable",
                "  example code: ok"]
    assert [line for line in lines if line in progress] == progress
    # 途中経過は配置の前に出る
    assert lines.index(progress[-1]) < next(
        index for index, line in enumerate(lines) if line.startswith("  配置: "))


def test_collect_claude_shows_progress_when_the_manifest_is_already_there(claude_env, capsys):
    """最初の確認で manifest が読めても、途中経過を全件、配置の前に出す。

    偽の拡張機能は既定で起動時に progress と manifest を両方書く。拡張機能が最後の途中経過と
    manifest を続けて書き、その間に確認が挟まらなかったときと同じ状況になる。
    """
    env = claude_env
    assert _collect_claude(env, "--org", "example") == 0

    lines = capsys.readouterr().out.splitlines()
    progress = ["  example members: ok", "  example spend: ok", "  example code: ok"]
    assert [line for line in lines if line in progress] == progress
    assert lines.index(progress[-1]) < next(
        index for index, line in enumerate(lines) if line.startswith("  配置: "))


def test_collect_claude_rejects_a_manifest_of_another_run(claude_env, capsys):
    env = claude_env
    env.ext.manifest_run_id = "corp-current-20000101-000000"
    assert _collect_claude(env, "--org", "example") == 1
    err = capsys.readouterr().err
    assert "manifest の run_id（corp-current-20000101-000000）がこの実行" in err
    assert not (env.input_dir / "example" / "members").exists()


def test_collect_claude_times_out_and_leaves_chrome_open(claude_env, capsys):
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "2") == 1

    run_id = env.ext.specs[0]["run_id"]
    captured = capsys.readouterr()
    assert "待機中（1 分経過）: ブラウザに「要操作」の表示が出ていないか確認してください" \
        in captured.out
    assert "2 分待っても取得が終わりませんでした" in captured.err
    assert f"collect --source claude --import {run_id} で配置できます" in captured.err
    # 人の操作で取得が続くかもしれないので、Chrome は終了させない
    assert env.listed == [] and env.terminated == []
    assert env.clock.now >= 120
    assert not (env.input_dir / "example" / "members").exists()


def test_collect_claude_does_not_prompt_while_the_export_progresses(claude_env, capsys):
    """進捗（結果の増加）が続いている間は、ブラウザの表示を確かめる案内を出さない。

    結果は 120 秒まで 20 秒ごとに 1 件増え、そこで止まる。案内は最後の進捗から 60 秒が
    過ぎた 180 秒に初めて出る。
    """
    env = claude_env
    env.ext.manifest = None

    def grow():
        if env.clock.now > 120 or env.clock.now % 20:
            return
        path = env.staging / env.ext.specs[0]["run_id"] / "progress.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["results"].append(body["results"][0])
        path.write_text(json.dumps(body), encoding="utf-8")

    env.clock.on_sleep.append(grow)
    assert _collect_claude(env, "--org", "example", "--timeout", "4") == 1
    notices = [line for line in capsys.readouterr().out.splitlines()
               if line.startswith("  待機中（")]
    assert notices == [
        "  待機中（3 分経過）: ブラウザに「要操作」の表示が出ていないか確認してください"]


def test_collect_claude_waits_for_the_configured_minutes(claude_env):
    """--timeout を省くと claude_export.timeout_minutes（既定 15 分）まで待つ。"""
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example") == 1
    assert 15 * 60 <= env.clock.now < 15 * 60 + 5


def test_collect_claude_keep_browser_leaves_chrome_running(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--org", "example", "--keep-browser") == 0
    assert env.listed == [] and env.terminated == []
    assert "Chrome を終了しました" not in capsys.readouterr().out


def test_collect_claude_warns_when_chrome_has_already_gone(claude_env, capsys):
    """終了させる Chrome が見つからなくても、配置が済んでいれば成功のまま。"""
    env = claude_env
    env.pids = []
    assert _collect_claude(env, "--org", "example") == 0
    assert env.terminated == []
    assert "このプロファイルの Chrome のプロセスが見つかりませんでした" in capsys.readouterr().err


@pytest.mark.parametrize("prefs", [
    None,                                                     # --setup をしていない
    {"download": {"default_directory": "/somewhere/else"}},   # 別のダウンロード先
    "{broken",
])
def test_collect_claude_requires_the_setup(claude_env, capsys, prefs):
    env = claude_env
    path = env.profiles / "corp" / "Default" / "Preferences"
    if prefs is None:
        path.unlink()
    else:
        path.write_text(prefs if isinstance(prefs, str) else json.dumps(prefs), encoding="utf-8")

    assert _collect_claude(env, "--org", "example") == 1
    assert env.ext.commands == []
    err = capsys.readouterr().err
    assert ("先に collect --source claude --setup corp を実行し、ブラウザの操作の後に "
            "--finish-setup corp を実行してください") in err
    # ダウンロード先が済んでいなければ、拡張機能の案内は出さない
    assert "拡張機能" not in err


@pytest.mark.parametrize("secure,fragment", [
    (None, "拡張機能の読み込みを確認できませんでした"),
    (_loaded_extension("/somewhere/else/browser_extension"),
     "拡張機能が別の場所から読み込まれています"),
    (_loaded_extension(claude_export.extension_dir().resolve(), disable_reasons=[16777216]),
     "拡張機能が無効になっています"),
])
def test_collect_claude_requires_the_extension(claude_env, capsys, secure, fragment):
    """ダウンロード先が設定済みでも拡張機能が使えなければ起動せずに設定を案内する。"""
    env = claude_env
    profile_dir = env.profiles / "corp"
    _write_raw_preferences(profile_dir, {"download": {"default_directory": str(env.staging)}})
    if secure is not None:
        _write_raw_preferences(profile_dir, secure, "Secure Preferences")

    assert _collect_claude(env, "--org", "example") == 1
    assert env.ext.commands == []
    err = capsys.readouterr().err
    assert err.startswith(f"  プロファイル corp: {fragment}")
    assert "--setup corp" in err
    assert "--finish-setup corp" in err


@pytest.mark.parametrize("option", ["--check-login", "--login", "--list-orgs"])
def test_collect_claude_actions_require_the_extension(claude_env, capsys, option):
    """ログインの確認・更新と組織一覧も、拡張機能が無ければ Chrome を起動しない。"""
    env = claude_env
    _write_raw_preferences(env.profiles / "corp",
                           {"download": {"default_directory": str(env.staging)}})

    assert _collect_claude(env, option, "corp") == 1
    assert env.ext.commands == []
    assert "拡張機能の読み込みを確認できませんでした" in capsys.readouterr().err


def test_collect_claude_requires_chrome(claude_env, capsys):
    env = claude_env
    env.chrome.unlink()
    assert _collect_claude(env, "--org", "example") == 1
    assert env.ext.commands == []
    assert f"Chrome が見つかりません: {env.chrome}" in capsys.readouterr().err


def test_collect_claude_import_places_a_run_that_timed_out(claude_env, capsys):
    """時間切れの後に拡張機能が書き終えた manifest を、Chrome に触れずに配置する。"""
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_id = env.ext.specs[0]["run_id"]
    run_dir = env.staging / run_id
    body = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    (run_dir / "manifest.json").write_text(json.dumps(body), encoding="utf-8")
    capsys.readouterr()

    assert _collect_claude(env, "--import", run_id) == 0
    assert len(env.ext.commands) == 1          # 起動しない
    assert env.listed == [] and env.terminated == []
    for kind in ("members", "spend", "code"):
        assert _placed(env, "example", kind).is_file()
    out = capsys.readouterr().out
    assert f"profile corp: 当月モード（2026-10）run_id {run_id}" in out
    assert "  配置 3 件・失敗 0 件" in out


def test_collect_claude_import_verifies_against_the_month_of_the_run(claude_env, capsys):
    """取り込む日の当月ではなく、run.json に記録したその実行の対象月で検証する。"""
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_id = env.ext.specs[0]["run_id"]
    run_dir = env.staging / run_id
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    (run_dir / "run.json").write_text(json.dumps({**record, "month": "2026-09"}),
                                      encoding="utf-8")
    body = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    (run_dir / "manifest.json").write_text(json.dumps(body), encoding="utf-8")
    capsys.readouterr()

    assert _collect_claude(env, "--import", run_id) == 1
    out = capsys.readouterr().out
    assert "支出レポートの期間 2026-10-01〜2026-10-06 が対象月 2026-09 の1日から" in out


def test_collect_claude_import_without_a_run_record(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--import", "corp-current-20261007-110009") == 1
    err = capsys.readouterr().err
    assert str(env.staging / "corp-current-20261007-110009" / "run.json") in err
    assert "がありません" in err


def test_collect_claude_import_without_a_manifest(claude_env, capsys):
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_id = env.ext.specs[0]["run_id"]
    capsys.readouterr()
    assert _collect_claude(env, "--import", run_id) == 1
    assert "manifest.json がまだありません" in capsys.readouterr().err


@pytest.mark.parametrize("run_id", ["../corp-current-20261007-110009", "a/b", ".."])
def test_collect_claude_import_rejects_a_path(claude_env, capsys, run_id):
    assert _collect_claude(claude_env, "--import", run_id) == 1
    assert "staging の実行ディレクトリ名ではありません" in capsys.readouterr().err


def test_collect_claude_import_rejects_org_names_that_differ_only_in_case(
    claude_env, tmp_path, capsys
):
    """--import も取得の計画と同じく、大文字小文字だけが違う組織名を止める。"""
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_id = env.ext.specs[0]["run_id"]
    capsys.readouterr()
    config = _claude_config(tmp_path, chrome=env.chrome, organizations=(
        "organizations:\n"
        "  example:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID1}\n"
        "  Example:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID2}\n"
    ))
    rc = main(["collect", "--source", "claude", "--config", config,
               "--input-dir", str(env.input_dir), "--import", run_id])
    assert rc == 1
    assert "claude_export を設定した組織名が衝突しています" in capsys.readouterr().err
    assert not (env.input_dir / "example" / "members").exists()


def test_collect_claude_import_rejects_a_target_no_longer_configured(claude_env, capsys):
    env = claude_env
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_id = env.ext.specs[0]["run_id"]
    run_dir = env.staging / run_id
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    record["spec"]["orgs"][0]["dir"] = "org-x"
    (run_dir / "run.json").write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()

    assert _collect_claude(env, "--import", run_id) == 1
    assert "run.json の対象 org-x は claude_export の設定にありません" in capsys.readouterr().err


# --- 当月モードの Claude Code analytics の配置名（終了日を取得日にする） ---


def test_collect_claude_names_the_current_code_analytics_after_the_fetch_date(claude_env, capsys):
    """当月モードの Claude Code analytics は、終了日を取得日（UTC の日付）にした名前で置く。

    メンバー一覧と支出レポートは元の名前のまま。staging のファイルは元の名前で残る。
    """
    env = claude_env
    assert _collect_claude(env, "--org", "example") == 0

    original = _claude_filename("code", CLAUDE_UUID1)
    placed = f"claude-code-{CLAUDE_UUID1}-2026-10-01-to-2026-10-07.csv"
    code_dir = env.input_dir / "example" / "code-analytics"
    assert sorted(path.name for path in code_dir.iterdir()) == [placed]
    assert (code_dir / placed).read_text(encoding="utf-8").startswith(CLAUDE_HEADERS["code"])
    for kind in ("members", "spend"):
        kind_dir = env.input_dir / "example" / CLAUDE_KIND_DIRS[kind]
        assert sorted(path.name for path in kind_dir.iterdir()) == [
            _claude_filename(kind, CLAUDE_UUID1)]
    staged = env.staging / env.ext.specs[0]["run_id"] / "example" / "code-analytics"
    assert sorted(path.name for path in staged.iterdir()) == [original]

    lines = capsys.readouterr().out.splitlines()
    assert f"  配置: {code_dir / placed}（終了日を取得日 2026-10-07 に変更）" in lines
    for kind in ("members", "spend"):
        assert f"  配置: {_placed(env, 'example', kind)}" in lines


def test_collect_claude_uses_the_utc_date_as_the_fetch_date(claude_env, monkeypatch, capsys):
    """取得日は実行機のローカルの日付ではなく UTC の日付（日本時間 10-08 00:30 は 10-07）。"""
    env = claude_env
    monkeypatch.setattr("seat_analyzer.claude_export.local_now",
                        lambda: dt.datetime(2026, 10, 8, 0, 30, tzinfo=CLAUDE_TZ))
    assert _collect_claude(env, "--org", "example") == 0
    code_dir = env.input_dir / "example" / "code-analytics"
    assert sorted(path.name for path in code_dir.iterdir()) == [
        f"claude-code-{CLAUDE_UUID1}-2026-10-01-to-2026-10-07.csv"]
    assert "（終了日を取得日 2026-10-07 に変更）" in capsys.readouterr().out


def test_collect_claude_keeps_the_names_in_the_previous_month_mode(
    claude_env, monkeypatch, capsys
):
    """前月モードは Claude Code analytics も元の名前のまま置く。

    取得日を前月の期間の中に置いても（時計を差し替えてそうする）名前を変えないことで、
    期間の外だから変わらないのではなく、モードで決めていることを見る。
    """
    env = claude_env
    monkeypatch.setattr("seat_analyzer.claude_export.local_now",
                        lambda: dt.datetime(2026, 9, 20, 12, 0, tzinfo=CLAUDE_TZ))
    names = {
        "members": f"members-{CLAUDE_UUID1}-2026-09-20.csv",
        "spend": f"spend-report-{CLAUDE_UUID1}-2026-09-01-to-2026-09-30.csv",
        "code": f"claude-code-{CLAUDE_UUID1}-2026-09-01-to-2026-09-30.csv",
    }
    env.ext.names = {("example", kind): name for kind, name in names.items()}
    assert _collect_claude(env, "--org", "example", "--month", "2026-09") == 0

    for kind, name in names.items():
        kind_dir = env.input_dir / "example" / CLAUDE_KIND_DIRS[kind]
        assert sorted(path.name for path in kind_dir.iterdir()) == [name]
    out = capsys.readouterr().out
    assert "profile corp: 前月モード（2026-09）" in out
    assert "終了日を取得日" not in out


def _claude_timed_out_run(env) -> Path:
    """時間切れで終わった当月モードの実行を作り、拡張機能が後から manifest を書き終えた状態にする。

    実行ディレクトリを返す（--import で配置をやり直す前の状態）。
    """
    env.ext.manifest = None
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_dir = env.staging / env.ext.specs[0]["run_id"]
    body = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    (run_dir / "manifest.json").write_text(json.dumps(body), encoding="utf-8")
    return run_dir


@pytest.mark.parametrize("has_manifest", [True, False])
def test_collect_claude_import_refuses_a_profile_in_use(
    claude_env, monkeypatch, capsys, has_manifest
):
    env = claude_env
    run_dir = _claude_timed_out_run(env)
    if not has_manifest:
        (run_dir / "manifest.json").unlink()
    capsys.readouterr()

    def unexpected(*args, **kwargs):
        raise AssertionError("ロックを取る前に manifest の読み取りや配置を行ってはいけない")

    monkeypatch.setattr(claude_export, "read_manifest", unexpected)
    monkeypatch.setattr("seat_analyzer.cli._claude_place", unexpected)
    with claude_export.profile_lock(env.staging, "corp"):
        assert _collect_claude(env, "--import", run_dir.name) == 1
    assert "プロファイル corp は別の実行が使用中です" in capsys.readouterr().err
    for kind in ("members", "spend", "code"):
        assert not (env.input_dir / "example" / CLAUDE_KIND_DIRS[kind]).exists()


def test_collect_claude_import_is_independent_of_another_profile_lock(claude_env):
    env = claude_env
    run_dir = _claude_timed_out_run(env)
    with claude_export.profile_lock(env.staging, "other"):
        assert _collect_claude(env, "--import", run_dir.name) == 0
    for kind in ("members", "spend", "code"):
        assert _placed(env, "example", kind).read_text(encoding="utf-8").startswith(
            CLAUDE_HEADERS[kind])


def test_collect_claude_import_holds_the_lock_while_reading_and_placing(claude_env, monkeypatch):
    env = claude_env
    run_dir = _claude_timed_out_run(env)
    calls = []

    def guarded(name, operation):
        def call(*args, **kwargs):
            with pytest.raises(claude_export.ProfileBusyError), \
                    claude_export.profile_lock(env.staging, "corp"):
                raise AssertionError("再取り込みの途中でプロファイルのロックが外れてはいけない")
            calls.append(name)
            return operation(*args, **kwargs)
        return call

    for name in ("read_manifest", "place_export"):
        monkeypatch.setattr(claude_export, name, guarded(name, getattr(claude_export, name)))
    assert _collect_claude(env, "--import", run_dir.name) == 0
    assert calls == ["read_manifest", "place_export", "place_export", "place_export"]


@pytest.mark.parametrize("created_at,fetched_on", [
    (None, "2026-10-07"),                           # 取得のときに書いたまま
    ("2026-10-09T08:30:00+09:00", "2026-10-08"),    # UTC の日付（日本時間では 10-09）
])
def test_collect_claude_import_names_the_code_analytics_after_the_run(
    claude_env, monkeypatch, capsys, created_at, fetched_on
):
    """--import の取得日は run.json の created_at の UTC の日付（取り込む日ではない）。"""
    env = claude_env
    run_dir = _claude_timed_out_run(env)
    record_path = run_dir / "run.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["created_at"] == "2026-10-07T12:00:00+09:00"
    if created_at is not None:
        record_path.write_text(json.dumps({**record, "created_at": created_at}),
                               encoding="utf-8")
    # 取り込む日は取得の日と違う
    monkeypatch.setattr("seat_analyzer.claude_export.local_now",
                        lambda: dt.datetime(2026, 10, 10, 12, 0, tzinfo=CLAUDE_TZ))
    capsys.readouterr()

    assert _collect_claude(env, "--import", run_dir.name) == 0
    placed = _placed(env, "example", "code", _claude_placed_name("code", CLAUDE_UUID1, fetched_on))
    assert sorted(path.name for path in placed.parent.iterdir()) == [placed.name]
    assert (run_dir / "example" / "code-analytics" / _claude_filename("code", CLAUDE_UUID1)).is_file()
    assert f"  配置: {placed}（終了日を取得日 {fetched_on} に変更）" \
        in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("created_at,fragment", [
    (None, "run.json に created_at がありません"),
    ("yesterday", "run.json の created_at が ISO 8601 の日時ではありません"),
    ("2026-10-07T12:00:00", "run.json の created_at にタイムゾーンがありません"),
])
def test_collect_claude_import_rejects_a_broken_created_at(
    claude_env, capsys, created_at, fragment
):
    """run.json の created_at が壊れていれば、何も配置せずに止める。"""
    env = claude_env
    run_dir = _claude_timed_out_run(env)
    record_path = run_dir / "run.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if created_at is None:
        del record["created_at"]
    else:
        record["created_at"] = created_at
    record_path.write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()

    assert _collect_claude(env, "--import", run_dir.name) == 1
    assert fragment in capsys.readouterr().err
    for kind in ("members", "spend", "code"):
        assert not (env.input_dir / "example" / CLAUDE_KIND_DIRS[kind]).exists()


def test_collect_claude_setup_launches_chrome_and_returns(claude_env, capsys):
    """--setup はプロファイルと staging を作り、Chrome を起動して手順を表示したら待たずに終わる。"""
    env = claude_env
    profile_dir = env.profiles / "new"
    assert _collect_claude(env, "--setup", "new") == 0

    assert env.ext.commands == [[
        str(env.chrome), f"--user-data-dir={profile_dir}", "--no-first-run",
        "--no-default-browser-check", "https://claude.ai/login"]]
    assert profile_dir.is_dir() and env.staging.is_dir()
    # Chrome の終了を待たず、設定も書かない（--finish-setup が書く）
    assert env.listed == [] and env.terminated == []
    assert not (profile_dir / "Default" / "Preferences").exists()

    lines = capsys.readouterr().out.splitlines()
    assert f"     {claude_export.extension_dir().resolve()}" in lines
    assert any("chrome://extensions" in line for line in lines)
    assert any("collect --source claude --finish-setup new を実行する" in line for line in lines)


@pytest.mark.parametrize("name", ["..", "a/b", "corp main"])
def test_collect_claude_setup_rejects_a_bad_profile_name(claude_env, capsys, name):
    assert _collect_claude(claude_env, "--setup", name) == 1
    assert f"プロファイル名 '{name}' は使えません" in capsys.readouterr().err
    assert claude_env.ext.commands == []


def _prepared_profile(env, name: str = "new") -> Path:
    """--setup の後、人がログインと拡張機能の読み込みを済ませたプロファイル。"""
    profile_dir = env.profiles / name
    _write_raw_preferences(profile_dir, {"keep": True})
    _write_raw_preferences(profile_dir, _loaded_extension(claude_export.extension_dir().resolve()),
                           "Secure Preferences")
    return profile_dir


def test_collect_claude_finish_setup_stops_chrome_and_writes_preferences(claude_env, capsys):
    env = claude_env
    profile_dir = _prepared_profile(env)
    # Chrome が動いていて、終了を求めると次の見回りで消える
    listing = iter([[CLAUDE_PID], [CLAUDE_PID]])
    env.pids = lambda: next(listing, [])

    assert _collect_claude(env, "--finish-setup", "new") == 0

    assert env.terminated == [[CLAUDE_PID]]
    assert env.ext.commands == []             # Chrome は起動しない
    prefs = json.loads((profile_dir / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert prefs["keep"] is True
    assert prefs["download"]["default_directory"] == str(env.staging)
    assert prefs["download"]["prompt_for_download"] is False
    assert prefs["profile"]["content_settings"]["exceptions"]["automatic_downloads"][
        "https://claude.ai:443,*"]["setting"] == 1
    assert claude_export.receipt_downloads_allowed(prefs)
    out = capsys.readouterr().out
    assert "Chrome を終了しました" in out
    assert "プロファイル new の設定を書きました" in out
    assert "collect --source claude --dry-run で計画を確認できます" in out

    # 再実行しても同じ設定のまま（変更なし）
    before = (profile_dir / "Default" / "Preferences").read_bytes()
    assert _collect_claude(env, "--finish-setup", "new") == 0
    assert (profile_dir / "Default" / "Preferences").read_bytes() == before
    assert "プロファイル new の設定は済んでいます（変更なし）" in capsys.readouterr().out


def test_collect_claude_finish_setup_when_chrome_is_not_running(claude_env, capsys):
    env = claude_env
    profile_dir = _prepared_profile(env)
    env.pids = []
    assert _collect_claude(env, "--finish-setup", "new") == 0
    assert env.terminated == []
    prefs = json.loads((profile_dir / "Default" / "Preferences").read_text(encoding="utf-8"))
    assert prefs["download"]["default_directory"] == str(env.staging)
    assert "Chrome を終了しました" not in capsys.readouterr().out


@pytest.mark.parametrize("fail_on_recheck", [False, True])
def test_collect_claude_finish_setup_does_not_write_after_a_failed_listing(
    claude_env, monkeypatch, capsys, fail_on_recheck
):
    env = claude_env
    profile_dir = _prepared_profile(env)
    preferences = profile_dir / "Default" / "Preferences"
    before = preferences.read_bytes()
    listed = False

    def listing(*args, **kwargs):
        nonlocal listed
        if fail_on_recheck and not listed:
            listed = True
            stdout = f"{CLAUDE_PID} {env.chrome} --user-data-dir={profile_dir} --no-first-run\n"
            return SimpleNamespace(returncode=0, stdout=stdout.encode("utf-8"))
        return SimpleNamespace(returncode=7, stdout=b"", stderr=b"private process details")

    def unexpected(*args, **kwargs):
        raise AssertionError("プロセスの列挙に失敗したら Preferences を書いてはいけない")

    monkeypatch.setattr(
        claude_export, "list_chrome_pids",
        lambda *args, **kwargs: list_chrome_pids(*args, **kwargs, platform="linux"),
    )
    monkeypatch.setattr(claude_export.subprocess, "run", listing)
    monkeypatch.setattr(claude_export, "write_preferences", unexpected)
    assert _collect_claude(env, "--finish-setup", "new") == 1
    assert preferences.read_bytes() == before
    err = capsys.readouterr().err
    assert "7" in err
    assert "private process details" not in err


def test_collect_claude_finish_setup_reads_the_extension_from_preferences(claude_env):
    """拡張機能の設定は Secure Preferences と Preferences のどちらにあってもよい。"""
    env = claude_env
    profile_dir = env.profiles / "new"
    _write_raw_preferences(
        profile_dir, _loaded_extension(claude_export.extension_dir().resolve()))
    env.pids = []
    assert _collect_claude(env, "--finish-setup", "new") == 0


@pytest.mark.parametrize("secure,fragment", [
    (None, "拡張機能の読み込みを確認できませんでした"),
    ("{broken", "拡張機能の読み込みを確認できませんでした"),
    (_loaded_extension("/somewhere/else/browser_extension"),
     "拡張機能が別の場所から読み込まれています"),
    (_loaded_extension(claude_export.extension_dir().resolve(), disable_reasons=[16777216]),
     "拡張機能が無効になっています"),
])
def test_collect_claude_finish_setup_requires_the_extension(claude_env, capsys, secure, fragment):
    """拡張機能が使えなければ再設定を案内し、Preferences は書かない。"""
    env = claude_env
    profile_dir = env.profiles / "new"
    _write_raw_preferences(profile_dir, {"keep": True})
    if isinstance(secure, dict):
        _write_raw_preferences(profile_dir, secure, "Secure Preferences")
    elif secure is not None:
        (profile_dir / "Default" / "Secure Preferences").write_text(secure, encoding="utf-8")
    env.pids = []

    assert _collect_claude(env, "--finish-setup", "new") == 1
    err = capsys.readouterr().err
    assert err.startswith(f"エラー: {fragment}")
    assert str(claude_export.extension_dir().resolve()) in err
    # 終了させた専用プロファイルの Chrome を --setup で開き直してから、もう一度 --finish-setup する
    assert "collect --source claude --setup new で Chrome を開き、" in err
    assert "もう一度 collect --source claude --finish-setup new を実行してください" in err
    # 設定は書かない
    assert json.loads((profile_dir / "Default" / "Preferences")
                      .read_text(encoding="utf-8")) == {"keep": True}


def test_collect_claude_finish_setup_without_preferences(claude_env, capsys):
    """Preferences が無い（Chrome が一度も起動していない）ときは書かずに失敗する。"""
    env = claude_env
    profile_dir = env.profiles / "new"
    _write_raw_preferences(profile_dir, _loaded_extension(claude_export.extension_dir().resolve()),
                           "Secure Preferences")
    env.pids = []
    assert _collect_claude(env, "--finish-setup", "new") == 1
    assert "プロファイルを Chrome で一度起動してから実行してください" in capsys.readouterr().err
    assert not (profile_dir / "Default" / "Preferences").exists()


def test_collect_claude_finish_setup_when_chrome_does_not_exit(claude_env, capsys):
    """Chrome が終了しきらなければ設定を書かない（動いている間に書くと上書きされる）。"""
    env = claude_env
    profile_dir = _prepared_profile(env)
    assert _collect_claude(env, "--finish-setup", "new") == 1
    assert env.terminated == [[CLAUDE_PID]]
    assert "30 秒待っても Chrome が終了しませんでした" in capsys.readouterr().err
    assert json.loads((profile_dir / "Default" / "Preferences")
                      .read_text(encoding="utf-8")) == {"keep": True}
    assert 30 <= env.clock.now < 35


def test_collect_claude_finish_setup_requires_the_profile(claude_env, capsys):
    assert _collect_claude(claude_env, "--finish-setup", "new") == 1
    assert "先に collect --source claude --setup new を実行してください" \
        in capsys.readouterr().err


def test_collect_claude_login_opens_the_login_page(claude_env, capsys):
    """--login は拡張機能にセッションの Cookie を消させてからログイン画面を開かせる。

    取得と違ってロックは取らず（別の実行が使用中でも開ける）、staging にも何も作らない。
    """
    env = claude_env
    with claude_export.profile_lock(env.staging, "corp"):
        assert _collect_claude(env, "--login", "corp") == 0
    [command] = env.ext.commands
    [spec] = env.ext.specs
    assert command[:-1] == [
        str(env.chrome), f"--user-data-dir={env.profiles / 'corp'}", "--no-first-run",
        "--no-default-browser-check"]
    assert command[-1] == claude_export.trigger_url(spec)
    assert spec == {"run_id": spec["run_id"], "action": "login"}
    assert re.fullmatch(r"corp-login-\d{8}-\d{6}", spec["run_id"])
    assert not (env.staging / spec["run_id"]).exists()
    assert env.listed == []           # 終了は待たない
    out = capsys.readouterr().out
    assert "「ログインし直す」を押すと" in out
    assert "セッション Cookie を消してからログイン画面を開きます" in out
    assert "ログインしたら Chrome を閉じてください" in out


def test_collect_claude_login_requires_the_setup(claude_env, capsys):
    """拡張機能を読み込む前（--finish-setup の前）のプロファイルでは開かない。"""
    env = claude_env
    (env.profiles / "half").mkdir(parents=True)
    assert _collect_claude(env, "--login", "half") == 1
    assert env.ext.commands == []
    assert ("先に collect --source claude --setup half を実行し、ブラウザの操作の後に "
            "--finish-setup half を実行してください") in capsys.readouterr().err


def test_collect_claude_login_requires_the_profile(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--login", "group") == 1
    assert env.ext.commands == []
    assert "先に collect --source claude --setup group を実行してください" \
        in capsys.readouterr().err


def test_collect_claude_list_orgs_prints_a_table(claude_env, capsys):
    env = claude_env
    env.ext.orgs = [
        {"uuid": CLAUDE_UUID1, "name": "Example Org", "rate_limit_tier": "tier_a",
         "plan": "Team"},
        {"uuid": CLAUDE_UUID2, "name": "Sample", "rate_limit_tier": None, "plan": None},
    ]
    assert _collect_claude(env, "--list-orgs", "corp") == 0

    [spec] = env.ext.specs
    assert spec == {"run_id": spec["run_id"], "action": "list-orgs"}
    assert re.fullmatch(r"corp-list-orgs-\d{8}-\d{6}", spec["run_id"])
    lines = capsys.readouterr().out.splitlines()
    table = lines[lines.index(next(line for line in lines if line.startswith("uuid"))):][:3]
    assert table == [
        "uuid                                  name         rate_limit_tier  plan",
        f"{CLAUDE_UUID1}  Example Org  tier_a           Team",
        f"{CLAUDE_UUID2}  Sample       -                -",
    ]
    assert env.terminated == [[CLAUDE_PID]]


def test_collect_claude_list_orgs_reports_the_extension_error(claude_env, capsys):
    env = claude_env
    env.ext.orgs = {"error": "HTTP 403"}
    assert _collect_claude(env, "--list-orgs", "corp", "--keep-browser") == 1
    assert "組織の一覧を取得できませんでした: HTTP 403" in capsys.readouterr().err
    assert env.terminated == []


def test_collect_claude_list_orgs_times_out(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--list-orgs", "corp", "--timeout", "1") == 1
    assert "1 分待っても組織の一覧が届きませんでした" in capsys.readouterr().err
    assert env.terminated == []


def test_collect_claude_list_orgs_requires_the_setup(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--list-orgs", "group") == 1
    assert env.ext.commands == []
    assert "--setup group" in capsys.readouterr().err


# --- collect --source claude --check-login（ログインセッションの確認） ---


def _session(expires: str | None = CLAUDE_EXPIRES_LATER, *, page: str | None = "app",
             api: dict | None = CLAUDE_API_OK, found: bool = True) -> dict:
    """偽の拡張機能が書く session.json の内容（run_id は実行のものが補われる）。"""
    return {"checked_at": "2026-10-07T03:00:00.000Z", "cookie_found": found,
            "cookie_expires_at": expires, "page": page, "api": api, "log": []}


VALID_LINE = "profile corp: 有効（API の読み取り OK・Cookie の期限 2026-10-21 17:00 まであと 14 日）"


def test_collect_claude_check_login_checks_every_configured_profile(claude_env, capsys):
    """設定した全プロファイルを初出順に重複なく、1 つずつ起動して確かめる。"""
    env = claude_env
    _write_preferences(env.profiles / "group", env.staging)
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login") == 0

    # 設定の並びは example（corp）・org-a（group）・example2 の 2 つ（corp）
    assert [spec["run_id"].rsplit("-", 2)[0] for spec in env.ext.specs] == [
        "corp-check-login", "group-check-login"]
    for spec, profile in zip(env.ext.specs, ("corp", "group")):
        assert spec == {"run_id": spec["run_id"], "action": "check-login"}
        assert re.fullmatch(rf"{profile}-check-login-\d{{8}}-\d{{6}}", spec["run_id"])
    assert [command[1] for command in env.ext.commands] == [
        f"--user-data-dir={env.profiles / 'corp'}", f"--user-data-dir={env.profiles / 'group'}"]
    # 1 プロファイル 1 行の結果の後、そのプロファイルの Chrome を終了させる
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        VALID_LINE, "  Chrome を終了しました",
        VALID_LINE.replace("profile corp:", "profile group:"), "  Chrome を終了しました",
    ]
    assert captured.err == ""
    assert env.listed == [env.profiles / "corp", env.profiles / "group"]
    # ロックは終わったら外れる
    with claude_export.profile_lock(env.staging, "corp"):
        pass


def test_collect_claude_check_login_of_a_named_profile(claude_env, capsys):
    """プロファイルを指定するとそれだけを確かめる（設定に無くてもセットアップ済みなら確かめる）。"""
    env = claude_env
    _write_preferences(env.profiles / "spare", env.staging)
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login", "spare") == 0
    [spec] = env.ext.specs
    assert spec["run_id"].startswith("spare-check-login-")
    assert capsys.readouterr().out.splitlines()[0] == VALID_LINE.replace(
        "profile corp:", "profile spare:")


def test_collect_claude_check_login_requires_the_opt_in(claude_env, capsys):
    """claude_export を書いた組織が無ければ、プロファイルを指定しない確認は何もせず 1。"""
    env = claude_env
    env.config = _claude_config(env.tmp_path, organizations="", chrome=env.chrome)
    assert _collect_claude(env, "--check-login") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "claude_export を設定した組織がありません" in captured.err
    assert env.ext.commands == []


def test_collect_claude_check_login_skips_a_profile_not_set_up(claude_env, capsys):
    """セットアップの済んでいないプロファイルは案内して次へ進み、終了コードは 1。"""
    env = claude_env
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login") == 1
    assert [spec["run_id"].split("-")[0] for spec in env.ext.specs] == ["corp"]
    captured = capsys.readouterr()
    assert VALID_LINE in captured.out.splitlines()
    assert ("プロファイル group の設定が済んでいません。先に collect --source claude "
            "--setup group を実行し") in captured.err


def test_collect_claude_check_login_skips_a_profile_in_use(claude_env, capsys):
    """別の実行が使っているプロファイルは止めて次へ進む。"""
    env = claude_env
    _write_preferences(env.profiles / "group", env.staging)
    env.ext.session = _session()
    with claude_export.profile_lock(env.staging, "corp"):
        assert _collect_claude(env, "--check-login") == 1
    assert [spec["run_id"].split("-")[0] for spec in env.ext.specs] == ["group"]
    captured = capsys.readouterr()
    assert "プロファイル corp は別の実行が使用中です" in captured.err
    assert captured.out.splitlines()[0].startswith("profile group: 有効（")


@pytest.mark.parametrize("session,code,line", [
    (_session(), 0, VALID_LINE),
    (_session(CLAUDE_EXPIRES_SOON), 1,
     ("profile corp: 期限間近（API の読み取り OK・Cookie の期限 2026-10-09 09:00 まであと 1 日）。"
      "collect --source claude --login corp でログインし直してください")),
    (_session("2026-10-07T12:00:00.000Z"), 1,
     ("profile corp: 期限間近（API の読み取り OK・Cookie の期限 2026-10-07 21:00 まであと 24 時間"
      "未満）。collect --source claude --login corp でログインし直してください")),
    (_session("2026-10-06T12:00:00.000Z"), 1,
     ("profile corp: 期限間近（API の読み取り OK・Cookie の期限 2026-10-06 21:00 を経過）。"
      "collect --source claude --login corp でログインし直してください")),
    (_session(None, page="login", api=None, found=False), 1,
     ("profile corp: 無効（ログイン画面が表示された）。"
      "collect --source claude --login corp でログインし直してください")),
    (_session(api={"ok": False, "status": 401, "reason": "HTTP 401"}), 1,
     ("profile corp: 無効（API の読み取りが HTTP 401）。"
      "collect --source claude --login corp でログインし直してください")),
    # 不明は --login（セッションの Cookie を消す）ではなく、ブラウザを残した再確認を勧める
    (_session(api={"ok": False, "status": 403, "reason": "HTTP 403"}), 1,
     ("profile corp: 不明（API の読み取りに失敗（HTTP 403））。collect --source claude "
      "--check-login corp --keep-browser で再確認し、ブラウザの表示を確認してください")),
    (_session(page="challenge", api=None), 1,
     ("profile corp: 不明（セキュリティ検証が表示された）。collect --source claude "
      "--check-login corp --keep-browser で再確認し、ブラウザの表示を確認してください")),
    (_session(None), 1,
     ("profile corp: 不明（API の読み取り OK・Cookie の期限が不明）。collect --source claude "
      "--check-login corp --keep-browser で再確認し、ブラウザの表示を確認してください")),
])
def test_collect_claude_check_login_reports_each_state(claude_env, capsys, session, code, line):
    """有効のときだけ終了コード 0。結果によらず、1 行出してから Chrome を終了させる。"""
    env = claude_env
    env.ext.session = session
    assert _collect_claude(env, "--check-login", "corp") == code
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [line, "  Chrome を終了しました"]
    assert captured.err == ""
    assert env.terminated == [[CLAUDE_PID]]


def test_collect_claude_check_login_follows_the_warning_days(claude_env, capsys):
    """login_warning_days を上げると、同じ残り日数でも期限間近になる。"""
    env = claude_env
    config = Path(env.config)
    config.write_text(config.read_text(encoding="utf-8") + "  login_warning_days: 30\n",
                      encoding="utf-8", newline="\n")
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login", "corp") == 1
    assert capsys.readouterr().out.startswith("profile corp: 期限間近（")


def test_collect_claude_check_login_keep_browser(claude_env, capsys):
    env = claude_env
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login", "--timeout", "5", "--keep-browser") == 1
    # group はセットアップ前なので 1。corp は確かめて Chrome を残す
    assert env.listed == [] and env.terminated == []
    assert "Chrome を終了しました" not in capsys.readouterr().out


def test_collect_claude_check_login_times_out_and_leaves_chrome_open(claude_env, capsys):
    """session.json が届かなければ Chrome を残し、ブラウザの確認を案内する。

    --import（配置の続き）も --login（セッションの Cookie を消す）も案内しない。人の操作を
    待たないので、待機中の「要操作」の案内も出さない。
    """
    env = claude_env
    assert _collect_claude(env, "--check-login", "corp", "--timeout", "2") == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [(
        "profile corp: 2 分待っても確認が終わりませんでした。Chrome は開いたままにしています。"
        "ブラウザの表示を確認してください（プロファイル corp）")]
    assert "--import" not in captured.err and "--login" not in captured.err
    assert captured.out == ""
    assert env.listed == [] and env.terminated == []
    assert 120 <= env.clock.now < 125


def test_collect_claude_check_login_waits_for_the_configured_minutes(claude_env):
    """--timeout を省くと claude_export.timeout_minutes（既定 15 分）まで待つ。"""
    env = claude_env
    assert _collect_claude(env, "--check-login", "corp") == 1
    assert 15 * 60 <= env.clock.now < 15 * 60 + 5


def test_collect_claude_check_login_rejects_a_session_of_another_run(claude_env, capsys):
    env = claude_env
    env.ext.session = {**_session(), "run_id": "corp-check-login-20000101-000000"}
    assert _collect_claude(env, "--check-login", "corp") == 1
    captured = capsys.readouterr()
    assert ("profile corp: session.json の run_id（corp-check-login-20000101-000000）が"
            "この実行") in captured.err
    assert "profile corp: 有効" not in captured.out
    assert env.terminated == [[CLAUDE_PID]]


@pytest.mark.parametrize("session,fragment", [
    ("{broken", "session.json を JSON として読めません"),
    ({**_session(), "cookie_found": "yes"}, "session.json の cookie_found が真偽値ではありません"),
])
def test_collect_claude_check_login_with_an_unreadable_session(
    claude_env, capsys, session, fragment
):
    """読めない session.json は待ち切った後に理由を出して 1（Chrome は残す）。"""
    env = claude_env
    env.ext.session = session
    assert _collect_claude(env, "--check-login", "corp", "--timeout", "1") == 1
    [spec] = env.ext.specs
    [line] = capsys.readouterr().err.splitlines()
    assert line.startswith(f"profile corp: {fragment}")
    assert line.endswith(f"（{env.staging / spec['run_id'] / 'session.json'}）")
    assert env.terminated == []


# --- 取得の最後のログインの Cookie の期限 ---


@pytest.mark.parametrize("session,line", [
    (_session(page=None, api=None), "  ログインの Cookie の期限: 2026-10-21 17:00（あと 14 日）"),
    (_session(CLAUDE_EXPIRES_SOON, page=None, api=None),
     ("  ログインの Cookie の期限: 2026-10-09 09:00（あと 1 日）。"
      "collect --source claude --login corp でログインし直してください")),
    (_session(None, page=None, api=None), "  ログインの Cookie の期限: 不明（Cookie の期限が不明）"),
    (_session(None, page=None, api=None, found=False),
     "  ログインの Cookie の期限: 不明（Cookie（sessionKey）が見つからない）"),
])
def test_collect_claude_reports_the_cookie_expiry_at_the_end(claude_env, capsys, session, line):
    """配置の結果の後、Chrome を終了させる前に 1 行添える。取得の終了コードは変えない。"""
    env = claude_env
    env.ext.export_session = session
    assert _collect_claude(env, "--org", "example") == 0
    lines = capsys.readouterr().out.splitlines()
    index = lines.index(line)
    assert lines[index - 1] == "  配置 3 件・失敗 0 件"
    assert lines[index + 1] == "  Chrome を終了しました"


def test_collect_claude_without_a_session_file_adds_nothing(claude_env, capsys):
    env = claude_env
    assert _collect_claude(env, "--org", "example") == 0
    captured = capsys.readouterr()
    assert "ログインの Cookie の期限" not in captured.out + captured.err


@pytest.mark.parametrize("session,fragment", [
    ("{broken", "session.json を JSON として読めません"),
    ({**_session(page=None, api=None), "run_id": "corp-current-20000101-000000"},
     "session.json の run_id（corp-current-20000101-000000）がこの実行と一致しません"),
])
def test_collect_claude_warns_about_an_unreadable_session_file(
    claude_env, capsys, session, fragment
):
    """session.json を読めなくても警告 1 行だけで、取得の結果と後始末は変えない。"""
    env = claude_env
    env.ext.export_session = session
    assert _collect_claude(env, "--org", "example") == 0
    captured = capsys.readouterr()
    [warning] = [line for line in captured.err.splitlines() if "ログインの Cookie" in line]
    assert warning.startswith("  警告: ログインの Cookie の期限を読めませんでした（")
    assert fragment in warning
    assert "ログインの Cookie の期限:" not in captured.out
    assert env.terminated == [[CLAUDE_PID]]
    assert _placed(env, "example", "spend").is_file()


def test_collect_claude_reports_the_cookie_expiry_even_when_a_file_fails(claude_env, capsys):
    """配置に失敗があっても 1 行は添え、終了コードは取得の結果（1）のまま。"""
    env = claude_env
    env.ext.outcomes = {("example", "spend"): {"ok": False, "reason": "spend report unavailable"}}
    env.ext.export_session = _session(CLAUDE_EXPIRES_SOON, page=None, api=None)
    assert _collect_claude(env, "--org", "example") == 1
    assert "  ログインの Cookie の期限: 2026-10-09 09:00（あと 1 日）。collect --source claude " \
        "--login corp でログインし直してください" in capsys.readouterr().out.splitlines()


def test_collect_claude_import_does_not_report_the_cookie_expiry(claude_env, capsys):
    """--import は Chrome に触れないので、残っている session.json があっても期限を出さない。"""
    env = claude_env
    env.ext.manifest = None
    env.ext.export_session = _session(page=None, api=None)
    assert _collect_claude(env, "--org", "example", "--timeout", "1") == 1
    run_dir = env.staging / env.ext.specs[0]["run_id"]
    assert (run_dir / "session.json").is_file()
    body = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    (run_dir / "manifest.json").write_text(json.dumps(body), encoding="utf-8")
    capsys.readouterr()

    assert _collect_claude(env, "--import", env.ext.specs[0]["run_id"]) == 0
    captured = capsys.readouterr()
    assert "ログインの Cookie の期限" not in captured.out + captured.err


# --- 複数 workspace のレイアウト ---


def _nested_org(make_input, org: str = "org-x") -> Path:
    """main / second の2 workspace を持つ組織（members は main にだけ置く）。"""
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 8.0)], "2026-06": [spend_row("a@x.jp", 10.0)]},
        members=["a@x.jp,Premium"], org=org, workspace="main")
    make_input(
        {"2026-05": [spend_row("a@x.jp", 18.0)], "2026-06": [spend_row("a@x.jp", 20.0)]},
        org=org, workspace="second")
    return input_dir


def _workspace_config(tmp_path: Path, text: str) -> str:
    path = tmp_path / "workspaces.yaml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def test_init_org_creates_nested_scaffold(tmp_path, capsys):
    input_dir, output_dir = tmp_path / "input", tmp_path / "reports"
    rc = main([
        "init-org", "org-x", "--workspaces", "main, second",
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
    ])
    assert rc == 0
    for workspace in ("main", "second"):
        for sub in ("spend", "members", "code-analytics"):
            assert (input_dir / "org-x" / workspace / sub).is_dir()
    # 直下に spend/ を作らない（作ると混在レイアウトになる）
    assert not (input_dir / "org-x" / "spend").exists()
    # members-info は人単位なので組織直下に1つだけ
    assert (input_dir / "org-x" / "members-info.csv").is_file()
    assert ingest.discover_workspaces(input_dir / "org-x") == ["main", "second"]
    assert discover_orgs(input_dir) == ["org-x"]

    out = capsys.readouterr().out
    assert "organizations.<組織名>.workspaces" in out
    assert "primary: true" in out
    assert "main, second" in out


def test_init_org_rejects_workspaces_for_existing_flat_data(make_input, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    rc = main(["init-org", "org-x", "--workspaces", "main",
               "--input-dir", str(input_dir), "--output-dir", str(input_dir.parent / "r")])
    assert rc == 1
    assert "spend/" in capsys.readouterr().err
    assert not (input_dir / "org-x" / "main").exists()


@pytest.mark.parametrize("value", ["", "  ", "a/b", ".hidden", "main,summary"])
def test_init_org_rejects_invalid_workspace_names(tmp_path, capsys, value):
    input_dir = tmp_path / "input"
    rc = main(["init-org", "org-x", "--workspaces", value,
               "--input-dir", str(input_dir), "--output-dir", str(tmp_path / "reports")])
    assert rc == 1
    assert capsys.readouterr().err
    assert not input_dir.exists()   # 1つでも不正なら1つも作らない


# 主・副の2 workspace を持つ組織の設定（副は Premium 固定）
_NESTED_CONFIG = (
    "organizations:\n"
    "  {org}:\n"
    "    workspaces:\n"
    "      main:\n"
    "        primary: true\n"
    "        label: 主スペース\n"
    "      second:\n"
    "        label: 副スペース\n"
    "        fixed_seat: premium\n"
)


def _nested_ready(make_input, tmp_path: Path, org: str = "org-x",
                  second_months: tuple[str, ...] = ("2026-05", "2026-06")) -> tuple[Path, str]:
    """分析できる2 workspace の組織（両方に members）と、その設定ファイルのパス。"""
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 8.0)], "2026-06": [spend_row("a@x.jp", 10.0)]},
        members=["a@x.jp,Premium", "b@x.jp,Premium"], org=org, workspace="main")
    make_input(
        {month: [spend_row("a@x.jp", 20.0)] for month in second_months},
        members=["a@x.jp,Premium"], org=org, workspace="second")
    path = tmp_path / f"nested-{org}.yaml"
    path.write_text(_NESTED_CONFIG.format(org=org), encoding="utf-8", newline="\n")
    return input_dir, str(path)


def _analyze_nested(config: str, input_dir: Path, tmp_path: Path, *extra: str) -> int:
    return main(["analyze", "--config", config, "--input-dir", str(input_dir),
                 "--output-dir", str(tmp_path / "reports"), *extra])


def test_analyze_accepts_nested_layout(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0

    out = capsys.readouterr().out
    assert "人数: 2 名（アカウント 3）" in out
    assert "[主スペース] メンバー 2 名" in out
    assert "[副スペース] メンバー 1 名" in out
    assert "複数スペース: 払い出し候補" in out
    report_text = out_file(tmp_path / "reports", REPORT, org="org-x").read_text(encoding="utf-8")
    assert "## 複数スペースの利用" in report_text
    assert "| 対象メンバー数 | 2 名（アカウント 3） |" in report_text


def test_unclassified_product_warning_includes_workspace_label(make_input, tmp_path, capsys):
    """複数 workspace では名前を観測した workspace の表示名を警告に添える。"""
    input_dir = make_input(
        {"2026-05": [spend_row("alice@x.jp", 8.0)],
         "2026-06": [spend_row("alice@x.jp", 10.0)]},
        members=["alice@x.jp,Premium", "bob@x.jp,Premium"], org="org-x", workspace="main",
    )
    make_input(
        {"2026-05": [spend_row("alice@x.jp", 20.0)],
         "2026-06": [spend_row("alice@x.jp", 20.0, product="Prototype Console")]},
        members=["alice@x.jp,Premium"], org="org-x", workspace="second",
    )
    config = tmp_path / "nested-org-x.yaml"
    config.write_text(_NESTED_CONFIG.format(org="org-x"), encoding="utf-8", newline="\n")
    assert _analyze_nested(str(config), input_dir, tmp_path, "--month", "2026-06") == 0
    out = capsys.readouterr().out
    warnings = [line.removeprefix("  ! ") for line in out.splitlines()
                if UNCLASSIFIED_WARNING in line]
    warning, = warnings
    assert warning.startswith(f"[副スペース] {UNCLASSIFIED_WARNING}: Prototype Console（1 名）")


def test_analyze_nested_v2_writes_the_workspace_column(make_input, tmp_path):
    input_dir, config = _nested_ready(make_input, tmp_path)
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--decision-version", "v2") == 0
    path = out_file(tmp_path / "reports", DECISION_EVIDENCE, org="org-x")
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    assert list(rows[0])[:2] == ["email", "workspace"]
    # 複数アカウント保有者も主の行1本（副の行は作らない）
    assert [(r["email"], r["workspace"]) for r in rows] == [
        ("a@x.jp", "main"), ("b@x.jp", "main")]


def test_analyze_preview_writes_nested_and_single_orgs(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    make_input({"2026-06": [spend_row("c@y.jp", 10.0)]}, members=["c@y.jp,Premium"],
               org="org-a")
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                         "--preview", "--days", "10")
    assert rc == 0
    out = capsys.readouterr().out
    assert "人数: 2 名（アカウント 3）" in out
    assert out_file(tmp_path / "reports", PREVIEW).is_file()
    assert out_file(tmp_path / "reports", PREVIEW, org="org-x").is_file()


def test_analyze_preview_writes_single_nested_org(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                         "--preview", "--days", "10")
    assert rc == 0
    assert "人数: 2 名（アカウント 3）" in capsys.readouterr().out
    md = out_file(tmp_path / "reports", PREVIEW, org="org-x").read_text(encoding="utf-8")
    html = out_file(tmp_path / "reports", PREVIEW_DASHBOARD, org="org-x").read_text(
        encoding="utf-8")
    assert "### スペース別" in md and "## 人別の需要（スペース合算）" in md
    assert "<th>スペース</th>" in html


def test_preview_multi_without_optional_sections_has_one_blank_line(make_input, tmp_path):
    input_dir = make_input(
        {"2026-06": [spend_row("a@x.jp", 5.0, net=0.0)]},
        members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input(
        {"2026-06": [spend_row("a@x.jp", 5.0, net=0.0)]},
        members=["a@x.jp,Premium"], org="org-x", workspace="second")
    config = _workspace_config(tmp_path, _NESTED_CONFIG.format(org="org-x"))
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    md = out_file(tmp_path / "reports", PREVIEW, org="org-x").read_text(encoding="utf-8")
    headings = [line for line in md.splitlines() if line.startswith("## ")]
    assert headings == ["## サマリ", "## 一次判断テーブル", "## 人別の需要（スペース合算）",
                        "## 注意事項", "## データ検証・警告", "## 考察"]
    assert "\n\n\n" not in md


def test_analyze_preview_writes_all_nested_orgs(
    make_input, tmp_path, capsys
):
    """複数の入れ子組織を同じ実行で書く。"""
    input_dir, _ = _nested_ready(make_input, tmp_path, org="org-x")
    _nested_ready(make_input, tmp_path, org="org-y")
    path = tmp_path / "two-nested.yaml"
    path.write_text(
        _NESTED_CONFIG.format(org="org-x")
        + _NESTED_CONFIG.format(org="org-y").removeprefix("organizations:\n"),
        encoding="utf-8", newline="\n")
    rc = _analyze_nested(str(path), input_dir, tmp_path, "--month", "2026-06",
                         "--preview", "--days", "10")
    assert rc == 0
    assert capsys.readouterr().out.count("人数: 2 名（アカウント 3）") == 2
    assert out_file(tmp_path / "reports", PREVIEW, org="org-x").is_file()
    assert out_file(tmp_path / "reports", PREVIEW, org="org-y").is_file()


@pytest.mark.parametrize("month", ["2026-07", "2026-08"])
def test_single_nested_preview_matches_flat_bytes(tmp_path, month):
    source = REPO_ROOT / "examples" / "input" / "org-b"
    flat_root = tmp_path / "flat"
    nested_root = tmp_path / "nested"
    shutil.copytree(source, flat_root / "org-b")
    for name in ("spend", "members", "code-analytics"):
        shutil.copytree(source / name, nested_root / "org-b" / "main" / name)
    for path in source.glob("members-info*.csv"):
        shutil.copy2(path, nested_root / "org-b" / path.name)
    config = tmp_path / "nested.yaml"
    config.write_text("organizations:\n  org-b:\n    workspaces:\n      main:\n"
                      "        primary: true\n", encoding="utf-8", newline="\n")
    outputs = []
    for root, setting in ((flat_root, CONFIG), (nested_root, str(config))):
        output = tmp_path / f"out-{root.name}"
        assert main(["analyze", "--config", setting, "--input-dir", str(root),
                     "--output-dir", str(output), "--org", "org-b", "--month", month,
                     "--preview", "--days", "31"]) == 0
        outputs.append(output)
    for artifact in (PREVIEW, PREVIEW_DASHBOARD):
        assert (artifact.path(outputs[0] / "org-b", month, "org-b").read_bytes()
                == artifact.path(outputs[1] / "org-b", month, "org-b").read_bytes())


def test_preview_days_uses_selected_period_and_days_does_not_override_mismatch(
        make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    for name, ends in (("main", ("05", "10")), ("second", ("09",))):
        spend_dir = input_dir / "org-x" / name / "spend"
        (spend_dir / "spend_2026-06.csv").unlink()
        for end in ends:
            (spend_dir / f"spend-report-uuid-2026-06-01-to-2026-06-{end}.csv").write_text(
                SPEND_HEADER + "\n" + spend_row("a@x.jp", 10.0) + "\n",
                encoding="utf-8", newline="\n")
    # 主は採用される期間の広い方（10日）で突き合わせる
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview") == 1
    assert "main: 10 日 / second: 9 日" in capsys.readouterr().err
    # 速報は全 workspace に同じ倍率を掛けるので、--days を付けても食い違いのまま止める
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 1
    assert "main: 10 日 / second: 9 日" in capsys.readouterr().err
    # 日数がそろえば --days の指定は従来どおり効く（範囲の検査も従来どおり）
    (input_dir / "org-x" / "second" / "spend"
     / "spend-report-uuid-2026-06-01-to-2026-06-09.csv").rename(
        input_dir / "org-x" / "second" / "spend"
        / "spend-report-uuid-2026-06-01-to-2026-06-10.csv")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "0") == 1
    assert "--days は 1〜30" in capsys.readouterr().err


def _preview_days_org(tmp_path: Path, ends: dict[str, str | None]) -> tuple[Path, str]:
    """workspace ごとに 2026-06 の spend を1本ずつ持つ入れ子の組織（最初が主）。

    ends は workspace 名 → 期間の終了日（"09" なら 06-01〜06-09）。None は月のみの
    命名（観測日数がファイル名から分からない）。
    """
    input_dir = tmp_path / "input"
    names = list(ends)
    for name, end in ends.items():
        base = input_dir / "org-x" / name
        (base / "spend").mkdir(parents=True)
        spend = ("spend_2026-06.csv" if end is None
                 else f"spend-report-uuid-2026-06-01-to-2026-06-{end}.csv")
        (base / "spend" / spend).write_text(
            SPEND_HEADER + "\n" + spend_row("a@x.jp", 10.0) + "\n",
            encoding="utf-8", newline="\n")
        (base / "members").mkdir()
        (base / "members" / "members_2026-06.csv").write_text(
            "Email,Seat Type\na@x.jp,Premium\n", encoding="utf-8", newline="\n")
    lines = ["organizations:", "  org-x:", "    workspaces:"]
    for name in names:
        lines += [f"      {name}:",
                  "        primary: true" if name == names[0]
                  else "        fixed_seat: premium"]
    config = tmp_path / "preview-days.yaml"
    config.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return input_dir, str(config)


def test_preview_days_checks_known_days_before_unknown(tmp_path):
    input_dir, _ = _preview_days_org(tmp_path, {"main": "09", "second": "06", "third": None})
    with pytest.raises(ValueError) as excinfo:
        analyze.preview_days(input_dir / "org-x", "2026-06")
    message = str(excinfo.value)
    assert "main: 9 日 / second: 6 日 / third: 不明" in message
    assert "同じ期間のスペンドレポートをそろえてください" in message
    assert "--days" not in message


def test_preview_days_returns_shared_days_or_none(tmp_path):
    input_dir, _ = _preview_days_org(tmp_path / "a", {"main": "09", "second": "09"})
    assert analyze.preview_days(input_dir / "org-x", "2026-06") == 9
    input_dir, _ = _preview_days_org(tmp_path / "b", {"main": "09", "second": None})
    assert analyze.preview_days(input_dir / "org-x", "2026-06") is None


def test_preview_cli_stops_on_mismatched_days_even_with_days(tmp_path, capsys):
    input_dir, config = _preview_days_org(
        tmp_path, {"main": "09", "second": "06", "third": None})
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "9") == 1
    err = capsys.readouterr().err
    assert "main: 9 日 / second: 6 日 / third: 不明" in err
    assert "--days" not in err


@pytest.mark.parametrize("extra", [(), ("--days", "9")])
def test_preview_cli_stops_on_two_mismatched_workspaces(tmp_path, capsys, extra):
    input_dir, config = _preview_days_org(tmp_path, {"main": "09", "second": "06"})
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", *extra) == 1
    err = capsys.readouterr().err
    assert "main: 9 日 / second: 6 日" in err
    assert "--days" not in err


@pytest.mark.parametrize(("extra", "days"), [((), 9), (("--days", "12"), 12)])
def test_preview_cli_with_matching_nested_days_is_unchanged(tmp_path, extra, days):
    input_dir, config = _preview_days_org(tmp_path, {"main": "09", "second": "09"})
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", *extra) == 0
    md = out_file(tmp_path / "reports", PREVIEW, org="org-x").read_text(encoding="utf-8")
    assert f"{days}日間の観測データ" in md


def test_preview_cli_single_workspace_days_overrides_the_file_period(tmp_path):
    input_dir = tmp_path / "input"
    base = input_dir / "org-a"
    (base / "spend").mkdir(parents=True)
    (base / "spend" / "spend-report-uuid-2026-06-01-to-2026-06-04.csv").write_text(
        SPEND_HEADER + "\n" + spend_row("a@x.jp", 10.0) + "\n",
        encoding="utf-8", newline="\n")
    (base / "members").mkdir()
    (base / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\na@x.jp,Premium\n", encoding="utf-8", newline="\n")
    assert main(["analyze", "--config", CONFIG, "--input-dir", str(input_dir),
                 "--output-dir", str(tmp_path / "reports"), "--month", "2026-06",
                 "--preview", "--days", "10"]) == 0
    md = out_file(tmp_path / "reports", PREVIEW).read_text(encoding="utf-8")
    assert "10日間の観測データ" in md


def test_preview_started_missing_workspace_stops_multi_org_run(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path, second_months=("2026-05",))
    make_input({"2026-06": [spend_row("c@y.jp", 10.0)]},
               members=["c@y.jp,Premium"], org="org-a")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 1
    assert "速報は欠月の workspace を需要 0 として扱わない" in capsys.readouterr().err


def test_preview_unstarted_secondary_is_skipped(make_input, tmp_path, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-07": [spend_row("a@x.jp", 20.0)]},
               members=["a@x.jp,Premium"], members_month="2026-07",
               org="org-x", workspace="second")
    config = tmp_path / "nested.yaml"
    config.write_text(_NESTED_CONFIG.format(org="org-x"), encoding="utf-8", newline="\n")
    assert _analyze_nested(str(config), input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    assert "まだ利用が始まっていない" in capsys.readouterr().out
    md = out_file(tmp_path / "reports", PREVIEW, org="org-x").read_text(encoding="utf-8")
    assert "未開始（対象月以前のデータなし）" in md


def test_preview_snapshot_section_binds_secondary_only(make_input, tmp_path):
    input_dir, config = _nested_ready(make_input, tmp_path)
    spend_dir = input_dir / "org-x" / "second" / "spend"
    (spend_dir / "spend_2026-06.csv").unlink()
    for end in ("05", "10"):
        (spend_dir / f"spend-report-uuid-2026-06-01-to-2026-06-{end}.csv").write_text(
            SPEND_HEADER + "\n" + spend_row("a@x.jp", 20.0) + "\n",
            encoding="utf-8", newline="\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    md = out_file(tmp_path / "reports", PREVIEW, org="org-x").read_text(encoding="utf-8")
    html = out_file(tmp_path / "reports", PREVIEW_DASHBOARD, org="org-x").read_text(
        encoding="utf-8")
    assert md.count("## 月中の利用推移（スナップショット差分）（副スペース）") == 1
    assert "## 月中の利用推移（スナップショット差分）（主スペース）" not in md
    assert html.count("月中の利用推移（スナップショット差分）（副スペース）") == 1
    assert "月中の利用推移（スナップショット差分）（主スペース）" not in html


def test_doctor_json_keeps_other_issues_when_members_info_is_unreadable(
    make_input, tmp_path, capsys
):
    input_dir = make_input({"2026-06": [spend_row("b@y.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    (input_dir / "org-x" / "members-info.csv").write_text(
        "department\n架空部\n", encoding="utf-8", newline="\n")
    assert main(["doctor", "--config", CONFIG, "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 1
    issues = json.loads(capsys.readouterr().out)
    assert {item["code"] for item in issues} == {
        "MEMBERS_INFO_UNREADABLE", "MEMBER_ROW_MISSING"}
    unreadable = next(item for item in issues if item["code"] == "MEMBERS_INFO_UNREADABLE")
    assert str(input_dir) not in unreadable["message"]


def test_doctor_members_info_ignores_unstarted_workspace(make_input, tmp_path, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-07": [spend_row("b@y.jp", 10.0)]},
               members=["b@y.jp,Premium"], members_month="2026-07",
               org="org-x", workspace="second")
    (input_dir / "org-x" / "members-info.csv").write_text(
        "email\na@x.jp\n", encoding="utf-8", newline="\n")
    config = tmp_path / "nested.yaml"
    config.write_text(_NESTED_CONFIG.format(org="org-x"), encoding="utf-8", newline="\n")
    assert main(["doctor", "--config", str(config), "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 0
    codes = [item["code"] for item in json.loads(capsys.readouterr().out)]
    assert "MEMBERS_INFO_UNREGISTERED" not in codes
    assert "SECONDARY_ONLY_ACCOUNT" not in codes


@pytest.mark.parametrize("unstarted", ["main", "second"])
def test_doctor_skips_unstarted_workspace_with_one_warning(
    make_input, tmp_path, capsys, unstarted
):
    for name in ("main", "second"):
        month = "2026-07" if name == unstarted else "2026-06"
        input_dir = make_input(
            {month: [spend_row("a@x.jp", 10.0)]}, members=["a@x.jp,Premium"],
            members_month=month, org="org-x", workspace=name)
    config = _workspace_config(tmp_path, _NESTED_CONFIG.format(org="org-x"))
    args = ["doctor", "--config", config, "--input-dir", str(input_dir),
            "--month", "2026-06", "--format", "json"]
    assert main(args) == 0
    output = capsys.readouterr().out
    issues = json.loads(output)
    assert len(issues) == 1
    assert issues[0]["code"] == "MISSING_SPEND"
    assert issues[0]["severity"] == "warning"
    assert issues[0]["scope"] == {"org": "org-x", "month": "2026-06", "workspace": unstarted}
    assert "まだ始まっていない workspace として検査しませんでした" in issues[0]["message"]
    assert str(input_dir) not in issues[0]["message"]
    assert main(args) == 0
    assert capsys.readouterr().out == output


def test_doctor_errors_for_started_workspace_with_missing_month(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path, second_months=("2026-05",))
    assert main(["doctor", "--config", config, "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 1
    issues = json.loads(capsys.readouterr().out)
    errors = [issue for issue in issues if issue["severity"] == "error"]
    assert [(issue["code"], issue["scope"]["workspace"]) for issue in errors] == [
        ("MISSING_SPEND", "second")]


def test_doctor_nested_unresolvable_filename_keeps_input_error(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    (input_dir / "org-x" / "second" / "spend" /
     "spend-2026-06-01-to-2026-07-05.csv").write_text(
        SPEND_HEADER + "\n", encoding="utf-8", newline="\n")
    assert main(["doctor", "--config", config, "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 1
    issues = json.loads(capsys.readouterr().out)
    issue = next(item for item in issues if item["code"] == "MISSING_SPEND")
    assert issue["severity"] == "error"
    assert issue["scope"]["workspace"] == "second"
    assert "ファイル名から解決できません" in issue["message"]


def test_doctor_workspace_start_oserror_still_inspects_input(
    make_input, tmp_path, capsys, monkeypatch
):
    input_dir, config = _nested_ready(make_input, tmp_path)
    (input_dir / "org-x" / "second" / "members" / "members_2026-06.csv").unlink()
    original = ingest.workspace_started

    def fail_for_second(directory, month):
        if directory.name == "second":
            raise OSError("読み取り失敗")
        return original(directory, month)

    monkeypatch.setattr(ingest, "workspace_started", fail_for_second)
    assert main(["doctor", "--config", config, "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 1
    issues = json.loads(capsys.readouterr().out)
    assert [(item["code"], item["scope"]["workspace"]) for item in issues] == [
        ("MISSING_MEMBERS", "second")]


def test_doctor_reports_secondary_only_account_with_workspace_scope(
    make_input, tmp_path, capsys
):
    input_dir, config = _nested_ready(make_input, tmp_path)
    (input_dir / "org-x" / "second" / "members" / "members_2026-06.csv").write_text(
        "Email,Seat Type\nc@y.jp,Premium\n", encoding="utf-8", newline="\n")
    assert main(["doctor", "--config", config, "--input-dir", str(input_dir),
                 "--month", "2026-06", "--format", "json"]) == 0
    issues = json.loads(capsys.readouterr().out)
    person = next(item for item in issues if item["code"] == "SECONDARY_ONLY_ACCOUNT")
    assert person["scope"]["workspace"] == "second"
    assert person["scope"]["emails"] == ["c@y.jp"]


def test_allow_missing_workspace_rejects_an_unknown_name(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                         "--allow-missing-workspace", "secnod")
    assert rc == 1
    assert "secnod" in capsys.readouterr().err
    assert not (tmp_path / "reports" / "org-x" / "2026-06").exists()


def test_allow_missing_workspace_cannot_be_used_with_preview(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06", "--preview",
                         "--allow-missing-workspace", "second")
    assert rc == 1
    assert "速報は欠月の workspace を需要 0 として扱いません" in capsys.readouterr().err


def test_allow_missing_workspace_must_name_one_org(make_input, tmp_path, capsys):
    """同じ workspace 名を持つ組織が複数あると、どの組織の欠月かが決まらない。"""
    input_dir, _ = _nested_ready(make_input, tmp_path, org="org-x")
    _nested_ready(make_input, tmp_path, org="org-y")
    path = tmp_path / "two-nested.yaml"
    path.write_text(
        _NESTED_CONFIG.format(org="org-x")
        + _NESTED_CONFIG.format(org="org-y").removeprefix("organizations:\n"),
        encoding="utf-8", newline="\n")
    rc = _analyze_nested(str(path), input_dir, tmp_path, "--month", "2026-06",
                         "--allow-missing-workspace", "second")
    assert rc == 1
    err = capsys.readouterr().err
    assert "org-x" in err and "org-y" in err and "--org" in err
    # --org で1つに絞れば受け付ける
    assert _analyze_nested(str(path), input_dir, tmp_path, "--month", "2026-06",
                           "--org", "org-x", "--allow-missing-workspace", "second") == 0


def test_missing_month_of_a_started_workspace_stops_without_the_option(
    make_input, tmp_path, capsys
):
    input_dir, config = _nested_ready(make_input, tmp_path, second_months=("2026-05",))
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06")
    assert rc == 1
    assert "--allow-missing-workspace second" in capsys.readouterr().err


def test_allow_missing_workspace_analyzes_the_month_as_no_usage(
    make_input, tmp_path, capsys
):
    input_dir, config = _nested_ready(make_input, tmp_path, second_months=("2026-05",))
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                         "--allow-missing-workspace", "second")
    assert rc == 0
    report_text = out_file(tmp_path / "reports", REPORT, org="org-x").read_text(encoding="utf-8")
    # 指定した workspace の欠月は需要 0 として扱い、その旨がレポートの警告に残る
    assert "workspace second は 2026-06 のスペンドレポートが無いため需要 0 として" in report_text
    assert "副スペース（Premium 固定）: 需要 0（対象月の spend 無し）" in report_text


def test_allow_missing_workspace_for_every_workspace_completes(make_input, tmp_path):
    """全 workspace の欠月を許可した月も、欠月のスキップで止めずに分析する。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-07",
                         "--allow-missing-workspace", "main",
                         "--allow-missing-workspace", "second")
    assert rc == 0
    path = out_file(tmp_path / "reports", REPORT, org="org-x", month="2026-07")
    text = path.read_text(encoding="utf-8")
    assert "workspace main は 2026-07 のスペンドレポートが無いため需要 0" in text
    assert "workspace second は 2026-07 のスペンドレポートが無いため需要 0" in text


def test_org_without_any_started_workspace_is_treated_as_missing_data(
    make_input, tmp_path, capsys
):
    """分析できた workspace が1つも無い組織は、対象月のデータが無い組織と同じ扱い。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-04",
                         "--allow-missing-workspace", "main")
    assert rc == 1
    assert "2026-04" in capsys.readouterr().err
    # 複数組織の実行ではスキップして他の組織を書く
    make_input({"2026-04": [spend_row("c@y.jp", 10.0)]}, members=["c@y.jp,Premium"],
               org="org-a", members_month="2026-04")
    rc = _analyze_nested(config, input_dir, tmp_path, "--month", "2026-04",
                         "--allow-missing-workspace", "main")
    assert rc == 0
    assert "スキップした組織: org-x" in capsys.readouterr().out
    assert not (tmp_path / "reports" / "org-x" / "2026-04").exists()


def test_analyze_rejects_mixed_layout(make_input, tmp_path, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x", workspace="second")
    rc = main(["analyze", "--config", CONFIG, "--input-dir", str(input_dir),
               "--output-dir", str(tmp_path / "reports"), "--month", "2026-06"])
    assert rc == 1
    assert "混在" in capsys.readouterr().err


def test_collect_accepts_nested_layout(make_input, tmp_path, monkeypatch, capsys):
    """キャッシュは組織直下に置くので、workspace の分け方に依らず収集できる。"""
    input_dir, _ = _nested_ready(make_input, tmp_path)
    path = tmp_path / "nested-github.yaml"
    path.write_text(
        _NESTED_CONFIG.format(org="org-x") + f"    github_org: {GH_ORG}\n",
        encoding="utf-8", newline="\n")
    _stub_search(monkeypatch)
    assert _collect(str(path), input_dir, "--org", "org-x") == 0
    assert _cache_path(input_dir, "org-x").is_file()


def _nested_github(make_input, tmp_path: Path, mapping: tuple[str, ...],
                   second_months: tuple[str, ...] = ("2026-05", "2026-06")
                   ) -> tuple[Path, str]:
    """GitHub 分析を有効にした2 workspace の組織と、その設定ファイルのパス。

    a は主と副の両方で Premium、b は主で未割当、c は副でだけ Premium。second_months で
    副の利用開始を遅らせると、対象月に副を分析から飛ばせる。
    """
    input_dir = make_input(
        {"2026-05": [spend_row("a@x.jp", 8.0)], "2026-06": [spend_row("a@x.jp", 10.0)]},
        members=["a@x.jp,Premium", "b@x.jp,Unassigned"], org="org-x", workspace="main")
    make_input(
        {month: [spend_row("a@x.jp", 20.0)] for month in second_months},
        members=["a@x.jp,Premium", "c@x.jp,Premium"], org="org-x", workspace="second")
    _mapping(input_dir, "org-x", mapping)
    path = tmp_path / "nested-github.yaml"
    path.write_text(
        _NESTED_CONFIG.format(org="org-x") + f"    github_org: {GH_ORG}\n",
        encoding="utf-8", newline="\n")
    return input_dir, str(path)


_NESTED_MAPPING = ("a@x.jp,alice-dev", "b@x.jp,bob-dev", "c@x.jp,carol-dev")
_NESTED_PRS = [
    _pr_entry(1, login="alice-dev"), _pr_entry(2, login="alice-dev"),
    _pr_entry(3, login="bob-dev"), _pr_entry(4, login="carol-dev"),
]


def test_github_summary_of_a_nested_org_counts_seats_in_any_workspace(
    make_input, tmp_path
):
    """主と副の両方に居る人は1行（二重に数えない）、副だけでシートを持つ人も対象。"""
    input_dir, config = _nested_github(make_input, tmp_path, _NESTED_MAPPING)
    _write_pr_cache(input_dir, org="org-x", entries=_NESTED_PRS)

    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    rows = _summary_rows(out_file(tmp_path / "reports", GITHUB_SUMMARY, org="org-x"))
    assert [(row["email"], row["merged_pr_count"]) for row in rows[:-1]] == [
        ("a@x.jp", "2"), ("c@x.jp", "1")
    ]
    assert rows[-1]["merged_pr_count"] == "3"
    assert (rows[-1]["unmapped_authors"], rows[-1]["unmapped_prs"]) == ("1", "1")


def test_github_summary_ignores_a_workspace_that_was_not_analyzed(make_input, tmp_path):
    """分析から飛ばした（まだ始まっていない）workspace のシートは対象に入れない。"""
    input_dir, config = _nested_github(
        make_input, tmp_path, _NESTED_MAPPING, second_months=("2026-07",))
    _write_pr_cache(input_dir, org="org-x", entries=_NESTED_PRS)

    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    rows = _summary_rows(out_file(tmp_path / "reports", GITHUB_SUMMARY, org="org-x"))
    assert [(row["email"], row["merged_pr_count"]) for row in rows[:-1]] == [
        ("a@x.jp", "2")
    ]
    assert rows[-1]["merged_pr_count"] == "2"
    assert (rows[-1]["unmapped_authors"], rows[-1]["unmapped_prs"]) == ("2", "2")


def _doctor_github_issues(config: str, input_dir: Path, capsys) -> list[dict]:
    main(["doctor", "--config", config, "--input-dir", str(input_dir),
          "--month", "2026-06", "--format", "json"])
    issues = json.loads(capsys.readouterr().out)
    return [i for i in issues if i["code"] == "GITHUB_MAPPING_MISSING"]


def test_doctor_checks_the_github_mapping_of_a_nested_org(
    make_input, tmp_path, monkeypatch, capsys
):
    """入れ子の組織でも、開始済みの workspace のシートを持つ人を対応表と突き合わせる。

    組織直下にはメンバー一覧が無いので、直下を読むと検査が黙って飛ぶ。未割当の b は
    シートを持たないので空欄でも警告しない。
    """
    input_dir, config = _nested_github(make_input, tmp_path, ("a@x.jp,alice-dev",))
    _stub_gh(monkeypatch)

    issues = _doctor_github_issues(config, input_dir, capsys)
    assert len(issues) == 1
    assert issues[0]["scope"]["emails"] == ["c@x.jp"]


def test_doctor_does_not_check_an_unstarted_workspace_against_the_mapping(
    make_input, tmp_path, monkeypatch, capsys
):
    """まだ始まっていない workspace のメンバーは、members-info の検査と同じく見ない。"""
    input_dir, config = _nested_github(
        make_input, tmp_path, ("a@x.jp,alice-dev",), second_months=("2026-07",))
    _stub_gh(monkeypatch)

    assert _doctor_github_issues(config, input_dir, capsys) == []


def test_doctor_inspects_each_workspace_of_a_nested_org(make_input, tmp_path, capsys):
    input_dir = _nested_org(make_input)
    config_path = _workspace_config(tmp_path, (
        "organizations:\n"
        "  org-x:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "      second: {}\n"
    ))
    rc = main(["doctor", "--config", config_path, "--input-dir", str(input_dir),
               "--month", "2026-06", "--format", "json"])
    assert rc == 1
    issues = json.loads(capsys.readouterr().out)
    # 構造は整合しているので、残るのは workspace ごとの入力の検査だけ
    assert [i["code"] for i in issues] == ["MISSING_MEMBERS"]
    assert issues[0]["scope"]["workspace"] == "second"
    assert issues[0]["scope"]["org"] == "org-x"


def test_doctor_reports_nested_layout_without_config(make_input, capsys):
    input_dir = _nested_org(make_input)
    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)
    codes = [i["code"] for i in issues]
    assert codes.count("WORKSPACE_CONFIG_MISMATCH") == 1
    # 構造の問題を報告しても、workspace ごとの入力の検査は続ける
    assert "MISSING_MEMBERS" in codes


def test_doctor_text_output_names_the_workspace(make_input, capsys):
    """workspace ごとに同じ文言が並ぶので、どのスペースの話かを読めるようにする。"""
    input_dir = _nested_org(make_input)
    _doctor(input_dir, "--month", "2026-06")
    assert "MISSING_MEMBERS（second）" in capsys.readouterr().out


def test_doctor_text_output_is_unchanged_for_a_single_workspace_org(
    make_input, capsys
):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")
    _doctor(input_dir, "--month", "2026-06")
    assert "[error] MISSING_MEMBERS: " in capsys.readouterr().out


def test_doctor_reports_mixed_layout(make_input, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x", workspace="second")

    assert _doctor(input_dir, "--month", "2026-06", "--format", "json") == 1
    issues = json.loads(capsys.readouterr().out)
    # レイアウトが確定しないので、中身の検査は行わず構造だけを報告する
    assert [i["code"] for i in issues] == ["WORKSPACE_LAYOUT_MIXED"]


def test_doctor_uses_the_latest_month_across_workspaces(make_input, capsys):
    input_dir = make_input({"2026-05": [spend_row("a@x.jp", 10.0)]},
                           members=["a@x.jp,Premium"], org="org-x", workspace="main")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]},
               members=["a@x.jp,Premium"], org="org-x", workspace="second")
    _doctor(input_dir, "--format", "json")
    assert "最新月を使用: 2026-06" in capsys.readouterr().err


def test_discuss_accepts_nested_layout(make_input, tmp_path, capsys):
    input_dir, config = _nested_ready(make_input, tmp_path)
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    capsys.readouterr()
    rc = main(["discuss", "--config", config, "--input-dir", str(input_dir),
               "--output-dir", str(tmp_path / "reports"), "--month", "2026-06", "--dry-run"])
    assert rc == 0
    prompt = capsys.readouterr().out
    assert "## 複数スペースの利用" in prompt
    assert "## 人別の利用" in prompt


def test_discuss_preview_follows_the_analyze_rule(make_input, tmp_path, capsys):
    """速報の考察は入れ子の組織でも dry-run のプロンプトだけを出す。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    base = ["discuss", "--config", config, "--input-dir", str(input_dir),
            "--output-dir", str(tmp_path / "reports"), "--month", "2026-06",
            "--preview", "--dry-run"]
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    capsys.readouterr()
    assert main(base) == 0
    prompt = capsys.readouterr().out
    assert "## 人別の需要（スペース合算）" in prompt
    assert "複数 workspace" not in prompt

    make_input({"2026-06": [spend_row("c@y.jp", 10.0)]}, members=["c@y.jp,Premium"],
               org="org-a")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06",
                           "--preview", "--days", "10") == 0
    capsys.readouterr()
    assert main(base) == 0
    prompt = capsys.readouterr().out
    assert "## 人別の需要（スペース合算）" in prompt
    assert "# Claude Team シート速報プレビュー" in prompt


def test_doctor_reports_configured_workspaces_without_an_org_directory(
    make_input, tmp_path, capsys
):
    """組織ディレクトリごと無い設定を黙って無視しない（config と実体の突き合わせ）。"""
    input_dir = _clean_org(make_input)
    config_path = _workspace_config(tmp_path, (
        "organizations:\n"
        "  org-missing:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    rc = main(["doctor", "--config", config_path, "--input-dir", str(input_dir),
               "--month", "2026-06", "--format", "json"])
    assert rc == 1
    issues = json.loads(capsys.readouterr().out)
    assert [i["code"] for i in issues] == ["WORKSPACE_CONFIG_MISMATCH"]
    assert issues[0]["scope"]["config_org"] == "org-missing"


def test_doctor_prints_workspace_config_issues_in_the_settings_section(
    make_input, tmp_path, capsys
):
    input_dir = _clean_org(make_input)
    config_path = _workspace_config(tmp_path, (
        "organizations:\n"
        "  org-missing:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    assert main(["doctor", "--config", config_path, "--input-dir", str(input_dir),
                 "--month", "2026-06"]) == 1
    out = capsys.readouterr().out
    assert "=== 設定検査 ===" in out
    assert "org-missing" in out
    assert "エラー 1 件" in out


def test_init_org_without_workspaces_refuses_a_nested_org(tmp_path, capsys):
    """入れ子レイアウトの組織へ再実行しても、組織直下に雛形を作って混在にしない。"""
    input_dir, output_dir = tmp_path / "input", tmp_path / "reports"
    args = ["--input-dir", str(input_dir), "--output-dir", str(output_dir)]
    assert main(["init-org", "org-x", "--workspaces", "main,second", *args]) == 0
    before = sorted(p.relative_to(input_dir).as_posix() for p in input_dir.rglob("*"))

    assert main(["init-org", "org-x", *args]) == 1

    err = capsys.readouterr().err
    assert "org-x" in err and "main/second" in err and "--workspaces" in err
    assert sorted(
        p.relative_to(input_dir).as_posix() for p in input_dir.rglob("*")) == before


def test_init_org_without_workspaces_refuses_a_mixed_org(make_input, capsys):
    input_dir = make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x")
    make_input({"2026-06": [spend_row("a@x.jp", 10.0)]}, org="org-x", workspace="second")
    assert main(["init-org", "org-x", "--input-dir", str(input_dir),
                 "--output-dir", str(input_dir.parent / "reports")]) == 1
    assert "second" in capsys.readouterr().err


def test_collect_prints_the_saved_commit_total(make_input, tmp_path, monkeypatch, capsys):
    """完了済みのキャッシュから保存コミット件数を表示し、検索は呼ばない。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    entry = _pr_entry(merged="2026-08-03T00:00:00Z")
    entry.update(commit_count=1, commits=[{
        "oid": "a" * 40, "author_login": None, "author_email": "dev@example.invalid",
        "additions": 10, "deletions": 2, "committed_at": "2026-08-02T00:00:00Z",
        "is_merge": False,
    }])
    _write_pr_cache(input_dir, month=COLLECT_MONTH, entries=[entry])
    calls = _stub_search(monkeypatch)
    assert _collect(config, input_dir, "--org", "org-a") == 0
    out = capsys.readouterr().out
    assert "merged PR 1 件・コミット 1 件（今回 0 件を更新）" in out
    assert "形式を更新" not in out
    assert not any(_graphql(call) for call in calls)


def test_collect_prints_schema_migration_notice(make_input, tmp_path, monkeypatch, capsys):
    """schema 1 の全期間を取り直した後に完了の案内と schema 2 の要約を表示する。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    path = _write_pr_cache(input_dir, month=COLLECT_MONTH,
                           entries=[_pr_entry(merged="2026-08-03T00:00:00Z")])
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema"] = 1
    for entry in payload["prs"].values():
        for key in ("commits", "commit_count", "merge_commit_oid"):
            del entry[key]
    path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
    calls = _stub_search(monkeypatch)
    assert _collect(config, input_dir, "--org", "org-a") == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "org-a 2026-08: 2026-08-01〜2026-08-07 を取得しています（1/5）"
    assert lines[5] == "  キャッシュが以前の形式だったため、その月の全期間を再取得の対象にしました"
    assert "merged PR 0 件・コミット 0 件（今回 0 件を更新）" in out
    assert sum(_graphql(call) for call in calls) == len(month_windows(COLLECT_MONTH))
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == 2


def test_collect_flushes_window_progress_before_the_summary(
    make_input, tmp_path, monkeypatch, capsys
):
    """期間の進捗を1行ずつ即座に送り、最後の要約より前に表示する。"""
    input_dir = _clean_org(make_input)
    config = _gh_config(tmp_path, **{"org-a": GH_ORG})
    _stub_search(monkeypatch)
    original_print = print
    progress = []

    def record_print(*args, **kwargs):
        """進捗行の flush 指定を記録し、標準出力への表示も行う。"""
        if args and "を取得しています" in str(args[0]):
            assert kwargs.get("flush") is True
            assert kwargs.get("file") is None
            progress.append(args[0])
        original_print(*args, **kwargs)

    monkeypatch.setattr("builtins.print", record_print)
    assert _collect(config, input_dir, "--org", "org-a") == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(progress) == 5
    assert lines[:5] == progress
    assert progress[1] == "org-a 2026-08: 2026-08-08〜2026-08-14 を取得しています（2/5）"
    assert "merged PR" in lines[5]


# -------------------------------------------------- コミット行数と過去キャッシュ


_COMMIT_COLUMNS = (
    "commit_count", "lines_added", "lines_removed", "lines_added_capped",
    "large_commits", "unresolved_author_commits",
)


def _commit_entry(oid: str = "a" * 40, **overrides) -> dict:
    """schema 2 の合成コミット。"""
    result = {
        "oid": oid, "author_login": "alice-dev", "author_email": "author@example.com",
        "additions": 10, "deletions": 2,
        "committed_at": "2026-06-02T00:00:00Z", "is_merge": False,
    }
    result.update(overrides)
    return result


def _github_lines_setup(make_input, tmp_path, *, lookback: int = 0):
    """コミット集計を有効にした合成の組織入力と上書き設定を用意する。"""
    input_dir = _make_two_orgs(make_input)
    _mapping(input_dir, "org-a", ("a@x.jp,alice-dev",))
    cfg = Path(_gh_config(tmp_path, **{"org-a": GH_ORG}))
    with cfg.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"github:\n  large_commit_lines: 10\n  commit_lookback_months: {lookback}\n")
    return input_dir, tmp_path / "reports", str(cfg)


def test_github_commit_columns_and_console_summary(make_input, tmp_path, capsys):
    """コミットの6列と、大きな変更を除いた追加行の標準出力を結線する。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path)
    _write_pr_cache(input_dir, entries=[_pr_entry(commits=[
        _commit_entry(), _commit_entry("b" * 40, additions=11),
        _commit_entry("c" * 40, author_login="outsider"),
    ])])
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    rows = _summary_rows(out_file(out, GITHUB_SUMMARY))
    assert [rows[0][name] for name in _COMMIT_COLUMNS] == ["2", "21", "4", "10", "1", ""]
    assert [rows[-1][name] for name in _COMMIT_COLUMNS] == ["2", "21", "4", "10", "1", "1"]
    assert "コミット（シートを持つ人）: 2 件・追加 10 行（大きな変更を除く）" in capsys.readouterr().out


@pytest.mark.parametrize("empty", [False, True])
def test_legacy_github_cache_has_blank_commit_columns_and_no_lookback(
    make_input, tmp_path, capsys, empty,
):
    """schema 1 は6列を空欄にして通知し、過去月を読まずコミットの要約も出さない。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=3)
    _write_pr_cache(input_dir, entries=[] if empty else None, schema=1)
    # 過去月を読めばエラーになるキャッシュも、対象月に材料が無ければ開かない。
    _write_pr_cache(input_dir, month="2026-05", text="{")
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    rows = _summary_rows(out_file(out, GITHUB_SUMMARY))
    assert all(row[name] == "" for row in rows for name in _COMMIT_COLUMNS)
    printed = capsys.readouterr().out
    assert printed.count("GH_COMMITS_MISSING") == 1
    assert "GH_COMMITS_MISSING: github-summary の行数の列は空欄です（2026-06" in printed
    assert "前の月のキャッシュ" not in printed
    assert "コミット（シートを持つ人）" not in printed
    assert "collect --org org-a --source github --month 2026-06" in printed


@pytest.mark.parametrize("complete", [True, False])
def test_previous_commit_is_excluded_even_in_incomplete_cache(
    make_input, tmp_path, capsys, complete,
):
    """未完了の過去キャッシュも重複除外に使い、未完了の場合だけ通知する。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=1)
    _write_pr_cache(input_dir, entries=[_pr_entry(commits=[_commit_entry()])])
    _write_pr_cache(input_dir, month="2026-05", complete=complete, repositories=None, entries=[
        {**_pr_entry(merged="2026-05-03T12:00:00Z", commits=[_commit_entry()]),
         "created_at": "2026-05-01T00:00:00Z"},
    ])
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    assert _summary_rows(out_file(out, GITHUB_SUMMARY))[-1]["commit_count"] == "0"
    printed = capsys.readouterr().out
    assert printed.count("前の月のキャッシュが揃っていないため") == int(not complete)
    if not complete:
        assert "2026-05 は収集が完了していない" in printed


@pytest.mark.parametrize("legacy_empty", [True, False])
def test_lookback_notices_list_months_and_reasons_once_in_order(
    make_input, tmp_path, capsys, legacy_empty,
):
    """過去キャッシュの不足・旧形式・未完了を月の昇順で1件の通知にまとめる。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=3)
    _write_pr_cache(input_dir)
    _write_pr_cache(input_dir, month="2026-04", schema=1, entries=[] if legacy_empty else [
        {**_pr_entry(merged="2026-04-03T12:00:00Z"), "created_at": "2026-04-01T00:00:00Z"},
    ])
    _write_pr_cache(input_dir, month="2026-05", complete=False, entries=[])
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    printed = capsys.readouterr().out
    assert printed.count("前の月のキャッシュが揃っていないため") == 1
    assert "2026-03 は無い・2026-04 はコミットを持たない・2026-05 は収集が完了していない" in printed


def test_zero_lookback_does_not_open_previous_cache(make_input, tmp_path, capsys):
    """参照月数が0なら過去キャッシュを開かず通知もしない。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=0)
    _write_pr_cache(input_dir)
    _write_pr_cache(input_dir, month="2026-05", text="{")
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    assert "前の月のキャッシュ" not in capsys.readouterr().out


def test_corrupt_previous_cache_stops_analysis(make_input, tmp_path, capsys):
    """壊れた過去キャッシュはエラーとして伝え、github-summary を書かない。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=1)
    _write_pr_cache(input_dir)
    _write_pr_cache(input_dir, month="2026-05", text="{")
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 1
    assert not out_file(out, GITHUB_SUMMARY).exists()
    assert "2026-05" in capsys.readouterr().err


def test_github_notices_follow_pr_commit_and_lookback_order(make_input, tmp_path, capsys):
    """PR の警告・コミットの警告・過去月の不足通知の順を保つ。"""
    input_dir, out, cfg = _github_lines_setup(make_input, tmp_path, lookback=1)
    _write_pr_cache(input_dir, complete=False, entries=[_pr_entry(
        login="outsider", commits=[_commit_entry(author_login="outsider")],
    )])
    assert _run_with(input_dir, out, cfg, "--org", "org-a") == 0
    printed = capsys.readouterr().out
    assert printed.index("2026-06 の収集が完了していません") < printed.index(
        "帰属できなかったコミット 1 件",
    ) < printed.index("前の月のキャッシュが揃っていないため")


# -------------------------------------------------- 人 × 月の表（adoption-people）


def _adoption_config(tmp_path: Path, *, github: dict[str, str] | None = None,
                     lookback: int | None = None, enabled: bool = True,
                     text: str = "") -> str:
    """人 × 月の表を有効にした上書き設定（github で GitHub 分析を有効にする組織を渡す）。"""
    lines = [text] if text else []
    if github:
        lines.append("organizations:")
        for org, github_org in github.items():
            lines += [f"  {org}:", f"    github_org: {github_org}"]
    if lookback is not None:
        lines += ["github:", f"  commit_lookback_months: {lookback}"]
    if enabled:
        lines += ["adoption:", "  enabled: true"]
    path = tmp_path / "adoption-config.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return str(path)


def _adoption_path(out: Path, month: str = "2026-06", org: str = "org-a") -> Path:
    """人 × 月の表の書き込み先（reports/summary/）。"""
    return out / SUMMARY_DIRNAME / ADOPTION_PEOPLE.name(month, org)


def _three_months(make_input) -> Path:
    """3か月分の spend を持つ組織（ann と ben がシートを持ち、ben は 2026-05 に利用なし）。"""
    input_dir = make_input(
        {"2026-04": [spend_row("ann@x.jp", 11.0), spend_row("ben@x.jp", 3.0)],
         "2026-05": [spend_row("ann@x.jp", 22.0),
                     spend_row("ann@x.jp", 6.0, product="Chat")],
         "2026-06": [spend_row("ann@x.jp", 33.0), spend_row("ben@x.jp", 4.0)]},
        members=["ann@x.jp,Premium", "ben@x.jp,Standard", "uma@x.jp,Unassigned"],
        org="org-a",
    )
    _mapping(input_dir, "org-a", ("ann@x.jp,ann-dev", "ben@x.jp,なし"))
    return input_dir


def _ann_pr(month: str, number: int, oid: str) -> dict:
    """ann のその月の PR（コミット1件つき）。"""
    return {
        **_pr_entry(number, login="ann-dev", merged=f"{month}-03T12:00:00Z", commits=[
            _commit_entry(oid, author_login="ann-dev", committed_at=f"{month}-02T00:00:00Z"),
        ]),
        "created_at": f"{month}-01T00:00:00Z",
    }


def test_adoption_is_not_written_by_default(make_input, tmp_path):
    """既定（adoption.enabled を書かない）では summary/ に人 × 月の表を書かない。"""
    input_dir = _make_two_orgs(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, CONFIG, "--org", "org-a") == 0
    assert not (out / "summary").exists()
    assert _run_with(input_dir, out, CONFIG) == 0
    assert not any(p.name.startswith("adoption-") for p in (out / "summary").iterdir())


def test_adoption_does_not_change_the_other_artifacts(make_input, tmp_path):
    """有効にしても、ほかの成果物（github-summary・decision-evidence を含む）はバイト一致。"""
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 1, "a" * 40)])
    github = {"org-a": GH_ORG}
    plain, enabled = tmp_path / "plain", tmp_path / "enabled"
    assert _run_with(input_dir, plain, _adoption_config(tmp_path, github=github,
                                                        enabled=False), "--org", "org-a") == 0
    assert _run_with(input_dir, enabled, _adoption_config(tmp_path, github=github),
                     "--org", "org-a") == 0
    plain_files = {p.name: p.read_bytes() for p in (plain / "org-a" / "2026-06").iterdir()}
    assert {p.name: p.read_bytes()
            for p in (enabled / "org-a" / "2026-06").iterdir()} == plain_files
    assert {DECISION_EVIDENCE.name("2026-06", "org-a"),
            GITHUB_SUMMARY.name("2026-06", "org-a")} <= set(plain_files)
    assert not (plain / "summary").exists()
    assert sorted(p.name for p in (enabled / "summary").iterdir()) == [
        ADOPTION_PEOPLE.name("2026-06", "org-a"), ADOPTION_REPORT.name("2026-06", "org-a"),
        ADOPTION_TEAMS.name("2026-06", "org-a")]


def test_adoption_is_written_for_a_single_org_run(make_input, tmp_path, capsys):
    """有効にした1組織だけの実行で summary/adoption-people-<YYYYMM>-<組織>.csv を書く。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    path = _adoption_path(out)
    assert path.is_file()
    assert f"adoption: {path}（2 名 × 2026-04〜2026-06・6 行）" in capsys.readouterr().out


def test_adoption_warns_once_for_current_unclassified_products(make_input, tmp_path, capsys):
    """adoption を有効にしても対象月の分類の警告だけが一度出る。"""
    input_dir = make_input(
        {"2026-05": [spend_row("alice@x.jp", 10.0, product="Beta Surface")],
         "2026-06": [spend_row("alice@x.jp", 20.0, product="Prototype Console")]},
        members=["alice@x.jp,Standard"], org="org-a",
    )
    out_dir = tmp_path / "reports"
    assert _run_with(input_dir, out_dir, _adoption_config(tmp_path), "--org", "org-a") == 0
    rows = _summary_rows(_adoption_path(out_dir))
    assert {row["month"] for row in rows} == {"2026-05", "2026-06"}
    out = capsys.readouterr().out
    assert out.count(UNCLASSIFIED_WARNING) == 1
    assert f"{UNCLASSIFIED_WARNING}: Prototype Console（1 名）" in out
    assert "Beta Surface" not in out


def test_adoption_rows_of_past_months_match_their_own_runs(make_input, tmp_path):
    """3か月分の行が出て、過去の月の行はその月を対象月にした実行の行と一致する。"""
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, month="2026-05", entries=[_ann_pr("2026-05", 1, "b" * 40)])
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 2, "c" * 40)])
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG})
    latest = tmp_path / "latest"
    assert _run_with(input_dir, latest, config, "--org", "org-a") == 0
    rows = _summary_rows(_adoption_path(latest))
    assert [(r["email"], r["month"]) for r in rows] == [
        ("ann@x.jp", "2026-04"), ("ann@x.jp", "2026-05"), ("ann@x.jp", "2026-06"),
        ("ben@x.jp", "2026-04"), ("ben@x.jp", "2026-05"), ("ben@x.jp", "2026-06"),
    ]
    for month in ("2026-04", "2026-05"):
        own = tmp_path / month
        assert main(["analyze", "--config", config, "--input-dir", str(input_dir),
                     "--output-dir", str(own), "--org", "org-a", "--month", month]) == 0
        own_rows = [r for r in _summary_rows(_adoption_path(own, month))
                    if r["month"] == month]
        assert own_rows == [r for r in rows if r["month"] == month]
    ben_may = next(r for r in rows if (r["email"], r["month"]) == ("ben@x.jp", "2026-05"))
    assert (ben_may["total_demand_usd"], ben_may["code_requests"]) == ("0.00", "0")


def test_adoption_target_month_matches_usage_and_github_summaries(make_input, tmp_path):
    """対象月の行は usage-summary（需要・回数）と github-summary（PR・コミット）と一致する。"""
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, entries=[
        _ann_pr("2026-06", 1, "a" * 40), _ann_pr("2026-06", 2, "b" * 40)])
    out = tmp_path / "reports"
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG}, lookback=0)
    assert _run_with(input_dir, out, config, "--org", "org-a") == 0
    rows = {r["email"]: r for r in _summary_rows(_adoption_path(out)) if r["month"] == "2026-06"}
    usage = {r["email"]: r for r in _summary_rows(out_file(out, USAGE_SUMMARY))}
    for email, row in rows.items():
        for name in ("total_demand_usd", "code_demand_usd", "code_requests"):
            assert row[name] == usage[email][name]
    github = {r["email"]: r for r in _summary_rows(out_file(out, GITHUB_SUMMARY))
              if r["scope"] == "user"}
    ann = rows["ann@x.jp"]
    assert ann["github_data"] == "ok"
    for name in ("merged_pr_count", "lead_time_median_hours", "commit_count",
                 "lines_added_capped", "large_commits"):
        assert ann[name] == github["ann@x.jp"][name]
    assert (ann["merged_pr_count"], ann["commit_count"]) == ("2", "2")
    # ben は「なし」の人なので GitHub の列を持たない
    assert rows["ben@x.jp"]["github_id"] == "none"
    assert rows["ben@x.jp"]["merged_pr_count"] == ""


def _github_states(out: Path) -> dict[str, tuple[str, str, str]]:
    """ann の月 → (github_data, github_cache_complete, commit_count)。"""
    return {
        r["month"]: (r["github_data"], r["github_cache_complete"], r["commit_count"])
        for r in _summary_rows(_adoption_path(out)) if r["email"] == "ann@x.jp"
    }


def test_adoption_blanks_commits_without_the_previous_month(make_input, tmp_path, capsys):
    """直前の月のキャッシュが無い月はコミットの列が空欄で、github-summary には値がある。

    コミットを持たないキャッシュ（schema 1）の月は no_commits、キャッシュの無い月は
    no_cache。参照月数が0なら直前の月を問わず ok。
    """
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, month="2026-04", schema=1, entries=[
        {**_pr_entry(merged="2026-04-03T12:00:00Z"), "created_at": "2026-04-01T00:00:00Z"}])
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 1, "a" * 40)])
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path, github={"org-a": GH_ORG}),
                     "--org", "org-a") == 0
    assert _github_states(out) == {
        "2026-04": ("no_commits", "True", ""),
        "2026-05": ("no_cache", "", ""),
        "2026-06": ("no_previous_month", "True", ""),
    }
    summary = _summary_rows(out_file(out, GITHUB_SUMMARY))
    assert summary[0]["commit_count"] == "1"
    assert "前の月のキャッシュが揃っていないため" in capsys.readouterr().out

    zero = tmp_path / "zero"
    assert _run_with(input_dir, zero, _adoption_config(
        tmp_path, github={"org-a": GH_ORG}, lookback=0), "--org", "org-a") == 0
    assert _github_states(zero)["2026-06"] == ("ok", "True", "1")


def test_adoption_reads_an_incomplete_previous_month(make_input, tmp_path):
    """直前の月が未完了でも読めた扱いで ok、2か月前が無くても ok。

    未完了で直前の月も無い月は no_previous_month で github_cache_complete が False。
    """
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, month="2026-05", complete=False,
                    entries=[_ann_pr("2026-05", 1, "b" * 40)])
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 2, "c" * 40)])
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path, github={"org-a": GH_ORG}),
                     "--org", "org-a") == 0
    assert _github_states(out) == {
        "2026-04": ("no_cache", "", ""),
        "2026-05": ("no_previous_month", "False", ""),
        "2026-06": ("ok", "True", "1"),
    }


def test_adoption_without_github_is_not_configured(make_input, tmp_path):
    """GitHub 分析の無い組織でも書け、github_data は not_configured で GitHub の列は空欄。"""
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 1, "a" * 40)])
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    rows = _summary_rows(_adoption_path(out))
    assert {r["github_data"] for r in rows} == {"not_configured"}
    assert {r["github_id"] for r in rows} == {""}
    assert {r["merged_pr_count"] for r in rows} == {""}


def test_adoption_of_a_nested_org_has_one_row_per_person(make_input, tmp_path):
    """入れ子の組織（2 workspace）では、両方にアカウントを持つ人も1行。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    rows = _summary_rows(_adoption_path(tmp_path / "reports", org="org-x"))
    june = [(r["email"], r["seat"], r["total_demand_usd"]) for r in rows
            if r["month"] == "2026-06"]
    assert june == [("a@x.jp", "premium+premium", "30.00"), ("b@x.jp", "premium", "0.00")]
    assert {r["email"]: r["total_requests"] for r in rows if r["month"] == "2026-06"} == {
        "a@x.jp": "20", "b@x.jp": "0",
    }


def test_adoption_skips_a_past_month_that_cannot_be_analyzed(make_input, tmp_path, capsys):
    """始まっている workspace の spend が欠けた過去の月は飛ばして通知し、残りは書く。"""
    input_dir, config = _nested_ready(
        make_input, tmp_path, second_months=("2026-04", "2026-06"))
    make_input({"2026-04": [spend_row("a@x.jp", 5.0)]}, org="org-x", workspace="main")
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    out = tmp_path / "reports"
    assert out_file(out, REPORT, org="org-x").is_file()
    rows = _summary_rows(_adoption_path(out, org="org-x"))
    assert sorted({r["month"] for r in rows}) == ["2026-04", "2026-06"]
    printed = capsys.readouterr().out
    assert printed.count("adoption-people・adoption-teams は 2026-05 の行を書きません") == 1
    assert "2026-04〜2026-06" in printed


def test_preview_does_not_write_adoption(make_input, tmp_path, capsys):
    """速報では人 × 月の表を書かず、そのことを1行知らせる。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a",
                     "--preview", "--days", "10") == 0
    assert not (out / "summary").exists()
    assert capsys.readouterr().out.count(
        "速報モードでは adoption-people・adoption-teams・adoption-report を書きません") == 1


# ----------------------------------------------- チーム × 月の表（adoption-teams）


def _teams_path(out: Path, month: str = "2026-06", org: str = "org-a") -> Path:
    """チーム × 月の表の書き込み先（reports/summary/）。"""
    return out / SUMMARY_DIRNAME / ADOPTION_TEAMS.name(month, org)


def _teams_org(out: Path, month: str = "2026-06", org: str = "org-a") -> dict[str, str]:
    """チーム × 月の表の、その月の組織全体の行。"""
    return next(r for r in _summary_rows(_teams_path(out, org=org))
                if r["scope"] == "organization" and r["month"] == month)


def _with_departments(input_dir: Path) -> None:
    """`_three_months` の対応表に部署・チームを足す（ann は2部署を兼務、ben は未記入）。"""
    (input_dir / "org-a" / "members-info.csv").write_text(
        "email,部署,チーム,GitHub ID\n"
        "ann@x.jp,架空開発一部; 架空開発二部,Orion-Team,ann-dev\n"
        "ben@x.jp,,,なし\n",
        encoding="utf-8", newline="\n",
    )


def _timed_pr(number: int, hours: int, month: str = "2026-06", login: str = "ann-dev") -> dict:
    """lead time が hours 時間の PR（月の1日に作成）。"""
    merged = dt.datetime.fromisoformat(f"{month}-01T00:00:00+00:00") + dt.timedelta(hours=hours)
    return {**_pr_entry(number, login=login, merged=merged.strftime("%Y-%m-%dT%H:%M:%SZ")),
            "created_at": f"{month}-01T00:00:00Z"}


def test_adoption_teams_is_written_for_a_single_org_run(make_input, tmp_path, capsys):
    """有効にした1組織だけの実行で2つの表を書き、チーム × 月の表の行も出力一覧に出す。"""
    input_dir = _three_months(make_input)
    _with_departments(input_dir)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    people, teams = _adoption_path(out), _teams_path(out)
    assert people.is_file() and teams.is_file()
    printed = capsys.readouterr().out
    assert f"adoption: {people}（2 名 × 2026-04〜2026-06・6 行）" in printed
    # 組織全体・2部署・1チームの4集まり × 3か月
    assert f"adoption-teams: {teams}（4 集まり × 2026-04〜2026-06・12 行）" in printed
    rows = _summary_rows(teams)
    assert [(r["scope"], r["name"]) for r in rows if r["month"] == "2026-06"] == [
        ("organization", ""), ("department", "架空開発一部"), ("department", "架空開発二部"),
        ("team", "Orion-Team")]


def test_adoption_teams_rows_of_past_months_match_their_own_runs(make_input, tmp_path):
    """過去の月の集まりの行は、その月を対象月にした実行の行と一致する（3か月の列を除く）。"""
    input_dir = _three_months(make_input)
    _with_departments(input_dir)
    _write_pr_cache(input_dir, month="2026-05", entries=[_ann_pr("2026-05", 1, "b" * 40)])
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 2, "c" * 40)])
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG})
    latest = tmp_path / "latest"
    assert _run_with(input_dir, latest, config, "--org", "org-a") == 0
    rows = _summary_rows(_teams_path(latest))

    def without_streak(row: dict[str, str]) -> dict[str, str]:
        return {name: value for name, value in row.items() if name != "code_users_3m"}

    for month in ("2026-04", "2026-05"):
        own = tmp_path / month
        assert main(["analyze", "--config", config, "--input-dir", str(input_dir),
                     "--output-dir", str(own), "--org", "org-a", "--month", month]) == 0
        own_rows = [without_streak(r) for r in _summary_rows(_teams_path(own, month))
                    if r["month"] == month]
        assert own_rows == [without_streak(r) for r in rows if r["month"] == month]
        assert own_rows
    assert _teams_org(latest)["code_users_3m"] == "1"   # ben は 2026-05 に使っていない


def test_adoption_teams_matches_the_github_summary(make_input, tmp_path):
    """組織全体の行の PR 数・lead time の中央値と P90 は github-summary の組織全体の行と一致する。

    repository 名・login は CSV に現れない。
    """
    input_dir = _three_months(make_input)
    _write_pr_cache(input_dir, entries=[_timed_pr(1, 2), _timed_pr(2, 5), _timed_pr(3, 40)])
    out = tmp_path / "reports"
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG})
    assert _run_with(input_dir, out, config, "--org", "org-a") == 0
    team = _teams_org(out)
    summary = next(r for r in _summary_rows(out_file(out, GITHUB_SUMMARY))
                   if r["scope"] == "organization")
    assert team["github_people"] == "1"
    for name in ("merged_pr_count", "lead_time_median_hours", "lead_time_p90_hours"):
        assert team[name] == summary[name], name
    assert (team["merged_pr_count"], team["lead_time_median_hours"],
            team["pr_additions_median"]) == ("3", "5.0", "10.0")
    text = _teams_path(out).read_text(encoding="utf-8-sig")
    assert "ann-dev" not in text and "repo-a" not in text


def test_adoption_teams_without_github_people_is_blank(make_input, tmp_path):
    """GitHub の対象の人が0人の月は、チーム × 月の表が空欄で github-summary は0件。"""
    input_dir = _three_months(make_input)
    _mapping(input_dir, "org-a", ("ann@x.jp,なし", "ben@x.jp,なし"))
    _write_pr_cache(input_dir, entries=[_timed_pr(1, 2, login="outside-dev")])
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path, github={"org-a": GH_ORG}),
                     "--org", "org-a") == 0
    team = _teams_org(out)
    assert team["github_people"] == "0"
    assert all(team[name] == "" for name in (
        "merged_pr_count", "pr_additions_median", "lead_time_median_hours",
        "lead_time_p90_hours", "lines_added_capped", "code_demand_usd_of_github_people",
        "cost_per_merged_line_usd"))
    summary = next(r for r in _summary_rows(out_file(out, GITHUB_SUMMARY))
                   if r["scope"] == "organization")
    assert summary["merged_pr_count"] == "0"


def test_adoption_teams_demand_is_rounded_after_adding(make_input, tmp_path):
    """対象月の組織全体の需要の合計は、丸める前の値の和を最後に丸めた値。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    config = _adoption_config(tmp_path)
    assert _run_with(input_dir, out, config, "--org", "org-a") == 0
    result = analyze.analyze_org(input_dir / "org-a", "2026-06", load_config(config), "org-a")
    rows = adoption.person_rows(
        result, adoption.GITHUB_NOT_CONFIGURED, otel=adoption.OTEL_NOT_CONFIGURED,
        outside_org_min_lines=1000,
    )
    expected = sum(row.code_demand_usd for row in rows)
    assert _teams_org(out)["code_demand_usd"] == f"{expected:.2f}"


def test_adoption_teams_without_github_has_blank_github_columns(make_input, tmp_path):
    """GitHub 分析の無い組織でも書け、GitHub の列は空欄。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    rows = _summary_rows(_teams_path(out))
    assert {r["github_data"] for r in rows} == {"not_configured"}
    for name in ("github_cache_complete", "github_people", "merged_pr_count",
                 "lines_added_capped", "cost_per_merged_line_usd"):
        assert {r[name] for r in rows} == {""}, name


def test_adoption_teams_of_a_nested_org_counts_a_person_once(make_input, tmp_path):
    """入れ子の組織（2 workspace）で、2 アカウントの人も集まりに1人として入る。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    team = _teams_org(tmp_path / "reports", org="org-x")
    assert (team["seat_holders"], team["code_users"], team["code_demand_usd"]) == (
        "2", "1", "30.00")
    assert team["any_product_users"] == "1"


def test_adoption_of_a_nested_org_blanks_total_when_a_workspace_count_is_missing(
    make_input, tmp_path,
):
    """別の workspace で回数が正でも、回数に欠けがあれば全製品の回数と人数は空欄。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    chat = spend_row("a@x.jp", 5.0, product="Chat").split(",")
    chat[SPEND_HEADER.split(",").index("Request Count")] = ""
    make_input({"2026-06": [spend_row("a@x.jp", 20.0), ",".join(chat)]},
               org="org-x", workspace="second")
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    out = tmp_path / "reports"
    people = _summary_rows(_adoption_path(out, org="org-x"))
    person = next(r for r in people if (r["email"], r["month"]) == ("a@x.jp", "2026-06"))
    assert (person["code_requests"], person["total_requests"]) == ("20", "")
    team = _teams_org(out, org="org-x")
    assert (team["code_users"], team["any_product_users"]) == ("1", "")


def test_adoption_teams_skips_a_past_month_that_cannot_be_analyzed(
        make_input, tmp_path, capsys):
    """飛ばした過去の月はどちらの表にも行が無く、その月を含む3か月の列が空欄になる。"""
    input_dir, config = _nested_ready(
        make_input, tmp_path, second_months=("2026-04", "2026-06"))
    make_input({"2026-04": [spend_row("a@x.jp", 5.0)]}, org="org-x", workspace="main")
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    out = tmp_path / "reports"
    teams = _summary_rows(_teams_path(out, org="org-x"))
    people = _summary_rows(_adoption_path(out, org="org-x"))
    assert sorted({r["month"] for r in teams}) == ["2026-04", "2026-06"]
    assert sorted({r["month"] for r in people}) == ["2026-04", "2026-06"]
    assert {r["code_users_3m"] for r in teams} == {""}
    assert capsys.readouterr().out.count("は 2026-05 の行を書きません") == 1


def test_preview_writes_neither_adoption_table(make_input, tmp_path, capsys):
    """速報ではチーム × 月の表も書かず、通知は2つの表を指す1行。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a",
                     "--preview", "--days", "10") == 0
    assert not _teams_path(out).exists()
    printed = capsys.readouterr().out
    assert printed.count("adoption-teams") == 1


# ------------------------------------------------- レポート（adoption-report）


def _report_path(out: Path, month: str = "2026-06", org: str = "org-a") -> Path:
    """レポートの書き込み先（reports/summary/）。"""
    return out / SUMMARY_DIRNAME / ADOPTION_REPORT.name(month, org)


def test_adoption_report_is_written_for_a_single_org_run(make_input, tmp_path, capsys):
    """有効にした1組織だけの実行でレポートを書き、出力一覧の2つの表の後に出す。"""
    input_dir = _three_months(make_input)
    _with_departments(input_dir)
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 1, "a" * 40)])
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path, github={"org-a": GH_ORG}),
                     "--org", "org-a") == 0
    path = _report_path(out)
    text = path.read_text(encoding="utf-8")
    assert "<h1>Claude Code の活用と GitHub の成果 — org-a</h1>" in text
    assert "<p>2026-04 〜 2026-06。" in text
    assert '<h2 id="team">チームごとの推移</h2>' in text
    assert '<h2 id="department">部署ごとの推移</h2>' in text
    lines = capsys.readouterr().out.splitlines()
    kinds = [line.split(":")[0].strip() for line in lines if line.startswith("  adoption")]
    assert kinds == ["adoption", "adoption-teams", "adoption-report"]
    assert f"  adoption-report: {path}" in lines


def test_adoption_report_does_not_change_the_two_tables(make_input, tmp_path, monkeypatch):
    """レポートを足しても、2つの表のバイト列は変わらない（レポートを書かない実行と一致）。"""
    input_dir = _three_months(make_input)
    _with_departments(input_dir)
    _write_pr_cache(input_dir, entries=[_ann_pr("2026-06", 1, "a" * 40)])
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG})
    with_report, without = tmp_path / "with", tmp_path / "without"
    assert _run_with(input_dir, with_report, config, "--org", "org-a") == 0
    monkeypatch.setattr(report, "write_adoption_report", lambda *args, **kwargs: None)
    assert _run_with(input_dir, without, config, "--org", "org-a") == 0
    for path in (_adoption_path(without), _teams_path(without)):
        assert (with_report / SUMMARY_DIRNAME / path.name).read_bytes() == path.read_bytes()
    assert _report_path(with_report).is_file()
    assert not _report_path(without).exists()


def test_adoption_report_without_github(make_input, tmp_path):
    """GitHub 分析の無い組織でも書け、GitHub の指標を載せていない旨が出る。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    text = _report_path(out).read_text(encoding="utf-8")
    assert "<h1>Claude Code の活用と成果 — org-a</h1>" in text
    assert "この組織は GitHub 分析の対象ではないので" in text
    assert 'id="scatter"' not in text


def test_adoption_report_of_a_nested_org(make_input, tmp_path):
    """入れ子の組織（2 workspace）でも書ける。"""
    input_dir, config = _nested_ready(make_input, tmp_path)
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    text = _report_path(tmp_path / "reports", org="org-x").read_text(encoding="utf-8")
    assert "<h1>Claude Code の活用と成果 — org-x</h1>" in text


def test_adoption_report_with_a_skipped_past_month(make_input, tmp_path):
    """分析できずに飛ばした過去の月があっても書け、その月を値なしの月として冒頭に出す。"""
    input_dir, config = _nested_ready(
        make_input, tmp_path, second_months=("2026-04", "2026-06"))
    make_input({"2026-04": [spend_row("a@x.jp", 5.0)]}, org="org-x", workspace="main")
    with open(config, "a", encoding="utf-8", newline="\n") as stream:
        stream.write("adoption:\n  enabled: true\n")
    assert _analyze_nested(config, input_dir, tmp_path, "--month", "2026-06") == 0
    text = _report_path(tmp_path / "reports", org="org-x").read_text(encoding="utf-8")
    assert "<p>2026-05 は、入力が欠けていて分析できなかった月です（値はありません）。</p>" in text


def test_preview_does_not_write_adoption_report(make_input, tmp_path):
    """速報ではレポートも書かない。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a",
                     "--preview", "--days", "10") == 0
    assert not _report_path(out).exists()


def _outside_cli_setup(make_input, tmp_path: Path, minimum: int = 1000) -> tuple[Path, str]:
    """各月に加えた行があり、対象の Organization には成果の無い合成入力と設定。"""
    input_dir = _three_months(make_input)
    base = input_dir / "org-a" / "code-analytics"
    base.mkdir(parents=True, exist_ok=True)
    for month in ("2026-04", "2026-05", "2026-06"):
        (base / f"code_{month}.csv").write_text(
            "Email,Lines with CC\nann@x.jp,1000\nben@x.jp,2000\n",
            encoding="utf-8", newline="\n",
        )
        _write_pr_cache(input_dir, month=month, entries=[])
    config = _adoption_config(tmp_path, github={"org-a": GH_ORG}, lookback=0)
    with Path(config).open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"  outside_org_min_lines: {minimum}\n")
    return input_dir, config


def test_outside_org_cli_columns_streaks_and_threshold(make_input, tmp_path):
    """正式分析で管轄外の3列と連続月数を書き、設定の下限を変えると判定が変わる。"""
    input_dir, config = _outside_cli_setup(make_input, tmp_path)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, config, "--org", "org-a") == 0
    rows = _summary_rows(_adoption_path(out))
    ann = [r for r in rows if r["email"] == "ann@x.jp"]
    assert [(r["outside_org"], r["outside_org_months"]) for r in ann] == [
        ("True", "1"), ("True", "2"), ("True", "3")]
    assert all(r["outside_org"] == r["outside_org_months"] == ""
               for r in rows if r["email"] == "ben@x.jp")
    assert _teams_org(out)["outside_org_people"] == "1"
    people_columns = [
        name for name in rows[0] if name != "total_requests" and not name.startswith("otel_")
    ]
    assert people_columns[-2:] == [
        "outside_org", "outside_org_months",
    ]
    team_columns = [
        name for name in _teams_org(out)
        if name != "any_product_users" and not name.startswith("otel_")
    ]
    assert team_columns[-1] == "outside_org_people"
    assert 'class="c z fl"' in _report_path(out).read_text(encoding="utf-8")
    config_path = Path(config)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            "outside_org_min_lines: 1000", "outside_org_min_lines: 1001",
        ),
        encoding="utf-8", newline="\n",
    )
    other = tmp_path / "higher"
    assert _run_with(input_dir, other, config, "--org", "org-a") == 0
    higher = _summary_rows(_adoption_path(other))
    assert all(r["outside_org"] == "False" and r["outside_org_months"] == "0"
               for r in higher if r["email"] == "ann@x.jp")
    for before, after in zip(rows, higher, strict=True):
        assert {k: v for k, v in before.items() if not k.startswith("outside_org")} == {
            k: v for k, v in after.items() if not k.startswith("outside_org")}
    before_teams, after_teams = _summary_rows(_teams_path(out)), _summary_rows(_teams_path(other))
    for before, after in zip(before_teams, after_teams, strict=True):
        assert {k: v for k, v in before.items() if k != "outside_org_people"} == {
            k: v for k, v in after.items() if k != "outside_org_people"}
    assert {p.name: p.read_bytes() for p in (out / "org-a" / "2026-06").iterdir()} == {
        p.name: p.read_bytes() for p in (other / "org-a" / "2026-06").iterdir()}


def test_outside_org_cli_skipped_month_breaks_streak(make_input, tmp_path, monkeypatch, capsys):
    """過去の分析を飛ばした正式分析は、その月を通知し次の該当月を1から数える。"""
    input_dir, config = _outside_cli_setup(make_input, tmp_path)
    original = analyze.analyze_org

    def skip_missing_month(org_input, month, *args, **kwargs):
        """過去の月の入力不足を再現する。"""
        if month == "2026-05":
            raise FileNotFoundError("合成入力の不足")
        return original(org_input, month, *args, **kwargs)

    monkeypatch.setattr(analyze, "analyze_org", skip_missing_month)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, config, "--org", "org-a") == 0
    ann = [r for r in _summary_rows(_adoption_path(out)) if r["email"] == "ann@x.jp"]
    assert [(r["month"], r["outside_org_months"]) for r in ann] == [
        ("2026-04", "1"), ("2026-06", "1"),
    ]
    assert "2026-05 の行を書きません" in capsys.readouterr().out


def test_outside_org_cli_without_github_has_three_blank_columns(make_input, tmp_path):
    """GitHub 分析の無い組織でも2つの表を書き、管轄外の検知の3列は空欄。"""
    input_dir = _three_months(make_input)
    out = tmp_path / "reports"
    assert _run_with(input_dir, out, _adoption_config(tmp_path), "--org", "org-a") == 0
    assert all(r["outside_org"] == r["outside_org_months"] == ""
               for r in _summary_rows(_adoption_path(out)))
    assert all(r["outside_org_people"] == "" for r in _summary_rows(_teams_path(out)))
    text = _report_path(out).read_text(encoding="utf-8")
    assert "うち成果が見えない人" not in text and 'class="outside-org-mark"' not in text


# --- collect --source otel（実機には接続しない） ---


def _otel_cli_config(tmp_path, enabled=True, nested=False):
    """合成の表と UUID で組織単位の OTel 取得を設定する。"""
    entry = {"otel": {"bigquery": {"project": "example-project", "dataset": "claude_code_otel",
                                   "logs_table": "logs"},
                       "organization_ids": ["00000000-0000-4000-8000-000000000001"]}}
    if nested:
        entry["workspaces"] = {"main": {"primary": True}}
    path = tmp_path / "otel-config.yaml"
    path.write_text(yaml.safe_dump({"organizations": {"org-a": entry if enabled else {}}}),
                    encoding="utf-8", newline="\n")
    return str(path)


def _otel_cli(tmp_path, input_dir, *extra, enabled=True, nested=False):
    """OTel CLI の対象月と組織を固定する。"""
    return main(["collect", "--source", "otel", "--org", "org-a", "--month", "2026-10",
                 "--config", _otel_cli_config(tmp_path, enabled, nested),
                 "--input-dir", str(input_dir), *extra])


def _stub_otel_cli(monkeypatch, responses=None):
    """現在日時と bq の3段の応答を固定する。"""
    run, calls = stub(responses)
    monkeypatch.setattr(otel_collect, "run_bq", run)
    monkeypatch.setattr(otel_collect, "_now", lambda: NOW)
    return calls


@pytest.mark.parametrize("extra", [
    ["--month", "2026-10"], ["--org", "org-a"],
    ["--org", "org-a", "--org", "org-b", "--month", "2026-10"],
])
def test_otel_cli_requires_one_org_and_month(extra, capsys):
    """OTel は組織1つと対象月の明示を必須にする。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", "otel", *extra])
    assert exc.value.code == 2
    assert "--source otel では" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [
    ["--profile", "example"], ["--keep-browser"], ["--timeout", "1"],
    ["--import", "example"], ["--setup", "example"], ["--finish-setup", "example"],
    ["--login", "example"], ["--list-orgs", "example"], ["--check-login"],
])
def test_otel_cli_rejects_claude_only_options(extra, capsys):
    """ブラウザ操作のオプションは対象の収集元を示し、終了コード 2 で拒否する。"""
    with pytest.raises(SystemExit) as exc:
        main(["collect", "--source", "otel", "--org", "org-a", "--month", "2026-10", *extra])
    assert exc.value.code == 2
    source = (
        "claude か receipt" if extra[0] in {"--profile", "--keep-browser", "--timeout"} else "claude"
    )
    assert f"{extra[0]} は --source {source} でだけ使えます" in capsys.readouterr().err


def test_otel_cli_disabled_org(make_input, tmp_path, monkeypatch, capsys):
    """OTel を設定していない組織では呼び出さず、設定の案内で止まる。"""
    input_dir = _clean_org(make_input)
    calls = _stub_otel_cli(monkeypatch)
    assert _otel_cli(tmp_path, input_dir, enabled=False) == 1
    err = capsys.readouterr().err
    assert "組織 org-a は OpenTelemetry の取得が有効ではありません" in err
    assert "organizations.org-a.otel" in err
    assert calls == []


@pytest.mark.parametrize("nested", [False, True])
def test_otel_cli_collection_output(make_input, tmp_path, monkeypatch, capsys, nested):
    """平坦・入れ子レイアウトとも組織直下に保存し、件数を表示する。"""
    input_dir = _clean_org(make_input)
    if nested:
        spend = input_dir / "org-a" / "spend"
        main_dir = input_dir / "org-a" / "main"
        main_dir.mkdir()
        spend.rename(main_dir / "spend")
    calls = _stub_otel_cli(monkeypatch)
    assert _otel_cli(tmp_path, input_dir, nested=nested) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert "org-a 2026-10: 表の定義を確認しました\n" in out
    assert "読み取り量の見積もり 327.8 MiB（上限 1.9 GiB）" in out
    assert "2 人・イベントの行 10 件・セッションの行 2 件" in out
    path = input_dir / "org-a" / "otel-cache" / "otel-2026-10.json"
    assert str(path) in out and path.is_file()
    assert "organization.id が空 3 件・別の組織 5 件・メールアドレスが空 2 件" in out
    assert len(calls) == 3


def test_otel_cli_dry_run_output(make_input, tmp_path, monkeypatch, capsys):
    """dry-run は属性の欠落と見積もりを表示するだけで取得・保存しない。"""
    input_dir = _clean_org(make_input)
    schema = json.loads(fixture("schema.json"))
    labels = next(field for field in schema if field["name"] == "labels")
    labels["fields"] = [field for field in labels["fields"]
                        if field["name"] not in ("tool_source", "permission_mode")]
    calls = _stub_otel_cli(monkeypatch, [reply(schema),
                                       otel_collect.BqResult(stdout=fixture("dry-run.json"))])
    assert _otel_cli(tmp_path, input_dir, "--dry-run") == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert "（表に無い属性: permission_mode, tool_source）" in out
    assert "327.8 MiB（上限 1.9 GiB）" in out
    assert "（--dry-run のため取得していません）" in out
    assert len(calls) == 2
    assert not (input_dir / "org-a" / "otel-cache").exists()


@pytest.mark.parametrize("dry", [False, True])
def test_otel_cli_failure_output(make_input, tmp_path, monkeypatch, capsys, dry):
    """取得の失敗は標準エラーと終了コード1に写す。"""
    input_dir = _clean_org(make_input)
    calls = _stub_otel_cli(monkeypatch, [otel_collect.BqResult(failure=otel_collect.TIMEOUT)])
    assert _otel_cli(tmp_path, input_dir, *(["--dry-run"] if dry else [])) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "bq の応答がありません" in err
    assert len(calls) == 1


def test_otel_cli_excluded_only_warning(make_input, tmp_path, monkeypatch, capsys):
    """対象イベントが無く除外だけがある場合は成功のまま設定確認を案内する。"""
    input_dir = _clean_org(make_input)
    rows = result_rows()[10:14]
    rows[-1]["count"] = "10"
    _stub_otel_cli(monkeypatch, [otel_collect.BqResult(stdout=fixture("schema.json")),
                                otel_collect.BqResult(stdout=fixture("dry-run.json")),
                                reply(renumber(rows))])
    assert _otel_cli(tmp_path, input_dir) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert "集計したイベントがありません。organization_ids と、" in out
    assert "利用者のメールアドレスの属性を確かめてください" in out


@pytest.mark.parametrize(("value", "expected"), [
    (0, "0.0 MiB"), (343675820, "327.8 MiB"), (2_000_000_000, "1.9 GiB"),
    (1024 ** 3, "1.0 GiB"), (1024 ** 3 - 1, "1024.0 MiB"),
    ((1024 ** 3) * 10 ** 400, f"{10 ** 400}.0 GiB"),
])
def test_otel_byte_size(value, expected):
    """単位の境界と大きな上限も小数1桁で表示する。"""
    assert _byte_size(value) == expected


# --- doctor の OpenTelemetry の検査 ---


@pytest.fixture
def otel_doctor(tmp_path, monkeypatch):
    """合成の取得元を設定し、網羅率の検査中に bq へ出ないことも確かめる。"""
    monkeypatch.setattr(otel_collect, "run_bq", _unexpected_otel_call)

    def run(input_dir, *extra, enabled=True, nested=False):
        path = Path(_otel_cli_config(tmp_path, enabled=enabled, nested=nested))
        if nested:
            config = yaml.safe_load(path.read_text(encoding="utf-8"))
            config["organizations"]["org-a"]["workspaces"]["second"] = {}
            path.write_text(yaml.safe_dump(config), encoding="utf-8", newline="\n")
        return _doctor_with(str(path), input_dir, "--org", "org-a", "--month", "2026-10", *extra)

    return run


def _otel_doctor_input(make_input, output=200000, *, workspace=None, month="2026-10"):
    """対象の出力トークンを指定した spend と同じ月の members を置く。"""
    email = "alice@example.com"
    return make_input({month: [_coverage_spend_row(email, output)]},
                      members=[f"{email},Premium"], members_month=month,
                      org="org-a", workspace=workspace)


def test_doctor_does_not_inspect_otel_without_the_config(
    make_input, otel_doctor, monkeypatch, capsys,
):
    """未設定の組織は検査を呼ばず、キャッシュの有無で出力が変わらない。"""
    input_dir = _otel_doctor_input(make_input)
    monkeypatch.setattr(data_quality, "inspect_otel", _unexpected_otel_call)

    assert otel_doctor(input_dir, "--format", "json", enabled=False) == 0
    before = capsys.readouterr()
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))
    assert otel_doctor(input_dir, "--format", "json", enabled=False) == 0
    after = capsys.readouterr()
    assert after == before
    assert not any(issue["code"].startswith("OTEL_") for issue in json.loads(after.out))


def test_doctor_reports_otel_warning_in_org_text_and_json(make_input, otel_doctor, capsys):
    """割合の警告を組織の節と JSON に出し、警告だけなら終了コードは 0。"""
    input_dir = _otel_doctor_input(make_input)
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))

    assert otel_doctor(input_dir) == 0
    captured = capsys.readouterr()
    section = captured.out.split("=== org-a 2026-10 入力検査 ===")[1]
    assert "[warning] OTEL_COVERAGE_LOW: " in section

    assert otel_doctor(input_dir, "--format", "json") == 0
    issue, = json.loads(capsys.readouterr().out)
    assert (issue["code"], issue["severity"]) == ("OTEL_COVERAGE_LOW", "warning")
    assert issue["scope"]["org"] == "org-a"
    assert issue["scope"]["month"] == "2026-10"
    assert issue["scope"]["ratios"] == [0.5]


def test_doctor_otel_has_no_warning_for_uncached_month(make_input, otel_doctor, capsys):
    """有効にした組織でも、対象月のキャッシュが無ければ OpenTelemetry の issue は出ない。"""
    input_dir = _otel_doctor_input(make_input)
    assert otel_doctor(input_dir, "--format", "json") == 0
    assert not any(issue["code"].startswith("OTEL_")
                   for issue in json.loads(capsys.readouterr().out))


def test_doctor_otel_combines_started_workspaces(make_input, otel_doctor, capsys):
    """同じ人の workspace ごとの出力を足して、組織の警告へ写す。"""
    input_dir = _otel_doctor_input(make_input, 100000, workspace="main")
    _otel_doctor_input(make_input, 100000, workspace="second")
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))

    assert otel_doctor(input_dir, "--format", "json", nested=True) == 0
    issue, = [issue for issue in json.loads(capsys.readouterr().out)
              if issue["code"] == "OTEL_COVERAGE_LOW"]
    assert issue["scope"]["ratios"] == [0.5]
    assert "workspace" not in issue["scope"]


def test_doctor_otel_skips_organization_with_workspace_mismatch(
    make_input, otel_doctor, monkeypatch, capsys,
):
    """設定にある workspace が欠けていれば、残りの spend だけで比を計算しない。"""
    input_dir = _otel_doctor_input(make_input, workspace="main")
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))
    monkeypatch.setattr(data_quality, "inspect_otel", _unexpected_otel_call)

    assert otel_doctor(input_dir, "--format", "json", nested=True) == 1
    codes = {issue["code"] for issue in json.loads(capsys.readouterr().out)}
    assert "WORKSPACE_CONFIG_MISMATCH" in codes
    assert not any(code.startswith("OTEL_") for code in codes)


def test_doctor_otel_ignores_unstarted_workspace(make_input, otel_doctor, capsys):
    """対象月より後に始まる workspace を除き、残りの spend で検査する。"""
    input_dir = _otel_doctor_input(make_input, workspace="main")
    _otel_doctor_input(make_input, workspace="second", month="2026-11")
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))

    assert otel_doctor(input_dir, "--format", "json", nested=True) == 0
    issues = {issue["code"]: issue for issue in json.loads(capsys.readouterr().out)}
    assert issues["MISSING_SPEND"]["scope"]["workspace"] == "second"
    assert issues["OTEL_COVERAGE_LOW"]["scope"]["ratios"] == [0.5]


def test_doctor_otel_passes_workspace_with_uncertain_start(
    make_input, otel_doctor, monkeypatch, capsys,
):
    """開始を確認できなかった workspace も網羅率の検査に渡す。"""
    input_dir = _otel_doctor_input(make_input, workspace="main")
    _otel_doctor_input(make_input, workspace="second")
    original_started = ingest.workspace_started
    original_spend = ingest.load_spend

    def workspace_started(directory, month):
        if directory.name == "second":
            raise ValueError("spend の期間が不明")
        return original_started(directory, month)

    def load_spend(directory, *args, **kwargs):
        if directory.name == "second":
            raise ValueError("spend の期間が不明")
        return original_spend(directory, *args, **kwargs)

    monkeypatch.setattr(ingest, "workspace_started", workspace_started)
    monkeypatch.setattr(ingest, "load_spend", load_spend)
    _write_coverage_cache(input_dir / "org-a", _api_request("alice@example.com", 100000))

    assert otel_doctor(input_dir, "--format", "json", nested=True) == 1
    codes = {issue["code"] for issue in json.loads(capsys.readouterr().out)}
    assert "MISSING_SPEND" in codes
    assert not any(code.startswith("OTEL_") for code in codes)


# --- 正式分析での OpenTelemetry の列と通知 ---


@pytest.fixture
def adoption_otel_config(tmp_path, monkeypatch):
    """合成の取得元と adoption の設定を作り、分析や検査で bq を呼ばないことも確かめる。"""
    monkeypatch.setattr(otel_collect, "run_bq", _unexpected_otel_call)

    def config(*, enabled=True, nested=False, github=False, adoption_enabled=True):
        path = Path(_otel_cli_config(tmp_path, enabled=enabled, nested=nested))
        settings = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry = settings["organizations"]["org-a"]
        if nested:
            entry["workspaces"]["second"] = {"fixed_seat": "premium"}
        if github:
            entry["github_org"] = GH_ORG
        settings["adoption"] = {"enabled": adoption_enabled}
        path.write_text(yaml.safe_dump(settings), encoding="utf-8", newline="\n")
        return str(path)

    return config


def _adoption_otel_cache(input_dir, month="2026-10", *, output=200000, damaged=False):
    """月を指定し、実際の書き込み経路で合成キャッシュを置く。"""
    org = input_dir / "org-a"
    row = replace(_api_request("alice@example.com", output), date=f"{month}-01")
    cache = otel_collect.OtelCache(
        "org-a", month, otel_collect.TableLocation("example-project", "claude_code_otel", "logs"),
        ("00000000-0000-4000-8000-000000000001",), row.count,
        tuple((key, 0) for key in otel_collect.EXCLUDED_KINDS), (), 100,
        NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), (row,), (),
    )
    path = otel_collect.otel_cache_path(org / otel_collect.OTEL_CACHE_DIRNAME, month)
    otel_collect._write_cache(path, cache)
    if damaged:
        path.write_text("{", encoding="utf-8", newline="\n")
    return path


def _run_adoption_otel(input_dir, out, config, *extra):
    """org-a の 2026-10 の分析を実行する。"""
    return _run_with(input_dir, out, config, "--org", "org-a", "--month", "2026-10", *extra)


def _adoption_otel_rows(out):
    """人 × 月とチーム × 月の表を読み戻す。"""
    return (
        _summary_rows(_adoption_path(out, "2026-10")),
        _summary_rows(_teams_path(out, "2026-10")),
    )


def _adoption_otel_notices(printed):
    """表についての通知を表示順で読む。"""
    return [
        line.removeprefix("  ! ") for line in printed.splitlines()
        if line.startswith("  ! ") and (
            "adoption-people・adoption-teams" in line
            or line.startswith("  ! OpenTelemetry に届いている割合")
        )
    ]


def _assert_otel_blank(row, state):
    """月の状態のほかの OpenTelemetry の列が全部空欄かを確かめる。"""
    assert row["otel_data"] == state
    assert all(value == "" for name, value in row.items()
               if name.startswith("otel_") and name != "otel_data")


def _missing_otel_notice(month):
    """対象月のキャッシュが無い場合の通知の期待値。"""
    return (
        f"{month} の OpenTelemetry のキャッシュが無いため、"
        "adoption-people・adoption-teams の OpenTelemetry の値は空欄です"
        f"（`collect --org org-a --source otel --month {month}` で取得してから分析し直すと入ります）"
    )


def _unreadable_otel_notice(month):
    """壊れた JSON を読めない場合の通知の期待値。"""
    cache_path = str(Path(otel_collect.OTEL_CACHE_DIRNAME, f"otel-{month}.json"))
    return (
        f"{month} の OpenTelemetry のキャッシュを読めないため、"
        "adoption-people・adoption-teams の OpenTelemetry の値は空欄です: "
        f"{cache_path}: キャッシュを読めません"
        "（Expecting property name enclosed in double quotes: line 1 column 2 (char 1)）。"
        "collect --source otel で取り直してください"
    )


def _excluded_otel_notice(months):
    """網羅率で空欄にした人がいる場合の通知の期待値。"""
    return (
        "OpenTelemetry に届いている割合が低い・届いていない・確かめられない人の、"
        f"OpenTelemetry の件数の列を空欄にしました（{months}）。"
        "誰かは adoption-people の otel_coverage の列で読めます。"
        "理由と割合の例は `doctor --org org-a --month <月>` で確かめられます"
    )


def test_adoption_otel_not_configured_ignores_cache(
    make_input, tmp_path, adoption_otel_config, monkeypatch, capsys,
):
    """OTel が未設定ならキャッシュを読まず、両表に状態と空欄を書き、通知を出さない。"""
    input_dir = _otel_doctor_input(make_input)
    config = adoption_otel_config(enabled=False)
    monkeypatch.setattr(data_quality, "otel_month_check", _unexpected_otel_call)
    before, after = tmp_path / "before", tmp_path / "after"
    assert _run_adoption_otel(input_dir, before, config) == 0
    assert _adoption_otel_notices(capsys.readouterr().out) == []
    _adoption_otel_cache(input_dir, damaged=True)
    assert _run_adoption_otel(input_dir, after, config) == 0
    assert _adoption_otel_notices(capsys.readouterr().out) == []
    for kind in (_adoption_path, _teams_path):
        assert kind(before, "2026-10").read_bytes() == kind(after, "2026-10").read_bytes()
    for rows in _adoption_otel_rows(after):
        assert rows
        for row in rows:
            _assert_otel_blank(row, "not_configured")


def test_adoption_report_without_otel_is_independent_of_the_cache(
    make_input, tmp_path, adoption_otel_config,
):
    """未設定の組織は、同じ月のキャッシュを置いてもレポートがバイト一致する。"""
    input_dir = _otel_doctor_input(make_input)
    config = adoption_otel_config(enabled=False)
    before, after = tmp_path / "before", tmp_path / "after"
    assert _run_adoption_otel(input_dir, before, config) == 0
    _adoption_otel_cache(input_dir)
    assert _run_adoption_otel(input_dir, after, config) == 0
    expected = _report_path(before, "2026-10").read_bytes()
    assert _report_path(after, "2026-10").read_bytes() == expected


def test_adoption_report_otel_values_can_be_checked_from_the_two_tables(
    make_input, tmp_path, adoption_otel_config,
):
    """正式分析の11行と3つの図を2つの表で検算でき、区分の外の名前は載らない。"""
    input_dir = _otel_doctor_input(make_input)
    email = "alice@example.com"
    request = _api_request(email, 200000)
    custom = replace(
        request, date="2026-10-02", output_tokens=0,
        attrs=tuple(sorted(dict(request.attrs, origin="subagent_custom", skill=True).items())),
    )
    terminal = (("terminal", "interactive"),)
    prompt = otel_collect.EventRow(
        email, request.date, "user_prompt", (("command_source", "custom"), *terminal), 4,
    )
    decision = otel_collect.EventRow(
        email, request.date, "tool_decision",
        (("decision", "accept"), ("permission_mode", "default"), ("source", "config"),
         *terminal, ("tool", "mcp")), 3,
    )
    asked = replace(
        decision, attrs=tuple(sorted(dict(decision.attrs, source="user_temporary").items())),
        count=1,
    )
    event_names = ("synthetic_skill_name", "synthetic_agent_name",
                   "synthetic_mcp_name", "synthetic_command_name")
    extra_events = [
        otel_collect.EventRow(email, request.date, name, terminal, 1) for name in event_names
    ]
    _write_coverage_cache(input_dir / "org-a", request, custom, prompt, decision, asked,
                          *extra_events)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, adoption_otel_config()) == 0
    (person,), (team,) = _adoption_otel_rows(out)
    assert person["otel_coverage"] == "ok"
    assert int(person["code_requests"]) > 0
    html = _report_path(out, "2026-10").read_text(encoding="utf-8")

    for label, value in (
        ("使い方が見える人（OpenTelemetry）", "1 人"),
        ("届きが悪く除いた人", "0 人"),
        ("使った日数（中央値）", "2 日"),
        ("指示の回数（中央値）", "4"),
    ):
        assert f'<td class="m">{label}</td><td>{value}</td>' in html

    for label, numerator, denominator, fmt in (
        ("1 回の指示あたりのリクエスト", "requests", "prompts", ".1f"),
        ("その場で確認した割合", "interactive_decisions_asked", "interactive_decisions", ".1%"),
        ("サブエージェント経由の割合", "subagent_requests", "requests", ".0%"),
    ):
        numerator, denominator = f"otel_{numerator}", f"otel_{denominator}"
        assert (team[numerator], team[denominator]) == (person[numerator], person[denominator])
        ratio = int(team[numerator]) / int(team[denominator])
        assert f'<td class="m">{label}</td><td>{ratio:{fmt}}</td>' in html

    assert team["otel_users"] == "1"
    for label, feature, count in (
        ("自作のサブエージェントを使った人の割合", "custom_subagent", "custom_subagent_requests"),
        ("スキルを使った人の割合", "skill", "skill_requests"),
        ("MCP を使った人の割合", "mcp", "mcp_decisions"),
        ("自作のコマンドを使った人の割合", "custom_command", "custom_command_prompts"),
    ):
        users = int(team[f"otel_{feature}_users"])
        assert users == (1 if int(person[f"otel_{count}"]) > 0 else 0)
        ratio = users / int(team["otel_users"])
        assert f'<td class="m">{label}</td><td>{ratio:.0%}</td>' in html

    for title, value in (
        ("その場で確認した割合（%）", "25.0%"),
        ("サブエージェント経由の割合（%）", "50%"),
        ("自作のサブエージェントを使った人（%）", "100%"),
    ):
        chart = html.split(f"<h3>{title}</h3>", 1)[1].split("</svg>", 1)[0]
        assert f"<title>2026-10: {value}</title>" in chart
    assert '<p class="note">OpenTelemetry の行。' in html
    assert all(name not in html for name in event_names)


@pytest.mark.parametrize(("state", "notice"), [
    ("no_cache", _missing_otel_notice("2026-10")),
    ("unreadable", _unreadable_otel_notice("2026-10")),
])
def test_adoption_otel_target_month_cache_status_and_notice(
    make_input, tmp_path, adoption_otel_config, capsys, state, notice,
):
    """全月の対象月は、キャッシュの不在と読み取り失敗を区別して通知し、分析を完了する。"""
    input_dir = _otel_doctor_input(make_input, month="2026-09")
    _otel_doctor_input(make_input)
    _adoption_otel_cache(input_dir, "2026-09")
    if state == "unreadable":
        _adoption_otel_cache(input_dir, damaged=True)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, adoption_otel_config()) == 0
    assert out_file(out, REPORT, month="2026-10").is_file()
    assert _report_path(out, "2026-10").is_file()
    for rows in _adoption_otel_rows(out):
        assert [(row["month"], row["otel_data"]) for row in rows] == [
            ("2026-09", "ok"), ("2026-10", state),
        ]
        assert rows[0]["otel_requests"] == "3"
        _assert_otel_blank(rows[1], state)
    assert _adoption_otel_notices(capsys.readouterr().out) == [notice]


def test_adoption_otel_missing_past_cache_has_no_notice(
    make_input, tmp_path, adoption_otel_config, capsys,
):
    """過去月のキャッシュが無い場合は、空欄を書くが取得の案内は出さない。"""
    input_dir = _otel_doctor_input(make_input, month="2026-09")
    _otel_doctor_input(make_input)
    _adoption_otel_cache(input_dir)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, adoption_otel_config()) == 0
    for rows in _adoption_otel_rows(out):
        assert [(row["month"], row["otel_data"]) for row in rows] == [
            ("2026-09", "no_cache"), ("2026-10", "ok"),
        ]
        _assert_otel_blank(rows[0], "no_cache")
        assert rows[1]["otel_requests"] == "3"
    assert _adoption_otel_notices(capsys.readouterr().out) == []


@pytest.mark.parametrize(("name", "spend_complete"), [
    ("spend-2026-10-01-to-2026-10-15.csv", "False"),
    ("spend-2026-10-15.csv", "True"),
])
def test_adoption_otel_unconfirmed_spend_precedes_cache(
    make_input, tmp_path, adoption_otel_config, monkeypatch, capsys, name, spend_complete,
):
    """部分月と単日の日付の命名では、壊れたキャッシュに触れず、OTel の通知も出さない。"""
    input_dir = _otel_doctor_input(make_input)
    spend = input_dir / "org-a" / "spend" / "spend_2026-10.csv"
    spend.rename(spend.with_name(name))
    _adoption_otel_cache(input_dir, damaged=True)
    monkeypatch.setattr(otel_collect, "load_otel_cache", _unexpected_otel_call)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, adoption_otel_config()) == 0
    for rows in _adoption_otel_rows(out):
        row, = rows
        assert row["spend_complete"] == spend_complete
        _assert_otel_blank(row, "spend_unconfirmed")
    assert _adoption_otel_notices(capsys.readouterr().out) == []


def test_adoption_otel_notices_follow_skipped_month_in_design_order(
    make_input, tmp_path, adoption_otel_config, monkeypatch, capsys,
):
    """飛ばした月の後に、対象月の不在、破損の月、除いた人数の順で通知する。"""
    months = ("2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10")
    for month in months:
        input_dir = _otel_doctor_input(make_input, month=month)
    for month in ("2026-05", "2026-07", "2026-09"):
        _adoption_otel_cache(input_dir, month, damaged=True)
    for month in ("2026-06", "2026-08"):
        _adoption_otel_cache(input_dir, month, output=100000)
    original = analyze.analyze_org
    read_cache = otel_collect.load_otel_cache

    def skip_one_month(directory, month, *args, **kwargs):
        if month == "2026-05":
            raise FileNotFoundError("spend がありません")
        return original(directory, month, *args, **kwargs)

    def read_analyzed_months_only(directory, month, *args):
        assert month != "2026-05"
        return read_cache(directory, month, *args)

    monkeypatch.setattr(analyze, "analyze_org", skip_one_month)
    monkeypatch.setattr(otel_collect, "load_otel_cache", read_analyzed_months_only)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, adoption_otel_config()) == 0
    for rows in _adoption_otel_rows(out):
        assert sorted({row["month"] for row in rows}) == list(months[1:])
    assert _adoption_otel_notices(capsys.readouterr().out) == [
        ("adoption-people・adoption-teams は 2026-05 の行を書きません"
         "（2026-05 を対象月として分析できないため: spend がありません）"),
        _missing_otel_notice("2026-10"),
        _unreadable_otel_notice("2026-07"),
        _unreadable_otel_notice("2026-09"),
        _excluded_otel_notice("2026-06: 1 名・2026-08: 1 名"),
    ]


@pytest.mark.parametrize("absent", [(), ("output_tokens",)], ids=["mixed", "unknown"])
def test_adoption_otel_coverage_agrees_with_doctor(
    make_input, tmp_path, adoption_otel_config, capsys, absent,
):
    """doctor と同じ網羅率を列に残し、届きが悪い人を件数と集まりから除く。"""
    alice, bob, carol, dan, eve = (f"{name}@example.com"
                                  for name in ("alice", "bob", "carol", "dan", "eve"))
    input_dir = make_input(
        {"2026-10": [_coverage_spend_row(email, output) for email, output in (
            (alice, 200000), (bob, 200000), (carol, 200000), (dan, 1000),
        )]},
        members=[f"{email},Premium" for email in (alice, bob, carol, dan, eve)],
        members_month="2026-10", org="org-a",
    )
    org = input_dir / "org-a"
    _write_coverage_cache(org, _api_request(alice, 100000), _api_request(carol, 200000),
                          absent=absent)
    out = tmp_path / "reports"
    config = adoption_otel_config()
    assert _run_adoption_otel(input_dir, out, config) == 0
    people, (team,) = _adoption_otel_rows(out)
    printed = capsys.readouterr().out

    assert team["otel_users"] == ("0" if absent else "1")
    assert team["otel_requests"] == ("" if absent else "3")
    assert team["otel_excluded_people"] == ("4" if absent else "2")
    cfg = load_config(config)
    target = otel_collect.gated_orgs(cfg)["org-a"]
    checked = data_quality.otel_month_check(org, "2026-10", cfg, "org-a", target, [org])
    known = {user.email: user.status.value for user in checked.coverage.users}
    expected = (
        dict.fromkeys((alice, bob, carol, dan), "unknown") if absent else
        {alice: "low", bob: "missing", carol: "ok", dan: "not_judged"}
    )
    expected[eve] = "not_judged"
    assert {row["email"]: row["otel_coverage"] for row in people} == {
        email: known.get(email, "not_judged") for email in expected
    } == expected
    expected_requests = {
        alice: "", bob: "", carol: "" if absent else "3", dan: "" if absent else "0", eve: "0",
    }
    for row in people:
        assert row["otel_data"] == "ok"
        assert row["otel_requests"] == expected_requests[row["email"]]
        if expected[row["email"]] in ("low", "missing", "unknown"):
            assert all(value == "" for field, value in row.items() if field.startswith("otel_")
                       and field not in ("otel_data", "otel_coverage"))
    assert _adoption_otel_notices(printed) == [
        _excluded_otel_notice("2026-10: 4 名" if absent else "2026-10: 2 名"),
    ]

    assert _doctor_with(config, input_dir, "--org", "org-a", "--month", "2026-10",
                        "--format", "json") == 0
    issues = json.loads(capsys.readouterr().out)
    by_code = {issue["code"]: issue for issue in issues if issue["code"].startswith("OTEL_")}
    if absent:
        assert set(by_code) == {"OTEL_COVERAGE_UNAVAILABLE"}
    else:
        assert set(by_code) == {"OTEL_COVERAGE_LOW", "OTEL_USER_MISSING"}
        assert alice in by_code["OTEL_COVERAGE_LOW"]["message"]
        assert bob in by_code["OTEL_USER_MISSING"]["message"]


def test_adoption_otel_checks_all_analyzed_workspaces(
    make_input, tmp_path, adoption_otel_config, capsys,
):
    """複数 workspace の spend を合算し、需要0として続けた月は判定を保留する。"""
    _otel_doctor_input(make_input, 100000, workspace="main", month="2026-09")
    _otel_doctor_input(make_input, 100000, workspace="second", month="2026-09")
    input_dir = _otel_doctor_input(make_input, 100000, workspace="main")
    _otel_doctor_input(make_input, 100000, workspace="second")
    _adoption_otel_cache(input_dir, output=100000)
    config = adoption_otel_config(nested=True)
    out = tmp_path / "reports"
    assert _run_adoption_otel(input_dir, out, config) == 0
    people, teams = _adoption_otel_rows(out)
    assert people[-1]["otel_coverage"] == "low"
    assert teams[-1]["otel_excluded_people"] == "1"
    assert _adoption_otel_notices(capsys.readouterr().out) == [
        _excluded_otel_notice("2026-10: 1 名"),
    ]

    spend = input_dir / "org-a" / "second" / "spend" / "spend_2026-10.csv"
    spend.rename(spend.with_suffix(".bak"))
    out = tmp_path / "demand-zero"
    assert _run_adoption_otel(input_dir, out, config, "--allow-missing-workspace", "second") == 0
    for rows in _adoption_otel_rows(out):
        assert rows[-1]["spend_complete"] == "True"
        _assert_otel_blank(rows[-1], "spend_unconfirmed")
    assert _adoption_otel_notices(capsys.readouterr().out) == []


@pytest.mark.parametrize("preview", [False, True])
def test_adoption_otel_does_not_read_cache_without_formal_adoption_output(
    make_input, tmp_path, adoption_otel_config, monkeypatch, capsys, preview,
):
    """速報と adoption 無効の正式分析はキャッシュに触れない。"""
    input_dir = _otel_doctor_input(make_input)
    _adoption_otel_cache(input_dir, damaged=True)
    monkeypatch.setattr(otel_collect, "load_otel_cache", _unexpected_otel_call)
    out = tmp_path / "reports"
    extra = ("--preview", "--days", "10") if preview else ()
    assert _run_adoption_otel(
        input_dir, out, adoption_otel_config(adoption_enabled=preview), *extra,
    ) == 0
    assert not _adoption_path(out, "2026-10").exists()
    assert not _teams_path(out, "2026-10").exists()
    assert _adoption_otel_notices(capsys.readouterr().out) == []


def test_adoption_otel_preserves_other_artifacts_and_existing_columns(
    make_input, tmp_path, adoption_otel_config,
):
    """既存列と他の成果物の一致、および未設定時のレポートの一致を確かめる。"""
    input_dir = _otel_doctor_input(make_input)
    _mapping(input_dir, "org-a", ("alice@example.com,alice-dev",))
    _write_pr_cache(input_dir, month="2026-10", entries=[
        _timed_pr(1, 5, month="2026-10", login="alice-dev"),
    ])
    kinds = (REPORT, DETAILS, DASHBOARD, RECOMMENDATIONS, USAGE_SUMMARY, DECISION_EVIDENCE,
             GITHUB_SUMMARY)

    def contents(out):
        paths = [out_file(out, kind, month="2026-10") for kind in kinds]
        return [path.read_bytes() for path in paths]

    def existing_columns(out):
        return [
            [[(key, value) for key, value in row.items() if not key.startswith("otel_")]
             for row in rows]
            for rows in _adoption_otel_rows(out)
        ]

    before = tmp_path / "before"
    assert _run_adoption_otel(
        input_dir, before, adoption_otel_config(enabled=False, github=True),
    ) == 0
    expected_bytes, expected_columns = contents(before), existing_columns(before)
    expected_report = _report_path(before, "2026-10").read_bytes()
    for has_cache in (False, True):
        if has_cache:
            _adoption_otel_cache(input_dir, output=100000)
        for enabled in (False, True):
            out = tmp_path / f"enabled-{enabled}-cache-{has_cache}"
            assert _run_adoption_otel(
                input_dir, out, adoption_otel_config(enabled=enabled, github=True),
            ) == 0
            assert contents(out) == expected_bytes
            assert existing_columns(out) == expected_columns
            if not enabled:
                assert _report_path(out, "2026-10").read_bytes() == expected_report


# --- collect --source receipt の実行 ---


def _receipt_download(filename=RECEIPT_FILENAME, date=RECEIPT_DATE, **fields):
    """偽の拡張機能が保存した領収書の合成記録。"""
    return {"date": date, "ok": True, "filename": filename, **fields}


def _receipt_failure(reason, date=RECEIPT_DATE):
    """偽の拡張機能が取得できなかった領収書の合成記録。"""
    return {"date": date, "ok": False, "reason": reason}


def _receipt_space(*items, rows=24):
    """請求書の表を読み取れたスペースの合成記録。"""
    return {"ok": True, "rows": rows, "receipts": list(items)}


def _receipt_permission(env, profile, permission):
    """領収書の許可だけを消すか、指定された値に差し替える。"""
    path = claude_export.profile_preferences_path(env.profiles, profile)
    prefs = claude_export.read_preferences(path)
    downloads = prefs["profile"]["content_settings"]["exceptions"]["automatic_downloads"]
    pattern = claude_export.RECEIPT_DOWNLOAD_PATTERN
    if permission is None:
        downloads.pop(pattern)
    else:
        downloads[pattern] = permission
    _write_raw_preferences(env.profiles / profile, prefs)


@pytest.fixture
def receipt_env(receipt_cli, tmp_path, monkeypatch):
    """領収書の許可まで設定した 2 プロファイルと、時計と保存先を用意する。"""
    env = _fake_claude_env(tmp_path, monkeypatch)
    env.output_dir = tmp_path / "output"
    env.input_dir = tmp_path / "csv-input"
    env.now = RECEIPT_NOW
    _write_preferences(env.profiles / "group", env.staging)
    for profile in ("corp", "group"):
        path = claude_export.profile_preferences_path(env.profiles, profile)
        claude_export.write_preferences(path, staging_dir=env.staging, now=env.now.timestamp())
    monkeypatch.setattr(claude_export, "local_today", lambda: RECEIPT_TODAY)
    monkeypatch.setattr(claude_export, "local_now", lambda: env.now)
    monkeypatch.setattr(claude_export, "utc_now", lambda: env.now.astimezone(dt.UTC))
    return env


def _collect_receipt(env, *extra, period=("--month", "2026-11")):
    """合成の設定と保存先を使って、通常の CLI エントリポイントから取得する。"""
    return main([
        "collect", "--source", "receipt", "--config", env.config,
        "--output-dir", env.output_dir.name, *period, *extra,
    ])


def _assert_receipt_run_records(env, *, orgs=None, profile=None):
    """Chrome に渡した計画と、staging に書いた控えを照合する。"""
    targets = claude_export.gated_targets(load_config(env.config)["organizations"])
    runs = claude_receipts.plan_runs(
        targets, start=dt.date(2026, 11, 1), end=dt.date(2026, 11, 30),
        orgs=orgs, profile=profile,
    )
    assert len(env.ext.specs) == len(runs)
    for spec, run in zip(env.ext.specs, runs, strict=True):
        run_id = claude_receipts.new_run_id(run.profile, env.now)
        assert spec == claude_receipts.run_spec(run, run_id)
        path = claude_export.run_record_path(env.staging, run_id)
        assert json.loads(path.read_text(encoding="utf-8")) == (
            claude_receipts.run_record(run, run_id, env.now)
        )


def test_collect_receipt_places_pdfs_for_two_profiles(receipt_env, capsys):
    """2 プロファイルを順に起動し、計画を控え、結果を表示して PDF を置く。"""
    env = receipt_env
    env.ext.receipt_outcomes["example"] = _receipt_space(
        _receipt_download(),
        _receipt_download(RECEIPT_SECOND_FILENAME, "2026-11-02", content=RECEIPT_PDF + b"\n"),
    )
    env.ext.export_session = _session(
        "2026-12-16T08:00:45.000Z", page=None, api=None,
    )
    assert _collect_receipt(env) == 0
    _assert_receipt_run_records(env)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "期間: 2026-11-01〜2026-11-30",
        f"保存先: {env.output_dir}",
        "profile corp: 領収書",
        ("  Chrome を起動しました（run_id corp-receipts-20261202-101500）。"
         "進み具合はブラウザの実行ページにも表示されます"),
        "  example: 請求書 24 行・期間内 2 件（取得 2・失敗 0）",
        "  example2/main: 請求書 24 行・期間内 1 件（取得 1・失敗 0）",
        "  example2/second: 請求書 24 行・期間内 1 件（取得 1・失敗 0）",
        f"  配置: 2026-11-18 example → 2026-11-18_example_{RECEIPT_FILENAME}",
        f"  配置: 2026-11-02 example → 2026-11-02_example_{RECEIPT_SECOND_FILENAME}",
        f"  配置: 2026-11-18 example2/main → 2026-11-18_example2-main_{RECEIPT_FILENAME}",
        f"  配置: 2026-11-18 example2/second → 2026-11-18_example2-second_{RECEIPT_FILENAME}",
        "  配置 4 件・取得済み 0 件・失敗 0 件",
        "  ログインの Cookie の期限: 2026-12-16 17:00（あと 14 日）",
        "  Chrome を終了しました",
        "profile group: 領収書",
        ("  Chrome を起動しました（run_id group-receipts-20261202-101500）。"
         "進み具合はブラウザの実行ページにも表示されます"),
        "  org-a: 請求書 24 行・期間内 1 件（取得 1・失敗 0）",
        f"  配置: 2026-11-18 org-a → 2026-11-18_org-a_{RECEIPT_FILENAME}",
        "  配置 1 件・取得済み 0 件・失敗 0 件",
        "  ログインの Cookie の期限: 2026-12-16 17:00（あと 14 日）",
        "  Chrome を終了しました",
    ]
    assert {path.name: path.read_bytes() for path in env.output_dir.iterdir()} == {
        f"2026-11-18_example_{RECEIPT_FILENAME}": RECEIPT_PDF,
        f"2026-11-02_example_{RECEIPT_SECOND_FILENAME}": RECEIPT_PDF + b"\n",
        f"2026-11-18_example2-main_{RECEIPT_FILENAME}": RECEIPT_PDF,
        f"2026-11-18_example2-second_{RECEIPT_FILENAME}": RECEIPT_PDF,
        f"2026-11-18_org-a_{RECEIPT_FILENAME}": RECEIPT_PDF,
    }
    assert env.listed == [env.profiles / "corp", env.profiles / "group"]
    assert env.terminated == [[CLAUDE_PID], [CLAUDE_PID]]


@pytest.mark.parametrize(("selection", "profile", "targets"), [
    (["--org", "example2"], "corp", [("example2/main", CLAUDE_UUID2),
                                     ("example2/second", CLAUDE_UUID3)]),
    (["--profile", "group"], "group", [("org-a", CLAUDE_UUID4)]),
])
def test_collect_receipt_uses_the_selected_day_and_targets(
    receipt_env, capsys, selection, profile, targets,
):
    """日付と対象の絞り込みを実際の起動内容に渡す。"""
    env = receipt_env
    assert _collect_receipt(env, *selection, period=("--date", RECEIPT_DATE)) == 0
    assert env.ext.specs == [{
        "run_id": f"{profile}-receipts-20261202-101500",
        "action": "receipts",
        "from": RECEIPT_DATE,
        "to": RECEIPT_DATE,
        "orgs": [{"uuid": uuid, "dir": directory} for directory, uuid in targets],
    }]
    assert capsys.readouterr().out.splitlines()[0] == f"期間: {RECEIPT_DATE}"


def test_collect_receipt_reuses_existing_destinations(receipt_env, capsys):
    """同じ指定で取り直したときは取得済みとなり、保存済みの PDF に触れない。"""
    env = receipt_env
    assert _collect_receipt(env) == 0
    capsys.readouterr()
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
              for path in env.output_dir.iterdir()}
    assert len(before) == 4
    env.now += dt.timedelta(seconds=1)
    for directory in ("example", "example2/main", "example2/second", "org-a"):
        env.ext.receipt_outcomes[directory] = _receipt_space(
            _receipt_download(content=RECEIPT_PDF + b"\n"),
        )
    assert _collect_receipt(env) == 0
    lines = capsys.readouterr().out.splitlines()
    assert sum(line.startswith("  取得済み: ") for line in lines) == 4
    assert "  配置 0 件・取得済み 3 件・失敗 0 件" in lines
    assert "  配置 0 件・取得済み 1 件・失敗 0 件" in lines
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in env.output_dir.iterdir()} == before


def test_collect_receipt_accepts_an_empty_period(receipt_env, capsys):
    """期間内の請求書が 0 件なら対象なしと表示して成功する。"""
    env = receipt_env
    env.ext.receipt_outcomes["example"] = _receipt_space(rows=12)
    assert _collect_receipt(env, "--org", "example") == 0
    assert "  対象なし: example（期間に請求書がありません）" in capsys.readouterr().out.splitlines()
    assert not env.output_dir.exists()


@pytest.mark.parametrize("permission", [
    pytest.param(None, id="missing"),
    pytest.param({"last_modified": "1", "setting": 1}, id="chrome-prompt"),
])
def test_collect_receipt_requires_permission_but_csv_and_login_still_work(
    receipt_env, monkeypatch, capsys, permission,
):
    """領収書の許可が無い設定で、領収書だけを起動前に止める。"""
    env = receipt_env
    _receipt_permission(env, "corp", permission)
    assert _collect_receipt(env, "--profile", "corp") == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "  プロファイル corp に、領収書のページからの自動ダウンロードの許可がありません。"
        "collect --source claude --finish-setup corp を実行してください\n"
    )
    assert env.ext.commands == [] and env.listed == [] and env.terminated == []
    assert not env.staging.exists()
    assert not env.output_dir.exists()

    monkeypatch.setattr(claude_export, "local_today", lambda: CLAUDE_TODAY)
    monkeypatch.setattr(claude_export, "utc_now", lambda: CLAUDE_NOW)
    monkeypatch.setattr(claude_export, "local_now", lambda: CLAUDE_LOCAL_NOW)
    (env.input_dir / "example").mkdir(parents=True)
    assert _collect_claude(env, "--org", "example") == 0
    assert all(_placed(env, "example", kind).is_file() for kind in CLAUDE_HEADERS)
    env.ext.session = _session()
    assert _collect_claude(env, "--check-login", "corp") == 0
    assert VALID_LINE in capsys.readouterr().out


def test_collect_receipt_starts_after_finish_setup(receipt_env, capsys):
    """既に CSV を取得できるプロファイルも設定をやり直せば領収書を取得できる。"""
    env = receipt_env
    _receipt_permission(env, "corp", None)
    env.pids = []
    assert _collect_claude(env, "--finish-setup", "corp") == 0
    assert "プロファイル corp の設定を書きました" in capsys.readouterr().out
    env.pids = [CLAUDE_PID]
    assert _collect_receipt(env, "--org", "example") == 0
    assert len(env.ext.commands) == 1
    assert (env.output_dir / f"{RECEIPT_DATE}_example_{RECEIPT_FILENAME}").is_file()


def test_collect_receipt_checks_csv_profile_setup_first(receipt_env, capsys):
    """Preferences が無いときは既存のセットアップの案内で止まる。"""
    env = receipt_env
    claude_export.profile_preferences_path(env.profiles, "corp").unlink()
    assert _collect_receipt(env, "--org", "example") == 1
    assert "プロファイル corp の設定が済んでいません" in capsys.readouterr().err
    assert env.ext.commands == []
    assert not env.staging.exists()


def test_collect_receipt_formats_known_and_unknown_extension_reasons(receipt_env, capsys):
    """スペースと領収書の理由を固定文にして未知の記録を出力に出さない。"""
    env = receipt_env
    marker = " ".join(RECEIPT_MARKERS)
    env.ext.receipt_outcomes = {
        "example": {"ok": False, "reason": "organization switch not confirmed"},
        "example2/main": {"ok": False, "reason": marker},
        "example2/second": _receipt_space(
            _receipt_failure("receipt button not found"),
            _receipt_failure(marker, "2026-11-02"),
        ),
    }
    assert _collect_receipt(env, "--profile", "corp") == 1
    captured = capsys.readouterr()
    for marker in RECEIPT_MARKERS:
        assert marker not in captured.out + captured.err
    lines = captured.out.splitlines()
    known = "組織の切替を確認できませんでした"
    unknown = "拡張機能が一覧に無い理由を記録しました"
    assert f"  example: 失敗 {known}" in lines
    assert f"  失敗: example {known}" in lines
    assert f"  example2/main: 失敗 {unknown}" in lines
    assert f"  失敗: example2/main {unknown}" in lines
    assert "  失敗: 2026-11-18 example2/second 領収書のボタンが見つかりませんでした" in lines
    assert f"  失敗: 2026-11-02 example2/second {unknown}" in lines
    assert (
        "  example2/second: 請求書 24 行・期間内 2 件（取得 0・失敗 2）" in lines
    )
    [spec] = env.ext.specs
    run_dir = env.staging / spec["run_id"]
    assert f"  配置 0 件・取得済み 0 件・失敗 4 件（取得したファイルは {run_dir} に残っています）" in lines
    _assert_receipt_run_records(env, profile="corp")


def test_collect_receipt_reports_local_pdf_failure_and_places_other_pdfs(receipt_env, capsys):
    """大きさが合っていても PDF でないファイルは配置せず、ほかの領収書を置く。"""
    env = receipt_env
    invalid = b"synthetic"
    env.ext.receipt_outcomes["example"] = _receipt_space(
        _receipt_download(content=invalid, size=len(invalid)),
        _receipt_download(RECEIPT_SECOND_FILENAME, "2026-11-02"),
    )
    assert _collect_receipt(env, "--org", "example") == 1
    [spec] = env.ext.specs
    run_dir = env.staging / spec["run_id"]
    assert sorted(path.name for path in env.output_dir.iterdir()) == [
        f"2026-11-02_example_{RECEIPT_SECOND_FILENAME}",
    ]
    lines = capsys.readouterr().out.splitlines()
    assert "  失敗: 2026-11-18 example PDF ではありません" in lines
    assert f"  配置 1 件・取得済み 0 件・失敗 1 件（取得したファイルは {run_dir} に残っています）" in lines
    assert (run_dir / "example" / "receipts" / RECEIPT_FILENAME).read_bytes() == invalid


def test_collect_receipt_timeout_leaves_chrome_open(receipt_env, capsys):
    """時間切れでは Chrome を残し、閉じてから取り直すよう案内する。"""
    env = receipt_env
    env.ext.manifest = None
    assert _collect_receipt(env, "--org", "example", "--timeout", "1") == 1
    assert env.clock.now == 60
    captured = capsys.readouterr()
    assert captured.err == (
        "  1 分待っても取得が終わりませんでした。Chrome は開いたままに"
        "しています。ブラウザの表示を確認し、Chrome を閉じてから取り直してください"
        "（時間が足りないときは --timeout で延ばす）\n"
    )
    assert "--import" not in captured.out + captured.err
    assert env.listed == [] and env.terminated == []
    assert not env.output_dir.exists()


@pytest.mark.parametrize("keep_browser", [True, False])
def test_collect_receipt_abort_respects_keep_browser(receipt_env, capsys, keep_browser):
    """打ち切りで Chrome を残した場合だけ、閉じてからの取り直しを案内する。"""
    env = receipt_env
    env.ext.receipt_outcomes["example"] = _receipt_space(
        _receipt_failure("download did not start"),
        _receipt_failure("not processed", "2026-11-02"),
    )
    extra = ["--keep-browser"] if keep_browser else []
    assert _collect_receipt(env, "--org", "example", *extra) == 1
    captured = capsys.readouterr()
    assert "  失敗: 2026-11-18 example ダウンロードが始まりませんでした" in captured.out
    assert "  失敗: 2026-11-02 example 打ち切りのため処理していません" in captured.out
    if keep_browser:
        assert captured.err == (
            "  ダウンロードを確かめられずに打ち切りました。Chrome を閉じてから取り直してください\n"
        )
        assert env.terminated == []
    else:
        assert captured.err == ""
        assert "  Chrome を終了しました" in captured.out.splitlines()
        assert env.terminated == [[CLAUDE_PID]]


@pytest.mark.parametrize("keep_browser", [True, False])
def test_collect_receipt_rejects_a_manifest_from_another_run(receipt_env, capsys, keep_browser):
    """計画と合わない結果を拒否し、Cookie の期限の表示と Chrome の後始末を行う。"""
    env = receipt_env
    env.ext.manifest_run_id = "corp-receipts-20261202-101501"
    env.ext.export_session = _session("2026-12-16T08:00:45.000Z", page=None, api=None)
    extra = ["--keep-browser"] if keep_browser else []
    assert _collect_receipt(env, "--org", "example", *extra) == 1
    captured = capsys.readouterr()
    assert captured.err == "  manifest の run_id・action・from・to が実行の計画と合いません。配置しません\n"
    assert "  ログインの Cookie の期限: 2026-12-16 17:00（あと 14 日）" in captured.out
    assert "  配置" not in captured.out
    assert "  失敗:" not in captured.out
    assert not env.output_dir.exists()
    assert env.terminated == ([] if keep_browser else [[CLAUDE_PID]])


def test_collect_receipt_reports_each_new_space_before_the_result(receipt_env, capsys):
    """繰り返された途中経過を飛ばし、次に増えたスペースは結果より前に表示する。"""
    env = receipt_env
    env.ext.receipt_progress_steps = (1, 1, 2)
    assert _collect_receipt(env, "--org", "example2") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[4:8] == [
        "  example2/main: 請求書 24 行・期間内 1 件（取得 1・失敗 0）",
        "  example2/second: 請求書 24 行・期間内 1 件（取得 1・失敗 0）",
        f"  配置: 2026-11-18 example2/main → 2026-11-18_example2-main_{RECEIPT_FILENAME}",
        f"  配置: 2026-11-18 example2/second → 2026-11-18_example2-second_{RECEIPT_FILENAME}",
    ]
    assert env.clock.now == 8


def test_collect_receipt_refuses_a_profile_in_use(receipt_env, capsys):
    """使用中のプロファイルの案内を出し、Chrome を起動しない。"""
    env = receipt_env
    with claude_export.profile_lock(env.staging, "corp"):
        assert _collect_receipt(env, "--org", "example") == 1
    assert "プロファイル corp は別の実行が使用中です" in capsys.readouterr().err
    assert env.ext.commands == [] and env.listed == [] and env.terminated == []
    assert not list(env.staging.glob("corp-receipts-*"))


def test_collect_receipt_continues_after_an_unready_profile(receipt_env, capsys):
    """最初のプロファイルを起動できなくても、次のプロファイルは取得する。"""
    env = receipt_env
    _receipt_permission(env, "corp", None)
    assert _collect_receipt(env) == 1
    captured = capsys.readouterr()
    assert "プロファイル corp に、領収書のページからの自動ダウンロードの許可がありません" in captured.err
    assert [spec["run_id"] for spec in env.ext.specs] == ["group-receipts-20261202-101500"]
    assert sorted(path.name for path in env.output_dir.iterdir()) == [
        f"{RECEIPT_DATE}_org-a_{RECEIPT_FILENAME}",
    ]
    assert not list(env.staging.glob("corp-receipts-*"))


def test_collect_claude_import_rejects_a_receipt_run(receipt_env, capsys):
    """領収書の実行を取り込もうとしたときは取り直しを案内する。"""
    env = receipt_env
    assert _collect_receipt(env, "--org", "example") == 0
    capsys.readouterr()
    [spec] = env.ext.specs
    env.input_dir.mkdir()
    assert _collect_claude(env, "--import", spec["run_id"]) == 1
    assert capsys.readouterr().err == (
        "エラー: 領収書の取得の実行は --import できません"
        "（collect --source receipt で取り直してください）\n"
    )
    assert not list(env.input_dir.iterdir())


@pytest.mark.parametrize("extra", [
    pytest.param({}, id="missing-spec"),
    pytest.param({"spec": "receipts"}, id="not-a-dict"),
    pytest.param({"spec": {"action": "list-orgs"}}, id="another-action"),
])
def test_collect_claude_import_preserves_the_error_for_a_broken_spec(receipt_env, capsys, extra):
    """対象を読めない既存の実行記録では、これまでどおりのエラーを表示する。"""
    env = receipt_env
    run_id = "corp-current-20261007-120000"
    path = claude_export.run_record_path(env.staging, run_id)
    path.parent.mkdir(parents=True)
    claude_export.write_run_record(path, {
        "run_id": run_id, "profile": "corp", "mode": "current", "month": "2026-10", **extra,
    })
    env.input_dir.mkdir()
    assert _collect_claude(env, "--import", run_id) == 1
    assert capsys.readouterr().err == "エラー: run.json の spec に対象（orgs）がありません\n"
    assert not list(env.input_dir.iterdir())


def test_collect_receipt_requires_chrome(receipt_env, capsys):
    """設定された Chrome が見つからなければ既存の案内を表示する。"""
    env = receipt_env
    env.chrome.unlink()
    assert _collect_receipt(env) == 1
    assert capsys.readouterr().err == (
        f"エラー: Chrome が見つかりません: {env.chrome}"
        "（claude_export.chrome_path を確認してください）\n"
    )
    assert env.ext.commands == []
    assert not env.staging.exists()


@pytest.mark.parametrize(("outcome", "code"), [
    pytest.param(_receipt_space(_receipt_download()), 0, id="success"),
    pytest.param(_receipt_space(_receipt_failure("receipt button not found")), 1, id="button"),
    pytest.param(_receipt_space(_receipt_failure("invoice page not opened")), 1, id="navigation"),
    pytest.param({"ok": False, "reason": "unexpected button in invoice section"}, 1, id="section"),
])
def test_collect_receipt_keeps_sensitive_log_text_out_of_output_and_run_record(
    receipt_env, capsys, outcome, code,
):
    """成功と三つの失敗で、拡張機能のログを実行の控えやコマンドの出力に写さない。"""
    env = receipt_env
    env.ext.receipt_log = [" ".join(RECEIPT_MARKERS)]
    env.ext.receipt_outcomes["example"] = outcome
    assert _collect_receipt(env, "--org", "example") == code
    captured = capsys.readouterr()
    [spec] = env.ext.specs
    record_path = claude_export.run_record_path(env.staging, spec["run_id"])
    record = record_path.read_text(encoding="utf-8")
    for marker in RECEIPT_MARKERS:
        assert marker not in captured.out + captured.err + record
    _assert_receipt_run_records(env, orgs=["example"])


def test_collect_receipt_hides_an_invalid_filename(receipt_env, capsys):
    """名前の検証に失敗した領収書は、元の名前を出力せず失敗にする。"""
    env = receipt_env
    invalid = "MARKERTOKEN invalid.pdf"
    env.ext.receipt_outcomes["example"] = _receipt_space(
        _receipt_download(invalid, content=None),
    )
    assert _collect_receipt(env, "--org", "example") == 1
    captured = capsys.readouterr()
    assert "  失敗: 2026-11-18 example ファイル名が想定の形ではありません" in captured.out
    assert invalid not in captured.out + captured.err
    assert "MARKERTOKEN" not in captured.out + captured.err
    assert not env.output_dir.exists()


def _cross_org_args(input_dir, output_dir):
    return [
        "cross-org", "--config", CONFIG, "--month", "2026-06",
        "--input-dir", str(input_dir), "--output-dir", str(output_dir),
    ]


def test_cross_org_cli_writes_data_and_displays_issues(make_input, tmp_path, monkeypatch, capsys):
    """画面と数値を同じバイト列で書き、分析の例外は端末の注意だけに添える。"""
    month = "2026-06"
    row = spend_row("member@x.jp", 1.0)
    failures = {
        ("org-a", "2026-05"): "合成のエラーA",
        ("org-b", "2026-04"): "合成のエラーB",
    }
    for org, old in failures:
        input_dir = make_input(
            {old: [row], month: [row]}, ["member@x.jp,Standard"], month, org=org,
        )
    make_input({"2026-05": [row]}, org="org-c")
    original = analyze.analyze_org

    def analyze_with_failures(source, month, cfg, org):
        if (org, month) in failures:
            raise ValueError(failures[org, month])
        result = original(source, month, cfg, org)
        result.warnings.append("正式分析の警告")
        return result

    def unexpected_v2(*args, **kwargs):
        pytest.fail("cross-org は V2 判定を行わない")

    monkeypatch.setattr(analyze, "analyze_org", analyze_with_failures)
    monkeypatch.setattr(decision_evidence, "evaluate_org", unexpected_v2)
    output_dir = tmp_path / "reports"
    args = _cross_org_args(input_dir, output_dir)
    path = output_dir / "summary" / "cross-org-data-202606.json"
    html_path = output_dir / "summary" / "cross-org-202606.html"
    assert main(args) == 0
    before = path.read_bytes()
    html_before = html_path.read_bytes()
    assert "を分析できないため" in html_before.decode("utf-8")
    assert "合成のエラー" not in html_before.decode("utf-8")
    captured = capsys.readouterr()
    assert captured.err == ""
    blank = "この月の席と利用の値を空欄にしました"
    assert captured.out == (
        "=== 組織をまたいだ分析 2026-06 ===\n"
        "対象: 2 組織（org-a・org-b）\n"
        "\n--- 注意 ---\n"
        f"  ! org-b: 2026-04 を分析できないため、{blank}（合成のエラーB）\n"
        f"  ! org-a: 2026-05 を分析できないため、{blank}（合成のエラーA）\n"
        f"  ! org-b: 2026-05 の支出レポートが無いため、{blank}\n"
        "  ! org-c: 2026-06 の支出レポートがまだ無いため、この組織を分析から外しました\n"
        f"\n--- 出力 ---\n  画面: {html_path}\n  数値: {path}\n"
    )
    assert main(args) == 0
    assert path.read_bytes() == before
    assert html_path.read_bytes() == html_before


def test_cross_org_cli_html_failure_preserves_both_outputs(
    make_input, tmp_path, monkeypatch, capsys,
):
    """画面を組み立てられなければ、画面と数値の前の成果物を両方残す。"""
    month = "2026-06"
    input_dir = make_input(
        {month: [spend_row("member@x.jp", 1.0)]}, ["member@x.jp,Standard"], month, org="org-a",
    )
    output = tmp_path / "reports"
    paths = [artifact.path(output, month) for artifact in (CROSS_ORG_HTML, CROSS_ORG_DATA)]
    paths[0].parent.mkdir(parents=True)
    for path in paths:
        path.write_text("前の結果\n", encoding="utf-8", newline="\n")

    def fail_rendering(data):
        raise ValueError("合成の描画エラー")

    monkeypatch.setattr(report.cross_org_html, "_render", fail_rendering)
    assert main(_cross_org_args(input_dir, output)) == 1
    captured = capsys.readouterr()
    assert "合成の描画エラー" in captured.err
    assert "--- 出力 ---" not in captured.out
    assert [path.read_text(encoding="utf-8") for path in paths] == ["前の結果\n"] * 2


@pytest.mark.parametrize("flags", [[], ["--org", "org-a"], ["--preview"]])
def test_cross_org_cli_rejects_missing_month_or_unsupported_options(flags):
    """月の省略と組織の絞り込み・速報の指定は引数エラーにする。"""
    month = ["--month", "2026-06"] if flags else []
    with pytest.raises(SystemExit) as exc:
        main(["cross-org", *month, *flags])
    assert exc.value.code == 2


def test_cross_org_cli_rejects_invalid_month(make_input, tmp_path, capsys):
    """形の不正な対象月は終了コード1で知らせる。"""
    input_dir = make_input({"2026-06": [spend_row("member@x.jp", 1.0)]}, org="org-a")
    args = _cross_org_args(input_dir, tmp_path / "reports")
    args[args.index("--month") + 1] = "2026-13"
    assert main(args) == 1
    assert "対象月の形式が不正" in capsys.readouterr().err


@pytest.mark.parametrize("has_previous", [False, True])
def test_cross_org_cli_all_excluded_preserves_previous_data(
    make_input, tmp_path, capsys, has_previous,
):
    """残る組織が無ければ注意を表示し、既存ファイルを保持する。"""
    input_dir = make_input({"2026-05": [spend_row("member@x.jp", 1.0)]}, org="org-a")
    output = tmp_path / "reports"
    paths = [artifact.path(output, "2026-06") for artifact in (CROSS_ORG_HTML, CROSS_ORG_DATA)]
    if has_previous:
        paths[0].parent.mkdir(parents=True)
        for path in paths:
            path.write_text("前の結果\n", encoding="utf-8", newline="\n")

    assert main(_cross_org_args(input_dir, output)) == 1
    captured = capsys.readouterr()
    assert captured.out.startswith("=== 組織をまたいだ分析 2026-06 ===\n")
    assert "\n--- 注意 ---\n" in captured.out
    assert "org-a: 2026-06 の支出レポートがまだ無いため" in captured.out
    assert "対象:" not in captured.out
    assert "--- 出力 ---" not in captured.out
    assert "2026-06 の支出レポートが1か月分そろった組織がありません" in captured.err
    if has_previous:
        assert all(path.read_text(encoding="utf-8") == "前の結果\n" for path in paths)
    else:
        assert not any(path.exists() for path in paths)


@pytest.mark.parametrize("has_previous", [False, True])
def test_cross_org_cli_failure_in_later_organization_preserves_data(
    make_input, tmp_path, capsys, has_previous,
):
    """後の組織で分析が止まれば、先の組織の結果だけで置換しない。"""
    month = "2026-06"
    spend = {month: [spend_row("member@x.jp", 1.0)]}
    input_dir = make_input(spend, ["member@x.jp,Standard"], month, org="org-a")
    make_input(spend, org="org-b")
    output = tmp_path / "reports"
    paths = [artifact.path(output, month) for artifact in (CROSS_ORG_HTML, CROSS_ORG_DATA)]
    if has_previous:
        paths[0].parent.mkdir(parents=True)
        for path in paths:
            path.write_text("前の結果\n", encoding="utf-8", newline="\n")

    assert main(_cross_org_args(input_dir, output)) == 1
    assert "org-b:" in capsys.readouterr().err
    if has_previous:
        assert all(path.read_text(encoding="utf-8") == "前の結果\n" for path in paths)
    else:
        assert not any(path.exists() for path in paths)


@pytest.mark.parametrize("mode", [[], ["--preview", "--days", "30"]])
def test_analyze_does_not_build_cross_org_data(make_input, tmp_path, monkeypatch, mode):
    """正式分析と速報からは組織をまたいだ集計を呼ばない。"""
    month = "2026-06"
    input_dir = make_input(
        {month: [spend_row("member@x.jp", 1.0)]},
        ["member@x.jp,Standard"], month, org="org-a",
    )

    def unexpected_build(*args, **kwargs):
        pytest.fail("analyze が cross_org.build を呼びました")

    monkeypatch.setattr(cross_org, "build", unexpected_build)
    rc, output = _run(input_dir, tmp_path, "--month", month, *mode)
    assert rc == 0
    assert not list(output.rglob("cross-org*"))
