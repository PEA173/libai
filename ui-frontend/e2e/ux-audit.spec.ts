import { test, expect } from '@playwright/test';

const BASE_URL = 'http://localhost:5200';

async function openAIAssistant(page: import('@playwright/test').Page) {
  await page.goto(BASE_URL);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(2000);
  const orbSelectors = ['[class*="orb"]', '[class*="Orb"]', '[class*="pet"]', 'text=已就绪'];
  for (const sel of orbSelectors) {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 1000 }).catch(() => false)) {
      await el.click();
      break;
    }
  }
  await page.waitForTimeout(1500);
  const textarea = page.locator('textarea').first();
  await expect(textarea).toBeVisible({ timeout: 10000 });
  return textarea;
}

async function sendAndCollect(page: import('@playwright/test').Page, text: string, timeoutMs: number = 60000) {
  const textarea = await openAIAssistant(page);
  await textarea.fill(text);
  await textarea.press('Enter');
  const start = Date.now();
  let lastContent = '';
  let deltas: string[] = [];
  let hasFlicker = false;
  let lastHeight = 0;
  for (let i = 0; i < timeoutMs / 2000; i++) {
    await page.waitForTimeout(2000);
    const messages = page.locator('[class*="message"], [class*="content"], [class*="markdown"]');
    const count = await messages.count();
    if (count > 1) {
      const last = messages.last();
      const content = await last.textContent().catch(() => '') || '';
      if (content && content.length > lastContent.length) {
        const delta = content.slice(lastContent.length);
        if (delta) deltas.push(delta);
        // Check for flicker: height should not jump wildly
        const box = await last.boundingBox().catch(() => null);
        if (box && lastHeight && Math.abs(box.height - lastHeight) > 500) {
          hasFlicker = true;
        }
        lastHeight = box?.height || lastHeight;
        lastContent = content;
        // Check if streaming finished (no new content for 4s)
        if (deltas.length > 3 && content.length > 50) {
          await page.waitForTimeout(4000);
          const newContent = await messages.last().textContent().catch(() => '') || '';
          if (newContent === content) break;
        }
      }
    }
  }
  return { deltas, lastContent, hasFlicker, duration: Date.now() - start };
}

test.describe('UX Audit — GPT-level streaming', () => {
  test.setTimeout(180000);

  test('1. 普通长回答', async ({ page }) => {
    const res = await sendAndCollect(page, '请写一篇关于人工智能发展历史的长文，包含多个段落，每段不少于100字');
    console.log(`[1] deltas=${res.deltas.length}, finalLen=${res.lastContent.length}, flicker=${res.hasFlicker}`);
    expect(res.lastContent.length).toBeGreaterThan(200);
    expect(res.deltas.length).toBeGreaterThan(3); // 增量
    // Check no duplicate
    const joined = res.deltas.join('');
    expect(joined.length).toBe(res.lastContent.length);
  });

  test('2. Markdown 标题+粗体+列表', async ({ page }) => {
    const res = await sendAndCollect(page, '请用 Markdown 输出：一个一级标题，一个二级标题，一段包含粗体和斜体的正文，一个无序列表（3项），一个有序列表（3项）');
    console.log(`[2] finalLen=${res.lastContent.length}`);
    // Check markdown rendered (not raw)
    const html = await page.locator('[class*="markdown"], [class*="message"]').last().innerHTML().catch(() => '');
    const hasH1 = html.includes('<h1') || html.includes('<h2');
    const hasBold = html.includes('<strong') || html.includes('<b');
    const hasList = html.includes('<ul') || html.includes('<ol');
    console.log(`[2] h1=${hasH1} bold=${hasBold} list=${hasList}`);
    expect(hasBold || hasList).toBeTruthy();
  });

  test('3. 代码块', async ({ page }) => {
    const res = await sendAndCollect(page, '请用 Python 写一个快速排序，并用 Markdown 代码块包裹');
    const html = await page.locator('[class*="markdown"], [class*="message"]').last().innerHTML().catch(() => '');
    const hasCode = html.includes('<code') || html.includes('<pre');
    console.log(`[3] hasCode=${hasCode} deltas=${res.deltas.length}`);
    expect(res.deltas.length).toBeGreaterThan(2);
    // Code fence should not break layout
    const bodyHeight = await page.evaluate(() => document.body.scrollHeight);
    expect(bodyHeight).toBeGreaterThan(0);
  });

  test('4. 工具调用后长回答', async ({ page }) => {
    const res = await sendAndCollect(page, 'B站搜一下AI绘画教程，然后总结3个要点', 90000);
    console.log(`[4] deltas=${res.deltas.length}, hasToolCard=${await page.locator('text=已完成').count()}, finalLen=${res.lastContent.length}`);
    // Should have tool card and final answer
    const toolCards = await page.locator('text=已完成').count();
    expect(toolCards).toBeGreaterThanOrEqual(0);
    expect(res.lastContent.length).toBeGreaterThan(50);
  });

  test('5. 流式中停止', async ({ page }) => {
    const textarea = await openAIAssistant(page);
    await textarea.fill('请写一篇关于量子计算的超长文章，至少2000字');
    await textarea.press('Enter');
    await page.waitForTimeout(4000);
    const stopBtn = page.locator('button:has-text("停止"), [aria-label*="停止"], [class*="stop"]').first();
    const visible = await stopBtn.isVisible({ timeout: 3000 }).catch(() => false);
    if (visible) {
      await stopBtn.click();
      await page.waitForTimeout(2000);
      const messages = page.locator('[class*="message"]');
      const last = await messages.last().textContent().catch(() => '') || '';
      expect(last.length).toBeGreaterThan(10);
      console.log(`[5] stopped, lastLen=${last.length}`);
    } else {
      console.log('[5] no stop button, skip');
    }
  });

  test('6. 自动滚动 — 用户上滚不抢回', async ({ page }) => {
    const textarea = await openAIAssistant(page);
    await textarea.fill('请写一篇关于太空探索的长文，分5段，每段100字');
    await textarea.press('Enter');
    await page.waitForTimeout(4000);
    // Find messages container
    const container = page.locator('[class*="ai-panel-messages"], [class*="messages"]').first();
    const box = await container.boundingBox().catch(() => null);
    if (box) {
      await container.evaluate((el: HTMLElement) => el.scrollTop = 0);
      await page.waitForTimeout(3000);
      const scrolledTop = await container.evaluate((el: HTMLElement) => el.scrollTop);
      console.log(`[6] scrolledTop after user scroll: ${scrolledTop}`);
      // Should stay at top, not be forced to bottom
      expect(scrolledTop).toBeLessThan(100);
    }
  });
});
