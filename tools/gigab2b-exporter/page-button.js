(() => {
  const host = document.createElement('div');
  // Shadow DOM keeps the control independent of the marketplace's styles.
  const ui = host.attachShadow({ mode: 'closed' });
  const style = document.createElement('style');
  style.textContent = `
    :host {
      all: initial !important;
      position: fixed !important;
      z-index: 2147483000 !important;
      bottom: max(24px, env(safe-area-inset-bottom)) !important;
      left: max(20px, env(safe-area-inset-left)) !important;
      display: block !important;
      max-width: calc(100vw - 40px) !important;
      color-scheme: light;
      font-family: system-ui, "Microsoft YaHei", sans-serif;
    }
    button {
      box-sizing: border-box;
      padding: 11px 17px;
      border: 1px solid #084c48;
      border-radius: 9px;
      background: #0e5b53;
      color: white;
      box-shadow: 0 3px 12px #0b3c3a30;
      font: 650 14px/1.4 system-ui, "Microsoft YaHei", sans-serif;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    button:hover { background: #084c48; }
    button:disabled { cursor: wait; }
    button:focus-visible { outline: 3px solid #167e74; outline-offset: 3px; }
    [role="status"] {
      color: #173532;
      background: white;
      border: 1px solid #ccdeda;
      border-radius: 6px;
      padding: 7px 9px;
      margin-top: 5px;
      font-size: 13px;
    }
  `;
  const button = document.createElement('button');
  button.type = 'button';
  button.title = '打开图片、商品资料下载和德国 TikTok Shop 定价';
  button.textContent = '下载商品资料';
  const status = document.createElement('div');
  status.setAttribute('role', 'status');
  status.hidden = true;
  ui.append(style, button, status);

  button.addEventListener('click', async event => {
    if (!event.isTrusted || button.disabled) return;
    button.disabled = true;
    status.hidden = true;
    try {
      const result = await chrome.runtime.sendMessage({ type: 'open-giga-export' });
      if (!result?.ok) throw new Error(result?.error);
    } catch {
      status.textContent = '无法打开下载页。请刷新商品页后重试。';
      status.hidden = false;
    } finally {
      button.disabled = false;
    }
  });

  const itemCode = /(?:item\s*code|artikel\s*(?:nummer|code)|商品编码)\s*[:：]\s*[a-z0-9][\w.-]{1,79}(?=\s|$)/i;
  function syncButton() {
    const body = document.body;
    if (!body) return;
    const route = new URLSearchParams(location.search).get('route');
    const productRoute = /^(?:product|goods)\/(?:product|detail|details)(?:\/index)?$/i.test(route || '');
    const details = itemCode.test(body.innerText || '') ||
      (productRoute && !!document.querySelector('[itemtype$="/Product"], meta[property="og:type"][content="product"]'));
    if (details && !host.isConnected) {
      body.append(host);
    } else if (!details && host.isConnected) {
      host.remove();
    }
  }

  let scheduled = false;
  function scheduleSync() {
    if (scheduled) return;
    scheduled = true;
    setTimeout(() => {
      scheduled = false;
      syncButton();
    }, 150);
  }
  syncButton();
  new MutationObserver(records => {
    // Mounting or removing our own control is irrelevant to product detection.
    const pageChanged = records.some(record => record.type === 'characterData' ||
      [...record.addedNodes, ...record.removedNodes].some(node => node !== host));
    if (pageChanged) scheduleSync();
  }).observe(document.documentElement, { subtree: true, childList: true, characterData: true });
  window.addEventListener('popstate', scheduleSync);
})();
