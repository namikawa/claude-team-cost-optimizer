"""設定の層構造（パッケージ内の既定 + ワークスペースの差分上書き）のテスト。

プログラムは `uv tool install` で配り、利用者のデータは任意の場所のワークスペースに置く。
単価やカラムの対応表をプログラムの更新で配れるようにするため、既定はパッケージ内に持ち、
ワークスペースの config.yaml には差分だけを書く。ここではその重ね方と、誤記を黙って
無視しないことを見る。入出力ディレクトリの解決（フラグ > 設定 > 組み込み既定）と、
ワークスペースの雛形を作る `init` / `init-org` も対象にする。
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
import yaml

from seat_analyzer import config, otel_collect
from seat_analyzer.cli import WORKSPACE_CONFIG_TEMPLATE, main
from seat_analyzer.config import PACKAGE_CONFIG_PATH, _is_ambiguous_path, load_config
from seat_analyzer.github_collect import gated_orgs
from seat_analyzer.report import REPORT

from .conftest import SPEND_HEADER, out_file, requires_symlink, spend_row


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _override(tmp_path: Path, text: str) -> Path:
    """カレントに置く上書きファイル（--config 省略時に拾われる名前）。"""
    return _write(tmp_path / "config.yaml", text)


def _put(path: Path, text: str) -> Path:
    """親ディレクトリごと作ってファイルを書く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    return _write(path, text)


def _touch(path: Path) -> Path:
    return _put(path, "x\n")


# 入出力先の解決を CLI で確かめるための対象月（入力の中身は判定を見ないので最小でよい）
MONTH = "2026-06"


def _org_input(base: Path, org: str = "org-a", email: str = "alice.morgan@x.jp") -> Path:
    """分析が最後まで通る最小の入力を base/<組織名>/ に置く。戻り値は base。"""
    _put(base / org / "spend" / f"spend_{MONTH}.csv",
         SPEND_HEADER + "\n" + spend_row(email, 12.0) + "\n")
    _put(base / org / "members" / f"members_{MONTH}.csv",
         f"Email,Seat Type\n{email},Premium\n")
    return base


# .gitignore の行が実際に効くかは git に聞くしかない（除外の規則は git 側にある）
requires_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git を実行できない環境")


def _git_repo(root: Path) -> dict:
    """root を git リポジトリにして、以降の git 呼び出しに渡す環境変数を返す。

    利用者の設定（core.excludesFile 等）は持ち込まない（除外の判定が環境で変わる）。
    """
    missing = str(root / "no-git-config")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": missing, "GIT_CONFIG_SYSTEM": missing}
    subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True, capture_output=True)
    return env


def _git_ignores(root: Path, env: dict, rel: str) -> bool:
    """git がそのパスを除外するか。"""
    return subprocess.run(
        ["git", "check-ignore", "-q", rel], cwd=root, env=env, capture_output=True, check=False,
    ).returncode == 0


# ------------------------------------------------------- 既定と上書きの重ね方


def test_defaults_load_without_any_override(tmp_path, monkeypatch):
    """上書きファイルが無くても既定だけでロードできる。"""
    monkeypatch.chdir(tmp_path)
    cfg = load_config()
    assert cfg["seats"]["standard"]["price_usd"] == 25.0
    assert cfg["seats"]["premium"]["price_usd"] == 125.0
    # 明示的に既定を指した場合と同じ結果になる（テストが既定を明示するのはこのため）
    assert cfg == load_config(PACKAGE_CONFIG_PATH)


def test_each_load_is_independent(tmp_path, monkeypatch):
    """読み込んだ設定への書き換えは次の読み込みに残らず、ファイルの書き換えは反映される。

    テストは解析の結果を使い回す（conftest の _reuse_parsed_config）。これが崩れると、
    設定を書き換えるテストの影響がほかのテストに混ざる。
    """
    monkeypatch.chdir(tmp_path)
    load_config()["seats"]["premium"]["price_usd"] = 0.0
    assert load_config()["seats"]["premium"]["price_usd"] == 125.0
    _override(tmp_path, "cost_basis: net_spend\n")
    assert load_config()["cost_basis"] == "net_spend"
    _override(tmp_path, "cost_basis: auto\n")
    assert load_config()["cost_basis"] == "auto"


def test_workspace_config_in_cwd_is_applied(tmp_path, monkeypatch):
    """--config 省略時はカレントの config.yaml を上書きとして使う。"""
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "decision:\n  hysteresis_months: 3\n")
    assert load_config()["decision"]["hysteresis_months"] == 3


def test_dict_override_merges_per_key(tmp_path):
    """辞書はキー単位で再帰マージする（書かなかった項目は既定が残る）。"""
    path = _override(tmp_path, "decision:\n  hysteresis_months: 3\n")
    cfg = load_config(path)
    default = load_config(PACKAGE_CONFIG_PATH)

    assert cfg["decision"]["hysteresis_months"] == 3
    assert cfg["decision"]["buffer_ratio"] == default["decision"]["buffer_ratio"]
    assert cfg["decision"]["censoring_margin"] == default["decision"]["censoring_margin"]
    # 触っていないセクションもそのまま
    assert cfg["columns"] == default["columns"]


def test_deep_dict_override_keeps_siblings(tmp_path):
    """深い階層の上書きでも、兄弟のキーは既定のまま残る。"""
    path = _override(tmp_path, "seats:\n  standard:\n    allowance_usd:\n      mid: 60.0\n")
    cfg = load_config(path)
    default = load_config(PACKAGE_CONFIG_PATH)

    assert cfg["seats"]["standard"]["allowance_usd"]["mid"] == 60.0
    assert cfg["seats"]["standard"]["allowance_usd"]["low"] == \
        default["seats"]["standard"]["allowance_usd"]["low"]
    assert cfg["seats"]["standard"]["price_usd"] == 25.0
    assert cfg["seats"]["premium"] == default["seats"]["premium"]


def test_list_override_replaces_whole_list(tmp_path):
    """リストは丸ごと置換する（マージして並びが混ざると単価表の評価順が壊れる）。"""
    path = _override(
        tmp_path,
        'model_prices:\n'
        '  patterns:\n'
        '    - { match: "sonnet", input: 3.0, output: 15.0 }\n',
    )
    cfg = load_config(path)
    assert cfg["model_prices"]["patterns"] == [
        {"match": "sonnet", "input": 3.0, "output": 15.0}]
    # 同じセクションの他のキーは既定が残る
    assert cfg["model_prices"]["default"] == \
        load_config(PACKAGE_CONFIG_PATH)["model_prices"]["default"]


def test_verified_models_override_replaces_whole_list(tmp_path):
    """照合済みモデルの上書きは一覧全体を置き換え、既定の単価パターンは残す。"""
    path = _override(tmp_path, 'model_prices:\n  verified_models: ["claude-opus-9-1"]\n')
    model_prices = load_config(path)["model_prices"]
    assert model_prices["verified_models"] == ["claude-opus-9-1"]
    assert model_prices["patterns"] == load_config(PACKAGE_CONFIG_PATH)["model_prices"]["patterns"]


def test_verified_models_accepts_empty_list(tmp_path):
    """照合済みモデルの一覧を空リストで上書きできる。"""
    path = _override(tmp_path, "model_prices:\n  verified_models: []\n")
    assert load_config(path)["model_prices"]["verified_models"] == []


@pytest.mark.parametrize("entry", ['"  "', "123"])
def test_verified_models_rejects_non_text_entries(tmp_path, entry):
    """照合済みモデルの一覧には空白だけの文字列や数値を書けない。"""
    path = _override(tmp_path, f"model_prices:\n  verified_models: [{entry}]\n")
    message = "model_prices.verified_models は空でない文字列のリストが必要です"
    with pytest.raises(ValueError, match=re.escape(message)):
        load_config(path)


def test_empty_list_override_is_accepted(tmp_path):
    """空リストは正当な置換（「1件も無い」を表せる必要がある）。"""
    path = _override(tmp_path, 'discussion:\n  allow_terms: ["zephyr"]\n')
    assert load_config(path)["discussion"]["allow_terms"] == ["zephyr"]
    path = _override(tmp_path, "discussion:\n  allow_terms: []\n")
    assert load_config(path)["discussion"]["allow_terms"] == []


def test_comment_only_override_is_a_noop(tmp_path):
    """全行コメントの上書きファイルは既定と同じ結果になる。"""
    path = _override(tmp_path, "# 何も上書きしない\n# decision:\n#   hysteresis_months: 3\n")
    assert load_config(path) == load_config(PACKAGE_CONFIG_PATH)


def test_full_config_as_override_is_accepted(tmp_path):
    """既定と同内容の完全版を上書きに指定しても通る（従来の使い方の後方互換）。

    入出力先と claude_export のディレクトリだけは、上書きファイルに書かれた値として
    その置き場所を基準に解決される（相対パスの基準は下の「入出力ディレクトリ」の節を
    参照。`~` は展開される）。
    """
    path = _write(tmp_path / "full.yaml", PACKAGE_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg, default = load_config(path), load_config(PACKAGE_CONFIG_PATH)

    assert _without_paths(cfg) == _without_paths(default)
    assert cfg["paths"] == {
        "input": str(tmp_path / "input"), "output": str(tmp_path / "reports")}
    assert cfg["claude_export"]["profiles_dir"] == str(Path.home() / ".seat-analyzer" / "profiles")
    assert cfg["claude_export"]["staging_dir"] == str(Path.home() / ".seat-analyzer" / "exports")


def _without_paths(cfg: dict) -> dict:
    """設定から、置き場所を基準に解決されるディレクトリの値を除いたもの。"""
    rest = {key: value for key, value in cfg.items() if key != "paths"}
    rest["claude_export"] = {
        key: value for key, value in cfg["claude_export"].items()
        if key not in ("profiles_dir", "staging_dir")
    }
    return rest


# ------------------------------------------------------- 誤記を黙って無視しない


@pytest.mark.parametrize("text,where", [
    ("decisions:\n  hysteresis_months: 3\n", "decisions"),
    ("decision:\n  hysteresis_month: 3\n", "decision.hysteresis_month"),
    ('columns:\n  spend:\n    emial: ["email"]\n', "columns.spend.emial"),
    ("paths:\n  inputs: data\n", "paths.inputs"),
    # GitHub の対応表は members-info の GitHub ID 列で持つ。専用セクションを書いた
    # 上書きは、そこに書いた別名が効かないまま分析が完走するので止める
    ('columns:\n  github_members:\n    email: ["email"]\n', "columns.github_members"),
])
def test_unknown_key_is_rejected_with_its_path(tmp_path, text, where):
    """既定に無いキーはフルパス付きでエラーにする。

    綴り違いを黙って無視すると、上書きしたつもりの値が効かないまま分析が完走する。
    """
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は既定に存在しないキー"):
        load_config(path)


@pytest.mark.parametrize("text,where,want", [
    ("decision: 3\n", "decision", "辞書"),                        # 既定は辞書
    ("decision:\n  - hysteresis_months\n", "decision", "辞書"),
    ("cost_basis:\n  value: computed\n", "cost_basis", "値"),      # 既定は値
    ("trend:\n  top_changes: []\n", "trend.top_changes", "値"),
    ("model_prices:\n  patterns: 3\n", "model_prices.patterns", "リスト"),
    ("paths:\n  input: [data]\n", "paths.input", "値"),
])
def test_value_kind_mismatch_is_rejected(tmp_path, text, where, want):
    """辞書・リスト・値の3種別で既定と食い違う上書きはエラーにする。

    種別を「辞書か否か」だけで見ると、数値の位置に書いたリストが後段の計算まで届き、
    設定の誤りが計算の型エラーとして表に出る。
    """
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は{want}で指定してください"):
        load_config(path)


def test_members_info_has_a_github_login_alias(tmp_path, monkeypatch):
    """GitHub の login は members-info の列として既定に定義されている。"""
    monkeypatch.chdir(tmp_path)
    aliases = load_config()["columns"]["members_info"]["github_login"]

    assert "github id" in aliases


@pytest.mark.parametrize("section,canonical", [
    ("spend", "user_id"),
    ("members", "member_status"),
    ("admin_organization", "org_credit_limit_usd"),
    ("admin_users", "credit_enabled"),
])
def test_optional_column_needs_an_alias_definition(tmp_path, section, canonical):
    """正準化する任意列は、入力CSVで省略できてもエイリアス定義そのものは必須。

    定義を空にすると、その列を書いた入力があっても正準名へ写らず、値が黙って不明になる。
    正準化する任意列を持つ全セクションで同じ検査が効くことを見る。
    """
    path = _override(tmp_path, f"columns:\n  {section}:\n    {canonical}: []\n")
    with pytest.raises(
        ValueError, match=f"columns.{section}.{canonical} のエイリアス定義がありません"
    ):
        load_config(path)


@pytest.mark.parametrize("text,key", [
    # 同じセクションを2回書くと、先に書いた側が丸ごと消える
    ("decision:\n  hysteresis_months: 3\ndecision:\n  buffer_ratio: 0.5\n", "decision"),
    ("decision:\n  hysteresis_months: 3\n  hysteresis_months: 4\n", "hysteresis_months"),
])
def test_duplicate_keys_are_rejected(tmp_path, text, key):
    """重複キーは後勝ちで飲み込まず、キー名を挙げてエラーにする。"""
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"キー '{key}' が重複しています"):
        load_config(path)


# アンカー（&std）とマージキー（<<）で allowance を共有する上書き。
# 明示キー high は展開結果より優先される（YAML の仕様）
_MERGE_YAML = """
seats:
  standard:
    allowance_usd: &std
      low: 30.0
      mid: 50.0
      high: 75.0
  premium:
    allowance_usd:
      {order}
"""
_MERGE_LAST = "<<: *std\n      high: 400.0"
_MERGE_FIRST = "high: 400.0\n      <<: *std"


@pytest.mark.parametrize("order", [_MERGE_LAST, _MERGE_FIRST])
def test_merge_keys_expand_as_yaml_specifies(tmp_path, order):
    """アンカーとマージキーを使った上書きが、素の読み込みと同じ結果になる。

    重複キーの検査はマージキーを対象にしない（マージで来たキーを明示キーで上書き
    するのは YAML の仕様で、書き手の意図どおり）。書く順序でも結果は変わらない。
    """
    text = _MERGE_YAML.format(order=order)
    cfg = load_config(_override(tmp_path, text))
    expanded = {"low": 30.0, "mid": 50.0, "high": 400.0}

    assert cfg["seats"]["premium"]["allowance_usd"] == expanded
    assert yaml.safe_load(text)["seats"]["premium"]["allowance_usd"] == expanded
    # 展開後のキーは既定にあるものだけなので未知キー検査も通り、兄弟キーは既定が残る
    assert cfg["seats"]["premium"]["price_usd"] == 125.0
    assert cfg["seats"]["standard"]["allowance_usd"] == {
        "low": 30.0, "mid": 50.0, "high": 75.0}


def test_duplicate_keys_are_still_detected_with_merge_keys(tmp_path):
    """マージキーがあっても、明示キーどうしの重複は検出する。"""
    text = _MERGE_YAML.format(order="<<: *std\n      high: 400.0\n      high: 500.0")
    with pytest.raises(ValueError, match="キー 'high' が重複しています"):
        load_config(_override(tmp_path, text))


# 複数の基底を1つのマージキーにリストで並べた上書き。リスト形式では先に書いた基底が
# 勝つ（YAML の仕様）。単価表の項目はリストの中なので、既定のキー集合の検査は掛からない
_MULTI_BASE_YAML = """
model_prices:
  patterns:
    - &sonnet
      match: "sonnet"
      input: 3.0
      output: 15.0
    - &opus
      match: "opus"
      input: 5.0
      output: 25.0
    - {merge}
      match: "special"
"""


def test_merge_key_list_form_keeps_the_first_base(tmp_path):
    """複数の基底はリスト形式で書く。先に書いた基底の値が残る。"""
    text = _MULTI_BASE_YAML.format(merge="<<: [*sonnet, *opus]")
    patterns = load_config(_override(tmp_path, text))["model_prices"]["patterns"]

    assert patterns[2] == {"match": "special", "input": 3.0, "output": 15.0}
    assert patterns[2] == yaml.safe_load(text)["model_prices"]["patterns"][2]


def test_duplicate_merge_keys_are_rejected(tmp_path):
    """1つのマッピングにマージキーを2つ並べるのは許さない。

    リスト形式と優先が逆になるため、同じ並びで書いても展開の結果が形によって変わる。
    """
    text = _MULTI_BASE_YAML.format(merge="<<: *sonnet\n      <<: *opus")
    with pytest.raises(ValueError, match="キー '<<' が重複しています"):
        load_config(_override(tmp_path, text))


@pytest.mark.parametrize("text,fragment", [
    # 真偽値は int の一種なので、素の isinstance では回数として通ってしまう
    ("decision:\n  hysteresis_months: yes\n", "hysteresis_months"),
    ("seats:\n  standard:\n    price_usd: .nan\n", "price_usd"),
    ("seats:\n  premium:\n    allowance_usd:\n      high: .inf\n", "allowance_usd.high"),
    ("decision:\n  buffer_ratio: .nan\n", "buffer_ratio"),
    ("decision:\n  censoring_margin: .inf\n", "censoring_margin"),
    # 綴り違いの算出基準は auto と同じ扱いで黙って通る
    ("cost_basis: computd\n", "cost_basis"),
    ('model_prices:\n  patterns:\n    - { match: 123, input: 1.0, output: 2.0 }\n',
     "patterns[0]"),
    ("model_prices:\n  default:\n    input: .inf\n", "model_prices.default"),
    # 非有限の閾値は上限到達の判定を黙って変え、設定値の金額表示も壊す
    ("usage_credits:\n  cap_tolerance_usd: .nan\n", "cap_tolerance_usd"),
    ("usage_credits:\n  grant_suggested_cap_usd: .inf\n", "grant_suggested_cap_usd"),
    ("usage_credits:\n  grant_suggested_cap_usd: -1\n", "grant_suggested_cap_usd"),
])
def test_values_that_break_later_stages_are_rejected(tmp_path, text, fragment):
    """種別は合っていても、後段の計算・照合が壊れる値は設定の時点で落とす。

    NaN・Infinity は比較が常に偽になるため、判定を黙って変える。真偽値の回数、
    文字列でない照合パターンも同様に、値としては読めてしまう。
    """
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=re.escape(fragment)):
        load_config(path)


def _pattern_override(tmp_path: Path, entry: str) -> Path:
    """単価パターンを1件だけ書いた上書き（リストは丸ごと置換される）。"""
    return _override(
        tmp_path, f'model_prices:\n  patterns:\n    - {{ {entry} }}\n')


@pytest.mark.parametrize("cache_read", ["-0.1", "0", "0.0", ".inf", ".nan", '"0.1"', ""])
def test_pattern_cache_read_must_be_positive_and_finite(tmp_path, cache_read):
    """キャッシュ読取の倍率は正の有限な数値だけを受ける。

    0 以下だとキャッシュ読取が無料・値引きとして計上され、非有限だと需要が NaN か
    無限大になる。どちらも需要指標を黙って別の値に変える。
    """
    path = _pattern_override(
        tmp_path, f'match: "sonnet", input: 3.0, output: 15.0, cache_read: {cache_read}')
    with pytest.raises(ValueError, match=re.escape("patterns[0].cache_read")):
        load_config(path)


def test_pattern_cache_read_is_optional(tmp_path):
    """cache_read は省略できる（省略したパターンは cache_multipliers.read を使う）。"""
    path = _pattern_override(tmp_path, 'match: "sonnet", input: 3.0, output: 15.0')
    assert load_config(path)["model_prices"]["patterns"] == [
        {"match": "sonnet", "input": 3.0, "output": 15.0}]

    path = _pattern_override(
        tmp_path, 'match: "sonnet", input: 3.0, output: 15.0, cache_read: 0.025')
    assert load_config(path)["model_prices"]["patterns"][0]["cache_read"] == 0.025


def test_pattern_key_typo_is_rejected(tmp_path):
    """単価パターンの綴り違いはロード時にエラーにする。

    リストは丸ごと置換されるので、要素の中身には既定との突き合わせが届かない。
    `cache_raed` と書いたまま通ると、指定したつもりの倍率が既定へ黙って落ちる。
    """
    path = _pattern_override(
        tmp_path, 'match: "fable-5-1", input: 10.0, output: 50.0, cache_raed: 0.025')
    want = "'model_prices.patterns[0].cache_raed' は既定に存在しないキー"
    with pytest.raises(ValueError, match=re.escape(want)):
        load_config(path)


def test_pattern_required_key_typo_names_the_spelling(tmp_path):
    """必須キーの綴りを誤った場合も、その綴りを名指しする。

    「match が必要です」だけでは、既に書いてあるつもりの利用者に原因が伝わらない。
    """
    path = _pattern_override(tmp_path, 'mach: "sonnet", input: 3.0, output: 15.0')
    with pytest.raises(ValueError, match=re.escape("'model_prices.patterns[0].mach'")):
        load_config(path)


def test_all_unknown_pattern_keys_are_listed(tmp_path):
    """未知のキーが複数あればすべて挙げる（並びはキー名の昇順で固定）。"""
    path = _pattern_override(
        tmp_path, 'match: "sonnet", input: 3.0, output: 15.0, zzz: 1, aaa: 2')
    with pytest.raises(ValueError) as excinfo:
        load_config(path)

    message = str(excinfo.value)
    assert "patterns[0].aaa" in message and "patterns[0].zzz" in message
    assert message.index("patterns[0].aaa") < message.index("patterns[0].zzz")


def test_default_price_does_not_take_cache_read(tmp_path):
    """default に cache_read は書けない（既定のキー集合に無いのでエラーになる）。

    モデル別の倍率はパターン側で指定する。default に書けると、書いたのに効かない
    設定になる（既定の倍率は cache_multipliers.read が持つ）。
    """
    path = _override(tmp_path, "model_prices:\n  default:\n    cache_read: 0.025\n")
    with pytest.raises(ValueError, match="'model_prices.default.cache_read' は既定に存在しないキー"):
        load_config(path)


@pytest.mark.parametrize("value", ["computed", "net_spend", "auto", "Computed"])
def test_cost_basis_accepts_its_documented_values(tmp_path, value):
    """列挙の検証は算出基準の正しい値を弾かない（照合は小文字化して行う）。"""
    path = _override(tmp_path, f"cost_basis: {value}\n")
    assert load_config(path)["cost_basis"] == value


@pytest.mark.parametrize("text,where", [
    ("cost_basis:\n", "cost_basis"),
    ("decision:\n  hysteresis_months:\n", "decision.hysteresis_months"),
])
def test_null_value_is_rejected(tmp_path, text, where):
    """値を書き忘れた項目（YAML の空値）はエラーにする。

    None を既定へ被せると、以降の検証や計算が「設定した覚えのない値」で動く。
    """
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' の値が空です"):
        load_config(path)


def test_non_mapping_override_is_rejected(tmp_path):
    """トップレベルが辞書でない上書きファイルはエラーにする。"""
    path = _override(tmp_path, "- decision\n- seats\n")
    with pytest.raises(ValueError, match="設定のマッピングではありません"):
        load_config(path)


def test_explicit_missing_config_errors(tmp_path):
    """--config で明示したファイルが無ければ従来どおりエラー（黙って既定で走らせない）。"""
    with pytest.raises(FileNotFoundError, match="設定ファイルが見つかりません"):
        load_config(tmp_path / "nonexistent.yaml")


def test_config_that_is_not_a_regular_file_is_rejected(tmp_path, monkeypatch):
    """カレントの config.yaml がディレクトリなら、既定のみで続行せずエラーにする。

    「無ければ既定のみ」は存在しないときの話で、読めない何かがそこにある状態で
    黙って既定で走ると、上書きしたつもりの設定が効かないまま結果が出る。
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").mkdir()
    with pytest.raises(ValueError, match="通常のファイルではありません"):
        load_config()


@requires_symlink
def test_broken_symlink_config_is_rejected(tmp_path, monkeypatch):
    """リンク切れの config.yaml も「存在しない」とは扱わない。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").symlink_to(tmp_path / "missing.yaml")
    with pytest.raises(ValueError, match="通常のファイルではありません"):
        load_config()


def test_cli_reads_the_workspace_config(tmp_path, monkeypatch, capsys):
    """CLI も --config 省略時にカレントの config.yaml を読む（誤記はそこで落ちる）。"""
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "decision:\n  hysteresis_month: 3\n")
    (tmp_path / "input").mkdir()
    capsys.readouterr()

    assert main(["doctor", "--input-dir", "input"]) == 1
    assert "既定に存在しないキー" in capsys.readouterr().err


# ------------------------------------------------------- 入出力ディレクトリ（paths）


def test_paths_default_to_the_builtin_directories(tmp_path, monkeypatch):
    """設定を書かなければ、従来どおりカレントからの input / reports。"""
    monkeypatch.chdir(tmp_path)
    assert load_config()["paths"] == {"input": "input", "output": "reports"}


def test_paths_in_the_override_are_resolved_from_its_location(tmp_path):
    """上書きファイルに書いた相対パスは、そのファイルの置き場所が基準になる。

    ワークスペースをどのディレクトリから使っても同じ場所を指すようにするため。
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _write(ws / "config.yaml", "paths:\n  input: data\n  output: out\n")

    assert load_config(path)["paths"] == {
        "input": str(ws / "data"), "output": str(ws / "out")}


def test_paths_from_the_implicit_config_are_made_absolute(tmp_path, monkeypatch):
    """カレントの config.yaml を暗黙に読んだ場合も絶対パスにする。

    設定の親は `.` なので、絶対化しないと相対パスのまま残る。それでは「設定の置き場所が
    基準」ではなく、値を使う側のカレント基準になってしまう。
    """
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "paths:\n  input: data\n  output: out\n")
    paths = load_config()["paths"]

    assert Path(paths["input"]).is_absolute() and Path(paths["output"]).is_absolute()
    assert Path(paths["input"]) == Path.cwd() / "data"
    assert Path(paths["output"]) == Path.cwd() / "out"


def test_absolute_paths_in_the_override_are_kept(tmp_path):
    """絶対パスはそのまま使う（設定の置き場所で書き換えない）。"""
    target = tmp_path / "elsewhere" / "data"
    path = _override(tmp_path, f'paths:\n  input: "{target.as_posix()}"\n')

    assert load_config(path)["paths"]["input"] == str(target)


def test_home_relative_paths_in_the_override_are_expanded(tmp_path):
    """`~` はホームディレクトリに展開する。

    設定ファイルはシェルを介さないため、展開しないと `~` という名前のディレクトリを
    黙って指す（init-org ならそれを実際に作る）。
    """
    path = _override(tmp_path, "paths:\n  input: ~/seat-analysis-data/input\n")

    assert load_config(path)["paths"]["input"] == str(
        Path.home() / "seat-analysis-data" / "input")


@pytest.mark.parametrize("value,ambiguous", [
    ("D:data", True),        # D ドライブの「カレントディレクトリ」基準
    ("/foo", True),          # カレントドライブのルート基準
    ("C:/ws/data", False),   # 絶対パス
    ("C:\\ws\\data", False),
    ("data", False),
    ("../data", False),
])
def test_windows_paths_without_a_fixed_starting_point_are_ambiguous(value, ambiguous):
    """Windows のドライブ相対・ルートのみの表記を「起点が決まらない」と判定する。

    どちらもプロセスの状態（ドライブごとのカレント）で指す場所が変わる。判定そのものは
    OS に依らず検査できるよう、パスの種別を明示して確かめる。
    """
    assert _is_ambiguous_path(PureWindowsPath(value)) is ambiguous


@pytest.mark.parametrize("value", ["D:data", "/foo", "data", "../data"])
def test_posix_paths_are_never_ambiguous(value):
    """POSIX では `D:data` はただの相対名で `/foo` は絶対パス（誤検出させない）。"""
    assert _is_ambiguous_path(PurePosixPath(value)) is False


@pytest.mark.skipif(os.name != "nt", reason="ドライブ相対パスは Windows でしか作れない")
def test_a_drive_relative_path_in_the_override_is_rejected(tmp_path):
    """起点が決まらないパスは、黙って別の場所を指す前に止める。"""
    path = _override(tmp_path, "paths:\n  input: D:data\n")
    with pytest.raises(ValueError, match="曖昧なパス"):
        load_config(path)


@pytest.mark.skipif(os.name == "nt", reason="Windows ではドライブ相対として拒否される")
def test_a_name_with_a_colon_stays_a_relative_name_on_posix(tmp_path):
    """POSIX では `:` を含む名前も普通のディレクトリ名として通す。"""
    path = _override(tmp_path, "paths:\n  input: D:data\n")
    assert load_config(path)["paths"]["input"] == str(tmp_path / "D:data")


def test_an_ambiguous_path_stops_the_load(tmp_path, monkeypatch):
    """曖昧と判定した値はロードの時点で止める（判定と停止がつながっていること）。

    実際に曖昧になる書き方は Windows でしか作れないため、判定だけを差し替えて確かめる。
    """
    monkeypatch.setattr(config, "_is_ambiguous_path", lambda path: True)
    path = _override(tmp_path, "paths:\n  input: somewhere\n")

    with pytest.raises(ValueError, match="曖昧なパス") as e:
        load_config(path)
    # どの設定のどのキーに何と書いたかが分かる
    assert all(x in str(e.value) for x in (str(path), "paths.input", "somewhere"))


def test_the_packaged_default_is_detected_without_resolve(monkeypatch):
    """resolve できない環境でも、相対表記の組み込み既定を既定と判定する。

    上書きと誤って扱うと、paths がプログラムのインストール先を基準に書き換えられる。
    """
    def boom(self, strict=False):
        raise OSError("解決できない")

    monkeypatch.setattr(Path, "resolve", boom)
    monkeypatch.chdir(PACKAGE_CONFIG_PATH.parent.parent)
    relative = Path(PACKAGE_CONFIG_PATH.parent.name) / PACKAGE_CONFIG_PATH.name

    assert load_config(relative)["paths"] == {"input": "input", "output": "reports"}


def test_the_packaged_default_keeps_current_directory_paths(tmp_path, monkeypatch):
    """--config で組み込み既定そのものを指しても、入出力先はカレント基準のまま。

    ここだけ「設定ファイルの隣」を基準にすると、プログラムのインストール先を入力元に
    してしまう。既定を明示的に指す形はテスト全体が使っている（conftest の CONFIG）。
    """
    monkeypatch.chdir(tmp_path)
    assert load_config(PACKAGE_CONFIG_PATH)["paths"] == {
        "input": "input", "output": "reports"}

    # 書き方（相対指定）で判定が変わらない
    monkeypatch.chdir(PACKAGE_CONFIG_PATH.parent.parent)
    relative = Path(PACKAGE_CONFIG_PATH.parent.name) / PACKAGE_CONFIG_PATH.name
    assert load_config(relative)["paths"] == {"input": "input", "output": "reports"}


@pytest.mark.parametrize("text,where", [
    ('paths:\n  input: ""\n', "paths.input"),
    ("paths:\n  output: 3\n", "paths.output"),
])
def test_paths_that_are_not_usable_directories_are_rejected(tmp_path, text, where):
    """空文字や数値はディレクトリにならない（空文字はカレントとして解決されてしまう）。"""
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"{where} は空でない文字列が必要です"):
        load_config(path)


@pytest.mark.parametrize("override", [None, "decision:\n  hysteresis_months: 3\n"])
def test_cli_falls_back_to_the_current_directory(tmp_path, monkeypatch, override):
    """paths を書かない限り、入出力はカレントの input/ と reports/ のまま。"""
    ws = tmp_path / "ws"
    _org_input(ws / "input")
    if override is not None:
        _override(ws, override)
    monkeypatch.chdir(ws)

    assert main(["analyze", "--month", MONTH]) == 0
    assert out_file(ws / "reports", REPORT, month=MONTH).is_file()


def test_cli_uses_the_paths_from_the_workspace_config(tmp_path, monkeypatch):
    """フラグを省いたら config.yaml の paths を使う。"""
    ws = tmp_path / "ws"
    _org_input(ws / "data")
    _override(ws, "paths:\n  input: data\n  output: out\n")
    monkeypatch.chdir(ws)

    assert main(["analyze", "--month", MONTH]) == 0
    assert out_file(ws / "out", REPORT, month=MONTH).is_file()
    assert not (ws / "reports").exists()


def test_cli_dir_flags_win_over_the_workspace_config(tmp_path, monkeypatch):
    """フラグを明示したらそちらが勝つ（設定より優先）。"""
    ws = tmp_path / "ws"
    _org_input(ws / "data", org="org-a")
    _org_input(tmp_path / "given", org="org-b")
    _override(ws, "paths:\n  input: data\n  output: out\n")
    monkeypatch.chdir(ws)

    assert main([
        "analyze", "--month", MONTH,
        "--input-dir", str(tmp_path / "given"), "--output-dir", str(tmp_path / "given-out"),
    ]) == 0
    assert out_file(tmp_path / "given-out", REPORT, org="org-b", month=MONTH).is_file()
    assert not (ws / "out").exists()


def test_doctor_uses_the_paths_from_the_workspace_config(tmp_path, monkeypatch, capsys):
    """出力を書かないコマンドも同じ規則で入力先を決める。"""
    ws = tmp_path / "ws"
    _org_input(ws / "data")
    _override(ws, "paths:\n  input: data\n")
    monkeypatch.chdir(ws)
    capsys.readouterr()

    assert main(["doctor", "--month", MONTH]) == 0
    assert "org-a" in capsys.readouterr().out


def test_cli_resolves_config_paths_from_the_config_location(tmp_path, monkeypatch):
    """--config で別の場所の設定を読んでも、相対パスはその設定の隣を指す。"""
    ws = tmp_path / "ws"
    _org_input(ws / "data")
    config_path = _override(ws, "paths:\n  input: data\n  output: out\n")
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "data").mkdir(parents=True)   # カレント側の同名ディレクトリは見ない
    monkeypatch.chdir(elsewhere)

    assert main(["analyze", "--config", str(config_path), "--month", MONTH]) == 0
    assert out_file(ws / "out", REPORT, month=MONTH).is_file()
    assert not (elsewhere / "out").exists()


# ------------------------------------------------------- ワークスペースの雛形（init）


def test_init_creates_workspace(tmp_path, monkeypatch, capsys):
    """init は入力ディレクトリと、差分だけを書く設定ファイルの雛形を作る。"""
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()

    assert main(["init"]) == 0
    assert (tmp_path / "input").is_dir()
    config_path = tmp_path / "config.yaml"
    assert config_path.is_file()
    # 雛形は全行コメント（＝上書きなし）なので、そのままでも既定と同じ結果になる
    assert load_config() == load_config(PACKAGE_CONFIG_PATH)
    assert b"\r" not in config_path.read_bytes()
    out = capsys.readouterr().out
    assert "init-org" in out and "analyze" in out


def test_init_custom_input_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--input-dir", "data"]) == 0
    assert (tmp_path / "data").is_dir()


def test_init_is_repeatable_and_keeps_existing_config(tmp_path, monkeypatch, capsys):
    """既存の設定ファイルは上書きしない（記入済みの組織固有設定を消さない）。"""
    monkeypatch.chdir(tmp_path)
    written = _override(tmp_path, "decision:\n  hysteresis_months: 3\n")
    capsys.readouterr()

    assert main(["init"]) == 0
    assert written.read_text(encoding="utf-8") == "decision:\n  hysteresis_months: 3\n"
    assert "既存のため変更しません" in capsys.readouterr().out


def test_init_rejects_a_config_that_is_not_a_regular_file(tmp_path, monkeypatch, capsys):
    """ディレクトリを「既存の設定」として扱わない（雛形が作られたと誤解させない）。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").mkdir()
    capsys.readouterr()

    assert main(["init"]) == 1
    assert "通常のファイルではありません" in capsys.readouterr().err


def test_init_creates_gitignore(tmp_path, monkeypatch, capsys):
    """ワークスペースが git 管理下でも、実データと組織固有の設定が入らないようにする。"""
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()

    assert main(["init"]) == 0
    raw = (tmp_path / ".gitignore").read_bytes()
    assert b"\r" not in raw
    lines = raw.decode("utf-8").splitlines()
    assert lines[0].startswith("#")
    assert {"/config.yaml", "/input/", "/reports/"} <= set(lines)
    assert ".gitignore" in capsys.readouterr().out


def test_init_gitignore_follows_the_input_dir_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--input-dir", "data"]) == 0
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/data/" in lines
    assert "/input/" not in lines


def test_init_follows_the_paths_in_an_existing_config(tmp_path, monkeypatch):
    """記入済みの config.yaml があれば、その paths のディレクトリを作って除外する。

    雛形の作成先と、以降の分析が読み書きする場所を食い違わせない。
    """
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "paths:\n  input: data\n  output: out\n")

    assert main(["init"]) == 0
    assert (tmp_path / "data").is_dir()
    assert not (tmp_path / "input").exists()
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"/config.yaml", "/data/", "/out/"} <= set(lines)
    assert "/input/" not in lines and "/reports/" not in lines


def test_init_input_dir_flag_wins_over_the_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "paths:\n  input: data\n  output: out\n")

    assert main(["init", "--input-dir", "given"]) == 0
    assert (tmp_path / "given").is_dir()
    assert not (tmp_path / "data").exists()
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"/given/", "/out/"} <= set(lines)
    assert "/data/" not in lines


def test_init_gitignore_relativizes_an_absolute_input_dir(tmp_path, monkeypatch):
    """ワークスペース配下を絶対パスで指しても、相対の行になる。

    .gitignore のパターンはそれが置かれたディレクトリからの相対でしか書けないため、
    絶対パスをそのまま書くと何にも一致しない行になる。
    """
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--input-dir", str(tmp_path / "data")]) == 0
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/data/" in lines
    assert not any(line.startswith("//") for line in lines)


def test_init_reports_an_input_dir_outside_the_workspace(tmp_path, monkeypatch, capsys):
    """ワークスペースの外を指した入力ディレクトリは行にできないので、そう伝える。

    書けない行を書いたことにすると、保護されていないのに保護したように見える。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    capsys.readouterr()

    assert main(["init", "--input-dir", str(tmp_path / "outside")]) == 0
    lines = (workspace / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"/config.yaml", "/reports/"} <= set(lines)
    assert not any("outside" in line for line in lines)
    assert ".gitignore の対象外" in capsys.readouterr().out


def test_init_reports_an_output_dir_outside_the_workspace(tmp_path, monkeypatch, capsys):
    """出力先も、ワークスペースの外を指していれば行にできないと伝える。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = (tmp_path / "outside").as_posix()
    _write(workspace / "config.yaml", f'paths:\n  output: "{outside}"\n')
    monkeypatch.chdir(workspace)
    capsys.readouterr()

    assert main(["init"]) == 0
    lines = (workspace / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"/config.yaml", "/input/"} <= set(lines)
    assert not any("outside" in line for line in lines)
    out = capsys.readouterr().out
    assert "出力ディレクトリ" in out and ".gitignore の対象外" in out


def test_init_gitignore_escapes_pattern_characters(tmp_path, monkeypatch):
    """名前に含まれる `*` や `[` はパターンとして解釈されないようにする。"""
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--input-dir", "in[1]put"]) == 0
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/in\\[1\\]put/" in lines


@requires_git
def test_gitignore_entries_are_effective_in_git(tmp_path, monkeypatch):
    """書いた行が git に意図どおり解釈される（除外の実効を git 自身に確かめる）。

    エスケープの規則は git の側にあるので、生成した文字列を見るだけでは
    「保護したつもり」で終わりうる。
    """
    env = _git_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--input-dir", "in[1]put"]) == 0
    for rel in ("in[1]put/spend.csv", "i1put/other.csv", "config.yaml"):
        _touch(tmp_path / rel)

    assert _git_ignores(tmp_path, env, "in[1]put/spend.csv")   # 名前どおりに一致する
    assert _git_ignores(tmp_path, env, "config.yaml")
    # 文字クラスとして解釈されていない
    assert not _git_ignores(tmp_path, env, "i1put/other.csv")


def test_init_rejects_a_gitignore_that_is_not_a_regular_file(tmp_path, monkeypatch, capsys):
    """ディレクトリの .gitignore は書ける形ではない。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".gitignore").mkdir()
    capsys.readouterr()

    assert main(["init"]) == 1
    assert "通常のファイルではありません" in capsys.readouterr().err


@requires_symlink
def test_init_rejects_a_symlinked_gitignore(tmp_path, monkeypatch, capsys):
    """symlink の .gitignore は、リンク先が通常ファイルでも拒否する。

    git は symlink の .gitignore を除外設定として読まないため、追記できても保護に
    ならない。成功したように見せない。
    """
    monkeypatch.chdir(tmp_path)
    target = _write(tmp_path / "ignore-rules", "/input/\n")
    (tmp_path / ".gitignore").symlink_to(target)
    capsys.readouterr()

    assert main(["init"]) == 1
    assert "通常のファイルではありません" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == "/input/\n"  # リンク先も書き換えない


def test_init_appends_only_the_missing_gitignore_entries(tmp_path, monkeypatch):
    """既存の .gitignore は残し、足りない行だけを足す（照合は行の完全一致）。"""
    monkeypatch.chdir(tmp_path)
    head = "# 利用者が書いた行\n.venv/\n/input/\n"
    path = _write(tmp_path / ".gitignore", head)

    assert main(["init"]) == 0
    text = path.read_text(encoding="utf-8")
    assert text.startswith(head)
    lines = text.splitlines()
    assert lines.count("/input/") == 1
    assert "/config.yaml" in lines and "/reports/" in lines


@requires_git
def test_init_adds_an_effective_line_beside_an_ineffective_one(tmp_path, monkeypatch, capsys):
    """git が除外として読まない行は「設定済み」と数えない。

    先頭の空白はパターンの一部になるため `  /input/` は input/ を除外しない。
    見た目の同じ行を数えると、保護がないまま「そろっている」と表示してしまう。
    """
    env = _git_repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / ".gitignore", "  /input/\n")
    capsys.readouterr()

    assert main(["init"]) == 0
    lines = (tmp_path / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "  /input/" in lines   # 利用者が書いた行は消さない
    assert "/input/" in lines     # 効く行を足す
    assert "行を追記" in capsys.readouterr().out

    _touch(tmp_path / "input" / "spend.csv")
    assert _git_ignores(tmp_path, env, "input/spend.csv")


def test_init_leaves_a_complete_gitignore_untouched(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = _write(tmp_path / ".gitignore", "/config.yaml\n/input/\n/reports/\n")
    before = path.read_bytes()
    capsys.readouterr()

    assert main(["init"]) == 0
    assert path.read_bytes() == before
    assert "変更なし" in capsys.readouterr().out


def test_init_appends_lf_lines_to_a_crlf_gitignore(tmp_path, monkeypatch):
    """既存の改行の形は変えず、足す行は LF で書く。"""
    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".gitignore"
    path.write_bytes(b"/input/\r\n")

    assert main(["init"]) == 0
    raw = path.read_bytes()
    assert raw.startswith(b"/input/\r\n")
    assert raw.count(b"\r\n") == 1


def test_init_appends_to_a_gitignore_without_a_trailing_newline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".gitignore"
    path.write_bytes(b"/input/")

    assert main(["init"]) == 0
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "/input/"          # 行が連結されない
    assert "/config.yaml" in lines


def test_init_org_follows_the_paths_in_the_workspace_config(tmp_path, monkeypatch):
    """組織の雛形も config.yaml の paths の下に作る（分析が読む場所と揃える）。"""
    monkeypatch.chdir(tmp_path)
    _override(tmp_path, "paths:\n  input: data\n  output: out\n")

    assert main(["init-org", "org-x"]) == 0
    assert (tmp_path / "data" / "org-x" / "spend").is_dir()
    assert (tmp_path / "out" / "org-x").is_dir()
    assert not (tmp_path / "input").exists()


def test_workspace_template_has_no_effective_settings():
    """雛形は全行コメント（値を書いた行が無い）。

    値が入っていると、init しただけで既定を上書きした状態になり、プログラムの更新で
    配った単価がその項目だけ効かなくなる。
    """
    assert yaml.safe_load(WORKSPACE_CONFIG_TEMPLATE.read_text(encoding="utf-8")) is None


# ------------------------------------------------------- バージョン表示


def test_version_flag_prints_version(capsys):
    """--version はバージョン文字列を出して終了コード 0 で終わる。"""
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert "seat-analyzer" in capsys.readouterr().out


# ------------------------------------------- GitHub 分析の有効化（organizations）


# claude_export を書かなかった組織・workspace の区画（不活性を表す雛形の既定）
UNSET_CLAUDE_EXPORT = {"profile": "", "org_id": "", "kinds": ["members", "spend", "code"]}

# otel を書かなかった組織の区画（不活性を表す雛形の既定）
UNSET_OTEL = {
    "bigquery": {"project": "", "dataset": "", "logs_table": ""},
    "organization_ids": [],
}

# cross_org を書かなかった組織の区画（指定なしを表す雛形の既定）
UNSET_CROSS_ORG = {"early": [], "rollout": ""}


def test_organizations_accepts_names_that_are_not_in_the_default(tmp_path):
    """organizations の直下だけは利用者が決めるキー（組織名）を書ける。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    github_org: example-org\n"
        "  another-example:\n"
        "    github_org: Another-Example-1\n"
    ))

    # 書かなかったキーは雛形の既定（未指定を表す値）で埋まる
    assert load_config(path)["organizations"] == {
        "example": {
            "github_org": "example-org",
            "workspaces": {},
            "secondary_breakeven_usd": None,
            "claude_export": UNSET_CLAUDE_EXPORT,
            "otel": UNSET_OTEL,
            "cross_org": UNSET_CROSS_ORG,
        },
        "another-example": {
            "github_org": "Another-Example-1",
            "workspaces": {},
            "secondary_breakeven_usd": None,
            "claude_export": UNSET_CLAUDE_EXPORT,
            "otel": UNSET_OTEL,
            "cross_org": UNSET_CROSS_ORG,
        },
    }


def test_organizations_is_empty_by_default():
    """既定では1組織も有効になっていない（書かなければ GitHub の処理は一切起きない）。"""
    assert load_config(PACKAGE_CONFIG_PATH)["organizations"] == {}


@pytest.mark.parametrize("text,where", [
    ("organizations:\n  example:\n    github_orgs: example-org\n",
     "organizations.example.github_orgs"),
    ("organizations:\n  example:\n    github_org: example-org\n    note: x\n",
     "organizations.example.note"),
])
def test_unknown_key_inside_an_organization_is_rejected(tmp_path, text, where):
    """動的なのはキーの名前だけで、エントリの中身は従来どおり閉じた集合。"""
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は既定に存在しないキー"):
        load_config(path)


def test_empty_github_org_value_is_rejected(tmp_path):
    path = _override(tmp_path, "organizations:\n  example:\n    github_org:\n")
    with pytest.raises(ValueError, match="'organizations.example.github_org' の値が空です"):
        load_config(path)


@pytest.mark.parametrize("text,where,want", [
    ("organizations:\n  example: example-org\n", "organizations.example", "辞書"),
    ("organizations:\n  example:\n    github_org: [a]\n",
     "organizations.example.github_org", "値"),
])
def test_organization_entry_kind_mismatch_is_rejected(tmp_path, text, where, want):
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は{want}で指定してください"):
        load_config(path)


@pytest.mark.parametrize("value", [
    "example_org",      # Organization 名にアンダースコアは使えない
    "-example",
    "example--org",
    '"example/org"',    # 経路を差し替えられる字句
    '" "',
])
def test_unreadable_github_org_name_is_rejected(tmp_path, value):
    """GitHub の Organization 名として読めない値をロード時に止める。

    通すとそのままリクエストのパスへ入り、「参照できません」とだけ報告されて設定の
    書き間違いだと分からなくなる。
    """
    path = _override(tmp_path, f"organizations:\n  example:\n    github_org: {value}\n")
    with pytest.raises(
        ValueError, match="organizations.example.github_org は GitHub の Organization 名"
    ):
        load_config(path)


def test_github_org_can_be_omitted(tmp_path):
    """github_org は任意。書かない組織は GitHub 分析の対象にならない。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    cfg = load_config(path)
    assert cfg["organizations"]["example"]["github_org"] == ""
    assert gated_orgs(cfg) == {}


def test_github_org_enables_only_organizations_that_declare_it(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    github_org: example-org\n"
        "  another-example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    assert gated_orgs(load_config(path)) == {"example": "example-org"}


# ------------------------------------------------- 複数 workspace（organizations.workspaces）


def test_workspaces_accepts_one_entry(tmp_path):
    """1つだけ書くのも許す（従来レイアウトからの移行を検証する手段）。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    assert load_config(path)["organizations"]["example"]["workspaces"] == {
        "main": {
            "primary": True,
            "label": "",
            "fixed_seat": "",
            "credit_limit_default_usd": None,
            "evaluation_months": None,
            "claude_export": UNSET_CLAUDE_EXPORT,
        },
    }


def test_workspaces_accepts_two_entries_with_all_keys(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    secondary_breakeven_usd: 125.0\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "        label: 主スペース\n"
        "      second:\n"
        "        label: 副スペース\n"
        "        fixed_seat: premium\n"
        "        credit_limit_default_usd: 0\n"
        "        evaluation_months: 2\n"
    ))
    entry = load_config(path)["organizations"]["example"]
    assert entry["secondary_breakeven_usd"] == 125.0
    assert entry["workspaces"]["main"]["primary"] is True
    assert entry["workspaces"]["main"]["label"] == "主スペース"
    assert entry["workspaces"]["second"]["primary"] is False
    assert entry["workspaces"]["second"]["fixed_seat"] == "premium"
    assert entry["workspaces"]["second"]["credit_limit_default_usd"] == 0
    assert entry["workspaces"]["second"]["evaluation_months"] == 2


@pytest.mark.parametrize("text,where", [
    ("organizations:\n  example:\n    workspaces:\n      main:\n        primaly: true\n",
     "organizations.example.workspaces.main.primaly"),
    (("organizations:\n  example:\n    workspaces:\n      main:\n"
      "        primary: true\n        note: x\n"),
     "organizations.example.workspaces.main.note"),
])
def test_unknown_key_inside_a_workspace_is_rejected(tmp_path, text, where):
    """動的なのは組織名と workspace 名だけで、その中身は従来どおり閉じた集合。"""
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は既定に存在しないキー"):
        load_config(path)


@pytest.mark.parametrize("text,where,want", [
    ("organizations:\n  example:\n    workspaces: main\n",
     "organizations.example.workspaces", "辞書"),
    ("organizations:\n  example:\n    workspaces:\n      main: true\n",
     "organizations.example.workspaces.main", "辞書"),
    ("organizations:\n  example:\n    workspaces:\n      main:\n        label: [a]\n",
     "organizations.example.workspaces.main.label", "値"),
])
def test_workspace_entry_kind_mismatch_is_rejected(tmp_path, text, where, want):
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{where}' は{want}で指定してください"):
        load_config(path)


def test_empty_workspace_value_is_rejected(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n  example:\n    workspaces:\n      main:\n        primary:\n"
    ))
    with pytest.raises(
        ValueError, match="'organizations.example.workspaces.main.primary' の値が空です"
    ):
        load_config(path)


@pytest.mark.parametrize("value", ["standard", "premium"])
def test_fixed_seat_accepts_seat_types(tmp_path, value):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        f"        fixed_seat: {value}\n"
    ))
    assert (
        load_config(path)["organizations"]["example"]["workspaces"]["main"]["fixed_seat"]
        == value
    )


@pytest.mark.parametrize("value", ["Premium", "pro", "1"])
def test_fixed_seat_rejects_other_values(tmp_path, value):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        f"        fixed_seat: {value}\n"
    ))
    with pytest.raises(
        ValueError,
        match="organizations.example.workspaces.main.fixed_seat は standard / premium",
    ):
        load_config(path)


def test_missing_primary_workspace_is_rejected(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        label: 主スペース\n"
        "      second: {}\n"
    ))
    with pytest.raises(ValueError, match="primary: true の workspace がありません"):
        load_config(path)


def test_duplicated_workspace_label_is_rejected(tmp_path):
    """レポートは workspace を表示名だけで示すので、組織内で同じ表示名を許さない。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "        label: スペース\n"
        "      second:\n"
        "        label: スペース\n"
    ))
    with pytest.raises(ValueError, match="「スペース」が重複しています（main / second）"):
        load_config(path)


def test_label_equal_to_another_workspace_name_is_rejected(tmp_path):
    """省略した表示名はディレクトリ名になるので、それとの衝突も重複として止める。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "      second:\n"
        "        label: main\n"
    ))
    with pytest.raises(ValueError, match="「main」が重複しています（main / second）"):
        load_config(path)


def test_same_label_in_different_orgs_is_allowed(tmp_path):
    """一意にするのは組織の中だけ（組織ごとに別のレポートになるため）。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "        label: 主スペース\n"
        "  other:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "        label: 主スペース\n"
    ))
    assert load_config(path)["organizations"]["other"]["workspaces"]["main"]["label"] == "主スペース"


def test_duplicated_primary_workspace_is_rejected(tmp_path):
    """0個と2個以上は原因が違うので別の文言にする。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "      second:\n"
        "        primary: true\n"
    ))
    with pytest.raises(ValueError, match="primary: true が複数あります（main / second）"):
        load_config(path)


@pytest.mark.parametrize("value,ok", [("0.01", True), ("0", False), ("-1", False),
                                      (".inf", False)])
def test_secondary_breakeven_usd_boundary(tmp_path, value, ok):
    path = _override(tmp_path, f"organizations:\n  example:\n"
                               f"    secondary_breakeven_usd: {value}\n")
    if ok:
        assert load_config(path)["organizations"]["example"][
            "secondary_breakeven_usd"] == 0.01
        return
    with pytest.raises(
        ValueError,
        match="organizations.example.secondary_breakeven_usd は 0 より大きい有限な数値",
    ):
        load_config(path)


@pytest.mark.parametrize("key,value,message", [
    ("credit_limit_default_usd", "-1", "は 0 以上の有限な数値が必要です"),
    ("credit_limit_default_usd", ".nan", "は 0 以上の有限な数値が必要です"),
    ("evaluation_months", "0", "は 1 以上の整数が必要です"),
    ("evaluation_months", "1.5", "は 1 以上の整数が必要です"),
    ("evaluation_months", "true", "は 1 以上の整数が必要です"),
])
def test_workspace_numeric_settings_are_validated(tmp_path, key, value, message):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        f"        {key}: {value}\n"
    ))
    with pytest.raises(
        ValueError, match=f"organizations.example.workspaces.main.{key} {message}"
    ):
        load_config(path)


def test_primary_must_be_boolean(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n  example:\n    workspaces:\n      main:\n        primary: 1\n"
    ))
    with pytest.raises(
        ValueError, match="organizations.example.workspaces.main.primary は真偽値"
    ):
        load_config(path)


@pytest.mark.parametrize("workspace,fragment", [
    ("a/b", "使えない文字"),
    ('"/tmp/workspace-demo"', "使えない文字"),
    ("summary", "予約"),
    ("spend", "予約"),
    (".hidden", "不正"),
    ("NUL", "予約デバイス名"),
])
def test_workspace_name_follows_the_org_name_rules(tmp_path, workspace, fragment):
    """workspace 名はディレクトリ名になるため、規則は組織名と同じ。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        f"      {workspace}:\n"
        "        primary: true\n"
    ))
    with pytest.raises(ValueError) as excinfo:
        load_config(path)
    message = str(excinfo.value)
    assert "workspaces" in message and fragment in message


def test_workspace_names_that_collide_are_rejected(tmp_path):
    """大文字小文字だけが違う名前は、同じディレクトリを指す環境がある。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "      Main: {}\n"
    ))
    with pytest.raises(
        ValueError, match="organizations.example.workspaces の名前が衝突しています"
    ):
        load_config(path)


def test_valid_workspace_names_are_accepted(tmp_path):
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "      副スペース: {}\n"
    ))
    assert sorted(
        load_config(path)["organizations"]["example"]["workspaces"]) == ["main", "副スペース"]


# ----------------------------------------- claude.ai からの CSV 取得（claude_export）


# 合成の組織 UUID（実在の組織を指さない）
CLAUDE_UUID1 = "00000000-0000-4000-8000-000000000001"
CLAUDE_UUID2 = "00000000-0000-4000-8000-000000000002"
CLAUDE_UUID3 = "00000000-0000-4000-8000-000000000003"


def _claude_org(body: str, org: str = "example") -> str:
    """organizations.<org>.claude_export に body（区画の中身の行）を書いた上書き。"""
    lines = "".join(f"      {line}\n" for line in body.splitlines())
    return f"organizations:\n  {org}:\n    claude_export:\n{lines}"


def _claude_workspaces(main: str, second: str = "") -> str:
    """main / second の2 workspace に claude_export の区画を書いた上書き。"""
    def block(body: str) -> str:
        if not body:
            return ""
        return "        claude_export:\n" + "".join(
            f"          {line}\n" for line in body.splitlines())

    return (
        "organizations:\n"
        "  example2:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        + block(main)
        + "      second:\n"
        "        label: 副スペース\n"
        + block(second)
    )


def test_claude_export_defaults():
    """既定では共通設定だけがあり、どの組織も取得の対象になっていない。"""
    cfg = load_config(PACKAGE_CONFIG_PATH)
    assert cfg["claude_export"] == {
        "chrome_path": "",
        "profiles_dir": "~/.seat-analyzer/profiles",
        "staging_dir": "~/.seat-analyzer/exports",
        "timeout_minutes": 15,
        "login_warning_days": 3,
    }


def test_claude_export_at_the_organization_level(tmp_path):
    path = _override(tmp_path, _claude_org(
        f"profile: corp\norg_id: {CLAUDE_UUID1}\nkinds: [spend, code]"))
    assert load_config(path)["organizations"]["example"]["claude_export"] == {
        "profile": "corp", "org_id": CLAUDE_UUID1, "kinds": ["spend", "code"],
    }


def test_claude_export_kinds_default_to_all_three(tmp_path):
    path = _override(tmp_path, _claude_org(f"profile: corp\norg_id: {CLAUDE_UUID1}"))
    assert load_config(path)["organizations"]["example"]["claude_export"]["kinds"] == [
        "members", "spend", "code"]


def test_claude_export_per_workspace(tmp_path):
    path = _override(tmp_path, _claude_workspaces(
        f"profile: corp\norg_id: {CLAUDE_UUID2}",
        f"profile: corp\norg_id: {CLAUDE_UUID3}\nkinds: [members]",
    ))
    workspaces = load_config(path)["organizations"]["example2"]["workspaces"]
    assert workspaces["main"]["claude_export"]["org_id"] == CLAUDE_UUID2
    assert workspaces["second"]["claude_export"]["kinds"] == ["members"]


def test_claude_export_accepts_an_upper_case_uuid(tmp_path):
    path = _override(tmp_path, _claude_org(
        "profile: corp\norg_id: 00000000-0000-4ABC-8DEF-000000000001"))
    load_config(path)


def test_claude_export_entries_do_not_share_the_template(tmp_path):
    """書かなかった区画は組織ごとの複製で、雛形そのものや他の組織と共有しない。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    github_org: example-org\n"
        "  example2:\n"
        "    github_org: example-org2\n"
    ))
    organizations = load_config(path)["organizations"]
    organizations["example"]["claude_export"]["kinds"].append("x")
    assert organizations["example2"]["claude_export"]["kinds"] == ["members", "spend", "code"]
    assert load_config(path)["organizations"]["example"]["claude_export"]["kinds"] == [
        "members", "spend", "code"]


# org_id の無い区画に値を書いたときのエラー
_NO_ORG_ID = "organizations.example.claude_export に org_id がありません"
_BAD_KINDS = "organizations.example.claude_export.kinds は members / spend / code"


def test_claude_export_profile_without_org_id_is_rejected(tmp_path):
    """profile だけを書いた区画を黙って不活性にしない。"""
    path = _override(tmp_path, _claude_org("profile: corp"))
    with pytest.raises(ValueError, match=_NO_ORG_ID) as excinfo:
        load_config(path)
    assert "使わない組織では claude_export を書かないでください" in str(excinfo.value)


@pytest.mark.parametrize("value,kinds_error", [
    ("[]", True),
    ("[spend]", False),
    ("[code, spend, members]", False),   # 既定と並びだけが違う
    ("[null]", True),
])
def test_claude_export_kinds_without_org_id_are_rejected(tmp_path, value, kinds_error):
    """kinds だけを書いた区画も不活性にせず止める。kinds の中身は不活性でも検査する。"""
    path = _override(tmp_path, _claude_org(f"kinds: {value}"))
    with pytest.raises(ValueError, match=_NO_ORG_ID) as excinfo:
        load_config(path)
    assert (_BAD_KINDS in str(excinfo.value)) is kinds_error


def test_claude_export_without_values_is_inactive(tmp_path):
    """既定のままの区画（空の辞書・空の org_id・既定の kinds）は不活性で、エラーにしない。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example:\n"
        "    claude_export: {}\n"
        "  example2:\n"
        "    claude_export:\n"
        '      org_id: ""\n'
        "      kinds: [members, spend, code]\n"
    ))
    assert load_config(path)["organizations"]["example2"]["claude_export"]["org_id"] == ""


@pytest.mark.parametrize("value", [
    "00000000-0000-4000-8000-00000000000",      # 桁が足りない
    "00000000000040008000000000000001",         # 区切りが無い
    "0000000g-0000-4000-8000-000000000001",     # 16進でない
    '" 00000000-0000-4000-8000-000000000001"',
])
def test_claude_export_org_id_must_be_a_uuid(tmp_path, value):
    path = _override(tmp_path, _claude_org(f"profile: corp\norg_id: {value}"))
    with pytest.raises(
        ValueError, match="organizations.example.claude_export.org_id は claude.ai の組織 UUID"
    ):
        load_config(path)


def test_claude_export_org_id_must_be_a_string(tmp_path):
    path = _override(tmp_path, _claude_org("profile: corp\norg_id: 123"))
    with pytest.raises(ValueError, match="claude_export.org_id は文字列が必要です"):
        load_config(path)


@pytest.mark.parametrize("value", ['""', "a/b", '"a b"', ".", "..", "日本", '"..\\\\x"'])
def test_claude_export_profile_must_be_a_directory_name(tmp_path, value):
    path = _override(tmp_path, _claude_org(f"profile: {value}\norg_id: {CLAUDE_UUID1}"))
    with pytest.raises(
        ValueError, match="organizations.example.claude_export.profile は英数字と"
    ):
        load_config(path)


@pytest.mark.parametrize("value", ["profile.v2", "corp_main", "Corp-1"])
def test_claude_export_profile_accepts_directory_names(tmp_path, value):
    path = _override(tmp_path, _claude_org(f"profile: {value}\norg_id: {CLAUDE_UUID1}"))
    assert load_config(path)["organizations"]["example"]["claude_export"]["profile"] == value


@pytest.mark.parametrize("value", ["[]", "[members, foo]", "[members, members]", "[1]"])
def test_claude_export_kinds_are_validated(tmp_path, value):
    path = _override(tmp_path, _claude_org(
        f"profile: corp\norg_id: {CLAUDE_UUID1}\nkinds: {value}"))
    with pytest.raises(
        ValueError, match="organizations.example.claude_export.kinds は members / spend / code"
    ):
        load_config(path)


def test_claude_export_in_a_workspace_is_validated(tmp_path):
    path = _override(tmp_path, _claude_workspaces("profile: corp\norg_id: x"))
    with pytest.raises(
        ValueError,
        match="organizations.example2.workspaces.main.claude_export.org_id は claude.ai",
    ):
        load_config(path)


def test_claude_export_at_the_organization_level_of_a_nested_org_is_rejected(tmp_path):
    """入れ子レイアウトの組織は workspace ごとに書く（組織直下からは配置先が決まらない）。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  example2:\n"
        "    claude_export:\n"
        "      profile: corp\n"
        f"      org_id: {CLAUDE_UUID1}\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
    ))
    with pytest.raises(
        ValueError,
        match="organizations.example2.claude_export は workspaces を持つ組織には書けません",
    ):
        load_config(path)


def test_claude_export_same_org_id_twice_is_rejected(tmp_path):
    """同じスペースを2つの配置先へ落とさない（大文字小文字の違いも同じ UUID）。"""
    path = _override(tmp_path, (
        _claude_org(f"profile: corp\norg_id: {CLAUDE_UUID1}")
        + "  example2:\n"
        "    workspaces:\n"
        "      main:\n"
        "        primary: true\n"
        "        claude_export:\n"
        "          profile: corp\n"
        f"          org_id: {CLAUDE_UUID1.replace('-4000-', '-4AAA-')}\n"
        "      second:\n"
        "        claude_export:\n"
        "          profile: corp\n"
        f"          org_id: {CLAUDE_UUID1.replace('-4000-', '-4aaa-')}\n"
    ))
    with pytest.raises(ValueError, match="複数の区画に書かれています") as excinfo:
        load_config(path)
    assert ("organizations.example2.workspaces.main.claude_export / "
            "organizations.example2.workspaces.second.claude_export") in str(excinfo.value)


@pytest.mark.parametrize("text,where", [
    (_claude_org(f"profile: corp\norg_id: {CLAUDE_UUID1}\norgid: x"),
     "organizations.example.claude_export.orgid"),
    (_claude_workspaces(f"profile: corp\norg_id: {CLAUDE_UUID2}\nkind: [spend]"),
     "organizations.example2.workspaces.main.claude_export.kind"),
    ("claude_export:\n  chrome: x\n", "claude_export.chrome"),
])
def test_claude_export_unknown_key_is_rejected(tmp_path, text, where):
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{re.escape(where)}' は既定に存在しないキー"):
        load_config(path)


@pytest.mark.parametrize("text,where,want", [
    ("organizations:\n  example:\n    claude_export: corp\n",
     "organizations.example.claude_export", "辞書"),
    (_claude_org(f"profile: corp\norg_id: {CLAUDE_UUID1}\nkinds: members"),
     "organizations.example.claude_export.kinds", "リスト"),
    ("claude_export: x\n", "claude_export", "辞書"),
])
def test_claude_export_kind_mismatch_is_rejected(tmp_path, text, where, want):
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=f"'{re.escape(where)}' は{want}で指定してください"):
        load_config(path)


@pytest.mark.parametrize("text,fragment", [
    ("claude_export:\n  chrome_path: 1\n", "claude_export.chrome_path は文字列が必要です"),
    ('claude_export:\n  profiles_dir: ""\n', "claude_export.profiles_dir は空でない文字列"),
    ('claude_export:\n  staging_dir: " "\n', "claude_export.staging_dir は空でない文字列"),
    ("claude_export:\n  timeout_minutes: 0\n", "claude_export.timeout_minutes は 1 以上の整数"),
    ("claude_export:\n  timeout_minutes: 1.5\n", "claude_export.timeout_minutes は 1 以上の整数"),
    ("claude_export:\n  timeout_minutes: true\n", "claude_export.timeout_minutes は 1 以上の整数"),
    ("claude_export:\n  login_warning_days: -1\n",
     "claude_export.login_warning_days は 0 以上の整数"),
    ("claude_export:\n  login_warning_days: 2.5\n",
     "claude_export.login_warning_days は 0 以上の整数"),
    ("claude_export:\n  login_warning_days: true\n",
     "claude_export.login_warning_days は 0 以上の整数"),
    ('claude_export:\n  login_warning_days: "3"\n',
     "claude_export.login_warning_days は 0 以上の整数"),
    # null は上書きの読み込みが拒否する（既定のままにするなら行ごと消す）
    ("claude_export:\n  login_warning_days: null\n",
     "'claude_export.login_warning_days' の値が空です"),
])
def test_claude_export_settings_are_validated(tmp_path, text, fragment):
    path = _override(tmp_path, text)
    with pytest.raises(ValueError, match=re.escape(fragment)):
        load_config(path)


@pytest.mark.parametrize("days", [0, 8])
def test_claude_export_login_warning_days_accepts_zero_and_more(tmp_path, days):
    """0 は「Cookie の期限を過ぎたものだけを期限間近にする」の意味で使える。"""
    path = _override(tmp_path, f"claude_export:\n  login_warning_days: {days}\n")
    assert load_config(path)["claude_export"]["login_warning_days"] == days


def test_claude_export_settings_can_be_overridden(tmp_path):
    chrome = tmp_path / "opt" / "chrome"
    path = _override(tmp_path, (
        "claude_export:\n"
        f"  chrome_path: {json.dumps(str(chrome))}\n"
        "  timeout_minutes: 30\n"
    ))
    section = load_config(path)["claude_export"]
    assert section["chrome_path"] == str(chrome)
    assert section["timeout_minutes"] == 30
    assert section["staging_dir"] == "~/.seat-analyzer/exports"


def test_claude_export_dirs_in_the_override_are_resolved_from_its_location(tmp_path):
    """profiles_dir・staging_dir の相対パスは paths と同じく設定ファイルの置き場所が基準。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    path = _write(ws / "config.yaml", (
        "claude_export:\n"
        "  profiles_dir: browser/profiles\n"
        "  staging_dir: ../exports\n"
    ))
    section = load_config(path)["claude_export"]
    assert section["profiles_dir"] == str(ws / "browser" / "profiles")
    assert Path(section["staging_dir"]) == ws / ".." / "exports"
    assert section["chrome_path"] == ""


def test_claude_export_dirs_keep_absolute_paths_and_expand_home(tmp_path):
    target = tmp_path / "elsewhere" / "exports"
    path = _override(tmp_path, (
        "claude_export:\n"
        "  profiles_dir: ~/seat-analyzer-profiles\n"
        f'  staging_dir: "{target.as_posix()}"\n'
    ))
    section = load_config(path)["claude_export"]
    assert section["profiles_dir"] == str(Path.home() / "seat-analyzer-profiles")
    assert section["staging_dir"] == str(target)


def test_claude_export_default_dirs_are_left_for_expansion_at_use(tmp_path, monkeypatch):
    """既定の `~` はパッケージの置き場所で解決せず、そのまま残す（使う時点で展開する）。"""
    monkeypatch.chdir(tmp_path)
    section = load_config()["claude_export"]
    assert section["profiles_dir"] == "~/.seat-analyzer/profiles"
    assert section["staging_dir"] == "~/.seat-analyzer/exports"


@pytest.mark.parametrize("value", ["chrome/chrome", "chrome.exe"])
def test_claude_export_chrome_path_must_be_absolute(tmp_path, value):
    """Chrome の実行ファイルは設定ファイルの置き場所で解決しないので、絶対パスで書く。"""
    path = _override(tmp_path, f"claude_export:\n  chrome_path: {value}\n")
    with pytest.raises(ValueError, match="claude_export.chrome_path は Chrome の実行ファイルの絶対パス"):
        load_config(path)


def test_claude_export_chrome_path_accepts_a_home_relative_path(tmp_path):
    path = _override(tmp_path, "claude_export:\n  chrome_path: ~/bin/chrome\n")
    assert load_config(path)["claude_export"]["chrome_path"] == "~/bin/chrome"


@pytest.mark.parametrize("enabled", ["true", "false"])
def test_removed_decision_v2_enabled_guides_migration(tmp_path, enabled):
    path = tmp_path / "config.yaml"
    _write(path, f"decision_v2:\n  enabled: {enabled}\n")
    with pytest.raises(ValueError, match="decision.version") as exc:
        load_config(path)
    assert "enabled: true は version: v2" in str(exc.value)
    assert "enabled: false は version: v1" in str(exc.value)


@pytest.mark.parametrize("value", ["v3", "3", "true", "false"])
def test_invalid_decision_version_is_rejected_on_load(tmp_path, value):
    path = tmp_path / "config.yaml"
    _write(path, f"decision:\n  version: {value}\n")
    with pytest.raises(ValueError, match="decision.version"):
        load_config(path)


# ---------------------------------------------------------- GitHub コミット集計


def test_github_defaults():
    """コミット集計の閾値と過去キャッシュの参照月数の既定値を固定する。"""
    assert load_config(PACKAGE_CONFIG_PATH)["github"] == {
        "large_commit_lines": 5000, "commit_lookback_months": 3}


@pytest.mark.parametrize("key,values", [
    ("large_commit_lines", [0, -1, 1.5, True, "100"]),
    ("commit_lookback_months", [-1, 1.5, True, "3", 13]),
])
def test_github_invalid_values_are_rejected(tmp_path, key, values):
    """閾値と参照月数の範囲外・整数でない値・真偽値を拒む。"""
    for value in values:
        text = json.dumps(value)
        with pytest.raises(ValueError, match=f"github.{key}"):
            load_config(_override(tmp_path, f"github:\n  {key}: {text}\n"))


@pytest.mark.parametrize("months", [0, 12])
def test_github_lookback_accepts_bounds(tmp_path, months):
    """過去キャッシュの参照月数は0と12の両端を許す。"""
    cfg = load_config(_override(tmp_path, f"github:\n  commit_lookback_months: {months}\n"))
    assert cfg["github"]["commit_lookback_months"] == months


@pytest.mark.parametrize("text,fragment", [
    ("github: x\n", "辞書"),
    ("github:\n  initial_lookback_days: 90\n", "github.initial_lookback_days"),
])
def test_github_section_and_unknown_keys_are_rejected(tmp_path, text, fragment):
    """github は辞書に限り、既定に無いキーを黙って受け付けない。"""
    with pytest.raises(ValueError, match=fragment):
        load_config(_override(tmp_path, text))


# ---------------------------------------------------------- 人 × 月の表


def test_adoption_is_disabled_by_default():
    """人 × 月の表は既定で無効（adoption.enabled は False）で、管轄外の検知の行数の下限の既定は 1000。"""
    cfg = load_config(PACKAGE_CONFIG_PATH)["adoption"]
    assert cfg["enabled"] is False
    assert cfg["outside_org_min_lines"] == 1000


def test_adoption_can_be_enabled(tmp_path):
    """真偽値の true で有効にできる。"""
    cfg = load_config(_override(tmp_path, "adoption:\n  enabled: true\n"))
    assert cfg["adoption"]["enabled"] is True


@pytest.mark.parametrize("value", ["1", "0", '"true"', "yes-please", "1.0"])
def test_adoption_enabled_accepts_only_booleans(tmp_path, value):
    """数値・文字列の enabled はロード時にエラー。"""
    with pytest.raises(ValueError, match="adoption.enabled"):
        load_config(_override(tmp_path, f"adoption:\n  enabled: {value}\n"))


@pytest.mark.parametrize("text,fragment", [
    ("adoption:\n  enabled: null\n", "adoption.enabled"),
    ("adoption:\n  stages: {}\n", "adoption.stages"),
    ("adoption: true\n", "辞書"),
])
def test_adoption_rejects_null_unknown_keys_and_non_mappings(tmp_path, text, fragment):
    """null・既定に無いキー（後続の Step のキーを含む）・辞書でない adoption は拒む。"""
    with pytest.raises(ValueError, match=fragment):
        load_config(_override(tmp_path, text))


@pytest.mark.parametrize("minimum", [1, 1000000000])
def test_outside_org_min_lines_accepts_positive_integers(tmp_path, minimum):
    """無効の既定でも、管轄外の検知の下限に1と大きな整数を指定できる。"""
    cfg = load_config(_override(tmp_path, f"adoption:\n  outside_org_min_lines: {minimum}\n"))
    assert cfg["adoption"]["outside_org_min_lines"] == minimum
    assert cfg["adoption"]["enabled"] is False


@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"1000"', "true", "false", "null"])
def test_outside_org_min_lines_rejects_invalid_values(tmp_path, value):
    """下限の値・型の誤りと null を、無効でもキー名つきのエラーにする。"""
    with pytest.raises(ValueError, match="adoption.outside_org_min_lines"):
        load_config(_override(tmp_path, f"adoption:\n  outside_org_min_lines: {value}\n"))


# --- OpenTelemetry の設定（値の収集は層15、設定の検査はここで行う） ---

_OTEL_UUID = "00000000-0000-4000-8000-000000000001"
_OTEL_UPPER_UUID = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"
_OTEL_BQ = {"project": "example-project", "dataset": "claude_code_otel", "logs_table": "logs"}


def _otel_config(tmp_path, entry=None, common=None):
    """OTel の設定だけを既定へ重ねる（合成値）。"""
    data = {"organizations": {"org-a": {} if entry is None else entry}}
    if common is not None:
        data["otel"] = common
    return load_config(_override(tmp_path, yaml.safe_dump(data, allow_unicode=True)))


@pytest.mark.parametrize("entry", [{}, {"otel": {}}, {"otel": {"bigquery": {}}},
                                   {"otel": {"organization_ids": []}}])
def test_otel_empty_settings_are_disabled(tmp_path, entry):
    """既存の設定と空の otel はいずれも取得の対象外になる。"""
    cfg = _otel_config(tmp_path, entry)
    assert cfg["organizations"]["org-a"]["otel"] == UNSET_OTEL
    assert otel_collect.gated_orgs(cfg) == {}
    assert cfg["otel"]["maximum_bytes_billed"] == 2_000_000_000


@pytest.mark.parametrize("key", ["project", "dataset", "logs_table"])
@pytest.mark.parametrize("value", ["", "bad.name", "bad name", "bad`name", "bad/name", 12,
                                   True, [], None])
def test_otel_bigquery_names_are_required_and_closed(tmp_path, key, value):
    """有効にした表は3つの名前が必須で、SQL に埋め込める字句だけを受ける。"""
    bq = {**_OTEL_BQ, key: value}
    with pytest.raises(ValueError, match="otel.bigquery"):
        _otel_config(tmp_path, {"otel": {"bigquery": bq, "organization_ids": [_OTEL_UUID]}})


@pytest.mark.parametrize("value", ["a", "0", "EXAMPLE_1-a"])
def test_otel_accepts_safe_names(tmp_path, value):
    """1字以上の英数字・アンダースコア・ハイフンを表名に使える。"""
    bq = dict.fromkeys(_OTEL_BQ, value)
    assert _otel_config(tmp_path, {"otel": {"bigquery": bq, "organization_ids": [_OTEL_UUID]}})


@pytest.mark.parametrize("ids", ["uuid", [1], [True], [None], [{}], ["not-a-uuid"],
                                 [_OTEL_UUID, _OTEL_UUID],
                                 [_OTEL_UPPER_UUID, _OTEL_UPPER_UUID.lower()]])
def test_otel_uuid_shape_and_duplicates(tmp_path, ids):
    """UUID の型・字句・大小文字を無視した重複を ValueError にする。"""
    with pytest.raises(ValueError, match="organization_ids"):
        _otel_config(tmp_path, {"otel": {"bigquery": _OTEL_BQ, "organization_ids": ids}})


@pytest.mark.parametrize("entry", [
    {"otel": {"organization_ids": [_OTEL_UUID]}},
    {"otel": {"bigquery": _OTEL_BQ}},
])
def test_otel_requires_table_and_filter_ids(tmp_path, entry):
    """UUID だけや、継承もできない表だけの指定では有効にできない。"""
    with pytest.raises(ValueError, match="otel"):
        _otel_config(tmp_path, entry)


@pytest.mark.parametrize("maximum", ["2000000000", True, False, 0, -1, 1.5, [], None])
def test_otel_maximum_bytes_is_positive_integer(tmp_path, maximum):
    """読み取り量の上限の型と範囲の誤りを ValueError の文で伝える。"""
    with pytest.raises(ValueError, match="otel.maximum_bytes_billed"):
        _otel_config(tmp_path, common={"maximum_bytes_billed": maximum})


def test_otel_coverage_defaults_and_product_override(tmp_path):
    """既定の値を読み、product の指定はリスト全体を置き換える。"""
    default = _otel_config(tmp_path)["otel"]
    assert default["coverage_products"] == ["Claude Code", "Cowork"]
    assert default["coverage_warning_ratio"] == 0.7
    assert default["coverage_min_output_tokens"] == 100000
    override = _otel_config(tmp_path, common={"coverage_products": ["Claude Code"]})["otel"]
    assert override == {**default, "coverage_products": ["Claude Code"]}


@pytest.mark.parametrize(("value", "message"), [
    ([], "空でない文字列を1つ以上"),
    ([1], "空でない文字列を1つ以上"),
    (["  "], "空でない文字列を1つ以上"),
    (["Cowork", " cowork "], "同じ product 名が複数あります: cowork"),
    (["Café", "CAFE\u0301"], "同じ product 名が複数あります: CAFE\u0301"),
])
def test_otel_coverage_rejects_invalid_products(tmp_path, value, message):
    """空や型の誤りのほか、照合では区別できない product の重複も拒む。"""
    with pytest.raises(ValueError, match=f"otel.coverage_products .*{message}"):
        _otel_config(tmp_path, common={"coverage_products": value})


@pytest.mark.parametrize("value", [0, -0.2, 1.01, True, "0.7", float("nan"), float("inf")])
def test_otel_coverage_rejects_invalid_warning_ratios(tmp_path, value):
    """閾値は有限の数で 0 より大きく 1 以下に限る。"""
    with pytest.raises(ValueError, match="otel.coverage_warning_ratio"):
        _otel_config(tmp_path, common={"coverage_warning_ratio": value})


@pytest.mark.parametrize("value", [-1, 0.5, True, "100000"])
def test_otel_coverage_rejects_invalid_minimum_tokens(tmp_path, value):
    """トークンの下限は真偽値を除く 0 以上の整数に限る。"""
    with pytest.raises(ValueError, match="otel.coverage_min_output_tokens"):
        _otel_config(tmp_path, common={"coverage_min_output_tokens": value})


def test_otel_coverage_accepts_config_boundaries(tmp_path):
    """閾値 1 と下限 0 は設定できる。"""
    settings = _otel_config(tmp_path, common={
        "coverage_warning_ratio": 1, "coverage_min_output_tokens": 0,
    })["otel"]
    assert settings["coverage_warning_ratio"] == 1
    assert settings["coverage_min_output_tokens"] == 0


def test_otel_explicit_ids_override_inherited_and_are_lowercase(tmp_path):
    """明示指定を優先し、設定の大文字を保ち、取得対象には小文字 UUID を返す。"""
    cfg = _otel_config(tmp_path, {
        "otel": {"bigquery": _OTEL_BQ, "organization_ids": [_OTEL_UPPER_UUID]},
        "claude_export": {"profile": "example", "org_id": _OTEL_UUID},
    })
    target = otel_collect.gated_orgs(cfg)["org-a"]
    assert target.organization_ids == (_OTEL_UPPER_UUID.lower(),)
    assert cfg["organizations"]["org-a"]["otel"]["organization_ids"] == [_OTEL_UPPER_UUID]
    assert target.source == otel_collect.TableLocation(
        "example-project", "claude_code_otel", "logs")


def test_otel_inherits_single_workspace_uuid(tmp_path):
    """明示指定が空なら組織直下の claude_export.org_id を使う。"""
    cfg = _otel_config(tmp_path, {
        "otel": {"bigquery": _OTEL_BQ},
        "claude_export": {"profile": "example", "org_id": _OTEL_UPPER_UUID},
    })
    assert otel_collect.gated_orgs(cfg)["org-a"].organization_ids == (_OTEL_UPPER_UUID.lower(),)


def test_otel_inherits_multiple_workspace_uuids_in_order(tmp_path):
    """複数スペースの空でない org_id を設定の記述順で集める。"""
    entry = {"otel": {"bigquery": _OTEL_BQ}, "workspaces": {
        "second": {"claude_export": {"profile": "example", "org_id": _OTEL_UPPER_UUID}},
        "main": {"primary": True, "claude_export": {"profile": "example", "org_id": _OTEL_UUID}},
        "empty": {},
    }}
    data = {"organizations": {"org-a": entry}}
    cfg = load_config(_override(tmp_path, yaml.safe_dump(data, sort_keys=False)))
    assert otel_collect.gated_orgs(cfg)["org-a"].organization_ids == (
        _OTEL_UPPER_UUID.lower(), _OTEL_UUID)
    assert otel_collect.organization_ids({"claude_export": {"org_id": _OTEL_UPPER_UUID},
                                         "workspaces": {"main": {"claude_export": {
                                             "org_id": _OTEL_UPPER_UUID.lower()}}}}) == (
                                                 _OTEL_UPPER_UUID.lower(),)


@pytest.mark.parametrize("entry", [
    {"otel": "bad"}, {"otel": {"bigquery": "bad"}},
    {"otel": {"bigquery": _OTEL_BQ}, "claude_export": {"org_id": 1}},
    {"otel": {"bigquery": _OTEL_BQ}, "workspaces": {"main": 1}},
])
def test_otel_wrong_types_never_raise_typeerror(tmp_path, entry):
    """周辺の型の誤りも traceback にせず既存の設定エラーにそろえる。"""
    with pytest.raises(ValueError):
        _otel_config(tmp_path, entry)


def test_cross_org_config_accepts_months_and_keeps_omitted_defaults(tmp_path):
    """指定した組織の期間を読み、他の組織は指定なしのままにする。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  org-a:\n"
        "    cross_org:\n"
        '      early: ["2025-11", "2026-01"]\n'
        '      rollout: "2025-05"\n'
        "  org-b:\n"
        "    github_org: example\n"
        "  org-c:\n"
        "    cross_org:\n"
        "      early: []\n"
        '      rollout: ""\n'
    ))
    organizations = load_config(path)["organizations"]
    assert organizations["org-a"]["cross_org"] == {
        "early": ["2025-11", "2026-01"], "rollout": "2025-05",
    }
    assert organizations["org-b"]["cross_org"] == UNSET_CROSS_ORG
    assert organizations["org-c"]["cross_org"] == UNSET_CROSS_ORG
    assert load_config(path)["cross_org"] == {
        "roles": ["エンジニア", "QA"], "min_people": 3, "min_early_prs": 1,
        "change_rate": 0.2, "check_rates": [0.1, 0.3], "min_pr_change": 1,
        "min_line_change": 100, "quick_minutes": 10, "slow_min_prs": 30,
        "slow_ratio": 2.0, "slow_without_one_ratio": 1.5,
        "min_request_change": 1000, "step_ratio": 1.3, "holidays": [],
    }


@pytest.mark.parametrize(("key", "value", "message"), [
    ("min_line_change", "0", "1 以上の整数"),
    ("min_line_change", "true", "1 以上の整数"),
    ("min_line_change", "1.5", "1 以上の整数"),
    ("quick_minutes", "0", "1 以上の整数"),
    ("slow_min_prs", "0", "1 以上の整数"),
    ("slow_ratio", "1", "1 より大きい有限"),
    ("slow_ratio", ".inf", "1 より大きい有限"),
    ("slow_ratio", "true", "1 より大きい有限"),
    ("slow_without_one_ratio", "1", "1 より大きい有限"),
    ("slow_without_one_ratio", "2.5", "slow_ratio 以下"),
])
def test_cross_org_config_rejects_invalid_line_and_time_rules(tmp_path, key, value, message):
    """行と時間の目安は下限・型・有限性と倍率どうしの大小を検査する。"""
    path = _override(tmp_path, f"cross_org:\n  {key}: {value}\n")
    with pytest.raises(ValueError, match=rf"cross_org\.{key}.*{message}") as error:
        load_config(path)
    assert ("slow_ratio 以下" in str(error.value)) == (message == "slow_ratio 以下")


def test_cross_org_config_accepts_equal_slow_ratios(tmp_path):
    """遅い側の倍率は1人を外す前と後で同じ値も指定できる。"""
    path = _override(tmp_path, "cross_org:\n  slow_ratio: 2.5\n  slow_without_one_ratio: 2.5\n")
    rules = load_config(path)["cross_org"]
    assert rules["slow_ratio"] == rules["slow_without_one_ratio"] == 2.5


def test_cross_org_common_config_replaces_lists(tmp_path):
    """差分設定の職種と試す割合は、既定の一覧を丸ごと置き換える。"""
    path = _override(tmp_path, "cross_org:\n  roles: [測定職]\n  check_rates: [0.05, 0.4]\n")
    actual = load_config(path)["cross_org"]
    assert actual["roles"] == ["測定職"]
    assert actual["check_rates"] == [0.05, 0.4]
    assert actual["change_rate"] == 0.2


@pytest.mark.parametrize(("key", "value", "message"), [
    ("roles", "[]", "空でない文字列"),
    ("roles", '["  "]', "空でない文字列"),
    ("roles", '["QA", " QA "]', "重複"),
    ("roles", "[true]", "空でない文字列"),
    ("min_people", "2", "3 以上の整数"),
    ("min_people", "true", "3 以上の整数"),
    ("min_people", "3.5", "3 以上の整数"),
    ("min_early_prs", "0", "1 以上の整数"),
    ("min_pr_change", "0", "1 以上の整数"),
    ("min_pr_change", "true", "1 以上の整数"),
    ("min_pr_change", "1.5", "1 以上の整数"),
    ("change_rate", "0", "有限な数値"),
    ("change_rate", "-0.2", "有限な数値"),
    ("change_rate", ".inf", "有限な数値"),
    ("change_rate", "true", "有限な数値"),
    ("check_rates", "[0.1]", "2つの数値"),
    ("check_rates", "[0.1, 0.3, 0.5]", "2つの数値"),
    ("check_rates", "[0.3, 0.1]", "1つ目 < change_rate < 2つ目"),
    ("check_rates", "[0.2, 0.3]", "1つ目 < change_rate < 2つ目"),
    ("check_rates", "[0.1, 0.2]", "1つ目 < change_rate < 2つ目"),
    ("check_rates", "[0.1, true]", "有限な数値"),
    ("check_rates", "[0.1, .nan]", "有限な数値"),
    ("check_rates", "[0, 0.3]", "有限な数値"),
    ("change_rates", "[0.1, 0.3]", "綴り"),
])
def test_cross_org_common_config_rejects_invalid_settings(tmp_path, key, value, message):
    """共通設定の項目名と、誤りを直すための条件を報告する。"""
    path = _override(tmp_path, f"cross_org:\n  {key}: {value}\n")
    with pytest.raises(ValueError, match=rf"cross_org\.{key}.*{message}"):
        load_config(path)


@pytest.mark.parametrize(("line", "key", "message"), [
    ('early: ["2025-01"]', "early", "初月と末月"),
    ('early: ["2025-01", "2025-02", "2025-03"]', "early", "初月と末月"),
    ('early: [202501, "2025-02"]', "early", "文字列"),
    ('early: [2025-01-01, "2025-02"]', "early", "文字列"),
    ('early: ["2025-01", "2025-13"]', "early", "YYYY-MM"),
    ('early: ["2025-1", "2025-02"]', "early", "YYYY-MM"),
    ('early: ["202501", "2025-02"]', "early", "YYYY-MM"),
    ('early: ["2025-02", "2025-01"]', "early", "2か月以上"),
    ('early: ["2025-01", "2025-01"]', "early", "2か月以上"),
    ("early: {}", "early", "リスト"),
    ("rollout: 2025-05-01", "rollout", "文字列"),
    ("rollout: false", "rollout", "文字列"),
    ("rollout: 0", "rollout", "文字列"),
    ('rollout: "2025-13"', "rollout", "YYYY-MM"),
    ('rollout: "2025-1"', "rollout", "YYYY-MM"),
    ('rollout: "202501"', "rollout", "YYYY-MM"),
    ("rollout: []", "rollout", "値で指定"),
    ("rollout: null", "rollout", "値が空"),
    ("erly: []", "erly", "綴り"),
])
def test_cross_org_config_rejects_bad_types_months_and_keys(tmp_path, line, key, message):
    """設定の誤りは項目名と直し方の分かる ValueError で報告する。"""
    path = _override(tmp_path, f"organizations:\n  org-a:\n    cross_org:\n      {line}\n")
    with pytest.raises(ValueError, match=rf"organizations\.org-a\.cross_org\.{key}.*{message}"):
        load_config(path)


def test_cross_org_config_cli_reports_invalid_settings(tmp_path, capsys):
    """設定検査の型と形式の誤りをまとめて表示し、終了コード1を返す。"""
    path = _override(tmp_path, (
        "organizations:\n"
        "  org-a:\n"
        "    cross_org:\n"
        '      early: ["2025-01", "2025-13"]\n'
        "      rollout: false\n"
    ))
    assert main(["cross-org", "--month", MONTH, "--config", str(path)]) == 1
    err = capsys.readouterr().err
    assert "organizations.org-a.cross_org.early" in err
    assert "organizations.org-a.cross_org.rollout" in err


@pytest.mark.parametrize(("key", "value", "message"), [
    ("min_request_change", "0", "1 以上の整数"),
    ("min_request_change", "true", "1 以上の整数"),
    ("min_request_change", "1.5", "1 以上の整数"),
    ("step_ratio", "1", "1 より大きい有限"),
    ("step_ratio", ".inf", "1 より大きい有限"),
    ("step_ratio", "true", "1 より大きい有限"),
    ("holidays", "[5]", "引用符"),
    ("holidays", "[2025-05-05]", "引用符"),
    ("holidays", '["2025-02-29"]', "2025-02-29.*実在"),
    ("holidays", '["2025-5-5"]', "2025-5-5.*実在"),
    ("holidays", '["20250505"]', "20250505.*実在"),
    ("holidays", '["2025-W19-1"]', "2025-W19-1.*実在"),
    ("holidays", '["２０２５-０５-０５"]', "２０２５-０５-０５.*実在"),
    ("holidays", '["2025-05-05 "]', "2025-05-05 .*実在"),
    ("holidays", '["0000-01-01"]', "0000-01-01.*実在"),
    ("holidays", '["2025-05-05", "2025-05-05"]', "重複"),
])
def test_cross_org_config_rejects_invalid_request_trend_rules(tmp_path, key, value, message):
    """使う量の下限・倍率の境目・日付の書式と実在性を検査する。"""
    path = _override(tmp_path, f"cross_org:\n  {key}: {value}\n")
    with pytest.raises(ValueError, match=rf"cross_org\.{key}.*{message}"):
        load_config(path)


def test_cross_org_config_accepts_weekend_holidays_in_any_order(tmp_path):
    """土日の日付を受け付け、設定で日付の順を問わない。"""
    path = _override(tmp_path, 'cross_org:\n  holidays: ["2025-05-04", "2025-05-03"]\n')
    assert load_config(path)["cross_org"]["holidays"] == ["2025-05-04", "2025-05-03"]
