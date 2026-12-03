// 本番の実行ページ、ページに送る関数、ダウンロードの振り分けを合成画面で検査する。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const extension = process.argv[2];
const run = fs.readFileSync(path.join(extension, "run.js"), "utf8");
const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
const passed = [];
const origin = "https://claude.ai";
const members = origin + "/admin-settings/members";
const billing = origin + "/admin-settings/billing";
const spend = origin + "/analytics/overview";
const code = origin + "/analytics/claude-code";
const invoiceHost = "https://invoice.stripe.com";
const invoice = (n) => invoiceHost + "/i/acct_SYNTHETICMARKERTOKEN/live_SYNTHETIC" + n + "?s=MARKERQUERY";
const filename = (n) => "Receipt-0000-0000-" + String(n).padStart(4, "0") + ".pdf";
const runId = "example-receipts-20261202-120000";
const orgs = [
  { uuid: "00000000-0000-4000-8000-000000000001", dir: "example" },
  { uuid: "00000000-0000-4000-8000-000000000002", dir: "example2/main" },
];
const listedOrg = { uuid: orgs[0].uuid, name: "example", rate_limit_tier: "example", plan: "example" };
const organizationsResponse = () => ({
  ok: true, status: 200,
  async json() {
    const { plan, ...fields } = listedOrg;
    return [{ ...fields, plan_display_name: plan }];
  },
});
const spec = { run_id: runId, action: "receipts", from: "2026-11-01", to: "2026-11-30", orgs };
const receiptText = "領収書をダウンロード";
const moreText = "さらに読み込む";
const unexpected = { ok: false, reason: "unexpected page" };
const error = () => new Error("MARKERERROR");
const flush = () => new Promise(setImmediate);

function clock() {
  let now = 0;
  let sequence = 0;
  const timers = new Map();
  class VirtualDate extends Date {
    constructor(...args) { super(...(args.length ? args : [Date.UTC(2026, 11, 2) + now])); }
    static now() { return Date.UTC(2026, 11, 2) + now; }
  }
  const add = (fn, delay) => {
    timers.set(++sequence, { time: now + delay, delay, fn });
    return sequence;
  };
  return {
    globals: { setTimeout: add, clearTimeout: (id) => timers.delete(id), Date: VirtualDate },
    add,
    time: () => now,
    pending: (delay) => [...timers.values()].filter((timer) => timer.delay === delay).length,
    async finish(promise) {
      let settled = false;
      const outcome = Promise.resolve(promise).finally(() => { settled = true; });
      outcome.catch(() => {});
      await flush();
      for (let steps = 0; !settled; steps++) {
        assert(steps < 10000, "仮想時計が上限まで進んだ");
        const [entry] = [...timers].sort(([, a], [, b]) => a.time - b.time);
        assert(entry, "処理が終わっていないが待機中のタイマーがない");
        const [id, timer] = entry;
        now = timer.time;
        timers.delete(id);
        timer.fn();
        await flush();
      }
      return outcome;
    },
  };
}

function event() {
  const listeners = new Map();
  return {
    listeners,
    addListener(fn, filter) { listeners.set(fn, filter); },
    removeListener(fn) { listeners.delete(fn); },
    emit(...args) {
      for (const [fn, filter] of listeners) {
        if (!filter || filter.urls.some((url) => args[0].url.startsWith(url.slice(0, -1)))) fn(...args);
      }
    },
  };
}

class Element {
  constructor(tag, options = {}, children = []) {
    this.tagName = tag.toUpperCase();
    if (!options.svg) this.innerText = options.text || "";
    this.attributes = options.attributes || {};
    this.href = options.href;
    this.form = options.form ?? null;
    this.visibility = options.visibility || "visible";
    this.rect = options.rect || { width: 10, height: 10 };
    this.onClick = options.onClick;
    this.clicks = 0;
    this.children = [];
    this.append(...children);
  }
  append(...children) {
    for (const child of children) {
      child.parentElement = this;
      this.children.push(child);
    }
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  contains(element) {
    return this === element || this.children.some((child) => child.contains(element));
  }
  matches(selector) {
    assert.equal(selector, ":disabled");
    if ("disabled" in this.attributes) return true;
    for (let e = this.parentElement; e; e = e.parentElement) {
      if (e.tagName === "FIELDSET" && "disabled" in e.attributes) return true;
    }
    return false;
  }
  getBoundingClientRect() { return this.rect; }
  click() {
    this.clicks++;
    this.onClick?.();
  }
  querySelectorAll(selector) {
    const parts = selector.split(",").map((s) => s.trim());
    const predicates = parts.map((part) => {
      if (/^[a-z][a-z0-9]*$/.test(part)) return (e) => e.tagName === part.toUpperCase();
      const role = part.match(/^\[role~=([a-z]+)\]$/);
      if (role) return (e) => (e.getAttribute("role") || "").split(/\s+/).includes(role[1]);
      if (part === "[role=button]") return (e) => e.getAttribute("role") === "button";
      assert.equal(part, "tbody tr");
      return (e) => {
        if (e.tagName !== "TR") return false;
        for (let p = e.parentElement; p && p !== this; p = p.parentElement) {
          if (p.tagName === "TBODY") return true;
        }
        return false;
      };
    });
    const found = [];
    const visit = (parent) => {
      for (const child of parent.children) {
        if (predicates.some((predicate) => predicate(child))) found.push(child);
        visit(child);
      }
    };
    visit(this);
    return found;
  }
}

const node = (tag, options, ...children) => new Element(tag, options, children);
const textNode = (tag, text) => node(tag, { text });
const button = (text, options = {}) => node("button", { text, ...options });
const link = (href, text = "表示") => node("a", { href, text });
const svgLink = (attributes = {}) => node("a", { svg: true, href: { baseVal: "#icon" }, attributes });
const jan = "2026年1月8日";
const nov = "2026年11月18日";
const dec = "2026年12月1日";
const row = (day, ...urls) => node("tr", {},
  textNode("td", "MARKERAMOUNT ¥98,765 / $4,321.09"), node("td", {}, ...urls.map((url) => link(url))),
  textNode("th", day), textNode("td", "MARKERSEATS 5,678 席"));
const tableFor = (rows) => node("table", {}, node("tbody", {}, ...rows));
const billingPage = (rows, controls = [], outside = []) => {
  const table = tableFor(rows);
  const section = node("section", {}, node("div", {}, textNode("h2", "請求書"), table), ...controls);
  const page = pageAt(billing, node("body", {}, textNode("h1", "請求"), section, ...outside));
  return { ...page, section, table, tbody: table.children[0] };
};

function pageAt(url, body = node("body"), { title = "MARKERTITLE", challenge = false } = {}) {
  return {
    location: new URL(url),
    document: {
      body, title,
      querySelectorAll: (selector) => body.querySelectorAll(selector),
      querySelector(selector) {
        assert.equal(selector, "#challenge-running, #cf-chl-widget, iframe[src*='challenges.cloudflare.com']");
        return challenge ? node("div") : null;
      },
    },
  };
}

function makeHarness({
  input = spec, space = () => billingPage([row(nov, invoice(1))]),
  receipt = ({ url, download }) => pageAt(url, node("body", {}, button(receiptText, { onClick: download }))),
  orgRequests = () => null, moveInvoice = () => ({}), inject = () => undefined,
  openingBilling = () => undefined, jsonFailure = () => false, createError = false,
  refreshFailure = false,
} = {}) {
  const time = clock();
  const nav = event(), requests = event(), created = event(), changed = event(), determine = event();
  const local = {}, session = {};
  const calls = { create: [], update: [], get: [], cookies: [], storage: [], scripts: [],
    saves: [], routing: [], statuses: [], console: [], timedLog: [], clicks: [], fetches: [], modelErrors: [] };
  const items = new Map(), blobs = new Map(), downloadErrors = new Set();
  const tabId = 202;
  let org, current, tab, seq = 0;
  const storage = (name, stored) => ({
    async get(key) {
      calls.storage.push([name, "get", key]);
      return { [key]: structuredClone(stored[key]) };
    },
    async set(values) {
      calls.storage.push([name, "set", structuredClone(values)]);
      if (refreshFailure && values.activeRun && stored.activeRun) throw error();
      Object.assign(stored, structuredClone(values));
    },
    async remove(key) {
      calls.storage.push([name, "remove", key]);
      if (key === "routing") assert.equal(created.listeners.size + changed.listeners.size, 0);
      delete stored[key];
    },
  });
  const signal = (kind, uuid = org) => {
    requests.emit({ tabId, url: origin + "/api/" + kind + "/" + uuid + "/example" });
  };
  const suggested = (item) => new Promise((resolve) => determine.emit(item, resolve));
  async function routeDownload({ location }, options = {}) {
    const url = location.href;
    calls.clicks.push(url);
    assert.equal(created.listeners.size, 1, "押す前に追跡を始める");
    assert.equal(changed.listeners.size, 1);
    assert(session.routing);
    if (options.mode === "no-start") return;
    const id = ++seq;
    const number = Number(new URL(url).pathname.split("SYNTHETIC").at(-1));
    const original = options.name ?? filename(number);
    const csv = session.routing.source ? {
      url: "blob:" + origin + "/synthetic", startTime: new time.globals.Date().toISOString(),
    } : null;
    const suggestion = await suggested({ url, ...csv, filename: original });
    calls.routing.push(structuredClone(suggestion));
    const details = {
      id, state: "in_progress", fileSize: options.size ?? 100 + number,
      filename: options.place || "/downloads/" + suggestion.filename,
    };
    items.set(id, details);
    if (options.mode === "search-error") downloadErrors.add(id);
    created.emit({ id, ...csv });
    if (options.mode === "no-finish") return;
    time.add(() => {
      details.state = options.mode === "interrupted" ? "interrupted" : "complete";
      details.error = options.mode === "interrupted" ? "MARKERERROR" : undefined;
      changed.emit({ id, state: { current: details.state } });
    }, 200);
  }

  function replacePage(page) {
    current = page;
    tab.url = page.location.href;
  }
  function downloadFrom(page, options) {
    routeDownload(page, options).catch((e) => calls.modelErrors.push(e));
  }
  function receiptPage(url, api = {}) {
    const page = receipt({ ...api, url, download: (options) => downloadFrom(page, options) });
    return page;
  }
  const chrome = {
    runtime: { id: "synthetic-extension", onMessage: event() },
    storage: { local: storage("local", local), session: storage("session", session) },
    tabs: {
      onUpdated: nav,
      async create(options) {
        calls.create.push(structuredClone(options));
        if (createError) throw error();
        tab = { id: tabId, status: "complete", url: options.url };
        return { ...tab };
      },
      async get(id) {
        assert.equal(id, tabId);
        calls.get.push({ ...tab });
        return { ...tab };
      },
      async update(id, { url }) {
        assert.equal(id, tabId);
        assert(!session.routing, "次のページの前に振り分けを外す");
        assert.equal(created.listeners.size + changed.listeners.size, 0);
        calls.update.push([org, url]);
        const api = { time, signal, replacePage, tab, org, url, calls, page: current };
        if (url === members || url === billing || url === origin + "/") {
          const page = url === billing ? openingBilling(api) || space(api) : pageAt(url);
          if (url === members && input.mode) {
            page.document.body.append(button("CSV をエクスポート", {
              onClick: () => downloadFrom(page, { name: "members.csv", size: 100 }),
            }));
          }
          replacePage(page);
          const observed = orgRequests(api) ?? (org && page.location.href === url ? [["organizations", org]] : []);
          for (const [kind, uuid] of observed) signal(kind, uuid);
          tab.status = "complete";
          nav.emit(tabId, { status: "complete" }, tab);
        } else {
          const result = moveInvoice(api);
          if (result.error) throw error();
          const actual = result.url ?? url;
          replacePage(receiptPage(actual, api));
          // 末尾が空の # も URL の一部として保持する。
          tab.url = actual;
          tab.status = result.status ?? "complete";
          if (!result.timeout) nav.emit(tabId, { status: "complete" }, tab);
        }
      },
    },
    cookies: {
      async getAll(options) {
        calls.cookies.push(["getAll", structuredClone(options)]);
        return options.name === "sessionKey" ? [{ expirationDate: 1796256000 }] : [];
      },
      async set(options) {
        calls.cookies.push(["set", structuredClone(options)]);
        org = options.value;
      },
    },
    webRequest: { onBeforeRequest: requests },
    scripting: {
      async executeScript({ target, func, args }) {
        assert.equal(target.tabId, tabId);
        const name = func.name;
        const call = { name, org, url: tab.url, args: structuredClone(args), time: time.time() };
        calls.scripts.push(call);
        const mode = inject({ ...call, time, signal, page: current, replacePage, receiptPage, when: "before" });
        call.url = current.location.href;
        if (mode === "throw") throw error();
        if (mode === "missing") return [];
        if (mode === "suspend") return new Promise(() => {});
        try {
          const result = mode === undefined ? await inPage(func.toString(), current, args, time, {
            AbortSignal,
            async fetch(url, options) {
              calls.fetches.push([call.url, url]);
              assert.equal(url, "/api/organizations");
              assert.equal(options.credentials, "include");
              return organizationsResponse();
            },
          }) : mode;
          call.result = structuredClone(result);
          const after = inject({ ...call, time, signal, page: current, replacePage, receiptPage, when: "after" });
          if (after === "throw") throw error();
          if (after === "missing") return [];
          return [{ result }];
        } catch (e) {
          if (e.message !== "MARKERERROR") calls.modelErrors.push(e);
          throw e;
        }
      },
    },
    downloads: {
      onCreated: created, onChanged: changed, onDeterminingFilename: determine,
      async download({ url, filename: requested }) {
        const name = requested.split("/").at(-1);
        if (jsonFailure(name)) throw error();
        const suggestion = await suggested({ url, byExtensionId: chrome.runtime.id });
        assert.equal(suggestion.filename, requested);
        assert.equal(suggestion.conflictAction, "overwrite");
        const id = ++seq;
        calls.saves.push([name, JSON.parse(await blobs.get(url).text())]);
        items.set(id, { id, state: "complete", filename: "/downloads/" + suggestion.filename });
        return id;
      },
      async search({ id }) {
        if (downloadErrors.has(id)) throw error();
        return items.has(id) ? [{ ...items.get(id) }] : [];
      },
    },
  };

  class BlobURL extends URL {
    static createObjectURL(blob) {
      const url = "blob:synthetic-" + ++seq;
      blobs.set(url, blob);
      return url;
    }
    static revokeObjectURL(url) { blobs.delete(url); }
  }
  const log = { textContent: "" };
  const status = {
    text: "",
    get textContent() { return this.text; },
    set textContent(value) { this.text = value; calls.statuses.push(value); },
    classList: { toggle() {} },
  };
  const window = {};
  window.top = window;
  const globals = { chrome, URL: BlobURL, Blob, ...time.globals,
    console: { log: (line) => { calls.console.push(line); calls.timedLog.push([time.time(), line]); } } };
  vm.runInNewContext(background, globals, { filename: "background.js" });
  const tabsCompleteListeners = nav.listeners.size;
  const context = vm.createContext({
    ...globals,
    document: { getElementById: (id) => ({ log, status, confirm: {} })[id] },
    location: { hash: "#" + encodeURIComponent(JSON.stringify(input)) },
    window,
  });
  vm.runInContext("Math.random = () => 0;", context);

  return {
    async start(action = () => vm.runInContext(run, context, { filename: "run.js" })) {
      await flush();
      const value = await time.finish(action(chrome));
      assert.deepEqual(calls.modelErrors, [], "模型で扱わない操作またはページ内の例外");
      assert.equal(nav.listeners.size, tabsCompleteListeners, "遷移の受け口が残っている");
      assert.equal(created.listeners.size + changed.listeners.size, 0, "追跡の受け口が残っている");
      assert.equal(time.pending(180000), 0, "タブ内処理の上限のタイマーが残っている");
      assert.deepEqual(session, {}, "振り分けや実行中の登録が残っている");
      const saved = (name) => calls.saves.filter(([file]) => file === name).map(([, value]) => value);
      return Object.assign(calls, {
        value,
        log: log.textContent,
        final: saved("manifest.json")[0],
        progress: saved("progress.json"),
        sessionRecord: saved("session.json")[0],
        orgList: saved("orgs.json")[0],
        invoiceURLs: calls.update.map(([, url]) => url).filter((url) => !url.startsWith(origin + "/")),
        scriptsAt: (url) => calls.scripts.filter((call) => call.url === url).map(({ name }) => name),
      });
    },
  };
}

// Chrome は引数のオブジェクトから null のキーを落とす。配列の要素は位置を保つ。
function chromeArgument(value) {
  if (Array.isArray(value)) return value.map(chromeArgument);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(Object.entries(value)
    .filter(([, field]) => field !== null)
    .map(([key, field]) => [key, chromeArgument(field)]));
}

function inPage(source, page, args, time, extras = {}) {
  return vm.runInNewContext("(" + source + ")(...args)", {
    document: page.document, location: page.location, args: chromeArgument(args),
    getComputedStyle: (e) => ({ visibility: e.visibility }), ...time.globals, ...extras,
  }, { filename: "page.js" });
}

function pageFunction(name) {
  const pattern = "^(?:async )?function " + name + "\\([^\\n]*\\) \\{.*?^\\}";
  const found = run.match(new RegExp(pattern, "ms"));
  assert(found, name);
  return found[0];
}

async function scene(name, check) {
  if (process.argv[3] && process.argv[3] !== name) return;
  try {
    await check();
  } catch (e) {
    console.error(name);
    throw e;
  }
  passed.push(name);
}

const execute = (options) => makeHarness(options).start();
const clone = (result) => JSON.parse(JSON.stringify(result));
const mismatch = (url) => ({ origin, path: new URL(url).pathname });
const singleOrg = { ...spec, orgs: [orgs[0]] };
const failed = (reason, dir = orgs[0].dir) => ({ dir, ok: false, reason });
const failedRow = (reason, date = "2026-11-18") => ({ date, ok: false, reason });
const succeededRow = (n, date = "2026-11-18") =>
  ({ date, ok: true, filename: filename(n), size: 100 + n });
const normalNext = [row(nov, invoice(9))];

function assertNextSpace(calls) {
  assert.deepEqual(calls.final.orgs[1], {
    dir: orgs[1].dir, ok: true, rows: 1, matched: 1, receipts: [succeededRow(9)],
  });
}
function assertSpaceFailure(calls, reason, { openedBilling = true } = {}) {
  assert.deepEqual(calls.final.orgs[0], failed(reason));
  assert.equal(calls.update.some(([uuid, url]) => uuid === orgs[0].uuid && url === billing), openedBilling);
  assert.deepEqual(calls.invoiceURLs, [invoice(9)]);
  assertNextSpace(calls);
}
function assertNoMarkers(calls) {
  for (const output of [calls.saves, calls.log, calls.statuses, calls.console]) {
    assert.doesNotMatch(JSON.stringify(output), /MARKER[A-Z]+|98,?765|4,?321|5,?678/);
  }
}

async function pageChecks() {
  const definitions = [
    ["pageState", members, [], { state: "other" }, true],
    ["fetchOrganizations", members, [100], { ...unexpected, status: null }, true],
    ["waitForButton", spend, ["export", 500], unexpected],
    ["clickButton", members, ["export", null, 1000], unexpected],
    ["spendDialog", spend, ["period", true], unexpected],
    ["codeMonth", code, [true], unexpected],
    ["waitForCodeData", code, [], unexpected],
    ["readInvoiceTable", billing, [500], unexpected],
    ["loadMoreInvoices", billing, [1000], unexpected],
    ["waitForReceiptButton", invoice(1), [1000], unexpected],
    ["clickReceiptButton", invoice(1), [], unexpected],
  ];
  for (const [name, url, extra, expected, anyPath] of definitions) {
    await scene("page-guard-" + name, async () => {
      const time = clock();
      const onInvoice = url.startsWith(invoiceHost);
      const wrong = [url.replace(new URL(url).host, "example.invalid")];
      if (onInvoice) wrong.push(invoice(2), url.replace("MARKERQUERY", "OTHER"), url + "#fragment");
      else if (!anyPath) wrong.push(url + "/extra", origin + "/other");
      let reads = 0;
      let fetches = 0;
      const document = new Proxy({}, { get() { reads++; throw new Error("DOM read"); } });
      const globals = { AbortSignal, fetch() { fetches++; throw new Error("fetch called"); } };
      for (const actual of wrong) {
        const target = onInvoice ? url : { ...mismatch(url), path: anyPath ? null : mismatch(url).path };
        const page = { document, location: new URL(actual) };
        assert.deepEqual(clone(await time.finish(inPage(pageFunction(name), page, [target, ...extra], time, globals))), expected);
      }
      if (onInvoice) {
        const withHash = url + "#";
        const page = { document, location: new URL(withHash) };
        assert.deepEqual(clone(await time.finish(inPage(pageFunction(name), page, [withHash, ...extra], time))), expected);
      }
      assert.equal(reads + fetches, 0);
    });
  }

  const clickTarget = { innerText: "export", disabled: false, getAttribute: () => null };
  const waitCases = [
    ["waitForButton", spend, 500, ["export", 500]],
    ["clickButton", members, 500, ["export", null, 1000]],
    ["spendDialog", spend, 300, ["period", true]],
    ["codeMonth", code, 500, [true]],
    ["waitForCodeData", code, 500, []],
    ["readInvoiceTable", billing, 500, [500]],
    ["loadMoreInvoices", billing, 500, [1000]],
    ["waitForReceiptButton", invoice(1), 500, [1000]],
  ];
  for (const [name, url, changeAt, extra] of waitCases) {
    await scene("page-change-" + name, async () => {
      const time = clock();
      let clicks = 0;
      const control = button(moreText, { onClick: () => { clicks++; } });
      const page = name === "loadMoreInvoices" ? billingPage([row(nov, invoice(1))], [control]) : pageAt(url);
      const onInvoice = url.startsWith(invoiceHost);
      const original = onInvoice ? url : mismatch(url);
      const document = page.document;
      page.document = new Proxy(document, {
        get(target, key) {
          assert(time.time() < changeAt, "ページが変わった後に DOM を読んだ");
          if (key === "querySelector" && name === "spendDialog") return () => null;
          if (key === "querySelectorAll" && (name === "clickButton" || name === "waitForButton" ||
              name === "codeMonth" || name === "waitForCodeData")) {
            return () => name === "clickButton" && time.time() > 0
              ? [{ ...clickTarget, click: () => { clicks++; } }] : [];
          }
          return target[key];
        },
      });
      time.add(() => { page.location.pathname += "/extra"; }, changeAt);
      const outcome = await time.finish(inPage(pageFunction(name), page, [original, ...extra], time));
      assert.deepEqual(clone(outcome), unexpected);
      assert.equal(clicks, name === "loadMoreInvoices" ? 1 : 0);
    });
  }

  await scene("page-change-fetch-await", async () => {
    for (const stage of ["headers", "body", "rejection"]) {
      const time = clock();
      const page = pageAt(members);
      const change = () => { page.location.href = "https://example.invalid/"; };
      const response = { get status() { assert.equal(page.location.origin, origin); return 200; }, ok: true,
        async json() { if (stage === "body") change(); return []; } };
      const fetch = async () => {
        if (stage !== "body") change();
        if (stage === "rejection") throw error();
        return response;
      };
      const result = inPage(pageFunction("fetchOrganizations"), page, [{ origin, path: null }, 100], time,
        { fetch, AbortSignal });
      assert.deepEqual(clone(await time.finish(result)), { ...unexpected, status: null });
    }
  });
}

async function anyPathAndLegacyRuns() {
  await scene("chrome-arguments-drop-nested-nulls", () => {
    const args = [null, { path: null, nested: { skip: null, keep: [null, { skip: null }] } }];
    const actual = inPage("(...values) => values", pageAt(members), args, clock());
    assert.deepEqual(clone(actual), [null, { nested: { keep: [null, {}] } }]);
  });
  const declaration = run.match(/^const APP_PAGE = .*;$/m);
  assert(declaration);
  const appPage = vm.runInNewContext(declaration[0] + "\nAPP_PAGE", { ORIGIN: origin });
  await scene("page-any-path-state", async () => {
    const time = clock();
    for (const url of [origin + "/", members]) {
      const result = await inPage(pageFunction("pageState"), pageAt(url), [appPage], time);
      assert.deepEqual(clone(result), { state: "app", title: "MARKERTITLE", path: new URL(url).pathname });
    }
    const other = await inPage(pageFunction("pageState"), pageAt("https://example.invalid/"), [appPage], time);
    assert.deepEqual(clone(other), { state: "other" });
  });
  await scene("page-any-path-organizations", async () => {
    const time = clock();
    const requests = [];
    const extras = { AbortSignal, async fetch(url) { requests.push(url); return organizationsResponse(); } };
    for (const url of [origin + "/", members]) {
      const result = await inPage(pageFunction("fetchOrganizations"), pageAt(url), [appPage, 100], time, extras);
      assert.deepEqual(clone(result), { ok: true, status: 200, orgs: [listedOrg] });
    }
    const other = await inPage(pageFunction("fetchOrganizations"), pageAt("https://example.invalid/"),
      [appPage, 100], time, extras);
    assert.deepEqual(clone(other), { ...unexpected, status: null });
    assert.deepEqual(requests, ["/api/organizations", "/api/organizations"]);
  });
  await scene("legacy-check-login-app", async () => {
    const calls = await execute({ input: { run_id: "example-check-login", action: "check-login" } });
    assert.equal(calls.sessionRecord.page, "app");
    assert.deepEqual(calls.sessionRecord.api, { ok: true, status: 200, organizations: 1 });
    assert.deepEqual(calls.fetches, [[origin + "/", "/api/organizations"]]);
  });
  await scene("legacy-list-orgs", async () => {
    const calls = await execute({ input: { run_id: "example-list-orgs", action: "list-orgs" } });
    assert.deepEqual(calls.orgList, [listedOrg]);
    assert.deepEqual(calls.fetches, [[origin + "/", "/api/organizations"]]);
  });
  await scene("legacy-export-members", async () => {
    const input = { run_id: "example-csv", mode: "current", orgs: [{ ...orgs[0], kinds: ["members"] }] };
    const calls = await execute({ input });
    assert.deepEqual(calls.final.results, [
      { dir: "example", kind: "members", ok: true, filename: "members.csv" },
    ]);
    assert.deepEqual(calls.clicks, [members]);
    assert.deepEqual(calls.routing, [
      { filename: "example-csv/example/members/members.csv", conflictAction: "overwrite" },
    ]);
  });
}

async function specs() {
  const bad = [
    ["impossible-date", { from: "2026-02-30", to: "2026-02-30" }, "from"],
    ["nonascii-date", { from: "２０２６-11-01" }, "from"],
    ["different-months", { from: "2026-10-01" }, "to"],
    ["partial-month", { from: "2026-11-02" }, "to"],
    ["backwards", { from: "2026-11-18", to: "2026-11-17" }, "to"],
    ["empty-orgs", { orgs: [] }, "orgs"],
    ["invalid-uuid", { orgs: [{ ...orgs[0], uuid: "0".repeat(36) }] }, "orgs[].uuid"],
    ["outside-dir", { orgs: [{ ...orgs[0], dir: "../example" }] }, "orgs[].dir"],
    ["duplicate-dir", { orgs: [orgs[0], { ...orgs[1], dir: "example" }] }, "orgs[].dir"],
    ["casefold-dir", { orgs: [orgs[0], { ...orgs[1], dir: "EXAMPLE" }] }, "orgs[].dir"],
    ["nfc-dir", { orgs: [{ ...orgs[0], dir: "é" }, { ...orgs[1], dir: "e\u0301" }] }, "orgs[].dir"],
  ];
  for (const [name, changes, field] of bad) {
    await scene("spec-" + name, async () => {
      const calls = await execute({ input: { ...spec, ...changes } });
      assert.equal(calls.statuses.at(-1), "実行内容が不正です（" + field + "）");
      assert.deepEqual(calls.storage.filter(([, method, value]) =>
        method === "set" && ("started" in value || "activeRun" in value)), [],
        "外れた実行内容で実行を登録しない");
      assert.deepEqual(calls.cookies, []);
      assert.deepEqual(calls.create, []);
      assert.deepEqual(calls.update, []);
    });
  }
  for (const [name, from, to] of [
    ["one-day", "2026-11-18", "2026-11-18"], ["full-month", "2026-02-01", "2026-02-28"],
    ["leap-month", "2024-02-01", "2024-02-29"],
  ]) {
    await scene("spec-" + name, async () => {
      const calls = await execute({ input: { ...singleOrg, from, to } });
      assert.equal(calls.final.from, from);
      assert.equal(calls.final.to, to);
      assert.equal(calls.final.orgs[0].ok, true);
      assert.equal(calls.create.length, 1);
    });
  }
}

function assertTimestamp(value) {
  assert.equal(new Date(value).toISOString(), value);
}

async function normalRuns() {
  for (const english of [false, true]) {
    await scene(english ? "success-english" : "success-japanese", async () => {
      const same = english ? ["nOv  18,\n2026", "November 18, 2026"] : [nov, nov];
      const other = english ? "NOV 8, 2026" : "2026年11月8日";
      const controlsByPage = new Map();
      const calls = await execute({
        space({ org }) {
          if (org === orgs[1].uuid) return billingPage([row(jan, invoice(10))]);
          return billingPage([
            row(dec, invoice(8)), row(same[0], invoice(3)), row(other, invoice(1)),
            row(same[1], invoice(2)), row(jan, invoice(7)),
          ].map((r, i) => {
            if (english && i === 0) r.children[2].innerText = "Dec 1, 2026";
            if (english && i === 4) r.children[2].innerText = "January 8, 2026";
            return r;
          }), english ? [button(" Load\n more ", { onClick() { assert.fail("期間より古い行まである"); } })] : []);
        },
        receipt({ url, download }) {
          const controls = ["請求書をダウンロード", "請求書の詳細を表示", "MARKERBUTTON"].map((label) => button(label));
          controls.push(button(english ? " Download\n receipt " : receiptText, { onClick: download }));
          controlsByPage.set(url, controls);
          return pageAt(url, node("body", {}, ...controls));
        },
      });
      const { finished_at: finishedAt, log, ...manifest } = calls.final;
      assertTimestamp(finishedAt);
      assert(Array.isArray(log));
      const expected = [
        { dir: orgs[0].dir, ok: true, rows: 5, matched: 3,
          receipts: [succeededRow(3), succeededRow(1, "2026-11-08"), succeededRow(2)] },
        { dir: orgs[1].dir, ok: true, rows: 1, matched: 0, receipts: [] },
      ];
      const head = { run_id: runId, action: "receipts", from: spec.from, to: spec.to };
      assert.deepEqual(manifest, { ...head, orgs: expected });
      assert.deepEqual(calls.update.map(([, url]) => url),
        [members, billing, invoice(3), invoice(1), invoice(2), members, billing]);
      assert.deepEqual(calls.clicks, [invoice(3), invoice(1), invoice(2)]);
      assert.deepEqual([...controlsByPage.values()].map((controls) => controls.map(({ clicks }) => clicks)),
        [[0, 0, 0, 1], [0, 0, 0, 1], [0, 0, 0, 1]]);
      assert.deepEqual(calls.routing, [3, 1, 2].map((n) => ({
        filename: runId + "/example/receipts/" + filename(n), conflictAction: "overwrite",
      })));
      assert.equal(calls.progress.length, 2);
      for (const [i, snapshot] of calls.progress.entries()) {
        const { updated_at: updatedAt, log: progressLog, ...record } = snapshot;
        assertTimestamp(updatedAt);
        assert(Array.isArray(progressLog));
        assert.deepEqual(record, { ...head, status: "running", orgs: expected.slice(0, i + 1) });
      }
      assert.deepEqual(calls.saves.map(([name]) => name),
        ["progress.json", "progress.json", "session.json", "manifest.json"]);
      assert.deepEqual(calls.storage.filter(([, op, key]) => op === "remove" && key === "routing"),
        Array.from({ length: 3 }, () => ["session", "remove", "routing"]));
      assertNoMarkers(calls);
    });
  }
}

async function activeRunRefresh() {
  await scene("active-run-receipt-updates", async () => {
    const calls = await execute({
      space: ({org}) => billingPage(org === orgs[0].uuid
        ? [row(nov, invoice(1)), row(nov, invoice(2))] : normalNext),
    });
    const writes = calls.storage.filter(([, op]) => op === "set").map(([, , value]) => value);
    const times = writes.filter(({activeRun}) => activeRun).map(({activeRun}) => activeRun.started_at);
    assert.equal(times.length, 6, "最初の登録1件、行の処理3件、スペースの途中経過2件");
    assert(times[0] < times[1] && times[1] < times[2] && times[3] < times[4]);
    assert.deepEqual(calls.progress.map(({updated_at}) => Date.parse(updated_at)), [times[3], times[5]]);
    const routingIndices = writes.flatMap((value, index) => value.routing ? [index] : []);
    assert.equal(writes[routingIndices[1] - 1].activeRun.started_at, times[1], "2件目を押す前に更新");
    assertNoMarkers(calls);
  });
  await scene("active-run-receipt-update-fails", async () => {
    const calls = await execute({input: singleOrg, refreshFailure: true});
    assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
    assert.equal(calls.progress.length, 1);
    assert.equal((calls.log.match(/activeRun not updated/g) ?? []).length, 2);
    assertNoMarkers(calls);
  });
  for (const path of ["row", "space"]) {
    await scene("active-run-receipt-ttl-" + path, async () => {
      const time = clock();
      const t0 = time.globals.Date.now();
      let activeRun = {run_id: runId, started_at: t0};
      const writes = [];
      const context = vm.createContext({
        ...time.globals, runId, logLines: [], log: () => {}, setStatus: () => {},
        RECEIPTS_ACTION: "receipts", RECEIPTS_DIR: "receipts", RECEIPT_ABORT_REASONS: new Set(),
        collectInvoiceRows: async () => path === "row" ? [{date: "2026-11-18"}] : [],
        confirmBillingOrg: () => {}, collectReceipt: async () => succeededRow(1),
        sessionRecord: async () => ({}), saveJson: async (name) => writes.push(name),
        chrome: {storage: {session: {
          get: async () => ({activeRun}), set: async (data) => { activeRun = data.activeRun; },
        }}},
      });
      vm.runInContext([run.match(/^const ACTIVE_RUN_TTL_MS = [^\n]*;$/m)[0],
        ...["refreshActiveRun", "otherActiveRun", "collectSpaceReceipts", "runReceipts"].map(pageFunction),
      ].join("\n"), context);
      const wait = (ms) => time.finish(new Promise((resolve) => time.add(resolve, ms)));
      await wait(50 * 60000);
      if (path === "row") await context.collectSpaceReceipts(202, orgs[0], spec.from, spec.to);
      else await context.runReceipts(singleOrg, 202);
      assert.equal(activeRun.started_at, t0 + 50 * 60000);
      assert.deepEqual(writes, path === "row" ? [] : ["progress.json", "session.json", "manifest.json"]);
      await wait(20 * 60000);
      assert.equal(await context.otherActiveRun("other"), runId);
    });
  }
}

const controlCases = [
  ["duplicate", (text, onClick) => [button(text, { onClick }), button(text, { onClick })]],
  ["anchor", (text, onClick) => [node("a", { text, onClick })]],
  ["role", (text, onClick) => [node("div", { text, onClick, attributes: { role: "widget button" } })]],
  ["button-and-anchor", (text, onClick) => [button(text, { onClick }), node("a", { text, onClick })]],
  ["button-and-role", (text, onClick) => [
    button(text, { onClick }), node("div", { text, onClick, attributes: { role: "widget button" } }),
  ]],
  ["hidden", (text, onClick) => [button(text, { onClick, visibility: "hidden" })]],
  ["zero-size", (text, onClick) => [button(text, { onClick, rect: { width: 10, height: 0 } })]],
  ["fieldset", (text, onClick) => [node("fieldset", { attributes: { disabled: "" } }, button(text, { onClick }))]],
  ["aria-disabled", (text, onClick) => [button(text, { onClick, attributes: { "aria-disabled": "true" } })]],
];

async function pagination() {
  await scene("more-start-date-spans-pages", async () => {
    let presses = 0;
    const calls = await execute({
      input: { ...singleOrg, from: "2026-11-18", to: "2026-11-18" },
      space({ time }) {
        const initial = Array.from({ length: 12 }, (_, i) => row(dec, invoice(i + 10)));
        const control = button("Load more", { onClick() {
          presses++;
          time.add(() => {
            page.tbody.append(row("Nov 18, 2026", invoice(presses)), ...(presses === 2 ? [row(jan, invoice(8))] : []));
          }, 700);
        } });
        const page = billingPage(initial, [control]);
        return page;
      },
    });
    assert.equal(presses, 2);
    assert.deepEqual(calls.invoiceURLs, [invoice(1), invoice(2)]);
    assert.deepEqual(calls.final.orgs[0], { dir: orgs[0].dir, ok: true, rows: 15, matched: 2,
      receipts: [succeededRow(1), succeededRow(2)] });
  });
  await scene("more-absent", async () => {
    const calls = await execute({ input: singleOrg });
    assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
    assert(!calls.scripts.some(({ name }) => name === "loadMoreInvoices"));
  });
  for (const name of ["late-control", "restart-stability", "outside-control"]) {
    await scene("more-" + name, async () => {
      let presses = 0, outsidePresses = 0;
      const calls = await execute({
        input: singleOrg,
        space({ time }) {
          const control = button(moreText, { onClick() {
            presses++;
            page.tbody.append(row(nov, invoice(1)), row(jan, invoice(2)));
          } });
          const outside = button(moreText, { onClick() { outsidePresses++; } });
          const page = billingPage([row(dec, invoice(3))], name === "outside-control" ? [control] : [],
            name === "outside-control" ? [outside] : []);
          if (name === "late-control") time.add(() => page.section.append(control), 7000);
          if (name === "restart-stability") {
            time.add(() => page.tbody.append(row(dec, invoice(4))), 6500);
            time.add(() => page.section.append(control), 11200);
          }
          return page;
        },
      });
      assert.equal(presses, 1);
      assert.equal(outsidePresses, 0);
      assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
    });
  }
  for (const name of ["unexpected-initial", "unexpected-after-wait", "no-growth"]) {
    await scene("more-" + name, async () => {
      let presses = 0;
      const other = button("MARKERBUTTON", { onClick() { presses++; } });
      const control = button(moreText, { onClick() { presses++; } });
      const calls = await execute({
        space({ org }) {
          if (org === orgs[1].uuid) return billingPage(normalNext);
          return billingPage([row(dec, invoice(3))], name === "unexpected-initial" ? [control, other] : [control]);
        },
        inject({ name: fn, when, org, page, time }) {
          if (name === "unexpected-after-wait" && org === orgs[0].uuid && fn === "readInvoiceTable" && when === "after") {
            time.add(() => page.section.append(other), 100);
          }
        },
      });
      const noGrowth = name === "no-growth";
      assertSpaceFailure(calls, noGrowth ? "load more did not add rows" : "unexpected button in invoice section");
      assert.equal(presses, noGrowth ? 1 : 0);
      assert.equal(calls.scripts.filter(({ name: fn }) => fn === "loadMoreInvoices").length,
        name === "unexpected-initial" ? 0 : 1);
      assertNoMarkers(calls);
    });
  }
  for (const oldAtLimit of [false, true]) {
    await scene(oldAtLimit ? "more-last-load-suffices" : "more-limit", async () => {
      let presses = 0;
      const calls = await execute({
        input: singleOrg,
        space() {
          const control = button(moreText, { onClick() {
            presses++;
            if (presses > 50) return;
            page.tbody.append(presses === 50 && oldAtLimit ? row(jan, invoice(8)) : row(dec, invoice(2)));
          } });
          const page = billingPage([row(dec, invoice(1))], [control]);
          return page;
        },
      });
      assert.equal(presses, 50);
      assert.deepEqual(calls.invoiceURLs, []);
      assert.deepEqual(calls.final.orgs[0], oldAtLimit
        ? { dir: orgs[0].dir, ok: true, rows: 51, matched: 0, receipts: [] }
        : failed("load more limit reached"));
    });
  }
  for (const [name, controls] of [
    ["form-linked", (text, onClick) => [button(text, { onClick, form: node("form") })]],
    ...controlCases,
  ]) {
    await scene("more-control-" + name, async () => {
      let presses = 0;
      const calls = await execute({
        space: ({ org }) => org === orgs[1].uuid ? billingPage(normalNext)
          : billingPage([row(dec, invoice(1))], controls(moreText, () => { presses++; })),
      });
      assertSpaceFailure(calls, "load more button not clickable");
      assert.equal(presses, 0);
      const [read, load] = calls.scripts.filter(({ org, url, name: fn }) =>
        org === orgs[0].uuid && url === billing && fn !== "pageState");
      assert.equal(read.result.more, true);
      assert.equal(load.name, "loadMoreInvoices");
    });
  }
}

async function tableFailures() {
  for (const [name, reason, pageFor] of [
    ["absent", "invoice table not found", () => pageAt(billing)],
    ["multiple", "multiple invoice tables", () => {
      const page = billingPage([row(nov, invoice(1))]);
      page.section.append(tableFor([row(nov, invoice(2))]));
      return page;
    }],
    ["unstable", "invoice table did not settle", ({ time }) => {
      const page = billingPage([row(nov, invoice(1))]);
      for (let seconds = 1; seconds <= 62; seconds++) time.add(() => page.tbody.append(row(nov)), seconds * 1000);
      return page;
    }],
    ["no-section", "invoice section not found",
      () => pageAt(billing, node("body", {}, tableFor([row(nov, invoice(1))])))],
    ["no-date", "row date not readable", () => billingPage([row("MARKERCELL", invoice(1))])],
    ["impossible-date", "row date not readable", () => billingPage([row("2026年2月30日", invoice(1))])],
    ["script-unavailable", "page not readable", () => billingPage([row(nov, invoice(1))])],
  ]) {
    await scene("table-" + name, async () => {
      const calls = await execute({
        space: (api) => api.org === orgs[1].uuid ? billingPage(normalNext) : pageFor(api),
        inject: (call) => name === "script-unavailable" && call.name === "readInvoiceTable" &&
          call.org === orgs[0].uuid ? "missing" : undefined,
      });
      assertSpaceFailure(calls, reason);
      assertNoMarkers(calls);
    });
  }
}

async function tableDates() {
  await scene("table-two-dates", async () => {
    const r = row(nov, invoice(1));
    r.append(textNode("td", dec));
    const calls = await execute({ input: singleOrg, space: () => billingPage([r]) });
    assert.deepEqual(calls.final.orgs[0], {
      dir: orgs[0].dir, ok: true, rows: 1, matched: 1, receipts: [succeededRow(1)],
    });
    assert.deepEqual(calls.invoiceURLs, [invoice(1)]);
    assertNoMarkers(calls);
  });
  await scene("table-invoice-and-due-dates", async () => {
    const invoiceRow = (date, due, url) => node("tr", {},
      textNode("td", date), ...(due ? [textNode("td", due)] : []),
      textNode("td", ""), textNode("td", "MARKERAMOUNT ¥98,765"), textNode("td", "支払済み"),
      node("td", {}, link(url)));
    const calls = await execute({
      input: singleOrg,
      space: () => billingPage([
        invoiceRow("2026年11月2日", "2026年12月2日", invoice(1)),
        invoiceRow("2026年10月30日", "2026年11月15日", invoice(2)),
        invoiceRow(nov, null, invoice(3)),
        invoiceRow("Nov 2, 2026", "Dec 2, 2026", invoice(4)),
      ]),
    });
    assert.deepEqual(calls.invoiceURLs, [invoice(1), invoice(3), invoice(4)]);
    assert.deepEqual(calls.final.orgs[0], {
      dir: orgs[0].dir, ok: true, rows: 4, matched: 3,
      receipts: [succeededRow(1, "2026-11-02"), succeededRow(3), succeededRow(4, "2026-11-02")],
    });
    assertNoMarkers(calls);
  });
  await scene("table-date-only-direct-cells", async () => {
    const breakdown = tableFor([node("tr", {}, textNode("td", "2026年11月2日"))]);
    const outer = node("tr", {},
      node("td", { text: "内訳" }, breakdown), textNode("td", "2026年10月30日"),
      node("td", {}, link(invoice(1))));
    const calls = await execute({ input: singleOrg, space: () => billingPage([outer]) });
    assert.deepEqual(calls.invoiceURLs, []);
    assert.deepEqual(calls.clicks, []);
    assert.deepEqual(calls.final.orgs[0], {
      dir: orgs[0].dir, ok: true, rows: 2, matched: 1,
      receipts: [failedRow("invoice link not found", "2026-11-02")],
    });
    assertNoMarkers(calls);
  });
}

async function billingPageChanges() {
  for (const [name, operation] of [
    ["billing-path-before-read", "readInvoiceTable"],
    ["billing-path-before-load-more", "loadMoreInvoices"],
  ]) {
    await scene(name, async () => {
      let domReads = 0;
      const control = button(moreText, { onClick() { firstPage.tbody.append(row(jan, invoice(2))); } });
      const firstPage = billingPage([row(dec, invoice(1))], [control]);
      const calls = await execute({
        space: ({ org }) => org === orgs[0].uuid ? firstPage : billingPage(normalNext),
        inject({ name: fn, when, org, page, replacePage }) {
          if (fn !== operation || when !== "before" || org !== orgs[0].uuid) return;
          assert.equal(page.location.href, billing);
          const document = new Proxy(page.document, {
            get(target, key) {
              domReads++;
              return target[key];
            },
          });
          replacePage({ ...page, document, location: new URL(billing + "/extra") });
        },
      });
      assert.equal(domReads, 0);
      assert.equal(control.clicks, 0);
      const attempted = calls.scripts.find(({ name: fn, org }) => fn === operation && org === orgs[0].uuid);
      assert.equal(attempted.url, billing + "/extra");
      assert.deepEqual(attempted.result, unexpected);
      assertSpaceFailure(calls, "unexpected page");
    });
  }
}

async function svgElements() {
  for (const before of [false, true]) {
    await scene(before ? "svg-receipt-before-button" : "svg-receipt-after-button", async () => {
      const controls = [];
      const calls = await execute({
        input: singleOrg,
        receipt({ url, download }) {
          const svg = svgLink();
          const control = button(receiptText, { onClick: download });
          controls.push([control, svg]);
          return pageAt(url, node("body", {}, ...(before ? [svg, control] : [control, svg])));
        },
      });
      assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
      assert.deepEqual(calls.clicks, [invoice(1)]);
      assert.deepEqual(controls.map((pair) => pair.map(({ clicks }) => clicks)), [[1, 0]]);
    });
  }
  await scene("svg-invoice-row", async () => {
    const control = button(moreText, { onClick() { page.tbody.append(row(nov, invoice(2)), row(jan, invoice(3))); } });
    const first = row(nov);
    first.children[1].append(svgLink(), link(invoice(1)));
    const page = billingPage([first], [control]);
    const calls = await execute({ input: singleOrg, space: () => page });
    assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1), succeededRow(2)]);
    const readings = calls.scripts.filter(({ name }) => name === "readInvoiceTable");
    assert.deepEqual(readings.map(({ result }) => result.rows[0].links), [[invoice(1)], [invoice(1)]]);
    assert.deepEqual(calls.invoiceURLs, [invoice(1), invoice(2)]);
    assert.equal(control.clicks, 1);
  });
  await scene("svg-empty-role-button", async () => {
    const svg = svgLink({ role: "button" });
    const calls = await execute({ input: singleOrg, space: () => billingPage([row(nov, invoice(1))], [svg]) });
    assert.deepEqual(calls.final.orgs[0], failed("unexpected button in invoice section"));
    assert(!calls.scripts.some(({ name }) => name === "loadMoreInvoices"));
    assert.equal(svg.clicks, 0);
  });
}

async function withBadRow(options = {}, first = row(nov, invoice(1)), others = []) {
  return execute({
    space: ({ org }) => org === orgs[1].uuid ? billingPage(normalNext)
      : billingPage([first, ...others, row(nov, invoice(5))]),
    ...options,
  });
}
function assertRowFailure(calls, reason, { opened = true, scripts, url = invoice(1) } = {}) {
  assert.deepEqual(calls.final.orgs[0].receipts, [failedRow(reason), succeededRow(5)]);
  assert.deepEqual(calls.invoiceURLs, [...(opened ? [url] : []), invoice(5), invoice(9)]);
  assertNextSpace(calls);
  if (scripts) {
    assert.deepEqual(calls.scripts.filter(({ name, args }) =>
      ["waitForReceiptButton", "clickReceiptButton"].includes(name) && args[0] === url).map(({ name }) => name), scripts);
  }
  assertNoMarkers(calls);
}

async function receiptPageChanges() {
  await scene("row-invoice-changes-before-click", async () => {
    const controls = new Map();
    const calls = await withBadRow({
      receipt({ url, download }) {
        const control = button(receiptText, { onClick: download });
        controls.set(url, control);
        return pageAt(url, node("body", {}, control));
      },
      inject({ name, when, url, time, replacePage, receiptPage }) {
        if (name === "waitForReceiptButton" && when === "after" && url === invoice(1)) {
          time.add(() => replacePage(receiptPage(invoice(2))), 100);
        }
      },
    });
    assert.equal(controls.get(invoice(2)).clicks, 0);
    const [wait, click] = calls.scripts.filter(({ name, args }) =>
      ["waitForReceiptButton", "clickReceiptButton"].includes(name) && args[0] === invoice(1));
    assert.deepEqual([wait.url, wait.result], [invoice(1), { ok: true }]);
    assert.deepEqual([click.url, click.result], [invoice(2), unexpected]);
    assert.deepEqual(calls.clicks, [invoice(5), invoice(9)]);
    assertRowFailure(calls, "unexpected page", { scripts: ["waitForReceiptButton", "clickReceiptButton"] });
  });
  await scene("model-download-uses-clicked-page", async () => {
    const harness = makeHarness({
      moveInvoice({ url }) {
        assert.equal(url, invoice(1));
        return { url: invoice(2) };
      },
    });
    const prefix = runId + "/example/receipts";
    const calls = await harness.start(async (chrome) => {
      const tab = await chrome.tabs.create({ url: "about:blank" });
      await chrome.tabs.update(tab.id, { url: invoice(1) });
      await chrome.storage.session.set({ routing: { prefix } });
      let createdId;
      const onCreated = ({ id }) => { createdId = id; };
      chrome.downloads.onCreated.addListener(onCreated);
      const finished = new Promise((resolve) => {
        const onChanged = ({ id, state }) => {
          if (id !== createdId || state.current !== "complete") return;
          chrome.downloads.onChanged.removeListener(onChanged);
          resolve(id);
        };
        chrome.downloads.onChanged.addListener(onChanged);
      });
      await chrome.scripting.executeScript({
        target: { tabId: tab.id }, args: [],
        func: () => document.querySelectorAll("button")[0].click(),
      });
      const [downloaded] = await chrome.downloads.search({ id: await finished });
      chrome.downloads.onCreated.removeListener(onCreated);
      await chrome.storage.session.remove("routing");
      return downloaded;
    });
    assert.deepEqual(calls.invoiceURLs, [invoice(1)]);
    assert.deepEqual(calls.clicks, [invoice(2)]);
    assert.equal(calls.value.filename, "/downloads/" + prefix + "/" + filename(2));
    assert.equal(calls.value.fileSize, 102);
  });
}

async function rowFailures() {
  for (const [name, links, reason] of [
    ["no-link", [], "invoice link not found"],
    ["two-links", [invoice(1), invoice(2)], "multiple invoice links"],
    ["pay-link", [invoiceHost + "/pay/acct_SYNTHETICMARKERTOKEN/live_SYNTHETIC1?s=MARKERQUERY"], "invoice link not found"],
  ]) {
    await scene("row-" + name, async () => {
      const calls = await withBadRow({}, row(nov, ...links));
      assertRowFailure(calls, reason, { opened: false });
    });
  }
  for (const [name, result] of [
    ["timeout", { timeout: true }], ["update-error", { error: true }],
    ["changed-query", { url: invoice(1).replace("MARKERQUERY", "OTHER") }],
    ["fragment", { url: invoice(1) + "#fragment" }],
    ["other-host", { url: invoice(1).replace("invoice.stripe.com", "example.invalid") }],
    ["still-loading", { status: "loading" }], ["empty-fragment", {}],
  ]) {
    await scene("navigation-" + name, async () => {
      const url = name === "empty-fragment" ? invoice(1) + "#" : invoice(1);
      const calls = await withBadRow({ moveInvoice: (api) => api.url === url ? result : {} }, row(nov, url));
      assertRowFailure(calls, "invoice page not opened", { scripts: [], url });
      assert.deepEqual(calls.clicks, [invoice(5), invoice(9)]);
    });
  }

  await scene("row-wait-script-throws", async () => {
    const calls = await withBadRow({ inject: ({ name, url }) =>
      name === "waitForReceiptButton" && url === invoice(1) ? "throw" : undefined });
    assertRowFailure(calls, "page not readable", { scripts: ["waitForReceiptButton"] });
  });
  for (const [name, tag, reason] of [
    ["no-button", null, "receipt button not found"],
    ["input-initial", "input", "invoice page has a form"],
    ["form-initial", "form", "invoice page has a form"],
    ["form-after-wait", "form", "invoice page has a form"],
    ["duplicate-after-wait", "button", "receipt button not clickable"],
  ]) {
    await scene("row-" + name, async () => {
      const late = name.endsWith("after-wait");
      const calls = await withBadRow({
        receipt({ url, download }) {
          const body = node("body");
          if (url !== invoice(1) || tag) body.append(button(receiptText, { onClick: download }));
          else body.append(button("MARKERBUTTON", { onClick: download }));
          if (url === invoice(1) && tag && !late) body.append(node(tag));
          return pageAt(url, body);
        },
        inject({ name: fn, when, url, page, time }) {
          if (late && fn === "waitForReceiptButton" && when === "after" && url === invoice(1)) {
            time.add(() => page.document.body.append(textNode(tag, receiptText)), 100);
          }
        },
      });
      assertRowFailure(calls, reason, { scripts: late
        ? ["waitForReceiptButton", "clickReceiptButton"] : ["waitForReceiptButton"] });
      assert.deepEqual(calls.clicks, [invoice(5), invoice(9)]);
    });
  }
  for (const [name, controls] of controlCases) {
    await scene("row-control-" + name, async () => {
      const calls = await withBadRow({
        receipt({ url, download }) {
          const elements = url === invoice(1) ? controls(receiptText, download) : [button(receiptText, { onClick: download })];
          return pageAt(url, node("body", {}, ...elements));
        },
      });
      assertRowFailure(calls, "receipt button not clickable", { scripts: ["waitForReceiptButton", "clickReceiptButton"] });
      assert.deepEqual(calls.clicks, [invoice(5), invoice(9)]);
    });
  }
  for (const [name, options, reason] of [
    ["spaces-in-name", { name: "Receipt example (1).pdf" }, "unexpected file name"],
    ["wrong-extension", { name: "Receipt-0000-0000-0001.txt" }, "unexpected file name"],
    ["unknown-size", { size: -1 }, "download size unknown"],
  ]) {
    await scene("file-" + name, async () => {
      const calls = await withBadRow({
        receipt: ({ url, download }) => pageAt(url, node("body", {},
          button(receiptText, { onClick: () => download(url === invoice(1) ? options : {}) }))),
      });
      assertRowFailure(calls, reason);
      if (options.name) {
        assert(!JSON.stringify([calls.saves, calls.log, calls.console, calls.statuses]).includes(options.name));
      }
    });
  }
  for (const [name, sizes] of [
    ["casefold", [101, 102]], ["three", [101, 102, 103]],
    ["later-size-unknown", [101, -1]], ["earlier-size-unknown", [-1, 102]],
    ["invalid-name", [101, 102]],
  ]) {
    await scene("duplicate-" + name, async () => {
      const candidates = sizes.map((_, i) => invoice(i + 1));
      const names = name === "invalid-name" ? ["Receipt A.pdf", "receipt a.pdf"] : ["Receipt-A.pdf", "receipt-a.pdf"];
      const calls = await withBadRow({
        receipt({ url, download }) {
          const index = candidates.indexOf(url);
          const options = index < 0 ? {} : { name: names[index % 2], size: sizes[index] };
          return pageAt(url, node("body", {}, button(receiptText, { onClick: () => download(options) })));
        },
      }, row(nov, candidates[0]), candidates.slice(1).map((url) => row(nov, url)));
      assert.deepEqual(calls.final.orgs[0].receipts,
        [...candidates.map(() => failedRow("duplicate file name")), succeededRow(5)]);
      assert.deepEqual(calls.invoiceURLs, [...candidates, invoice(5), invoice(9)]);
      assertNextSpace(calls);
    });
  }
}

async function abortRuns() {
  for (const [name, options, reason, lost] of [
    ["no-start", { mode: "no-start" }, "download did not start"],
    ["no-finish", { mode: "no-finish" }, "download did not finish"],
    ["interrupted", { mode: "interrupted" }, "download interrupted"],
    ["search-error", { mode: "search-error" }, "download not confirmed"],
    ["wrong-place", { place: "/downloads/" + filename(1) }, "download saved to an unexpected place"],
    ["click-rejected", {}, "click outcome unknown", "throw"],
    ["click-missing", {}, "click outcome unknown", "missing"],
  ]) {
    await scene("abort-" + name, async () => {
      const calls = await withBadRow({
        receipt: ({ url, download }) => pageAt(url, node("body", {},
          button(receiptText, { onClick: () => download(options) }))),
        inject({ name: fn, when, url }) {
          if (url === invoice(1) && fn === "clickReceiptButton" && when === "after") return lost;
        },
      });
      assert.deepEqual(calls.final.orgs, [{
        dir: orgs[0].dir, ok: true, rows: 2, matched: 2,
        receipts: [failedRow(reason), failedRow("not processed")],
      }, failed("not processed", orgs[1].dir)]);
      assert.deepEqual(calls.update.map(([, url]) => url), [members, billing, invoice(1)]);
      assert.deepEqual(calls.clicks, [invoice(1)]);
      assert.equal(calls.progress.length, 1);
      assert.deepEqual(calls.saves.map(([file]) => file), ["progress.json", "session.json", "manifest.json"]);
      assertNoMarkers(calls);
    });
  }
}

const receiptSteps = (calls) => calls.final.log.map((line) => line.slice(9))
  .filter((line) => line.startsWith("  receipt 2026-11-18:"));
const expectedReceiptSteps = ["waiting for the button", "clicking", "clicked; waiting for the download",
  "download confirmed"].map((step) => "  receipt 2026-11-18: " + step);

async function receiptTimeoutsAndSteps() {
  for (const [mode, count, reason] of [
    ["success", 4, undefined], ["no-button", 1, "receipt button not found"],
    ["no-start", 3, "download did not start"],
  ]) {
    await scene("receipt-steps-" + mode, async () => {
      const calls = await execute({input: singleOrg, receipt({url, download}) {
        return pageAt(url, node("body", {}, ...(mode === "no-button" ? [] : [
          button(receiptText, {onClick: () => download({mode})}),
        ])));
      }});
      assert.deepEqual(calls.final.orgs[0].receipts, [reason ? failedRow(reason) : succeededRow(1)]);
      assert.deepEqual(receiptSteps(calls), expectedReceiptSteps.slice(0, count));
      assertNoMarkers(calls);
    });
  }
  for (const [stage, functionName] of [
    ["wait", "waitForReceiptButton"], ["click", "clickReceiptButton"], ["table", "readInvoiceTable"],
  ]) {
    await scene("receipt-timeout-" + stage, async () => {
      const calls = await withBadRow({inject({name, org, url, when}) {
        if (when === "before" && name === functionName && org === orgs[0].uuid &&
            (stage === "table" || url === invoice(1))) return "suspend";
      }});
      const script = calls.scripts.find(({name, org}) => name === functionName && org === orgs[0].uuid);
      const warning = calls.timedLog.filter(([, line]) => line.slice(9) ===
        `  no response from the work tab (${functionName})`);
      assert.equal(warning.length, 1);
      assert.equal(warning[0][0] - script.time, 180000);
      assert.equal(calls.create.length, 1, "領収書では作業タブを開き直さない");
      if (stage === "table") assertSpaceFailure(calls, "page not readable");
      else if (stage === "wait") assertRowFailure(calls, "page not readable", {scripts: [functionName]});
      else {
        assert.deepEqual(calls.final.orgs, [{dir: orgs[0].dir, ok: true, rows: 2, matched: 2,
          receipts: [failedRow("click outcome unknown"), failedRow("not processed")]},
        failed("not processed", orgs[1].dir)]);
        assert.deepEqual(calls.invoiceURLs, [invoice(1)]);
        assert.deepEqual(calls.clicks, []);
        assert.deepEqual(receiptSteps(calls), expectedReceiptSteps.slice(0, 2));
        assert.deepEqual(calls.saves.map(([file]) => file), ["progress.json", "session.json", "manifest.json"]);
      }
      assertNoMarkers(calls);
    });
  }
}

async function orgChecks() {
  const other = orgs[1].uuid;
  for (const name of ["members-wrong", "billing-unconfirmed", "billing-mixed", "stripe-initial",
    "stripe-after-load", "stripe-before-click", "organizations-after-read"]) {
    await scene("org-" + name, async () => {
      let presses = 0;
      const calls = await execute({
        space({ org, signal }) {
          if (org === orgs[1].uuid) return billingPage(normalNext);
          const control = button(moreText, { onClick() {
            presses++;
            page.tbody.append(row(jan, invoice(2)));
            if (name === "stripe-after-load") signal("stripe", other);
          } });
          const page = billingPage([row(dec, invoice(1))], [control]);
          return page;
        },
        orgRequests({ org, url }) {
          if (org !== orgs[0].uuid) return null;
          if (url === members && name === "members-wrong") return [["organizations", other]];
          if (url === billing) {
            if (name === "billing-unconfirmed") return [["organizations", other]];
            if (name === "billing-mixed") return [["organizations", other], ...Array.from({ length: 3 }, () => ["organizations", org])];
            if (name === "stripe-initial") return [["organizations", org], ["stripe", other]];
          }
          return null;
        },
        inject({ name: fn, when, org, signal, time }) {
          if (org !== orgs[0].uuid || when !== "after" || fn !== "readInvoiceTable") return;
          if (name === "stripe-before-click") time.add(() => signal("stripe", other), 100);
          if (name === "organizations-after-read") signal("organizations", other);
        },
      });
      const unconfirmed = ["members-wrong", "billing-unconfirmed"].includes(name);
      assertSpaceFailure(calls, unconfirmed ? "organization switch not confirmed" : "other organization seen",
        { openedBilling: name !== "members-wrong" });
      assert.equal(presses, name === "stripe-after-load" ? 1 : 0);
    });
  }
  await scene("org-one-request-no-stripe", async () => {
    const calls = await execute({ input: singleOrg, orgRequests: () => [["organizations", orgs[0].uuid]] });
    assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
  });
  for (const [name, affected, navigationError] of [
    ["first-invoice", 1, false], ["second-invoice", 2, false], ["failed-invoice-navigation", 1, true],
  ]) {
    await scene("org-stripe-during-" + name, async () => {
      const calls = await execute({
        space({ org }) {
          return billingPage(org === orgs[1].uuid ? normalNext
            : [row(nov, invoice(1)), row(nov, invoice(2)), row(nov, invoice(3))]);
        },
        moveInvoice({ url, signal, page }) {
          if (url !== invoice(affected)) return {};
          assert.equal(page.location.href, affected === 1 ? billing : invoice(1));
          signal("stripe", other);
          return { error: navigationError };
        },
      });
      const failure = failed("other organization seen");
      assert.deepEqual(calls.final.orgs[0], failure);
      assert.deepEqual(calls.progress[0].orgs, [failure]);
      assert.deepEqual(calls.scriptsAt(invoice(affected)), []);
      assert.deepEqual(calls.invoiceURLs, [...Array.from({ length: affected }, (_, i) => invoice(i + 1)), invoice(9)]);
      assert.deepEqual(calls.clicks, affected === 1 ? [invoice(9)] : [invoice(1), invoice(9)]);
      assert(!JSON.stringify([calls.saves, calls.log, calls.statuses, calls.console]).includes(filename(1)));
      assertNextSpace(calls);
    });
  }
}

async function records() {
  await scene("log-unknown-reason", async () => {
    const calls = await withBadRow({
      inject: ({ name, url }) => name === "waitForReceiptButton" && url === invoice(1)
        ? { ok: false, reason: "MARKERERROR" } : undefined,
    });
    assertRowFailure(calls, "internal error", { scripts: ["waitForReceiptButton"] });
  });
  for (const challenge of [false, true]) {
    await scene(challenge ? "log-challenge-recovery" : "log-login-recovery", async () => {
      let visits = 0;
      const calls = await execute({
        input: singleOrg,
        openingBilling({ time, signal, replacePage }) {
          if (++visits > 1) return;
          const after = () => billingPage([row(nov, invoice(1))]);
          time.add(() => {
            replacePage(challenge ? after() : pageAt(origin + "/"));
            signal("organizations", orgs[0].uuid);
          }, 3000);
          // ログインから戻ってページを開き直したときは、前の見張りを引き継がない。
          if (!challenge) signal("stripe", orgs[1].uuid);
          return pageAt(challenge ? billing : origin + "/login", node("body"), { challenge });
        },
      });
      assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
      assert.match(calls.log, new RegExp("human action needed: " + (challenge ? "challenge" : "login")));
      assert.match(calls.log, /human action done/);
      assert.equal(visits, challenge ? 1 : 2);
      assertNoMarkers(calls);
    });
  }
  await scene("log-json-failure", async () => {
    const calls = await execute({ input: singleOrg, jsonFailure: (name) => name !== "manifest.json" });
    assert.deepEqual(calls.final.orgs[0].receipts, [succeededRow(1)]);
    assert.match(calls.log, /progress\.json not saved/);
    assert.match(calls.log, /session\.json not saved/);
    assertNoMarkers(calls);
  });
  for (const name of ["tab-create", "manifest-save"]) {
    await scene("log-fatal-" + name, async () => {
      const calls = await execute({
        input: singleOrg, createError: name === "tab-create",
        jsonFailure: (file) => name === "manifest-save" && file === "manifest.json",
      });
      assert.equal(calls.final, undefined);
      assert.match(calls.log, /FATAL internal error/);
      assertNoMarkers(calls);
    });
  }
}

(async () => {
  await pageChecks();
  await anyPathAndLegacyRuns();
  await specs();
  await normalRuns();
  await activeRunRefresh();
  await pagination();
  await tableFailures();
  await tableDates();
  await billingPageChanges();
  await svgElements();
  await receiptPageChanges();
  await rowFailures();
  await abortRuns();
  await receiptTimeoutsAndSteps();
  await orgChecks();
  await records();
  assert(passed.length > 0, "場面名が見つからない");
  console.log(JSON.stringify({ passed }));
})().catch((e) => { console.error(e); process.exitCode = 1; });
