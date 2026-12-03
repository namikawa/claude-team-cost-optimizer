"""同梱の拡張機能（browser_extension/）の静的検査と合成画面での動作検査。

ブラウザは起動しない。見るのは、JavaScript の構文（node があれば `node --check`）、
manifest.json の権限と参照するファイル、key（公開鍵）から導いた拡張機能の ID、拡張機能と
コマンドの取り決め（トリガー URL・staging のファイル名・種別のディレクトリ）が両側で
揃っていること、拡張機能の通信先が claude.ai と領収書のページに限られること。
"""

import base64
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from seat_analyzer import claude_export, claude_receipts

EXT = claude_export.extension_dir()
MANIFEST = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
SCRIPTS = sorted(EXT.glob("*.js"))


def _text(name: str) -> str:
    return (EXT / name).read_text(encoding="utf-8")


def _function(source: str, name: str) -> str:
    """source にある関数 name の定義（閉じ括弧の行の手前まで）。"""
    start = source.index(f"function {name}(")
    return source[start:source.index("\n}\n", start)]


def test_extension_dir_is_inside_the_package():
    assert EXT == Path(claude_export.__file__).parent / "browser_extension"
    assert (EXT / "manifest.json").is_file()


def test_extension_ships_only_its_own_files():
    """同梱するのは拡張機能の 5 ファイルだけ（鍵などを置かない）。"""
    assert sorted(path.name for path in EXT.iterdir()) == [
        "background.js", "manifest.json", "run.html", "run.js", "trigger.js"]
    for path in EXT.iterdir():
        assert "PRIVATE KEY" not in path.read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では構文を検査しない")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_scripts_parse(script):
    proc = subprocess.run(
        ["node", "--check", str(script)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_manifest():
    assert MANIFEST["manifest_version"] == 3
    assert MANIFEST["name"] == "seat-analyzer export"
    assert MANIFEST["version"] == "1.0"
    assert MANIFEST["key"]
    assert set(MANIFEST["permissions"]) == {
        "cookies", "downloads", "tabs", "storage", "scripting", "webRequest"}
    assert MANIFEST["host_permissions"] == ["https://claude.ai/*", "https://invoice.stripe.com/*"]
    assert MANIFEST["background"] == {"service_worker": "background.js"}
    assert MANIFEST["content_scripts"] == [{
        "matches": ["https://claude.ai/*"], "js": ["trigger.js"], "run_at": "document_start"}]


def test_manifest_refers_to_existing_files():
    referenced = [MANIFEST["background"]["service_worker"]]
    for script in MANIFEST["content_scripts"]:
        referenced += script["js"]
    for resource in MANIFEST["web_accessible_resources"]:
        referenced += resource["resources"]
    assert referenced
    for name in referenced:
        assert (EXT / name).is_file(), name
    # 実行ページが読み込むスクリプトもある
    assert '<script src="run.js"></script>' in _text("run.html")


def test_manifest_key_gives_the_fixed_extension_id():
    """ID は key の公開鍵（DER）の SHA-256 の先頭 32 桁を a〜p に写したもの。"""
    digest = hashlib.sha256(base64.b64decode(MANIFEST["key"], validate=True)).hexdigest()[:32]
    extension_id = "".join(chr(ord("a") + int(digit, 16)) for digit in digest)
    assert extension_id == claude_export.EXTENSION_ID


def test_extension_talks_only_to_claude_ai_and_invoice_pages():
    """コードに現れる URL を claude.ai と領収書のページに限る。"""
    invoice_urls = {"https://invoice.stripe.com/i/", "https://invoice.stripe.com/*"}
    for path in EXT.iterdir():
        for url in re.findall(r"https?://[^\s\"'`)]+", path.read_text(encoding="utf-8")):
            claude_url = url == "https://claude.ai" or url.startswith("https://claude.ai/")
            assert claude_url or url in invoice_urls, f"{path.name}: {url}"


def test_trigger_marker_matches_the_cli():
    """コマンドが開くトリガー URL のフラグメントを、拡張機能の両方の経路が拾う。"""
    marker = "#" + claude_export.TRIGGER_PREFIX.split("#", 1)[1]
    assert marker == "#seat-analyzer-run="
    assert f'const marker = "{marker}";' in _text("trigger.js")
    assert re.escape("https://claude.ai/").replace("/", "\\/") in _text("background.js")
    assert f"{marker}(.+)$/" in _text("background.js")


def test_staging_names_match_the_cli():
    """拡張機能が書くファイル名・種別のディレクトリ・モードと action がコマンドと揃っている。"""
    run_js = _text("run.js")
    for name in (claude_export.MANIFEST_NAME, claude_export.PROGRESS_NAME,
                 claude_export.ORGS_NAME, claude_export.SESSION_NAME):
        assert f'"{name}"' in run_js
    kind_dirs = ", ".join(f'{kind}: "{name}"' for kind, name in claude_export.KIND_DIRS.items())
    assert f"const KIND_DIRS = {{ {kind_dirs} }};" in run_js
    kinds = ", ".join(f'"{kind}"' for kind in claude_export.KINDS)
    assert f"const KINDS = [{kinds}];" in run_js
    assert (f'const MODE_TEXT = {{ {claude_export.MODE_CURRENT}: "当月", '
            f'{claude_export.MODE_PREVIOUS}: "前月" }};') in run_js
    actions = (claude_export.ACTION_LIST_ORGS, claude_export.ACTION_CHECK_LOGIN,
               claude_export.ACTION_LOGIN)
    quoted = ", ".join(f'"{action}"' for action in actions)
    assert f"const ACTIONS = [{quoted}];" in run_js
    assert claude_receipts.ACTION not in actions
    assert f'const RECEIPTS_ACTION = "{claude_receipts.ACTION}";' in run_js
    assert f'const RECEIPTS_DIR = "{claude_receipts.RECEIPTS_DIR}";' in run_js
    for action in actions:
        assert f'spec.action === "{action}"' in run_js
    assert f'const SESSION_COOKIE = "{claude_export.SESSION_COOKIE_NAME}";' in run_js
    assert f'const LOGIN_URL = "{claude_export.LOGIN_URL}";' in run_js


def test_receipt_reasons_match_python():
    """拡張機能と Python で領収書の失敗理由と打ち切りの語を揃える。"""
    run_js = _text("run.js")
    for name, expected in (
        ("RECEIPT_REASONS", claude_receipts.EXTENSION_REASONS.keys()),
        ("RECEIPT_ABORT_REASONS", claude_receipts.ABORT_REASONS),
    ):
        declaration = re.search(rf"const {name} = new Set\(\[(.*?)\]\);", run_js, re.DOTALL)
        assert declaration is not None
        assert set(re.findall(r'"([^"]+)"', declaration[1])) == set(expected)


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
def test_receipts_with_synthetic_billing_and_invoice_pages():
    """合成の請求画面でページの確認、領収書の取得と打ち切り、記録を検査する。"""
    proc = subprocess.run(
        ["node", str(Path(__file__).with_name("browser_extension_receipts.cjs")), str(EXT)],
        capture_output=True, text=True, check=False, timeout=20,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["passed"] == [
        "page-guard-pageState", "page-guard-fetchOrganizations", "page-guard-waitForButton",
        "page-guard-clickButton", "page-guard-spendDialog", "page-guard-codeMonth",
        "page-guard-waitForCodeData", "page-guard-readInvoiceTable",
        "page-guard-loadMoreInvoices", "page-guard-waitForReceiptButton",
        "page-guard-clickReceiptButton", "page-change-waitForButton", "page-change-clickButton",
        "page-change-spendDialog", "page-change-codeMonth", "page-change-waitForCodeData",
        "page-change-readInvoiceTable", "page-change-loadMoreInvoices",
        "page-change-waitForReceiptButton", "page-change-fetch-await",
        "chrome-arguments-drop-nested-nulls", "page-any-path-state", "page-any-path-organizations",
        "legacy-check-login-app", "legacy-list-orgs", "legacy-export-members", "spec-impossible-date",
        "spec-nonascii-date", "spec-different-months", "spec-partial-month", "spec-backwards",
        "spec-empty-orgs", "spec-invalid-uuid", "spec-outside-dir", "spec-duplicate-dir",
        "spec-casefold-dir", "spec-nfc-dir", "spec-one-day", "spec-full-month", "spec-leap-month",
        "success-japanese", "success-english", "active-run-receipt-updates",
        "active-run-receipt-update-fails", "active-run-receipt-ttl-row",
        "active-run-receipt-ttl-space", "more-start-date-spans-pages", "more-absent",
        "more-late-control", "more-restart-stability", "more-outside-control",
        "more-unexpected-initial", "more-unexpected-after-wait", "more-no-growth", "more-limit",
        "more-last-load-suffices", "more-control-form-linked", "more-control-duplicate",
        "more-control-anchor", "more-control-role", "more-control-button-and-anchor",
        "more-control-button-and-role", "more-control-hidden",
        "more-control-zero-size", "more-control-fieldset", "more-control-aria-disabled",
        "table-absent", "table-multiple", "table-unstable", "table-no-section", "table-no-date",
        "table-impossible-date", "table-script-unavailable", "table-two-dates",
        "table-invoice-and-due-dates", "table-date-only-direct-cells",
        "billing-path-before-read", "billing-path-before-load-more",
        "svg-receipt-after-button", "svg-receipt-before-button", "svg-invoice-row",
        "svg-empty-role-button", "row-invoice-changes-before-click",
        "model-download-uses-clicked-page", "row-no-link",
        "row-two-links", "row-pay-link", "navigation-timeout", "navigation-update-error",
        "navigation-changed-query", "navigation-fragment", "navigation-other-host",
        "navigation-still-loading", "navigation-empty-fragment", "row-wait-script-throws",
        "row-no-button", "row-input-initial", "row-form-initial", "row-form-after-wait",
        "row-duplicate-after-wait", "row-control-duplicate", "row-control-anchor",
        "row-control-role", "row-control-button-and-anchor", "row-control-button-and-role",
        "row-control-hidden", "row-control-zero-size", "row-control-fieldset",
        "row-control-aria-disabled", "file-spaces-in-name", "file-wrong-extension",
        "file-unknown-size", "duplicate-casefold", "duplicate-three",
        "duplicate-later-size-unknown", "duplicate-earlier-size-unknown",
        "duplicate-invalid-name", "abort-no-start", "abort-no-finish", "abort-interrupted",
        "abort-search-error", "abort-wrong-place", "abort-click-rejected", "abort-click-missing",
        "receipt-steps-success", "receipt-steps-no-button", "receipt-steps-no-start",
        "receipt-timeout-wait", "receipt-timeout-click", "receipt-timeout-table",
        "org-members-wrong", "org-billing-unconfirmed", "org-billing-mixed", "org-stripe-initial",
        "org-stripe-after-load", "org-stripe-before-click", "org-organizations-after-read",
        "org-one-request-no-stripe", "org-stripe-during-first-invoice",
        "org-stripe-during-second-invoice", "org-stripe-during-failed-invoice-navigation",
        "log-unknown-reason", "log-login-recovery",
        "log-challenge-recovery", "log-json-failure", "log-fatal-tab-create",
        "log-fatal-manifest-save",
    ]


def test_json_names_are_specified_without_shared_routing():
    """JSON 自身の保存先を指定し、並行したページの取得に JSON の保存先を使わせない。"""
    background = _text("background.js")
    assert "item.byExtensionId === chrome.runtime.id" in background
    assert "routing.name" not in background
    save_json = _function(_text("run.js"), "saveJson")
    assert 'const filename = `${runId}/${name}`' in save_json
    assert 'const key = `jsonDownload:${url}`' in save_json
    assert "trackDownload(WAIT.savedFile, id)" in save_json
    assert "routing" not in save_json


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
def test_download_behavior_with_real_extension_functions():
    """本番関数で JSON の既知 ID、CSV の出どころと作業タブの交換を検査する。"""
    proc = subprocess.run(
        ["node", str(Path(__file__).with_name("browser_extension_downloads.cjs")), str(EXT)],
        capture_output=True, text=True, check=False, timeout=15,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(proc.stdout)
    assert len(result["passed"]) == 24
    assert "csv_active_run" in result["passed"]
    assert {name for name in result["passed"] if name.startswith("exec_")} == {
        "exec_completes", "exec_rejects", "exec_timeout", "exec_late_resolve", "exec_late_reject",
    }
    assert set(result["csvPassed"]) == {
        "not_started", "not_finished", "slow_start", "trigger_error", "since_plus_one",
        "old_matching_then_valid", "old_foreign_then_valid", "old_matching_then_timeout",
        "old_foreign_then_timeout", "foreign", "foreign_trigger_error", "lookalike",
        "missing_url", "missing_start", "invalid_start",
    }
    assert set(result["exportRunPassed"]) == {
        "code_retry_success", "code_retry_not_started", "code_retry_other_error",
        "code_not_finished",
        "code_unexpected_source", "code_plain_error", "members_and_spend_not_started",
        "code_not_started_and_remove_failed", "code_only_remove_failed", "remove_already_closed",
        "switch_failed", "members_click_timeout", "code_click_timeout", "code_month_timeout",
        "code_foreign_and_click_timeout", "code_retry_click_timeout",
    }


def test_csv_uses_the_same_download_condition_for_routing_and_tracking():
    """CSV は振り分けと見張りに同じ受け取りの条件を渡し、領収書は条件を渡さない。"""
    run = _text("run.js")
    assert 'const CSV_DOWNLOAD_SOURCE = `blob:${ORIGIN}/`;' in run
    export = _function(run, "exportWith")
    assert "const condition = { source: CSV_DOWNLOAD_SOURCE, since: Date.now() };" in export
    assert "set({ routing: { prefix, ...condition } })" in export
    assert "trackDownload(WAIT.download, null, condition)" in export
    receipt = _function(run, "downloadReceipt")
    assert "set({ routing: { prefix } })" in receipt
    assert "trackDownload(WAIT.download)" in receipt


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
@pytest.mark.parametrize("current_label", ["今月", "月累計", "Month to date"])
@pytest.mark.parametrize("previous", [False, True], ids=["current", "previous"])
@pytest.mark.parametrize("was_checked", [False, True], ids=["unselected", "selected"])
def test_spend_dialog_selects_the_requested_period(current_label, previous, was_checked):
    """本番のラベルと関数で当月の新旧表記、前月の選択、選択済みの扱いを検査する。"""
    run_js = _text("run.js")
    labels = re.search(r"^const LABEL = \{.*?^\};", run_js, re.MULTILINE | re.DOTALL)
    assert labels is not None
    script = (
        'const assert = require("node:assert/strict");\n'
        + labels[0] + "\nasync " + _function(run_js, "spendDialog") + "\n}\n"
        + "const currentLabel = " + json.dumps(current_label) + ";\n"
        + "const previous = " + json.dumps(previous) + ";\n"
        + "const wasChecked = " + json.dumps(was_checked) + ";\n"
        + """
const currentRange = "2026-10-01 to 2026-10-24";
const previousRange = "2026-09-01 to 2026-09-30";
const targetRange = previous ? previousRange : currentRange;
const targetLabel = previous ? "先月" : currentLabel;
const radios = ["過去90日間", previous ? currentLabel : "先月", targetLabel, "カスタム"]
  .map((label, index) => ({
    innerText: label, checked: index === (wasChecked ? 2 : 1),
    clicks: 0,
    getAttribute(name) { return name === "aria-checked" ? String(this.checked) : null; },
    click() {
      this.clicks++;
      for (const radio of radios) radio.checked = radio === this;
      dialog.innerText = targetRange;
    },
  }));
const dialog = {
  innerText: wasChecked ? targetRange : (previous ? currentRange : previousRange),
  querySelectorAll(selector) { assert.equal(selector, "[role=radio]"); return radios; },
};
global.document = {
  querySelector(selector) { assert.equal(selector, "[role=dialog]"); return dialog; },
};
global.setTimeout = (callback) => { callback(); };
global.location = { origin: "https://claude.ai", pathname: "/analytics/overview" };
const page = { origin: location.origin, path: location.pathname };
(async () => {
  const result = await spendDialog(page, previous ? LABEL.lastMonth : LABEL.monthToDate, previous);
  assert.deepEqual(result, {ok: true, wasChecked, checked: true, range: targetRange});
  assert.deepEqual(radios.map((radio) => radio.clicks),
    [0, 0, previous || !wasChecked ? 1 : 0, 0]);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    )
    proc = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False, timeout=10,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
@pytest.mark.parametrize("label", ["CSVをエクスポート", "CSV をエクスポート", "Export CSV"])
def test_members_export_button_matches_the_label_with_or_without_a_space(label):
    """本番のラベルと関数でメンバー一覧のエクスポートの新旧表記を押し、似た名前のボタンは押さない。"""
    run_js = _text("run.js")
    labels = re.search(r"^const LABEL = \{.*?^\};", run_js, re.MULTILINE | re.DOTALL)
    assert labels is not None
    script = (
        'const assert = require("node:assert/strict");\n'
        + labels[0] + "\nasync " + _function(run_js, "clickButton") + "\n}\n"
        + "const label = " + json.dumps(label) + ";\n"
        + """
const buttons = ["アプリに戻る", "役割\\nすべて", label, "メンバーを追加", "Premium"]
  .map((text) => ({
    innerText: text, disabled: false, clicks: 0,
    getAttribute() { return null; },
    click() { this.clicks++; },
  }));
global.document = {
  querySelectorAll(selector) { assert.equal(selector, "button, [role=button]"); return buttons; },
  querySelector() { return null; },
};
(async () => {
  global.location = { origin: "https://claude.ai", pathname: "/admin-settings/members" };
  const page = { origin: location.origin, path: location.pathname };
  const result = await clickButton(page, LABEL.membersExport, null, 1000);
  assert.deepEqual(result, {ok: true, text: label});
  assert.deepEqual(buttons.map((button) => button.clicks), [0, 0, 1, 0, 0]);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    )
    proc = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False, timeout=10,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _run_wait_for_spend_export(labels: list[str], expected: dict) -> None:
    """本番のラベルと waitForButton を node で動かし、labels のボタンが並ぶページでの戻りを確かめる。"""
    run_js = _text("run.js")
    label_table = re.search(r"^const LABEL = \{.*?^\};", run_js, re.MULTILINE | re.DOTALL)
    assert label_table is not None
    script = (
        'const assert = require("node:assert/strict");\n'
        + label_table[0] + "\nasync " + _function(run_js, "waitForButton") + "\n}\n"
        + "const labels = " + json.dumps(labels, ensure_ascii=False) + ";\n"
        + "const expected = " + json.dumps(expected, ensure_ascii=False) + ";\n"
        + """
const buttons = labels.map((text) => ({ innerText: text }));
global.document = {
  querySelectorAll(selector) { assert.equal(selector, "button, [role=button]"); return buttons; },
};
(async () => {
  global.location = { origin: "https://claude.ai", pathname: "/analytics/overview" };
  const page = { origin: location.origin, path: location.pathname };
  assert.deepEqual(await waitForButton(page, LABEL.spendExport, 600), expected);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    )
    proc = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False, timeout=10,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
@pytest.mark.parametrize("label", ["支出レポートをエクスポート", "エクスポート", "Export spend report", "Export"])
def test_spend_export_button_matches_the_new_and_old_labels(label):
    """支出レポートの入口のボタンを、新旧の表記（「エクスポート」だけの表記を含む）と前後の空白を除いて見つける。"""
    _run_wait_for_spend_export(
        ["30日\n", "費用", "ファイル操作", f" {label}\n", "すべての製品\n"], {"ok": True})


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
def test_spend_export_button_reports_the_labels_seen_when_missing():
    """表記が完全に一致しないボタンには一致せず、見つからなければ空でない表記を先頭 20 件まで返す。"""
    others = [f"ボタン{i}" for i in range(20)]
    _run_wait_for_spend_export(
        ["CSV をエクスポート", "エクスポートする", "", " \n", "\n費用 ", "Export CSV", *others],
        {"ok": False, "seen": ["CSV をエクスポート", "エクスポートする", "費用", "Export CSV", *others[:16]]},
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
def test_export_spend_waits_and_clicks_with_the_same_label():
    """exportSpend は待つ段と押す段で同じ表記を使い、見つからなければ記録を残して押さずに止める。"""
    run_js = _text("run.js")
    label_table = re.search(r"^const LABEL = \{.*?^\};", run_js, re.MULTILINE | re.DOTALL)
    assert label_table is not None
    script = (
        'const assert = require("node:assert/strict");\n'
        + label_table[0] + "\n" + _function(run_js, "expectOk") + "\n}\n"
        + "async " + _function(run_js, "exportSpend") + "\n}\n"
        + """
const WAIT = { button: 60000 };
const PAGES = { spend: "/analytics/overview" };
const EXPECTED_PAGE = { spend: { origin: "https://claude.ai", path: PAGES.spend } };
let runMode = "current";
const logs = [];
function log(message) { logs.push(message); }
async function pauseBeforeClick() {}
async function openPage() {}
async function ensureOrg() {}
function prefixFor(org, kind) { return `run/${org.dir}/${kind}`; }
// exec に渡される関数（ページの中で動く本体の代わり。呼ばれたら誤り）
async function waitForButton() { throw new Error("waitForButton runs only through exec"); }
async function clickButton() { throw new Error("clickButton runs only through exec"); }
async function spendDialog() { throw new Error("spendDialog runs only through exec"); }
const seen = ["費用", "ファイル操作"];
const range = "2026-11-01 to 2026-11-21";
let found = true;
let exported = 0;
const calls = [];
async function exec(tabId, func, args) {
  calls.push([func.name, args]);
  if (func === waitForButton) return found ? { ok: true } : { ok: false, seen };
  if (func === clickButton) return { ok: true, text: args[1] };
  if (func === spendDialog) return { ok: true, wasChecked: true, checked: true, range };
  throw new Error(`unexpected ${func.name}`);
}
async function exportWith(prefix, trigger) {
  exported++;
  assert.equal(prefix, "run/org-a/spend");
  await trigger();
  return { filename: "spend.csv" };
}
(async () => {
  // 見つかれば、待つ段と押す段で同じ表記を使ってダウンロードまで進む
  assert.deepEqual(await exportSpend(1, { dir: "org-a" }), { filename: "spend.csv", range });
  const waits = calls.filter(([name]) => name === "waitForButton");
  const clicks = calls.filter(([name]) => name === "clickButton");
  assert.deepEqual(waits.map(([, args]) => args.slice(0, 2)),
    [[EXPECTED_PAGE.spend, LABEL.spendExport]]);
  assert.deepEqual(clicks.map(([, args]) => args.slice(0, 3)),
    [[EXPECTED_PAGE.spend, LABEL.spendExport, null], [EXPECTED_PAGE.spend, LABEL.download, "dialog"]]);
  // 見つからなければ、ページのボタンの表記を記録して、押しに進まずに止める
  found = false;
  calls.length = 0;
  exported = 0;
  await assert.rejects(exportSpend(1, { dir: "org-a" }), { message: "spend report unavailable" });
  assert.deepEqual(calls.map(([name]) => name), ["waitForButton"]);
  assert.equal(exported, 0);
  assert.ok(logs.some((line) => line.startsWith("[org-a] ") && line.includes(JSON.stringify(seen))));
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    )
    proc = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=False, timeout=10,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_run_page_confirms_the_org_on_every_page():
    """組織の切替の直後だけでなく、支出レポートと Claude Code のページでも組織を確かめる。"""
    run_js = _text("run.js")
    for page in ("members", "spend", "code"):
        assert f"await openPage(tabId, PAGES.{page});\n  await ensureOrg(tabId, org, \"{page}\");" \
            in run_js
    assert 'throw new Error("organization switch not confirmed")' in run_js


def test_run_page_guards_against_other_runs():
    """同じ run_id を繰り返さず（履歴 500 件）、進行中の別の実行があれば何もしない。"""
    run_js = _text("run.js")
    assert "started.slice(-500)" in run_js
    assert "chrome.storage.session.get(\"activeRun\")" in run_js
    assert "ACTIVE_RUN_TTL_MS = 60 * 60 * 1000" in run_js
    assert "Date.now() - activeRun.started_at < ACTIVE_RUN_TTL_MS" in run_js
    assert "await releaseActiveRun(runId);" in run_js


def test_run_page_varies_the_pauses_between_operations():
    """遷移の完了から操作までと、ボタンや選択肢を押す前の待ちを、毎回一様乱数で選ぶ。

    取得の操作が一定の間隔で並ばないようにするため。遷移ごとに選んだ待ちはログに出す。
    """
    run_js = _text("run.js")
    assert "settle: [2000, 4000]," in run_js
    assert "click: [500, 1500]," in run_js
    assert "min + Math.floor(Math.random() * (max - min + 1))" in run_js
    assert "WAIT.settle" not in run_js
    navigate = _function(run_js, "navigate")
    assert "const wait = pauseMs(PAUSE.settle);" in navigate
    assert "waiting ${(wait / 1000).toFixed(1)}s" in navigate
    assert navigate.endswith("await sleep(wait);")
    # 押す前の待ちは PAUSE.click の範囲から選ぶ
    assert _function(run_js, "pauseBeforeClick") == (
        "function pauseBeforeClick() {\n  await sleep(pauseMs(PAUSE.click));")
    # Claude Code の月送りを押すのは前月モードだけなので、その前の待ちも前月モードだけ
    export_code = _function(run_js, "exportCode")
    assert 'const previous = runMode === "previous";' in export_code
    assert "if (previous) await pauseBeforeClick();" in export_code
    assert "await exec(tabId, codeMonth, [EXPECTED_PAGE.code, previous])" in export_code
    # タブ内でボタンや選択肢を押す処理（clickButton・spendDialog・codeMonth）を呼ぶ箇所には、
    # すべて直前に待ちがある
    clicks = re.findall(r"await exec\(tabId, (?:clickButton|spendDialog|codeMonth),", run_js)
    paused = re.findall(
        r"await pauseBeforeClick\(\);\n\s*(?:const \w+ = )?(?:expectOk\(\s*)?"
        r"await exec\(tabId, (?:clickButton|spendDialog|codeMonth),",
        run_js,
    )
    assert clicks
    assert len(paused) == len(clicks)
    receipt_clicks = re.findall(
        r"await (?:tryExec|exec)\(tabId, (loadMoreInvoices|clickReceiptButton),", run_js,
    )
    assert receipt_clicks == ["loadMoreInvoices", "clickReceiptButton"]
    assert (
        "await pauseBeforeClick();\n    confirmBillingOrg(tabId, org.uuid);\n"
        "    const more = await tryExec(tabId, loadMoreInvoices,"
    ) in _function(run_js, "collectInvoiceRows")
    assert (
        "await pauseBeforeClick();\n  let tracker;\n  let clickCalled = false;\n"
        "  try {\n    try {\n      await chrome.storage.session.set({ routing: { prefix } });\n"
        "      tracker = trackDownload(WAIT.download);\n      clickCalled = true;\n"
        "      log(`  receipt ${date}: clicking`);\n"
        "      const clicked = await exec(tabId, clickReceiptButton,"
    ) in _function(run_js, "downloadReceipt")


def test_check_login_does_not_wait_for_a_person():
    """ログインの確認は人の操作を待たない（ログイン画面や検証が出たらその観測のまま書く）。"""
    run_js = _text("run.js")
    check = _function(run_js, "runCheckLogin")
    for word in ("ensureApp", "openPage", "WAIT.human"):
        assert word not in check
    assert "await navigate(tabId, `${ORIGIN}/`);\n    page = await settledPageState(tabId);" \
        in check
    # API はアプリが表示されたときだけ、時間の上限を付けて読む
    assert ('if (page === "app") {\n      api = apiOutcome(await exec(tabId, fetchOrganizations, '
            "[APP_PAGE, WAIT.api]));") in check
    # 途中の失敗も観測として session.json に書く
    assert "} catch (e) {\n    api = { ok: false, status: null, reason: errorText(e) };" in check
    assert check.rstrip().endswith(
        'await saveJson("session.json", await sessionRecord(page, api));\n'
        "  setStatus(`${runId}: 確認が終わりました（結果はコマンドに表示されます）`);")
    # ページの状態は 1 秒ごとに上限（WAIT.loginState）まで見て、アプリかログイン画面で打ち切る
    settled = _function(run_js, "settledPageState")
    assert "const deadline = Date.now() + WAIT.loginState;" in settled
    assert 'if (last === "app" || last === "login") return last;' in settled
    assert ('if (Date.now() >= deadline) return last === "challenge" ? "challenge" : "unknown";'
            in settled)
    assert "await sleep(1000);" in settled
    for word in ("ensureApp", "WAIT.human", "setStatus"):
        assert word not in settled
    assert "loginState: 20000," in run_js
    assert "api: 10000," in run_js
    # 進行中の実行の記録（activeRun）は session.json を書き終えてから外す
    main = _function(run_js, "main")
    assert main.index('else if (spec.action === "check-login") await runCheckLogin(tab.id);') \
        < main.index("await releaseActiveRun(runId);")


def test_session_cookie_is_read_for_its_expiry_only():
    """セッションの Cookie は期限だけを見る（値は書き出さない・ログにも出さない）。"""
    run_js = _text("run.js")
    cookie = _function(run_js, "sessionCookie")
    assert 'chrome.cookies.getAll({ domain: "claude.ai", name: SESSION_COOKIE })' in cookie
    assert "new Date(Math.min(...expiries) * 1000).toISOString()" in cookie
    assert ".value" not in run_js
    # Cookie を書き換えるのは組織の切替と、再ログインの前の削除だけ
    assert run_js.count("chrome.cookies.set(") == 1
    assert "chrome.cookies.set(" in _function(run_js, "setOrgCookie")
    assert run_js.count("chrome.cookies.remove(") == 2
    # session.json に組織の名前や UUID を書かない（API は件数だけ）
    outcome = _function(run_js, "apiOutcome")
    assert "organizations: res.orgs.length" in outcome
    assert "res.orgs.map" not in outcome and "uuid" not in outcome


def test_export_writes_the_session_before_the_manifest():
    """取得の最後に session.json を manifest.json より前に書き、その失敗で取得を落とさない。"""
    run_export = _function(_text("run.js"), "runExport")
    session = 'await saveJson("session.json", await sessionRecord(null, null));'
    assert run_export.index(session) < run_export.index('await saveJson("manifest.json", {')
    assert ("  try {\n    " + session + "\n  } catch (e) {\n"
            "    log(`session.json not saved: ${errorText(e)}`);\n  }\n") in run_export
    assert "fetchOrganizations" not in run_export


def test_fetch_organizations_has_a_time_limit():
    """API の読み取りに時間の上限を付け、呼び出し側が WAIT.api を渡す（タブ内では外側を参照しない）。"""
    run_js = _text("run.js")
    fetch_orgs = _function(run_js, "fetchOrganizations")
    assert fetch_orgs.startswith("function fetchOrganizations({ origin, path }, timeoutMs) {")
    assert "signal: AbortSignal.timeout(timeoutMs)," in fetch_orgs
    assert "WAIT" not in fetch_orgs
    # 応答のヘッダが届いた後に本文の読み取りで失敗しても、受け取った status を残す
    assert "let status = null;\n  try {" in fetch_orgs
    assert ("status = res.status;\n    if (!res.ok) return { ok: false, status, reason: `HTTP ${status}` };"
            in fetch_orgs)
    assert ("} catch (e) {\n    if (wrongPage()) return unexpected;\n"
            "    return { ok: false, status, reason:") in fetch_orgs
    after_page_check = fetch_orgs.split("if (wrongPage()) return unexpected;", 1)[1]
    assert "status: null" not in after_page_check and "status: res.status" not in after_page_check
    # 組織一覧とログインの確認の両方が同じ上限を渡す
    assert run_js.count("exec(tabId, fetchOrganizations, [APP_PAGE, WAIT.api])") == 2
    assert "exec(tabId, fetchOrganizations)" not in run_js


def test_login_removes_only_the_session_cookies():
    """再ログインは名前が sessionKey で始まる Cookie だけを消してログイン画面を開き、何も書かない。"""
    run_js = _text("run.js")
    login = _function(run_js, "runLogin")
    assert 'const cookies = await chrome.cookies.getAll({ domain: "claude.ai" });' in login
    assert re.search(
        r"for \(const cookie of cookies\.filter\(\(c\) => c\.name\.startsWith\(SESSION_COOKIE\)\)\) \{\n"
        r"\s*if \(await chrome\.cookies\.remove\(\{ url: \"https://claude\.ai\" \+ cookie\.path, "
        r"name: cookie\.name \}\)\) removed\+\+;\n\s*\}",
        login,
    )
    assert login.count("chrome.cookies.remove(") == 1
    assert "await chrome.tabs.update(tabId, { url: LOGIN_URL });" in login
    assert login.index("chrome.cookies.remove(") < login.index("url: LOGIN_URL")
    for word in ("saveJson", "lastActiveOrg", "ensureApp", "WAIT.human"):
        assert word not in login
    # 進行中の実行の記録（activeRun）による拒否と登録の対象にしない（ログイン待ちで止まった
    # 取得が同じ Chrome に残っていても再ログインできる）。同じ run_id の再実行は claimRun で防ぐ
    main = _function(run_js, "main")
    assert 'const isLogin = spec.action === "login";' in main
    assert "const other = isLogin ? null : await otherActiveRun(spec.run_id);" in main
    assert "if (!isLogin) await chrome.storage.session.set({ activeRun:" in main
    assert "if (!isLogin) await releaseActiveRun(runId);" in main
    assert main.index("if (!(await claimRun(spec.run_id)))") \
        < main.index("else if (isLogin) await runLogin(tab.id);")


def test_login_waits_for_the_button_before_removing_cookies():
    """再ログインは開始済みの記録を付けた後、作業タブを作る前にボタンの操作を待つ。"""
    run_js = _text("run.js")
    main = _function(run_js, "main")
    confirmation = "if (isLogin) await confirmLogin();"
    assert confirmation in main
    assert main.index("if (!(await claimRun(spec.run_id)))") < main.index(confirmation)
    assert main.index(confirmation) < main.index("chrome.tabs.create(")
    for name in ("runLogin", "confirmLogin"):
        assert main.count(f"{name}(") == 1
        assert run_js.count(f"{name}(") == 2  # 定義と main からの呼び出し
    assert '<button id="confirm" type="button" hidden>ログインし直す</button>' in _text("run.html")
    assert "chrome.cookies" not in _function(run_js, "confirmLogin")


@pytest.mark.skipif(shutil.which("node") is None, reason="node が無い環境では動作モックを検査しない")
def test_login_confirmation_with_real_extension_script():
    """本番スクリプトでクリック前後の動作と埋め込み・開始済みの拒否を検査する。"""
    proc = subprocess.run(
        ["node", str(Path(__file__).with_name("browser_extension_login.cjs")), str(EXT)],
        capture_output=True, text=True, check=False, timeout=15,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(json.loads(proc.stdout)["passed"]) == 3
