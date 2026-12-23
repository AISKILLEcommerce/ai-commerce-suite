import { makeZip } from './zip.mjs';
import { parseEuro, platformFee, pricing } from './pricing.mjs';

const $ = id => document.getElementById(id);
const tabId = Number(new URLSearchParams(location.search).get('tab'));
const isGiga = value => {
  try {
    const { protocol, hostname } = new URL(value);
    return protocol === 'https:' && (hostname === 'gigab2b.com' || hostname.endsWith('.gigab2b.com'));
  } catch { return false; }
};
const form = $('pricing');
const field = name => form.elements.namedItem(name);
const value = name => field(name).value;
const set = (name, value) => { field(name).value = value ?? ''; };
const number = name => field(name).valueAsNumber;
const euro = value => new Intl.NumberFormat('de-DE', { style: 'currency', currency: 'EUR' }).format(value);
const percent = value => (value * 100).toFixed(2) + '%';
let product;
let priceResult;
let pricingSource = '';

const rateFields = [
  ['commission', '平台佣金 %'], ['affiliate', '达人佣金 %'], ['vat', '德国 VAT %'],
  ['vatShare', 'VAT 承担比例 %'], ['fx', '汇率 RMB/EUR'], ['fxLoss', '汇损率 %'],
  ['returns', '退货率 %'], ['returnCost', '退货处理费 € / 退货单']
];
for (const [name, title] of rateFields) {
  const input = Object.assign(document.createElement('input'), { name, type: 'number', min: '0', step: 'any', required: true });
  const label = document.createElement('label');
  label.append(title, input);
  $('rate-fields').append(label);
}
const rateData = await fetch('./rates.json').then(response => response.json());

function applyDefaults() {
  for (const [name, amount] of Object.entries(rateData.defaults)) {
    set(name, name === 'fx' ? amount : Number((amount * 100).toFixed(8)));
  }
  set('returnCost', 0);
  set('other', 0);
  set('shipping', 0);
  set('ads', 0);
}

function toggleLogistics() {
  const platform = value('mode') === 'platform';
  $('platform-fields').hidden = !platform;
  $('manual-field').hidden = platform;
  field('weight').disabled = !platform;
  field('weight').required = platform;
  field('delivery').disabled = !platform || value('order') === 'CBT';
  field('fee').disabled = platform;
}
function invalidatePrice() {
  priceResult = undefined;
  $('result').hidden = true;
  $('pricing-status').textContent = '';
}
function useProduct() {
  if (!product) return;
  applyDefaults();
  pricingSource = product.source + '\n' + product.sku;
  $('preset').value = '';
  set('currency', 'EUR');
  set('mode', 'manual');
  set('cost', parseEuro(product.price));
  set('fee', parseEuro(product.dropshipFee));
  toggleLogistics();
  invalidatePrice();
  if (value('cost') === '' || value('fee') === '') {
    $('pricing-status').textContent = '网页未提供其中一项欧元报价，请手填对应金额。';
  }
}
function usePreset() {
  const preset = rateData.products.find(entry => entry.sku === $('preset').value);
  if (!preset) return;
  pricingSource = 'workbook';
  applyDefaults();
  for (const name of ['weight', 'order', 'tier', 'delivery', 'shipping', 'returnCost', 'ads', 'cost', 'other', 'fx']) {
    set(name, preset[name]);
  }
  for (const name of ['commission', 'affiliate', 'returns']) set(name, Number((preset[name] * 100).toFixed(8)));
  set('currency', 'RMB');
  set('mode', 'platform');
  toggleLogistics();
  invalidatePrice();
}
for (const entry of rateData.products) {
  $('preset').add(new Option(entry.sku + ' · ' + entry.title, entry.sku));
}
applyDefaults();
toggleLogistics();
$('preset').addEventListener('change', usePreset);
$('fill-giga').addEventListener('click', useProduct);
form.addEventListener('input', invalidatePrice);
form.addEventListener('change', toggleLogistics);
form.addEventListener('invalid', event => {
  $('pricing-status').textContent = '请检查必填项和数值范围。费率设置中的输入框可展开修改。';
  if ($('rate-fields').contains(event.target)) event.target.closest('details').open = true;
}, true);

form.addEventListener('submit', event => {
  event.preventDefault();
  invalidatePrice();
  try {
    const costFields = ['cost', 'other', 'shipping', 'ads', 'returnCost', 'fx'];
    const input = Object.fromEntries(costFields.map(name => [name, number(name)]));
    for (const name of ['commission', 'affiliate', 'vat', 'vatShare', 'fxLoss', 'returns']) input[name] = number(name) / 100;
    input.currency = value('currency');
    input.fee = value('mode') === 'manual' ? number('fee') : platformFee(rateData.rates, {
      weight: number('weight'), order: value('order'), tier: value('tier'), delivery: value('delivery')
    });
    const target = number('target') / 100;
    const result = pricing(input, target);
    priceResult = { ...result, target, pricingSource };
    const heading = document.createElement('strong');
    heading.textContent = '目标含税售价 ' + euro(result.targetPrice);
    const line = document.createElement('p');
    line.textContent = '广告后净利率 ' + percent(result.margin) + ' · 预计净利润 ¥' +
      result.profitRmb.toFixed(2) + ' / 单 · 保本售价 ' + euro(result.breakEven);
    const fees = document.createElement('p');
    fees.textContent = '已计入物流费 ' + euro(result.fee) + ' / 单';
    $('result').replaceChildren(heading, line, fees);
    $('result').hidden = false;
  } catch (error) {
    $('pricing-status').textContent = error.message;
  }
});

async function scan() {
  $('scan').disabled = true;
  $('product').hidden = true;
  $('fill-giga').disabled = true;
  $('scan-status').textContent = '正在识别商品、逐张读取轮播大图并加载详情图…';
  $('download-status').textContent = '';
  product = undefined;
  try {
    if (!tabId || !isGiga((await chrome.tabs.get(tabId)).url)) {
      throw new Error('请在登录后的 GigaB2B 商品详情页点击扩展图标。定价工具可以单独使用。');
    }
    const target = { tabId };
    await chrome.scripting.executeScript({ target, files: ['scan.js'] });
    const [response] = await chrome.scripting.executeScript({ target, func: () => globalThis.scanGigaProduct()
      .then(product => ({ product }), error => ({ error: error.message })) });
    if (!response?.result?.product) throw new Error(response?.result?.error || '商品未读取，请重新打开扩展。');
    product = response.result.product;
    $('title').textContent = product.title;
    $('title').hidden = !product.title;
    $('manual-title-row').hidden = !!product.title;
    $('manual-title').value = '';
    $('sku').textContent = product.sku || '未识别';
    $('price').textContent = product.price || '页面未显示或未识别';
    $('fee').textContent = product.dropshipFee || '页面未显示或未识别';
    $('images').textContent = '主图 ' + product.main.length + ' · 详情图 ' + product.detail.length;
    $('product').hidden = false;
    $('fill-giga').disabled = false;
    const notes = [];
    if (!product.title) notes.push('标题未识别，可手动补填。');
    if (!product.main.length && !product.detail.length) {
      notes.push('暂未识别到图片，仍可下载商品 CSV。');
    } else if (!product.detail.length) {
      notes.push('当前未识别到详情图。可在商品页点开 Product Info，再重新扫描。');
    }
    $('scan-status').textContent = notes.join(' ');
    if (!pricingSource || pricingSource.startsWith('https://')) useProduct();
  } catch (error) {
    $('scan-status').textContent = error.message;
  } finally {
    $('scan').disabled = false;
  }
}

function exportCsv(item, counts = [item.main.length, item.detail.length]) {
  const headers = ['标题', 'SKU', 'Item Code', 'GigaB2B 单价（原文）', '预计代发费（原文）',
    'GigaB2B 单价 EUR', '预计代发费 EUR', '商品链接', '主图数', '详情图数'];
  const data = [item.title, item.sku, item.itemCode, item.price, item.dropshipFee,
    parseEuro(item.price), parseEuro(item.dropshipFee), item.source, ...counts];
  if (priceResult?.pricingSource === item.source + '\n' + item.sku) {
    headers.push('目标净利率', 'TikTok 含税目标售价 EUR', '目标售价净利率', '预计净利润 RMB/单', '保本售价 EUR');
    data.push(percent(priceResult.target), priceResult.targetPrice.toFixed(2), percent(priceResult.margin),
      priceResult.profitRmb.toFixed(2), priceResult.breakEven.toFixed(2));
  }
  const cell = value => {
    let text = String(value ?? '');
    if (/^[\s\uFEFF]*[=+@-]/.test(text) && !/^-\d+(?:\.\d+)?$/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  };
  return '\uFEFF' + [headers, data].map(row => row.map(cell).join(',')).join('\r\n') + '\r\n';
}
const baseName = item => 'GigaB2B_' + (item.sku || '商品').replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 85);

async function save(blob, filename) {
  const url = URL.createObjectURL(blob);
  try {
    await chrome.downloads.download({ url, filename, conflictAction: 'uniquify', saveAs: false });
    setTimeout(() => URL.revokeObjectURL(url), 120000);
  } catch (error) {
    URL.revokeObjectURL(url);
    throw error;
  }
}
const maxImage = 35 * 1024 * 1024;
function imageExtension(data) {
  const starts = values => values.every((byte, index) => data[index] === byte);
  if (starts([0xff, 0xd8, 0xff])) return 'jpg';
  if (starts([137, 80, 78, 71, 13, 10, 26, 10])) return 'png';
  const head = new TextDecoder().decode(data.subarray(0, 32));
  if (head.startsWith('GIF87a') || head.startsWith('GIF89a')) return 'gif';
  if (head.startsWith('RIFF') && head.slice(8, 12) === 'WEBP') return 'webp';
  if (head.slice(4, 8) === 'ftyp' && /avif|avis/.test(head)) return 'avif';
  if (head.startsWith('BM')) return 'bmp';
  return '';
}
async function readImage(url, source) {
  let bytes;
  try {
    const response = await fetch(url, { credentials: 'omit', signal: AbortSignal.timeout(12000) });
    if (!response.ok || Number(response.headers.get('content-length')) > maxImage) throw new Error('无法读取图片');
    const blob = await response.blob();
    if (blob.size > maxImage) throw new Error('单张图片超过 35 MB');
    bytes = new Uint8Array(await blob.arrayBuffer());
    if (imageExtension(bytes)) return bytes;
  } catch {}
  if (new URL(url).origin !== new URL(source).origin) return null;
  try {
    const [result] = await chrome.scripting.executeScript({ target: { tabId }, args: [url, source, maxImage],
      func: async (url, source, maxImage) => {
        if (location.href !== source || new URL(url).origin !== location.origin) return null;
        try {
          const response = await fetch(url, { credentials: 'same-origin', signal: AbortSignal.timeout(10000) });
          if (!response.ok || Number(response.headers.get('content-length')) > maxImage) return null;
          const blob = await response.blob();
          if (blob.size > maxImage) return null;
          return await new Promise(resolve => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(',')[1]);
            reader.onerror = () => resolve(null);
            reader.readAsDataURL(blob);
          });
        } catch { return null; }
      }
    });
    return result?.result ? Uint8Array.from(atob(result.result), character => character.charCodeAt(0)) : null;
  } catch { return null; }
}
const originsFor = item => [...new Set([...item.main, ...item.detail].flat()
  .filter(url => !isGiga(url)).map(url => new URL(url).origin + '/*'))];

async function imageSize(bytes) {
  try {
    const bitmap = await createImageBitmap(new Blob([bytes]));
    const size = { width: bitmap.width, height: bitmap.height, area: bitmap.width * bitmap.height };
    bitmap.close();
    return size;
  } catch { return { width: 0, height: 0, area: 0 }; }
}

async function bestImage(choices, source) {
  let best;
  for (const url of choices) {
    const bytes = await readImage(url, source);
    const extension = bytes && imageExtension(bytes);
    if (!extension) continue;
    const size = await imageSize(bytes);
    if (!best || size.area > best.area) best = { bytes, extension, ...size };
  }
  return best;
}

async function zipExport() {
  const item = { ...product, title: product.title || $('manual-title').value.trim() };
  const buttons = ['download', 'scan', 'csv'];
  buttons.forEach(id => { $(id).disabled = true; });
  try {
    const origins = originsFor(item);
    if (origins.length) {
      // Request only the origins present among the images on this page.
      try { await chrome.permissions.request({ origins }); } catch {}
    }
    const entries = [];
    const failures = [];
    const lowResolution = [];
    const resolutions = [];
    const counts = [0, 0];
    const jobs = [['主图', item.main], ['详情图', item.detail]].flatMap(([folder, list], group) =>
      list.map((choices, index) => ({ folder, group, choices, index })));
    const seen = [new Set(), new Set()];
    let totalBytes = 0;
    for (let start = 0; start < jobs.length; start += 4) {
      $('download-status').textContent = '正在下载图片 ' + start + ' / ' + jobs.length;
      const batch = jobs.slice(start, start + 4);
      const results = await Promise.all(batch.map(job => bestImage(job.choices, item.source)));
      for (const [index, result] of results.entries()) {
        const job = batch[index];
        if (!result) { failures.push(job.folder + ' ' + (job.index + 1) + ' · ' + job.choices[0]); continue; }
        const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', result.bytes))).join(',');
        if (seen[job.group].has(hash)) continue;
        if (totalBytes + result.bytes.length > 450 * 1024 * 1024) {
          failures.push(job.folder + ' ' + (job.index + 1) + ' · 超出 450 MB 打包上限 · ' + job.choices[0]);
          continue;
        }
        seen[job.group].add(hash);
        totalBytes += result.bytes.length;
        const sequence = String(++counts[job.group]).padStart(2, '0');
        const isSmall = result.area > 0 && Math.max(result.width, result.height) < 500;
        const filename = (isSmall ? '低分辨率/' : '') + job.folder + '/' + sequence + '.' + result.extension;
        entries.push({ name: filename, data: result.bytes });
        resolutions.push([filename, result.width || '', result.height || ''].join(','));
        if (isSmall) lowResolution.push(filename);
      }
    }
    entries.unshift({ name: '商品资料.csv', data: exportCsv(item, counts) });
    if (resolutions.length) entries.push({ name: '图片尺寸.csv',
      data: '\uFEFF文件,宽度 px,高度 px\r\n' + resolutions.join('\r\n') + '\r\n' });
    if (failures.length) entries.push({ name: '未下载图片.txt', data: failures.join('\r\n') });
    await save(makeZip(entries), baseName(item) + '.zip');
    $('download-status').textContent = '已发起 ZIP 下载。主图 ' + counts[0] + ' 张，详情图 ' + counts[1] +
      ' 张。' + (lowResolution.length ? '其中 ' + lowResolution.length + ' 张长边不足 500 像素，已放入低分辨率目录。' : '') + (failures.length ? '有 ' + failures.length + ' 项未下载，见压缩包内的清单。' : '');
  } catch (error) {
    $('download-status').textContent = '打包失败。' + error.message;
  } finally {
    buttons.forEach(id => { $(id).disabled = false; });
  }
}

$('scan').addEventListener('click', scan);
$('download').addEventListener('click', zipExport);
$('csv').addEventListener('click', async () => {
  try {
    await save(new Blob([exportCsv({ ...product, title: product.title || $('manual-title').value.trim() })], { type: 'text/csv;charset=utf-8' }), baseName(product) + '.csv');
    $('download-status').textContent = '已发起商品 CSV 下载。';
  } catch (error) { $('download-status').textContent = error.message; }
});
scan();
