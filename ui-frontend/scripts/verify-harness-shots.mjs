import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const OUT = path.resolve('..', 'docs', 'audit', 'harness-parity-2026-10', 'screenshots');
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({
  headless: true,
  executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });

async function shot(name, fullPage = true) {
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(OUT, name), fullPage });
  console.log('shot', name);
}

await page.goto('http://127.0.0.1:5200/agent', { waitUntil: 'networkidle', timeout: 60000 });
await shot('01-agent-center.png');

try {
  await page.getByRole('tab', { name: /事件流/ }).click({ timeout: 10000 });
  await page.waitForTimeout(800);
  await shot('02-agent-center-events.png');
  const sid = page.getByPlaceholder(/session id/);
  if (await sid.count()) {
    await sid.fill('probe-s');
    await page.getByRole('button', { name: /加载事件/ }).click({ timeout: 5000 });
    await page.waitForTimeout(1200);
    await shot('03-agent-center-events-loaded.png');
  }
} catch (err) {
  console.log('events tab skipped:', String(err).slice(0, 200));
}

await page.goto('http://127.0.0.1:8000/api/health/harness-tree', { waitUntil: 'domcontentloaded', timeout: 60000 });
await shot('04-harness-tree.png');

await page.goto('http://127.0.0.1:8000/api/health/event-loop-lag', { waitUntil: 'domcontentloaded', timeout: 60000 });
await shot('05-event-loop-lag.png');

await browser.close();
