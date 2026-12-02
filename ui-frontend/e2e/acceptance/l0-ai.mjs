// 全局 AI 面板实机验证：打开/关闭、发消息、快捷键冲突
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, summarize, shot, writeResult, EVIDENCE, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'l0-ai.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 500));
};

const panelRect = () =>
  page.evaluate(() => {
    const el = document.querySelector('.ai-panel');
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return { x: r.x, y: r.y, w: r.width, h: r.height, display: cs.display, visibility: cs.visibility, opacity: cs.opacity, transform: cs.transform, z: cs.zIndex };
  });

await goto(page, '/', { wait: 5000 });
rec('AI-before', { rect: await panelRect(), avatar: await page.locator('button[aria-label="全局 AI 助手"]').count() });

resetLogs(logs);
await page.locator('button[aria-label="全局 AI 助手"]').first().click();
await page.waitForTimeout(400);
rec('AI-after-click-400ms', { rect: await panelRect() });
await page.waitForTimeout(1200);
rec('AI-after-click-1600ms', { rect: await panelRect() });
await shot(page, 'L0-ai-after-avatar-click');

// 输入并发送
const ta = page.locator('[data-testid="global-input"] textarea').first();
if (await ta.count()) {
  const visible = await ta.isVisible().catch(() => false);
  rec('AI-input', { count: await ta.count(), visible });
  if (visible) {
    await ta.click();
    await ta.fill('实机验收：请用一句话回答“你现在可以正常工作吗？”');
    await page.keyboard.press('Enter');
    const t0 = Date.now();
    let text = '';
    let last = -1;
    let stable = 0;
    while (Date.now() - t0 < 90000) {
      await page.waitForTimeout(2000);
      text = await page.evaluate(() => (document.querySelector('.ai-panel')?.innerText || '').slice(-4000));
      if (text.length === last) stable += 1;
      else stable = 0;
      last = text.length;
      if (stable >= 3 && text.length > 30) break;
    }
    await shot(page, 'L0-ai-after-send');
    rec('AI-send', { waitedMs: Date.now() - t0, tail: text.slice(-800), api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
  }
} else {
  rec('AI-input', { count: 0 });
}

// 关闭后测快捷键冲突
await page.reload({ waitUntil: 'domcontentloaded' });
await page.waitForTimeout(3500);
rec('AI-reload', { rect: await panelRect() });
await page.keyboard.press('Control+k');
await page.waitForTimeout(700);
rec('AI-ctrlK', {
  rect: await panelRect(),
  active: await page.evaluate(() => ({
    tag: document.activeElement?.tagName,
    placeholder: document.activeElement?.getAttribute?.('placeholder') || '',
    testid: document.activeElement?.getAttribute?.('data-testid') || '',
  })),
});
await shot(page, 'L0-ai-ctrlK');

await page.keyboard.press('Escape');
await page.keyboard.press('Control+Shift+p');
await page.waitForTimeout(900);
rec('AI-ctrlShiftP', {
  active: await page.evaluate(() => ({
    tag: document.activeElement?.tagName,
    placeholder: document.activeElement?.getAttribute?.('placeholder') || '',
    testid: document.activeElement?.getAttribute?.('data-testid') || '',
  })),
  paletteText: await page.evaluate(() => {
    const el = document.querySelector('[class*="command-palette"], [class*="palette"], [role="dialog"], [role="listbox"]');
    return el ? (el.textContent || '').trim().slice(0, 200) : null;
  }),
});
await shot(page, 'L0-ctrlshiftp');
await browser.close();
