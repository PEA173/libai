// 面板拖拽：侧栏宽度 / 作品-章节分栏 / 创作 AI 面板宽度 + 边界钳制 + 持久化
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'drag-panels.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 500));
};
const box = (sel) => page.locator(sel).first().boundingBox().catch(() => null);

async function drag(handleSel, dx, dy = 0) {
  const h = await box(handleSel);
  if (!h) return { ok: false, reason: 'handle not found' };
  const x = h.x + h.width / 2;
  const y = h.y + h.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let i = 1; i <= 8; i++) {
    await page.mouse.move(x + (dx * i) / 8, y + (dy * i) / 8);
    await page.waitForTimeout(40);
  }
  await page.mouse.up();
  await page.waitForTimeout(600);
  return { ok: true, from: h };
}

await goto(page, '/chapters/1794659231374', { wait: 9000 });
// 1) 侧栏宽度
const asideBefore = await box('aside[aria-label="侧边栏"]');
const d1 = await drag('aside[aria-label="侧边栏"] ~ *, [role="separator"][aria-label="调整侧边栏宽度"]', 110);
let asideAfter = await box('aside[aria-label="侧边栏"]');
rec('DRAG-sidebar', { before: asideBefore?.width, after: asideAfter?.width, drag: d1, delta: (asideAfter?.width || 0) - (asideBefore?.width || 0) });
await shot(page, 'DRAG-sidebar-after');

// 越界拖拽：向左 600 应收敛到最小值
await drag('[role="separator"][aria-label="调整侧边栏宽度"]', -600);
const asideMin = await box('aside[aria-label="侧边栏"]');
rec('DRAG-sidebar-min', { width: asideMin?.width });
// 向右 1200 应收敛到最大值
await drag('[role="separator"][aria-label="调整侧边栏宽度"]', 1200);
const asideMax = await box('aside[aria-label="侧边栏"]');
rec('DRAG-sidebar-max', { width: asideMax?.width });

// 2) 作品列表/章节分栏
const splitBefore = await page.evaluate(() => {
  const el = document.querySelector('[aria-label="调整作品列表与章节目录的高度"]');
  if (!el) return null;
  const parent = el.parentElement;
  return { handleY: el.getBoundingClientRect().y, parentH: parent?.getBoundingClientRect().height };
});
const d2 = await drag('[aria-label="调整作品列表与章节目录的高度"]', 0, 60);
const splitAfter = await page.evaluate(() => {
  const el = document.querySelector('[aria-label="调整作品列表与章节目录的高度"]');
  return { handleY: el?.getBoundingClientRect().y };
});
rec('DRAG-split', { before: splitBefore, after: splitAfter, drag: d2 });
await shot(page, 'DRAG-split-after');

// 3) 创作 AI 面板宽度
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(1500);
const aiBefore = await box('[data-testid="embedded-ai-panel"]');
const d3 = await drag('[data-testid="assistant-shell-resizer"]', -120);
const aiAfter = await box('[data-testid="embedded-ai-panel"]');
rec('DRAG-ai-panel', { before: aiBefore?.width, after: aiAfter?.width, drag: d3, delta: (aiAfter?.width || 0) - (aiBefore?.width || 0) });
await shot(page, 'DRAG-ai-after');
// 越界：向右 1000（应收敛到最小宽度）
await drag('[data-testid="assistant-shell-resizer"]', 1000);
const aiMin = await box('[data-testid="embedded-ai-panel"]');
rec('DRAG-ai-min', { width: aiMin?.width });

// 4) 刷新后宽度是否持久化
const asideMem = asideMax?.width;
await page.reload({ waitUntil: 'domcontentloaded' });
await page.waitForTimeout(7000);
const asideReload = await box('aside[aria-label="侧边栏"]');
rec('DRAG-persist', { asideBeforeReload: asideMem, asideAfterReload: asideReload?.width, persisted: Math.abs((asideReload?.width || 0) - (asideMem || 0)) < 4 });
rec('DRAG-errors', summarize(logs));
await shot(page, 'DRAG-after-reload');
await browser.close();
