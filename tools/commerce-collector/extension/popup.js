import { captureProduct } from './fastmoss.mjs';

const button = document.querySelector('#collect');
const status = document.querySelector('#status');
button.onclick = async () => {
  button.disabled = true;
  status.textContent = '正在读取商品页…';
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: captureProduct
    });
    if (!result?.productId) throw new Error('请打开已加载的 FastMoss 中文商品详情页');
    const file = new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' });
    const href = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = href;
    link.download = `fastmoss-${result.productId}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 10000);
    status.textContent = '已提交浏览器下载';
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
};
