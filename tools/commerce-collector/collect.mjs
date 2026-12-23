import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { chromium } from 'playwright';
import { captureProduct } from './extension/fastmoss.mjs';

const adapters = [{
  matches: url => url.origin === 'https://www.fastmoss.com' &&
    /^\/zh\/e-commerce\/detail\/\d+\/?$/.test(url.pathname),
  capture: captureProduct
}];
const profile = resolve(process.env.LOCALAPPDATA, 'Google/Chrome/User Data/DevToolsActivePort');
const [port, path] = (await readFile(profile, 'utf8')).trim().split(/\r?\n/);
if (!/^\d+$/.test(port) || !path?.startsWith('/devtools/browser/')) {
  throw new Error('Chrome 调试入口无效');
}
const browser = await chromium.connectOverCDP(`ws://127.0.0.1:${port}${path}`);
const db = new DatabaseSync('products.sqlite');
try {
  db.exec('CREATE TABLE IF NOT EXISTS products (adapter TEXT, product_id TEXT, snapshot TEXT, PRIMARY KEY(adapter, product_id))');
  const save = db.prepare('INSERT INTO products VALUES (?, ?, ?) ON CONFLICT(adapter, product_id) DO UPDATE SET snapshot=excluded.snapshot');
  const pages = browser.contexts().flatMap(context => context.pages());
  const jobs = pages.flatMap(page => {
    const adapter = adapters.find(item => item.matches(new URL(page.url())));
    return adapter ? [{ page, adapter }] : [];
  });
  if (!jobs.length) throw new Error('没有打开支持的商品详情页');
  for (const [index, {page, adapter}] of jobs.entries()) {
    try {
      const record = await page.evaluate(adapter.capture);
      save.run(record.adapter, record.productId, JSON.stringify(record));
      console.log(`[${index + 1}/${jobs.length}] ${record.productId}`);
    } catch {
      console.error(`[${index + 1}/${jobs.length}] 页面采集失败`);
      process.exitCode = 1;
    }
  }
  const records = db.prepare('SELECT snapshot FROM products ORDER BY adapter, product_id').all().map(row => JSON.parse(row.snapshot));
  await writeFile('products.json', JSON.stringify(records, null, 2));
  const fields = ['adapter','productId','url','capturedAt','title','sections','thumbnailCount'];
  const cell = value => {
    const text = Array.isArray(value) ? value.join(' / ') : String(value ?? '');
    return '"' + text.replace(/^[\s]*[=+@-]/, match => "'" + match).replaceAll('"', '""') + '"';
  };
  const lines = records.map(row => fields.map(field => cell(row[field])).join(','));
  await writeFile('products.csv', '\uFEFF' + [fields.join(','), ...lines].join('\r\n') + '\r\n');
} finally {
  db.close();
  await browser.close();
}
