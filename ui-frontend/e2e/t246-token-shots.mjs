/* T-246 截图脚本（临时验收件）：对话列表取色改令牌的「改前/改后」逐像素对比。
 *
 * 为什么钉在这几个状态上：T-246 把 4 个组件里的字面量色值换成设计令牌，
 * 要证明的不是「没崩」，而是**同一个界面像素级没动**。这 4 个组件的颜色只在
 * 交互态才露脸（行悬停/删除悬停/把手悬停/把手聚焦/最窄时的「收起」），
 * 默认态只能覆盖一半，所以每个状态各截一张，浅色/暗色各跑一遍。
 *
 * 用法（在 ui-frontend 下）：node e2e/t246-token-shots.mjs before|after
 * 产物：docs/t246/shots/<mode>-<theme>-<state>.png + boxes.json（同尺寸凭证）
 */
import { chromium } from '@playwright/test';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const BASE = 'http://localhost:5200';
const OUT = fileURLToPath(new URL('../../docs/t246/shots/', import.meta.url));
fs.mkdirSync(OUT, { recursive: true });

const T = '2026-10-26T14:03:00.000Z';
const SESSIONS = [
  { id: 's1', title: '开场白打磨', messages: [{ id: 'm1', role: 'user', content: '帮我写开场', timestamp: T, status: 'done' }], createdAt: T, updatedAt: T },
  { id: 's2', title: '第三章节奏', messages: [
    { id: 'm2', role: 'user', content: '节奏太快', timestamp: T, status: 'done' },
    { id: 'm3', role: 'assistant', content: '好', timestamp: T, status: 'done' }], createdAt: T, updatedAt: T },
];

// collapse-again：同一状态再截一张，用来量「同一版代码两次跑的噪声地板」，
// 免得把渲染抖动当成改动引入的差异
const STATES = ['default', 'hover-row', 'hover-newchat', 'hover-delete', 'hover-handle', 'focus-handle', 'collapse', 'collapse-again'];
const THEMES = ['light', 'dark'];

const mode = process.argv[2] || 'after';
const boxes = [];

async function shoot(browser, theme, state) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.addInitScript(([theme, sessions]) => {
    localStorage.setItem('settings-storage-v9.3', JSON.stringify({ state: { theme }, version: 3 }));
    localStorage.setItem('global_chat_sessions', JSON.stringify(sessions));
  }, [theme, SESSIONS]);

  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.locator('.ds-ai-avatar').first().click();
  await page.locator('[data-testid="chat-list-column"]').waitFor({ state: 'visible', timeout: 30000 });
  await page.waitForTimeout(700);

  const rows = page.locator('[data-testid="chat-session-row"]');
  const rowCount = await rows.count();
  const handle = page.locator('[data-testid="chat-list-resize-handle"]');

  // 一条会话要处于选中态，否则选中底/左侧强调条这两处取色根本不会渲染
  if (rowCount >= 2) await rows.first().click();

  if (state === 'hover-row') await rows.nth(1).hover();
  if (state === 'hover-newchat') await page.locator('[data-testid="chat-new-btn"]').hover();
  if (state === 'hover-delete') await rows.nth(1).locator('button').hover();
  if (state === 'hover-handle') await handle.hover();
  if (state === 'focus-handle') await handle.focus();
  if (state === 'collapse' || state === 'collapse-again') {
    await handle.focus();
    for (let i = 0; i < 30; i++) {
      if (await page.locator('[data-testid="chat-list-collapse-btn"]').isVisible().catch(() => false)) break;
      await page.keyboard.press('ArrowRight');
    }
    const ok = await page.locator('[data-testid="chat-list-collapse-btn"]').isVisible().catch(() => false);
    if (!ok) throw new Error('拖到最窄仍没有「收起」按钮，collapse 状态截不到');
  }
  await page.waitForTimeout(400);

  const box = await page.locator('[data-testid="chat-list-column-wrap"]').boundingBox();
  if (!box) throw new Error('取不到列表列的包围盒');
  // 严格裁在面板自己的范围内：左边多留 1px 就会把面板**背后**的应用内容（会闪的光标、
  // 半像素抗锯齿的文字）拍进来，那种差异与本任务无关，却会把像素对比弄脏。
  const clip = { x: Math.round(box.x), y: 0, width: Math.round(box.width), height: 900 };
  const name = `${mode}-${theme}-${state}`;
  await page.screenshot({ path: OUT + name + '.png', clip });
  boxes.push({ name, clip, rowCount });
  console.log(name, '| 行数:', rowCount, '| clip:', JSON.stringify(clip));
  await page.close();
}

const browser = await chromium.launch({ channel: 'chrome' });
for (const theme of THEMES) for (const state of STATES) await shoot(browser, theme, state);
await browser.close();
fs.writeFileSync(OUT + `${mode}-boxes.json`, JSON.stringify(boxes, null, 1));
console.log('DONE', mode);
