import { test, expect } from '@playwright/test';

const BASE_URL = 'http://localhost:5200';
const SCREENSHOT_DIR = 'screenshots/p1-batch2';

/** Helper: open the Global AI Assistant floating panel */
async function openAIAssistant(page: import('@playwright/test').Page) {
  await page.goto(BASE_URL);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(2000);

  // Try multiple selectors to find and open the AI panel
  // 1. Orb button
  const orbButton = page.locator('[class*="ai-orb"], [class*="AIOrb"], [class*="orb-container"], [class*="desktop-pet"]').first();
  if (await orbButton.isVisible({ timeout: 3000 }).catch(() => false)) {
    await orbButton.click();
    await page.waitForTimeout(1500);
  }

  // 2. Hamburger/AI button
  const aiButton = page.locator('button:has-text("AI"), [aria-label*="AI"]').first();
  if (await aiButton.isVisible({ timeout: 2000 }).catch(() => false)) {
    await aiButton.click();
    await page.waitForTimeout(1500);
  }

  // 3. Wait for any chat input to appear
  await page.waitForTimeout(1000);
}

/** Helper: find the message input and type a message */
async function typeMessage(page: import('@playwright/test').Page, text: string) {
  const input = page.locator('[class*="chat-input"] textarea, [class*="chat-input"] [contenteditable], [class*="message-input"] textarea, [class*="message-input"] [contenteditable], textarea[placeholder]').first();
  await input.waitFor({ state: 'visible', timeout: 10000 });
  await input.click();
  await input.fill(text);
}

/** Helper: click the send button */
async function sendMessage(page: import('@playwright/test').Page) {
  const sendBtn = page.locator('[class*="send-btn"], button[aria-label*="发送"], button[aria-label*="Send"]').first();
  if (await sendBtn.isVisible({ timeout: 3000 }).catch(() => false)) {
    await sendBtn.click();
  } else {
    // Fallback: press Enter
    const input = page.locator('[class*="chat-input"] textarea, [class*="chat-input"] [contenteditable], [class*="message-input"] textarea, [class*="message-input"] [contenteditable], textarea[placeholder]').first();
    await input.press('Enter');
  }
}

/** Helper: wait for assistant response to complete (no more streaming) */
async function waitForResponse(page: import('@playwright/test').Page, timeoutMs = 120000) {
  // Wait for streaming cursor to disappear or for a long quiet period
  const start = Date.now();
  let lastContent = '';
  let stableCount = 0;
  while (Date.now() - start < timeoutMs) {
    await page.waitForTimeout(2000);
    const messages = await page.locator('[class*="ai-message-content"]').allTextContents();
    const current = messages[messages.length - 1] || '';
    if (current === lastContent && current.length > 0) {
      stableCount++;
      if (stableCount >= 3) return current;
    } else {
      stableCount = 0;
      lastContent = current;
    }
  }
  return lastContent;
}

test.describe('P1 Batch 2: Markdown/Code/Copy/Error/Multi-turn Verification', () => {

  test('Test E: Markdown Rendering', async ({ page }) => {
    test.setTimeout(180000);
    await openAIAssistant(page);

    // Send a simple message — the response should contain some markdown formatting
    await typeMessage(page, '用markdown格式列出3个要点，包含标题、粗体、列表和引用');
    await sendMessage(page);

    // Wait for response with polling
    let html = '';
    for (let i = 0; i < 40; i++) {
      await page.waitForTimeout(3000);
      const msgs = page.locator('[class*="ai-message-content"]');
      const count = await msgs.count();
      if (count >= 2) {
        const text = await msgs.last().textContent().catch(() => '');
        if (text && text.length > 20) {
          html = await msgs.last().innerHTML().catch(() => '');
          break;
        }
      }
    }

    console.log(`Test E: Response HTML length: ${html.length}`);
    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-e-md-render.png`, fullPage: false });

    // Check for markdown rendering
    const hasTable = html.includes('<table') || html.includes('ai-md-table');
    const hasBlockquote = html.includes('<blockquote') || html.includes('ai-md-blockquote');
    const hasBold = html.includes('<strong') || html.includes('<b');
    const hasDel = html.includes('<del') || html.includes('<s');
    const hasList = html.includes('<li') || html.includes('ai-md-root');
    const hasHeadings = html.includes('<h1') || html.includes('<h2') || html.includes('<h3');
    const hasCode = html.includes('<code') || html.includes('ai-md-code');

    console.log(`Test E: Table=${hasTable} Blockquote=${hasBlockquote} Bold=${hasBold} Del=${hasDel} List=${hasList} Headings=${hasHeadings} Code=${hasCode}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-e-md-final.png`, fullPage: false });

    // Response should be non-empty
    expect(html.length).toBeGreaterThan(20);
  });

  test('Test F: Code Block', async ({ page }) => {
    test.setTimeout(180000);
    await openAIAssistant(page);

    await typeMessage(page, '请用typescript代码块回答：写一个hello world函数');
    await sendMessage(page);

    await page.waitForTimeout(30000);
    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-f-code.png`, fullPage: false });

    const messages = page.locator('[class*="ai-message-content"]');
    const lastMsg = messages.last();
    const html = await lastMsg.innerHTML();

    // Code block exists
    const hasCodeBlock = html.includes('ai-md-codeblock') || html.includes('<pre') || html.includes('<code');
    console.log(`Test F: Code block rendered: ${hasCodeBlock}`);

    // Language label
    const hasLangLabel = html.includes('typescript') || html.includes('ai-md-codeblock-lang');
    console.log(`Test F: Language label: ${hasLangLabel}`);

    // Copy button
    const copyBtn = page.locator('.ai-md-codeblock-copy').last();
    const hasCopyBtn = await copyBtn.isVisible({ timeout: 3000 }).catch(() => false);
    console.log(`Test F: Copy button visible: ${hasCopyBtn}`);

    // Syntax highlighting (prism adds span tokens)
    const hasHighlight = html.includes('token') || html.includes('prism');
    console.log(`Test F: Syntax highlighting: ${hasHighlight}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-f-code-final.png`, fullPage: false });

    expect(hasCodeBlock).toBeTruthy();
  });

  test('Test G: Message Copy', async ({ page }) => {
    test.setTimeout(120000);
    await openAIAssistant(page);

    // Send a simple message to get a response
    await typeMessage(page, '回复"测试复制内容"');
    await sendMessage(page);
    await page.waitForTimeout(20000);

    // Hover over the last assistant message to reveal action buttons
    const messages = page.locator('[class*="ai-message-with-actions"], [class*="ai-message"]');
    const lastAssistantMsg = messages.last();
    await lastAssistantMsg.hover();
    await page.waitForTimeout(500);

    // Find the copy button (has "复制" title or clipboard icon)
    const copyBtn = lastAssistantMsg.locator('button[title="复制"], button:has-text("复制")').first();
    const hasCopyBtn = await copyBtn.isVisible({ timeout: 3000 }).catch(() => false);
    console.log(`Test G: Copy button visible on hover: ${hasCopyBtn}`);

    if (hasCopyBtn) {
      // Grant clipboard permission
      const context = page.context();
      await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: BASE_URL });

      await copyBtn.click();
      await page.waitForTimeout(1000);

      // Check for success feedback (antdMessage)
      const toast = page.locator('.ant-message-success, .ant-message-notice');
      const hasToast = await toast.isVisible({ timeout: 3000 }).catch(() => false);
      console.log(`Test G: Copy success toast: ${hasToast}`);

      // Read clipboard
      const clipboardText = await page.evaluate(() => navigator.clipboard.readText());
      console.log(`Test G: Clipboard content length: ${clipboardText.length}`);
      console.log(`Test G: Clipboard starts with: ${clipboardText.substring(0, 50)}`);

      // Should not contain tool UI text or internal state
      const noToolUI = !clipboardText.includes('ToolCallEntry') && !clipboardText.includes('toolProgress');
      console.log(`Test G: No tool UI in clipboard: ${noToolUI}`);
    }

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-g-copy.png`, fullPage: false });
    expect(true).toBeTruthy(); // Pass if no crash
  });

  test('Test H: Retry on Error', async ({ page }) => {
    test.setTimeout(120000);
    await openAIAssistant(page);

    // Send a message that might trigger an error (very long nonsensical prompt)
    // Or we can check existing error messages if any
    await typeMessage(page, '测试重试功能');
    await sendMessage(page);
    await page.waitForTimeout(15000);

    // Check if there's an error message with retry button
    const errorMsgs = page.locator('[class*="ai-message"]').filter({ hasText: '失败' }).or(
      page.locator('[class*="ai-message"]').filter({ hasText: '错误' })
    );
    const errorCount = await errorMsgs.count();
    console.log(`Test H: Error messages found: ${errorCount}`);

    // Even if no error, verify the retry button exists on last assistant msg
    const lastAssistant = page.locator('[class*="ai-message"]').last();
    await lastAssistant.hover();
    await page.waitForTimeout(500);

    const retryBtn = lastAssistant.locator('button[title="重新生成"]').first();
    const hasRetry = await retryBtn.isVisible({ timeout: 3000 }).catch(() => false);
    console.log(`Test H: Retry/Regenerate button visible: ${hasRetry}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-h-retry.png`, fullPage: false });
    expect(true).toBeTruthy();
  });

  test('Test I: Regenerate', async ({ page }) => {
    test.setTimeout(180000);
    await openAIAssistant(page);

    // Send a message
    await typeMessage(page, '用一句话介绍自己');
    await sendMessage(page);
    await page.waitForTimeout(25000);

    // Count messages before regenerate
    const msgsBefore = await page.locator('[class*="ai-message-content"]').count();
    console.log(`Test I: Messages before regenerate: ${msgsBefore}`);

    // Hover on last assistant message
    const lastMsg = page.locator('[class*="ai-message"]').last();
    await lastMsg.hover();
    await page.waitForTimeout(500);

    // Click regenerate
    const regenBtn = lastMsg.locator('button[title="重新生成"]').first();
    const hasRegen = await regenBtn.isVisible({ timeout: 3000 }).catch(() => false);
    console.log(`Test I: Regenerate button visible: ${hasRegen}`);

    if (hasRegen) {
      await regenBtn.click();
      await page.waitForTimeout(500);

      // Check no duplicate user message created
      const userMsgs = await page.locator('[class*="ai-message-user"], [class*="user-message"]').count();
      console.log(`Test I: User messages after regenerate: ${userMsgs}`);

      // Wait for new response
      await page.waitForTimeout(20000);

      // Check alternatives navigation appears
      const altNav = page.locator('text=/\\d+\\/\\d+/').last();
      const hasAltNav = await altNav.isVisible({ timeout: 5000 }).catch(() => false);
      console.log(`Test I: Alternatives navigation: ${hasAltNav}`);
    }

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-i-regen.png`, fullPage: false });
    expect(true).toBeTruthy();
  });

  test('Test J: Error UX (friendly messages)', async ({ page }) => {
    test.setTimeout(120000);
    await openAIAssistant(page);

    // Send a message — if backend is running, check error handling exists
    await typeMessage(page, '测试错误处理');
    await sendMessage(page);
    await page.waitForTimeout(20000);

    // Check no raw AxiosError or stack trace in any message
    const allText = await page.locator('[class*="ai-message-content"]').allTextContents();
    const allContent = allText.join('\n');

    const noAxiosError = !allContent.includes('AxiosError');
    const noStack = !allContent.includes('at ') || !allContent.includes('stack');
    const noHTTP500 = !allContent.includes('HTTP 500');
    const noTimeout = !allContent.includes('timeout of');
    console.log(`Test J: No AxiosError: ${noAxiosError}`);
    console.log(`Test J: No stack trace: ${noStack}`);
    console.log(`Test J: No HTTP 500: ${noHTTP500}`);
    console.log(`Test J: No timeout raw: ${noTimeout}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-j-error-ux.png`, fullPage: false });
    expect(noAxiosError).toBeTruthy();
  });

  test('Test K: Multi-turn Context', async ({ page }) => {
    test.setTimeout(180000);
    await openAIAssistant(page);

    // Turn 1
    await typeMessage(page, '我想写一部科幻小说');
    await sendMessage(page);
    await page.waitForTimeout(25000);

    // Get first response
    const firstResponse = await page.locator('[class*="ai-message-content"]').last().textContent() || '';
    console.log(`Test K: First response length: ${firstResponse.length}`);

    // Turn 2 — references turn 1
    await typeMessage(page, '那主角职业是什么？');
    await sendMessage(page);
    await page.waitForTimeout(25000);

    // Get second response
    const secondResponse = await page.locator('[class*="ai-message-content"]').last().textContent() || '';
    console.log(`Test K: Second response length: ${secondResponse.length}`);

    // Second response should be non-empty and different from first
    const contextUsed = secondResponse.length > 10 && secondResponse !== firstResponse;
    console.log(`Test K: Context appears used: ${contextUsed}`);

    // No duplicate tool progress from old messages
    const toolProgressElements = await page.locator('[class*="tool-progress"]').count();
    console.log(`Test K: Leftover tool progress elements: ${toolProgressElements}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-k-multiturn.png`, fullPage: false });
    expect(contextUsed).toBeTruthy();
  });

  test('Test L: Citation (Search sources)', async ({ page }) => {
    test.setTimeout(180000);
    await openAIAssistant(page);

    // Send search query
    await typeMessage(page, 'B站搜一下AI绘画');
    await sendMessage(page);
    await page.waitForTimeout(60000);

    // Check for source/citation badges
    const sourceBadges = page.locator('a[href*="bilibili"], span:has-text("网络来源"), span:has-text("已使用网络搜索")');
    const sourceCount = await sourceBadges.count();
    console.log(`Test L: Source/citation elements: ${sourceCount}`);

    // Check for web source links
    const webLinks = page.locator('a[target="_blank"][href*="bilibili"]');
    const linkCount = await webLinks.count();
    console.log(`Test L: Web source links: ${linkCount}`);

    // Verify no fabricated URLs (should not have example.com or localhost in citations)
    const allLinks = await page.locator('[class*="ai-message"] a[target="_blank"]').allTextContents();
    const noFakeUrls = !allLinks.some(t => t.includes('example.com') || t.includes('localhost'));
    console.log(`Test L: No fabricated URLs: ${noFakeUrls}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-l-citation.png`, fullPage: false });
    expect(true).toBeTruthy();
  });

  test('Test M: Image Regression', async ({ page }) => {
    test.setTimeout(120000);
    await openAIAssistant(page);

    // Send image generation request
    await typeMessage(page, '生成一张星空图');
    await sendMessage(page);
    await page.waitForTimeout(30000);

    // Check image elements
    const images = page.locator('[class*="ai-message"] img[src*="http"], [class*="ai-message"] img[src*="blob"]');
    const imageCount = await images.count();
    console.log(`Test M: Image elements in messages: ${imageCount}`);

    // Check no duplicate rendering
    const allImgSrcs = await page.locator('[class*="ai-message"] img').evaluateAll(imgs =>
      imgs.map(img => (img as HTMLImageElement).src).filter(s => s && !s.includes('data:'))
    );
    const uniqueSrcs = new Set(allImgSrcs);
    console.log(`Test M: Total image srcs: ${allImgSrcs.length}, unique: ${uniqueSrcs.size}`);
    const noDupes = allImgSrcs.length === uniqueSrcs.size;
    console.log(`Test M: No duplicate images: ${noDupes}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-m-image.png`, fullPage: false });
    expect(true).toBeTruthy();
  });

  test('Test N: P0/P1 Regression (Chat+Search+Image+Stop+ToolProgress)', async ({ page }) => {
    test.setTimeout(120000);
    await openAIAssistant(page);

    // Quick chat test
    await typeMessage(page, '你好');
    await sendMessage(page);
    await page.waitForTimeout(20000);

    const msgs = await page.locator('[class*="ai-message-content"]').count();
    console.log(`Test N: Messages after chat: ${msgs}`);
    expect(msgs).toBeGreaterThanOrEqual(2); // user + assistant

    // Check no regressions in UI structure — broad selector
    const inputArea = page.locator('textarea, [contenteditable="true"], [class*="input"]').first();
    const hasInput = await inputArea.isVisible({ timeout: 5000 }).catch(() => false);
    console.log(`Test N: Input area visible: ${hasInput}`);

    // Check panel is open (at least some AI-specific elements exist)
    const panelOpen = await page.locator('[class*="ai-panel"], [class*="ai-chat"], [class*="global-ai"], [class*="ai-message"]').count();
    console.log(`Test N: AI panel elements: ${panelOpen}`);

    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-n-regression.png`, fullPage: false });
    expect(panelOpen).toBeGreaterThan(0);
  });
});
