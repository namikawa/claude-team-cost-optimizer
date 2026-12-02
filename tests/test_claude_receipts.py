"""領収書の期間・計画・結果の照合と、合成 PDF の検証・配置のテスト。"""

import datetime as dt
import json
from pathlib import Path

import pytest

from seat_analyzer import claude_receipts as receipts
from seat_analyzer.claude_export import ExportTarget, is_run_id

TODAY = dt.date(2026, 12, 2)
START = dt.date(2026, 11, 1)
END = dt.date(2026, 11, 30)
BILL_DATE = dt.date(2026, 11, 18)
RUN_ID = "corp-receipts-20261202-101500"
PDF = b"%PDF-1.7\nsynthetic\n%%EOF\n"
PDF_SIZE = len(PDF)
FILENAME = "Receipt-0000-0000-0000.pdf"
SECOND_FILENAME = "Receipt-0000-0000-0001.pdf"
SYNTHETIC_REASON = "receipt button not found"


def test_run_record_keeps_the_plan_and_local_timestamp():
    """控えに計画を記録し、作成時刻をタイムゾーン付きの秒単位で保存する。"""
    run = _run()
    now = dt.datetime.fromisoformat("2026-12-02T10:15:00.123456+09:00")
    record = receipts.run_record(run, RUN_ID, now)
    assert list(record) == ["run_id", "profile", "created_at", "spec"]
    assert record == {
        "run_id": RUN_ID,
        "profile": "corp",
        "created_at": "2026-12-02T10:15:00+09:00",
        "spec": receipts.run_spec(run, RUN_ID),
    }


@pytest.mark.parametrize(("reason", "expected"), [
    (SYNTHETIC_REASON, "領収書のボタンが見つかりませんでした"),
    ("MARKERTOKEN", "拡張機能が一覧に無い理由を記録しました"),
])
def test_extension_reason_text_maps_to_fixed_messages(reason, expected):
    """既知の理由も未知の理由も表示用の固定文を返す。"""
    assert receipts.extension_reason_text(reason) == expected


def test_reason_text_distinguishes_local_and_extension_failures():
    """手元の文を保ち、拡張機能の理由を表示用の文に変える。"""
    local = receipts.Failure(receipts.INVALID_PDF, "local")
    extension = receipts.Failure(SYNTHETIC_REASON, "extension")
    assert receipts.reason_text(local) == "PDF ではありません"
    assert receipts.reason_text(extension) == "領収書のボタンが見つかりませんでした"


@pytest.mark.parametrize(("failure", "space_failure", "expected"), [
    (receipts.Failure("download did not start", "extension"), False, True),
    (receipts.Failure("download did not start", "extension"), True, True),
    (receipts.Failure("not processed", "extension"), False, False),
    (receipts.Failure("download did not start", "local"), False, False),
    (receipts.Failure("download did not start", "local"), True, False),
])
def test_aborted_detects_only_extension_abort_reasons(failure, space_failure, expected):
    """打ち切りはスペースか領収書の拡張機能の理由だけで判定する。"""
    if space_failure:
        results = [receipts.SpaceResult(_target(), failure)]
    else:
        items = (receipts.ReceiptResult(BILL_DATE, "failed", failure=failure),)
        results = [receipts.SpaceResult(_target(), receipts=items)]
    assert receipts.aborted(results) is expected
    assert not receipts.aborted([receipts.SpaceResult(_target())])


@pytest.mark.parametrize(("month", "date", "start", "end"), [
    pytest.param("2026-12", None, "2026-12-01", "2026-12-31", id="current-month"),
    ("2026-11", None, "2026-11-01", "2026-11-30"),
    ("2024-02", None, "2024-02-01", "2024-02-29"),
    (None, "2026-12-02", "2026-12-02", "2026-12-02"),
])
def test_resolve_period_returns_inclusive_dates(month, date, start, end):
    """月の両端または指定日を返す。当月と今日も指定できる。"""
    assert receipts.resolve_period(month, date, TODAY) == (
        dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    )


@pytest.mark.parametrize(("month", "date", "message"), [
    pytest.param("2027-01", None, r"--month 2027-01.*先の月", id="future-month"),
    ("2026-13", None, r"--month.*2026-13.*YYYY-MM"),
    ("2026-1", None, r"--month.*2026-1.*YYYY-MM"),
    ("2026/11", None, r"--month.*2026/11.*YYYY-MM"),
    ("0000-01", None, r"--month.*0000-01.*実在"),
    (None, "2026-12-03", r"--date 2026-12-03.*先の日"),
    (None, "2026-02-30", r"--date.*2026-02-30.*実在"),
    (None, "20261202", r"--date.*20261202.*YYYY-MM-DD"),
    (None, "2026-12", r"--date.*2026-12.*YYYY-MM-DD"),
    ("2026-11", "2026-11-18", "どちらか一方"),
    (None, None, "どちらか一方"),
])
def test_resolve_period_rejects_invalid_options(month, date, message):
    """期間の誤りは該当するオプションと理由を示す。"""
    with pytest.raises(ValueError, match=message):
        receipts.resolve_period(month, date, TODAY)


def _target(org="example", workspace=None, profile="corp", number=1):
    return ExportTarget(
        org, workspace, profile, f"00000000-0000-4000-8000-{number:012d}", ("spend",)
    )


def _targets():
    return (
        _target(),
        _target("org-a", profile="group", number=4),
        _target("example2", "main", number=2),
        _target("example2", "second", number=3),
    )


def test_space_names_for_configured_targets():
    """単一スペースと入れ子の名前を組み立て、重ならない名前を許す。"""
    targets = _targets()
    receipts.check_space_names(targets)
    assert [receipts.space_name(target) for target in targets] == [
        "example", "org-a", "example2-main", "example2-second",
    ]


@pytest.mark.parametrize(("first", "second", "name"), [
    pytest.param(_target("a-b"), _target("a", "b"), "a-b", id="identical"),
    pytest.param(_target("x", "Main"), _target("X-main"), "X-main", id="casefold"),
    pytest.param(_target("x-ガ"), _target("x", "ガ"), "x-ガ", id="nfc"),
])
def test_check_space_names_rejects_collisions(first, second, name):
    """完全一致、大小文字、文字の合成の重なりを両方の dir とともに示す。"""
    with pytest.raises(ValueError, match="スペース名が重なります") as exc:
        receipts.check_space_names((first, second))
    assert f"{first.dir} と {second.dir}" in str(exc.value)
    assert f"（{name}）" in str(exc.value)


@pytest.mark.parametrize("org", ["summary", ".."])
def test_check_space_names_validates_org_names(org):
    """CSV の配置で使えない組織名を領収書の計画でも拒む。"""
    with pytest.raises(ValueError, match="組織名"):
        receipts.check_space_names([_target(org)])


def test_plan_runs_groups_in_config_order():
    """プロファイルの初出順と、配下の対象の記述順を保つ。"""
    one, two, three, four = _targets()
    assert receipts.plan_runs(_targets(), start=START, end=END) == [
        receipts.ReceiptRun("corp", START, END, (one, three, four)),
        receipts.ReceiptRun("group", START, END, (two,)),
    ]


def test_plan_runs_filters_by_org_and_rejects_an_unknown_org():
    """指定した組織の全 workspace を選び、設定に無い組織なら止める。"""
    targets = _targets()
    assert receipts.plan_runs(targets, start=START, end=END, orgs=["example2"])[0].targets == (
        targets[2:]
    )
    with pytest.raises(ValueError, match="組織 org-x は claude_export が設定されていません"):
        receipts.plan_runs(targets, start=START, end=END, orgs=["org-x"])


def test_plan_runs_filters_by_profile_and_can_return_empty():
    """指定したプロファイルだけを選び、該当する対象が無ければ空にする。"""
    targets = _targets()
    assert receipts.plan_runs(targets, start=START, end=END, profile="group") == [
        receipts.ReceiptRun("group", START, END, (targets[1],)),
    ]
    assert receipts.plan_runs(targets, start=START, end=END, profile="extra") == []


def test_plan_runs_checks_space_names_before_filtering():
    """選ばなかった対象同士の名前の重なりも拒む。"""
    targets = (_target("a-b"), _target("a", "b"), _target("c"))
    with pytest.raises(ValueError, match="a-b と a/b のスペース名が重なります"):
        receipts.plan_runs(targets, start=START, end=END, orgs=["c"])


def _run():
    targets = (_target(), _target("example2", "main", number=2))
    return receipts.ReceiptRun("corp", START, END, targets)


def test_run_id_and_spec_include_dates_and_targets_in_order():
    """識別子はローカル時刻で組み、実行内容は決まったキーの順にする。"""
    run = _run()
    local_tz = dt.timezone(dt.timedelta(hours=9))
    run_id = receipts.new_run_id(run.profile, dt.datetime(2026, 12, 2, 10, 15, tzinfo=local_tz))
    assert run_id == RUN_ID and is_run_id(run_id)
    spec = receipts.run_spec(run, run_id)
    assert list(spec) == ["run_id", "action", "from", "to", "orgs"]
    assert all(list(org) == ["uuid", "dir"] for org in spec["orgs"])
    assert spec == {
        "run_id": RUN_ID,
        "action": receipts.ACTION,
        "from": "2026-11-01",
        "to": "2026-11-30",
        "orgs": [
            {"uuid": "00000000-0000-4000-8000-000000000001", "dir": "example"},
            {"uuid": "00000000-0000-4000-8000-000000000002", "dir": "example2/main"},
        ],
    }


def test_extension_reasons_have_display_text():
    """拡張機能の理由に対応する文を持ち、打ち切りの理由も表示できる。"""
    assert receipts.ACTION == "receipts"
    assert all(text and not text.endswith("。") for text in receipts.EXTENSION_REASONS.values())
    assert receipts.ABORT_REASONS <= receipts.EXTENSION_REASONS.keys()


def _receipt(filename=FILENAME, *, date=BILL_DATE, size=PDF_SIZE):
    return {"date": date.isoformat(), "ok": True, "filename": filename, "size": size}


def _failed_receipt(date=BILL_DATE):
    return {"date": date.isoformat(), "ok": False, "reason": SYNTHETIC_REASON}


def _space(directory, *records, matched=None):
    return {
        "dir": directory, "ok": True, "rows": len(records),
        "matched": len(records) if matched is None else matched, "receipts": list(records),
    }


def _document(*spaces):
    return {
        "run_id": RUN_ID, "action": "receipts", "from": START.isoformat(), "to": END.isoformat(),
        "orgs": list(spaces), "finished_at": "2026-12-02T01:16:00Z", "log": ["synthetic"],
    }


def _read(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8", newline="\n")
    return receipts.read_manifest(path)


@pytest.mark.parametrize("running", [False, True])
def test_read_manifest_reads_final_and_progress(tmp_path, running):
    """両方の結果を読み、途中経過かどうかと結果の各欄を保持する。"""
    data = _document(
        _space("example", _receipt(), _failed_receipt(START)),
        {"dir": "example2/main", "ok": False, "reason": "organization switch not confirmed"},
    )
    name = "manifest.json"
    if running:
        data["status"] = "running"
        name = "progress.json"
    assert _read(tmp_path / name, data) == receipts.Manifest(
        RUN_ID, "receipts", START, END, running,
        (
            receipts.SpaceRecord(
                "example", True, rows=2, matched=2,
                receipts=(
                    receipts.ReceiptRecord(BILL_DATE, True, filename=FILENAME, size=len(PDF)),
                    receipts.ReceiptRecord(START, False, reason=SYNTHETIC_REASON),
                ),
            ),
            receipts.SpaceRecord(
                "example2/main", False, reason="organization switch not confirmed",
            ),
        ),
    )


@pytest.mark.parametrize("payload", [b"\xff", b'{"synthetic":', b'{"synthetic": NaN}'])
def test_read_manifest_rejects_invalid_utf8_or_json(tmp_path, payload):
    """UTF-8 の JSON として読めない文書は読んだ文字を晒さずに拒む。"""
    path = tmp_path / "manifest.json"
    path.write_bytes(payload)
    with pytest.raises(ValueError, match=r"manifest\.json.*UTF-8 の JSON") as exc:
        receipts.read_manifest(path)
    assert "synthetic" not in str(exc.value)


def test_read_manifest_rejects_non_object(tmp_path):
    """トップレベルの JSON がオブジェクトでなければ拒む。"""
    with pytest.raises(ValueError, match=r"manifest\.json.*オブジェクト"):
        _read(tmp_path / "manifest.json", [])


@pytest.mark.parametrize(("key", "value"), [
    ("run_id", "../synthetic"), ("run_id", 0), ("action", "synthetic"),
    ("from", "20261101"), ("from", 1), ("from", "2026-02-30"),
    ("to", "2026-11"), ("to", "2026-11-31"), ("to", None),
    ("status", "synthetic"), ("status", None), ("orgs", {}),
])
def test_read_manifest_rejects_invalid_root_fields(tmp_path, key, value):
    """トップレベルの欄が取り決めと違えば、欄の名前を示して拒む。"""
    data = _document()
    data[key] = value
    with pytest.raises(ValueError, match=rf"manifest\.json.*{key}") as exc:
        _read(tmp_path / "manifest.json", data)
    assert "synthetic" not in str(exc.value)


@pytest.mark.parametrize(("record", "location"), [
    (None, ""),
    (_space(2), ".dir"),
    (dict(_space("synthetic-dir"), ok=1), ".ok"),
    ({"dir": "synthetic-dir", "ok": False, "reason": 0}, ".reason"),
    ({"dir": "synthetic-dir", "ok": False, "reason": "synthetic-reason", "receipts": None},
     ".receipts"),
    (dict(_space("synthetic-dir"), rows=-1), ".rows"),
    (dict(_space("synthetic-dir"), rows=True), ".rows"),
    (dict(_space("synthetic-dir"), rows="synthetic-rows"), ".rows"),
    (_space("synthetic-dir", matched=-1), ".matched"),
    (_space("synthetic-dir", matched=False), ".matched"),
    (_space("synthetic-dir", matched=1.0), ".matched"),
    (dict(_space("synthetic-dir"), receipts={}), ".receipts"),
])
def test_read_manifest_rejects_invalid_space_fields(tmp_path, record, location):
    """壊れたスペースを読み飛ばさず、orgs の番号と欄の名前を示して止める。"""
    data = _document(_space("example"), record)
    with pytest.raises(ValueError) as exc:
        _read(tmp_path / "manifest.json", data)
    assert f"manifest.json の orgs[1]{location} " in str(exc.value)
    assert "synthetic" not in str(exc.value)


def test_read_manifest_rejects_duplicate_dirs(tmp_path):
    """同じ dir が 2 度あれば、値を表示せずに後の要素の番号を示して止める。"""
    data = _document(_space("synthetic-dir"), _space("synthetic-dir"))
    with pytest.raises(ValueError) as exc:
        _read(tmp_path / "manifest.json", data)
    assert "manifest.json の orgs[1].dir が重複" in str(exc.value)
    assert "synthetic-dir" not in str(exc.value)


@pytest.mark.parametrize(("record", "location"), [
    ("synthetic-receipt", ""),
    (dict(_receipt(), date=2), ".date"),
    (dict(_receipt(), date="20261118"), ".date"),
    (dict(_receipt(), date="2026-11-31"), ".date"),
    (dict(_receipt(), ok="synthetic-ok"), ".ok"),
    (_receipt(filename=2), ".filename"),
    (_receipt("synthetic.pdf", size=-1), ".size"),
    (_receipt("synthetic.pdf", size=True), ".size"),
    (_receipt("synthetic.pdf", size=2.5), ".size"),
    (dict(_failed_receipt(), reason=0), ".reason"),
])
def test_read_manifest_rejects_invalid_receipt_fields(tmp_path, record, location):
    """領収書の形の誤りは、読んだ値を伏せてスペースと領収書の番号を示す。"""
    data = _document(_space("synthetic-dir", _receipt(), record))
    with pytest.raises(ValueError) as exc:
        _read(tmp_path / "manifest.json", data)
    assert f"manifest.json の orgs[0].receipts[1]{location} " in str(exc.value)
    assert "synthetic" not in str(exc.value)


def test_progress_returns_only_reported_targets_in_plan_order(tmp_path):
    """未報告の対象を失敗にせず、最後の結果からも計画の順に引ける。"""
    run = _run()
    first, second = run.targets
    data = dict(_document(_space(second.dir), _space("org-a")), status="running")
    progress = _read(tmp_path / "progress.json", data)
    assert receipts.progress_results(progress, run, RUN_ID) == [
        (second, receipts.SpaceRecord(second.dir, True)),
    ]
    final = _read(tmp_path / "manifest.json", _document(_space(second.dir), _space(first.dir)))
    matched = receipts.progress_results(final, run, RUN_ID)
    assert [target for target, _ in matched] == [first, second]


def test_place_receipts_rejects_progress(tmp_path):
    """途中経過からは PDF を配置せず、保存先を作らない。"""
    run = _run()
    progress = _read(
        tmp_path / "progress.json", dict(_document(_space(run.targets[0].dir)), status="running")
    )
    output = tmp_path / "output"
    with pytest.raises(ValueError, match="途中経過"):
        receipts.place_receipts(run, RUN_ID, progress, tmp_path / "staging", output)
    assert not output.exists()


@pytest.mark.parametrize(("field", "value"), [
    ("run_id", "group-receipts-20261202-101500"), ("from", "2026-11-02"), ("to", "2026-11-29"),
])
def test_results_reject_a_different_execution(tmp_path, field, value):
    """期間または識別子が違えば、途中経過と最後の結果の照合と配置のどれも止まる。"""
    run = _run()
    staging, output = tmp_path / "staging", tmp_path / "output"
    _stage(staging, run.targets[0])
    data = _document(_space(run.targets[0].dir, _receipt()))
    data[field] = value
    progress = _read(tmp_path / "progress.json", dict(data, status="running"))
    with pytest.raises(ValueError, match="実行の計画と合いません"):
        receipts.progress_results(progress, run, RUN_ID)
    manifest = _read(tmp_path / "manifest.json", data)
    with pytest.raises(ValueError, match="実行の計画と合いません"):
        receipts.progress_results(manifest, run, RUN_ID)
    with pytest.raises(ValueError, match="実行の計画と合いません"):
        receipts.place_receipts(run, RUN_ID, manifest, staging, output)
    assert not output.exists()


def _stage(staging, target, filename=FILENAME, content=PDF):
    file = staging.joinpath(RUN_ID, *target.dir.split("/"), "receipts", filename)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    return file


@pytest.fixture
def placement(tmp_path):
    """合成 manifest を読んで配置し、各テストで共通の実行とパスを使う。"""
    run = _run()
    staging, output = tmp_path / "staging", tmp_path / "output"

    def place(*spaces):
        manifest = _read(tmp_path / "manifest.json", _document(*spaces))
        return receipts.place_receipts(run, RUN_ID, manifest, staging, output)

    return run.targets, staging, output, place


def test_place_receipts_copies_in_plan_and_receipt_order(placement):
    """単一スペースと workspace の PDF を計画順に置き、一時名や追加のコピーを残さない。"""
    (first, second), staging, output, place = placement
    staged = [
        _stage(staging, first),
        _stage(staging, first, "sample_1.2-a.pdf", PDF + b" \t\x00\x0c\r\n" * 200),
        _stage(staging, second),
    ]
    other = _target("org-a")
    _stage(staging, other)
    results = place(
        _space(second.dir, _receipt(date=END)),
        _space(other.dir, _receipt()),
        _space(
            first.dir, _receipt(),
            _receipt(staged[1].name, date=START, size=staged[1].stat().st_size),
        ),
    )
    names = [
        f"2026-11-18_example_{FILENAME}", "2026-11-01_example_sample_1.2-a.pdf",
        f"2026-11-30_example2-main_{FILENAME}",
    ]
    assert [space.target for space in results] == [first, second]
    assert [(item.status, item.name) for space in results for item in space.receipts] == [
        ("placed", name) for name in names
    ]
    assert {file.name for file in output.iterdir()} == set(names)
    for name, source in zip(names, staged, strict=True):
        assert (output / name).read_bytes() == source.read_bytes()
    assert receipts.succeeded(results)


def test_place_receipts_keeps_existing_file(placement):
    """同名を取得済みとし、保存先の中身と更新時刻を保つ。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    output.mkdir()
    existing = output / f"2026-11-18_example_{FILENAME}"
    existing.write_bytes(b"synthetic existing file")
    before = existing.stat().st_mtime_ns
    result = place(_space(first.dir, _receipt()), _space(second.dir))
    assert result[0].receipts == (
        receipts.ReceiptResult(BILL_DATE, "already_present", existing.name),
    )
    assert existing.read_bytes() == b"synthetic existing file"
    assert existing.stat().st_mtime_ns == before
    assert receipts.succeeded(result)


def test_place_receipts_reports_mixed_results_and_empty_space(placement):
    """個別の成否と理由の出どころを持ち、個別の失敗をスペースの失敗にしない。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    _stage(staging, first, SECOND_FILENAME)
    output.mkdir()
    name = f"2026-11-18_example_{FILENAME}"
    (output / name).write_bytes(b"synthetic")
    results = place(
        _space(first.dir, _receipt(), _failed_receipt(START), _receipt(SECOND_FILENAME, date=END)),
        _space(second.dir),
    )
    assert results == [
        receipts.SpaceResult(first, receipts=(
            receipts.ReceiptResult(BILL_DATE, "already_present", name),
            receipts.ReceiptResult(
                START, "failed", failure=receipts.Failure(SYNTHETIC_REASON, "extension"),
            ),
            receipts.ReceiptResult(END, "placed", f"2026-11-30_example_{SECOND_FILENAME}"),
        )),
        receipts.SpaceResult(second),
    ]
    assert not receipts.succeeded(results)
    assert receipts.succeeded(results[1:])


def test_place_receipts_reports_missing_and_failed_spaces(placement):
    """記録の無いスペースと拡張機能で失敗したスペースはファイルを置かない。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    _stage(staging, second)
    reason = "organization switch not confirmed"
    result = place({"dir": second.dir, "ok": False, "reason": reason})
    assert result == [
        receipts.SpaceResult(first, receipts.Failure(receipts.NO_RESULT, "local")),
        receipts.SpaceResult(second, receipts.Failure(reason, "extension")),
    ]
    assert not output.exists()
    assert not receipts.succeeded(result)


def test_place_receipts_rejects_count_mismatch_before_copying(placement):
    """matched に足りないスペースは有効な PDF があっても何も置かない。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    result = place(_space(first.dir, _receipt(), matched=2), _space(second.dir))
    assert result == [
        receipts.SpaceResult(first, receipts.Failure(receipts.COUNT_MISMATCH, "local")),
        receipts.SpaceResult(second),
    ]
    assert not output.exists()


@pytest.mark.parametrize(("entry", "content", "reason"), [
    (_receipt(date=TODAY), None, receipts.OUTSIDE_PERIOD),
    (_receipt("../synthetic.pdf"), None, receipts.INVALID_FILENAME),
    (_receipt(), None, receipts.MISSING_FILE),
    (_receipt(), b"", receipts.SIZE_MISMATCH),
    (_receipt(size=7), b"not pdf", receipts.INVALID_PDF),
    (_receipt(size=9), b"%PDF-1.7\n", receipts.MISSING_PDF_END),
    pytest.param(
        _receipt(size=len(PDF) + 1), PDF + b"X", receipts.MISSING_PDF_END, id="data-after-eof",
    ),
])
def test_place_receipts_rejects_invalid_pdf_records(placement, entry, content, reason):
    """期間・名前・実体・サイズ・PDF の先頭と末尾の各検査で止める。"""
    (first, second), staging, output, place = placement
    if content is not None:
        _stage(staging, first, content=content)
    result = place(_space(first.dir, entry), _space(second.dir))
    assert result[0].receipts == (
        receipts.ReceiptResult(
            dt.date.fromisoformat(entry["date"]), "failed",
            failure=receipts.Failure(reason, "local"),
        ),
    )
    assert "synthetic.pdf" not in repr(result)
    assert not output.exists()
    assert not receipts.succeeded(result)


def test_place_receipts_rejects_casefold_duplicates_and_continues(placement):
    """大小文字だけが違う重複は両方拒み、同じスペースの別の領収書は置く。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    result = place(
        _space(first.dir, _receipt("Receipt-1.pdf"), _receipt("receipt-1.pdf"), _receipt()),
        _space(second.dir),
    )
    assert [entry.failure for entry in result[0].receipts] == [
        receipts.Failure(receipts.DUPLICATE_FILENAME, "local"),
        receipts.Failure(receipts.DUPLICATE_FILENAME, "local"),
        None,
    ]
    assert [file.name for file in output.iterdir()] == [f"2026-11-18_example_{FILENAME}"]


def test_place_receipts_checks_date_before_duplicate_name(placement):
    """重複の片方が期間外なら、その行の理由は期間外で両方とも配置しない。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    result = place(_space(first.dir, _receipt(date=TODAY), _receipt()), _space(second.dir))
    assert [entry.failure for entry in result[0].receipts] == [
        receipts.Failure(receipts.OUTSIDE_PERIOD, "local"),
        receipts.Failure(receipts.DUPLICATE_FILENAME, "local"),
    ]
    assert not output.exists()


def test_place_receipts_continues_after_reading_error(placement, monkeypatch):
    """読み取りエラーは手元の失敗にして、同じスペースの 2 件目も処理する。"""
    (first, second), staging, output, place = placement
    bad = _stage(staging, first)
    _stage(staging, first, SECOND_FILENAME)
    real_open = Path.open

    def open_path(path, *args, **kwargs):
        if path == bad:
            raise PermissionError("synthetic read failure")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_path)
    result = place(_space(first.dir, _receipt(), _receipt(SECOND_FILENAME)), _space(second.dir))
    assert result[0].receipts[0].failure == receipts.Failure("synthetic read failure", "local")
    assert result[0].receipts[1].status == "placed"
    assert [file.name for file in output.iterdir()] == [f"2026-11-18_example_{SECOND_FILENAME}"]
    assert not receipts.succeeded(result)


def test_place_receipts_cleans_temporary_file_after_replace_error(placement, monkeypatch):
    """置き換えエラーで一時名を消し、別のスペースの領収書を置く。"""
    (first, second), staging, output, place = placement
    _stage(staging, first)
    _stage(staging, second)
    real_replace = receipts.os.replace

    def replace_path(source, dest):
        if dest.name == f"2026-11-18_example_{FILENAME}":
            assert source.name == f".{dest.name}.{RUN_ID}.tmp"
            assert source.read_bytes() == PDF
            raise OSError("synthetic replace failure")
        return real_replace(source, dest)

    monkeypatch.setattr(receipts.os, "replace", replace_path)
    result = place(_space(first.dir, _receipt()), _space(second.dir, _receipt()))
    assert result[0].receipts[0].failure == receipts.Failure("synthetic replace failure", "local")
    assert result[1].receipts[0].status == "placed"
    assert [file.name for file in output.iterdir()] == [f"2026-11-18_example2-main_{FILENAME}"]
    assert not receipts.succeeded(result)


def test_place_receipts_does_not_create_output_for_zero_receipts(placement):
    """期間に請求書が無いスペースは保存先を作らず成功する。"""
    (first, second), _, output, place = placement
    result = place(_space(first.dir), _space(second.dir))
    assert receipts.succeeded(result)
    assert not output.exists()
