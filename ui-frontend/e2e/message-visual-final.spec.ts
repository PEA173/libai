import { test, expect } from '@playwright/test';

const BASE_URL = 'http://localhost:5200';

async function openAIAssistant(page: import('@playwright/test').Page) {
  await page.goto(BASE_URL);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(1500);
  for (const sel of ['[class*="orb"]', '[class*="Orb"]', 'text=已就绪']) {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 1000 }).catch(() => false)) {
      await el.click();
      break;
    }
  }
  await page.waitForTimeout(1200);
  const ta = page.locator('textarea').first();
  await expect(ta).toBeVisible({ timeout: 8000 });
  return ta;
}

// Helper to inject a message directly via localStorage and reload, to test rendering without AI call
async function injectMessage(page: import('@playwright/test').Page, content: string, role: 'assistant' | 'user' = 'assistant') {
  await page.evaluate((c) => {
    const key = 'global_chat_sessions';
    const sessionsRaw = localStorage.getItem(key);
    let sessions = [];
    try { sessions = JSON.parse(sessionsRaw || '[]'); } catch {}
    if (sessions.length === 0) {
      sessions = [{ id: 'test-session', title: 'Test', messages: [], createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() }];
    }
    const msg = { id: `msg-${Date.now()}`, role: c.role, content: c.content, timestamp: new Date().toISOString(), status: 'done' };
    sessions[0].messages = [...(sessions[0].messages || []), msg];
    localStorage.setItem(key, JSON.stringify(sessions));
    localStorage.setItem('global_chat_current_session', sessions[0].id);
  }, { content, role });
  await page.reload();
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(1500);
  for (const sel of ['[class*="orb"]']) {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 1000 }).catch(() => false)) await el.click();
  }
  await page.waitForTimeout(1000);
}

test.describe('Message Visual Final Audit — GPT-level', () => {
  test.setTimeout(120000);

  test('A. 长文本', async ({ page }) => {
    const longText = Array(5).fill('这是一段用于测试长文本排版的中文内容，包含一些英文 like AI and some numbers 12345，以及标点符号。').join('\n\n');
    await injectMessage(page, longText);
    const bubble = page.locator('[class*="ai-message"], [class*="message"]').last();
    const box = await bubble.boundingBox();
    console.log(`[A] width=${box?.width} height=${box?.height}`);
    expect(box?.width).toBeGreaterThan(300);
    expect(box?.width).toBeLessThan(800);
    await page.screenshot({ path: 'screenshots/visual-final/A-long.png' });
  });

  test('B. 标题/粗体/列表', async ({ page }) => {
    const md = `# 一级标题\n\n## 二级标题\n\n这是一段包含 **粗体** 和 *斜体* 的正文。\n\n- 无序项 1\n- 无序项 2\n- 无序项 3\n\n1. 有序项 1\n2. 有序项 2\n3. 有序项 3`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"], [class*="message"]').last().innerHTML().catch(() => '');
    console.log(`[B] hasH1=${html.includes('<h1')} bold=${html.includes('<strong')} ul=${html.includes('<ul')} ol=${html.includes('<ol')}`);
    expect(html.includes('<h1') || html.includes('<h2')).toBeTruthy();
    expect(html.includes('<strong') || html.includes('<b')).toBeTruthy();
    expect(html.includes('<ul') || html.includes('<ol')).toBeTruthy();
    await page.screenshot({ path: 'screenshots/visual-final/B-title-list.png' });
  });

  test('C. 嵌套列表', async ({ page }) => {
    const md = `- 外层 1\n  - 嵌套 1-1\n  - 嵌套 1-2\n- 外层 2\n  1. 有序嵌套 2-1\n  2. 有序嵌套 2-2`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    const hasNested = html.includes('<ul') && html.includes('<li');
    console.log(`[C] hasNested=${hasNested}`);
    await page.screenshot({ path: 'screenshots/visual-final/C-nested.png' });
    expect(hasNested).toBeTruthy();
  });

  test('D. 引用块', async ({ page }) => {
    const md = `> 这是一段引用块，包含一句名言。\n> — 某人`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    console.log(`[D] blockquote=${html.includes('<blockquote')}`);
    expect(html.includes('<blockquote')).toBeTruthy();
    await page.screenshot({ path: 'screenshots/visual-final/D-blockquote.png' });
  });

  test('E. 表格', async ({ page }) => {
    const md = `| 姓名 | 年龄 | 城市 |\n|------|------|------|\n| 张三 | 25 | 北京 |\n| 李四 | 30 | 上海 |`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    console.log(`[E] table=${html.includes('<table')}`);
    await page.screenshot({ path: 'screenshots/visual-final/E-table.png' });
    // Check table does not overflow
    const overflow = await page.evaluate(() => document.body.scrollWidth > window.innerWidth + 20);
    expect(overflow).toBeFalsy();
  });

  test('F. 行内代码', async ({ page }) => {
    const md = `这是一段包含 \`行内代码\` 和 \`const x = 1\` 的正文。`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    console.log(`[F] inlineCode=${html.includes('<code')}`);
    expect(html.includes('<code')).toBeTruthy();
    await page.screenshot({ path: 'screenshots/visual-final/F-inline.png' });
  });

  test('G. 长代码块', async ({ page }) => {
    const md = "```python\n" + Array(30).fill("def hello():\n    print('hello world')\n    return 42").join('\n') + "\n```";
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    const hasPre = html.includes('<pre');
    const hasCopy = await page.locator('text=复制, text=Copy, [aria-label*="复制"]').count().then(c => c > 0).catch(() => false);
    console.log(`[G] hasPre=${hasPre} hasCopy=${hasCopy}`);
    await page.screenshot({ path: 'screenshots/visual-final/G-code.png' });
    expect(hasPre).toBeTruthy();
    // Check horizontal scroll
    const pre = page.locator('pre').first();
    if (await pre.isVisible({ timeout: 1000 }).catch(() => false)) {
      const box = await pre.boundingBox();
      console.log(`[G] preWidth=${box?.width}`);
    }
  });

  test('H. 链接', async ({ page }) => {
    const md = `请访问 [Example](https://example.com) 和 https://example.com`;
    await injectMessage(page, md);
    const html = await page.locator('[class*="markdown"]').last().innerHTML().catch(() => '');
    console.log(`[H] hasLink=${html.includes('<a')}`);
    expect(html.includes('<a')).toBeTruthy();
    await page.screenshot({ path: 'screenshots/visual-final/H-link.png' });
  });

  test('I. Web source', async ({ page }) => {
    const md = `根据搜索结果，AI 最新进展包含...`;
    await injectMessage(page, md);
    // Inject a fake source via localStorage? Check UI for source display
    await page.evaluate(() => {
      const key = 'global_chat_sessions';
      const sessions = JSON.parse(localStorage.getItem(key) || '[]');
      if (sessions[0] && sessions[0].messages.length > 0) {
        const last = sessions[0].messages[sessions[0].messages.length - 1];
        (last as any).sources = [{ type: 'web', url: 'https://example.com', title: 'Example' }];
        localStorage.setItem(key, JSON.stringify(sessions));
      }
    });
    await page.reload();
    await page.waitForTimeout(1500);
    for (const sel of ['[class*="orb"]']) {
      const el = page.locator(sel).first();
      if (await el.isVisible({ timeout: 1000 }).catch(() => false)) await el.click();
    }
    await page.waitForTimeout(1000);
    const hasSource = await page.locator('text=来源, text=source, [class*="source"]').count().then(c => c > 0).catch(() => false);
    console.log(`[I] hasSource=${hasSource}`);
    await page.screenshot({ path: 'screenshots/visual-final/I-source.png' });
  });

  test('J. ToolCallCard', async ({ page }) => {
    // Inject a tool call via localStorage
    await page.evaluate(() => {
      const key = 'global_chat_sessions';
      const sessions = JSON.parse(localStorage.getItem(key) || '[]');
      if (sessions.length === 0) {
        sessions.push({ id: 'test', title: 'Test', messages: [], createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() });
      }
      const msg = {
        id: `msg-${Date.now()}`,
        role: 'assistant',
        content: '根据搜索结果总结如下...',
        timestamp: new Date().toISOString(),
        status: 'done',
        toolCalls: [{ id: 'tool-1', name: 'web_search', arguments: { query: 'AI' }, result: 'result preview', status: 'success' }],
      };
      sessions[0].messages.push(msg);
      localStorage.setItem(key, JSON.stringify(sessions));
      localStorage.setItem('global_chat_current_session', sessions[0].id);
    });
    await page.goto(BASE_URL);
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(1500);
    for (const sel of ['[class*="orb"]']) {
      const el = page.locator(sel).first();
      if (await el.isVisible({ timeout: 1000 }).catch(() => false)) await el.click();
    }
    await page.waitForTimeout(1000);
    const hasCard = await page.locator('text=已完成').count().then(c => c > 0).catch(() => false);
    console.log(`[J] hasToolCard=${hasCard}`);
    await page.screenshot({ path: 'screenshots/visual-final/J-toolcard.png' });
  });

  test('K. Copy', async ({ page }) => {
    await injectMessage(page, '这是一段用于测试复制的文本。');
    await page.hover('[class*="message"]');
    await page.waitForTimeout(800);
    const copyBtn = page.locator('button:has-text("复制"), [aria-label*="复制"], [class*="copy"]').first();
    const visible = await copyBtn.isVisible({ timeout: 1000 }).catch(() => false);
    console.log(`[K] copyBtn hover visible: ${visible}`);
    await page.screenshot({ path: 'screenshots/visual-final/K-copy.png' });
  });

  test('L. Regenerate', async ({ page }) => {
    await injectMessage(page, '你好');
    await page.hover('[class*="message"]');
    await page.waitForTimeout(800);
    const regenBtn = page.locator('button:has-text("重新生成"), [aria-label*="重新生成"]').first();
    const visible = await regenBtn.isVisible({ timeout: 1000 }).catch(() => false);
    console.log(`[L] regen visible: ${visible}`);
    await page.screenshot({ path: 'screenshots/visual-final/L-regen.png' });
  });

  test('M. Hover 操作', async ({ page }) => {
    await injectMessage(page, '测试 hover 操作栏');
    const bubble = page.locator('[class*="message"]').last();
    await bubble.hover();
    await page.waitForTimeout(500);
    const ops = await page.locator('[class*="actions"], [class*="toolbar"]').count().catch(() => 0);
    console.log(`[M] ops count on hover: ${ops}`);
    await page.screenshot({ path: 'screenshots/visual-final/M-hover.png' });
  });

  test('N. 1280px', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await injectMessage(page, '这是一段长文本 '.repeat(50));
    const bubble = page.locator('[class*="message"]').last();
    const box = await bubble.boundingBox().catch(() => null);
    console.log(`[N] 1280 bubbleWidth=${box?.width}`);
    expect(box?.width).toBeLessThan(1280 * 0.85);
    await page.screenshot({ path: 'screenshots/visual-final/N-1280.png' });
  });

  test('O. 1440px', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await injectMessage(page, '这是一段长文本 '.repeat(50));
    const bubble = page.locator('[class*="message"]').last();
    const box = await bubble.boundingBox().catch(() => null);
    console.log(`[O] 1440 bubbleWidth=${box?.width}`);
    expect(box?.width).toBeLessThan(1440 * 0.85);
    await page.screenshot({ path: 'screenshots/visual-final/O-1440.png' });
  });

  test('P. 1920px', async ({ page }) => {
    await page.setViewportSize({ width: 1920, height: 900 });
    await injectMessage(page, '这是一段长文本 '.repeat(50));
    const bubble = page.locator('[class*="message"]').last();
    const box = await bubble.boundingBox().catch(() => null);
    console.log(`[P] 1920 bubbleWidth=${box?.width}`);
    expect(box?.width).toBeLessThan(1920 * 0.85);
    const overflow = await page.evaluate(() => document.body.scrollWidth > window.innerWidth + 20);
    expect(overflow).toBeFalsy();
    await page.screenshot({ path: 'screenshots/visual-final/P-1920.png' });
  });
});
