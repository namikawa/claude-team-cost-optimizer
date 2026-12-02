"""CLI エントリポイント: seat-analyzer {analyze,collect,discuss,check-text,doctor,init,init-org}"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import importlib.metadata
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import (
    adoption,
    analyze,
    calendar_months,
    claude_export,
    claude_receipts,
    data_quality,
    decision_evidence,
    discussion,
    github_collect,
    github_metrics,
    ingest,
    otel_collect,
    otel_metrics,
    public_text,
    report,
    seat_changes,
)
from .config import WORKSPACE_CONFIG_NAME, load_config, validate_config_path
from .discussion import DiscussionError
from .domain import (
    CreditAction,
    DecisionStatus,
    IssueCode,
    QualityIssue,
    SeatAction,
    Severity,
)
from .github_collect import GhFailure
from .leakcheck import LeakCheckError
from .report.text import PREVIEW_ORDER

# ワークスペース雛形用の設定テンプレート（init がコピーする。中身は全行コメント）
WORKSPACE_CONFIG_TEMPLATE = Path(__file__).parent / "templates" / "workspace-config.yaml"

# --config 省略時の説明。上書きファイルは任意なので「無くても動く」ことを明示する
_CONFIG_HELP = f"設定の上書きファイル (default: ./{WORKSPACE_CONFIG_NAME} があれば適用)"

# 入出力ディレクトリの説明。省略時の値は設定から決まる（_resolve_dir）
_INPUT_DIR_HELP = f"入力ディレクトリ (default: {WORKSPACE_CONFIG_NAME} の paths.input。未設定なら input)"
_OUTPUT_DIR_HELP = f"出力ディレクトリ (default: {WORKSPACE_CONFIG_NAME} の paths.output。未設定なら reports)"

# ワークスペースを git 管理下に置いても、実データと組織固有の設定が入らないようにする。
# 追記する行の目印にもなるので、文言は変えずに使う
_GITIGNORE_NOTE = "# 実データと組織固有の設定をコミットしない（seat-analyzer init）"

# 正式分析の実行時に表示する product_policy の issue（CAPACITY_SIGNAL_UNAVAILABLE は表示しない。
# 理由は _product_policy_warnings）
_PRODUCT_POLICY_WARNING_CODES = frozenset({
    IssueCode.PROHIBITED_PRODUCT_OBSERVED,
    IssueCode.UNCLASSIFIED_PRODUCT_OBSERVED,
})


def _add_dir_options(parser: argparse.ArgumentParser, *, output: bool = True) -> None:
    """入出力ディレクトリのオプションを足す。

    既定値は argparse に持たせず None のままにする。省略したのか同じ値を明示したのかを
    区別できないと、設定ファイルの paths とフラグの優先順位を決められないため
    （解決は _resolve_dir が行う）。
    """
    parser.add_argument("--input-dir", default=None, help=_INPUT_DIR_HELP)
    if output:
        parser.add_argument("--output-dir", default=None, help=_OUTPUT_DIR_HELP)


def _resolve_dir(flag: str | None, cfg: dict, key: str) -> Path:
    """入出力先を決める: CLI フラグ > ワークスペースの config.yaml > 組み込み既定。

    設定ファイルに書かれた相対パスは、その設定ファイルの置き場所を基準に load_config が
    解決済みなので、ここでは受け取った値をそのまま Path にする（フラグと組み込み既定は
    従来どおりカレントディレクトリ基準）。
    """
    return Path(cfg["paths"][key] if flag is None else flag)


def _force_utf8_io() -> None:
    """標準入力・標準出力・標準エラーを UTF-8 にする。

    ロケール既定の文字コード（日本語 Windows では cp932）はレポートやプロンプトに
    含まれる em dash・⚠️・≤ ≥ を表現できない。Windows はコンソール直結のときだけ
    UTF-8 で書くため、そのままだと同じコマンドがリダイレクトやパイプ経由でだけ
    UnicodeEncodeError で落ちる。出力先によって成否が変わる状態をなくす。

    標準入力も対象にする。check-text は git diff や公開予定の文章をパイプで受け取り、
    Windows のパイプはロケール既定で読む。UTF-8 のバイト列を cp932 として読むと、
    日本語の多くは例外にならずに別の文字列へ化けるため（「本部」→「譛ｬ驛ｨ」）、
    禁止語と一致しないまま「検出なし」を返す＝混入チェックが fail-open する。

    errors は strict のままにする。UTF-8 は通常の文字をすべて表現できるので置換の
    出番は壊れたデータのときだけで、doctor --format json は ensure_ascii=False の
    生の Unicode を出す。改変した内容を正常終了で返すより、明示的に失敗させる。
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue  # テストの差し替え等、TextIOWrapper でないストリーム
        with contextlib.suppress(OSError, ValueError):
            reconfigure(encoding="utf-8", errors="strict")


def _print_permission_hint(exc: BaseException) -> None:
    """ファイルを掴まれていて書けないときの案内。該当しない例外なら何も出さない。

    Windows は他プロセスが開いているファイルを書き換え・置換できない。CSV を Excel で
    開いたまま再分析したときの WinError 32 が最も多い経路で、素の例外文からは
    「閉じれば直る」ことが読み取れない。組織ごとに例外を握る経路からも呼ぶ。
    """
    if isinstance(exc, PermissionError):
        print(
            "  ヒント: 出力先のファイルを Excel やエディタで開いていると"
            "書き換えられないことがあります。閉じてから再実行してください",
            file=sys.stderr,
        )


def _version() -> str:
    """インストールされているパッケージのバージョン。取得できなければ "unknown"。"""
    try:
        return importlib.metadata.version("seat-analyzer")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    _force_utf8_io()
    parser = argparse.ArgumentParser(prog="seat-analyzer", description="Claude Team シート最適化分析")
    parser.add_argument(
        "--version", action="version", version=f"seat-analyzer {_version()}",
        help="バージョンを表示して終了する",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("analyze", help="スペンドレポートを分析してレポートを生成")
    p.add_argument("--month", help="対象月 (YYYY-MM)。省略時は対象組織の spend の最新月")
    p.add_argument(
        "--org", action="append",
        help="対象組織（input/ 直下のディレクトリ名）。複数指定可。省略時は全組織を分析",
    )
    p.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(p)
    p.add_argument(
        "--preview", action="store_true",
        help="速報モード: 部分月データから一次判断のみ行う（変更推奨・ヒステリシスなし）",
    )
    p.add_argument(
        "--days", type=int,
        help="速報モードの観測日数。省略時はスペンドレポートのファイル名の期間から自動判別。"
             "複数 workspace の組織で、ファイル名から分かる日数が workspace ごとに違うときは、"
             "指定しても止まる",
    )
    p.add_argument(
        "--decision-version", choices=("v1", "v2"), default=None,
        help="判定の版。v2 は V2 判定の結論で report・details・dashboard・recommendations を書き、"
             "根拠の decision-evidence も書く。v1 は従来の判定で、decision-evidence を書かない。"
             f"省略時は {WORKSPACE_CONFIG_NAME} の"
             " decision.version に従う（既定は v2）。速報モードでは指定できない",
    )
    p.add_argument(
        "--allow-missing-workspace", action="append", metavar="WORKSPACE名",
        help="複数 workspace の組織で、対象月のスペンドレポートが無い workspace を需要 0"
             "（利用なし）として続行する（複数指定可）。指定はレポートの警告に残る。"
             "速報モードでは指定できない",
    )
    p.add_argument(
        "--with-discussion", action="store_true",
        help="レポート生成後に考察の執筆まで行う（discuss と同じ処理。ヘッドレス Claude CLI を使用）",
    )
    p.add_argument(
        "--force-discussion", action="store_true",
        help="--with-discussion で記入済みの考察も上書きする",
    )
    p.add_argument(
        "--allow-term", action="append", metavar="語",
        help="--with-discussion の混入チェックで許可する語（discuss --allow-term と同じ）",
    )
    p.add_argument(
        "--with-previous-discussion", action="store_true",
        help="--with-discussion で前月の考察も資料に渡す（discuss と同じ。既定では渡さない）",
    )
    p.set_defaults(func=_run_analyze)

    pdis = sub.add_parser(
        "discuss", help="生成済みレポートの「## 考察」をヘッドレス Claude CLI に執筆させる")
    pdis.add_argument("--month", help="対象月 (YYYY-MM)。省略時は対象組織の spend の最新月")
    pdis.add_argument(
        "--org", action="append",
        help="対象組織（input/ 直下のディレクトリ名）。複数指定可。省略時は全組織",
    )
    pdis.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(pdis)
    pdis.add_argument(
        "--preview", action="store_true",
        help="正式レポートではなく速報レポート（preview-...）の考察を対象にする")
    pdis.add_argument(
        "--force", action="store_true",
        help="記入済みの考察を上書きする（既定では手書きの考察を守るため書き換えない）",
    )
    pdis.add_argument(
        "--dry-run", action="store_true",
        help="組み立てたプロンプトを標準出力へ出して終了する（Claude は呼ばない）",
    )
    pdis.add_argument(
        "--allow-term", action="append", metavar="語",
        help="混入チェックで検出された語のうち、内容を確認して無害と判断したものを許可する"
             "（複数指定可）。チェック全体を無効化する手段は用意しない",
    )
    pdis.add_argument(
        "--with-previous-discussion", action="store_true",
        help="前月レポートの考察も資料としてモデルに渡す。既定では渡さない"
             "（人手の文書で内容を検証できず、過去の混入を引き写す経路になるため）",
    )
    pdis.set_defaults(func=_run_discuss)

    pdoc = sub.add_parser("doctor", help="入力データ（スペンド・メンバー一覧）の品質を検査")
    pdoc.add_argument("--month", help="対象月 (YYYY-MM)。省略時は対象組織の spend の最新月")
    pdoc.add_argument(
        "--org", action="append",
        help="対象組織（input/ 直下のディレクトリ名）。複数指定可。省略時は全組織を検査",
    )
    pdoc.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(pdoc, output=False)   # 出力を書かないコマンド
    pdoc.add_argument(
        "--format", choices=("text", "json"), default="text",
        help="出力形式。json は構造化issueの配列を stdout へ出す (default: text)",
    )
    pdoc.set_defaults(func=_run_doctor)

    pcol = sub.add_parser(
        "collect",
        help="外部データを収集する（github は PR のメタデータをキャッシュへ保存し、claude は "
             "claude.ai の CSV を入力ディレクトリへ配置し、otel は OpenTelemetry の月の集計を"
             "キャッシュへ保存する）",
    )
    pcol.add_argument(
        "--org", action="append", metavar="組織名",
        help="対象組織（input/ 直下のディレクトリ名）。github・otel は1組織ずつ指定する（必須）。"
             "claude・receipt は複数指定可で、省略時は claude_export を設定した全組織",
    )
    pcol.add_argument(
        "--source", required=True, choices=["github", "claude", "otel", "receipt"],
        help="収集元。github は merged PR のメタデータを取得する"
             f"（{WORKSPACE_CONFIG_NAME} の organizations.<組織名>.github_org を"
             "設定した組織のみ）。claude は claude.ai の CSV（メンバー一覧・支出レポート・"
             "Claude Code analytics）を取得する（organizations.<組織名>.claude_export を"
             "設定した組織のみ）。otel は OpenTelemetry の月の集計を取得する"
             "（organizations.<組織名>.otel を設定した組織のみ）。"
             "receipt は請求書の領収書（PDF）を --output-dir へ取得する"
             "（organizations.<組織名>.claude_export を設定した組織のみ）",
    )
    pcol.add_argument(
        "--month",
        help="対象月 (YYYY-MM)。github・otel は必須。claude は当月か前月で、省略時は当月。"
             "receipt は --date とどちらか一方",
    )
    pcol.add_argument(
        "--date", metavar="YYYY-MM-DD",
        help="receipt のみ: 対象日。--month とどちらか一方",
    )
    pcol.add_argument(
        "--output-dir", metavar="フォルダ",
        help="receipt のみ: 領収書を置くフォルダ（必須。無ければ配置のときに作る）",
    )
    pcol.add_argument(
        "--profile", metavar="名前",
        help="claude・receipt: 使うブラウザのプロファイルで対象を絞る",
    )
    pcol.add_argument(
        "--dry-run", action="store_true",
        help="claude・receipt は取得の計画を表示する（ブラウザを起動しない）。"
             "otel は表の定義の確認と読み取り量の見積もりだけを行い、保存しない",
    )
    pcol.add_argument(
        "--keep-browser", action="store_true",
        help="claude・receipt: 取得の後も Chrome を終了させない",
    )
    pcol.add_argument(
        "--timeout", type=int, metavar="分",
        help=f"claude・receipt: ブラウザの取得を待つ上限（分）。省略時は {WORKSPACE_CONFIG_NAME} の"
             " claude_export.timeout_minutes",
    )
    pcol.add_argument(
        "--import", dest="import_run", metavar="run_id",
        help="claude のみ: staging に残った実行の manifest から検証と配置だけをやり直す"
             "（ブラウザは起動しない。単独で使う）",
    )
    pcol.add_argument(
        "--setup", metavar="プロファイル名",
        help="claude のみ: 専用プロファイルを作って Chrome を起動し、ログインと拡張機能の"
             "読み込みの手順を表示する（待たずに終わる。単独で使う）",
    )
    pcol.add_argument(
        "--finish-setup", metavar="プロファイル名",
        help="claude のみ: --setup の後、ブラウザの操作が終わってから実行する。Chrome を"
             "終了させ、拡張機能が同梱の場所から読み込まれていて有効であることを確かめて"
             "プロファイルの設定を書く（単独で使う）",
    )
    pcol.add_argument(
        "--login", metavar="プロファイル名",
        help="claude のみ: 実行ページを開き、「ログインし直す」を押すとセッションの Cookie を消して "
             "claude.ai のログイン画面を開く（セッションが切れたとき・期限の前に更新するとき。単独で使う）",
    )
    pcol.add_argument(
        "--list-orgs", metavar="プロファイル名",
        help="claude のみ: プロファイルのアカウントが参加している組織と UUID を一覧する"
             "（--timeout・--keep-browser 以外とは併用できない）",
    )
    pcol.add_argument(
        "--check-login", nargs="?", const=True, default=None, metavar="プロファイル名",
        help="claude のみ: ログインセッションの状態（API の読み取りと Cookie の期限までの"
             "日数）を確かめる。省略時は claude_export を設定した全プロファイル。期限間近・"
             "無効・不明があれば終了コード 1（--timeout・--keep-browser 以外とは併用できない）",
    )
    pcol.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(pcol, output=False)   # レポートを書かないコマンド
    pcol.set_defaults(func=_run_collect)

    pchk = sub.add_parser(
        "check-text",
        help="公開予定のテキスト（PR 本文・コメント・コミットメッセージ等）に業務情報が"
             "含まれないか検査する",
    )
    pchk.add_argument(
        "files", nargs="*", metavar="ファイル",
        help="検査するファイル。'-' または省略で標準入力を読む",
    )
    pchk.add_argument("--text", help="ファイルではなく文字列を直接検査する")
    pchk.add_argument(
        "--diff", action="store_true",
        help="入力を unified diff として扱い、追加される内容だけを検査する"
             "（削除行に現れる語で落ちないようにする）",
    )
    pchk.add_argument(
        "--allow-term", action="append", metavar="語",
        help="内容を確認して無害と判断した語を許可する（複数指定可）",
    )
    pchk.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(pchk)
    pchk.add_argument(
        "--repo-root", metavar="パス",
        help="「すでに公開されている内容」を読むリポジトリのルート。"
             "省略時はカレントディレクトリ",
    )
    pchk.set_defaults(func=_run_check_text)

    pini = sub.add_parser("init", help="カレントディレクトリにワークスペースの雛形を作成")
    # 設定ファイルはこのコマンドが作るものなので --config は取らない（カレントの
    # config.yaml が既にあれば、そこに書かれた paths に合わせる）
    _add_dir_options(pini, output=False)
    pini.set_defaults(func=_run_init)

    pi = sub.add_parser("init-org", help="新しい組織の入力/出力ディレクトリの雛形を作成")
    pi.add_argument("orgs", nargs="+", metavar="組織名",
                    help="作成する組織名（input/ 直下のディレクトリ名になる）。複数指定可")
    pi.add_argument(
        "--workspaces", metavar="名前,名前",
        help="複数の Team スペースを運用する組織の workspace 名（カンマ区切り）。"
             "指定すると input/<組織名>/<workspace名>/ の下に入力サブディレクトリを作る"
             "（名前の規則は組織名と同じ）",
    )
    pi.add_argument("--config", default=None, help=_CONFIG_HELP)
    _add_dir_options(pi)
    pi.set_defaults(func=_run_init_org)

    args = parser.parse_args(argv)
    if args.command == "collect":
        _check_collect_args(pcol, args)
    try:
        return args.func(args)
    except (OSError, ValueError, LeakCheckError, DiscussionError) as e:
        # 入力の読み取りに由来する失敗（欠損・権限・不正な値）と、混入チェックを
        # 保証できない状況、考察の生成に失敗した場合は traceback を出さずエラー終了する
        print(f"エラー: {e}", file=sys.stderr)
        _print_permission_hint(e)
        return 1


INPUT_SUBDIRS = ingest.INPUT_SUBDIRS


def _gitignore_pattern(rel: str, *, directory: bool) -> str:
    """ワークスペース相対パスを、その名前どおりに一致する .gitignore の行にする。

    `*` `?` `[` `]` `\\` はパターンとして解釈されるため、名前に含まれていれば
    エスケープする（そのまま書くと、除外したつもりのディレクトリが対象から外れる）。
    行頭の `/` はワークスペース直下に限る指定で、`#` や `!` が先頭に来ることも防ぐ。
    """
    escaped = "".join("\\" + c if c in "\\*?[]" else c for c in rel)
    return f"/{escaped}" + ("/" if directory else "")


def _workspace_relative(path: Path) -> str | None:
    """カレント（ワークスペース）から見た相対パス。配下でなければ None。

    .gitignore のパターンはそれが置かれたディレクトリからの相対でしか書けないため、
    ワークスペースの外を指す入力ディレクトリは行にできない。
    """
    try:
        rel = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        return None
    return rel.as_posix() if rel.parts else None


def _gitignore_entries(input_dir: Path, output_dir: Path) -> tuple[list[str], list[str]]:
    """ワークスペースで git に入れてはいけないものと、行にできなかった場合の通知。

    設定には組織固有の語が入り、入力には利用実績、出力には生成したレポートが入る。
    ワークスペースが git 管理下にあると `git add .` がまとめて拾う。
    """
    entries = [_gitignore_pattern(WORKSPACE_CONFIG_NAME, directory=False)]
    notes: list[str] = []
    for label, path in (("入力", input_dir), ("出力", output_dir)):
        rel = _workspace_relative(path)
        if rel is None:
            notes.append(
                f"{label}ディレクトリ（{path}）はワークスペース配下の相対パスにできないため"
                " .gitignore の対象外です。git 管理下に置くなら自分で除外してください"
            )
            continue
        pattern = _gitignore_pattern(rel, directory=True)
        if pattern not in entries:   # 入力と出力が同じ場所なら行は1つでよい
            entries.append(pattern)
    return entries, notes


def _gitignore_path() -> Path:
    """ワークスペースの .gitignore（書ける形であることを確かめて返す）。

    git は symlink の .gitignore を除外設定として読まない（リンク先が通常ファイルでも
    無視される）。追記できても保護にならないので、書く前に拒否する。
    """
    path = Path(".gitignore")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(
            f"{path} が通常のファイルではありません"
            "（symlink やディレクトリの .gitignore は git が除外設定として読まないため、"
            "書いても保護になりません。取り除いてから実行してください）"
        )
    return path


def _write_gitignore(path: Path, entries: list[str]) -> str:
    """.gitignore に必要な行を用意する。戻り値は表示用の状態。

    既にあるファイルには足りない行だけを追記する（既存の内容と改行の形は変えない）。
    """
    if not path.exists():
        path.write_text(
            _GITIGNORE_NOTE + "\n" + "\n".join(entries) + "\n",
            encoding="utf-8", newline="\n",
        )
        return f"{len(entries)} 行で作成"

    raw = path.read_bytes()
    # 既存行との照合は正規化せず完全一致で行う（ファイル自体は書き戻さない）。
    # git は先頭の空白をパターンの一部として扱うため、見た目が同じでも除外にならない
    # 行がある。それを「設定済み」と数えると、保護がないまま済んだことになる。
    # 逆に、効いている行を取りこぼして同じ内容を足すのは無害
    existing = raw.decode("utf-8", errors="replace").splitlines()
    missing = [e for e in entries if e not in existing]
    if not missing:
        return "必要な行がそろっているため変更なし"
    # 追記なので既存のバイト列には触らない。最後の行が閉じていなければ閉じ、
    # 既存の内容とは1行空ける
    lead = "" if not raw else ("\n" if raw.endswith(b"\n") else "\n\n")
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(lead + _GITIGNORE_NOTE + "\n" + "\n".join(missing) + "\n")
    return f"{len(missing)} 行を追記"


def _run_init(args: argparse.Namespace) -> int:
    """カレントディレクトリをワークスペースにする（入力ディレクトリと設定の雛形を作る）。

    プログラム本体（uv tool install で入るパッケージ）と利用者のデータを分けるための入口。
    設定はここに作る config.yaml へ差分だけを書き、書かなかった項目はパッケージ内の
    既定が使われる。

    再実行するワークスペースに記入済みの config.yaml があれば、そこに書かれた入出力先に
    合わせる（作るディレクトリと .gitignore の行が、以降の分析が読み書きする場所と
    食い違わないようにする）。
    """
    cfg = load_config()
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    # このコマンドは出力を書かないので --output-dir を持たない（.gitignore の行に使う
    # 出力先は設定からだけ決まる）
    output_dir = _resolve_dir(None, cfg, "output")
    config_path = Path(WORKSPACE_CONFIG_NAME)
    # 書き込み先の可否は、1つも書き始める前にまとめて確かめる
    validate_config_path(config_path)  # ディレクトリ等を「既存」として扱わない
    gitignore_path = _gitignore_path()

    input_dir.mkdir(parents=True, exist_ok=True)
    print(f"入力ディレクトリ: {input_dir}/")

    if config_path.is_file():
        # 記入済みの上書き設定を消さない（雛形で塗り替えると組織固有の設定が失われる）
        print(f"設定ファイル:     {config_path}（既存のため変更しません）")
    else:
        config_path.write_text(
            WORKSPACE_CONFIG_TEMPLATE.read_text(encoding="utf-8"),
            encoding="utf-8", newline="\n",
        )
        print(f"設定ファイル:     {config_path}（全行コメントの雛形。差分だけ書く）")

    entries, notes = _gitignore_entries(input_dir, output_dir)
    print(f"除外設定:         .gitignore（{_write_gitignore(gitignore_path, entries)}）")
    for note in notes:
        print(f"  ! {note}")

    print("\n次の手順:")
    print("  1. seat-analyzer init-org <組織名>   ← 組織ごとの入力ディレクトリを作る")
    print("  2. spend / members の CSV を配置（エクスポート手順は docs/usage.md 参照）")
    print("  3. seat-analyzer analyze --month YYYY-MM")
    return 0


def _parse_workspaces(value: str | None) -> list[str]:
    """--workspaces の指定を workspace 名の一覧にする。

    名前の規則は組織名と同じ（ディレクトリ名になり、レポートの表示にも使うため）。
    1つでも不正・衝突があれば1つも作らない。
    """
    if value is None:
        return []
    if not value.strip():
        raise ValueError(
            "--workspaces には workspace 名をカンマ区切りで指定してください（例: main,second）"
        )
    names = [name.strip() for name in value.split(",")]
    ingest.validate_org_names(names)
    return list(dict.fromkeys(names))


def _run_init_org(args: argparse.Namespace) -> int:
    # 設定を読むのは入出力先を決めるため（分析と同じ場所に雛形を作る）
    cfg = load_config(args.config)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    output_dir = _resolve_dir(args.output_dir, cfg, "output")
    # 1つでも不正・衝突があれば1つも作らない（途中まで作ると片付けが要る）
    ingest.validate_org_names(args.orgs)
    workspaces = _parse_workspaces(args.workspaces)
    # 混在レイアウトを作らないよう、既存の配置と指定の組み合わせを書き込む前に確かめる
    # （直下と子ディレクトリの両方に spend/ がある形は分析も検査もできない）
    if workspaces:
        conflicting = [org for org in args.orgs if (input_dir / org / "spend").is_dir()]
        if conflicting:
            raise ValueError(
                f"組織 {'/'.join(conflicting)} には直下に spend/ があるため --workspaces で"
                "雛形を作れません（直下と子ディレクトリの両方に spend/ がある形は"
                "分析できません）。先に既存のデータを workspace のディレクトリへ"
                "移動してください"
            )
    else:
        # 入れ子レイアウトの組織へ直下の雛形を作ると混在になる。再実行で黙って壊さない
        nested = []
        for org in args.orgs:
            layout, found = ingest.detect_workspace_layout(input_dir / org)
            if layout != ingest.WORKSPACE_LAYOUT_SINGLE:
                nested.append(f"{org}（{'/'.join(found)}）")
        if nested:
            raise ValueError(
                f"組織 {'、'.join(nested)}には workspace ごとの spend/ があるため、"
                "組織直下に雛形を作れません（直下と子ディレクトリの両方に spend/ が"
                "ある形は分析できません）。"
                "--workspaces <名前,名前> を付けて実行してください"
            )

    for org in args.orgs:
        existed = (input_dir / org).is_dir()
        bases = [input_dir / org / ws for ws in workspaces] or [input_dir / org]
        for base in bases:
            for subdir in INPUT_SUBDIRS:
                (base / subdir).mkdir(parents=True, exist_ok=True)
        (output_dir / org).mkdir(parents=True, exist_ok=True)
        # members-info.csv はヘッダ行のみの雛形を作る。既存（記入済みの可能性）は上書きしない。
        # 人が Excel で編集するファイルなので recommendations.csv と同じく BOM を付ける
        # （BOM 無し UTF-8 は Windows の Excel がロケール既定で開き日本語ヘッダが化ける）
        info_path = input_dir / org / ingest.MEMBERS_INFO_FILENAME
        info_created = not info_path.exists()
        if info_created:
            # GitHub ID は末尾に置く（既存のファイルへ列を足すときと並びが揃う）
            info_path.write_text(
                "email,部署,チーム,職種,追加クレジット上限,備考,GitHub ID\n",
                encoding="utf-8-sig", newline="\n",
            )
        print(f"組織 '{org}' の雛形を{'確認しました（既存）' if existed else '作成しました'}:")
        for base in bases:
            print(f"  {base / 'spend'}/           ← spend_YYYY-MM.csv（必須）")
            print(f"  {base / 'members'}/         ← members_YYYY-MM.csv（必須。最低限 email,seat_type の2列）")
            print(f"  {base / 'code-analytics'}/  ← cc_YYYY-MM.csv（任意）")
        # members-info は人単位の任意入力なので、workspace を分けても組織直下に1つだけ置く
        print(f"  {info_path}  ← 部署・チーム・職種・備考の任意マッピング（{'ヘッダ雛形を作成' if info_created else '既存を保持'}）")
        print(f"  {output_dir / org}/")

    if workspaces:
        print(
            f"\n{WORKSPACE_CONFIG_NAME} の organizations.<組織名>.workspaces に各"
            f" workspace（{', '.join(workspaces)}）を書き、主 workspace に"
            " primary: true をちょうど1つ付けてください"
            "（設定が無い・ディレクトリと食い違う状態は doctor がエラーにします）"
        )
    if (input_dir / "spend").is_dir():
        print(
            f"\n! 旧レイアウトのデータが {input_dir}/spend/ にあります。この形では分析"
            "できないため、spend/・members/・code-analytics/ と members-info*.csv を"
            f" {input_dir}/<組織名>/ 配下へ移動してください"
            "（空になったディレクトリも消す。手順は docs/setup.md 参照）"
        )
    print("\nCSV 配置後: seat-analyzer analyze --month YYYY-MM（エクスポート手順は docs/usage.md 参照）")
    return 0


def _resolve_targets(
    input_dir: Path, output_dir: Path, org_args: list[str] | None,
    orgs: list[str] | None = None,
) -> list[tuple[str, Path, Path]]:
    """分析対象の (組織名, 入力dir, 出力dir) を解決する。

    入力は input/<組織名>/spend/ の形だけを受け付ける。直下に spend/ がある形は
    組織名が決まらず出力先も組織ごとに分けられないため、移行手順を添えて停止する。

    orgs を渡すと組織の発見条件を差し替えられる（doctor は spend/ が欠けた組織も
    検査対象にするため、より広い条件で発見する）。
    """
    if orgs is None:
        orgs = ingest.discover_orgs(input_dir)
    if (input_dir / "spend").is_dir():
        # 組織ディレクトリと共存している場合も同じ案内にする（どちらも直下のデータを
        # 組織配下へ動かせば解決する）
        raise ValueError(
            f"{input_dir} 直下の spend/ は旧レイアウトのため分析できません。"
            f"seat-analyzer init-org <組織名> --input-dir {input_dir} で雛形を作成し、"
            "spend/・members/・code-analytics/ と members-info*.csv を"
            f" {input_dir}/<組織名>/ 配下へ移動してください"
            "（空になったディレクトリも消す。手順は docs/setup.md 参照）"
        )
    if not orgs:
        if org_args:
            raise ValueError(
                f"{input_dir} に組織ディレクトリがありません（--org を使うには "
                f"{input_dir}/<組織名>/spend/ の形でデータを配置してください）"
            )
        raise FileNotFoundError(
            f"{input_dir} に入力データがありません。{input_dir}/<組織名>/spend/ に"
            "スペンドレポートを配置してください（docs/usage.md の月次運用手順参照）"
        )

    # 衝突は選択の前に、発見済みの組織全体で見る。--org で片方だけ選んだ実行でも、
    # もう一方が同じ出力先へ書いた成果物を上書きしうるため
    ingest.check_org_name_collisions(orgs)

    if org_args:
        unknown = [o for o in org_args if o not in orgs]
        if unknown:
            raise ValueError(f"組織が見つかりません: {unknown}。存在する組織: {orgs}")
        selected = list(dict.fromkeys(org_args))
    else:
        selected = orgs
    # 手動作成された不正名ディレクトリ（summary・パス/Markdown を壊す文字等）を弾く
    for org in selected:
        ingest.validate_org_name(org)
    return [(org, input_dir / org, output_dir / org) for org in selected]


def _nested_orgs(targets: Sequence[tuple]) -> set[str]:
    """入れ子レイアウト（workspace ごとの spend/）の組織。

    混在レイアウト（直下と子ディレクトリの両方に spend/）はここで ValueError になる。
    分析を始める前に全対象を見るので、1組織目を書いてから止まることはない。
    """
    return {
        org for org, org_input, *_ in targets
        if ingest.workspace_layout(org_input, org) == ingest.WORKSPACE_LAYOUT_NESTED
    }


def _allow_missing_by_org(
    names: Sequence[str], targets: Sequence[tuple], cfg: dict
) -> dict[str, tuple[str, ...]]:
    """--allow-missing-workspace の名前を、対象組織ごとの許可に振り分ける。

    workspace 名は main / second のような一般名なので、同じ名前が複数の組織にあると、
    意図しない組織の欠月まで需要 0 として分析してしまう。その場合は --org で組織を
    1つに絞るよう求めて止める。どの組織の config にも無い名前（綴り違い）も黙って
    無視せず止める。
    """
    allowed: dict[str, list[str]] = {}
    for name in dict.fromkeys(names):
        owners = [org for org, *_ in targets if name in ingest.workspace_settings(cfg, org)]
        if not owners:
            raise ValueError(
                f"--allow-missing-workspace の {name} は、対象組織のどの"
                f" {WORKSPACE_CONFIG_NAME} > organizations.<組織名>.workspaces にもありません"
                "（綴りを確認してください）"
            )
        if len(owners) > 1:
            raise ValueError(
                f"--allow-missing-workspace の {name} は複数の組織（{', '.join(owners)}）の"
                " workspace 名に一致します。--org で組織を1つに絞ってください"
            )
        allowed.setdefault(owners[0], []).append(name)
    return {org: tuple(found) for org, found in allowed.items()}


def _discover_inspect_orgs(input_dir: Path) -> list[str]:
    """検査対象の組織候補（昇順）。

    分析用の discover_orgs は spend/ を持つディレクトリ（入れ子レイアウトでは
    spend/ を持つ子を持つディレクトリ）を組織とするが、doctor は spend/ が欠けている
    こと自体を検査するため、入力ディレクトリらしさ（既知の入力サブディレクトリか
    members-info.csv を持つ）でも判定する。
    """
    if not input_dir.is_dir():
        return []
    orgs = []
    for path in sorted(input_dir.iterdir()):
        if not path.is_dir():
            continue
        # 先頭ドット等の不正名も候補に含め、analyze と同じ validate_org_name で拒否する
        if any((path / sub).is_dir() for sub in INPUT_SUBDIRS) or (
            path / "members-info.csv"
        ).exists() or ingest.discover_workspaces(path):
            orgs.append(path.name)
    return orgs


def _resolve_input_targets(
    input_dir: Path, org_args: list[str] | None
) -> list[tuple[str, Path]]:
    """検査対象の (組織名, 入力dir)。出力を書かないコマンド用に出力dirを落とす。"""
    if not input_dir.is_dir():
        # 組織名の検証より先に入力ディレクトリ自体の可否を判定する
        # （--org 指定時も構造化 issue として JSON へ出せるようにするため）
        # message の決定性のためパスは埋め込まない（実行環境依存値を持ち込まないため）
        raise FileNotFoundError(
            "--input-dir に指定されたディレクトリがありません"
            "（docs/usage.md の月次運用手順に従いデータを配置してください）"
        )
    orgs = _discover_inspect_orgs(input_dir)
    # 対象の解決は analyze と同じ規則に委ねる（doctor だけが受理するレイアウトを作らない）。
    # 残骸の members/ 等が直下にあっても組織の検査は止めない
    return [(org, org_input) for org, org_input, _ in
            _resolve_targets(input_dir, input_dir, org_args, orgs=orgs)]


def _latest_month(org_input: Path) -> str | None:
    """対象組織のスペンドの最新月。ファイル名を解決できない場合は None（doctor が検査する）。

    入れ子レイアウトでは全 workspace のうち最も新しい月を採る（組織単位の検査なので、
    対象月も組織単位で決める）。混在レイアウトは月を決めず None にする（構造の問題として
    doctor が報告する）。
    """
    try:
        months = ingest.discover_org_months(org_input)
    except (OSError, ValueError):
        return None
    return months[-1] if months else None


def _inspect_org(
    org_input: Path, month: str | None, cfg: dict, org: str,
    github: tuple[str, github_collect.GithubProbes] | None = None,
    otel: otel_collect.OtelTarget | None = None,
) -> list[QualityIssue]:
    """1組織分の入力検査（構造・入力の中身・有効なら GitHub と OpenTelemetry）。

    入れ子レイアウトでは未開始の workspace を警告して飛ばし、開始済みの workspace
    ごとに検査を回して scope を持たせる。混在レイアウトは構造の報告だけに留める
    （どの入力を検査したのかが読み手に決まらない状態で中身の issue を並べない）。

    github は GitHub 分析を有効にした組織の (Organization 名, probe の結果)。メンバー
    一覧と突き合わせる workspace は members-info の検査と同じものを渡す（入れ子なら
    開始済みの workspace、単一なら組織直下、混在なら無し）。

    otel は OpenTelemetry を有効にした組織の取得元と UUID。構造の検査が通った組織で、
    未開始と確認できたものを除く全 workspace を網羅率の検査に渡す。
    """
    issues = data_quality.workspace_issues(org_input, cfg, org)
    inspect_coverage = otel is not None and not issues
    layout, workspaces = ingest.detect_workspace_layout(org_input)
    member_dirs: list[Path] = []
    spend_dirs: list[Path] = []
    if layout == ingest.WORKSPACE_LAYOUT_NESTED:
        started = []
        for workspace in workspaces:
            workspace_dir = org_input / workspace
            if month is not None:
                try:
                    has_started = ingest.workspace_started(workspace_dir, month)
                except (OSError, ValueError):
                    # ファイル名を解決できない場合は inspect_input に検査を任せる
                    pass
                else:
                    if not has_started:
                        issues.append(data_quality.unstarted_workspace_issue(
                            org, month, workspace))
                        continue
                    started.append(workspace_dir)
            spend_dirs.append(workspace_dir)
            issues.extend(data_quality.inspect_input(
                workspace_dir, month, cfg, org=org, workspace=workspace))
        issues.extend(data_quality.person_issues(org_input, month, cfg, org))
        member_dirs = started
    elif layout == ingest.WORKSPACE_LAYOUT_SINGLE:
        issues.extend(data_quality.inspect_input(org_input, month, cfg, org=org))
        member_dirs = [org_input]
        spend_dirs = [org_input]
    if layout != ingest.WORKSPACE_LAYOUT_MIXED:
        issues.extend(data_quality.members_info_issues(
            org_input, month, cfg, org, member_dirs))
    if github is not None:
        github_org, probes = github
        issues.extend(data_quality.inspect_github(
            org_input, month, cfg, org, github_org, probes, member_dirs))
    if inspect_coverage:
        issues.extend(data_quality.inspect_otel(org_input, month, cfg, org, otel, spend_dirs))
    return data_quality.sort_issues(issues)


def _notice(message: str, as_json: bool) -> None:
    """JSON 出力時は stdout を JSON だけに保つため、通知は stderr へ出す。"""
    print(message, file=sys.stderr if as_json else sys.stdout)


def _run_doctor(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    as_json = args.format == "json"
    all_issues: list[QualityIssue] = []
    month = args.month
    # 発見できた組織すべて（--org の選択より前）。設定の綴りの検査に使う。
    # 検査対象を解決できなかった場合は None にして、その状態で「一致する組織が無い」と
    # 報告しないようにする（入力を読めていないだけで全件が不一致に見えるため）
    known_orgs: list[str] | None = None
    try:
        known_orgs = _discover_inspect_orgs(input_dir)
        targets = _resolve_input_targets(input_dir, args.org)
    except OSError as exc:
        # 入力ディレクトリ自体が読めない・存在しない。使い方の誤り（組織名の誤り・
        # レイアウト混在）は ValueError のまま main で扱う
        known_orgs = None
        targets = []
        all_issues.extend(data_quality.input_unavailable_issues(input_dir, exc))

    # 対象月: 未指定なら対象組織全体での最新月。1件も無ければ None のまま検査に渡す
    if month is None and targets:
        latest = [m for _, org_input in targets if (m := _latest_month(org_input))]
        month = max(latest) if latest else None
        if month is not None:
            _notice(f"対象月未指定のため最新月を使用: {month}", as_json)

    # GitHub の検査は config で有効にした組織だけ。認証・権限・利用上限は token 単位
    # なので実行1回につき1度だけ調べ、対象の全組織で使い回す（gh を組織数ぶん叩かない）。
    # 有効な組織が1つも無ければ gh を一度も呼ばない
    enabled = github_collect.gated_orgs(cfg)
    gated = {org: enabled[org] for org, _ in targets if org in enabled}
    probes = github_collect.probe_github(gated.values()) if gated else None
    otel_targets = otel_collect.gated_orgs(cfg)

    for org, org_input in targets:
        # 組織ごとのレポートが自己完結するよう、GitHub の issue もその組織へ合流させる
        github = (gated[org], probes) if org in gated and probes is not None else None
        issues = _inspect_org(org_input, month, cfg, org, github, otel_targets.get(org))
        all_issues.extend(issues)
        if not as_json:
            _print_issues(org, month, issues)
    if not targets and not as_json:
        _print_issues(None, month, all_issues)

    # どの組織にも属さない設定の問題は、組織別のセクションの後に独立して出す
    # （JSON は従来どおり全 issue を正準順序で連結する）
    config_issues = [] if known_orgs is None else data_quality.sort_issues([
        *data_quality.github_config_issues(cfg, known_orgs),
        *data_quality.workspace_config_issues(cfg, known_orgs),
    ])
    all_issues.extend(config_issues)
    if config_issues and not as_json:
        print("\n=== 設定検査 ===")
        _print_issue_lines(config_issues)

    n_error = sum(1 for i in all_issues if i.severity is Severity.ERROR)
    if as_json:
        # 組織ごとの検査結果を連結したままでは --org の指定順で並びが変わるため、
        # 正準順序で直列化する（同一のissue多重集合なら常に同一の文字列になる）
        print(data_quality.issues_to_canonical_json(all_issues))
    else:
        n_warning = len(all_issues) - n_error
        print(f"\n検査結果: エラー {n_error} 件 / 警告 {n_warning} 件")
    return 1 if n_error else 0


def _print_issues(org: str | None, month: str | None, issues: list[QualityIssue]) -> None:
    scope = " ".join(x for x in (org, month) if x)
    print(f"\n=== {scope + ' ' if scope else ''}入力検査 ===")
    if not issues:
        print("  問題は見つかりませんでした")
        return
    _print_issue_lines(issues)


def _print_issue_lines(issues: list[QualityIssue]) -> None:
    for issue in issues:
        # 複数 workspace の組織では、同じ検査が workspace ごとに走って同じ文言が並ぶ。
        # どのスペースの話かを読めるよう名前を添える（単一 workspace では付かない）
        workspace = issue.scope.get("workspace")
        where = f"（{workspace}）" if workspace else ""
        print(f"  [{issue.severity.value}] {issue.code.value}{where}: {issue.message}")


def _run_analyze(args: argparse.Namespace) -> int:
    if args.days is not None and not args.preview:
        raise ValueError("--days は --preview 専用のオプションです")
    if args.decision_version is not None and args.preview:
        raise ValueError(
            "--decision-version は速報モードでは指定できません"
            "（速報は V2 判定を行いません）"
        )
    allow_missing = tuple(args.allow_missing_workspace or ())
    if allow_missing and args.preview:
        raise ValueError(
            "--allow-missing-workspace は速報モードでは指定できません"
            "（速報は欠月の workspace を需要 0 として扱いません）"
        )

    cfg = load_config(args.config)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    output_dir = _resolve_dir(args.output_dir, cfg, "output")

    # 判定の版: CLI の明示指定 > 設定の decision.version。
    # v2 は V2 判定の結論を主成果物へ写し（decision_evidence.apply）、根拠も書く
    decision_version = args.decision_version or cfg["decision"]["version"]

    # GitHub の参考値は config で有効にした組織だけ。書かれていない組織は GitHub 関連の
    # 処理と通知の一切から外れる（設計書 §15.1）
    gated = github_collect.gated_orgs(cfg)

    targets = _resolve_targets(input_dir, output_dir, args.org)
    # 使い方の誤りは分析を走らせる前に落とす（3組織の分析を完走してから失敗させない）
    nested = _nested_orgs(targets)
    allowed = _allow_missing_by_org(allow_missing, targets, cfg)
    if args.with_discussion:
        _check_allow_scope(tuple(args.allow_term or ()), len(targets))

    # 対象月: 未指定なら対象組織全体での最新月。その月のデータが無い組織はスキップ
    month = _resolve_month(targets, args.month)

    results: list[analyze.OrgAnalysisResult] = []
    skipped: list[str] = []
    written: list[tuple[str, Path]] = []
    n_previewed = 0
    for org, org_input, org_output in targets:
        org_allowed = allowed.get(org, ())
        # 入れ子の組織で欠月を許可した workspace があれば、欠月でも分析へ委ねる
        # （許可されていない開始済み workspace の欠月は analyze_org が止める）
        if month not in ingest.discover_org_months(org_input) and not (
            org in nested and org_allowed
        ):
            if len(targets) == 1:
                raise FileNotFoundError(_missing_month_message(
                    org_input, month, nested=org in nested))
            skipped.append(org)
            continue
        if args.preview:
            if decision_version == "v2":
                # 設定で有効にした V2 を黙って無視しない（速報は純モデルの一次判断で、
                # V2 判定の材料になる完全月の履歴を持たない）
                print(
                    f"{org}: 速報モードでは V2 判定を行いません"
                    "（decision.version の v2 は正式分析にだけ適用）"
                )
            if org in gated:
                # 有効にした GitHub 分析を速報で黙って無視しない
                print(
                    f"{org}: 速報モードでは github-summary を書きません"
                    "（参考値は正式分析でだけ出力）"
                )
            if cfg["adoption"]["enabled"]:
                # 有効にした人 × 月・チーム × 月の表とレポートを速報で黙って無視しない
                print(
                    f"{org}: 速報モードでは adoption-people・adoption-teams・adoption-report を"
                    "書きません（人 × 月の表・チーム × 月の表・レポートは正式分析でだけ出力）"
                )
            days = args.days
            # 入れ子の組織は --days の有無によらず workspace ごとの観測日数を突き合わせる
            # （速報は全 workspace に同じ倍率を掛けるので、--days では食い違いを直せない）
            detected = (
                analyze.preview_days(org_input, month)
                if days is None or org in nested else None
            )
            if days is None:
                days = detected
                if days is None:
                    raise ValueError(
                        f"--days <観測日数> を指定してください"
                        f"（{org}: スペンドレポートのファイル名に期間が無いため自動判別できません）"
                    )
                print(f"{org}: ファイル名の期間から観測日数 {days} 日を使用")
            pv = analyze.preview_org(org_input, month, cfg, days, org=org)
            if not pv.workspaces:
                if len(targets) == 1:
                    raise FileNotFoundError(_missing_month_message(org_input, month, nested=True))
                skipped.append(org)
                continue
            paths = report.write_preview(pv, org_output)
            _print_preview(pv, paths)
            written.append((org, org_output))
            n_previewed += 1
            continue
        v2 = decision_version == "v2"
        result = analyze.analyze_org(
            org_input, month, cfg, org, decision_context=v2,
            decision_version=decision_version, allow_missing=org_allowed,
        )
        if not result.workspaces:
            # どの workspace も対象月以前のデータを持たない（対象月のデータが無い組織と同じ）
            if len(targets) == 1:
                raise FileNotFoundError(_missing_month_message(org_input, month, nested=True))
            skipped.append(org)
            continue
        evidence: tuple[decision_evidence.EvidenceRow, ...] | None = None
        if v2:
            evidence = _evaluate_v2(result, org_input, cfg)
            result = decision_evidence.apply(result, evidence, cfg)
        paths = report.write_all(result, org_output)
        notices: list[str] = []
        if evidence is not None:
            _write_decision_evidence(result, evidence, org_output, paths)
        else:
            notices = _stale_evidence_notices(result, org_output)
        metrics: github_metrics.GithubMetrics | None = None
        commits: github_metrics.CommitMetrics | None = None
        caches: _PrCaches | None = None
        loaded: _GithubMonthLoad | None = None
        if org in gated:
            caches = _PrCaches(org_input / github_collect.PR_CACHE_DIRNAME, gated[org])
            loaded = _load_github_month(
                org_input, month, cfg, caches, _github_subjects(result)
            )
            metrics, commits, github_notices = _write_github_summary(
                org, org_output, month, loaded, paths,
            )
            notices += github_notices
            if metrics is None:
                # 書けなかった実行だけ、残っている成果物の時点が食い違うことを伝える。
                # 設定に無い組織では通知もしない（設計書 §15.1）
                notices += _stale_github_notices(org_output, month, org)
        annotations: dict[str, str] = {}
        if cfg["adoption"]["enabled"]:
            # 人 × 月・チーム × 月の表とレポートは組織の担当者へ共有しない資料なので、組織の
            # 出力ディレクトリではなく reports/summary/ に書く（考察の資料・混入チェックの
            # 対象にもしない）
            adoption_paths, adoption_annotations, adoption_notices = _write_adoption_outputs(
                org, org_input, output_dir, result, cfg, caches, loaded,
            )
            paths.update(adoption_paths)
            annotations.update(adoption_annotations)
            notices += adoption_notices
        results.append(result)
        written.append((org, org_output))
        _print_result(result, paths, evidence, notices, metrics, commits, annotations)

    if skipped:
        print(f"\n! {month} のスペンドレポートが無いためスキップした組織: {', '.join(skipped)}")
    if not results and not n_previewed:
        raise FileNotFoundError(f"{month} のデータを持つ組織がありません")

    if len(results) > 1:
        summary_path = report.write_org_summary(results, output_dir)
        _print_totals(results, summary_path)

    if args.with_discussion:
        return _run_discussions(
            written, month=month, input_dir=input_dir, output_dir=output_dir, cfg=cfg,
            preview=args.preview, force=args.force_discussion, dry_run=False,
            allow=tuple(args.allow_term or ()),
            include_previous=args.with_previous_discussion,
        )
    return 0


def _missing_month_message(org_input: Path, month: str, *, nested: bool) -> str:
    """対象月のスペンドレポートが無いことの説明（単一組織の実行で止めるとき）。"""
    if nested:
        return f"{org_input} のどの workspace にも {month} のスペンドレポートがありません"
    return f"{org_input}/spend/ に {month} のスペンドレポートがありません"


def _validate_month(month: str) -> str:
    """対象月の形式を確かめる（不正なら ValueError）。

    対象月は成果物とキャッシュのパスの一部になるため厳密に検証する。検証しないと
    `--month ../<他組織>/<月>` で別組織のファイルを読み書きできてしまう。
    """
    if not claude_receipts.MONTH_RE.fullmatch(month):
        raise ValueError(f"対象月の形式が不正です: {month!r}（YYYY-MM 形式で指定してください）")
    return month


def _resolve_month(targets: list[tuple[str, Path, Path]], month: str | None) -> str:
    """対象月。未指定なら対象組織全体での spend の最新月。"""
    if month is not None:
        return _validate_month(month)
    latest = [m[-1] for _, d, _ in targets if (m := ingest.discover_org_months(d))]
    if not latest:
        raise FileNotFoundError(
            "スペンドレポートがありません。docs/usage.md の月次運用手順に従いエクスポートしてください。"
        )
    month = max(latest)
    print(f"対象月未指定のため最新月を使用: {month}")
    return month


# 収集を中断した理由の表示語。gh の生出力・token・ヘッダの値は出さず、この語と
# HTTP ステータスだけを出す
_COLLECT_FAILURE_TEXT = {
    GhFailure.UNAUTHENTICATED: "gh の認証がありません（gh auth login を実行してください）",
    GhFailure.NOT_FOUND: "gh コマンドが見つかりません",
    GhFailure.TIMEOUT: "gh の応答がありません",
    GhFailure.RATE_LIMITED: "GitHub API の利用上限に達しました（時間をおいて再実行してください）",
    GhFailure.TOO_MANY_RESULTS: "1 日の merged PR が検索の上限（1000 件）を超えています",
    GhFailure.ERROR: "GitHub API の応答を解釈できませんでした",
}


def _discovery_reason(repos: github_collect.RepoDiscovery) -> str:
    """repository の一覧を得られなかった理由の表示語。

    出すのは分類（`GhFailure`）の文言と HTTP ステータスのうち、結果が持っているものだけで、
    gh の生出力は出さない。
    """
    parts = []
    if repos.failure is not None:
        parts.append(_COLLECT_FAILURE_TEXT[repos.failure])
    if repos.status is not None:
        parts.append(f"HTTP {repos.status}")
    return "・".join(parts)


# 単独で使う claude の操作と、それぞれに併用できるオプション
_CLAUDE_SOLO_FLAGS = {
    "--setup": frozenset(),
    "--finish-setup": frozenset(),
    "--login": frozenset(),
    "--list-orgs": frozenset({"--timeout", "--keep-browser"}),
    "--check-login": frozenset({"--timeout", "--keep-browser"}),
    "--import": frozenset(),
}
_CLAUDE_ACTION_FLAGS = (
    "--import", "--setup", "--finish-setup", "--login", "--list-orgs", "--check-login",
)


def _collect_flags(args: argparse.Namespace) -> dict[str, bool]:
    """collect のオプションごとの指定の有無。"""
    return {
        "--org": bool(args.org),
        "--month": args.month is not None,
        "--date": args.date is not None,
        "--output-dir": args.output_dir is not None,
        "--input-dir": args.input_dir is not None,
        "--profile": args.profile is not None,
        "--dry-run": args.dry_run,
        "--keep-browser": args.keep_browser,
        "--timeout": args.timeout is not None,
        "--import": args.import_run is not None,
        "--setup": args.setup is not None,
        "--finish-setup": args.finish_setup is not None,
        "--login": args.login is not None,
        "--list-orgs": args.list_orgs is not None,
        "--check-login": args.check_login is not None,
    }


def _check_collect_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """収集元ごとのオプションの組み合わせを確かめる（誤りは argparse と同じ終了コード 2）。

    必須かどうかが収集元で変わるので、argparse の required ではなくここで見る。claude の
    --setup・--finish-setup・--login・--list-orgs・--check-login・--import は単独で使う
    （`_CLAUDE_SOLO_FLAGS` に挙げたもの以外と併用すると、黙って無視されるオプションが
    できるため止める）。
    """
    given = _collect_flags(args)
    if args.source != "receipt":
        for flag in ("--date", "--output-dir"):
            if given[flag]:
                parser.error(f"{flag} は --source receipt でだけ使えます")
    if args.source in {"otel", "github"}:
        if not args.org or len(args.org) != 1:
            parser.error(f"--source {args.source} では --org を1つだけ指定してください")
        if args.month is None:
            parser.error(f"--source {args.source} では --month が必要です")
        for flag in ("--profile", "--dry-run", "--keep-browser", "--timeout"):
            if not given[flag]:
                continue
            if flag != "--dry-run":
                parser.error(f"{flag} は --source claude か receipt でだけ使えます")
            if args.source == "github":
                parser.error("--dry-run は --source github では使えません")
        for flag in _CLAUDE_ACTION_FLAGS:
            if given[flag]:
                parser.error(f"{flag} は --source claude でだけ使えます")
        return
    if args.timeout is not None and args.timeout < 1:
        parser.error("--timeout は 1 以上の分数を指定してください")
    if args.source == "receipt":
        for flag in (*_CLAUDE_ACTION_FLAGS, "--input-dir"):
            if given[flag]:
                parser.error(f"{flag} は --source receipt では使えません")
        if not args.output_dir:
            parser.error("--source receipt では --output-dir が必要です")
        try:
            claude_receipts.resolve_period(args.month, args.date, claude_export.local_today())
        except ValueError as exc:
            parser.error(str(exc))
        return
    solo = [flag for flag in _CLAUDE_SOLO_FLAGS if given[flag]]
    if len(solo) > 1:
        parser.error(f"{solo[0]} と {solo[1]} は同時に指定できません")
    if solo:
        allowed = _CLAUDE_SOLO_FLAGS[solo[0]]
        for flag in ("--org", "--month", "--profile", "--dry-run", "--keep-browser", "--timeout"):
            if given[flag] and flag not in allowed:
                parser.error(f"{flag} は {solo[0]} と同時に指定できません")


def _run_collect(args: argparse.Namespace) -> int:
    """外部データを収集してローカルへ保存する（設計書 §16.2）。

    github の対象は GitHub 分析を有効にした組織だけで、保存するのは merged PR の
    メタデータとコミット（設計書 §7.6）と、そのとき参照できた repository の一覧。claude は
    `_run_collect_claude`、otel は `_run_collect_otel`、receipt は `_run_collect_receipt`
    が受け持つ。
    いずれもレポートは書かず、判定にも影響しない。
    """
    cfg = load_config(args.config)
    if args.source == "receipt":
        return _run_collect_receipt(args, cfg)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    if args.source == "claude":
        return _run_collect_claude(args, cfg, input_dir)
    month = _validate_month(args.month)
    # 組織の存在は doctor と同じ経路で確かめる（このコマンドだけが受理する形を作らない）
    # 入れ子レイアウトの組織も受け付ける（キャッシュと対応表は組織直下に置くため、
    # workspace の分け方に依らない）
    org, org_input = _resolve_input_targets(input_dir, args.org)[0]

    if args.source == "otel":
        return _run_collect_otel(args, cfg, org, org_input, month)

    enabled = github_collect.gated_orgs(cfg)
    if org not in enabled:
        raise ValueError(
            f"組織 {org} は GitHub 分析が有効ではありません"
            f"（{WORKSPACE_CONFIG_NAME} の organizations.{org}.github_org に"
            " GitHub の Organization 名を設定してください）"
        )

    # 一覧は PR と一緒にキャッシュへ保存する（集計が gh を呼ばずに済むようにするため）。
    # 完全な一覧を得られなければ PR の検索へ進まない——一覧に載らなかった repository の
    # PR が後段で「対象外」へ流れ、参考指標が黙って小さく出るため
    repos = github_collect.discover_repositories(enabled[org])
    if not repos.complete:
        print(
            f"{org} {month}: repository の一覧を取得できませんでした"
            f"（{_discovery_reason(repos)}）。原因を除いてから再実行してください",
            file=sys.stderr,
        )
        return 1

    def on_window(window: github_collect.DateWindow, index: int, total: int) -> None:
        print(
            f"{org} {month}: {window.start}〜{window.end} を取得しています（{index}/{total}）",
            flush=True,
        )

    collected = github_collect.collect_merged_prs(
        enabled[org], month, org_input / github_collect.PR_CACHE_DIRNAME, repos=repos,
        on_window=on_window,
    )
    if collected.refreshed_schema:
        print("  キャッシュが以前の形式だったため、その月の全期間を再取得の対象にしました")
    print(
        f"{org} {month}: merged PR {collected.total} 件"
        f"・コミット {collected.commit_total} 件"
        f"（今回 {collected.upserted} 件を更新）→ {collected.path}"
    )
    print(
        f"  対象 repository {collected.repository_count} 件"
        f"（archived / fork / template を除外 {collected.excluded_repository_count} 件）"
    )
    if collected.failure is not None:
        reason = _COLLECT_FAILURE_TEXT[collected.failure]
        if collected.status is not None:
            reason += f"（HTTP {collected.status}）"
        print(
            f"  収集を中断しました: {collected.stopped.start}〜{collected.stopped.end} で"
            f"{reason}。完了した期間は保存済みで、再実行すると続きから収集します",
            file=sys.stderr,
        )
        return 1
    if not collected.complete:
        print("  対象月の直近の期間は次回の実行で再取得します"
              "（期間の終わりから1日が過ぎるまで完了にしないため）")
    return 0


def _byte_size(value: int) -> str:
    """読み取り量を1024の累乗で、小数1桁の MiB・GiB にする。"""
    unit, label = (1024 ** 3, "GiB") if value >= 1024 ** 3 else (1024 ** 2, "MiB")
    # 上限に桁の制限はない。全体を float にせず端数だけを丸めて、桁あふれを防ぐ。
    whole, remainder = divmod(value, unit)
    tenths = round(remainder * 10 / unit)
    return f"{whole + tenths // 10}.{tenths % 10} {label}"


def _run_collect_otel(args: argparse.Namespace, cfg: dict, org: str,
                      org_input: Path, month: str) -> int:
    """OpenTelemetry の月の集計を取得し、定義・見積もり・保存結果を表示する。"""
    enabled = otel_collect.gated_orgs(cfg)
    if org not in enabled:
        raise ValueError(
            f"組織 {org} は OpenTelemetry の取得が有効ではありません"
            f"（{WORKSPACE_CONFIG_NAME} の organizations.{org}.otel に"
            " BigQuery の表を設定してください）"
        )
    maximum = cfg["otel"]["maximum_bytes_billed"]

    def on_schema(absent: tuple[str, ...]) -> None:
        suffix = "（表に無い属性: " + ", ".join(absent) + "）" if absent else ""
        print(f"{org} {month}: 表の定義を確認しました{suffix}", flush=True)

    def on_estimate(estimated: int) -> None:
        print(f"{org} {month}: 読み取り量の見積もり {_byte_size(estimated)}"
              f"（上限 {_byte_size(maximum)}）", flush=True)

    cache_dir = org_input / otel_collect.OTEL_CACHE_DIRNAME
    cache = otel_collect.collect_events(
        org, month, cache_dir, enabled[org], maximum, dry_run=args.dry_run,
        on_schema=on_schema, on_estimate=on_estimate,
    )
    if cache is None:
        print("（--dry-run のため取得していません）")
        return 0
    people = len({row.email for row in (*cache.rows, *cache.sessions)})
    print(f"{org} {month}: {people} 人・イベントの行 {len(cache.rows)} 件"
          f"・セッションの行 {len(cache.sessions)} 件 → "
          f"{otel_collect.otel_cache_path(cache_dir, month)}")
    excluded = dict(cache.excluded_events)
    print("  集計しなかったイベント: "
          f"organization.id が空 {excluded['organization_empty']} 件"
          f"・別の組織 {excluded['organization_other']} 件"
          f"・メールアドレスが空 {excluded['email_empty']} 件")
    if not cache.rows and sum(excluded.values()) > 0:
        print("集計したイベントがありません。organization_ids と、"
              "利用者のメールアドレスの属性を確かめてください")
    return 0


# 取得のモードの表示名
_CLAUDE_MODE_TEXT = {
    claude_export.MODE_CURRENT: "当月モード",
    claude_export.MODE_PREVIOUS: "前月モード",
}


def _run_collect_claude(args: argparse.Namespace, cfg: dict, input_dir: Path) -> int:
    """claude.ai の CSV 取得（設計書 §14）。

    対象は claude_export を設定した組織／workspace だけ。プロファイルごとに順に（同時には
    起動しない）、専用プロファイルの Chrome を起動して拡張機能に取得させ、manifest を
    待って検証・配置し、Chrome を終了させる。--setup・--finish-setup・--login・--list-orgs は
    プロファイルの準備、--check-login はログインセッションの確認、--import は staging に
    残った実行の配置のやり直し、--dry-run は計画の表示だけ。
    """
    settings = cfg["claude_export"]
    if args.setup is not None:
        return _claude_setup(args.setup, settings)
    if args.finish_setup is not None:
        return _claude_finish_setup(args.finish_setup, settings)
    if args.login is not None:
        return _claude_login(args.login, settings)
    if args.list_orgs is not None:
        return _claude_list_orgs(
            args.list_orgs, settings,
            timeout_minutes=args.timeout or settings["timeout_minutes"],
            keep_browser=args.keep_browser,
        )
    if args.check_login is not None:
        return _claude_check_login(
            args.check_login, cfg, settings,
            timeout_minutes=args.timeout or settings["timeout_minutes"],
            keep_browser=args.keep_browser,
        )
    targets = claude_export.gated_targets(cfg["organizations"])
    if args.import_run is not None:
        return _claude_import(args.import_run, cfg, input_dir, targets)
    if not targets:
        _claude_print_no_targets()
        return 1
    month = None if args.month is None else _validate_month(args.month)
    runs = claude_export.plan_runs(
        targets, month=month, today=claude_export.local_today(),
        orgs=args.org, profile=args.profile,
    )
    if not runs:
        _claude_print_no_profile_targets(args.profile)
        return 1
    reason = claude_export.not_ready_reason(
        runs[0].mode, runs[0].month, now=claude_export.utc_now(),
        tz=claude_export.local_timezone(),
    )
    if reason is not None:
        if args.month is None:
            print(reason)
            return 0
        print(f"エラー: {reason}", file=sys.stderr)
        return 1
    if args.dry_run:
        _print_claude_plan(runs, settings, input_dir)
        return 0
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    profiles_dir, staging_dir = _claude_dirs(settings)
    timeout_minutes = args.timeout or settings["timeout_minutes"]
    succeeded = True
    for run in runs:
        ok = _claude_collect_run(
            run, chrome, profiles_dir, staging_dir, cfg, input_dir,
            timeout_minutes=timeout_minutes, keep_browser=args.keep_browser,
        )
        succeeded = succeeded and ok
    return 0 if succeeded else 1


def _claude_print_no_targets() -> None:
    """claude_export を設定した組織が無いときの案内（既定の不活性のまま実行したとき）。"""
    print(
        "claude_export を設定した組織がありません"
        f"（{WORKSPACE_CONFIG_NAME} の organizations.<組織名>.claude_export に"
        " profile と org_id を書く）",
        file=sys.stderr,
    )


def _claude_print_no_profile_targets(profile: str) -> None:
    # 組織名の誤りは plan_runs が止めるので、空になるのはプロファイルで絞ったときだけ
    print(
        f"--profile {profile} を使う claude_export の対象がありません"
        "（対象組織の claude_export.profile を確認してください）",
        file=sys.stderr,
    )


def _print_plan_environment(settings: dict) -> Path:
    """計画の冒頭に Chrome と staging の場所を表示し、プロファイルの置き場を返す。"""
    configured = settings["chrome_path"]
    chrome = claude_export.find_chrome(configured)
    if chrome is not None:
        print(f"Chrome: {chrome}")
    elif configured:
        print(f"Chrome: {configured} が見つかりません（claude_export.chrome_path を確認してください）")
    else:
        print("Chrome: 見つかりません。claude_export.chrome_path を設定してください")
    profiles_dir, staging_dir = _claude_dirs(settings)
    print(f"staging: {staging_dir}")
    return profiles_dir


def _print_claude_plan(
    runs: list[claude_export.ProfileRun], settings: dict, input_dir: Path
) -> None:
    """取得の計画を表示する（手元で確かめるための表示なので、UUID とパスをそのまま出す）。"""
    profiles_dir = _print_plan_environment(settings)
    width = max(len(target.dir) for run in runs for target in run.targets)
    for run in runs:
        profile_dir = claude_export.profile_path(profiles_dir, run.profile)
        state = "" if profile_dir.is_dir() else f"（未作成。--setup {run.profile} が必要）"
        print(
            f"profile {run.profile}: {_CLAUDE_MODE_TEXT[run.mode]}（{run.month}）"
            f"  プロファイル {profile_dir}{state}"
        )
        for target in run.targets:
            dest = claude_export.target_dir(input_dir, target)
            dirs = [claude_export.KIND_DIRS[kind] for kind in target.kinds]
            shown = dirs[0] if len(dirs) == 1 else "{" + ",".join(dirs) + "}"
            note = "" if dest.is_dir() else "  組織ディレクトリがありません（init-org で作成）"
            print(
                f"  {target.dir.ljust(width)}  {target.org_id}  {', '.join(target.kinds)}"
                f"  → {dest}{os.sep}{shown}{os.sep}{note}"
            )


def _run_collect_receipt(args: argparse.Namespace, cfg: dict) -> int:
    """領収書の取得を計画し、プロファイルごとに実行する（設計書 §14.6）。"""
    targets = claude_export.gated_targets(cfg["organizations"])
    if not targets:
        _claude_print_no_targets()
        return 1
    start, end = claude_receipts.resolve_period(args.month, args.date, claude_export.local_today())
    runs = claude_receipts.plan_runs(
        targets, start=start, end=end, orgs=args.org, profile=args.profile,
    )
    if not runs:
        _claude_print_no_profile_targets(args.profile)
        return 1
    settings = cfg["claude_export"]
    output_dir = Path(args.output_dir).absolute()
    if args.dry_run:
        _print_receipt_plan(runs, settings, output_dir)
        return 0
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    profiles_dir, staging_dir = _claude_dirs(settings)
    print(_receipt_period_line(start, end))
    print(f"保存先: {output_dir}")
    timeout_minutes = args.timeout or settings["timeout_minutes"]
    succeeded = True
    for run in runs:
        ok = _receipt_collect_run(
            run, chrome, profiles_dir, staging_dir, output_dir,
            timeout_minutes=timeout_minutes, keep_browser=args.keep_browser,
            warning_days=settings["login_warning_days"],
        )
        succeeded = succeeded and ok
    return 0 if succeeded else 1


def _receipt_period_line(start: dt.date, end: dt.date) -> str:
    period = str(start) if start == end else f"{start}〜{end}"
    return f"期間: {period}"


def _print_receipt_plan(
    runs: list[claude_receipts.ReceiptRun], settings: dict, output_dir: Path
) -> None:
    """期間・保存先と、プロファイルごとの対象・保存名の形を表示する。"""
    profiles_dir = _print_plan_environment(settings)
    print(_receipt_period_line(runs[0].start, runs[0].end))
    note = "" if output_dir.exists() else "（無ければ配置のときに作る）"
    print(f"保存先: {output_dir}{note}")
    width = max(len(target.dir) for run in runs for target in run.targets)
    for run in runs:
        profile_dir = claude_export.profile_path(profiles_dir, run.profile)
        state = "" if profile_dir.is_dir() else (
            f"（未作成。collect --source claude --setup {run.profile} が必要）"
        )
        print(f"profile {run.profile}: プロファイル {profile_dir}{state}")
        for target in run.targets:
            print(
                f"  {target.dir.ljust(width)}  {target.org_id}"
                f"  → <日付>_{claude_receipts.space_name(target)}_<元のファイル名>"
            )


# 取得の待機の間隔と、進捗がこの秒数止まったら出す案内の間隔（秒）
_CLAUDE_POLL_SECONDS = 2.0
_CLAUDE_NOTICE_SECONDS = 60.0
# 進捗が止まったときの案内（ログインや外部セキュリティ検証の待ちはブラウザにしか出ない）
_CLAUDE_NOTICE_TEXT = "ブラウザに「要操作」の表示が出ていないか確認してください"
# --finish-setup で Chrome の終了を待つ上限（秒）
_CLAUDE_STOP_SECONDS = 30.0
# 待機に使う時計と sleep（テストが差し替えて待ち時間を縮める）
_monotonic: Callable[[], float] = time.monotonic
_sleep: Callable[[float], None] = time.sleep


def _claude_dirs(settings: dict) -> tuple[Path, Path]:
    """プロファイルの置き場と staging（絶対パス。Chrome の設定へ書くので相対にしない）。

    上書きファイルに書いた相対パスは、ロード時に設定ファイルの置き場所を基準に解決済み。
    """
    return (
        claude_export.expand_setting_path(settings["profiles_dir"]).absolute(),
        claude_export.expand_setting_path(settings["staging_dir"]).absolute(),
    )


def _claude_chrome(settings: dict) -> Path | None:
    """Chrome の実行ファイル。見つからなければ案内を出して None。"""
    configured = settings["chrome_path"]
    chrome = claude_export.find_chrome(configured)
    if chrome is None and configured:
        print(
            f"エラー: Chrome が見つかりません: {configured}"
            "（claude_export.chrome_path を確認してください）",
            file=sys.stderr,
        )
    elif chrome is None:
        print(
            "エラー: Chrome が見つかりません。Google Chrome を入れるか、"
            f"{WORKSPACE_CONFIG_NAME} の claude_export.chrome_path に実行ファイルの"
            "絶対パスを書いてください",
            file=sys.stderr,
        )
    return chrome


def _claude_profile_ready(profile: str, profiles_dir: Path, staging_dir: Path) -> bool:
    """ダウンロード先が staging で、同梱の拡張機能が読み込まれ有効になっているか。

    ダウンロード先を先に確かめ、どちらかの確認を通らなければ案内して False。
    """
    path = claude_export.profile_preferences_path(profiles_dir, profile)
    problem = ""
    try:
        ready = claude_export.preferences_ready(claude_export.read_preferences(path), staging_dir)
    except FileNotFoundError:
        ready = False
    except (OSError, ValueError) as exc:
        ready, problem = False, f"（{exc}）"
    if not ready:
        print(
            f"  プロファイル {profile} の設定が済んでいません{problem}。先に "
            f"collect --source claude --setup {profile} を実行し、ブラウザの操作の後に "
            f"--finish-setup {profile} を実行してください",
            file=sys.stderr,
        )
        return False
    return _claude_extension_ready(profile, profiles_dir, finishing_setup=False)


def _claude_launch(chrome: Path, profile_dir: Path, url: str) -> None:
    claude_export.launch_chrome(claude_export.launch_command(chrome, profile_dir, url))


def _claude_start_run(
    run_id: str, record: dict, chrome: Path, profile_dir: Path, staging_dir: Path,
) -> None:
    """実行ディレクトリに計画を書いてから Chrome を起動する。"""
    claude_export.run_dir(staging_dir, run_id).mkdir(parents=True)
    claude_export.write_run_record(claude_export.run_record_path(staging_dir, run_id), record)
    _claude_launch(chrome, profile_dir, claude_export.trigger_url(record["spec"]))
    print(
        f"  Chrome を起動しました（run_id {run_id}）。進み具合はブラウザの実行ページにも"
        "表示されます",
        flush=True,
    )


def _claude_close(profile_dir: Path, chrome: Path) -> None:
    """そのプロファイルの Chrome を終了させる。見つからなければ警告だけ（失敗にしない）。

    対象は起動に使った実行ファイル（chrome）とプロファイルの両方が一致するプロセスだけ。
    """
    pids = claude_export.list_chrome_pids(profile_dir, chrome=chrome)
    if not pids:
        print(
            "  警告: このプロファイルの Chrome のプロセスが見つかりませんでした"
            "（開いていればブラウザを閉じてください）",
            file=sys.stderr,
        )
        return
    claude_export.terminate_chrome(pids, profile_dir=profile_dir, chrome=chrome)
    print("  Chrome を終了しました")


def _claude_try_read(path: Path, read: Callable[[Path], object]) -> object | None:
    """拡張機能が書くファイルを読む。まだ無いか読めなければ None（書きかけとみなして待つ）。"""
    if not path.is_file():
        return None
    try:
        return read(path)
    except (OSError, ValueError):
        return None


def _claude_wait(
    read: Callable[[], object | None],
    timeout_minutes: int,
    tick: Callable[[], bool] | None = None,
    notice: str | None = _CLAUDE_NOTICE_TEXT,
) -> object | None:
    """read が値を返すまで待つ（None は「まだ」）。時間切れなら None。

    待つ間は tick（途中経過の表示。進捗があれば True）を呼び、値が届いたときも返す前に
    1 回呼ぶ（直前の確認の後、値より先に書かれた途中経過も表示しきる）。進捗も案内も
    無いまま _CLAUDE_NOTICE_SECONDS が過ぎたら notice（既定はブラウザの表示を確かめる
    案内）を出す（取得が進んでいる間は出さない）。notice が None なら案内を出さない
    （人の操作を待たないログインの確認）。
    """
    start = _monotonic()
    deadline = start + timeout_minutes * 60
    quiet_since = start
    while True:
        value = read()
        if value is not None:
            if tick is not None:
                tick()
            return value
        if tick is not None and tick():
            quiet_since = _monotonic()
        now = _monotonic()
        if now >= deadline:
            return None
        if notice is not None and now - quiet_since >= _CLAUDE_NOTICE_SECONDS:
            print(f"  待機中（{int((now - start) // 60)} 分経過）: {notice}", flush=True)
            quiet_since = now
        _sleep(_CLAUDE_POLL_SECONDS)


def _claude_progress(path: Path) -> Callable[[], bool]:
    """progress.json に増えた結果を 1 行ずつ表示する関数（増えていれば True を返す）。"""
    shown = 0

    def tick() -> bool:
        nonlocal shown
        progress = _claude_try_read(path, claude_export.read_manifest)
        if progress is None:
            return False
        records = progress[2]
        for record in records[shown:]:
            state = "ok" if record.ok else f"失敗 {record.reason or '理由の記録なし'}"
            print(f"  {record.dir} {record.kind}: {state}", flush=True)
        grew = len(records) > shown
        shown = max(shown, len(records))
        return grew

    return tick


def _receipt_progress(
    path: Path, run: claude_receipts.ReceiptRun, run_id: str,
) -> Callable[[], bool]:
    """計画と照合できた途中経過のうち、まだ表示していないスペースを表示する。"""
    shown: set[str] = set()

    def tick() -> bool:
        progress = _claude_try_read(path, claude_receipts.read_manifest)
        if progress is None:
            return False
        try:
            records = claude_receipts.progress_results(progress, run, run_id)
        except ValueError:
            return False
        grew = False
        for target, record in records:
            if target.dir in shown:
                continue
            if record.ok:
                acquired = sum(receipt.ok for receipt in record.receipts)
                failed = len(record.receipts) - acquired
                line = (
                    f"請求書 {record.rows} 行・期間内 {record.matched} 件"
                    f"（取得 {acquired}・失敗 {failed}）"
                )
            else:
                line = f"失敗 {claude_receipts.extension_reason_text(record.reason)}"
            print(f"  {target.dir}: {line}", flush=True)
            shown.add(target.dir)
            grew = True
        return grew

    return tick


def _print_receipt_results(results: Sequence[claude_receipts.SpaceResult], run_dir: Path) -> None:
    """スペースと領収書の結果を順に表示し、配置・取得済み・失敗の件数をまとめる。"""
    labels = {"placed": "配置", "already_present": "取得済み", "failed": "失敗"}
    counts = dict.fromkeys(labels, 0)
    for space in results:
        directory = space.target.dir
        if space.failure is not None:
            counts["failed"] += 1
            print(f"  失敗: {directory} {claude_receipts.reason_text(space.failure)}")
            continue
        if not space.receipts:
            print(f"  対象なし: {directory}（期間に請求書がありません）")
        for receipt in space.receipts:
            counts[receipt.status] += 1
            detail = (
                claude_receipts.reason_text(receipt.failure)
                if receipt.failure is not None else f"→ {receipt.name}"
            )
            print(f"  {labels[receipt.status]}: {receipt.date} {directory} {detail}")
    summary = "・".join(f"{label} {counts[status]} 件" for status, label in labels.items())
    if counts["failed"]:
        summary += f"（取得したファイルは {run_dir} に残っています）"
    print(f"  {summary}")


def _receipt_collect_run(
    run: claude_receipts.ReceiptRun,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    output_dir: Path,
    *,
    timeout_minutes: int,
    keep_browser: bool,
    warning_days: int,
) -> bool:
    """起動前の確認を通ったプロファイルだけをロックして領収書を取得する。"""
    profile = run.profile
    print(f"profile {profile}: 領収書", flush=True)
    if not _claude_profile_ready(profile, profiles_dir, staging_dir):
        return False
    prefs_path = claude_export.profile_preferences_path(profiles_dir, profile)
    prefs = _claude_try_read(prefs_path, claude_export.read_preferences)
    if not claude_export.receipt_downloads_allowed(prefs):
        print(
            f"  プロファイル {profile} に、領収書のページからの自動ダウンロードの許可がありません。"
            f"collect --source claude --finish-setup {profile} を実行してください",
            file=sys.stderr,
        )
        return False
    now = claude_export.local_now()
    run_id = claude_receipts.new_run_id(profile, now)
    try:
        with claude_export.profile_lock(staging_dir, profile):
            return _receipt_collect_locked(
                run, run_id, now, chrome, claude_export.profile_path(profiles_dir, profile),
                staging_dir, output_dir, timeout_minutes=timeout_minutes,
                keep_browser=keep_browser, warning_days=warning_days,
            )
    except claude_export.ProfileBusyError as exc:
        print(f"  {exc}", file=sys.stderr)
        return False


def _receipt_collect_locked(
    run: claude_receipts.ReceiptRun,
    run_id: str,
    now: dt.datetime,
    chrome: Path,
    profile_dir: Path,
    staging_dir: Path,
    output_dir: Path,
    *,
    timeout_minutes: int,
    keep_browser: bool,
    warning_days: int,
) -> bool:
    """ロックを取った後に Chrome を起動し、最後の結果を待って領収書を配置する。"""
    record = claude_receipts.run_record(run, run_id, now)
    _claude_start_run(run_id, record, chrome, profile_dir, staging_dir)
    manifest = _claude_wait(
        lambda: _claude_try_read(
            claude_export.manifest_path(staging_dir, run_id), claude_receipts.read_manifest),
        timeout_minutes,
        tick=_receipt_progress(claude_export.progress_path(staging_dir, run_id), run, run_id),
    )
    if manifest is None:
        print(
            f"  {timeout_minutes} 分待っても取得が終わりませんでした。Chrome は開いたままに"
            "しています。ブラウザの表示を確認し、Chrome を閉じてから取り直してください"
            "（時間が足りないときは --timeout で延ばす）",
            file=sys.stderr,
        )
        return False
    try:
        results = claude_receipts.place_receipts(run, run_id, manifest, staging_dir, output_dir)
    except ValueError as exc:
        print(f"  {exc}。配置しません", file=sys.stderr)
        results = None
    else:
        _print_receipt_results(results, claude_export.run_dir(staging_dir, run_id))
    _claude_session_note(run.profile, run_id, staging_dir, warning_days)
    if not keep_browser:
        _claude_close(profile_dir, chrome)
    elif results is not None and claude_receipts.aborted(results):
        sys.stdout.flush()
        print(
            "  ダウンロードを確かめられずに打ち切りました。Chrome を閉じてから取り直してください",
            file=sys.stderr,
        )
    return results is not None and claude_receipts.succeeded(results)


def _claude_place(
    run: claude_export.ProfileRun,
    run_id: str,
    manifest: tuple[str, str, list[claude_export.ExportRecord]],
    staging_dir: Path,
    cfg: dict,
    input_dir: Path,
    *,
    fetched_on: dt.date,
) -> bool:
    """manifest の結果を計画と突き合わせ、検証に通ったファイルを入力へ配置する。

    1 件ずつ「配置」か「失敗」を表示し、すべて配置できたときだけ True。失敗したファイルは
    staging に残る（表示したパスで中身を確かめられる）。置く名前は
    `claude_export.placement_name` が決め（fetched_on は取得日・UTC の日付）、名前を変えた
    ときは「配置:」の行にその旨を添える。staging のファイル名は変えない。
    """
    found_id, _mode, records = manifest
    if found_id != run_id:
        print(
            f"  manifest の run_id（{found_id}）がこの実行（{run_id}）と一致しません。"
            "配置しません",
            file=sys.stderr,
        )
        return False
    run_path = claude_export.run_dir(staging_dir, run_id)
    placed = failed = 0
    for target, kind, record in claude_export.match_results(run, records):
        where = f"{target.dir} {kind}"
        if not record.ok:
            print(f"  失敗: {where} {record.reason or '理由の記録なし'}（{run_path}）")
            failed += 1
            continue
        src = claude_export.staged_file(staging_dir, run_id, target, kind, record.filename)
        verdict = claude_export.verify_export(
            src, kind, run.month, columns_aliases=cfg["columns"], org_id=target.org_id)
        if not verdict.ok:
            print(f"  失敗: {where} {verdict.reason}（{src}）")
            failed += 1
            continue
        name = claude_export.placement_name(record.filename, kind, run.mode, fetched_on)
        try:
            dest = claude_export.place_export(src, input_dir, target, kind, dest_name=name)
        except (OSError, ValueError) as exc:
            print(f"  失敗: {where} {exc}（{src}）")
            failed += 1
            continue
        note = "" if name == record.filename else f"（終了日を取得日 {fetched_on} に変更）"
        print(f"  配置: {dest}{note}")
        placed += 1
    print(f"  配置 {placed} 件・失敗 {failed} 件")
    return failed == 0


def _claude_collect_run(
    run: claude_export.ProfileRun,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    cfg: dict,
    input_dir: Path,
    *,
    timeout_minutes: int,
    keep_browser: bool,
) -> bool:
    """1 つのプロファイルの取得（起動 → manifest の待機 → 検証・配置 → 終了）。成功なら True。

    取得から後始末までプロファイルのロックを持つ（同じプロファイルの実行が動いていれば
    その実行だけを失敗にする）。時間切れのときは Chrome を終了させない（ログインや外部
    セキュリティ検証を人が済ませれば取得は続くので、その後に --import で配置できる）。
    """
    print(f"profile {run.profile}: {_CLAUDE_MODE_TEXT[run.mode]}（{run.month}）", flush=True)
    reason = claude_export.not_ready_reason(
        run.mode, run.month, now=claude_export.utc_now(), tz=claude_export.local_timezone(),
        today=claude_export.local_today(),
    )
    if reason is not None:
        print(f"  {reason}", file=sys.stderr)
        return False
    if not _claude_profile_ready(run.profile, profiles_dir, staging_dir):
        return False
    now = claude_export.local_now()
    run_id = claude_export.new_run_id(run, now)
    try:
        with claude_export.profile_lock(staging_dir, run.profile):
            return _claude_collect_locked(
                run, run_id, now, chrome, profiles_dir, staging_dir, cfg, input_dir,
                timeout_minutes=timeout_minutes, keep_browser=keep_browser,
            )
    except claude_export.ProfileBusyError as exc:
        print(f"  {exc}", file=sys.stderr)
        return False


def _claude_collect_locked(
    run: claude_export.ProfileRun,
    run_id: str,
    now: dt.datetime,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    cfg: dict,
    input_dir: Path,
    *,
    timeout_minutes: int,
    keep_browser: bool,
) -> bool:
    """ロックを取った後の 1 回の取得（`_claude_collect_run` から呼ぶ）。"""
    profile_dir = claude_export.profile_path(profiles_dir, run.profile)
    record = claude_export.run_record(run, run_id, now)
    _claude_start_run(run_id, record, chrome, profile_dir, staging_dir)
    manifest = _claude_wait(
        lambda: _claude_try_read(
            claude_export.manifest_path(staging_dir, run_id), claude_export.read_manifest),
        timeout_minutes,
        tick=_claude_progress(claude_export.progress_path(staging_dir, run_id)),
    )
    if manifest is None:
        print(
            f"  {timeout_minutes} 分待っても取得が終わりませんでした。Chrome は開いたままに"
            "しています。ブラウザの表示を確認し、取得が終わったら "
            f"collect --source claude --import {run_id} で配置できます",
            file=sys.stderr,
        )
        return False
    # 取得日は run.json の created_at と同じ時刻の UTC の日付（--import でも同じ日になる）
    ok = _claude_place(run, run_id, manifest, staging_dir, cfg, input_dir,
                       fetched_on=now.astimezone(dt.UTC).date())
    _claude_session_note(
        run.profile, run_id, staging_dir, cfg["claude_export"]["login_warning_days"])
    if not keep_browser:
        _claude_close(profile_dir, chrome)
    return ok


# ログインセッションの状態の表示名
_CLAUDE_SESSION_TEXT = {
    claude_export.SESSION_VALID: "有効",
    claude_export.SESSION_EXPIRING: "期限間近",
    claude_export.SESSION_INVALID: "無効",
    claude_export.SESSION_UNKNOWN: "不明",
}


def _claude_session_note(profile: str, run_id: str, staging_dir: Path, warning_days: int) -> None:
    """取得の最後に、拡張機能が書いた session.json からログインの Cookie の期限を 1 行添える。

    session.json が無ければ何も出さない（拡張機能が書けなかったときも取得は成功のまま）。
    読めなければ警告を 1 行だけ出す。取得の成否には影響させない。
    """
    path = claude_export.session_path(staging_dir, run_id)
    if not path.is_file():
        return
    try:
        check = claude_export.read_session(path)
        if check.run_id != run_id:
            raise ValueError(f"{path.name} の run_id（{check.run_id}）がこの実行と一致しません")
    except (OSError, ValueError) as exc:
        print(f"  警告: ログインの Cookie の期限を読めませんでした（{exc}）", file=sys.stderr)
        return
    status = claude_export.session_status(
        check, now=claude_export.utc_now(), warning_days=warning_days)
    if status.state not in (claude_export.SESSION_VALID, claude_export.SESSION_EXPIRING):
        print(f"  ログインの Cookie の期限: {_CLAUDE_SESSION_TEXT[status.state]}（{status.reason}）")
        return
    when = claude_export.format_expiry(check.cookie_expires_at, claude_export.local_timezone())
    line = f"  ログインの Cookie の期限: {when}（{claude_export.remaining_text(status.remaining_days)}）"
    if status.state == claude_export.SESSION_EXPIRING:
        line += f"。collect --source claude --login {profile} でログインし直してください"
    print(line)


def _claude_import(
    run_id: str, cfg: dict, input_dir: Path, targets: list[claude_export.ExportTarget]
) -> int:
    """staging に残った実行の manifest から、検証と配置だけをやり直す（Chrome には触れない）。

    計画は run.json から組み直す（対象月はその実行のもの）。取得日は run.json の created_at の
    UTC の日付（取り込む日ではない）。manifest の検証と配置は取得と同じプロファイルの
    ロックを持って行う。
    """
    if not claude_export.is_run_id(run_id):
        raise ValueError(f"--import の run_id '{run_id}' は staging の実行ディレクトリ名ではありません")
    _, staging_dir = _claude_dirs(cfg["claude_export"])
    record_path = claude_export.run_record_path(staging_dir, run_id)
    if not record_path.is_file():
        print(
            f"エラー: {record_path} がありません（run_id と claude_export.staging_dir を"
            "確認してください）",
            file=sys.stderr,
        )
        return 1
    record = claude_export.read_run_record(record_path)
    if record.get("run_id") != run_id:
        raise ValueError(f"{record_path} の run_id が {run_id} ではありません")
    spec = record.get("spec")
    if isinstance(spec, dict) and spec.get("action") == claude_receipts.ACTION:
        raise ValueError(
            "領収書の取得の実行は --import できません（collect --source receipt で取り直してください）"
        )
    run = claude_export.restore_run(record, targets)
    fetched_on = claude_export.fetched_on_from_record(record)
    print(f"profile {run.profile}: {_CLAUDE_MODE_TEXT[run.mode]}（{run.month}）run_id {run_id}")
    with claude_export.profile_lock(staging_dir, run.profile):
        manifest = claude_export.manifest_path(staging_dir, run_id)
        if not manifest.is_file():
            print(
                f"エラー: {manifest} がまだありません（ブラウザの取得が終わってから"
                "再実行してください）",
                file=sys.stderr,
            )
            return 1
        placed = _claude_place(
            run, run_id, claude_export.read_manifest(manifest), staging_dir, cfg, input_dir,
            fetched_on=fetched_on)
    return 0 if placed else 1


def _claude_setup(profile: str, settings: dict) -> int:
    """専用プロファイルを作って Chrome を起動し、人が行う手順を表示して終わる（待たない）。

    ログインと拡張機能の読み込みは人がブラウザで行い、終わったら --finish-setup で
    Chrome の終了と設定の書き込みをする。何度実行しても既存のプロファイルを壊さない。
    """
    claude_export.validate_profile_name(profile)
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    profiles_dir, staging_dir = _claude_dirs(settings)
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    profile_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    _claude_launch(chrome, profile_dir, claude_export.LOGIN_URL)
    print(f"プロファイル {profile} の Chrome を起動しました（{profile_dir}）")
    print("ブラウザで次を行ってください:")
    print("  1. claude.ai にログインする（メールに届くワンタイムコードを使う）")
    print("  2. アドレスバーに chrome://extensions を入力して開き、右上の「デベロッパーモード」を"
          "有効にして、「パッケージ化されていない拡張機能を読み込む」で次のフォルダを選ぶ:")
    print(f"     {claude_export.extension_dir().resolve()}")
    print(f"  3. ブラウザの操作が終わったら collect --source claude --finish-setup {profile} を"
          "実行する（Chrome はコマンドが終了させる）")
    return 0


def _claude_read_optional_preferences(path: Path) -> dict | None:
    """Preferences 類を読む。無い・読めない・壊れているなら None（無いものとして扱う）。"""
    try:
        return claude_export.read_preferences(path)
    except (OSError, ValueError):
        return None


def _claude_extension_ready(profile: str, profiles_dir: Path, *, finishing_setup: bool) -> bool:
    """読める Preferences 類で拡張機能を確かめ、使えなければ操作を案内して False。

    案内はどちらの呼び出しでも、--setup で専用プロファイルの Chrome を開き、chrome://extensions
    で直してから --finish-setup を実行する順にする（--finish-setup はその前に Chrome を終了させて
    いるため、開き直す手順が要る）。finishing_setup は --finish-setup 中の呼び出しかどうかで、
    真なら「エラー: 」で始めて --finish-setup を「もう一度」実行するよう案内し、偽（起動前の
    確認）ならプロファイル名を添えて字下げする。
    """
    expected = claude_export.extension_dir().resolve()
    paths = (
        claude_export.secure_preferences_path(profiles_dir, profile),
        claude_export.profile_preferences_path(profiles_dir, profile),
    )
    loaded = [_claude_read_optional_preferences(path) for path in paths]
    state = claude_export.extension_install_state(
        (prefs for prefs in loaded if prefs is not None), expected,
    )
    if state == claude_export.EXTENSION_OK:
        return True

    reason, action = {
        claude_export.EXTENSION_MISSING: (
            "拡張機能の読み込みを確認できませんでした。Chrome の更新の後などに外れることがあります。",
            f"デベロッパーモードをオンにし、同梱のフォルダ {expected} を読み込んでください。",
        ),
        claude_export.EXTENSION_OTHER_PATH: (
            "拡張機能が別の場所から読み込まれています。",
            f"seat-analyzer export を削除してから、同梱のフォルダ {expected} を読み込み直してください。",
        ),
        claude_export.EXTENSION_DISABLED: (
            "拡張機能が無効になっています。",
            (
                "デベロッパーモードと seat-analyzer export をオンにしてください"
                f"（オンにできなければ拡張機能を削除してから、同梱のフォルダ {expected} を読み込み直す）。"
            ),
        ),
    }[state]
    prefix, again = ("エラー: ", "もう一度 ") if finishing_setup else (f"  プロファイル {profile}: ", "")
    print(
        f"{prefix}{reason}collect --source claude --setup {profile} で Chrome を開き、"
        f"chrome://extensions で {action}その後、{again}collect --source claude --finish-setup"
        f" {profile} を実行してください",
        file=sys.stderr,
    )
    return False


def _claude_stop(profile_dir: Path, chrome: Path) -> bool:
    """そのプロファイルの Chrome が動いていれば終了させ、消えるまで待つ（最大 _CLAUDE_STOP_SECONDS）。

    対象は実行ファイル（chrome）とプロファイルの両方が一致するプロセスだけ。動いていなければ
    何もしない。終了しきらなければ案内して False（Chrome が動いている間に書いた設定は
    終了時に上書きされるため、書かずに止める）。
    """
    pids = claude_export.list_chrome_pids(profile_dir, chrome=chrome)
    if not pids:
        return True
    claude_export.terminate_chrome(pids, profile_dir=profile_dir, chrome=chrome)
    deadline = _monotonic() + _CLAUDE_STOP_SECONDS
    while claude_export.list_chrome_pids(profile_dir, chrome=chrome):
        if _monotonic() >= deadline:
            print(
                f"エラー: {int(_CLAUDE_STOP_SECONDS)} 秒待っても Chrome が終了しませんでした。"
                "Chrome を終了させてから、同じコマンドをもう一度実行してください",
                file=sys.stderr,
            )
            return False
        _sleep(_CLAUDE_POLL_SECONDS)
    print("Chrome を終了しました")
    return True


def _claude_finish_setup(profile: str, settings: dict) -> int:
    """--setup の後の締め。Chrome を終了させ、拡張機能が使えることを確かめて設定を書く。

    設定（Preferences）は Chrome が終了してから書く（Chrome は終了時に Preferences を
    書き戻すため）。拡張機能が同梱の場所から読み込まれていないか、無効なら書かずに止める。
    何度実行しても同じ設定になるだけで、既存のプロファイルを壊さない。取得と同じ
    プロファイルのロックを持って行う（取得中の Chrome を終了させない）。
    """
    claude_export.validate_profile_name(profile)
    profiles_dir, staging_dir = _claude_dirs(settings)
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    if not profile_dir.is_dir():
        print(
            f"エラー: プロファイル {profile} がありません（{profile_dir}）。先に "
            f"collect --source claude --setup {profile} を実行してください",
            file=sys.stderr,
        )
        return 1
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    with claude_export.profile_lock(staging_dir, profile):
        return _claude_finish_setup_locked(profile, profiles_dir, staging_dir, chrome)


def _claude_finish_setup_locked(
    profile: str, profiles_dir: Path, staging_dir: Path, chrome: Path
) -> int:
    """ロックを取った後の --finish-setup（`_claude_finish_setup` から呼ぶ）。"""
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    if not _claude_stop(profile_dir, chrome):
        return 1
    if not _claude_extension_ready(profile, profiles_dir, finishing_setup=True):
        return 1
    staging_dir.mkdir(parents=True, exist_ok=True)
    changed = claude_export.write_preferences(
        claude_export.profile_preferences_path(profiles_dir, profile),
        staging_dir=staging_dir, now=time.time(),
    )
    state_text = "設定を書きました" if changed else "設定は済んでいます（変更なし）"
    print(f"プロファイル {profile} の{state_text}（ダウンロード先 {staging_dir}）。")
    print("collect --source claude --dry-run で計画を確認できます")
    return 0


def _claude_login(profile: str, settings: dict) -> int:
    """プロファイルの Chrome で再ログインの実行ページを開く（終了は待たない）。

    実行ページで「ログインし直す」を押すと、拡張機能がセッションの Cookie を消してからログイン
    画面を開く（有効なセッションのままログイン画面を開くとアプリへ戻されるため、期限の前に
    更新するには先に消す）。ロックは取らず、staging にも何も書かない。拡張機能を読み込む前の
    --setup は従来どおりログイン画面を直接開く。
    """
    claude_export.validate_profile_name(profile)
    profiles_dir, staging_dir = _claude_dirs(settings)
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    if not profile_dir.is_dir():
        print(
            f"エラー: プロファイル {profile} がありません（{profile_dir}）。先に "
            f"collect --source claude --setup {profile} を実行してください",
            file=sys.stderr,
        )
        return 1
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    if not _claude_profile_ready(profile, profiles_dir, staging_dir):
        return 1
    run_id = claude_export.login_run_id(profile, dt.datetime.now().astimezone())
    _claude_launch(
        chrome, profile_dir, claude_export.trigger_url(claude_export.login_spec(run_id)))
    print(
        "ブラウザに実行ページが開きます。「ログインし直す」を押すと、専用プロファイルの"
        "セッション Cookie を消してからログイン画面を開きます。"
        "ログインしたら Chrome を閉じてください。次回の取得から有効です"
    )
    return 0


def _print_orgs(orgs: list[claude_export.OrgEntry]) -> None:
    """組織の一覧を表で表示する（手元で UUID を調べるための表示なので、名前もそのまま出す）。"""
    if not orgs:
        print("参加している組織がありません")
        return
    rows = [("uuid", "name", "rate_limit_tier", "plan")] + [
        (org.uuid or "-", org.name or "-", org.rate_limit_tier or "-", org.plan or "-")
        for org in orgs
    ]
    widths = [max(len(row[column]) for row in rows) for column in range(3)]
    for row in rows:
        print("  ".join(cell.ljust(widths[column]) for column, cell in enumerate(row[:3]))
              + f"  {row[3]}")
    print(
        f"取得するスペースの uuid を {WORKSPACE_CONFIG_NAME} の"
        " organizations.<組織名>.claude_export.org_id に書いてください"
    )


def _claude_list_orgs(
    profile: str, settings: dict, *, timeout_minutes: int, keep_browser: bool
) -> int:
    """プロファイルのアカウントが参加している組織の一覧を、拡張機能に取得させて表示する。"""
    claude_export.validate_profile_name(profile)
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    profiles_dir, staging_dir = _claude_dirs(settings)
    if not _claude_profile_ready(profile, profiles_dir, staging_dir):
        return 1
    run_id = claude_export.list_orgs_run_id(profile, dt.datetime.now().astimezone())
    with claude_export.profile_lock(staging_dir, profile):
        return _claude_list_orgs_locked(
            profile, run_id, chrome, profiles_dir, staging_dir,
            timeout_minutes=timeout_minutes, keep_browser=keep_browser,
        )


def _claude_list_orgs_locked(
    profile: str,
    run_id: str,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    *,
    timeout_minutes: int,
    keep_browser: bool,
) -> int:
    """ロックを取った後の組織一覧（`_claude_list_orgs` から呼ぶ）。"""
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    claude_export.run_dir(staging_dir, run_id).mkdir(parents=True)
    _claude_launch(
        chrome, profile_dir, claude_export.trigger_url(claude_export.list_orgs_spec(run_id)))
    print(f"Chrome を起動しました（run_id {run_id}）。組織の一覧を取得しています", flush=True)
    result = _claude_wait(
        lambda: _claude_try_read(
            claude_export.orgs_path(staging_dir, run_id), claude_export.read_orgs),
        timeout_minutes,
    )
    if result is None:
        print(
            f"エラー: {timeout_minutes} 分待っても組織の一覧が届きませんでした。Chrome は"
            "開いたままにしています。ブラウザの表示を確認してください",
            file=sys.stderr,
        )
        return 1
    orgs, error = result
    if error is None:
        _print_orgs(orgs)
    else:
        print(f"エラー: 組織の一覧を取得できませんでした: {error}", file=sys.stderr)
    if not keep_browser:
        _claude_close(profile_dir, chrome)
    return 0 if error is None else 1


def _claude_check_login(
    selector: str | bool,
    cfg: dict,
    settings: dict,
    *,
    timeout_minutes: int,
    keep_browser: bool,
) -> int:
    """ログインセッションの状態を、拡張機能に観測させてプロファイルごとに 1 行で表示する。

    selector がプロファイル名ならそれだけ（設定に無いプロファイルでもよい。--list-orgs と
    同じ）、True なら claude_export を設定したプロファイルを初出順に重複なく確かめる。
    プロファイルごとに順に（同時には起動しない）、取得と同じくプロファイルのロックを取って
    Chrome を起動し、session.json を待って判定する。人の操作は待たない（ログイン画面や外部
    セキュリティ検証が出ればその観測のまま判定する）。確かめた全プロファイルが有効のときだけ 0。
    """
    if isinstance(selector, str):
        claude_export.validate_profile_name(selector)
        profiles = [selector]
    else:
        targets = claude_export.gated_targets(cfg["organizations"])
        profiles = list(dict.fromkeys(target.profile for target in targets))
        if not profiles:
            _claude_print_no_targets()
            return 1
    chrome = _claude_chrome(settings)
    if chrome is None:
        return 1
    profiles_dir, staging_dir = _claude_dirs(settings)
    all_valid = True
    for profile in profiles:
        valid = _claude_check_login_profile(
            profile, chrome, profiles_dir, staging_dir,
            warning_days=settings["login_warning_days"],
            timeout_minutes=timeout_minutes, keep_browser=keep_browser,
        )
        all_valid = all_valid and valid
    return 0 if all_valid else 1


def _claude_check_login_profile(
    profile: str,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    *,
    warning_days: int,
    timeout_minutes: int,
    keep_browser: bool,
) -> bool:
    """1 つのプロファイルのログインの確認。有効なら True（それ以外の結果と失敗は False）。"""
    if not _claude_profile_ready(profile, profiles_dir, staging_dir):
        return False
    run_id = claude_export.check_login_run_id(profile, dt.datetime.now().astimezone())
    try:
        with claude_export.profile_lock(staging_dir, profile):
            return _claude_check_login_locked(
                profile, run_id, chrome, profiles_dir, staging_dir,
                warning_days=warning_days, timeout_minutes=timeout_minutes,
                keep_browser=keep_browser,
            )
    except claude_export.ProfileBusyError as exc:
        print(f"  {exc}", file=sys.stderr)
        return False


def _claude_check_login_locked(
    profile: str,
    run_id: str,
    chrome: Path,
    profiles_dir: Path,
    staging_dir: Path,
    *,
    warning_days: int,
    timeout_minutes: int,
    keep_browser: bool,
) -> bool:
    """ロックを取った後のログインの確認（`_claude_check_login_profile` から呼ぶ）。"""
    profile_dir = claude_export.profile_path(profiles_dir, profile)
    path = claude_export.session_path(staging_dir, run_id)
    claude_export.run_dir(staging_dir, run_id).mkdir(parents=True)
    _claude_launch(
        chrome, profile_dir, claude_export.trigger_url(claude_export.check_login_spec(run_id)))
    check = _claude_wait(
        lambda: _claude_try_read(path, claude_export.read_session), timeout_minutes, notice=None)
    if check is None:
        print(f"profile {profile}: {_claude_session_unread(path, timeout_minutes, profile)}",
              file=sys.stderr)
        return False
    if check.run_id != run_id:
        print(
            f"profile {profile}: {path.name} の run_id（{check.run_id}）がこの実行（{run_id}）と"
            "一致しません",
            file=sys.stderr,
        )
        valid = False
    else:
        status = claude_export.session_status(
            check, now=claude_export.utc_now(), warning_days=warning_days)
        print(_claude_session_line(profile, check, status), flush=True)
        valid = status.state == claude_export.SESSION_VALID
    if not keep_browser:
        _claude_close(profile_dir, chrome)
    return valid


def _claude_session_unread(path: Path, timeout_minutes: int, profile: str) -> str:
    """session.json を待ちきれなかったときの説明（読めないファイルがあればその理由）。

    取得と違って --import で続きを配置するものは無く、--login はセッションの Cookie を
    消してしまうので、開いたままの Chrome の表示を確かめるよう案内するだけにする。
    """
    if path.is_file():
        try:
            claude_export.read_session(path)
        except (OSError, ValueError) as exc:
            return f"{exc}（{path}）"
    return (
        f"{timeout_minutes} 分待っても確認が終わりませんでした。Chrome は開いたままにしています。"
        f"ブラウザの表示を確認してください（プロファイル {profile}）"
    )


def _claude_session_line(
    profile: str, check: claude_export.SessionCheck, status: claude_export.SessionStatus
) -> str:
    """ログインの確認の結果の 1 行（期限はローカル時刻）。"""
    parts = []
    if status.api_checked and check.api_ok:
        parts.append("API の読み取り OK")
    if status.state in (claude_export.SESSION_VALID, claude_export.SESSION_EXPIRING):
        when = claude_export.format_expiry(check.cookie_expires_at, claude_export.local_timezone())
        days = status.remaining_days
        parts.append(
            f"Cookie の期限 {when} を経過" if days < 0
            else f"Cookie の期限 {when} まで{claude_export.remaining_text(days)}"
        )
    else:
        parts.append(status.reason)
    line = f"profile {profile}: {_CLAUDE_SESSION_TEXT[status.state]}（{'・'.join(parts)}）"
    if status.state in (claude_export.SESSION_EXPIRING, claude_export.SESSION_INVALID):
        line += f"。collect --source claude --login {profile} でログインし直してください"
    elif status.state == claude_export.SESSION_UNKNOWN:
        # --login はセッションの Cookie を消すので、状態を確かめるだけなら勧めない
        line += (
            f"。collect --source claude --check-login {profile} --keep-browser で再確認し、"
            "ブラウザの表示を確認してください"
        )
    return line


def _check_text_sources(name: str) -> list[tuple[str, str]]:
    """検査対象 name の (ラベル, 本文)。複数の文字コードで読めるならすべて返す。

    標準入力はテキストラッパーを介さずバイト列で読む。ラッパー越しだと、読み取り前に
    UTF-8 へ再設定できていたかどうかで結果が変わり、安全機構の成否が環境に依存する
    （すでに読み進めたラッパーは文字コードを変更できず、ロケール既定のまま読む）。
    """
    if name == "-":
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is None:  # テキストストリームに差し替えられている場合はそのまま読む
            return [("(標準入力)", sys.stdin.read())]
        raw, label = buffer.read(), "(標準入力)"
    else:
        raw, label = Path(name).read_bytes(), name
    candidates = public_text.decode_candidates(raw)
    if len(candidates) == 1:
        return [(label, candidates[0][1])]
    # 解釈が割れたときは、どの読み方で当たったのかが分かるようラベルを分ける
    return [(f"{label}（{enc} として解釈）", text) for enc, text in candidates]


def _run_check_text(args: argparse.Namespace) -> int:
    """公開予定のテキストを検査する。業務情報を検出したら終了コード 1。"""
    cfg = load_config(args.config)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    output_dir = _resolve_dir(args.output_dir, cfg, "output")
    # baseline（すでに公開されている内容）はリポジトリのルートから読む。
    # 省略時はカレントディレクトリ（リポジトリの中で実行する運用）。取り違えると
    # 別のリポジトリの内容を公開済みとして扱うため、省略時はルートの同一性を確かめる
    if args.repo_root:
        root = Path(args.repo_root)
    else:
        root = Path.cwd()
        public_text.validate_baseline_root(root)

    sources: list[tuple[str, str]] = []
    if args.text is not None:
        sources.append(("--text", args.text))
    names = list(args.files) or ([] if args.text is not None else ["-"])
    # 検査対象のファイル自身を baseline から除く（自分自身を根拠に素通りさせない）
    exclude = tuple(Path(n) for n in names if n != "-")
    for name in names:
        sources.extend(_check_text_sources(name))

    n_hits = 0
    allowable_seen = False
    for label, text in sources:
        scope = ""
        if args.diff:
            extract = public_text.diff_added_text(text)
            text = extract.text
            # 抽出量を必ず出す。追加行 0 なら、検査すべき内容が無かったことに気づける
            scope = f"追加行 {extract.n_added_lines} / 対象パス {extract.n_paths} / "
        result = public_text.check_public_text(
            text, input_dir=input_dir, output_dir=output_dir,
            cfg=cfg, root=root, allow=tuple(args.allow_term or ()), exclude=exclude,
        )
        if not result.hits:
            print(f"  {label}: 業務情報は検出されませんでした"
                  f"（{scope}{result.n_terms} 語と照合）")
            continue
        n_hits += len(result.hits)
        print(f"\n! {label}: 業務情報が含まれています"
              f"（{len(result.hits)} 件 / {scope}{result.n_terms} 語と照合）", file=sys.stderr)
        for hit in result.hits:
            note = "" if hit.allowable else "・--allow-term では許可できません"
            allowable_seen = allowable_seen or hit.allowable
            print(f"    {hit.term}（{hit.kind}{note}） … {hit.context} …", file=sys.stderr)

    if n_hits:
        print(
            "\n公開する前に該当箇所を、出典が特定できない一般論へ書き換えてください"
            "（例: 組織名を『ある組織』、部署名を『短い英字略称の部署』とする）。",
            file=sys.stderr,
        )
        if allowable_seen:
            print("誤検出と判断した語は --allow-term <語> で許可できます。", file=sys.stderr)
        return 1
    return 0


def _check_allow_scope(allow: tuple[str, ...], n_targets: int) -> None:
    """--allow-term は「その組織の生成物を人が確認した」ことに基づくため単一組織限定。

    恒久的に許可したい語は config.yaml > discussion.allow_terms を使う。
    """
    if allow and n_targets > 1:
        raise ValueError(
            "--allow-term は単一組織に対してのみ指定できます（--org で対象を絞るか、"
            "恒久的に許可する語は config.yaml > discussion.allow_terms に書いてください）"
        )


def _run_discuss(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    input_dir = _resolve_dir(args.input_dir, cfg, "input")
    output_dir = _resolve_dir(args.output_dir, cfg, "output")
    targets = _resolve_targets(input_dir, output_dir, args.org)
    month = _resolve_month(targets, args.month)
    items = [(org, org_output) for org, _, org_output in targets]
    return _run_discussions(
        items,
        month=month, input_dir=input_dir, output_dir=output_dir, cfg=cfg,
        preview=args.preview, force=args.force, dry_run=args.dry_run,
        allow=tuple(args.allow_term or ()),
        include_previous=args.with_previous_discussion,
    )


def _run_discussions(
    items: list[tuple[str, Path]], *, month: str, input_dir: Path, output_dir: Path,
    cfg: dict, preview: bool, force: bool, dry_run: bool, allow: tuple[str, ...] = (),
    include_previous: bool = False,
) -> int:
    """組織ごとに考察を生成する。1組織の失敗で他組織を止めない。"""
    _check_allow_scope(allow, len(items))

    # 対象月のレポートが無い組織はスキップする（analyze と同じ扱い）。組織ごとに
    # spend の月がずれるため、月未指定の実行で他組織が毎回ハードエラーになるのを避ける。
    # 単一組織のときは generate のエラーで理由を示す
    skipped: list[str] = []
    if len(items) > 1:
        targets = []
        for org, org_output in items:
            if discussion.document_path(org_output, month, preview, org).exists():
                targets.append((org, org_output))
            else:
                skipped.append(org)
        items = targets

    if not dry_run:
        print(f"\n=== 考察の執筆（{len(items)} 組織） ===")
    failed: list[str] = []
    blocked: list[str] = []
    # 生成はしたが書き込まなかった組織（対象が別名に置き換わった / 直前に内容が変わった）。
    # 理由は違うが利用者の次の手は同じ（再実行）なので、まとめ行は1つにする
    rerun: list[str] = []
    for org, org_output in items:
        scope = f"{org} {month}"
        try:
            outcome = discussion.generate(
                org=org, month=month, input_dir=input_dir, output_dir=output_dir,
                org_output=org_output, cfg=cfg, preview=preview, force=force, dry_run=dry_run,
                allow=allow, include_previous=include_previous,
                notify=lambda m, scope=scope: print(f"  {scope}: {m}", file=sys.stderr),
            )
        except (DiscussionError, LeakCheckError, OSError, ValueError) as exc:
            print(f"  ! {scope}: 考察を生成できませんでした: {exc}", file=sys.stderr)
            _print_permission_hint(exc)
            failed.append(scope)
            continue
        if outcome.status == "blocked":
            blocked.append(scope)
        elif outcome.status in ("superseded", "conflict"):
            rerun.append(scope)
        _print_discussion(outcome, scope)

    if skipped:
        # --dry-run は stdout をプロンプトだけに保つ契約なので通知は stderr へ回す
        print(f"\n! {month} のレポートが無いためスキップした組織: {', '.join(skipped)}"
              f"（先に analyze を実行してください）",
              file=sys.stderr if dry_run else sys.stdout)
    if blocked:
        print(
            f"\n! 他組織情報の混入が解消しなかったため書き込みを中止した組織: {', '.join(blocked)}",
            file=sys.stderr,
        )
    if rerun:
        # 混入とは理由が違うので blocked と混ぜない（対処も「再実行」で別）。
        # 個別の理由は組織ごとの行が出しているので、ここは対処だけを揃えて示す
        print(
            f"\n! 生成中に対象のレポートが変わったため書き込みを中止した組織: "
            f"{', '.join(rerun)}（もう一度 discuss を実行してください）",
            file=sys.stderr,
        )
    if failed:
        print(f"! 考察の生成に失敗した組織: {', '.join(failed)}", file=sys.stderr)
    return 1 if (blocked or rerun or failed) else 0


def _print_discussion(outcome: discussion.DiscussionOutcome, scope: str) -> None:
    if outcome.status == "dry-run":
        print(f"===== プロンプト: {scope} =====", file=sys.stderr)
        print(outcome.prompt)
        return
    if outcome.status == "kept":
        print(f"  {scope}: 記入済みの考察があるため変更しません（上書きは --force）")
    elif outcome.status == "written":
        print(f"  {scope}: 考察を書き込みました "
              f"（{outcome.chars} 文字 / 試行 {outcome.attempts} 回）→ {outcome.path}")
    # 以下2つは「生成したが書き込まなかった」状態。「記入済みだから触らない」（kept）と
    # 取り違えると、--force を試すという誤った次の手に進む。捨てた事実・理由・再実行を出す
    elif outcome.status == "superseded":
        print(f"  {scope}: 生成した考察（{outcome.chars} 文字）を書き込みませんでした。"
              f"生成中に対象のレポートが新しい名前で作り直されたためで、"
              f"{outcome.path.name} に書いても以後は読まれません。"
              f"もう一度 discuss を実行してください", file=sys.stderr)
    elif outcome.status == "conflict":
        print(f"  {scope}: 生成した考察（{outcome.chars} 文字）を書き込みませんでした。"
              f"生成中に {outcome.path.name} が更新されており、書き込むと古い内容から"
              f"書いた考察を載せることになるためです。"
              f"もう一度 discuss を実行してください", file=sys.stderr)
    elif outcome.status == "blocked":
        print(f"  {scope}: 混入チェックで他組織の語を検出したため書き込みを中止しました "
              f"（試行 {outcome.attempts} 回）", file=sys.stderr)
        for hit in outcome.leaks:
            # 一致箇所の文脈を出す。誤検出（他組織の短い部署名が無関係な複合語に
            # 一致した等）かどうかを人が判断できるようにするため
            note = "" if hit.allowable else "・--allow-term では許可できません"
            print(f"    検出語: {hit.term}（{hit.kind}{note}） … {hit.context} …",
                  file=sys.stderr)
        if any(h.allowable for h in outcome.leaks):
            print("    誤検出と判断した語は --allow-term <語> で許可できます", file=sys.stderr)


def _print_preview(pv, paths: dict[str, Path]) -> None:
    if pv.has_multiple_workspaces:
        summaries = [result.summary for result in pv.workspaces.values()]
        n_accounts = sum(s["n_members"] for s in summaries)
        print(f"\n=== {pv.org} {pv.month} 速報プレビュー（{pv.days_observed}日間の観測） ===")
        print(f"人数: {len(pv.persons)} 名（アカウント {n_accounts}）")
        for name, result in pv.workspaces.items():
            s = result.summary
            print(f"[{pv.contexts[name].label}] メンバー {s['n_members']} 名 "
                  f"(Standard {s['n_standard']} / Premium {s['n_premium']} / "
                  f"未割当 {s.get('n_unassigned', 0)} / 不明 {s['n_unknown']}) "
                  f"観測需要 ${s['total_api_observed_usd']:,.2f} → "
                  f"月末ペース換算 ${s['total_api_projected_usd']:,.2f}")
        counts = {label: sum(s["label_counts"].get(label, 0) for s in summaries)
                  for label in PREVIEW_ORDER}
        detail = " / ".join(f"{label} {n} 名" for label, n in counts.items() if n)
        print(f"一次判断: {detail}")
        billed = sum(s["n_billed"] for s in summaries)
        if billed:
            print(f"実課金発生: {billed} アカウント")
        warnings = [*pv.warnings, *(f"[{pv.contexts[name].label}] {warning}"
                                    for name, result in pv.workspaces.items()
                                    for warning in result.warnings)]
        if warnings:
            print("\n--- 警告 ---")
            for warning in warnings:
                print(f"  ! {warning}")
        print(f"\n--- 出力 ---\n  preview:   {paths['markdown']}\n  dashboard: {paths['html']}")
        return
    pv = next(iter(pv.workspaces.values()))
    s = pv.summary
    print(f"\n=== {pv.org} {pv.month} 速報プレビュー（{pv.days_observed}日間の観測） ===")
    print(f"メンバー: {s['n_members']} 名 (Standard {s['n_standard']} / Premium {s['n_premium']}"
          f" / 未割当 {s.get('n_unassigned', 0)} / 不明 {s['n_unknown']})")
    print(f"観測需要: ${s['total_api_observed_usd']:,.2f} → 月末ペース換算 ${s['total_api_projected_usd']:,.2f}")
    counts = s["label_counts"]
    detail = " / ".join(f"{lb} {n} 名" for lb, n in sorted(counts.items(), key=lambda kv: -kv[1]))
    print(f"一次判断: {detail}")
    if s["n_billed"]:
        print(f"実課金発生: {s['n_billed']} 名")

    if pv.warnings:
        print("\n--- 警告 ---")
        for w in pv.warnings:
            print(f"  ! {w}")
    print(f"\n--- 出力 ---\n  preview:   {paths['markdown']}\n  dashboard: {paths['html']}")


def _product_policy_warnings(result: analyze.OrgAnalysisResult) -> list[str]:
    """policy で禁止指定した product と分類に無い product の観測の警告。

    宛先は分析の実行者なので、共有物であるレポートには載せず実行時の出力にだけ出す
    （レポートの内容は判定に使う値だけで決まることを保つ）。product 名の欠落
    （CAPACITY_SIGNAL_UNAVAILABLE）は特徴量が空欄になることで usage-summary.csv から
    見えるため、ここでは扱わない。

    分析済みの全 workspace から集め、複数 workspace の組織ではどのスペースの観測かを
    表示名で前置する。
    """
    multi = result.has_multiple_workspaces
    found = []
    for name, workspace in result.workspaces.items():
        usage = workspace.product_usage
        if usage is None:
            continue
        prefix = f"[{result.contexts[name].label}] " if multi else ""
        found += [
            prefix + issue.message for issue in usage.issues
            if issue.code in _PRODUCT_POLICY_WARNING_CODES
        ]
    return found


def _evaluate_v2(
    result: analyze.OrgAnalysisResult,
    org_input: Path,
    cfg: dict,
) -> tuple[decision_evidence.EvidenceRow, ...]:
    """主 workspace のシート変更を検出し、V2 の判定行を返す。

    判定は evaluate_org に一本化する（従来レイアウトでも evaluate と同じ結果）。シート
    変更 event は主 workspace の members から作る（入れ子なら主のディレクトリを使う）。
    """
    members_dir = org_input / result.primary if result.nested else org_input
    changes = seat_changes.detect_from_input(members_dir, cfg)
    return decision_evidence.evaluate_org(result, changes, cfg)


def _write_decision_evidence(
    result: analyze.OrgAnalysisResult,
    rows: tuple[decision_evidence.EvidenceRow, ...],
    org_output: Path,
    paths: dict[str, Path],
) -> None:
    """V2 判定の根拠を書き、出力一覧へ加える。

    複数 workspace の組織だけ email の次に workspace 列を足す。
    """
    path = report.DECISION_EVIDENCE.path(org_output, result.month, result.org)
    report.write_decision_evidence(
        rows, path, workspace_column=result.has_multiple_workspaces)
    paths["evidence"] = path


def _stale_evidence_notices(
    result: analyze.OrgAnalysisResult, org_output: Path
) -> list[str]:
    """V1 での実行で、前回の V2 判定の根拠が残っている場合の通知。

    残っているファイルは消さない（意図的に残された成果物をツールが動かさない既存方針）。
    ただし今回の実行では更新されないため、同じ月ディレクトリに並ぶ他の成果物と時点が
    食い違うことを伝える。

    宛先は分析の実行者なので、共有物であるレポートには載せず実行時の出力にだけ出す
    （_product_policy_warnings と同じ扱い。レポートの内容が出力先に残っているファイルの
    有無で変わらないようにするため）。
    """
    path = report.DECISION_EVIDENCE.path(org_output, result.month, result.org)
    if not path.exists():
        return []
    return [
        (f"{path.name} は今回の実行では更新されません"
         "（今回の主成果物は V1 判定で、このファイルは前回の V2 判定の根拠です。"
         "--decision-version v2 で再実行すると主成果物も V2 判定になります。"
         "V1 と V2 を並べて比べるときは、別の --output-dir へ出力してください）")
    ]


def _github_subjects(result: analyze.OrgAnalysisResult) -> frozenset[str]:
    """GitHub の参考値の対象者（その月にこの組織でシートを持つ人）の email。

    分析が採用したメンバー一覧で standard / premium と確認できた人で、複数 workspace の
    組織は分析した workspace のどれかで持てば入る（分析から飛ばした workspace は見ない）。
    未割当・シート不明（members に居ない人を含む）は入れない。定義は人 × 月の表の行と
    同じ `adoption.seat_holders` が持つ（同じ判定を2か所に書かない）。
    """
    return frozenset(adoption.seat_holders(result))


class _PrCaches:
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
class _GithubMonthLoad:
    """GitHub の1か月分の材料（github-summary と人 × 月の表が共有する）。

    cache はその月のキャッシュで、ファイルが無ければ None。members・metrics はキャッシュが
    repository の一覧を持つときだけ値を持ち、commits はさらにキャッシュがコミットを持つ
    ときだけ値を持つ。lookback は前の月のキャッシュが揃わなかった月とその理由（月の
    昇順に並べる前の、読んだ順）で、github-summary の通知の材料。previous_readable は
    直前の月（暦で1つ前）のキャッシュを、月をまたぐ重複の除外に使えたか。
    """

    cache: github_collect.PrCache | None = None
    members: github_collect.GithubMembers | None = None
    metrics: github_metrics.GithubMetrics | None = None
    commits: github_metrics.CommitMetrics | None = None
    lookback: tuple[tuple[str, str], ...] = ()
    previous_readable: bool = False


def _load_github_month(
    org_input: Path,
    month: str,
    cfg: dict,
    caches: _PrCaches,
    subjects: frozenset[str],
) -> _GithubMonthLoad:
    """GitHub の1か月分の材料を読み、PR とコミットを集計する。

    材料は collect が保存したキャッシュだけで、gh もネットワークも呼ばない（同じ
    キャッシュからは常に同じ内容になり、オフラインでも分析が完走する）。キャッシュが
    無い月と repository の一覧が無いキャッシュでは、対応表も読まずに集計の無い材料を
    返す。壊れたキャッシュは `load_pr_cache` の ValueError がそのまま伝わり、実行が
    エラーで止まる（黙って参考値を落とさない）。subjects は対象者の email
    （`_github_subjects`）。
    """
    cache = caches.get(month)
    if cache is None or cache.repositories is None:
        return _GithubMonthLoad(cache=cache)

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
    return _GithubMonthLoad(
        cache=cache, members=members, metrics=metrics, commits=commits,
        lookback=tuple(reasons),
        previous_readable=calendar_months.previous_month(month)
        in {previous.month for previous in earlier},
    )


def _write_github_summary(
    org: str,
    org_output: Path,
    month: str,
    loaded: _GithubMonthLoad,
    paths: dict[str, Path],
) -> tuple[
    github_metrics.GithubMetrics | None, github_metrics.CommitMetrics | None, list[str],
]:
    """GitHub の参考値を書き、出力一覧へ加える（report などの成果物には触れない）。

    loaded は `_load_github_month` で読んだ対象月の材料。書けない場合は何も書かず、理由と
    次の一手を通知で返す。
    """
    command = f"collect --org {org} --source github --month {month}"
    if loaded.cache is None:
        return None, None, [
            (f"github-summary は書きません（github-cache に {month} のキャッシュが"
             f"無いため。`{command}` を実行してください）")
        ]
    metrics, commits = loaded.metrics, loaded.commits
    if metrics is None:
        return None, None, [
            ("github-summary は書きません（キャッシュに repository の一覧が無いため。"
             f"`{command}` を再実行すると一覧が保存されます）")
        ]

    notices: list[str] = []
    if loaded.lookback:
        detail = "・".join(f"{m} は{reason}" for m, reason in sorted(loaded.lookback))
        notices.append(
            "前の月のキャッシュが揃っていないため、月をまたいで同じコミットを数えている"
            f"可能性があります（{detail}）。"
            f"`collect --org {org} --source github --month <月>` で取り直せます"
        )
    if commits is None:
        notices.append(
            "GH_COMMITS_MISSING: github-summary の行数の列は空欄です"
            f"（{month} のキャッシュにコミットが無いため。`{command}` を再実行すると"
            "コミットが保存されます）"
        )
    path = report.GITHUB_SUMMARY.path(org_output, month, org)
    report.write_github_summary(metrics, path, commits)
    paths["github"] = path
    return metrics, commits, [
        *metrics.warnings, *(commits.warnings if commits is not None else ()), *notices,
    ]


def _adoption_github(
    org_input: Path,
    month: str,
    cfg: dict,
    loaded: _GithubMonthLoad | None,
    subjects: frozenset[str],
) -> adoption.GithubMonth:
    """人 × 月・チーム × 月の表に写す、その月の GitHub の材料（loaded が None なら GitHub
    分析の無い組織）。

    キャッシュが無い月も対応表は読む（github_id の列は材料の状態によらず書くため）。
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


def _adoption_otel(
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


def _write_adoption_outputs(
    org: str,
    org_input: Path,
    output_dir: Path,
    result: analyze.OrgAnalysisResult,
    cfg: dict,
    caches: _PrCaches | None,
    target: _GithubMonthLoad | None,
) -> tuple[dict[str, Path], dict[str, str], list[str]]:
    """人 × 月・チーム × 月の表と、その2つの表の行から作るレポートを `reports/summary/` に
    書き、出力一覧の種別 → 書いた先・種別 → 添え書き・通知を返す。

    月は入力に spend がある月のうち対象月以前（対象月は常に含める）。対象月は分析済みの
    result と github-summary の材料 target を使い回し、過去の月はその月を対象月として
    分析し直す（判定の版に依らない値だけを使うので既定の引数で呼ぶ）。各月の対象者と
    GitHub の集計は、その月の分析結果から決める（その月の github-summary と同じ値になる）。
    月ごとの分析の回し直しと GitHub の材料の読み込みは1回だけ行い、2つの表を同じ月の集合・
    同じ人 × 月の行から作る。レポートは2つの表に書いたのと同じ行から作る（レポートのために
    読み直さない）。管轄外の検知の連続月数には、昇順で作った材料のうち暦で1つ前の月だけを
    渡す（飛ばした月・入力に無い月で連続を途切れさせる）。

    過去の月の分析が入力の欠けや不整合（FileNotFoundError・ValueError）で止まったら、その月を
    飛ばして通知を1件足し、残りの月を続ける（飛ばした月はどちらの表にも行を作らない）。過去の
    月の分析の警告は返さない。caches は GitHub 分析の無い組織では None。
    """
    months = sorted(
        {m for m in ingest.discover_org_months(org_input) if m <= result.month}
        | {result.month}
    )
    materials: list[adoption.MonthInputs] = []
    notices: list[str] = []
    otel_target = otel_collect.gated_orgs(cfg).get(org)
    otel_no_cache: list[str] = []
    otel_unreadable: list[str] = []
    for month in months:
        if month == result.month:
            month_result, loaded = result, target
        else:
            try:
                month_result = analyze.analyze_org(org_input, month, cfg, org)
            except (FileNotFoundError, ValueError) as exc:
                notices.append(
                    f"adoption-people・adoption-teams は {month} の行を書きません"
                    f"（{month} を対象月として分析できないため: {exc}）"
                )
                continue
        subjects = _github_subjects(month_result)
        if month != result.month:
            loaded = None if caches is None else _load_github_month(
                org_input, month, cfg, caches, subjects
            )
        github = _adoption_github(org_input, month, cfg, loaded, subjects)
        otel, unreadable = _adoption_otel(org_input, month_result, cfg, otel_target)
        if otel.state is adoption.OtelData.NO_CACHE and month == result.month:
            otel_no_cache.append(
                f"{month} の OpenTelemetry のキャッシュが無いため、"
                "adoption-people・adoption-teams の OpenTelemetry の値は空欄です"
                f"（`collect --org {org} --source otel --month {month}` で取得してから"
                "分析し直すと入ります）"
            )
        if otel.state is adoption.OtelData.UNREADABLE:
            otel_unreadable.append(
                f"{month} の OpenTelemetry のキャッシュを読めないため、"
                "adoption-people・adoption-teams の OpenTelemetry の値は空欄です: "
                f"{unreadable}"
            )
        previous = (
            materials[-1]
            if materials and materials[-1].month == calendar_months.previous_month(month)
            else None
        )
        materials.append(adoption.month_inputs(
            month_result, github, otel=otel,
            outside_org_min_lines=cfg["adoption"]["outside_org_min_lines"], previous=previous,
        ))

    covered = [material.month for material in materials]
    span = covered[0] if len(covered) == 1 else f"{covered[0]}〜{covered[-1]}"
    people_rows = [row for material in materials for row in material.rows]
    team_rows = adoption.group_rows(materials)

    notices.extend(otel_no_cache)
    notices.extend(otel_unreadable)
    excluded = [
        f"{row.month}: {row.otel_excluded_people} 名" for row in team_rows
        if row.scope is adoption.GroupScope.ORGANIZATION and row.otel_excluded_people
    ]
    if excluded:
        notices.append(
            "OpenTelemetry に届いている割合が低い・届いていない・確かめられない人の、"
            f"OpenTelemetry の件数の列を空欄にしました（{'・'.join(excluded)}）。"
            "誰かは adoption-people の otel_coverage の列で読めます。"
            f"理由と割合の例は `doctor --org {org} --month <月>` で確かめられます"
        )

    people_path = report.ADOPTION_PEOPLE.summary_path(output_dir, result.month, org)
    people_path.parent.mkdir(parents=True, exist_ok=True)
    report.write_adoption_people(people_rows, people_path)
    teams_path = report.ADOPTION_TEAMS.summary_path(output_dir, result.month, org)
    report.write_adoption_teams(team_rows, teams_path)
    report_path = report.ADOPTION_REPORT.summary_path(output_dir, result.month, org)
    report.write_adoption_report(people_rows, team_rows, report_path, org=org)

    people = len({row.email for row in people_rows})
    groups = len({(row.scope, row.name) for row in team_rows})
    paths = {"adoption": people_path, "adoption-teams": teams_path,
             "adoption-report": report_path}
    annotations = {
        "adoption": f"（{people} 名 × {span}・{len(people_rows)} 行）",
        "adoption-teams": f"（{groups} 集まり × {span}・{len(team_rows)} 行）",
    }
    return paths, annotations, notices


def _stale_github_notices(org_output: Path, month: str, org: str) -> list[str]:
    """GitHub の参考値を書かなかった実行で、前回の成果物が残っている場合の通知。

    扱いは `_stale_evidence_notices` と同じ（残っているファイルは消さず、今回の実行で
    更新されないことだけを伝える）。
    """
    path = report.GITHUB_SUMMARY.path(org_output, month, org)
    if not path.exists():
        return []
    return [
        (f"{path.name} は今回の実行では更新されません"
         "（GitHub の参考値を書かなかったため）")
    ]


def _print_github_metrics(
    metrics: github_metrics.GithubMetrics,
    commits: github_metrics.CommitMetrics | None = None,
) -> None:
    """GitHub の参考値の要約（シートの判定には使わない値であることを見出しで示す）。"""
    active = sum(1 for user in metrics.users if user.merged_pr_count)
    print(
        f"GitHub（参考値）: シートを持つ人の PR {metrics.mapped_prs} 件"
        f"（PR あり {active} 名 / 対象 {len(metrics.users)} 名）"
    )
    lead = metrics.lead_time
    if lead is not None:
        print(
            "  lead time（組織全体・シートを持つ人の PR）: "
            f"median {lead.median_hours:.1f}h / "
            f"P75 {lead.p75_hours:.1f}h / P90 {lead.p90_hours:.1f}h"
            f"（{lead.count} 件）"
        )

    if commits is not None:
        totals = commits.totals
        print(
            f"  コミット（シートを持つ人）: {totals.commit_count} 件・"
            f"追加 {totals.lines_added_capped} 行（大きな変更を除く）"
        )


# V2 判定の内訳の見出し（人数の集計順）。StrEnum は値が等しければ語彙をまたいで
# 等値になるため、seat action・結論・credit action を1つの表へ混ぜない（§12.1）
_V2_SEAT_LABELS = {
    SeatAction.UPGRADE_TO_PREMIUM: "昇格候補",
    SeatAction.DOWNGRADE_TO_STANDARD: "降格候補",
    SeatAction.KEEP: "現状維持",
}
# seat action が none の行は、なぜ席を動かさないのかを結論の側が持つ
_V2_STATUS_LABELS = {
    DecisionStatus.OBSERVE: "観察",
    DecisionStatus.NO_DECISION: "判定なし",
    DecisionStatus.EXCLUDED: "対象外",
}
_V2_CREDIT_LABELS = {
    CreditAction.ENABLE_WITH_CAP: "付与候補",
    CreditAction.REVIEW: "設定確認",
}

# 表示順（人数の並び）。ラベルの定義順をそのまま使う
_V2_SEAT_ORDER = (*_V2_SEAT_LABELS.values(), *_V2_STATUS_LABELS.values())
_V2_CREDIT_ORDER = tuple(_V2_CREDIT_LABELS.values())


def _counted(labels: list[str], order: tuple[str, ...]) -> str:
    """ラベルの人数を固定順で並べた1行（0 名の区分は省く）。"""
    return " / ".join(
        f"{label} {labels.count(label)} 名" for label in order if label in labels
    )


def _print_decision_evidence(rows: tuple[decision_evidence.EvidenceRow, ...]) -> None:
    """V2 判定の内訳（シート側とクレジット側）。"""
    seat_labels = [
        _V2_SEAT_LABELS.get(row.decision.seat_action)
        or _V2_STATUS_LABELS.get(row.decision.status, "判定なし")
        for row in rows
    ]
    # 行が無い（主 workspace がまだ始まっていない月など）ときも空の行を出さない
    print(f"V2判定: {_counted(seat_labels, _V2_SEAT_ORDER) or '対象なし'}")
    credit_labels = [
        label for row in rows
        if (label := _V2_CREDIT_LABELS.get(row.decision.credit_action)) is not None
    ]
    if credit_labels:
        print(f"V2追加クレジット: {_counted(credit_labels, _V2_CREDIT_ORDER)}")


def _print_workspaces(result: analyze.OrgAnalysisResult) -> list[str]:
    """複数 workspace の組織の内訳と合計を表示し、使用データの表記を返す。"""
    summary = analyze.summarize_org(result)
    total = summary["total"]
    print(f"人数: {summary['n_persons']} 名（アカウント {summary['n_accounts']}）")
    months = []
    for row in summary["workspaces"]:
        label = row["label"]
        if row["skipped"]:
            print(f"  [{label}] 未開始（対象月以前のデータなし）")
            continue
        no_usage = "・需要 0（対象月の spend 無し）" if row["assume_no_usage"] else ""
        print(f"  [{label}] メンバー {row['n_members']} 名"
              f" (Standard {row['n_standard']} / Premium {row['n_premium']}"
              f" / 未割当 {row['n_unassigned']} / 不明 {row['n_unknown']}),"
              f" API換算利用額 ${row['total_api_cost_usd']:,.2f}/月,"
              f" 実課金 ${row['total_billed_extra_usd']:,.2f}/月,"
              f" 変更推奨 {row['n_change_recommended']} 名{no_usage}")
        months.append(f"[{label}] {', '.join(row['months_used'])}")
    print(f"組織合計: シート費用 ${total['seat_cost_now_usd']:,.2f}/月,"
          f" API換算利用額 ${total['total_api_cost_usd']:,.2f}/月")
    if total.get("org_service_cost_usd"):
        print(f"組織サービス利用（非帰属）: ${total['org_service_cost_usd']:,.2f}/月")
    print(f"変更推奨: {total['n_change_recommended']} 名"
          f" (削減見込み ${total['est_monthly_saving_usd']:,.2f}/月・アカウント単位)")
    if summary["decision_version"] == "v2":
        print(f"要観察: {total['n_watching']} 名（アカウント単位）")
    else:
        print(f"要観察: {total['n_watching']} 名, 上限到達疑い: {total['n_cap_suspected']} 名"
              "（アカウント単位）")
    layer = result.persons
    if layer is not None:
        payout = sum(1 for j in layer.payout if j.status == analyze.PAYOUT_CANDIDATE)
        returning = sum(1 for j in layer.continuation if j.status == analyze.RETURN_CANDIDATE)
        print(f"複数スペース: 払い出し候補 {payout} 名 / 戻す候補 {returning} 名")
    return months


def _print_result(
    result: analyze.OrgAnalysisResult,
    paths: dict[str, Path],
    evidence: tuple[decision_evidence.EvidenceRow, ...] | None = None,
    notices: Sequence[str] = (),
    metrics: github_metrics.GithubMetrics | None = None,
    commits: github_metrics.CommitMetrics | None = None,
    annotations: Mapping[str, str] | None = None,
) -> None:
    """1組織の分析結果の要約・警告・出力一覧を表示する。

    annotations は出力一覧の種別 → パスの後ろに添える文字列（人 × 月の表の人数と月の範囲）。
    """
    annotations = annotations or {}
    print(f"\n=== {result.org} {result.month} 分析結果 ===")
    multi = result.has_multiple_workspaces
    if multi:
        months = _print_workspaces(result)
        print(f"使用データ: {' / '.join(months)}")
    else:
        s = next(iter(result.workspaces.values())).summary
        print(f"メンバー: {s['n_members']} 名 (Standard {s['n_standard']} / Premium {s['n_premium']}"
              f" / 未割当 {s.get('n_unassigned', 0)} / 不明 {s['n_unknown']})")
        print(f"現在のシート費用: ${s['seat_cost_now_usd']:,.2f}/月, API換算利用額: ${s['total_api_cost_usd']:,.2f}/月")
        if s.get("org_service_cost_usd"):
            print(f"組織サービス利用（非帰属）: ${s['org_service_cost_usd']:,.2f}/月")
        print(f"変更推奨: {s['n_change_recommended']} 名 (削減見込み ${s['est_monthly_saving_usd']:,.2f}/月)")
        if s.get("decision_version", "v1") == "v2":
            print(f"要観察: {s['n_watching']} 名")
        else:
            print(f"要観察: {s['n_watching']} 名, 上限到達疑い: {s['n_cap_suspected']} 名")
        print(f"使用データ: {', '.join(s['months_used'])}")
    if evidence is not None:
        _print_decision_evidence(evidence)
    if metrics is not None:
        _print_github_metrics(metrics, commits)

    # 警告は組織単位 → workspace ごと（複数 workspace の組織は表示名を前置）
    warnings = list(result.warnings)
    for name, workspace in result.workspaces.items():
        prefix = f"[{result.contexts[name].label}] " if multi else ""
        warnings += [prefix + w for w in workspace.warnings]
    product_warnings = _product_policy_warnings(result)
    if warnings or product_warnings or notices:
        print("\n--- 警告 ---")
        for w in [*warnings, *product_warnings, *notices]:
            print(f"  ! {w}")

    print("\n--- 出力 ---")
    for kind, path in paths.items():
        print(f"  {kind}: {path}{annotations.get(kind, '')}")


def _print_totals(results: list[analyze.OrgAnalysisResult], summary_path: Path) -> None:
    """複数組織の合計（人数は人の和。複数 workspace の組織があればアカウント数を添える）。"""
    summaries = [analyze.summarize_org(r) for r in results]
    n_persons = sum(s["n_persons"] for s in summaries)
    n_accounts = sum(s["n_accounts"] for s in summaries)
    seat_cost = sum(s["total"]["seat_cost_now_usd"] for s in summaries)
    n_change = sum(s["total"]["n_change_recommended"] for s in summaries)
    saving = sum(s["total"]["est_monthly_saving_usd"] for s in summaries)
    accounts = (f"（アカウント {n_accounts}）"
                if any(r.has_multiple_workspaces for r in results) else "")
    print(f"\n=== 全体 ({len(results)} 組織) ===")
    print(f"メンバー: {n_persons} 名{accounts}, シート費用: ${seat_cost:,.2f}/月")
    print(f"変更推奨: {n_change} 名 (削減見込み ${saving:,.2f}/月)")
    print(f"横断サマリ: {summary_path}")


if __name__ == "__main__":
    raise SystemExit(main())
