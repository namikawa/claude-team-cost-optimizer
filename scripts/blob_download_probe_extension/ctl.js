// 合成の検証の本体。作業用のタブ 1 つを使い回し（本番と同じ）、ケースごとに
// 「遅れて届くダウンロードを起こす → 2 秒後にページを捨てる操作 → 届くかを見る」を行う。
const origin = PROBE.origin;
const DELAY = 6000;    // サーバーが応答を遅らせる時間
const AT = 2000;       // 押してから、ページを捨てる操作までの時間
const OBSERVE = 4000;  // 応答の時刻の後に見続ける時間
// [名前, ダウンロードの形, ページを捨てる操作]
const CASES = [
  ["blob_none", "blob", "none"],
  ["blob_other", "blob", "other"],
  ["blob_same", "blob", "same"],
  ["blob_blank", "blob", "blank"],
  ["blob_close", "blob", "close"],
  ["link_none", "link", "none"],
  ["link_other", "link", "other"],
  ["link_close", "link", "close"],
  ["nav_none", "nav", "none"],
  ["nav_other", "nav", "other"],
];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const logEl = document.getElementById("log");
const lines = [];
const log = (message) => {
  const line = `${new Date().toISOString().slice(11, 23)} ${message}`;
  lines.push(line);
  logEl.textContent += line + "\n";
};
let current = "setup";
const created = [];
chrome.downloads.onCreated.addListener((item) => {
  created.push({
    at: Date.now(), during: current, id: item.id, url: item.url, finalUrl: item.finalUrl,
    referrer: item.referrer, filename: item.filename, mime: item.mime, startTime: item.startTime,
    byExtensionId: item.byExtensionId || null,
  });
  log(`onCreated id=${item.id} during=${current} url=${String(item.url).slice(0, 48)}`);
});

// タブ内で実行する（外側の変数を参照しない）
function startDownload(name, kind, delay) {
  if (kind === "blob") {
    fetch(`/data?case=${name}&delay=${delay}`).then((r) => r.blob()).then((blob) => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `probe_${name}.csv`;
      document.body.append(a);
      a.click();
      navigator.sendBeacon(`/event?case=${name}&e=blob_clicked`);
    }, () => navigator.sendBeacon(`/event?case=${name}&e=fetch_error`));
  } else if (kind === "link") {
    const a = document.createElement("a");
    a.href = `/download?case=${name}&delay=${delay}`;
    a.download = "";
    document.body.append(a);
    a.click();
  } else if (kind === "nav") {
    location.href = `/download?case=${name}&delay=${delay}`;
  }
  return true;
}

async function waitComplete(tabId, url) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const tab = await chrome.tabs.get(tabId);
    if (tab.status === "complete" && tab.url === url) return;
    await sleep(100);
  }
  throw new Error("page did not load");
}

async function main() {
  log(`start ${origin}`);
  let tab = await chrome.tabs.create({ url: "about:blank", active: true });
  const rows = [];
  for (const [name, kind, action] of CASES) {
    current = name;
    const row = { case: name, kind, action, started: Date.now() };
    rows.push(row);
    try {
      if (!tab) tab = await chrome.tabs.create({ url: "about:blank", active: true });
      const page = `${origin}/page?case=${name}`;
      await chrome.tabs.update(tab.id, { url: page });
      await waitComplete(tab.id, page);
      await sleep(500);
      row.before_click = Date.now();
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: startDownload, args: [name, kind, DELAY] });
      row.clicked = Date.now();
      await sleep(AT);
      if (action === "other") await chrome.tabs.update(tab.id, { url: `${origin}/other?case=${name}` });
      else if (action === "same") await chrome.tabs.update(tab.id, { url: page });
      else if (action === "blank") await chrome.tabs.update(tab.id, { url: "about:blank" });
      else if (action === "close") {
        await chrome.tabs.remove(tab.id);
        tab = null;
      }
      row.acted = Date.now();
      await sleep(DELAY - AT + OBSERVE);
      if (tab) {
        const now = await chrome.tabs.get(tab.id);
        row.tab_url_after = now.url;
        row.tab_status_after = now.status;
      }
    } catch (e) {
      row.error = String(e && e.message ? e.message : e);
      log(`case ${name} error ${row.error}`);
    }
    log(`case ${name} done`);
  }
  current = "drain";
  await sleep(8000);
  const items = (await chrome.downloads.search({})).map((item) => ({
    id: item.id, url: item.url, finalUrl: item.finalUrl, referrer: item.referrer, filename: item.filename,
    state: item.state, error: item.error || null, mime: item.mime, fileSize: item.fileSize,
    startTime: item.startTime, endTime: item.endTime || null, byExtensionId: item.byExtensionId || null,
  }));
  const { naming = [] } = await chrome.storage.session.get("naming");
  const body = JSON.stringify({ userAgent: navigator.userAgent, rows, created, items, naming, log: lines });
  await fetch(`${origin}/record`, { method: "POST", headers: { "Content-Type": "text/plain" }, body });
  log("recorded");
}

main().catch(async (e) => {
  log(`FATAL ${e && e.stack ? e.stack : e}`);
  try {
    await fetch(`${origin}/record`, {
      method: "POST", headers: { "Content-Type": "text/plain" },
      body: JSON.stringify({ fatal: String(e && e.message ? e.message : e), created, log: lines }),
    });
  } catch (_) {
    // 記録できなければ、実行側の時間切れで分かる
  }
});
