// 验证：已部署前端里语音按钮是否真的渲染出来，以及 /api/asr/status 的返回
import { chromium } from 'playwright';
import fs from 'node:fs';

const OUT = 'D:/梨最好食-恢复/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/docs/_t3_ui';
fs.mkdirSync(OUT, { recursive: true });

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
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`.slice(0, 300)));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`.slice(0, 300)));
page.on('request', (r) => {
  if (r.url().includes('/api/asr')) logs.push(`[req] ${r.method()} ${r.url()}`);
});

await page.goto('http://127.0.0.1:18765/', { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(8000);

// 先直接问后端要 ASR 能力
const status = await page.evaluate(async () => {
  try {
    const r = await fetch('/api/asr/status');
    return await r.json();
  } catch (e) {
    return { error: String(e) };
  }
});
logs.push('[asr/status] ' + JSON.stringify(status));

// 打开 AI 助手面板
const fab = page.locator('button[aria-label="AI 助手"]').first();
const hasFab = (await fab.count()) > 0;
if (hasFab) {
  await fab.click();
  await page.waitForTimeout(3500);
}

const probe = await page.evaluate(() => {
  const btn = document.querySelector('[data-testid="voice-input-button"]');
  const live = document.querySelector('[data-testid="voice-live-text"]');
  const rect = btn ? btn.getBoundingClientRect() : null;
  const cs = btn ? getComputedStyle(btn) : null;
  return {
    hasFab: !!document.querySelector('button[aria-label="AI 助手"]'),
    hasVoiceButton: !!btn,
    voiceButtonVisible: btn ? !!(btn.offsetWidth || btn.offsetHeight) : false,
    voiceButtonLabel: btn ? btn.getAttribute('aria-label') : null,
    voiceButtonDisabled: btn ? btn.hasAttribute('disabled') || btn.getAttribute('aria-disabled') === 'true' : null,
    voiceButtonRect: rect ? { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) } : null,
    voiceButtonDisplay: cs ? cs.display : null,
    hasLiveTextNode: !!live,
    textareas: [...document.querySelectorAll('textarea')].map((el) => {
      const r = el.getBoundingClientRect();
      return { ph: el.getAttribute('placeholder') || '', tid: el.getAttribute('data-testid') || '', y: Math.round(r.y), h: Math.round(r.height) };
    }),
    bodyTextTail: (document.body.innerText || '').replace(/\s+/g, ' ').slice(-260),
  };
});

fs.writeFileSync(`${OUT}/09-voice-probe.json`, JSON.stringify({ status, probe }, null, 2), 'utf8');
fs.writeFileSync(`${OUT}/09-console.log`, logs.join('\n'), 'utf8');

// 有按钮就单独截它，并截整个输入区
if (probe.hasVoiceButton) {
  await page.locator('[data-testid="voice-input-button"]').first().screenshot({ path: `${OUT}/09-voice-btn.png` }).catch((e) => console.log('btn shot fail: ' + e.message));
}
await page.screenshot({ path: `${OUT}/09-panel.png` });

console.log('ASR_STATUS=' + JSON.stringify(status));
console.log('PROBE=' + JSON.stringify(probe, null, 2));
console.log('--- req/console ---');
console.log(logs.filter((l) => l.startsWith('[req]') || l.startsWith('[asr') || l.startsWith('[pageerror]')).join('\n'));

await page.waitForTimeout(500);
await browser.close();
