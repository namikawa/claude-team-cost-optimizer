// 合成の検証用。起動したら操作のページを 1 回だけ開き、保存先を決める時点で見える値を記録する。
importScripts("config.js");

async function openCtl() {
  const { opened } = await chrome.storage.session.get("opened");
  if (opened) return;
  await chrome.storage.session.set({ opened: true });
  await chrome.tabs.create({ url: chrome.runtime.getURL("ctl.html"), active: false });
}
chrome.runtime.onInstalled.addListener(openCtl);
chrome.runtime.onStartup.addListener(openCtl);

// 本番の振り分けと同じ位置で、ページが作った blob だけを routed/ へ入れる
chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
  const fromPage = typeof item.url === "string" && item.url.startsWith(`blob:${PROBE.origin}/`);
  chrome.storage.session.get("naming").then(({ naming = [] }) => {
    naming.push({
      at: Date.now(), id: item.id, url: item.url, finalUrl: item.finalUrl, referrer: item.referrer,
      startTime: item.startTime,
      filename: item.filename, byExtensionId: item.byExtensionId || null, routed: fromPage,
    });
    return chrome.storage.session.set({ naming });
  }).catch(() => {}).finally(() => {
    if (fromPage) suggest({ filename: `routed/${item.filename}`, conflictAction: "overwrite" });
    else suggest();
  });
  return true;
});
