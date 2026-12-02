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
const csvSource = [
  run.match(/^const WAIT = \{.*?^\};$/ms)[0],
  run.match(/^const basename = [^\n]*;$/m)[0],
  run.match(/^const errorText = [^\n]*;$/m)[0],
  ...["trackDownload", "downloadError", "expectOk", "exportWith", "exportCode"].map(functionSource),
].join("\n");
const exportRunSource = [
  csvSource,
  run.match(/^const KINDS = [^\n]*;$/m)[0],
  ...["saveProgress", "runExport"].map(functionSource),
].join("\n");
const flush = () => new Promise(setImmediate);
const passed = [];
const csvPassed = [];
const exportRunPassed = [];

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
  vm.runInContext(background.slice(background.indexOf("chrome.downloads.onDeterminingFilename.addListener")), context);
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
  vm.runInContext(background.slice(background.indexOf("chrome.downloads.onDeterminingFilename.addListener")) +
    "\n" + source + '\nglobalThis.start = (name) => saveJson(name, {});', context);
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

async function checkCsv(name) {
  const onCreated = event();
  const onChanged = event();
  const timers = new Map();
  const session = {};
  const removals = [];
  const searches = [];
  const target = {id: 203, state: "in_progress", filename: "/downloads/probe/code/report.csv"};
  let now = 0;
  let nextTimer = 0;
  let clicks = 0;
  let settled = false;
  const advanceTo = async (time) => {
    now = time;
    for (const [id, {at, callback}] of timers) {
      if (at <= now) {
        timers.delete(id);
        callback();
      }
    }
    await flush();
  };
  const clickButton = () => {};
  const context = vm.createContext({
    runMode: "current", PAGES: {code: "code"}, EXPECTED_PAGE: {code: "code"}, LABEL: {codeExport: "Export"},
    openPage: async () => {}, ensureOrg: async () => {}, pauseBeforeClick: async () => {},
    codeMonth: () => {}, waitForCodeData: () => {}, log: () => {}, clickButton,
    prefixFor: () => "probe/code",
    exec: async (_tabId, func) => {
      if (func === clickButton) {
        clicks += 1;
        assert.equal(session.routing?.prefix, "probe/code");
        assert.equal(onCreated.listeners.size, 1);
        assert.equal(onChanged.listeners.size, 1);
        if (name === "trigger_error") throw new Error("trigger failed");
      }
      return {ok: true};
    },
    setTimeout: (callback, delay) => {
      const id = ++nextTimer;
      timers.set(id, {at: now + delay, callback});
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    chrome: {
      storage: {session: {
        set: async (data) => Object.assign(session, data),
        remove: async (key) => { removals.push(key); delete session[key]; },
      }},
      downloads: {
        onCreated, onChanged,
        search: async ({id}) => {
          searches.push(id);
          assert.equal(id, target.id);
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
  assert.equal(clicks, 1);
  if (name !== "trigger_error") {
    assert.deepEqual([...timers.values()].map(({at}) => at), [120000]);
    await advanceTo(9000);
    assert.equal(clicks, 1, "従来の押し直し時刻を超えても追加のクリックを行わない");
    assert.equal(settled, false);
    await advanceTo(110000);
    if (name !== "not_started") onCreated.emit(target);
    await flush();
    assert.equal(settled, false);
    await advanceTo(119999);
    assert.equal(settled, false);
    if (name === "slow_start") {
      target.state = "complete";
      onChanged.emit({id: target.id, state: {current: "complete"}});
    } else {
      await advanceTo(120000);
    }
  }
  const {value, error} = await outcome;
  if (name === "slow_start") assert.equal(value?.filename, "report.csv");
  else if (name === "trigger_error") assert.equal(error?.message, "trigger failed");
  else if (name === "not_started") assert.equal(error?.downloadReason, "download did not start");
  else {
    assert.equal(error?.downloadReason, "download did not finish");
    assert.equal(error?.message, "download did not finish within 120s");
  }
  assert.equal(clicks, 1);
  assert.equal(timers.size, 0);
  assert.equal(onCreated.listeners.size + onChanged.listeners.size, 0);
  assert.deepEqual(removals, ["routing"]);
  assert.deepEqual(session, {});
  const searched = searches.length;
  onCreated.emit(target);
  onChanged.emit({id: target.id, state: {current: "complete"}});
  assert.equal(searches.length, searched);
  csvPassed.push(name);
}

async function checkExportRun({name, kind, message, downloadReason, stops, removeFails = false}) {
  const plan = {orgs: [
    {dir: "first", kinds: ["code", "spend", "members"]},
    {dir: "second", kinds: ["spend", "members"]},
    {dir: "third", kinds: ["code"]},
  ]};
  const order = [
    ["first", "members"], ["first", "spend"], ["first", "code"],
    ["second", "members"], ["second", "spend"], ["third", "code"],
  ];
  const logLines = [];
  const statuses = [];
  const switches = [];
  const clicked = [];
  const writes = [];
  const session = {cookie_found: true};
  const onCreated = event();
  const onChanged = event();
  const timers = new Map();
  const routingError = new Error("routing remove rejected");
  const target = {id: 204, state: "complete", filename: "/downloads/probe/code/report.csv"};
  let routingPrefix;
  let removeAttempts = 0;
  const context = vm.createContext({
    runId: "probe", runMode: "current", MODE_TEXT: {current: "当月"}, results: [], logLines,
    setStatus: (status) => statuses.push(status),
    log: (line) => logLines.push(line),
    switchOrg: async (_tabId, org) => switches.push(org.dir),
    sessionRecord: async () => session,
    saveJson: async (filename, value) => writes.push({filename, value: JSON.parse(JSON.stringify(value))}),
    setTimeout: (fn, delay) => {
      const id = Symbol("timer");
      timers.set(id, {fn, delay});
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    chrome: {
      storage: {session: {
        set: async ({routing}) => { routingPrefix = routing.prefix; },
        remove: async (key) => {
          assert.equal(key, "routing");
          removeAttempts += 1;
          throw routingError;
        },
      }},
      downloads: {
        onCreated, onChanged,
        search: async ({id}) => {
          assert.equal(id, target.id);
          return [target];
        },
      },
    },
  });
  vm.runInContext(exportRunSource + `
    globalThis.failure = (message, reason) => reason ? downloadError(message, reason) : new Error(message);
    globalThis.exportCsv = (trigger) => exportWith("probe/code", trigger);
    globalThis.start = (plan) => runExport(plan, 17);`, context);
  context.EXPORTERS = Object.fromEntries(["members", "spend", "code"].map((type) => [type, async (_tabId, org) => {
    clicked.push([org.dir, type]);
    if (org.dir === "first" && type === kind) {
      if (removeFails) {
        return context.exportCsv(async () => {
          assert.equal(routingPrefix, "probe/code");
          if (!downloadReason) onCreated.emit(target);
        });
      }
      throw context.failure(message, downloadReason);
    }
    return {filename: type + ".csv"};
  }]));
  const runPromise = context.start(plan);
  if (removeFails && downloadReason) {
    await flush();
    const active = [...timers.values()];
    assert.equal(active.length, 1);
    assert.equal(active[0].delay, 120000);
    active[0].fn();
  }
  await runPromise;

  assert.equal(removeAttempts, removeFails ? 1 : 0);
  assert.equal(timers.size + onCreated.listeners.size + onChanged.listeners.size, 0);
  assert.deepEqual(switches, stops ? ["first"] : ["first", "second", "third"]);
  assert.deepEqual(clicked, stops ? order.slice(0, 3) : order);
  const expected = order.map(([dir, type]) => {
    if (dir === "first" && type === kind) return {dir, kind: type, ok: false, reason: message};
    if (stops && dir !== "first") {
      return {dir, kind: type, ok: false, reason: "not processed after Claude Code download did not start"};
    }
    return {dir, kind: type, ok: true, filename: type + ".csv"};
  });
  assert.deepEqual(writes.map(({filename}) => filename), [
    ...order.map(() => "progress.json"), "session.json", "manifest.json",
  ]);
  assert.deepEqual(writes.at(-2).value, session);
  assert.equal(writes.at(-1).value.run_id, "probe");
  assert.equal(writes.at(-1).value.mode, "current");
  assert.deepEqual(writes.at(-1).value.results, expected);
  if (removeFails && downloadReason) {
    assert.ok(writes.at(-1).value.log.includes("routing not removed: routing remove rejected"));
  }
  for (const [index, {value}] of writes.slice(0, -2).entries()) {
    assert.equal(value.status, "running");
    assert.deepEqual(value.results, expected.slice(0, index + 1));
  }
  const failed = expected.filter(({ok}) => !ok).length;
  assert.ok(statuses.at(-1).endsWith(`完了（成功 ${expected.length - failed} 件・失敗 ${failed} 件）`));
  exportRunPassed.push(name);
}

(async () => {
  for (const name of ["normal", "immediate", "unrelated_first", "wrong_search", "late_response", "late_reject",
    "download_reject", "invalid_id", "search_reject", "interrupted", "timeout", "windows_path",
    "register_reject", "remove_reject", "download_remove_reject", "wrong_path"]) await checkSave(name);
  await checkBackground();
  await checkConcurrent();
  for (const name of ["not_started", "not_finished", "slow_start", "trigger_error"]) await checkCsv(name);
  for (const scenario of [
    {name: "code_not_started", kind: "code", message: "download did not start",
      downloadReason: "download did not start", stops: true},
    {name: "code_not_finished", kind: "code", message: "download did not finish within 120s",
      downloadReason: "download did not finish", stops: false},
    {name: "code_plain_error", kind: "code", message: "download did not start", stops: false},
    {name: "members_not_started", kind: "members", message: "download did not start",
      downloadReason: "download did not start", stops: false},
    {name: "spend_not_started", kind: "spend", message: "download did not start",
      downloadReason: "download did not start", stops: false},
    {name: "code_not_started_and_remove_failed", kind: "code", message: "download did not start",
      downloadReason: "download did not start", stops: true, removeFails: true},
    {name: "code_only_remove_failed", kind: "code", message: "routing remove rejected",
      stops: false, removeFails: true},
  ]) await checkExportRun(scenario);
  console.log(JSON.stringify({passed, csvPassed, exportRunPassed}));
})().catch((error) => { console.error(error); process.exitCode = 1; });
