// 验证：语音按钮是否在输入框内部右下角（用户 2026-12-11 截图要求）
// 跑法：在 ui-frontend 目录下 `node ../docs/_t3_ui/scripts/_voice_inline_verify.mjs`
import { chromium } from 'playwright';
import fs from 'node:fs';

const BASE = process.env.VERIFY_BASE || 'http://127.0.0.1:5199/';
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

await page.goto(BASE, { waitUntil: 'domcontentloaded', timeout: 60000 });
await page.waitForTimeout(6000);

const fab = page.locator('button[aria-label="AI 助手"]').first();
if ((await fab.count()) > 0) {
  await fab.click();
  await page.waitForTimeout(3000);
}

const probe = await page.evaluate(() => {
  const btn = document.querySelector('[data-testid="voice-input-button"]');
  const shell = document.querySelector('[data-composer-input-shell]');
  const ta = document.querySelector('[data-composer-input]');
  const slot = document.querySelector('[data-composer-voice-slot]');
  const row = document.querySelector('[data-composer-row]');
  const r = (el) => (el ? el.getBoundingClientRect() : null);
  const num = (v) => Math.round(v);
  const rectOf = (el) => {
    const b = r(el);
    return b ? { x: num(b.x), y: num(b.y), w: num(b.width), h: num(b.height) } : null;
  };
  const btnRect = rectOf(btn);
  const taRect = rectOf(ta);
  const inside = !!(btnRect && taRect
    && btnRect.x >= taRect.x && btnRect.y >= taRect.y
    && btnRect.x + btnRect.w <= taRect.x + taRect.w
    && btnRect.y + btnRect.h <= taRect.y + taRect.h);
  return {
    hasVoiceButton: !!btn,
    buttonRect: btnRect,
    textareaRect: taRect,
    /** 按钮完整落在输入框矩形内 = 真的「在输入框里」 */
    insideTextarea: inside,
    /** 按钮右侧/底部的留白（贴角程度） */
    gapRight: btnRect && taRect ? num(taRect.x + taRect.w - (btnRect.x + btnRect.w)) : null,
    gapBottom: btnRect && taRect ? num(taRect.y + taRect.h - (btnRect.y + btnRect.h)) : null,
    buttonInBottomRow: !!(btn && row && row.contains(btn)),
    shellRole: shell ? shell.getAttribute('data-composer-input-shell') : null,
    slotPosition: slot ? getComputedStyle(slot).position : null,
    textareaPaddingRight: ta ? getComputedStyle(ta).paddingRight : null,
    buttonLabel: btn ? btn.getAttribute('aria-label') : null,
  };
});

fs.writeFileSync(`${OUT}/10-voice-inline.json`, JSON.stringify(probe, null, 2), 'utf8');
fs.writeFileSync(`${OUT}/10-console.log`, logs.join('\n'), 'utf8');

// 截图：整块输入卡 + 输入框局部放大
const composer = page.locator('[data-testid="global-composer"]').first();
if ((await composer.count()) > 0) {
  await composer.screenshot({ path: `${OUT}/10-composer.png` }).catch(() => {});
}
const shell = page.locator('[data-composer-input-shell]').first();
if ((await shell.count()) > 0) {
  await shell.screenshot({ path: `${OUT}/10-input-shell.png` }).catch(() => {});
}
await page.screenshot({ path: `${OUT}/10-panel.png` });

console.log('PROBE=' + JSON.stringify(probe, null, 2));
console.log(logs.filter((l) => l.startsWith('[pageerror]')).slice(0, 5).join('\n'));

await page.waitForTimeout(300);
await browser.close();
