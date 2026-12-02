"""請求書の領収書（PDF）取得の計画・検証・配置（設計書 §14.6）。

CSV と同じ設定から対象を選び、期間を決めてプロファイルごとの実行を組み立てる。
拡張機能の manifest と途中経過は計画と照合し、検証に通った PDF を指定先へ配置する。
ブラウザの操作は同梱の拡張機能が行う。
"""

import calendar
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import stat
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal, TypeVar

from . import claude_export

# ASCII 数字のみ・全体一致で検証する（\d は全角数字にも一致し、$ は末尾改行を許す）。
MONTH_RE = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_FILENAME_RE = re.compile(r"[A-Za-z0-9._-]+\.pdf")
RECEIPTS_DIR = "receipts"
ACTION = "receipts"
_PDF_HEADER = b"%PDF-"
_PDF_END = b"%%EOF"
_PDF_WHITESPACE = b"\x00\t\n\x0c\r "
_TAIL_BLOCK_SIZE = 1024

NO_RESULT = "manifest に結果がありません"
COUNT_MISMATCH = "期間に入る請求書の数と結果の数が合いません"
OUTSIDE_PERIOD = "日付が期間の外です"
INVALID_FILENAME = "ファイル名が想定の形ではありません"
DUPLICATE_FILENAME = "同じ名前の領収書が複数あります"
MISSING_FILE = "staging にファイルがありません"
SIZE_MISMATCH = "ファイルの大きさが記録と違います"
INVALID_PDF = "PDF ではありません"
MISSING_PDF_END = "PDF の終わり（%%EOF）がありません"
UNKNOWN_EXTENSION_REASON = "拡張機能が一覧に無い理由を記録しました"

# 拡張機能が記録する固定の理由と、利用者への表示に使う文
EXTENSION_REASONS: dict[str, str] = {
    "organization switch not confirmed": "組織の切替を確認できませんでした",
    "sign-in or security verification not completed within 10 minutes": (
        "ログインかセキュリティ検証が 10 分以内に終わりませんでした"
    ),
    "other organization seen": "請求のページで別の組織の通信がありました",
    "unexpected page": "想定と違うページが開いていました",
    "page not readable": "ページを読めませんでした",
    "invoice table not found": "請求書の表が見つかりませんでした",
    "multiple invoice tables": "請求書の表が複数ありました",
    "invoice table did not settle": "請求書の表の読み込みが終わりませんでした",
    "invoice section not found": "請求書の表の区画を決められませんでした",
    "unexpected button in invoice section": "請求書の表の区画に想定外のボタンがありました",
    "row date not readable": "日付を読めない行がありました",
    "load more button not clickable": "続きを読み込むボタンを押せる状態ではありませんでした",
    "load more did not add rows": "続きを読み込んでも行が増えませんでした",
    "load more limit reached": "続きの読み込みが上限の回数に達しました",
    "invoice link not found": "行に領収書のページへのリンクがありませんでした",
    "multiple invoice links": "行に領収書のページへのリンクが複数ありました",
    "invoice page not opened": "領収書のページを開けませんでした",
    "invoice page has a form": "領収書のページにフォームか入力欄がありました",
    "receipt button not found": "領収書のボタンが見つかりませんでした",
    "receipt button not clickable": "領収書のボタンを押せる状態ではありませんでした",
    "click outcome unknown": "ボタンを押したかどうかを確かめられませんでした",
    "download did not start": "ダウンロードが始まりませんでした",
    "download did not finish": "ダウンロードが終わりませんでした",
    "download interrupted": "ダウンロードが中断されました",
    "download not confirmed": "ダウンロードの状態を確かめられませんでした",
    "download saved to an unexpected place": "ダウンロードの保存先が想定と違いました",
    "unexpected file name": "ファイル名が想定の形ではありませんでした",
    "download size unknown": "ダウンロードの大きさを確かめられませんでした",
    "duplicate file name": "同じ名前のファイルが複数届きました",
    "not processed": "打ち切りのため処理していません",
    "internal error": "拡張機能の中で想定外の失敗がありました",
}

# 遅れて届くファイルの取り違えを防ぐため、残りの取得を止める理由
ABORT_REASONS: frozenset[str] = frozenset({
    "click outcome unknown",
    "download did not start",
    "download did not finish",
    "download interrupted",
    "download not confirmed",
    "download saved to an unexpected place",
})


def _parse_date(value: str, label: str) -> dt.date:
    if not _DATE_RE.fullmatch(value):
        raise ValueError(f"{label} は YYYY-MM-DD 形式で指定してください")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} は実在する日付ではありません") from None


def resolve_period(month: str | None, date: str | None, today: dt.date) -> tuple[dt.date, dt.date]:
    """指定月の初日と末日、または指定日を両端として返す。先の月や日は ValueError。"""
    if (month is None) == (date is None):
        raise ValueError("--source receipt では --month か --date のどちらか一方を指定してください")
    if month is not None:
        if not MONTH_RE.fullmatch(month):
            raise ValueError(f"--month {month!r} は YYYY-MM 形式で指定してください")
        try:
            start = dt.date.fromisoformat(f"{month}-01")
        except ValueError:
            raise ValueError(f"--month {month!r} は実在する月ではありません") from None
        if start > today.replace(day=1):
            raise ValueError(f"--month {month}: 先の月は指定できません（今日は {today}）")
        return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])
    day = _parse_date(date, f"--date {date!r}")
    if day > today:
        raise ValueError(f"--date {date}: 先の日は指定できません（今日は {today}）")
    return day, day


def space_name(target: claude_export.ExportTarget) -> str:
    """保存名に入れる名前。workspace があれば組織名にハイフンでつなぐ。"""
    return target.org if target.workspace is None else f"{target.org}-{target.workspace}"


def check_space_names(targets: Sequence[claude_export.ExportTarget]) -> None:
    """配置先の名前を検査し、違うスペースが同じ保存名を使いうるときは ValueError。"""
    seen: dict[str, str] = {}
    for target in targets:
        claude_export.validate_target_names(target)
        name = space_name(target)
        key = unicodedata.normalize("NFC", name).casefold()
        previous = seen.setdefault(key, target.dir)
        if previous != target.dir:
            raise ValueError(f"{previous} と {target.dir} のスペース名が重なります（{name}）")


@dataclass(frozen=True)
class ReceiptRun:
    """1 つのプロファイルで行う取得の計画。start・end は取得期間の両端を含む。"""

    profile: str
    start: dt.date
    end: dt.date
    targets: tuple[claude_export.ExportTarget, ...]


def plan_runs(
    targets: Sequence[claude_export.ExportTarget],
    *,
    start: dt.date,
    end: dt.date,
    orgs: Sequence[str] | None = None,
    profile: str | None = None,
) -> list[ReceiptRun]:
    """全対象の名前を検査してから絞り、プロファイルの初出順に実行を組む。

    対象は設定の記述順を保つ。指定した組織に claude_export が無ければ ValueError。
    """
    claude_export.check_target_names(targets)
    check_space_names(targets)
    grouped = claude_export.group_targets(targets, orgs=orgs, profile=profile)
    return [ReceiptRun(name, start, end, members) for name, members in grouped.items()]


def new_run_id(profile: str, now: dt.datetime) -> str:
    """staging の実行ディレクトリ名にもなる識別子。now はローカル時刻。"""
    return f"{profile}-receipts-{now:%Y%m%d-%H%M%S}"


def run_spec(run: ReceiptRun, run_id: str) -> dict:
    """拡張機能へ渡す実行内容。期間の両端と、組織ごとの切替先 UUID と相対名を持つ。"""
    return {
        "run_id": run_id,
        "action": ACTION,
        "from": run.start.isoformat(),
        "to": run.end.isoformat(),
        "orgs": [{"uuid": target.org_id, "dir": target.dir} for target in run.targets],
    }


def run_record(run: ReceiptRun, run_id: str, created_at: dt.datetime) -> dict:
    """run.json の内容。実行のプロファイル・時刻と、拡張機能へ渡した実行内容を控える。"""
    return {
        "run_id": run_id,
        "profile": run.profile,
        "created_at": created_at.isoformat(timespec="seconds"),
        "spec": run_spec(run, run_id),
    }


@dataclass(frozen=True)
class ReceiptRecord:
    """拡張機能が記録した領収書 1 件。成功時は filename と size、失敗時は reason を使う。"""

    date: dt.date
    ok: bool
    filename: str = ""
    size: int = 0
    reason: str = ""


@dataclass(frozen=True)
class SpaceRecord:
    """スペースの結果。ok は組織の確認と表の読み取りの成否を表す。

    成功時は読み取った行数 rows、期間内の行数 matched、その各行の receipts を持つ。
    失敗時は拡張機能の reason を持つ。
    """

    dir: str
    ok: bool
    rows: int = 0
    matched: int = 0
    receipts: tuple[ReceiptRecord, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class Manifest:
    """読んだ結果の全体。running は途中経過を示し、orgs は記録された順を保つ。"""

    run_id: str
    action: str
    start: dt.date
    end: dt.date
    running: bool
    orgs: tuple[SpaceRecord, ...]


def _nonnegative_int(value: object) -> bool:
    return type(value) is int and value >= 0


_T = TypeVar("_T")


def _require_shape(value: object, kind: type[_T], where: str, description: str) -> _T:
    # 引数の型ではなく、JSON の取り決めに沿う値かを検査する。
    if isinstance(value, kind):
        return value
    raise ValueError(f"{where} が{description}ではありません")


def _manifest_date(value: object, where: str) -> dt.date:
    return _parse_date(_require_shape(value, str, where, "文字列"), where)


def _receipt_record(item: object, where: str) -> ReceiptRecord:
    data = _require_shape(item, dict, where, "オブジェクト")
    date = _manifest_date(data.get("date"), f"{where}.date")
    ok = _require_shape(data.get("ok"), bool, f"{where}.ok", "真偽値")
    if ok:
        filename = _require_shape(data.get("filename"), str, f"{where}.filename", "文字列")
        size = data.get("size")
        if not _nonnegative_int(size):
            raise ValueError(f"{where}.size が 0 以上の整数ではありません")
        return ReceiptRecord(date, ok, filename=filename, size=size)
    reason = _require_shape(data.get("reason"), str, f"{where}.reason", "文字列")
    return ReceiptRecord(date, ok, reason=reason)


def _space_record(item: object, where: str) -> SpaceRecord:
    data = _require_shape(item, dict, where, "オブジェクト")
    directory = _require_shape(data.get("dir"), str, f"{where}.dir", "文字列")
    ok = _require_shape(data.get("ok"), bool, f"{where}.ok", "真偽値")
    if not ok:
        reason = _require_shape(data.get("reason"), str, f"{where}.reason", "文字列")
        if "receipts" in data:
            raise ValueError(f"{where}.receipts が失敗したスペースにあります")
        return SpaceRecord(directory, ok, reason=reason)
    rows, matched = data.get("rows"), data.get("matched")
    if not _nonnegative_int(rows):
        raise ValueError(f"{where}.rows が 0 以上の整数ではありません")
    if not _nonnegative_int(matched):
        raise ValueError(f"{where}.matched が 0 以上の整数ではありません")
    receipts = _require_shape(data.get("receipts"), list, f"{where}.receipts", "リスト")
    return SpaceRecord(
        directory, ok, rows=rows, matched=matched,
        receipts=tuple(
            _receipt_record(receipt, f"{where}.receipts[{index}]")
            for index, receipt in enumerate(receipts)
        ),
    )


def _reject_json_constant(_value: str) -> None:
    raise ValueError("JSON の数値ではありません")


def read_manifest(path: Path) -> Manifest:
    """UTF-8 の manifest.json または progress.json を読み、形の誤りを ValueError にする。

    エラーにはファイル名と該当箇所だけを記し、読んだ値は出さない。ファイル名の規則と
    件数の照合は、個別の失敗として扱えるよう配置時に検査する。
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        raise ValueError(f"{path.name} を UTF-8 の JSON として読めません") from None
    data = _require_shape(data, dict, path.name, "オブジェクト")
    where = f"{path.name} の"
    run_id, action = data.get("run_id"), data.get("action")
    if not claude_export.is_run_id(run_id):
        raise ValueError(f"{where} run_id が不正です")
    if action != ACTION:
        raise ValueError(f"{where} action が不正です")
    start = _manifest_date(data.get("from"), f"{where} from")
    end = _manifest_date(data.get("to"), f"{where} to")
    running = "status" in data
    if running and data["status"] != "running":
        raise ValueError(f"{where} status が不正です")
    orgs = _require_shape(data.get("orgs"), list, f"{where} orgs", "リスト")
    records = []
    seen: set[str] = set()
    for index, item in enumerate(orgs):
        location = f"{where} orgs[{index}]"
        record = _space_record(item, location)
        if record.dir in seen:
            raise ValueError(f"{location}.dir が重複しています")
        seen.add(record.dir)
        records.append(record)
    return Manifest(run_id, action, start, end, running, tuple(records))


def _matched_spaces(
    document: Manifest, run: ReceiptRun, run_id: str
) -> list[tuple[claude_export.ExportTarget, SpaceRecord | None]]:
    if (document.run_id, document.action, document.start, document.end) != (
        run_id, ACTION, run.start, run.end
    ):
        raise ValueError("manifest の run_id・action・from・to が実行の計画と合いません")
    by_dir = {record.dir: record for record in document.orgs}
    return [(target, by_dir.get(target.dir)) for target in run.targets]


def progress_results(
    document: Manifest, run: ReceiptRun, run_id: str
) -> list[tuple[claude_export.ExportTarget, SpaceRecord]]:
    """計画と照合し、記録がある対象だけを計画の順に返す。ファイルには触れない。"""
    return [
        (target, record)
        for target, record in _matched_spaces(document, run, run_id)
        if record is not None
    ]


@dataclass(frozen=True)
class Failure:
    """失敗の文と出どころ。拡張機能から読んだ文は表示前に呼び出し側で確かめる。"""

    reason: str
    origin: Literal["extension", "local"]


@dataclass(frozen=True)
class ReceiptResult:
    """領収書 1 件の配置結果。配置・取得済みでは保存名、失敗では理由を持つ。"""

    date: dt.date
    status: Literal["placed", "already_present", "failed"]
    name: str | None = None
    failure: Failure | None = None


@dataclass(frozen=True)
class SpaceResult:
    """計画の対象 1 つの結果。failure が無ければ組織の確認と表の読み取りは成功。

    失敗した領収書も receipts に含め、表の並びを保つ。
    """

    target: claude_export.ExportTarget
    failure: Failure | None = None
    receipts: tuple[ReceiptResult, ...] = ()


def extension_reason_text(reason: str) -> str:
    """拡張機能の理由を表示用の文に置き換える。一覧に無い理由も固定の文にする。"""
    return EXTENSION_REASONS.get(reason, UNKNOWN_EXTENSION_REASON)


def reason_text(failure: Failure) -> str:
    """手元の失敗の文、または拡張機能の理由に対応する表示用の文を返す。"""
    if failure.origin == "extension":
        return extension_reason_text(failure.reason)
    return failure.reason


def aborted(results: Sequence[SpaceResult]) -> bool:
    """スペースまたは領収書に、拡張機能が取得を打ち切った理由があるか。"""
    return any(
        failure is not None and failure.origin == "extension" and failure.reason in ABORT_REASONS
        for space in results
        for failure in (space.failure, *(receipt.failure for receipt in space.receipts))
    )


def _has_pdf_end(stream: BinaryIO, size: int) -> bool:
    # 空白だけのブロックを末尾から飛ばし、最後の非空白バイトの直前まで印を読む。
    end = size
    while end > 0:
        start = max(0, end - _TAIL_BLOCK_SIZE)
        stream.seek(start)
        tail = stream.read(end - start).rstrip(_PDF_WHITESPACE)
        if tail:
            marker_start = start + len(tail) - len(_PDF_END)
            if marker_start < 0:
                return False
            stream.seek(marker_start)
            return stream.read(len(_PDF_END)) == _PDF_END
        end = start
    return False


def _pdf_problem(source: Path, size: int) -> str | None:
    try:
        info = source.stat()
    except (FileNotFoundError, NotADirectoryError):
        return MISSING_FILE
    if not stat.S_ISREG(info.st_mode):
        return MISSING_FILE
    if info.st_size != size:
        return SIZE_MISMATCH
    with source.open("rb") as stream:
        if stream.read(len(_PDF_HEADER)) != _PDF_HEADER:
            return INVALID_PDF
        if not _has_pdf_end(stream, size):
            return MISSING_PDF_END
    return None


def _copy_receipt(source: Path, dest: Path, run_id: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(f".{dest.name}.{run_id}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, dest)
    except OSError:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def _place_receipt(
    receipt: ReceiptRecord,
    run: ReceiptRun,
    run_id: str,
    target: claude_export.ExportTarget,
    duplicates: set[str],
    staging_dir: Path,
    output_dir: Path,
) -> ReceiptResult:
    date, filename = receipt.date, receipt.filename

    def failed(reason: str) -> ReceiptResult:
        return ReceiptResult(date, "failed", failure=Failure(reason, "local"))

    if not receipt.ok:
        return ReceiptResult(date, "failed", failure=Failure(receipt.reason, "extension"))
    if not run.start <= date <= run.end:
        return failed(OUTSIDE_PERIOD)
    if not _FILENAME_RE.fullmatch(filename):
        return failed(INVALID_FILENAME)
    if filename.casefold() in duplicates:
        return failed(DUPLICATE_FILENAME)
    source = claude_export.target_dir(staging_dir / run_id, target) / RECEIPTS_DIR / filename
    try:
        problem = _pdf_problem(source, receipt.size)
        if problem is not None:
            return failed(problem)
        name = f"{date.isoformat()}_{space_name(target)}_{filename}"
        dest = output_dir / name
        if os.path.lexists(dest):
            return ReceiptResult(date, "already_present", name=name)
        _copy_receipt(source, dest, run_id)
    except OSError as exc:
        return failed(str(exc))
    return ReceiptResult(date, "placed", name=name)


def place_receipts(
    run: ReceiptRun, run_id: str, manifest: Manifest, staging_dir: Path, output_dir: Path
) -> list[SpaceResult]:
    """最後の結果を計画と照合し、検証に通った PDF だけを置く。

    途中経過と異なる実行の結果は ValueError。ファイルに関する失敗は 1 件ずつ記録し、
    次の領収書へ進む。staging のパスは計画から組み、保存先は配置するときだけ作る。
    """
    if manifest.running:
        raise ValueError("途中経過からは領収書を配置できません")
    results = []
    for target, record in _matched_spaces(manifest, run, run_id):
        if record is None:
            results.append(SpaceResult(target, Failure(NO_RESULT, "local")))
        elif not record.ok:
            results.append(SpaceResult(target, Failure(record.reason, "extension")))
        elif len(record.receipts) != record.matched:
            results.append(SpaceResult(target, Failure(COUNT_MISMATCH, "local")))
        else:
            counts = Counter(
                receipt.filename.casefold() for receipt in record.receipts if receipt.ok
            )
            duplicates = {name for name, count in counts.items() if count > 1}
            receipts = tuple(
                _place_receipt(receipt, run, run_id, target, duplicates, staging_dir, output_dir)
                for receipt in record.receipts
            )
            results.append(SpaceResult(target, receipts=receipts))
    return results


def succeeded(results: Sequence[SpaceResult]) -> bool:
    """全スペースと全領収書が成功したか。取得済みと期間内 0 件は成功として扱う。"""
    return all(
        space.failure is None and all(receipt.status != "failed" for receipt in space.receipts)
        for space in results
    )
