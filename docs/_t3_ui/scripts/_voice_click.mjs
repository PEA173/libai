// 点击验证：麦克风授权 → WS 连接 → 后端 ready → 录音态 UI（假麦克风，只验链路不出字）
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = 'D:/梨最好食-恢复/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/docs/_t3_ui';
const browser = await chromium.launch({
  headless: false,
  channel: 'chrome',
  args: ['--window-size=1600,1000', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
});
const ctx = await browser.newContext({
  viewport: { width: 1600, height: 950 },
  locale: 'zh-CN',
  permissions: ['microphone'],
});
const page = await ctx.newPage();
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`.slice(0, 400)));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`.slice(0, 300)));
page.on('websocket', (ws) => {
  logs.push(`[ws-open] ${ws.url()}`);
  ws.on('framereceived', (f) => {
    const s = typeof f.payload === 'string' ? f.payload : '<binary>';
    if (s !== '<binary>') logs.push(`[ws-recv] ${String(s).slice(0, 160)}`);
  });
  ws.on('close', () => logs.push('[ws-close]'));
});

await page.goto('http://127.0.0.1:18765/', { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(7000);
await page.locator('button[aria-label="AI 助手"]').first().click();
await page.waitForTimeout(3000);

const btn = page.locator('[data-testid="voice-input-button"]').first();
const before = await btn.evaluate((el) => ({ label: el.getAttribute('aria-label'), pressed: el.getAttribute('aria-pressed') }));

await btn.click();
await page.waitForTimeout(2500);
const afterClick = await page.evaluate(() => {
  const b = document.querySelector('[data-testid="voice-input-button"]');
  const live = document.querySelector('[data-testid="voice-live-text"]');
  return {
    label: b ? b.getAttribute('aria-label') : null,
    pressed: b ? b.getAttribute('aria-pressed') : null,
    disabled: b ? b.hasAttribute('disabled') : null,
    liveVisible: !!live,
    liveText: live ? (live.textContent || '') : null,
  };
});
await page.screenshot({ path: `${OUT}/10-recording.png` });

await page.waitForTimeout(3000);
await btn.click(); // 停止
await page.waitForTimeout(2500);
const afterStop = await page.evaluate(() => {
  const b = document.querySelector('[data-testid="voice-input-button"]');
  const ta = document.querySelector('textarea[data-testid="global-input"]');
  return {
    label: b ? b.getAttribute('aria-label') : null,
    pressed: b ? b.getAttribute('aria-pressed') : null,
    inputValue: ta ? ta.value : null,
    liveStillThere: !!document.querySelector('[data-testid="voice-live-text"]'),
  };
});
await page.screenshot({ path: `${OUT}/11-stopped.png` });

const result = { before, afterClick, afterStop, logs };
fs.writeFileSync(`${OUT}/10-click-result.json`, JSON.stringify(result, null, 2), 'utf8');
console.log(JSON.stringify({ before, afterClick, afterStop }, null, 2));
console.log('--- ws / console ---');
console.log(logs.filter((l) => l.startsWith('[ws') || l.startsWith('[pageerror]') || /麦克风|asr|voice/i.test(l)).join('\n'));

await browser.close();
