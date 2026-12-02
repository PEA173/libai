// 内置浏览器：新建标签 → 地址栏访问 → 前进/后退/刷新/主页 → 收藏/历史/缩放
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'builtin-browser.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 700));
};
const sessionText = (id) =>
  page.evaluate(async (sid) => {
    const r = await fetch(`/api/browser/sessions/${encodeURIComponent(sid)}/text`);
    const j = await r.json();
    return { status: r.status, data: j?.data || j };
  }, id);

resetLogs(logs);
await goto(page, '/chapters/1794659231374', { wait: 9000 });
await page.locator('button[aria-label="浏览器"]').first().click();
await page.waitForTimeout(3000);
let url = page.url();
rec('BROWSER-open', { url, errors: summarize(logs) });
await shot(page, 'BROWSER-open');
const sid = (url.match(/browser\/([^/?#]+)/) || [])[1];
rec('BROWSER-session', { sid });

if (sid) {
  await page.waitForTimeout(3000);
  const bar = await page.evaluate(() => ({
    toolbar: document.querySelector('[data-testid="browser-toolbar"]')?.innerText?.slice(0, 300) || '',
    address: document.querySelector('[data-testid="browser-address"]')?.value || '',
    canvas: document.querySelectorAll('[data-testid="browser-page"] canvas').length,
    backDisabled: document.querySelector('[data-testid="browser-btn-back"]')?.hasAttribute('disabled'),
  }));
  rec('BROWSER-toolbar', bar);

  // 地址栏访问本地健康接口
  const addr = page.locator('[data-testid="browser-address"]').first();
  await addr.click();
  await addr.fill('http://127.0.0.1:8123/api/health');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(7000);
  const t1 = await sessionText(sid);
  await shot(page, 'BROWSER-health');
  rec('BROWSER-navigate', { address: await addr.inputValue(), text: { url: t1.data?.url, title: t1.data?.title, head: (t1.data?.content || t1.data?.text || '').slice(0, 200) }, errors: summarize(logs) });

  // 后退
  await page.locator('[data-testid="browser-btn-back"]').first().click();
  await page.waitForTimeout(3000);
  const t2 = await sessionText(sid);
  rec('BROWSER-back', { url: t2.data?.url, title: t2.data?.title });
  // 前进
  await page.locator('[data-testid="browser-btn-forward"]').first().click();
  await page.waitForTimeout(3000);
  const t3 = await sessionText(sid);
  rec('BROWSER-forward', { url: t3.data?.url, title: t3.data?.title });

  // 刷新
  resetLogs(logs);
  await page.locator('[data-testid="browser-btn-reload"]').first().click().catch(() => {});
  await page.waitForTimeout(3000);
  rec('BROWSER-reload', { api: logs.api.filter((a) => a.url.includes('/browser/')), errors: summarize(logs) });

  // 收藏
  const bmBtn = page.locator('[data-testid="browser-btn-bookmark"]').first();
  if (await bmBtn.count()) {
    await bmBtn.click();
    await page.waitForTimeout(1500);
    rec('BROWSER-bookmark-add', { aria: await bmBtn.getAttribute('aria-label') });
    await shot(page, 'BROWSER-bookmark');
  }
  const bmList = page.locator('[data-testid="browser-btn-bookmarks"]').first();
  if (await bmList.count()) {
    await bmList.click();
    await page.waitForTimeout(1200);
    const t = await page.evaluate(() => [...document.querySelectorAll('[class*="bookmark"], [class*="popover"], [class*="dropdown"]')].map((e) => (e.innerText || '').trim()).filter(Boolean).join('\n').slice(0, 600));
    rec('BROWSER-bookmarks-list', { text: t });
    await shot(page, 'BROWSER-bookmarks-list');
    await page.keyboard.press('Escape');
  }

  // 历史
  const hist = page.locator('[data-testid="browser-btn-history"]').first();
  if (await hist.count()) {
    await hist.click();
    await page.waitForTimeout(1200);
    const t = await page.evaluate(() => (document.querySelector('[class*="history"], .ant-drawer-open, .ant-popover')?.innerText || '').slice(0, 600));
    rec('BROWSER-history', { text: t });
    await shot(page, 'BROWSER-history');
    await page.keyboard.press('Escape');
  }

  // 缩放
  const zoom = page.locator('[data-testid="browser-btn-zoom"]').first();
  if (await zoom.count()) {
    await zoom.click();
    await page.waitForTimeout(1000);
    const t = await page.evaluate(() => (document.querySelector('.ant-dropdown, .ant-popover')?.innerText || '').slice(0, 400));
    rec('BROWSER-zoom', { text: t });
    await shot(page, 'BROWSER-zoom');
  }
  rec('BROWSER-final', { apiCount: logs.api.length, apiErrors: summarize(logs).apiErrors, failed: summarize(logs).failedRequests });
}
await browser.close();
