// 実行ページ。URL のフラグメントに載った実行内容（spec）に従って管理画面と領収書のページを
// 操作し、結果を staging（Chrome の既定のダウンロード先）の <run_id>/ へ書き出す。
//
//   取得          {run_id, mode: "current"|"previous", orgs: [{uuid, dir, kinds: ["members","spend","code"]}]}
//   領収書の取得  {run_id, action: "receipts", from, to, orgs: [{uuid, dir}]}
//   組織一覧      {run_id, action: "list-orgs"}
//   ログインの確認 {run_id, action: "check-login"}
//   再ログイン    {run_id, action: "login"}
//
// staging に書くもの（CSV と PDF は background.js が routing に従って振り分け、JSON は保存先を直接指定）:
//   <run_id>/<dir>/<kind_dir>/<元のファイル名>   ダウンロードした CSV
//   <run_id>/<dir>/receipts/<元のファイル名>     ダウンロードした領収書
//   <run_id>/progress.json                       各手順の後に上書きする途中経過（status: "running"）
//   <run_id>/session.json                        ログインセッションの観測（ログインの確認と、取得の最後）
//   <run_id>/manifest.json                       最後に書く結果（コマンドはこれを待つ）
//   <run_id>/orgs.json                           組織一覧のとき
//
// claude.ai で押すのは CSV の取得（エクスポート・支出レポートの期間の選択とダウンロード・
// Claude Code の月送り）と、請求書の表の「さらに読み込む」だけ。領収書のページで押すのは
// 「領収書をダウンロード」だけ。スクリプトを実行するのは claude.ai と領収書のページに限り、
// PDF を配るホストとの通信はブラウザが行う。Cookie を書き換えるのは組織の切替（lastActiveOrg）
// と、再ログインで人が実行ページのボタンを押したときのセッションの Cookie の削除だけ。
// セッションの Cookie は期限だけを見る（値はファイルにもログにも出さない）。

const ORIGIN = "https://claude.ai";
const CSV_DOWNLOAD_SOURCE = `blob:${ORIGIN}/`;
const KINDS = ["members", "spend", "code"];
const KIND_DIRS = { members: "members", spend: "spend", code: "code-analytics" };
const PAGES = {
  members: `${ORIGIN}/admin-settings/members`,
  spend: `${ORIGIN}/analytics/overview`,
  code: `${ORIGIN}/analytics/claude-code`,
  billing: `${ORIGIN}/admin-settings/billing`,
};
// ページの中の処理へ渡す確認条件。Chrome は引数のオブジェクトから値が null のキーを除く。
// ログイン状態と組織一覧の確認は、path が文字列でなければパスを問わない
const APP_PAGE = { origin: ORIGIN, path: null };
const EXPECTED_PAGE = Object.fromEntries(
  Object.entries(PAGES).map(([name, url]) => [name, { origin: ORIGIN, path: url.slice(ORIGIN.length) }]),
);
const MODE_TEXT = { current: "当月", previous: "前月" };
// 取得のほかに受け付ける実行内容の action
const ACTIONS = ["list-orgs", "check-login", "login"];
const RECEIPTS_ACTION = "receipts";
const RECEIPTS_DIR = "receipts";
const RECEIPT_REASONS = new Set([
  "organization switch not confirmed",
  "sign-in or security verification not completed within 10 minutes",
  "other organization seen",
  "unexpected page",
  "page not readable",
  "invoice table not found",
  "multiple invoice tables",
  "invoice table did not settle",
  "invoice section not found",
  "unexpected button in invoice section",
  "row date not readable",
  "load more button not clickable",
  "load more did not add rows",
  "load more limit reached",
  "invoice link not found",
  "multiple invoice links",
  "invoice page not opened",
  "invoice page has a form",
  "receipt button not found",
  "receipt button not clickable",
  "click outcome unknown",
  "download did not start",
  "download did not finish",
  "download interrupted",
  "download not confirmed",
  "download saved to an unexpected place",
  "unexpected file name",
  "download size unknown",
  "duplicate file name",
  "not processed",
  "internal error",
]);
const RECEIPT_ABORT_REASONS = new Set([
  "click outcome unknown",
  "download did not start",
  "download did not finish",
  "download interrupted",
  "download not confirmed",
  "download saved to an unexpected place",
]);
// ログインセッションの Cookie の名前（期限を見るのはこの名前のもの。再ログインの前には、
// 名前がこれで始まる写しも含めて消す）
const SESSION_COOKIE = "sessionKey";
// 再ログインで開くページ
const LOGIN_URL = "https://claude.ai/login";

// ボタンと選択肢の名前（日本語と英語を併記した正規表現）
const LABEL = {
  membersExport: "CSV\\s*をエクスポート|Export\\s*CSV",  // 「CSV をエクスポート」と空白が入ることがある
  spendExport: "^(?:支出レポートをエクスポート|エクスポート|Export spend report|Export)$",  // 入口は「エクスポート」とだけ書かれることがある
  monthToDate: "^(?:今月|月累計|Month to date)(?:\\s|$)",
  lastMonth: "^(?:先月|Last month)(?:\\s|$)",
  download: "^(?:ダウンロード|Download)$",
  codeExport: "エクスポート|Export",
};

// 待ち時間の上限（ミリ秒）
const WAIT = {
  pageLoad: 60000,       // 遷移の完了（status complete）
  human: 10 * 60000,     // ログイン・外部セキュリティ検証を人が済ませるまで
  orgConfirm: 15000,     // 組織の切替の確認
  button: 60000,         // ボタンが現れて有効になるまで
  exec: 180000,          // 実行ページが作業タブの応答を待つ上限
  download: 120000,      // ダウンロードの完了
  savedFile: 30000,      // progress.json・manifest.json・orgs.json・session.json の保存
  loginState: 20000,     // ログインの確認で、ページの状態（アプリかログイン画面）が定まるまで
  api: 10000,            // API（/api/organizations）の読み取り
  receiptTable: 60000,   // 請求書の表が落ち着くまで
  receiptMore: 30000,    // 続きを読み込んで行が増えるまで
  receiptButton: 30000,  // 領収書のボタンが現れるまで
};
const RECEIPT_MORE_LIMIT = 50;
// 操作の前に置く待ち（ミリ秒）。毎回この範囲の一様乱数で選び、取得の操作が一定の間隔で
// 並ばないようにする
const PAUSE = {
  settle: [2000, 4000],  // 遷移の完了から操作までの間
  click: [500, 1500],    // ボタンや選択肢を押す前
};

const logLines = [];
const logEl = document.getElementById("log");
const statusEl = document.getElementById("status");
const confirmEl = document.getElementById("confirm");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// PAUSE の範囲 [最小, 最大] から待ち時間（ミリ秒）を選ぶ
const pauseMs = ([min, max]) => min + Math.floor(Math.random() * (max - min + 1));
const errorText = (e) => String(e && e.message ? e.message : e);
const basename = (path) => String(path || "").split(/[\\/]/).pop();

// 操作で判定した理由と、ブラウザなどが投げた例外を区別する
class OperationFailure extends Error {}

let runId = null;
let runMode = null;
let receiptsRun = false;
const results = [];

function log(msg) {
  const line = `${new Date().toISOString().slice(11, 19)} ${msg}`;
  logLines.push(line);
  logEl.textContent += line + "\n";
  console.log(line);
}

function setStatus(text, attention = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("attention", attention);
}

// ---- 実行内容の検査（staging の外を指す名前や想定外の形を受け付けない） ----

function isPlainName(s) {
  return typeof s === "string" && /^[A-Za-z0-9._-]+$/.test(s) && s !== "." && s !== "..";
}

function isDir(s) {
  if (typeof s !== "string") return false;
  const parts = s.split("/");
  return parts.length <= 2 && parts.every((p) => p !== "" && p !== "." && p !== ".." && !/[\\:\x00]/.test(p));
}

function receiptDate(s) {
  if (typeof s !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(s) || s.startsWith("0000")) return null;
  const date = new Date(`${s}T00:00:00Z`);
  return Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== s ? null : date;
}

function receiptSpecProblem(spec) {
  const from = receiptDate(spec.from);
  if (!from) return "from";
  const to = receiptDate(spec.to);
  if (!to) return "to";
  if (spec.from !== spec.to) {
    const next = new Date(to.getTime());
    next.setUTCDate(next.getUTCDate() + 1);
    if (from.getUTCDate() !== 1 || spec.from.slice(0, 7) !== spec.to.slice(0, 7) || next.getUTCDate() !== 1) return "to";
  }
  if (!Array.isArray(spec.orgs) || spec.orgs.length === 0) return "orgs";
  const dirs = new Set();
  for (const org of spec.orgs) {
    if (!org || typeof org !== "object" || Array.isArray(org) || typeof org.uuid !== "string" ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(org.uuid)) return "orgs[].uuid";
    if (!isDir(org.dir)) return "orgs[].dir";
    const dir = org.dir.normalize("NFC").toLowerCase();
    if (dirs.has(dir)) return "orgs[].dir";
    dirs.add(dir);
  }
  return null;
}

function specProblem(spec) {
  if (!spec || typeof spec !== "object") return "not an object";
  if (!isPlainName(spec.run_id)) return "run_id";
  if (ACTIONS.includes(spec.action)) return null;
  if (spec.action === RECEIPTS_ACTION) return receiptSpecProblem(spec);
  if (spec.action !== undefined) return "action";
  if (!["current", "previous"].includes(spec.mode)) return "mode";
  if (!Array.isArray(spec.orgs) || spec.orgs.length === 0) return "orgs";
  for (const org of spec.orgs) {
    if (!org || typeof org.uuid !== "string" || !/^[0-9a-f-]{36}$/.test(org.uuid)) return "orgs[].uuid";
    if (!isDir(org.dir)) return "orgs[].dir";
    if (!Array.isArray(org.kinds) || org.kinds.length === 0 || !org.kinds.every((k) => KINDS.includes(k))) {
      return "orgs[].kinds";
    }
  }
  return null;
}

// 同じ run_id を 2 度実行しない（タブの再読み込みや、前回のタブが復元されたときに
// 取得をやり直さないため）
async function claimRun(id) {
  const { started = [] } = await chrome.storage.local.get("started");
  if (started.includes(id)) return false;
  started.push(id);
  await chrome.storage.local.set({ started: started.slice(-500) });
  return true;
}

// 同じブラウザで進行中の別の実行（chrome.storage.session の activeRun）。最後の更新から
// 1 時間を超えた記録は、結果を保存できずに残ったものとみなして無視する
const ACTIVE_RUN_TTL_MS = 60 * 60 * 1000;

async function otherActiveRun(id) {
  const { activeRun } = await chrome.storage.session.get("activeRun");
  if (!activeRun || activeRun.run_id === id) return null;
  if (!(Date.now() - activeRun.started_at < ACTIVE_RUN_TTL_MS)) return null;
  return activeRun.run_id;
}

async function releaseActiveRun(id) {
  const { activeRun } = await chrome.storage.session.get("activeRun");
  if (activeRun && activeRun.run_id === id) await chrome.storage.session.remove("activeRun");
}

async function refreshActiveRun() {
  try {
    const { activeRun } = await chrome.storage.session.get("activeRun");
    if (activeRun?.run_id === runId) {
      await chrome.storage.session.set({ activeRun: { ...activeRun, started_at: Date.now() } });
    }
  } catch (e) {
    log("activeRun not updated");
  }
}

// ---- タブ内で実行する関数（直列化されて渡るので外側の変数を参照しない） ----

function pageState({ origin, path }) {
  if (location.origin !== origin || (typeof path === "string" && location.pathname !== path)) return { state: "other" };
  const t = document.title;
  if (document.querySelector("#challenge-running, #cf-chl-widget, iframe[src*='challenges.cloudflare.com']") || /moment|セキュリティ検証/.test(t)) {
    return { state: "challenge", title: t };
  }
  if (location.pathname.startsWith("/login") || location.pathname.startsWith("/magic-link")) {
    return { state: "login", title: t };
  }
  return { state: "app", title: t, path: location.pathname };
}

// ボタンが現れるまで待つ。現れなければ、ページにあったボタンの表記（先頭の 20 件）を返す
// （画面の表記が変わったときに、実行の記録から新しい表記を見つけられるようにする）
async function waitForButton({ origin, path }, pattern, timeoutMs) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const re = new RegExp(pattern);
  const deadline = Date.now() + timeoutMs;
  let seen = [];
  while (Date.now() < deadline) {
    const buttons = [...document.querySelectorAll("button, [role=button]")];
    if (buttons.some((e) => re.test(e.innerText.trim()))) return { ok: true };
    seen = buttons.map((e) => e.innerText.trim()).filter(Boolean).slice(0, 20);
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  return { ok: false, seen };
}

// ボタンが現れて有効になるまで待ってから押す（データの読み込み中は無効のことがある）
async function clickButton({ origin, path }, pattern, scope, timeoutMs) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const re = new RegExp(pattern);
  const deadline = Date.now() + timeoutMs;
  let b = null;
  let seen = [];
  while (Date.now() < deadline) {
    const root = scope === "dialog" ? document.querySelector("[role=dialog]") : document;
    if (root) {
      const buttons = [...root.querySelectorAll("button, [role=button]")];
      seen = buttons.map((e) => e.innerText.trim()).filter(Boolean).slice(0, 20);
      b = buttons.find((e) => re.test(e.innerText.trim()));
      if (b && !b.disabled && b.getAttribute("aria-disabled") !== "true") break;
    }
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  if (!b) {
    const noDialog = scope === "dialog" && !document.querySelector("[role=dialog]");
    return { ok: false, reason: noDialog ? "dialog not shown" : `button not found (${pattern})`, seen };
  }
  const disabled = !!b.disabled || b.getAttribute("aria-disabled") === "true";
  if (disabled) return { ok: false, reason: `button stayed disabled (${pattern})` };
  b.click();
  return { ok: true, text: b.innerText.trim() };
}

// 支出レポートのダイアログで期間を選び、表示された日付範囲を返す。alwaysClick でなければ、
// 既に選ばれている選択肢は押さない
async function spendDialog({ origin, path }, radioPattern, alwaysClick) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  const deadline = Date.now() + 10000;
  let dlg = null;
  while (Date.now() < deadline && !(dlg = document.querySelector("[role=dialog]"))) {
    await pause(300);
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  if (!dlg) return { ok: false, reason: "spend report dialog not shown" };
  const re = new RegExp(radioPattern);
  const radios = [...dlg.querySelectorAll("[role=radio]")];
  const radio = radios.find((e) => re.test(e.innerText.trim()));
  if (!radio) return { ok: false, reason: "period option not found", options: radios.map((e) => e.innerText.trim()) };
  const isChecked = (e) => e.getAttribute("aria-checked") === "true" || e.getAttribute("data-state") === "checked";
  const wasChecked = isChecked(radio);
  if (alwaysClick || !wasChecked) {
    radio.click();
    await pause(800);
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  const m = dlg.innerText.match(/\d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}/);
  return { ok: true, wasChecked, checked: isChecked(radio), range: m ? m[0] : null };
}

// Claude Code の表示月。clickPrev なら月送り（「<」）を 1 回押し、表示が変わったことを確かめる
async function codeMonth({ origin, path }, clickPrev) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  const labelRe = /^\d{4}年\d{1,2}月$|^[A-Z][a-z]+ \d{4}$/;
  const find = () => [...document.querySelectorAll("button")].find((b) => labelRe.test(b.innerText.trim()));
  let deadline = Date.now() + 60000;
  let label = null;
  while (Date.now() < deadline && !(label = find())) {
    await pause(500);
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  if (!label) return { ok: false, reason: "month label not found" };
  const before = label.innerText.trim();
  if (!clickPrev) return { ok: true, label: before };
  // 月送りのボタンは表示月のボタンと同じグループの先頭
  const group = label.parentElement && label.parentElement.parentElement;
  const prev = group ? group.querySelector("button") : null;
  if (!prev || prev === label) return { ok: false, reason: "previous-month button not found", before };
  prev.click();
  deadline = Date.now() + 10000;
  let after = before;
  while (Date.now() < deadline) {
    await pause(500);
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
    const now = find();
    after = now ? now.innerText.trim() : null;
    if (after && after !== before) return { ok: true, before, label: after };
  }
  return { ok: false, reason: "month label did not change", before, label: after };
}

// Claude Code のページは表の描画に数秒かかる。行の数が 3 秒変わらなくなるまで待つ
async function waitForCodeData({ origin, path }) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const deadline = Date.now() + 60000;
  let last = -1;
  let stableSince = 0;
  while (Date.now() < deadline) {
    const rows = document.querySelectorAll("table tbody tr").length;
    if (rows > 0 && rows === last) {
      if (Date.now() - stableSince >= 3000) return { ok: true, rows };
    } else {
      last = rows;
      stableSince = Date.now();
    }
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
  return { ok: last > 0, rows: last, note: "row count still changing at 60s" };
}

// 参加している組織の一覧（読み取りだけ）。timeoutMs で応答の本文まで読み終えなければ打ち切る。
// status は HTTP のステータス（応答が無ければ null）
async function fetchOrganizations({ origin, path }, timeoutMs) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  const unexpected = { ok: false, status: null, reason: "unexpected page" };
  if (wrongPage()) return unexpected;
  // 応答のヘッダが届いた後に本文の読み取りで失敗しても、受け取った status は残す
  let status = null;
  try {
    const res = await fetch("/api/organizations", {
      credentials: "include",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (wrongPage()) return unexpected;
    status = res.status;
    if (!res.ok) return { ok: false, status, reason: `HTTP ${status}` };
    const data = await res.json();
    if (wrongPage()) return unexpected;
    if (!Array.isArray(data)) return { ok: false, status, reason: "unexpected response" };
    const pick = (o, key) => (o && o[key] !== undefined ? o[key] : null);
    return {
      ok: true,
      status,
      orgs: data.map((o) => ({
        uuid: pick(o, "uuid"),
        name: pick(o, "name"),
        rate_limit_tier: pick(o, "rate_limit_tier"),
        plan: pick(o, "plan_display_name"),
      })),
    };
  } catch (e) {
    if (wrongPage()) return unexpected;
    return { ok: false, status, reason: String(e && e.message ? e.message : e) };
  }
}

// 請求書の表と区画が落ち着いてから、日付とリンクを行ごとの組として読む
async function readInvoiceTable({ origin, path }, timeoutMs) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const text = (e) => (typeof e.innerText === "string" ? e.innerText : "").replace(/\s+/g, " ").trim();
  const links = (row) => [...row.querySelectorAll("a")].map((a) => a.href)
    .filter((href) => typeof href === "string" && href.startsWith("https://invoice.stripe.com/i/"));
  const isMore = (e) => ["さらに読み込む", "Load more"].includes(text(e));
  const months = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
  ];
  const dateText = (s) => {
    let year, month, day;
    const japanese = s.match(/^([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日$/);
    if (japanese) {
      [, year, month, day] = japanese;
    } else {
      const english = s.toLowerCase().match(/^([a-z]+) ([0-9]{1,2}), ([0-9]{4})$/);
      if (!english) return null;
      [, month, day, year] = english;
      month = months.findIndex((name) => month === name || month === name.slice(0, 3)) + 1;
    }
    const iso = `${year}-${String(month).padStart(2, "0")}-${day.padStart(2, "0")}`;
    const date = new Date(`${iso}T00:00:00Z`);
    return year !== "0000" && !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === iso ? iso : null;
  };
  const readRows = (rows, more) => {
    const result = [];
    for (const row of rows) {
      const date = [...row.querySelectorAll("td, th")]
        .filter((cell) => cell.parentElement === row)
        .map((cell) => dateText(text(cell))).find(Boolean);
      if (!date) return { ok: false, reason: "row date not readable" };
      result.push({ date, links: links(row) });
    }
    return { ok: true, rows: result, more };
  };
  const deadline = Date.now() + timeoutMs;
  let counts = null;
  let stableSince = 0;
  let noButtonSince = null;
  for (;;) {
    const tables = [...document.querySelectorAll("table")]
      .map((table) => ({ table, rows: [...table.querySelectorAll("tbody tr")] }))
      .filter(({ rows }) => rows.some((row) => links(row).length > 0));
    const now = Date.now();
    if (now >= deadline) {
      const reason = tables.length === 0 ? "invoice table not found"
        : tables.length > 1 ? "multiple invoice tables" : "invoice table did not settle";
      return { ok: false, reason };
    }
    const current = tables.map(({ rows }) => rows.length).join(",");
    if (current !== counts) {
      counts = current;
      stableSince = now;
      noButtonSince = null;
    } else if (tables.length && now - stableSince >= 3000) {
      if (tables.length > 1) return { ok: false, reason: "multiple invoice tables" };
      const { table, rows } = tables[0];
      let section = null;
      for (let e = table.parentElement; e; e = e.parentElement) {
        if (e.querySelectorAll("h1, h2, h3, h4, h5, h6, [role~=heading]").length === 1) section = e;
        if (e === document.body) break;
      }
      if (!section) return { ok: false, reason: "invoice section not found" };
      if ([...section.querySelectorAll("button, [role~=button]")].some((e) => !isMore(e))) {
        return { ok: false, reason: "unexpected button in invoice section" };
      }
      if ([...section.querySelectorAll("button, [role~=button], a")].some(isMore)) return readRows(rows, true);
      // 表が安定してから、続きのボタンが遅れて現れるのを待つ
      noButtonSince ??= now;
      if (now - noButtonSince >= 3000) return readRows(rows, false);
    }
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
}

// 区画とボタンを読み直し、安全に押せるときだけ表の続きを読み込む
async function loadMoreInvoices({ origin, path }, timeoutMs) {
  const wrongPage = () => location.origin !== origin || (typeof path === "string" && location.pathname !== path);
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const invoiceTables = () => [...document.querySelectorAll("table")]
    .map((table) => ({ table, rows: [...table.querySelectorAll("tbody tr")] }))
    .filter(({ rows }) => rows.some((row) => [...row.querySelectorAll("a")]
      .some((a) => typeof a.href === "string" && a.href.startsWith("https://invoice.stripe.com/i/"))));
  const tables = invoiceTables();
  if (!tables.length) return { ok: false, reason: "invoice table not found" };
  if (tables.length > 1) return { ok: false, reason: "multiple invoice tables" };
  const { table, rows } = tables[0];
  let section = null;
  for (let e = table.parentElement; e; e = e.parentElement) {
    if (e.querySelectorAll("h1, h2, h3, h4, h5, h6, [role~=heading]").length === 1) section = e;
    if (e === document.body) break;
  }
  if (!section) return { ok: false, reason: "invoice section not found" };
  const text = (e) => (typeof e.innerText === "string" ? e.innerText : "").replace(/\s+/g, " ").trim();
  const isMore = (e) => ["さらに読み込む", "Load more"].includes(text(e));
  if ([...section.querySelectorAll("button, [role~=button]")].some((e) => !isMore(e))) {
    return { ok: false, reason: "unexpected button in invoice section" };
  }
  const buttons = [...section.querySelectorAll("button, [role~=button], a")].filter(isMore);
  const [button] = buttons;
  const unavailable = { ok: false, reason: "load more button not clickable" };
  if (buttons.length !== 1 || button.tagName !== "BUTTON" || button.form !== null ||
      button.matches(":disabled") || button.getAttribute("aria-disabled") === "true" ||
      getComputedStyle(button).visibility !== "visible") return unavailable;
  const { width, height } = button.getBoundingClientRect();
  if (!(width > 0 && height > 0)) return unavailable;
  const count = rows.length;
  button.click();
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
    const next = invoiceTables();
    if (next.length === 1 && next[0].rows.length > count) return { ok: true };
  }
  return { ok: false, reason: "load more did not add rows" };
}

async function waitForReceiptButton(url, timeoutMs) {
  const wrongPage = () => location.href !== url || location.href.includes("#");
  if (wrongPage()) return { ok: false, reason: "unexpected page" };
  const text = (e) => (typeof e.innerText === "string" ? e.innerText : "").replace(/\s+/g, " ").trim();
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const found = [...document.querySelectorAll("button, [role~=button], a")].some(
      (e) => ["領収書をダウンロード", "Download receipt"].includes(text(e)),
    );
    if (found || Date.now() >= deadline) {
      if (document.querySelectorAll("form, input, select, textarea").length) {
        return { ok: false, reason: "invoice page has a form" };
      }
      return found ? { ok: true } : { ok: false, reason: "receipt button not found" };
    }
    await new Promise((r) => setTimeout(r, 500));
    if (wrongPage()) return { ok: false, reason: "unexpected page" };
  }
}

function clickReceiptButton(url) {
  if (location.href !== url || location.href.includes("#")) return { ok: false, reason: "unexpected page" };
  if (document.querySelectorAll("form, input, select, textarea").length) {
    return { ok: false, reason: "invoice page has a form" };
  }
  const text = (e) => (typeof e.innerText === "string" ? e.innerText : "").replace(/\s+/g, " ").trim();
  const buttons = [...document.querySelectorAll("button, [role~=button], a")].filter(
    (e) => ["領収書をダウンロード", "Download receipt"].includes(text(e)),
  );
  const [button] = buttons;
  const unavailable = { ok: false, reason: "receipt button not clickable" };
  if (buttons.length !== 1 || button.tagName !== "BUTTON" || button.form !== null ||
      button.matches(":disabled") || button.getAttribute("aria-disabled") === "true" ||
      getComputedStyle(button).visibility !== "visible") return unavailable;
  const { width, height } = button.getBoundingClientRect();
  if (!(width > 0 && height > 0)) return unavailable;
  button.click();
  return { ok: true };
}

// ---- 実行ページ側のヘルパ ----

async function exec(tabId, func, args = []) {
  let timer;
  const timeout = new Promise((resolve, reject) => {
    timer = setTimeout(() => {
      log(`  no response from the work tab (${func.name})`);
      reject(Object.assign(new Error("page did not respond"), { pageResponseTimeout: true }));
    }, WAIT.exec);
  });
  try {
    const res = await Promise.race([
      chrome.scripting.executeScript({ target: { tabId }, func, args }), timeout,
    ]);
    return res && res[0] ? res[0].result : undefined;
  } finally {
    clearTimeout(timer);
  }
}

// 遷移の途中などで実行できなければ undefined（待ち合わせの見回りに使う）
async function tryExec(tabId, func, args = []) {
  try {
    return await exec(tabId, func, args);
  } catch (e) {
    return undefined;
  }
}

// 組織の切替。claude.ai は Cookie の lastActiveOrg で表示する組織を決める
async function setOrgCookie(uuid) {
  const existing = await chrome.cookies.getAll({ domain: "claude.ai", name: "lastActiveOrg" });
  for (const c of existing) {
    await chrome.cookies.remove({ url: "https://claude.ai" + c.path, name: c.name });
  }
  await chrome.cookies.set({
    url: "https://claude.ai/",
    name: "lastActiveOrg",
    value: uuid,
    domain: ".claude.ai",
    path: "/",
    secure: true,
    sameSite: "lax",
    expirationDate: Math.floor(Date.now() / 1000) + 365 * 86400,
  });
}

// タブごとに、ページが呼んだ組織の API の UUID を時系列で記録する（前のページの残りの
// 通信が混ざるため、順序で判定する）
const seenOrgs = new Map();
chrome.webRequest.onBeforeRequest.addListener(
  (d) => {
    const m = d.url.match(/\/api\/organizations\/([0-9a-f-]{36})/);
    if (m) {
      if (!seenOrgs.has(d.tabId)) seenOrgs.set(d.tabId, []);
      seenOrgs.get(d.tabId).push(m[1]);
    }
  },
  { urls: ["https://claude.ai/api/organizations/*"] },
);
// 請求の通信は、組織の切替の確認に使う履歴とは別に記録する
const seenBillingOrgs = new Map();
chrome.webRequest.onBeforeRequest.addListener(
  (d) => {
    const m = d.url.match(/\/api\/stripe\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\//);
    if (m) {
      if (!seenBillingOrgs.has(d.tabId)) seenBillingOrgs.set(d.tabId, new Set());
      seenBillingOrgs.get(d.tabId).add(m[1]);
    }
  },
  { urls: ["https://claude.ai/api/stripe/*"] },
);

// 直近 3 件（3 件に満たなければ観測した全件）の API 呼び出しが対象の組織に揃うまで待つ
async function confirmActiveOrg(tabId, uuid) {
  const deadline = Date.now() + WAIT.orgConfirm;
  while (Date.now() < deadline) {
    const seq = seenOrgs.get(tabId) || [];
    const tail = seq.slice(-3);
    if (tail.length >= 1 && tail.every((u) => u === uuid)) return { ok: true, seen: [...new Set(seq)] };
    await sleep(1000);
  }
  return { ok: false, seen: [...new Set(seenOrgs.get(tabId) || [])] };
}

async function navigate(tabId, url) {
  seenOrgs.delete(tabId);
  seenBillingOrgs.delete(tabId);
  const loaded = new Promise((resolve) => {
    const timer = setTimeout(() => { chrome.tabs.onUpdated.removeListener(listener); resolve(); }, WAIT.pageLoad);
    const listener = (id, info) => {
      if (id === tabId && info.status === "complete") {
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
  });
  await chrome.tabs.update(tabId, { url });
  await loaded;
  const wait = pauseMs(PAUSE.settle);
  log(`  opened ${new URL(url).pathname}; waiting ${(wait / 1000).toFixed(1)}s`);
  await sleep(wait);
}

async function replaceWorkTab(tabId) {
  seenOrgs.delete(tabId);
  seenBillingOrgs.delete(tabId);
  await chrome.tabs.remove(tabId).catch(() => {});
  const tab = await chrome.tabs.create({ url: "about:blank", active: true });
  log("  work tab replaced");
  return tab.id;
}

// ボタンや選択肢を押す前の短い待ち。タブ内でボタンを探して押す処理を呼ぶ手前に置く
// （探してから押すまでの間は空けない）
async function pauseBeforeClick() {
  await sleep(pauseMs(PAUSE.click));
}

// ログインと外部セキュリティ検証は人に任せ、管理画面の状態になるまで待つ（自動化・回避はしない）
async function ensureApp(tabId, url) {
  const deadline = Date.now() + WAIT.human;
  const before = statusEl.textContent;
  let notified = false;
  while (Date.now() < deadline) {
    const st = await tryExec(tabId, pageState, [APP_PAGE]);
    if (st && st.state === "app") {
      if (notified) {
        log("human action done");
        setStatus(before);
      }
      return st;
    }
    if (!notified && st) {
      log(receiptsRun || st.state === "other"
        ? `human action needed: ${st.state}`
        : `human action needed: ${st.state} (${st.title})`);
      setStatus("要操作: ブラウザで操作してください（ログイン・セキュリティ検証）", true);
      notified = true;
    }
    await sleep(3000);
    if (st && st.state === "login") {
      // ログインが済んだら目的のページへ戻す
      const now = await tryExec(tabId, pageState, [APP_PAGE]);
      if (now && now.state === "app" && !now.path.startsWith(new URL(url).pathname)) await navigate(tabId, url);
    }
  }
  throw new OperationFailure("sign-in or security verification not completed within 10 minutes");
}

async function openPage(tabId, url) {
  await navigate(tabId, url);
  await ensureApp(tabId, url);
}

function matchesDownloadSource(item, { source, since }, startTime) {
  return typeof item.url === "string" && item.url.startsWith(source) && startTime >= since;
}

// ダウンロード 1 件の完了を待つ。領収書は待ち始めてから最初に作られた 1 件を採る。
// CSV は先に始まっていたものを除き、最初に届いた 1 件が条件に合うことを確かめる。
// 拡張機能が自分で始めたものは返却された既知の ID だけを待つ。
function trackDownload(timeoutMs, knownId = null, condition = null) {
  let id = knownId;
  let done = false;
  let resolveFn;
  let rejectFn;
  const promise = new Promise((resolve, reject) => { resolveFn = resolve; rejectFn = reject; });
  const cleanup = () => {
    clearTimeout(timer);
    chrome.downloads.onCreated.removeListener(onCreated);
    chrome.downloads.onChanged.removeListener(onChanged);
  };
  const finish = (fn, value) => {
    if (done) return;
    done = true;
    cleanup();
    fn(value);
  };
  const check = async () => {
    if (id === null || done) return;
    try {
      const [item] = await chrome.downloads.search({ id });
      if (done || !item || item.id !== id) return;
      if (item.state === "complete") finish(resolveFn, item);
      else if (item.state === "interrupted") {
        finish(rejectFn, downloadError(`download interrupted: ${item.error || ""}`, "download interrupted"));
      }
    } catch (error) {
      finish(rejectFn, error);
    }
  };
  const onCreated = (item) => {
    if (id === null) {
      if (condition) {
        const startTime = typeof item.startTime === "string" ? Date.parse(item.startTime) : NaN;
        if (startTime < condition.since) return;
        if (!matchesDownloadSource(item, condition, startTime)) {
          const reason = "unexpected download source";
          finish(rejectFn, downloadError(reason, reason));
          return;
        }
      }
      id = item.id;
      check();
    }
  };
  const onChanged = (delta) => {
    if (delta.id === id && delta.state) check();
  };
  const timer = setTimeout(() => {
    const what = id === null ? "download did not start" : `download did not finish within ${timeoutMs / 1000}s`;
    finish(rejectFn, downloadError(what, id === null ? "download did not start" : "download did not finish"));
  }, timeoutMs);
  chrome.downloads.onCreated.addListener(onCreated);
  chrome.downloads.onChanged.addListener(onChanged);
  promise.catch(() => {});
  check();
  return {
    promise,
    dispose: () => finish(rejectFn, new Error("stopped")),
  };
}

function downloadError(message, downloadReason) {
  return Object.assign(new Error(message), { downloadReason });
}

// ページの操作の結果を確かめる（失敗なら理由を投げる）
function expectOk(outcome, what) {
  if (outcome && outcome.ok !== false) return outcome;
  log(`  ${what}: ${JSON.stringify(outcome)}`);
  throw new Error(outcome && outcome.reason ? outcome.reason : `${what} failed`);
}

// routing を置いてからページのダウンロードを一度だけ起こし、保存されたファイル名を返す。
async function exportWith(prefix, trigger) {
  const condition = { source: CSV_DOWNLOAD_SOURCE, since: Date.now() };
  await chrome.storage.session.set({ routing: { prefix, ...condition } });
  let tracker;
  let failed = false;
  try {
    tracker = trackDownload(WAIT.download, null, condition);
    await trigger();
    const item = await tracker.promise;
    return { filename: basename(item.filename) };
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    tracker?.dispose();
    try {
      await chrome.storage.session.remove("routing");
    } catch (error) {
      if (!failed) throw error;
      log(`routing not removed: ${errorText(error)}`);
    }
  }
}

// 拡張機能が作った JSON を <run_id>/<name> に保存し、保存が終わるまで待つ
async function saveJson(name, data) {
  const blob = new Blob([JSON.stringify(data, null, 2) + "\n"], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const filename = `${runId}/${name}`;
  const key = `jsonDownload:${url}`;
  let tracker = null;
  let failed = false;
  try {
    await chrome.storage.session.set({ [key]: filename });
    const id = await chrome.downloads.download({
      url, filename, conflictAction: "overwrite", saveAs: false,
    });
    if (!Number.isInteger(id) || id < 0) throw new Error("download did not return an id");
    tracker = trackDownload(WAIT.savedFile, id);
    const item = await tracker.promise;
    if (!String(item.filename || "").replace(/\\/g, "/").endsWith(`/${filename}`)) {
      throw new Error("JSON download saved to an unexpected path");
    }
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    if (tracker) tracker.dispose();
    try {
      await chrome.storage.session.remove(key);
    } catch (error) {
      if (!failed) throw error;
    } finally {
      URL.revokeObjectURL(url);
    }
  }
}

async function saveProgress() {
  await refreshActiveRun();
  try {
    await saveJson("progress.json", {
      run_id: runId,
      mode: runMode,
      status: "running",
      updated_at: new Date().toISOString(),
      results,
      log: logLines,
    });
  } catch (e) {
    log(`progress.json not saved: ${errorText(e)}`);
  }
}

// ---- 種別ごとのエクスポート ----

function prefixFor(org, kind) {
  return `${runId}/${org.dir}/${KIND_DIRS[kind]}`;
}

// 開いたページが対象の組織を表示していることを確かめる（揃わなければ投げる）。組織の
// 切替の直後だけでなく、ページを開くたびに確かめる（ログインし直すと表示する組織が
// 変わることがあるため）
async function ensureOrg(tabId, org, where) {
  const active = await confirmActiveOrg(tabId, org.uuid);
  log(`[${org.dir}] ${where} organizations seen: ${active.seen.map((u) => u.slice(0, 8)).join(",") || "none"}`);
  if (!active.ok) {
    if (receiptsRun) throw new OperationFailure("organization switch not confirmed");
    throw new Error("organization switch not confirmed");
  }
}

async function switchOrg(tabId, org) {
  await setOrgCookie(org.uuid);
  await openPage(tabId, PAGES.members);
  await ensureOrg(tabId, org, "members");
}

// メンバー一覧（組織の切替でメンバー一覧のページにいる）
async function exportMembers(tabId, org) {
  return exportWith(prefixFor(org, "members"), async () => {
    await pauseBeforeClick();
    expectOk(await exec(tabId, clickButton, [EXPECTED_PAGE.members, LABEL.membersExport, null, WAIT.button]), "export button");
  });
}

// 支出レポート。当月は「今月」、前月は「先月」を選び、期間が月の 1 日から始まることを
// 確かめてからダウンロードする
async function exportSpend(tabId, org) {
  await openPage(tabId, PAGES.spend);
  await ensureOrg(tabId, org, "spend");
  const present = await exec(tabId, waitForButton, [EXPECTED_PAGE.spend, LABEL.spendExport, WAIT.button]);
  if (!present || !present.ok) {
    if (present && present.reason === "unexpected page") throw new Error("unexpected page");
    log(`[${org.dir}] spend export button not found; buttons seen: ${JSON.stringify(present ? present.seen : null)}`);
    throw new Error("spend report unavailable");
  }
  const previous = runMode === "previous";
  let range = null;
  const saved = await exportWith(prefixFor(org, "spend"), async () => {
    await pauseBeforeClick();
    expectOk(await exec(tabId, clickButton, [EXPECTED_PAGE.spend, LABEL.spendExport, null, WAIT.button]), "export button");
    await pauseBeforeClick();
    const dialog = expectOk(
      await exec(tabId, spendDialog, [EXPECTED_PAGE.spend, previous ? LABEL.lastMonth : LABEL.monthToDate, previous]),
      "period option",
    );
    log(`[${org.dir}] spend dialog ${JSON.stringify(dialog)}`);
    range = dialog.range;
    if (!range) throw new Error("date range not shown in the dialog");
    if (!/^\d{4}-\d{2}-01 to /.test(range)) throw new Error(`date range does not start on the 1st: ${range}`);
    await pauseBeforeClick();
    expectOk(await exec(tabId, clickButton, [EXPECTED_PAGE.spend, LABEL.download, "dialog", WAIT.button]), "download button");
  });
  return { ...saved, range };
}

// Claude Code analytics。当月は表示中の月、前月は月送りを 1 回押した月
async function exportCode(tabId, org) {
  await openPage(tabId, PAGES.code);
  await ensureOrg(tabId, org, "code");
  const previous = runMode === "previous";
  // 前月は月送りのボタンを押す
  if (previous) await pauseBeforeClick();
  const month = expectOk(await exec(tabId, codeMonth, [EXPECTED_PAGE.code, previous]), "month control");
  const ready = await exec(tabId, waitForCodeData, [EXPECTED_PAGE.code]);
  log(`[${org.dir}] code month ${JSON.stringify(month)} data ${JSON.stringify(ready)}`);
  return exportWith(prefixFor(org, "code"), async () => {
    await pauseBeforeClick();
    expectOk(await exec(tabId, clickButton, [EXPECTED_PAGE.code, LABEL.codeExport, null, WAIT.button]), "export button");
  });
}

const EXPORTERS = { members: exportMembers, spend: exportSpend, code: exportCode };

// ---- 領収書の取得 ----

function receiptFailure(fields, reason) {
  return { ...fields, ok: false, reason: RECEIPT_REASONS.has(reason) ? reason : "internal error" };
}

function confirmBillingOrg(tabId, uuid) {
  const observed = [...(seenOrgs.get(tabId) || []), ...(seenBillingOrgs.get(tabId) || [])];
  if (observed.some((seen) => seen !== uuid)) throw new OperationFailure("other organization seen");
}

async function collectInvoiceRows(tabId, org, from) {
  await switchOrg(tabId, org);
  await openPage(tabId, PAGES.billing);
  await ensureOrg(tabId, org, "billing");
  confirmBillingOrg(tabId, org.uuid);
  for (let loads = 0; ; loads++) {
    const table = await tryExec(tabId, readInvoiceTable, [EXPECTED_PAGE.billing, WAIT.receiptTable]);
    confirmBillingOrg(tabId, org.uuid);
    if (!table) throw new OperationFailure("page not readable");
    if (!table.ok) throw new OperationFailure(table.reason);
    // 開始日と同じ日の行が次の読み込みにも並ぶことがある
    if (!table.more || table.rows.some(({ date }) => date < from)) return table.rows;
    if (loads === RECEIPT_MORE_LIMIT) throw new OperationFailure("load more limit reached");
    await pauseBeforeClick();
    confirmBillingOrg(tabId, org.uuid);
    const more = await tryExec(tabId, loadMoreInvoices, [EXPECTED_PAGE.billing, WAIT.receiptMore]);
    confirmBillingOrg(tabId, org.uuid);
    if (!more) throw new OperationFailure("page not readable");
    if (!more.ok) throw new OperationFailure(more.reason);
  }
}

// 請求書の URL は記録しない。完了の通知に加えて、作業タブが目的のページにいることを確かめる
async function openInvoicePage(tabId, url) {
  let listener;
  let timer;
  try {
    const loaded = new Promise((resolve) => {
      listener = (id, info) => {
        if (id === tabId && info.status === "complete") resolve();
      };
      chrome.tabs.onUpdated.addListener(listener);
    });
    const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(false), WAIT.pageLoad); });
    const opening = Promise.all([loaded, chrome.tabs.update(tabId, { url })]).then(() => true);
    if (!(await Promise.race([opening, timeout]))) return false;
    const tab = await chrome.tabs.get(tabId);
    if (tab.url !== url || tab.url.includes("#") || tab.status !== "complete") return false;
  } catch (e) {
    return false;
  } finally {
    clearTimeout(timer);
    chrome.tabs.onUpdated.removeListener(listener);
  }
  const wait = pauseMs(PAUSE.settle);
  log(`  invoice page opened; waiting ${(wait / 1000).toFixed(1)}s`);
  await sleep(wait);
  return true;
}

async function downloadReceipt(tabId, url, prefix, date) {
  log(`  receipt ${date}: waiting for the button`);
  const present = await tryExec(tabId, waitForReceiptButton, [url, WAIT.receiptButton]);
  if (!present) throw new OperationFailure("page not readable");
  if (!present.ok) throw new OperationFailure(present.reason);
  await pauseBeforeClick();
  let tracker;
  let clickCalled = false;
  try {
    try {
      await chrome.storage.session.set({ routing: { prefix } });
      tracker = trackDownload(WAIT.download);
      clickCalled = true;
      log(`  receipt ${date}: clicking`);
      const clicked = await exec(tabId, clickReceiptButton, [url]);
      if (clicked?.ok === false) throw new OperationFailure(clicked.reason);
      if (clicked?.ok !== true) throw new OperationFailure("click outcome unknown");
      log(`  receipt ${date}: clicked; waiting for the download`);
      try {
        const item = await tracker.promise;
        log(`  receipt ${date}: download confirmed`);
        return item;
      } catch (e) {
        throw new OperationFailure(e?.downloadReason || "download not confirmed");
      }
    } finally {
      try {
        if (tracker) tracker.dispose();
      } finally {
        await chrome.storage.session.remove("routing");
      }
    }
  } catch (e) {
    if (clickCalled && !(e instanceof OperationFailure)) throw new OperationFailure("click outcome unknown");
    throw e;
  }
}

async function collectReceipt(tabId, uuid, row, prefix, received, receipts) {
  const { date, links } = row;
  if (!links.length) return receiptFailure({ date }, "invoice link not found");
  if (links.length !== 1) return receiptFailure({ date }, "multiple invoice links");
  const [url] = links;
  let opened;
  try {
    opened = await openInvoicePage(tabId, url);
  } catch (e) {
    return receiptFailure({ date }, "internal error");
  } finally {
    // 請求のページを離れる直前までに届いた通信も見る。確認に失敗したらスペースごと飛ばす
    confirmBillingOrg(tabId, uuid);
  }
  if (!opened) return receiptFailure({ date }, "invoice page not opened");
  let item;
  try {
    item = await downloadReceipt(tabId, url, prefix, date);
  } catch (e) {
    return receiptFailure({ date }, e instanceof OperationFailure ? e.message : null);
  }
  try {
    const filename = basename(item.filename);
    if (!String(item.filename || "").replace(/\\/g, "/").endsWith(`/${prefix}/${filename}`)) {
      return receiptFailure({ date }, "download saved to an unexpected place");
    }
    // 同名で上書きされたファイルは区別できない。失敗した行も受け取った名前で照合する
    const name = filename.toLowerCase();
    const indices = received.get(name) || [];
    indices.push(receipts.length);
    received.set(name, indices);
    if (indices.length > 1) {
      for (const index of indices.slice(0, -1)) {
        receipts[index] = receiptFailure({ date: receipts[index].date }, "duplicate file name");
      }
      return receiptFailure({ date }, "duplicate file name");
    }
    if (!/^[A-Za-z0-9._-]+\.pdf$/.test(filename)) return receiptFailure({ date }, "unexpected file name");
    const size = item.fileSize;
    if (!Number.isInteger(size) || size < 0) return receiptFailure({ date }, "download size unknown");
    return { date, ok: true, filename, size };
  } catch (e) {
    return receiptFailure({ date }, "click outcome unknown");
  }
}

async function collectSpaceReceipts(tabId, org, from, to) {
  const { dir } = org;
  const rows = await collectInvoiceRows(tabId, org, from);
  const matched = rows.filter(({ date }) => date >= from && date <= to);
  confirmBillingOrg(tabId, org.uuid);
  const prefix = `${runId}/${dir}/${RECEIPTS_DIR}`;
  const receipts = [];
  const received = new Map();
  let aborted = false;
  for (const row of matched) {
    const result = aborted ? receiptFailure({ date: row.date }, "not processed")
      : await collectReceipt(tabId, org.uuid, row, prefix, received, receipts);
    receipts.push(result);
    if (!aborted) await refreshActiveRun();
    if (RECEIPT_ABORT_REASONS.has(result.reason)) aborted = true;
  }
  return { dir, ok: true, rows: rows.length, matched: matched.length, receipts };
}

// ---- ログインセッション ----

// セッションの Cookie の有無と期限（ISO 8601・UTC）。期限の無い Cookie（ブラウザを閉じると
// 消えるもの）が 1 つでも混じれば期限は null、複数あれば最も早い期限。値は使わない
async function sessionCookie() {
  const cookies = await chrome.cookies.getAll({ domain: "claude.ai", name: SESSION_COOKIE });
  const expiries = cookies.map((c) => (typeof c.expirationDate === "number" ? c.expirationDate : null));
  const expiresAt = expiries.length > 0 && expiries.every((t) => t !== null)
    ? new Date(Math.min(...expiries) * 1000).toISOString()
    : null;
  log(`session cookie: ${cookies.length} found, expires ${expiresAt || "unknown"}`);
  return { cookie_found: cookies.length > 0, cookie_expires_at: expiresAt };
}

// session.json の内容。page・api は観測していなければ null（通常の取得の最後に書くとき）
async function sessionRecord(page, api) {
  return {
    run_id: runId,
    checked_at: new Date().toISOString(),
    ...(await sessionCookie()),
    page,
    api,
    log: logLines,
  };
}

// ページの状態（app・login・challenge）を 1 秒ごとに見て、app か login に定まったら返す。
// 外部セキュリティ検証は人の操作なしに自動で解けることがあるので、上限まで見直す。上限まで
// 検証のままなら "challenge"、別のページか読めなければ "unknown"。人の操作は待たない
async function settledPageState(tabId) {
  const deadline = Date.now() + WAIT.loginState;
  let last = null;
  for (;;) {
    const st = await tryExec(tabId, pageState, [APP_PAGE]);
    if (st && st.state !== last) {
      log(st.state === "other" ? "page: other" : `page: ${st.state} (${st.title})`);
      last = st.state;
    }
    if (last === "app" || last === "login") return last;
    if (Date.now() >= deadline) return last === "challenge" ? "challenge" : "unknown";
    await sleep(1000);
  }
}

// API の読み取りの結果を session.json の api の形にする（組織の名前や UUID は書かない）
function apiOutcome(res) {
  if (res && res.ok) return { ok: true, status: res.status, organizations: res.orgs.length };
  return {
    ok: false,
    status: res && typeof res.status === "number" ? res.status : null,
    reason: res && res.reason ? res.reason : "organizations not fetched",
  };
}

// ---- 本体 ----

async function runReceipts(spec, tabId) {
  const { from, to } = spec;
  const orgs = [];
  const record = { run_id: runId, action: RECEIPTS_ACTION, from, to, orgs, log: logLines };
  let aborted = false;
  for (const org of spec.orgs) {
    if (aborted) {
      const result = receiptFailure({ dir: org.dir }, "not processed");
      orgs.push(result);
      log(`[${org.dir}] failed ${result.reason}`);
      continue;
    }
    setStatus(`${runId}: ${org.dir}（${orgs.length + 1}/${spec.orgs.length}）`);
    let result;
    try {
      result = await collectSpaceReceipts(tabId, org, from, to);
    } catch (e) {
      result = receiptFailure({ dir: org.dir }, e instanceof OperationFailure ? e.message : null);
    }
    orgs.push(result);
    if (result.ok) {
      log(`[${org.dir}] rows ${result.rows}, matched ${result.matched}`);
      for (const r of result.receipts) {
        log(r.ok ? `[${org.dir}] ${r.date}: ok ${r.filename} (${r.size})`
          : `[${org.dir}] ${r.date}: failed ${r.reason}`);
        if (RECEIPT_ABORT_REASONS.has(r.reason)) aborted = true;
      }
    } else {
      log(`[${org.dir}] failed ${result.reason}`);
    }
    await refreshActiveRun();
    try {
      await saveJson("progress.json", { ...record, status: "running", updated_at: new Date().toISOString() });
    } catch (e) {
      log("progress.json not saved");
    }
  }
  setStatus(`${runId}: 結果を書き出しています`);
  try {
    await saveJson("session.json", await sessionRecord(null, null));
  } catch (e) {
    log("session.json not saved");
  }
  await saveJson("manifest.json", { ...record, finished_at: new Date().toISOString() });
  setStatus(`${runId}: 完了（${orgs.length} スペース）`);
}

async function runExport(spec, tabId) {
  const total = spec.orgs.reduce((n, org) => n + org.kinds.length, 0);
  const head = `${runId}（${MODE_TEXT[runMode]}）`;
  let codeRetryAllowed = true;
  for (const org of spec.orgs) {
    const kinds = KINDS.filter((kind) => org.kinds.includes(kind));
    setStatus(`${head}: ${org.dir} の組織に切り替えています`);
    try {
      await switchOrg(tabId, org);
      log(`[${org.dir}] organization switched`);
    } catch (e) {
      // 切替を確かめられない組織は丸ごと飛ばす（別の組織のデータを保存しないため）
      const reason = errorText(e);
      log(`[${org.dir}] skipped: ${reason}`);
      for (const kind of kinds) results.push({ dir: org.dir, kind, ok: false, reason });
      await saveProgress();
      continue;
    }
    for (const kind of kinds) {
      setStatus(`${head}: ${org.dir} ${kind}（${results.length + 1}/${total}）`);
      let retried = false;
      for (;;) {
        try {
          const saved = await EXPORTERS[kind](tabId, org);
          results.push({ dir: org.dir, kind, ok: true, ...saved });
          log(`[${org.dir}] ${kind}: ok ${saved.filename}`);
        } catch (e) {
          const notStarted = e?.downloadReason === "download did not start";
          if (notStarted || e?.pageResponseTimeout) tabId = await replaceWorkTab(tabId);
          if (notStarted) {
            if (retried) codeRetryAllowed = false;
            if (kind === "code" && codeRetryAllowed) {
              log(`[${org.dir}] code: download did not start; retrying in a new tab`);
              retried = true;
              continue;
            }
          }
          const reason = errorText(e);
          results.push({ dir: org.dir, kind, ok: false, reason });
          log(`[${org.dir}] ${kind}: failed ${reason}`);
        }
        break;
      }
      await saveProgress();
    }
  }
  setStatus(`${head}: 結果を書き出しています`);
  // ログインの Cookie の期限を manifest より先に書く（コマンドは manifest を待つので、その
  // 時点で揃っている）。取得できたこと自体が疎通の証拠なので API は読まない。補助の情報
  // なので、読めなくても保存できなくても manifest の保存へ進む
  try {
    await saveJson("session.json", await sessionRecord(null, null));
  } catch (e) {
    log(`session.json not saved: ${errorText(e)}`);
  }
  await saveJson("manifest.json", {
    run_id: runId,
    mode: runMode,
    finished_at: new Date().toISOString(),
    results,
    log: logLines,
  });
  const failed = results.filter((r) => !r.ok).length;
  setStatus(`${head}: 完了（成功 ${results.length - failed} 件・失敗 ${failed} 件）`);
}

async function runListOrgs(tabId) {
  setStatus(`${runId}: 組織の一覧を取得しています`);
  let data;
  try {
    await openPage(tabId, `${ORIGIN}/`);
    const res = await exec(tabId, fetchOrganizations, [APP_PAGE, WAIT.api]);
    if (res && res.ok) {
      data = res.orgs;
      log(`organizations: ${data.length}`);
    } else {
      data = { error: res && res.reason ? res.reason : "organizations not fetched" };
    }
  } catch (e) {
    data = { error: errorText(e) };
  }
  if (!Array.isArray(data)) log(`list-orgs failed: ${data.error}`);
  await saveJson("orgs.json", data);
  setStatus(`${runId}: 完了`);
}

// ログインの確認。claude.ai を開いてページの状態を見て、アプリが表示されたら API を 1 つ
// 読み、セッションの Cookie の期限と合わせて session.json に書く。ログインや外部セキュリティ
// 検証の画面が出ても人の操作は待たない（見たままを書く）。途中の失敗も観測として書く
async function runCheckLogin(tabId) {
  setStatus(`${runId}: ログインの状態を確かめています`);
  let page = "unknown";
  let api = null;
  try {
    await navigate(tabId, `${ORIGIN}/`);
    page = await settledPageState(tabId);
    if (page === "app") {
      api = apiOutcome(await exec(tabId, fetchOrganizations, [APP_PAGE, WAIT.api]));
      log(api.ok ? `api: HTTP ${api.status}, organizations ${api.organizations}`
                 : `api: failed ${api.reason}`);
    }
  } catch (e) {
    api = { ok: false, status: null, reason: errorText(e) };
    log(`check-login failed: ${api.reason}`);
  }
  await saveJson("session.json", await sessionRecord(page, api));
  setStatus(`${runId}: 確認が終わりました（結果はコマンドに表示されます）`);
}

// トリガー URL は外部のページからも開けるので、実行内容の指示だけではセッションの Cookie を
// 消さず、人がこのページのボタンを押すまで待つ
function confirmLogin() {
  setStatus("「ログインし直す」を押すと、このプロファイルのログインの Cookie を消してログイン画面を開きます", true);
  confirmEl.hidden = false;
  return new Promise((resolve) => {
    confirmEl.addEventListener("click", () => {
      confirmEl.disabled = true;
      confirmEl.hidden = true;
      log("login confirmed");
      resolve();
    }, { once: true });
  });
}

// 再ログイン。main が実行ページのボタンが押されるのを待ってから呼ぶ。セッションの Cookie
// （名前が sessionKey で始まるもの）を消してからログイン画面を開く（有効なセッションのまま
// ログイン画面を開いても、アプリへ戻されて再認証にならないため）。他の Cookie（lastActiveOrg 等）
// には触れない。ログインは人が行い、ここでは待たない
async function runLogin(tabId) {
  const cookies = await chrome.cookies.getAll({ domain: "claude.ai" });
  let removed = 0;
  for (const cookie of cookies.filter((c) => c.name.startsWith(SESSION_COOKIE))) {
    if (await chrome.cookies.remove({ url: "https://claude.ai" + cookie.path, name: cookie.name })) removed++;
  }
  log(`session cookies removed: ${removed}`);
  await chrome.tabs.update(tabId, { url: LOGIN_URL });
  setStatus("ログインしてください。終わったら Chrome を閉じてください", true);
}

async function main() {
  // バックグラウンドの診断ログを先に表示する（起動の経路の切り分け用）
  const { diag = [] } = await chrome.storage.local.get("diag");
  for (const d of diag) log(`[diag] ${d}`);
  await chrome.storage.local.remove("diag");
  if (window.top !== window) {
    setStatus("埋め込まれた状態では実行しません");
    return;
  }
  if (!location.hash) {
    setStatus("実行内容がありません（診断ログの表示のみ）");
    return;
  }
  let spec;
  try {
    spec = JSON.parse(decodeURIComponent(location.hash.slice(1)));
  } catch (e) {
    setStatus("実行内容を読めません", true);
    log(`spec not readable: ${errorText(e)}`);
    return;
  }
  receiptsRun = spec?.action === RECEIPTS_ACTION;
  const problem = specProblem(spec);
  if (problem) {
    setStatus(`実行内容が不正です（${problem}）`, true);
    return;
  }
  // 再ログイン（login）は staging に何も書かず、進行中の取得（ログイン待ちで止まっているものを
  // 含む）を妨げないので、進行中の実行の記録（activeRun）による拒否と登録の対象にしない。
  // 作業タブを作る前に実行ページのボタンが押されるまで待つ。再読み込みではボタンも出さない
  // ように、同じ run_id を 2 度実行しない claimRun はボタンを出す前に行う
  const isLogin = spec.action === "login";
  const other = isLogin ? null : await otherActiveRun(spec.run_id);
  if (other) {
    setStatus(`別の実行（${other}）が進行中です`, true);
    return;
  }
  if (!(await claimRun(spec.run_id))) {
    setStatus(`${spec.run_id} は開始済みです（再読み込みでは実行しません）`);
    return;
  }
  runId = spec.run_id;
  runMode = spec.mode || null;
  if (!isLogin) await chrome.storage.session.set({ activeRun: { run_id: runId, started_at: Date.now() } });
  log(spec.action ? `run ${runId} ${spec.action}` : `run ${runId} mode=${runMode} orgs=${spec.orgs.length}`);
  if (isLogin) await confirmLogin();
  const tab = await chrome.tabs.create({ url: "about:blank", active: true });
  if (spec.action === "list-orgs") await runListOrgs(tab.id);
  else if (spec.action === "check-login") await runCheckLogin(tab.id);
  else if (isLogin) await runLogin(tab.id);
  else if (receiptsRun) await runReceipts(spec, tab.id);
  else await runExport(spec, tab.id);
  // manifest.json・orgs.json・session.json を保存し終えてから外す（再ログインは登録していない）
  if (!isLogin) await releaseActiveRun(runId);
}

main().catch(async (e) => {
  log(receiptsRun ? "FATAL internal error" : "FATAL " + (e && e.stack ? e.stack : e));
  setStatus("失敗（ログを確認してください）", true);
  if (runId) await releaseActiveRun(runId).catch(() => {});
});
