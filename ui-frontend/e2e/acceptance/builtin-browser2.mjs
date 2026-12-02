// 内置浏览器复测：两页历史 → 后退/前进 → 历史面板 → 缩放菜单
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, resetLogs, summarize } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'builtin-browser2.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 600));
};
const addr = () => page.locator('[data-testid="browser-address"]').first().inputValue().catch(() => '');
const textOf = (sid) => page.evaluate(async (s) => (await (await fetch(`/api/browser/sessions/${encodeURIComponent(s)}/text`)).json())?.data || null, sid);

resetLogs(logs);
await goto(page, '/chapters/1794659231374', { wait: 9000 });
await page.locator('button[aria-label="浏览器"]').first().click();
await page.waitForTimeout(3000);
const sid = (page.url().match(/browser\/([^/?#]+)/) || [])[1];
const input = page.locator('[data-testid="browser-address"]').first();

async function nav(u) {
  await input.click();
  await input.fill(u);
  await page.keyboard.press('Enter');
  await page.waitForTimeout(5000);
  const t = await textOf(sid);
  return { address: await addr(), url: t?.url, head: (t?.content || t?.text || '').slice(0, 120) };
}
rec('B2-nav1', await nav('http://127.0.0.1:8123/api/health'));
rec('B2-nav2', await nav('http://127.0.0.1:8123/api/agent/status'));
await shot(page, 'B2-agent-status');

await page.locator('[data-testid="browser-btn-back"]').first().click();
await page.waitForTimeout(4000);
rec('B2-back', { address: await addr(), text: await textOf(sid) });
await shot(page, 'B2-back');

await page.locator('[data-testid="browser-btn-forward"]').first().click();
await page.waitForTimeout(4000);
rec('B2-forward', { address: await addr(), text: await textOf(sid) });

// 关闭可能残留的收藏夹弹层
await page.keyboard.press('Escape');
await page.waitForTimeout(500);
await page.mouse.click(700, 500);
await page.waitForTimeout(500);

const hist = page.locator('[data-testid="browser-btn-history"]').first();
if (await hist.count()) {
  await hist.click();
  await page.waitForTimeout(1500);
  const t = await page.evaluate(() => {
    const candidates = [...document.querySelectorAll('.ant-drawer-open, .ant-popover, .ant-dropdown, [class*="history"]')];
    return candidates.map((e) => (e.innerText || '').trim()).filter(Boolean).join('\n---\n').slice(0, 800);
  });
  rec('B2-history', { text: t });
  await shot(page, 'B2-history');
  await page.keyboard.press('Escape');
} else rec('B2-history', { found: false });

await page.waitForTimeout(500);
const zoom = page.locator('[data-testid="browser-btn-zoom"]').first();
if (await zoom.count()) {
  await zoom.click();
  await page.waitForTimeout(1200);
  const t = await page.evaluate(() => [...document.querySelectorAll('.ant-dropdown:not(.ant-dropdown-hidden), .ant-popover:not(.ant-popover-hidden)')].map((e) => (e.innerText || '').trim()).join('\n').slice(0, 400));
  rec('B2-zoom', { aria: await zoom.getAttribute('aria-label'), text: t });
  await shot(page, 'B2-zoom');
}
rec('B2-errors', summarize(logs));
await browser.close();
