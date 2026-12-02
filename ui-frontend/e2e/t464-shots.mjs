/**
 * T-464 验收取证脚本：驱动 ui-frontend/t464-harness.html 走一遍
 * 「已添加项取消勾选 → 待移除 → 保存前确认 → 真实 PUT 请求体」，
 * 产出三张截图并打印被截获的 PUT 请求体。
 *
 * 用法（在 ui-frontend 目录）：
 *   VITE_PORT=5299 npx vite            # 另开一个 dev server
 *   node e2e/t464-shots.mjs            # 本脚本
 */
import { chromium } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const BASE_URL = process.env.T464_BASE_URL || 'http://127.0.0.1:5299';
const OUT_DIR = resolve(process.cwd(), '..', 'docs', 'audit', 't464');
mkdirSync(OUT_DIR, { recursive: true });

const shot = async (page, name) => {
  const path = resolve(OUT_DIR, name);
  await page.screenshot({ path, fullPage: false });
  console.log('SHOT ' + path);
};

// 用系统 Chrome（与 playwright.config.ts 的 channel: 'chrome' 同口径）；
// 本机没有装 1228 版 headless shell，直接用 bundling 的默认会报缺可执行文件。
const browser = await chromium.launch({ channel: 'chrome' });
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });

await page.goto(BASE_URL + '/t464-harness.html', { waitUntil: 'load' });
await page.waitForSelector('[data-testid="mm-advanced-toggle"]', { timeout: 120000 });
await page.click('[data-testid="mm-advanced-toggle"]');
await page.waitForSelector('[data-testid="mm-fetch"]');

// 拉一次候选：3 条已连接（勾着 + 已添加）+ 1 条未连接
await page.click('[data-testid="mm-fetch"]');
await page.waitForSelector('[data-testid="mm-picker-row"]');
console.log('PICKER_ROWS ' + String(await page.locator('[data-testid="mm-picker-row"]').count()));

// 1) 取消勾选 gemini-2.5-pro ⇒ 「待移除」（本单要修的就是这一条点不动）
await page.click('[data-testid="mm-picker-row"][data-model-id="gemini-2.5-pro"] input[type="checkbox"]');
await page.waitForSelector('[data-testid="mm-picker-row"][data-model-id="gemini-2.5-pro"][data-removed="true"]');
await shot(page, 't464-01-pending-remove.png');

// 2) 再勾一条新的 ⇒ 底部按钮带合并计数「保存更改（新增 1 / 移除 1）」
await page.click('[data-testid="mm-picker-row"][data-model-id="gemini-3-flash-preview"] input[type="checkbox"]');
await page.waitForFunction(() => {
  const btn = document.querySelector('[data-testid="mm-picker-add"]');
  return btn && btn.textContent && btn.textContent.indexOf('新增 1') >= 0 && btn.textContent.indexOf('移除 1') >= 0;
});
console.log('PICKER_BUTTON ' + String(await page.textContent('[data-testid="mm-picker-add"]')));
await shot(page, 't464-02-counts.png');

// 3) 确认选择 ⇒ 回主弹窗；点保存 ⇒ 保存前的移除确认
await page.click('[data-testid="mm-picker-add"]');
await page.waitForSelector('[data-testid="mm-picker-add"]', { state: 'hidden' });
await page.click('[data-testid="mm-save"]');
await page.waitForFunction(() => (document.body.textContent || '').indexOf('将从 Google Gemini 移除 1 个模型，确定吗？') >= 0);
// 确认框有 zoom-in 动画：等到真正可见再截，否则截到的是动画第 0 帧（什么都没显示）
await page.waitForSelector('.ant-modal-confirm', { state: 'visible' });
await page.waitForTimeout(800);
await shot(page, 't464-03-save-confirm.png');

// 4) 确认移除 ⇒ 真实发出的 PUT 请求体（被本页面截获，不落盘）
await page.click('.ant-modal-confirm-btns button.ant-btn-primary');
await page.waitForFunction(() => {
  const el = document.getElementById('t464-put-log');
  return Boolean(el && el.textContent && el.textContent.indexOf('models') >= 0);
}, { timeout: 30000 });
const body = await page.textContent('#t464-put-log');
console.log('PUT_BODY ' + body);

await browser.close();
