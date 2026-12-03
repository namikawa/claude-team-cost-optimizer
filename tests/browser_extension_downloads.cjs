// Chrome は起動せず、本番関数を合成した downloads/storage/URL と組み合わせる。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const extension = process.argv[2];
const run = fs.readFileSync(path.join(extension, "run.js"), "utf8");
const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
const functionSource = (name) => {
  const matches = [...run.matchAll(new RegExp(`^(?:async )?function ${name}\\([^\\n]*\\) \\{.*?^\\}`, "gms"))];
  assert.equal(matches.length, 1, name);
  return matches[0][0];
};
const source = ["trackDownload", "downloadError", "saveJson"].map(functionSource).join("\n");
const backgroundRouting = background.slice(background.indexOf("function matchesDownloadSource"));
const csvSource = [
  run.match(/^const WAIT = \{.*?^\};$/ms)[0],
  run.match(/^const basename = [^\n]*;$/m)[0],
  run.match(/^const errorText = [^\n]*;$/m)[0],
  run.match(/^const ORIGIN = [^\n]*;$/m)[0],
  run.match(/^const CSV_DOWNLOAD_SOURCE = [^\n]*;$/m)[0],
  ...["matchesDownloadSource", "trackDownload", "downloadError", "expectOk", "exportWith", "exportCode"].map(functionSource),
].join("\n");
const exportRunSource = [
  csvSource,
  run.match(/^const KINDS = [^\n]*;$/m)[0],
  run.match(/^const ACTIVE_RUN_TTL_MS = [^\n]*;$/m)[0],
  ...["exec", "exportMembers", "replaceWorkTab", "refreshActiveRun", "otherActiveRun", "saveProgress",
    "runExport"].map(functionSource),
].join("\n");
const flush = () => new Promise(setImmediate);
const passed = [];
const csvPassed = [];
const exportRunPassed = [];
const csvOrigin = "blob:https://claude.ai/";
const t0 = Date.UTC(2026, 11, 3);

function virtualClock() {
  let now = t0;
  const timers = new Map();
  class VirtualDate extends Date {
    constructor(...args) { super(...(args.length ? args : [now])); }
    static now() { return now; }
  }
  return {timers, Date: VirtualDate, globals: {
    Date: VirtualDate,
    setTimeout: (callback, delay) => {
      const id = Symbol("timer");
      timers.set(id, {at: now + delay, callback});
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
  }, async advanceTo(time) {
    now = t0 + time;
    for (const [id, {at, callback}] of timers) {
      if (at <= now) {
        timers.delete(id);
        callback();
        await flush();
      }
    }
    await flush();
  }};
}

function event() {
  const listeners = new Set();
  return {listeners, addListener: (fn) => listeners.add(fn), removeListener: (fn) => listeners.delete(fn),
    emit: (item) => { for (const fn of [...listeners]) fn(item); }};
}

async function checkSave(name) {
  const onCreated = event();
  const onChanged = event();
  const timers = new Map();
  const searches = [];
  const revoked = [];
  let target = {id: 202, state: "in_progress", filename: "/downloads/probe/manifest.json"};
  let options;
  let blob;
  let releaseDownload;
  let releaseSearch;
  let rejectSearch;
  let settled = false;
  let disposed = 0;
  const registered = {};
  const removed = [];
  let timerSequence = 0;
  const context = vm.createContext({Blob, console, runId: "probe", WAIT: {savedFile: 30},
    URL: {createObjectURL: (value) => { blob = value; return "blob:synthetic"; },
      revokeObjectURL: (url) => revoked.push(url)},
    setTimeout: (fn) => { const id = ++timerSequence; timers.set(id, fn); return id; },
    clearTimeout: (id) => timers.delete(id),
    chrome: {storage: {session: {
      set: async (data) => {
        if (name === "register_reject") throw new Error("register rejected");
        if (name === "normal") await flush();
        Object.assign(registered, data);
      },
      remove: async (key) => {
        removed.push(key);
        if (["remove_reject", "download_remove_reject"].includes(name)) throw new Error("remove rejected");
        delete registered[key];
      },
    }},
      downloads: {onCreated, onChanged,
        download: (value) => {
          options = value;
          assert.equal(registered["jsonDownload:blob:synthetic"], "probe/manifest.json");
          if (["download_reject", "download_remove_reject"].includes(name)) return Promise.reject(new Error("download rejected"));
          if (name === "invalid_id") return Promise.resolve(null);
          if (["immediate", "remove_reject", "wrong_path"].includes(name)) target.state = "complete";
          if (name === "unrelated_first") return new Promise((resolve) => { releaseDownload = resolve; });
          return Promise.resolve(202);
        },
        search: ({id}) => {
          searches.push(id);
          if (name === "search_reject") return Promise.reject(new Error("search rejected"));
          if (["late_response", "late_reject"].includes(name) && searches.length === 1) {
            return new Promise((resolve, reject) => { releaseSearch = resolve; rejectSearch = reject; });
          }
          if (name === "wrong_search" && searches.length === 1) return Promise.resolve([{id: 101, state: "complete"}]);
          return Promise.resolve([{...target}]);
        }}}});
  vm.runInContext(source + `
    const originalTracker = trackDownload;
    trackDownload = (...args) => {
      const tracker = originalTracker(...args);
      const dispose = tracker.dispose;
      tracker.dispose = () => { markDispose(); return dispose(); };
      return tracker;
    };
    globalThis.start = () => saveJson("manifest.json", {probe_marker: "JSON"});`, context);
  context.markDispose = () => { disposed++; };
  if (name === "interrupted") target = {...target, state: "interrupted", error: "NETWORK_FAILED"};
  if (name === "wrong_path") target.filename = "/downloads/blob-uuid.json";
  if (name === "windows_path") target.filename = "C:\\downloads\\probe\\manifest.json";
  const promise = context.start();
  // 失敗系も直ちにhandlerを付け、後片付け前のunhandled rejectionを避ける。
  const outcome = promise.then(() => { settled = true; return null; }, (error) => { settled = true; return error; });
  await flush();
  if (name === "register_reject") assert.equal(options, undefined);
  else {
    assert.equal(options.filename, "probe/manifest.json");
    assert.equal(options.conflictAction, "overwrite");
    assert.equal(options.saveAs, false);
  }
  assert.equal(blob.type, "application/json");
  assert.equal(await blob.text(), '{\n  "probe_marker": "JSON"\n}\n');
  if (name === "unrelated_first") {
    onCreated.emit({id: 101, state: "complete"});
    onChanged.emit({id: 101, state: {current: "complete"}});
    assert.equal(searches.length, 0);
    releaseDownload(202);
    await flush();
  }
  const errors = {download_reject: "download rejected", invalid_id: "download did not return an id",
    search_reject: "search rejected", interrupted: "download interrupted: NETWORK_FAILED",
    timeout: "download did not finish within 0.03s", register_reject: "register rejected",
    remove_reject: "remove rejected", download_remove_reject: "download rejected",
    wrong_path: "JSON download saved to an unexpected path"};
  if (!errors[name] && name !== "immediate") {
    assert.equal(settled, false, "対象完了前に成功してはいけない");
    const before = searches.length;
    onCreated.emit({id: 101, state: "complete"});
    onChanged.emit({id: 101, state: {current: "complete"}});
    await flush();
    assert.equal(searches.length, before, "別件通知では検索しない");
    assert.equal(settled, false);
    target.state = "complete";
    onChanged.emit({id: 202, state: {current: "complete"}});
  }
  if (name === "timeout") {
    for (const fn of [...timers.values()]) fn();
  }
  const error = await outcome;
  if (errors[name]) assert.equal(error?.message, errors[name]);
  else assert.equal(error, null);
  if (name === "late_response") releaseSearch([{id: 202, state: "interrupted", error: "TOO_LATE"}]);
  if (name === "late_reject") rejectSearch(new Error("too late"));
  await flush();
  assert(searches.every((id) => id === 202));
  assert.equal(onCreated.listeners.size, 0);
  assert.equal(onChanged.listeners.size, 0);
  assert.equal(timers.size, 0);
  assert.deepEqual(revoked, ["blob:synthetic"]);
  assert.deepEqual(removed, ["jsonDownload:blob:synthetic"]);
  if (!["remove_reject", "download_remove_reject"].includes(name)) assert.deepEqual(registered, {});
  assert.equal(disposed, ["download_reject", "download_remove_reject", "register_reject", "invalid_id"].includes(name) ? 0 : 1);
  passed.push(name);
}

async function checkBackground() {
  let listener;
  const stored = {};
  let rejectRead = false;
  const context = vm.createContext({chrome: {runtime: {id: "probe-extension"},
    storage: {session: {get: async (key) => {
      if (rejectRead) throw new Error("read rejected");
      return {[key]: stored[key]};
    }}},
    downloads: {onDeterminingFilename: {addListener: (fn) => { listener = fn; }}}}});
  vm.runInContext(backgroundRouting, context);
  const suggestFor = async (item) => {
    let calls;
    let count = 0;
    listener(item, (...args) => { calls = args; count++; });
    await flush();
    assert.equal(count, 1, "suggestは各ダウンロードで1回だけ呼ぶ");
    return calls;
  };
  stored.routing = {prefix: "csv-run/spend", name: "obsolete.json"};
  stored["jsonDownload:blob:own"] = "probe/manifest.json";
  const [own] = await suggestFor({byExtensionId: "probe-extension", url: "blob:own"});
  assert.equal(own.filename, "probe/manifest.json");
  assert.equal(own.conflictAction, "overwrite");
  assert.equal((await suggestFor({byExtensionId: "probe-extension", url: "blob:other"})).length, 0);
  assert.equal((await suggestFor({byExtensionId: "probe-extension", url: "blob:own-suffix"})).length, 0);
  delete stored.routing;
  assert.equal((await suggestFor({url: "blob:own", filename: "page.csv"})).length, 0, "URL一致だけのページには適用しない");
  assert.equal((await suggestFor({filename: "page.csv"})).length, 0, "JSON中のページCSVは保存先を変えない");
  stored.routing = {prefix: "csv-run/spend"};
  const [suggestion] = await suggestFor({filename: "page.csv"});
  assert.equal(suggestion.filename, "csv-run/spend/page.csv");
  assert.equal(suggestion.conflictAction, "overwrite");
  const time = virtualClock();
  stored.routing = {prefix: "csv-run/spend", source: csvOrigin, since: time.Date.now()};
  const csv = {url: csvOrigin + "synthetic", filename: "page.csv", startTime: new time.Date().toISOString()};
  for (const offset of [-1, 0, 1]) {
    const item = {...csv, startTime: new time.Date(time.Date.now() + offset).toISOString()};
    const actual = await suggestFor(item);
    assert.deepEqual(actual.map(({filename}) => filename), offset < 0 ? [] : ["csv-run/spend/page.csv"]);
  }
  for (const fields of [{url: "blob:https://claude.ai.example/synthetic"}, {url: 1},
    {startTime: undefined}, {startTime: "invalid"}]) {
    assert.deepEqual(await suggestFor({...csv, ...fields}), []);
  }
  assert.equal((await suggestFor({byExtensionId: "probe-extension", url: "blob:own"}))[0].filename,
    "probe/manifest.json");
  rejectRead = true;
  assert.equal((await suggestFor({byExtensionId: "probe-extension", url: "blob:own"})).length, 0);
  passed.push("background_routing");
}

async function checkConcurrent() {
  const stored = {};
  const onCreated = event();
  const onChanged = event();
  const items = new Map();
  const revoked = [];
  let nextId = 200;
  let nextUrl = 0;
  let determine;
  const context = vm.createContext({Blob, console, setTimeout, clearTimeout, runId: "probe", WAIT: {savedFile: 1000},
    URL: {createObjectURL: () => `blob:${++nextUrl}`, revokeObjectURL: (url) => revoked.push(url)},
    chrome: {runtime: {id: "probe-extension"}, storage: {session: {
      set: async (data) => Object.assign(stored, data), get: async (key) => ({[key]: stored[key]}),
      remove: async (key) => { delete stored[key]; },
    }}, downloads: {onCreated, onChanged,
      onDeterminingFilename: {addListener: (fn) => { determine = fn; }},
      download: async (options) => {
        assert.equal(stored[`jsonDownload:${options.url}`], options.filename);
        // 実際のbackground listenerとsaveJsonの登録を接続して保存先を決める。
        const suggestion = await new Promise((resolve) => {
          assert.equal(determine({byExtensionId: "probe-extension", url: options.url}, resolve), true);
        });
        assert.equal(suggestion.filename, options.filename);
        assert.equal(suggestion.conflictAction, "overwrite");
        const id = ++nextId;
        items.set(id, {id, filename: "/downloads/" + suggestion.filename, state: "in_progress"});
        return id;
      }, search: async ({id}) => [{...items.get(id)}],
    }}});
  vm.runInContext(backgroundRouting + "\n" + source + '\nglobalThis.start = (name) => saveJson(name, {});', context);
  const first = context.start("first.json");
  const second = context.start("second.json");
  await flush();
  assert.deepEqual(Object.keys(stored).sort(), ["jsonDownload:blob:1", "jsonDownload:blob:2"]);
  items.get(201).state = "complete";
  onChanged.emit({id: 201, state: {current: "complete"}});
  await first;
  assert.deepEqual(Object.keys(stored), ["jsonDownload:blob:2"]);
  items.get(202).state = "complete";
  onChanged.emit({id: 202, state: {current: "complete"}});
  await second;
  assert.deepEqual(stored, {});
  assert.deepEqual(revoked.sort(), ["blob:1", "blob:2"]);
  assert.equal(onCreated.listeners.size + onChanged.listeners.size, 0);
  passed.push("concurrent_registration");
}

async function checkCsv(name, options = {}) {
  const onCreated = event();
  const onChanged = event();
  const time = virtualClock();
  const session = {};
  const removals = [];
  const searches = [];
  const target = {id: 203, state: "in_progress", filename: "/downloads/probe/code/report.csv",
    url: csvOrigin + "synthetic", startTime: new time.Date(t0 + (options.offset ?? 0)).toISOString()};
  let clicks = 0;
  let settled = false;
  let releaseTrigger;
  let rejectTrigger;
  const clickButton = () => {};
  const context = vm.createContext({
    runMode: "current", PAGES: {code: "code"}, EXPECTED_PAGE: {code: "code"}, LABEL: {codeExport: "Export"},
    openPage: async () => {}, ensureOrg: async () => {}, pauseBeforeClick: async () => {},
    codeMonth: () => {}, waitForCodeData: () => {}, log: () => {}, clickButton,
    prefixFor: () => "probe/code",
    exec: async (_tabId, func) => {
      if (func === clickButton) {
        clicks += 1;
        assert.equal(session.routing?.prefix, "probe/code", name);
        assert.equal(session.routing?.source, csvOrigin, name);
        assert.equal(session.routing?.since, t0, name);
        assert.equal(onCreated.listeners.size, 1, name);
        assert.equal(onChanged.listeners.size, 1, name);
        if (name === "trigger_error") throw new Error("trigger failed");
        if (options.unexpected) {
          await new Promise((resolve, reject) => { releaseTrigger = resolve; rejectTrigger = reject; });
        }
      }
      return {ok: true};
    },
    ...time.globals,
    chrome: {
      storage: {session: {
        set: async (data) => Object.assign(session, data),
        remove: async (key) => { removals.push(key); delete session[key]; },
      }},
      downloads: {
        onCreated, onChanged,
        search: async ({id}) => {
          searches.push(id);
          assert.equal(id, target.id, name);
          return [{...target}];
        },
      },
    },
  });
  vm.runInContext(csvSource + '\nglobalThis.start = () => exportCode(17, {dir: "synthetic"});', context);
  const outcome = context.start().then(
    (value) => { settled = true; return {value}; },
    (error) => { settled = true; return {error}; },
  );
  await flush();
  assert.equal(clicks, 1, name);
  if (options.unexpected) {
    onCreated.emit({...target, ...options.unexpected});
    await flush();
    assert.equal(time.timers.size + onCreated.listeners.size + onChanged.listeners.size, 0, name);
    assert.deepEqual(searches, [], name);
    assert.equal(settled, false, name);
    assert.deepEqual(removals, [], name);
    assert(session.routing, name);
    onCreated.emit(target);
    if (options.rejectTrigger) rejectTrigger(new Error("trigger failed"));
    else releaseTrigger({ok: true});
  } else if (name !== "trigger_error") {
    assert.deepEqual([...time.timers.values()].map(({at}) => at), [t0 + 120000], name);
    await time.advanceTo(9000);
    assert.equal(clicks, 1, "従来の押し直し時刻を超えても追加のクリックを行わない");
    assert.equal(settled, false, name);
    await time.advanceTo(110000);
    if (options.old) {
      onCreated.emit({...target, id: 201, startTime: new time.Date(t0 - 1).toISOString(),
        url: options.old === "valid" ? target.url : "https://example.invalid/old.csv"});
      await flush();
      assert.equal(settled, false, name);
      assert.equal(time.timers.size, 1, name);
      assert.equal(onCreated.listeners.size, 1, name);
      assert.deepEqual(searches, [], name);
    }
    if (!options.noStart) onCreated.emit(target);
    await time.advanceTo(119999);
    assert.equal(settled, false, name);
    if (options.success) {
      target.state = "complete";
      onChanged.emit({id: target.id, state: {current: "complete"}});
    } else {
      await time.advanceTo(120000);
    }
  }
  await flush();
  assert(settled, name);
  const {value, error} = await outcome;
  if (options.success) assert.equal(value?.filename, "report.csv", name);
  else if (name === "trigger_error" || options.rejectTrigger) assert.equal(error?.message, "trigger failed", name);
  else if (options.unexpected) {
    assert.equal(error?.downloadReason, "unexpected download source", name);
    assert.equal(error?.message, "unexpected download source", name);
  } else if (options.noStart) assert.equal(error?.downloadReason, "download did not start", name);
  else {
    assert.equal(error?.downloadReason, "download did not finish", name);
    assert.equal(error?.message, "download did not finish within 120s", name);
  }
  assert.equal(clicks, 1, name);
  assert.equal(time.timers.size, 0, name);
  assert.equal(onCreated.listeners.size + onChanged.listeners.size, 0, name);
  assert.deepEqual(removals, ["routing"], name);
  assert.deepEqual(session, {}, name);
  const searched = searches.length;
  onCreated.emit(target);
  onChanged.emit({id: target.id, state: {current: "complete"}});
  assert.equal(searches.length, searched, name);
  csvPassed.push(name);
}

const notStarted = "download did not start";
const notFinished = "download did not finish";
const unexpectedSource = "unexpected download source";
const pressError = "export button not present";
const pageTimeout = "page did not respond";
const clickTimeout = "click timeout";
const foreignClickTimeout = "foreign click timeout";
const monthTimeout = "month timeout";
const order = [
  ["first", "members"], ["first", "spend"], ["first", "code"],
  ["second", "code"], ["third", "members"], ["third", "spend"],
];

async function checkExportRun({
  name, outcomes = {}, tabsByExport = {}, switchTabs = [17, 17, 17], failures = {},
  switchFailure, holdClose, removeFails, replacements = 0, hangs = [], noClick = [],
}) {
  const plan = {orgs: [
    {dir: "first", kinds: ["code", "spend", "members"]},
    {dir: "second", kinds: ["code"]},
    {dir: "third", kinds: ["spend", "members"]},
  ]};
  const logLines = [], statuses = [], switches = [], attempts = [], writes = [], tabEvents = [];
  const clicks = [];
  const activeRunWrites = [];
  const sessionRecord = {cookie_found: true};
  const session = {activeRun: {run_id: "probe", started_at: t0}};
  const onCreated = event(), onChanged = event();
  const time = virtualClock();
  const seenOrgs = new Map([[17, ["old"]]]);
  const seenBillingOrgs = new Map([[17, ["old"]]]);
  let close;
  let closeHeld = false;
  let routingWrites = 0, failedRemovals = 0;
  let latestItem;
  let pageOutcome, pageTab, pageKind;
  let nextTab = 17;
  const press = async (kind, outcome) => {
    if (outcome === notStarted || outcome === clickTimeout) return;
    if (outcome === pressError || outcome === "plain") throw new Error(outcome === "plain" ? notStarted : outcome);
    const foreign = outcome === unexpectedSource || outcome === foreignClickTimeout;
    latestItem = {id: attempts.length, url: foreign ? "https://example.invalid/" : csvOrigin + "synthetic",
      startTime: new time.Date().toISOString(), filename: "/downloads/" + kind + ".csv",
      state: outcome === notFinished ? "in_progress" : "complete"};
    onCreated.emit(latestItem);
  };
  const context = vm.createContext({
    runId: "probe", runMode: "current", MODE_TEXT: {current: "当月"}, results: [], logLines,
    setStatus: (status) => statuses.push(status),
    log: (line) => logLines.push(line),
    PAGES: {code: "code"}, EXPECTED_PAGE: {code: "code", members: "members"},
    LABEL: {codeExport: "Export", membersExport: "Export"},
    openPage: async () => {}, ensureOrg: async () => {}, pauseBeforeClick: async () => {},
    codeMonth: function codeMonth() {}, waitForCodeData: function waitForCodeData() {},
    clickButton: function clickButton() {}, prefixFor: (org, kind) => `${org.dir}/${kind}`,
    seenOrgs, seenBillingOrgs,
    switchOrg: async (tabId, org) => {
      switches.push([org.dir, tabId]);
      if (org.dir === switchFailure) throw new Error("organization switch not confirmed");
    },
    sessionRecord: async () => sessionRecord,
    saveJson: async (filename, value) => writes.push({filename, value: JSON.parse(JSON.stringify(value))}),
    ...time.globals,
    chrome: {
      storage: {session: {
        get: async (key) => ({[key]: session[key]}),
        set: async (data) => {
          if (data.routing) routingWrites++;
          if (data.activeRun) activeRunWrites.push(data.activeRun.started_at);
          Object.assign(session, data);
        },
        remove: async (key) => {
          assert.equal(key, "routing", name);
          if (removeFails && session.routing.prefix === "first/code" && !failedRemovals) {
            failedRemovals++;
            throw new Error("routing remove rejected");
          }
          delete session[key];
        },
      }},
      tabs: {
        remove: async (id) => {
          assert.equal(seenOrgs.has(id), false, name);
          assert.equal(seenBillingOrgs.has(id), false, name);
          assert.equal(onCreated.listeners.size + onChanged.listeners.size, 0, name);
          if (!removeFails) assert.equal(session.routing, undefined, name);
          tabEvents.push(["remove", id]);
          if (holdClose && !closeHeld) {
            closeHeld = true;
            try {
              await new Promise((resolve, reject) => { close = {resolve, reject}; });
            } finally {
              close = undefined;
              tabEvents.push(["removed", id]);
            }
          } else tabEvents.push(["removed", id]);
        },
        create: async (options) => {
          assert.equal(close, undefined, name);
          assert.equal(JSON.stringify(options), '{"url":"about:blank","active":true}', name);
          const id = ++nextTab;
          tabEvents.push(["create", id]);
          seenOrgs.set(id, ["old"]);
          seenBillingOrgs.set(id, ["old"]);
          return {id};
        },
      },
      scripting: {executeScript: async ({target, func}) => {
        assert.equal(target.tabId, pageTab, name);
        if (func.name === "codeMonth" && pageOutcome === monthTimeout) return new Promise(() => {});
        if (func.name === "clickButton") {
          clicks.push(attempts.length - 1);
          await press(pageKind, pageOutcome);
          if ([clickTimeout, foreignClickTimeout].includes(pageOutcome)) return new Promise(() => {});
        }
        return [{result: {ok: true}}];
      }},
      downloads: {onCreated, onChanged, search: async ({id}) => {
        assert.equal(id, latestItem.id, name);
        return [latestItem];
      }},
    },
  });
  vm.runInContext(exportRunSource + `
    globalThis.exportCsv = (prefix, trigger) => exportWith(prefix, trigger);
    globalThis.start = (plan) => runExport(plan, 17);`, context);
  const counters = new Map();
  context.EXPORTERS = Object.fromEntries(["members", "spend", "code"].map((kind) => [kind, async (tabId, org) => {
    attempts.push([org.dir, kind, tabId]);
    const key = `${org.dir}/${kind}`;
    const attempt = counters.get(key) ?? 0;
    counters.set(key, attempt + 1);
    const outcome = outcomes[key]?.[attempt];
    if (kind === "code" || kind === "members") {
      pageOutcome = outcome;
      pageTab = tabId;
      pageKind = kind;
      return kind === "code" ? context.exportCode(tabId, org) : context.exportMembers(tabId, org);
    }
    return context.exportCsv(key, () => press(kind, outcome));
  }]));

  let settled = false;
  const completion = context.start(plan).finally(() => { settled = true; });
  completion.catch(() => {});
  await flush();
  for (let step = 0; !settled; step++) {
    assert(step < 10, name);
    if (close) {
      const before = {attempts: attempts.slice(), routingWrites, tabEvents: tabEvents.slice()};
      assert.deepEqual(before.attempts, order.slice(0, 3).map(([dir, kind]) => [dir, kind, 17]), name);
      assert.equal(before.routingWrites, 3, name);
      assert.deepEqual(before.tabEvents, [["remove", 17]], name);
      assert.equal(writes.length, 2, name);
      assert.equal(session.routing, undefined, name);
      await flush();
      assert.deepEqual({attempts, routingWrites, tabEvents}, before, name);
      if (holdClose === "reject") close.reject(new Error("already closed"));
      else close.resolve();
      await flush();
    } else {
      const [next] = [...time.timers.values()].sort((a, b) => a.at - b.at);
      assert(next, name);
      await time.advanceTo(next.at - t0);
    }
  }
  await completion;
  assert.equal(failedRemovals, removeFails ? 1 : 0, name);
  assert.equal(time.timers.size + onCreated.listeners.size + onChanged.listeners.size, 0, name);
  assert.deepEqual(switches, plan.orgs.map(({dir}, index) => [dir, switchTabs[index]]), name);
  const switchByOrg = Object.fromEntries(switches);
  const expectedAttempts = order.filter(([dir]) => dir !== switchFailure)
    .flatMap(([dir, kind]) => (tabsByExport[`${dir}/${kind}`] ?? [switchByOrg[dir]])
      .map((id) => [dir, kind, id]));
  assert.deepEqual(attempts, expectedAttempts, name);
  assert.deepEqual(clicks, expectedAttempts.flatMap(([dir, kind], index) =>
    kind === "members" || (kind === "code" && !noClick.includes(dir)) ? [index] : []), name);
  assert.deepEqual(logLines.filter((line) => line.startsWith("  no response from the work tab")),
    hangs.map((func) => `  no response from the work tab (${func})`), name);
  assert.deepEqual(tabEvents, Array.from({length: replacements}, (_, i) => [
    ["remove", 17 + i], ["removed", 17 + i], ["create", 18 + i],
  ]).flat(), name);
  assert.equal(logLines.filter((line) => line === "  work tab replaced").length, replacements, name);
  for (const dir of ["first", "second"]) {
    const retries = (tabsByExport[`${dir}/code`]?.length ?? 1) - 1;
    assert.equal(logLines.filter((line) =>
      line === `[${dir}] code: download did not start; retrying in a new tab`).length, retries, name);
  }
  const expected = order.map(([dir, kind]) => {
    const reason = dir === switchFailure ? "organization switch not confirmed" : failures[`${dir}/${kind}`];
    return reason ? {dir, kind, ok: false, reason} : {dir, kind, ok: true, filename: kind + ".csv"};
  });
  const progressSizes = order.flatMap(([dir], index) => dir !== switchFailure || order[index + 1]?.[0] !== dir
    ? [index + 1] : []);
  assert.deepEqual(writes.map(({filename}) => filename), [
    ...progressSizes.map(() => "progress.json"), "session.json", "manifest.json",
  ], name);
  assert.equal(activeRunWrites.length, progressSizes.length, name);
  assert.equal(activeRunWrites.at(-1), time.Date.now(), name);
  assert.deepEqual(writes.at(-2).value, sessionRecord, name);
  const {results, run_id, mode, log} = writes.at(-1).value;
  assert.equal(run_id, "probe", name);
  assert.equal(mode, "current", name);
  for (const [dir, count] of [["first", 3], ["second", 1], ["third", 2]]) {
    assert.equal(results.filter((row) => row.dir === dir).length, count, name);
  }
  assert.equal(results.length, 6, name);
  assert.deepEqual(results, expected, name);
  assert(!results.some(({reason}) => reason?.startsWith("not processed after")), name);
  if (removeFails && outcomes["first/code"]?.[0] === notStarted) {
    assert.ok(log.includes("routing not removed: routing remove rejected"), name);
  }
  for (const [index, {value}] of writes.slice(0, -2).entries()) {
    assert.equal(value.status, "running", name);
    assert.deepEqual(value.results, expected.slice(0, progressSizes[index]), name);
  }
  const failed = expected.filter(({ok}) => !ok).length;
  assert.ok(statuses.at(-1).endsWith(`完了（成功 ${expected.length - failed} 件・失敗 ${failed} 件）`), name);
  exportRunPassed.push(name);
}

async function checkActiveRun() {
  const time = virtualClock();
  const activeRun = {run_id: "probe", started_at: t0};
  const writes = [], logs = [];
  let stored = activeRun;
  let fail = false;
  const context = vm.createContext({
    ...time.globals,
    runId: "probe", runMode: "current", results: [], logLines: [],
    saveJson: async (name) => writes.push(name),
    log: (line) => logs.push(line),
    chrome: {storage: {session: {
      get: async () => ({activeRun: stored}),
      set: async ({activeRun}) => {
        if (fail) throw new Error("storage error");
        stored = activeRun;
      },
    }}},
  });
  vm.runInContext(exportRunSource, context);
  await time.advanceTo(50 * 60000);
  await context.saveProgress();
  assert.equal(stored.started_at, time.Date.now(), "CSV の途中経過で更新");
  await time.advanceTo(70 * 60000);
  assert.equal(await context.otherActiveRun("other"), "probe", "開始から70分でも進行中");
  await time.advanceTo(110 * 60000);
  assert.equal(await context.otherActiveRun("other"), null, "更新からちょうど1時間");
  stored = {run_id: "other", started_at: t0};
  await context.saveProgress();
  assert.deepEqual(stored, {run_id: "other", started_at: t0});
  stored = activeRun;
  fail = true;
  await context.saveProgress();
  assert.deepEqual(writes, ["progress.json", "progress.json", "progress.json"]);
  assert.deepEqual(logs, ["activeRun not updated"]);
  passed.push("csv_active_run");
}

async function checkExec(name) {
  const time = virtualClock();
  const logs = [];
  let resolveScript, rejectScript;
  const context = vm.createContext({
    ...time.globals, log: (line) => logs.push(line),
    chrome: {scripting: {executeScript: ({target, func, args}) => {
      assert.equal(target.tabId, 17, name);
      assert.equal(func.name, "synthetic", name);
      assert.deepEqual(args, [1], name);
      return new Promise((resolve, reject) => { resolveScript = resolve; rejectScript = reject; });
    }}},
  });
  vm.runInContext(csvSource + "\n" + functionSource("exec"), context);
  let outcome;
  const pending = context.exec(17, function synthetic() {}, [1]).then(
    (value) => { outcome = {value}; }, (error) => { outcome = {error}; },
  );
  const early = name === "exec_completes" || name === "exec_rejects";
  if (early) {
    await time.advanceTo(1000);
    if (name === "exec_completes") resolveScript([{result: "ready"}]);
    else rejectScript(new Error("script failed"));
  } else {
    await time.advanceTo(179999);
    assert.equal(outcome, undefined, name);
    assert.deepEqual(logs, [], name);
    await time.advanceTo(180000);
  }
  await flush();
  assert(outcome, name);
  await pending;
  assert.equal(time.timers.size, 0, name);
  if (early) {
    assert.deepEqual(logs, [], name);
    if (name === "exec_completes") assert.equal(outcome.value, "ready", name);
    else assert.equal(outcome.error?.message, "script failed", name);
  } else {
    assert.equal(outcome.error?.message, pageTimeout, name);
    assert.equal(outcome.error.pageResponseTimeout, true, name);
    if (name === "exec_late_resolve") resolveScript([{result: "late"}]);
    if (name === "exec_late_reject") rejectScript(new Error("late"));
    await flush();
    assert.deepEqual(logs, ["  no response from the work tab (synthetic)"], name);
    assert.equal(time.timers.size, 0, name);
  }
  passed.push(name);
}

(async () => {
  for (const name of ["normal", "immediate", "unrelated_first", "wrong_search", "late_response", "late_reject",
    "download_reject", "invalid_id", "search_reject", "interrupted", "timeout", "windows_path",
    "register_reject", "remove_reject", "download_remove_reject", "wrong_path"]) await checkSave(name);
  await checkBackground();
  await checkConcurrent();
  await checkActiveRun();
  for (const name of ["exec_completes", "exec_rejects", "exec_timeout", "exec_late_resolve", "exec_late_reject"]) {
    await checkExec(name);
  }
  for (const [name, options] of [
    ["not_started", {noStart: true}], ["not_finished", {}], ["slow_start", {success: true}],
    ["trigger_error", {}], ["since_plus_one", {success: true, offset: 1}],
    ["old_matching_then_valid", {old: "valid", success: true}],
    ["old_foreign_then_valid", {old: "foreign", success: true}],
    ["old_matching_then_timeout", {old: "valid", noStart: true}],
    ["old_foreign_then_timeout", {old: "foreign", noStart: true}],
    ["foreign", {unexpected: {url: "https://example.invalid/report.csv"}}],
    ["foreign_trigger_error", {unexpected: {url: "https://example.invalid/report.csv"}, rejectTrigger: true}],
    ["lookalike", {unexpected: {url: "blob:https://claude.ai.example/report.csv"}}],
    ["missing_url", {unexpected: {url: undefined}}],
    ["missing_start", {unexpected: {startTime: undefined}}],
    ["invalid_start", {unexpected: {startTime: "not a time"}}],
  ]) await checkCsv(name, options);
  for (const scenario of [
    {name: "code_retry_success", outcomes: {"first/code": [notStarted], "second/code": [notStarted]},
      tabsByExport: {"first/code": [17, 18], "second/code": [18, 19]}, switchTabs: [17, 18, 19],
      replacements: 2, holdClose: "resolve"},
    {name: "code_retry_not_started", outcomes: {"first/code": [notStarted, notStarted], "second/code": [notStarted]},
      tabsByExport: {"first/code": [17, 18]}, switchTabs: [17, 19, 20], replacements: 3,
      failures: {"first/code": notStarted, "second/code": notStarted}},
    {name: "code_retry_other_error", outcomes: {"first/code": [notStarted, pressError], "second/code": [notStarted]},
      tabsByExport: {"first/code": [17, 18], "second/code": [18, 19]}, switchTabs: [17, 18, 19],
      replacements: 2, failures: {"first/code": pressError}},
    {name: "code_not_finished", outcomes: {"first/code": [notFinished]},
      failures: {"first/code": "download did not finish within 120s"}},
    {name: "code_unexpected_source", outcomes: {"first/code": [unexpectedSource]},
      failures: {"first/code": unexpectedSource}},
    {name: "code_plain_error", outcomes: {"first/code": ["plain"]}, failures: {"first/code": notStarted}},
    {name: "members_and_spend_not_started", outcomes: {"first/members": [notStarted], "first/spend": [notStarted]},
      tabsByExport: {"first/spend": [18], "first/code": [19]}, switchTabs: [17, 19, 19], replacements: 2,
      failures: {"first/members": notStarted, "first/spend": notStarted}},
    {name: "code_not_started_and_remove_failed", outcomes: {"first/code": [notStarted]}, removeFails: true,
      tabsByExport: {"first/code": [17, 18]}, switchTabs: [17, 18, 18], replacements: 1},
    {name: "code_only_remove_failed", removeFails: true, failures: {"first/code": "routing remove rejected"}},
    {name: "remove_already_closed", outcomes: {"first/code": [notStarted]}, holdClose: "reject",
      tabsByExport: {"first/code": [17, 18]}, switchTabs: [17, 18, 18], replacements: 1},
    {name: "switch_failed", switchFailure: "first"},
    {name: "members_click_timeout", outcomes: {"first/members": [clickTimeout]},
      tabsByExport: {"first/spend": [18], "first/code": [18]}, switchTabs: [17, 18, 18],
      replacements: 1, failures: {"first/members": pageTimeout}, hangs: ["clickButton"]},
    {name: "code_click_timeout", outcomes: {"first/code": [clickTimeout], "second/code": [notStarted]},
      tabsByExport: {"second/code": [18, 19]}, switchTabs: [17, 18, 19], replacements: 2,
      failures: {"first/code": pageTimeout}, hangs: ["clickButton"]},
    {name: "code_month_timeout", outcomes: {"first/code": [monthTimeout]},
      switchTabs: [17, 18, 18], replacements: 1, failures: {"first/code": pageTimeout}, hangs: ["codeMonth"],
      noClick: ["first"]},
    {name: "code_foreign_and_click_timeout", outcomes: {"first/code": [foreignClickTimeout]},
      switchTabs: [17, 18, 18], replacements: 1, failures: {"first/code": pageTimeout}, hangs: ["clickButton"]},
    {name: "code_retry_click_timeout", outcomes: {"first/code": [notStarted, clickTimeout], "second/code": [notStarted]},
      tabsByExport: {"first/code": [17, 18], "second/code": [19, 20]}, switchTabs: [17, 19, 20],
      replacements: 3, failures: {"first/code": pageTimeout}, hangs: ["clickButton"]},
  ]) await checkExportRun(scenario);
  console.log(JSON.stringify({passed, csvPassed, exportRunPassed}));
})().catch((error) => { console.error(error); process.exitCode = 1; });
