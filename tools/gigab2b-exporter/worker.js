const openExport = tabId => chrome.tabs.create({
  url: chrome.runtime.getURL('export.html') + '?tab=' + tabId
});

chrome.action.onClicked.addListener(({ id }) => {
  if (Number.isInteger(id)) openExport(id).catch(console.error);
});

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (message?.type !== 'open-giga-export' || sender.frameId !== 0 || !Number.isInteger(sender.tab?.id)) return;
  let source;
  try { source = new URL(sender.url); } catch { return; }
  if (source.protocol !== 'https:' ||
      !(source.hostname === 'gigab2b.com' || source.hostname.endsWith('.gigab2b.com'))) return;
  openExport(sender.tab.id).then(
    () => respond({ ok: true }),
    () => respond({ ok: false })
  );
  return true;
});
