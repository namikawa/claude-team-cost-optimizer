import copy
import os
from pathlib import Path

import pytest

from seat_analyzer import config
from seat_analyzer.cli import main
from seat_analyzer.config import PACKAGE_CONFIG_PATH, load_config
from seat_analyzer.report import Artifact

REPO_ROOT = Path(__file__).parent.parent
# 設定は「パッケージ内の既定 + ワークスペースの config.yaml による差分上書き」の層構造。
# テストは既定を明示的に指す（＝既定と同内容を上書きに指定する後方互換の経路も毎回通る）。
# 省略時の挙動に任せるとカレントの config.yaml を拾い、手元の上書き設定で結果が変わる
CONFIG = str(PACKAGE_CONFIG_PATH)

# POSIX の権限モデルに依存する検証。Windows の chmod は読み取り権を落とせず（0o000 でも
# 読める）、symlink の作成には開発者モードか管理者権限が要る。対象のプロダクトコードは
# Windows でも同じ経路を通るため、検証の手段が使えないケースだけを飛ばす。
requires_posix_permissions = pytest.mark.skipif(
    os.name == "nt", reason="Windows の chmod では読み取り権を落とせない")
requires_symlink = pytest.mark.skipif(
    os.name == "nt", reason="Windows の symlink 作成には追加の権限が要る")

# Windows がファイル名に使えない文字（| : * ? " 等）を含むディレクトリを実際に作る検証。
# 「作れてしまう環境で作られたものを弾く」ことの確認なので、作れない Windows では飛ばす
# （validate_org_name はそこで作られたデータを持ち込んだときのために全 OS で効かせる）。
requires_posix_filenames = pytest.mark.skipif(
    os.name == "nt", reason="Windows では不正名のディレクトリを作れない")


@pytest.fixture(scope="session", autouse=True)
def _reuse_parsed_config():
    """設定ファイルの YAML の解析結果を、中身が同じ間は使い回す。

    多くのテストが既定の設定を読み、1 回のロードで 2 度解析する（CONFIG が既定そのものを
    指すため）。毎回解析すると、テスト全体の計算時間の約 4 割をこれが占める。

    鍵はファイルの中身なので、書き換えたファイルは読み直す。返すのは毎回独立した複製で、
    テストが設定を書き換えてもほかのテストには残らない。読めないファイルと解析の失敗は
    覚えず、そのつど本来の処理に渡す（エラーの内容を変えない）。
    """
    read = config._read_mapping
    parsed: dict[tuple[bytes, bool], dict] = {}

    def _read(path: Path, *, allow_empty: bool) -> dict:
        try:
            key = (path.read_bytes(), allow_empty)
        except OSError:
            return read(path, allow_empty=allow_empty)
        if key not in parsed:
            parsed[key] = read(path, allow_empty=allow_empty)
        return copy.deepcopy(parsed[key])

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "_read_mapping", _read)
        yield


@pytest.fixture
def cfg() -> dict:
    return load_config(CONFIG)


SPEND_HEADER = (
    "Email,Account UUID,Product,Model,Model Family,Request Count,"
    "Prompt Tokens,Completion Tokens,Total Gross Spend USD,Total Net Spend USD"
)


def spend_row(email: str, cost: float, model: str = "claude-sonnet-4-6",
              product: str = "Claude Code", net: float | None = None) -> str:
    """tokens×単価 = cost になる行を生成（入力:出力=10:1）。net で spend 列を上書き可。"""
    prices = {"opus": (5.0, 25.0), "sonnet": (3.0, 15.0), "haiku": (1.0, 5.0)}
    inp, outp = next(v for k, v in prices.items() if k in model)
    completion = cost / ((10 * inp + outp) / 1e6)
    p_tok, c_tok = int(completion * 10), int(completion)
    net_val = cost if net is None else net
    return (
        f"{email},uuid-x,{product},{model},{model.rsplit('-', 2)[0]},"
        f"10,{p_tok},{c_tok},{net_val:.4f},{net_val:.4f}"
    )


@pytest.fixture
def make_input(tmp_path: Path):
    """input ディレクトリを組み立てるヘルパ。

    org を指定すると input/<org>/spend 配下に生成する。複数回呼べば同じ input/ に
    マルチ組織構成を組み立てられる。戻り値は常に input/ のルート。

    org を省略すると input/ 直下に生成する。これは analyze・ingest へ「組織の入力
    ディレクトリ」を直接渡すモジュール単体テスト用の形で、CLI の --input-dir は
    組織ディレクトリのある形しか受け付けない。

    workspace を指定すると input/<org>/<workspace>/spend 配下に生成する（複数の Team
    スペースを運用する組織の入れ子レイアウト）。
    """

    def _make(spend_by_month: dict[str, list[str]], members: list[str] | None = None,
              members_month: str = "2026-06", org: str | None = None,
              workspace: str | None = None) -> Path:
        input_dir = tmp_path / "input"
        base = input_dir / org if org else input_dir
        base = base / workspace if workspace else base
        for month, rows in spend_by_month.items():
            p = base / "spend" / f"spend_{month}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(SPEND_HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
        if members is not None:
            p = base / "members" / f"members_{members_month}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("Email,Seat Type\n" + "\n".join(members) + "\n", encoding="utf-8")
        return input_dir

    return _make


@pytest.fixture
def two_orgs(make_input):
    """org-a（対象）と org-b（他組織）の2組織構成。"""
    input_dir = make_input(
        {"2026-05": [spend_row("alice.morgan@x.jp", 10.0)],
         "2026-06": [spend_row("alice.morgan@x.jp", 12.0)]},
        members=["alice.morgan@x.jp,Premium"], org="org-a",
    )
    make_input(
        {"2026-06": [spend_row("bernard.holloway@y.jp", 300.0, net=250.0)]},
        members=["bernard.holloway@y.jp,Standard"], org="org-b",
    )
    return input_dir


def run_analyze(input_dir: Path, tmp_path: Path, *extra: str) -> Path:
    """CLI の analyze を 2026-06 で実行し、出力ルート（reports/）を返す。"""
    output_dir = tmp_path / "reports"
    rc = main(["analyze", "--config", CONFIG, "--input-dir", str(input_dir),
               "--output-dir", str(output_dir), "--month", "2026-06", *extra])
    assert rc == 0
    return output_dir


def out_file(output_dir: Path, artifact: Artifact,
             org: str = "org-a", month: str = "2026-06") -> Path:
    """生成物のパス（出力ルート → <組織>/<月>/<種別>-<YYYYMM>-<組織>.<拡張子>）。

    名前の規則そのものは tests/test_output_filenames.py と golden が固定する。
    ここを通すのは「規則が変わってもテストの意図が読める」ようにするため。
    """
    return artifact.path(output_dir / org, month, org)


def hit_terms(hits) -> tuple[str, ...]:
    """混入チェックの検出結果から語だけを取り出す（検出の有無と順序を突き合わせる用）。"""
    return tuple(h.term for h in hits)


@pytest.fixture
def make_snapshots(tmp_path: Path):
    """同一月の複数スナップショット（月初開始 range 命名）を組み立てるヘルパ。

    snapshots は {終了日 "YYYY-MM-DD": [行, ...]} で、月初〜終了日の累積エクスポートを
    claude.ai のダウンロード名（spend-report-...-月初-to-終了日.csv）で置く。
    extra_files は {ファイル名: [行, ...]} で、月初開始でない range 等の追加ファイルを置く。
    """

    def _make(month: str, snapshots: dict[str, list[str]],
              members: list[str] | None = None, members_month: str | None = None,
              org: str | None = None, extra_files: dict[str, list[str]] | None = None,
              workspace: str | None = None) -> Path:
        input_dir = tmp_path / "input"
        base = input_dir / org if org else input_dir
        base = base / workspace if workspace else base
        spend_dir = base / "spend"
        spend_dir.mkdir(parents=True, exist_ok=True)
        for end, rows in snapshots.items():
            name = f"spend-report-uuid-{month}-01-to-{end}.csv"
            (spend_dir / name).write_text(
                SPEND_HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
        for name, rows in (extra_files or {}).items():
            (spend_dir / name).write_text(
                SPEND_HEADER + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
        if members is not None:
            p = base / "members" / f"members_{members_month or month}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("Email,Seat Type\n" + "\n".join(members) + "\n", encoding="utf-8")
        return input_dir

    return _make


@pytest.fixture
def write_member_snapshots():
    """members の単日スナップショット（日付命名）を既存 input_dir に追加するヘルパ。

    snapshots は {日付 "YYYY-MM-DD": ["email,seat", ...]} で、日付付きのファイル名
    （members-snap-YYYY-MM-DD.csv）で置く。kind=date として月中のメンバー変動差分に使う。
    """

    def _make(input_dir: Path, snapshots: dict[str, list[str]], org: str | None = None) -> None:
        base = input_dir / org if org else input_dir
        d = base / "members"
        d.mkdir(parents=True, exist_ok=True)
        for date, rows in snapshots.items():
            (d / f"members-snap-{date}.csv").write_text(
                "Email,Seat Type\n" + "\n".join(rows) + "\n", encoding="utf-8")

    return _make


@pytest.fixture
def write_code_snapshots():
    """code-analytics の単日スナップショット（日付命名）を既存 input_dir に追加するヘルパ。

    snapshots は {日付 "YYYY-MM-DD": [(email, loc[, prs]), ...]} で、日付付きの
    ファイル名（cc-snap-YYYY-MM-DD.csv）で置く。with_prs=False で PR 列を省く。
    """

    def _make(input_dir: Path, snapshots: dict[str, list[tuple]],
              org: str | None = None, with_prs: bool = True) -> None:
        base = input_dir / org if org else input_dir
        d = base / "code-analytics"
        d.mkdir(parents=True, exist_ok=True)
        header = "Email,Lines with CC" + (",PRs with CC" if with_prs else "")
        for date, rows in snapshots.items():
            lines = []
            for row in rows:
                lines.append(",".join(str(x) for x in row))
            (d / f"cc-snap-{date}.csv").write_text(
                header + "\n" + "\n".join(lines) + "\n", encoding="utf-8")

    return _make
