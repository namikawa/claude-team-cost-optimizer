"""合成の blob ダウンロードを一時プロファイルで検証する。

確かめること:
  1. blob の形（ページが fetch してから Blob を保存する）で、応答が届く前にページを離れる
     （別のパスへ移る・読み込み直す・about:blank へ移る・タブを閉じる）と、ダウンロードが作られないこと
  2. サーバーの URL の形（a[download]・遷移）では、ページを離れた後にも届くかどうか
  3. 拡張機能から見て、blob のダウンロードを出どころ（url）と開始時刻で見分けられること

使い方:
  python3 scripts/blob_download_probe.py --chrome <パス>  全ケースを流す（約 2 分半）
  python3 scripts/blob_download_probe.py --self-test       合否判定とサーバーの応答を確かめる
"""

import argparse
import copy
import json
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
EXPECTED_DOWNLOADS = ("blob_none", "link_none", "link_other", "link_close", "nav_none")
EXPECTED_ABSENCES = ("blob_other", "blob_same", "blob_blank", "blob_close", "nav_other")
CASES = EXPECTED_DOWNLOADS + EXPECTED_ABSENCES
DOWNLOAD_EVENTS = ("created", "naming", "items")
T0 = time.monotonic()
events = []
lock = threading.Lock()
done = threading.Event()
state = {"record": None}

PAGE = """<!doctype html><meta charset="utf-8"><title>probe page</title>
<body><p>synthetic page</p>
<script>
const c = new URLSearchParams(location.search).get("case");
for (const type of ["pagehide", "pageshow"]) {
  addEventListener(type, (e) =>
    navigator.sendBeacon(`/event?case=${c}&e=${type}&persisted=${e.persisted}`));
}
</script>
"""
OTHER = '<!doctype html><meta charset="utf-8"><title>probe other</title><p>other page</p>\n'


def note(kind, **data):
    with lock:
        events.append({"t": round(time.monotonic() - T0, 3), "kind": kind, **data})


def note_timed(kind, **data):
    note(kind, at=time.time_ns() // 1_000_000, **data)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", ctype="text/html; charset=utf-8", extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.wfile.flush()

    def _client_closed(self):
        readable, _, _ = select.select([self.connection], [], [], 0)
        if not readable:
            return False
        try:
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        case = (query.get("case") or [""])[0]
        if url.path == "/page":
            note("page_load", case=case)
            self._send(200, PAGE.encode())
        elif url.path == "/other":
            note("other_load", case=case)
            self._send(200, OTHER.encode())
        elif url.path in ("/data", "/download"):
            delay = int((query.get("delay") or ["0"])[0]) / 1000
            note_timed("request_start", path=url.path, case=case)
            time.sleep(delay)
            closed = self._client_closed()
            marker = "BLOB" if url.path == "/data" else "LINK"
            body = (f"case,marker\n{case},{marker}\n" + "x" * 65536 + "\n").encode()
            extra = []
            if url.path == "/download":
                extra.append(("Content-Disposition", f'attachment; filename="probe_{case}.csv"'))
            try:
                self._send(200, body, "text/csv", extra)
                note_timed("request_end", path=url.path, case=case,
                           client_closed_before=closed, sent=True)
            except OSError as exc:
                note_timed("request_end", path=url.path, case=case,
                           client_closed_before=closed, sent=False, error=type(exc).__name__)
        else:
            self._send(404)

    def do_POST(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if url.path == "/event":
            note_timed("beacon", case=(query.get("case") or [""])[0], e=(query.get("e") or [""])[0],
                       persisted=(query.get("persisted") or [None])[0])
            self._send(204)
        elif url.path == "/record":
            state["record"] = json.loads(body.decode("utf-8"))
            done.set()
            self._send(200, b"ok", "text/plain")
        else:
            self._send(404)


def start_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def self_test_server(server):
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    with urllib.request.urlopen(f"{origin}/page?case=t") as res:
        assert b"synthetic page" in res.read()
    with urllib.request.urlopen(f"{origin}/data?case=t&delay=100") as res:
        assert b"t,BLOB" in res.read()
    with urllib.request.urlopen(f"{origin}/download?case=t&delay=100") as res:
        assert "probe_t.csv" in res.headers["Content-Disposition"] and b"t,LINK" in res.read()
    event_url = f"{origin}/event?case=t&e=x&persisted=false"
    with urllib.request.urlopen(event_url, data=b"") as res:
        assert res.status == 204
    with urllib.request.urlopen(f"{origin}/record", data=b'{"ok": true}') as res:
        assert res.read() == b"ok"
    assert done.is_set() and state["record"] == {"ok": True}
    kinds = [e["kind"] for e in events]
    assert kinds.count("request_end") == 2 and "beacon" in kinds, kinds
    [beacon] = [event for event in events if event["kind"] == "beacon"]
    assert type(beacon.get("at")) is int
    print("サーバーの self-test 成功:", kinds)


def epoch_ms(value):
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is not None:
            return round(timestamp.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def basename(value):
    return (value or "").replace("\\", "/").rsplit("/", 1)[-1]


def fetch_error_beacons(server_events):
    return (event for event in server_events
            if event["kind"] == "beacon" and event.get("e") == "fetch_error")


def validation_errors(result):
    """採取した JSON の値から、成立しなかった確認項目を返す。"""
    errors = []
    record = result.get("record") or {}
    if not result.get("finished") or record.get("fatal"):
        errors.append("時間切れまたは fatal")
    rows = record.get("rows", [])
    if Counter(row["case"] for row in rows) != Counter(CASES):
        errors.append("ケースの行が各1件ではない")
    rows_by_case = {row["case"]: row for row in rows}
    for case, row in rows_by_case.items():
        if row.get("error"):
            errors.append(f"{case}: ケースのエラー")

    by_id = {name: defaultdict(list) for name in DOWNLOAD_EVENTS}
    for name, index in by_id.items():
        for event in record.get(name, []):
            index[event["id"]].append(event)
    created = record.get("created", [])
    if Counter(event["during"] for event in created) != Counter(EXPECTED_DOWNLOADS):
        errors.append("作成通知のケースが期待と異なる")
    ids = set(by_id["created"])
    if len(ids) != len(EXPECTED_DOWNLOADS) or any(set(index) != ids for index in by_id.values()):
        errors.append("各イベントの ID が期待と異なる")

    for event in created:
        case, download_id = event["during"], event["id"]
        expected_name = f"probe_{case}.csv"
        for name, index in by_id.items():
            matches = index.get(download_id, [])
            if len(matches) != 1:
                errors.append(f"{case}: {name} に ID が1件ずつない")
                continue
            [match] = matches
            filename = match.get("filename")
            # onCreated はファイル名が決まる前にも届く。
            if (name != "created" or filename) and basename(filename) != expected_name:
                errors.append(f"{case}: {name} のファイル名が異なる")
            if name == "items":
                continue
            started = epoch_ms(match.get("startTime"))
            if started is None:
                errors.append(f"{case}: {name} の開始時刻を読めない")
            if case == "blob_none":
                url = match.get("url")
                since = rows_by_case.get(case, {}).get("before_click")
                source = f"blob:{result.get('origin')}/"
                if not (isinstance(url, str) and url.startswith(source)
                        and started is not None and isinstance(since, int) and started >= since):
                    errors.append(f"{case}: {name} が受け取り条件に合わない")

    routed = [file["path"] for file in result["files"] if file["path"].startswith("routed/")]
    if routed != ["routed/probe_blob_none.csv"]:
        errors.append("振り分け先の実ファイルが blob_none の1件ではない")

    for case in CASES:
        path = "/data" if case.startswith("blob_") else "/download"
        requests = [event for event in result["events"]
                    if event.get("case") == case and event.get("path") == path]
        if sum(event["kind"] == "request_start" for event in requests) != 1:
            errors.append(f"{case}: request_start が1件ではない")
        if case in EXPECTED_ABSENCES:
            ends = [event.get("at") for event in requests if event["kind"] == "request_end"]
            acted = rows_by_case.get(case, {}).get("acted")
            if not (len(ends) == 1 and isinstance(ends[0], int)
                    and isinstance(acted, int) and acted < ends[0]):
                errors.append(f"{case}: 応答前にページを離れたことを確認できない")

    for event in fetch_error_beacons(result["events"]):
        case = event.get("case")
        at = event.get("at")
        acted = rows_by_case.get(case, {}).get("acted")
        if type(at) is not int:
            errors.append(f"{case}: fetch_error の通知時刻を読めない")
        elif isinstance(acted, int) and at < acted:
            errors.append(f"{case}: ページを離れる前に fetch_error が届いた")

    reloads = sum(event["kind"] == "page_load" and event.get("case") == "blob_same"
                  for event in result["events"])
    if reloads != 2:
        errors.append("blob_same: page_load が2件ではない")
    return errors


def self_test_validation():
    origin = "http://127.0.0.1:8000"
    since = 1_800_000_000_000
    timestamp = "2027-01-15T08:00:04.000Z"
    rows = [{"case": case, "before_click": since, "acted": since + 2000} for case in CASES]
    downloads = [
        {"during": case, "id": index, "startTime": timestamp, "filename": f"probe_{case}.csv",
         "url": f"blob:{origin}/synthetic" if case == "blob_none" else f"{origin}/download"}
        for index, case in enumerate(EXPECTED_DOWNLOADS, 1)
    ]
    requests = [
        {"kind": kind, "case": case, "path": "/data" if case.startswith("blob_") else "/download",
         "at": since + offset}
        for case in CASES
        for kind, offset in (("request_start", 0), ("request_end", 6000))
    ]
    page_loads = [{"kind": "page_load", "case": case} for case in CASES]
    reload = {"kind": "page_load", "case": "blob_same"}
    fetch_error = {"kind": "beacon", "case": "blob_close", "e": "fetch_error", "at": since + 2001}
    server_events = requests + page_loads + [reload, fetch_error]
    valid = {
        "finished": True, "origin": origin, "events": server_events,
        "files": [{"path": "routed/probe_blob_none.csv"}],
        "record": {"rows": rows, **{name: copy.deepcopy(downloads) for name in DOWNLOAD_EVENTS}},
    }
    assert validation_errors(valid) == []

    # 各記録を一度に1か所だけ崩す。
    edits = [
        (("finished",), False, "時間切れ"),
        (("record", "fatal"), "synthetic error", "fatal"),
        (("record", "rows", 0, "error"), "synthetic error", "ケースのエラー"),
        (("record", "rows"), rows[:-1], "ケースの行"),
        (("record", "rows"), rows + rows[:1], "ケースの行"),
        (("record", "created", 0, "during"), "blob_close", "作成通知のケース"),
        (("record", "created", 0, "during"), "drain", "作成通知のケース"),
        (("record", "created", 0, "during"), "setup", "作成通知のケース"),
        (("record", "items"), downloads + [{"id": 99}], "イベントの ID"),
        (("record", "items", 0, "filename"), "probe_link_none.csv", "ファイル名"),
        (("files",), [{"path": "probe_blob_none.csv"}], "振り分け先"),
        (("files",), valid["files"] + [{"path": "routed/probe_link_none.csv"}], "振り分け先"),
        (("events",), [event for event in server_events if not (
            event["case"] == "blob_close" and event["kind"] == "request_start"
        )], "blob_close: request_start"),
        (("events",), server_events + requests[:1], "request_start"),
        (("record", "rows", CASES.index("blob_close"), "acted"), since + 6000, "応答前"),
        (("events", len(server_events) - 1, "at"), since + 1999, "ページを離れる前に fetch_error"),
        (("events",), requests + page_loads + [fetch_error], "blob_same: page_load"),
        (("events", len(server_events) - 1), {k: v for k, v in fetch_error.items() if k != "at"},
         "fetch_error の通知時刻を読めない"),
    ]
    for name in DOWNLOAD_EVENTS:
        edits.extend([
            (("record", name), downloads[:-1], "イベントの ID"),
            (("record", name), downloads + downloads[:1], "ID が1件ずつない"),
        ])
    for name in ("created", "naming"):
        edits.extend([
            (("record", name, 0, "url"), "", "受け取り条件"),
            (("record", name, 0, "startTime"), "2027-01-15T07:59:59.999Z", "受け取り条件"),
            (("record", name, 1, "startTime"), "invalid", "開始時刻"),
        ])
    for path, value, expected in edits:
        broken = copy.deepcopy(valid)
        part = broken
        for key in path[:-1]:
            part = part[key]
        part[path[-1]] = value
        errors = validation_errors(broken)
        assert any(expected in error for error in errors), (path, errors)
    print(f"合否判定の self-test 成功（正常1件、異常{len(edits)}件）", flush=True)


def summarize(result):
    record = result["record"] or {}
    rows = record.get("rows", [])
    names = {event["id"]: event for event in record.get("naming", [])}
    items = {event["id"]: event for event in record.get("items", [])}
    created = record.get("created", [])
    fetch_errors = Counter(event.get("case") for event in fetch_error_beacons(result["events"]))
    print("\n==== 結果 ====")
    print("browser:", record.get("userAgent"))
    for row in rows:
        case = row["case"]
        requests = [event for event in result["events"] if event["kind"] == "request_end"
                    and event.get("case") == case]
        hides = [event.get("persisted") for event in result["events"] if event["kind"] == "beacon"
                 and event.get("case") == case and event.get("e") == "pagehide"]
        loads = sum(event["kind"] == "page_load" and event.get("case") == case
                    for event in result["events"])
        print(f"\n[{case}] kind={row['kind']} action={row['action']}"
              f" error={bool(row.get('error'))}")
        print(f"  page loads={loads} pagehide persisted={hides}"
              f" tab after={row.get('tab_url_after')}")
        if fetch_errors[case]:
            print(f"  fetch_error の通知: {fetch_errors[case]}件")
        print("  server:", [{key: r.get(key) for key in ("path", "client_closed_before", "sent")}
                            for r in requests])
        mine = [event for event in created if event["during"] == case]
        if not mine:
            print("  downloads: なし")
        for event in mine:
            download_id = event["id"]
            started = epoch_ms(event.get("startTime"))
            notified = event.get("at")
            clicked = row.get("clicked")
            delay = "不明" if None in (started, clicked) else f"{(started - clicked) / 1000:.3f}秒"
            difference = f"{notified - started}ms" if None not in (notified, started) else "不明"
            item, naming = items.get(download_id, {}), names.get(download_id, {})
            print(f"  download id={download_id} state={item.get('state')} url={event.get('url')}")
            print(f"    押下から開始まで {delay}、開始時刻から作成通知まで {difference}")
            print(f"    referrer={event.get('referrer')!r} file={basename(item.get('filename'))}"
                  f" naming.url={naming.get('url')} routed={naming.get('routed')}")
    for event in created:
        if event["during"] not in EXPECTED_DOWNLOADS:
            print(f"  対応する取得なし: created id={event['id']} during={event['during']}")
    created_ids = {event["id"] for event in created}
    for name in ("naming", "items"):
        for event in record.get(name, []):
            if event["id"] not in created_ids:
                print(f"  対応する作成通知なし: {name} id={event['id']}")
    print("\n保存先のファイル:", sorted(file["path"] for file in result["files"]))


def run_probe(chrome, run, server, timeout):
    profile, downloads, ext = run / "profile", run / "downloads", run / "ext"
    (profile / "Default").mkdir(parents=True)
    downloads.mkdir()
    shutil.copytree(HERE / "blob_download_probe_extension", ext)
    port = server.server_address[1]
    origin = f"http://127.0.0.1:{port}"
    (ext / "config.js").write_text(
        f'const PROBE = {{origin: "{origin}"}};\n', encoding="utf-8", newline="\n",
    )
    prefs = {
        "download": {"default_directory": str(downloads), "prompt_for_download": False,
                     "directory_upgrade": True},
        "savefile": {"default_directory": str(downloads)},
        "profile": {
            "default_content_setting_values": {"automatic_downloads": 1},
            "content_settings": {"exceptions": {
                "automatic_downloads": {f"{origin},*": {"setting": 1}},
            }},
        },
        "browser": {"check_default_browser": False},
    }
    (profile / "Default" / "Preferences").write_text(
        json.dumps(prefs), encoding="utf-8", newline="\n",
    )
    command = [
        str(chrome), f"--user-data-dir={profile}", f"--load-extension={ext}",
        "--no-first-run", "--no-default-browser-check", "--use-mock-keychain", "about:blank",
    ]
    print("origin:", origin)
    print("Chrome を起動します（全ケースで約 2 分半。ウィンドウは閉じないでください）", flush=True)
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    files = []
    try:
        finished = done.wait(timeout)
        time.sleep(2)
        for path in sorted(downloads.rglob("*")):
            if path.is_file():
                head = path.read_bytes()[:40].decode("utf-8", "replace").replace("\n", " ")
                files.append({"path": path.relative_to(downloads).as_posix(),
                              "size": path.stat().st_size, "head": head})
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    result = {"finished": finished, "origin": origin, "chrome": str(chrome), "events": events,
              "record": state["record"], "files": files}
    (run / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n",
    )
    if not finished:
        print(f"{timeout} 秒待っても結果が届きませんでした", file=sys.stderr)
    summarize(result)
    errors = validation_errors(result)
    for error in errors:
        print(f"不合格: {error}", file=sys.stderr)
    print("\nresults.json に記録しました。")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--chrome", type=Path)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if args.self_test:
        self_test_validation()
    elif not args.chrome.is_file():
        parser.error("--chrome に実行ファイルを指定してください")
    with start_server() as server:
        try:
            if args.self_test:
                self_test_server(server)
                return 0
            run = Path(tempfile.mkdtemp(prefix="seat-blob-probe-"))
            print("実行フォルダ:", run, flush=True)
            return run_probe(args.chrome.resolve(), run, server, args.timeout)
        finally:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
