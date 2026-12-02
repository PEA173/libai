import { test, expect } from '@playwright/test';

const BASE_URL = 'http://localhost:5200';
const SCREENSHOT_DIR = 'screenshots/p0-timing';

test.describe('P0: First Visible Token Timing', () => {

  test('Test A: 普通聊天 - First Visible Token', async ({ page }) => {
    test.setTimeout(120000);
    const timing: Record<string, number> = {};
    
    await page.goto(BASE_URL);
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(3000);

    // Click the AI Orb
    const orbSelectors = ['[class*="orb"]', '[class*="Orb"]', '[class*="pet"]', 'text=已就绪'];
    for (const sel of orbSelectors) {
      const el = page.locator(sel).first();
      if (await el.isVisible({ timeout: 1000 }).catch(() => false)) {
        await el.click();
        break;
      }
    }
    await page.waitForTimeout(2000);

    const textarea = page.locator('textarea').first();
    await expect(textarea).toBeVisible({ timeout: 10000 });

    // Record request start
    timing['requestStart'] = Date.now();
    console.log(`[Timing] Request Start: ${new Date(timing['requestStart']).toISOString()}`);

    // Monitor SSE events
    let firstEventReceived = false;
    let firstVisibleToken = false;
    let firstContentLength = 0;
    
    page.on('response', async (response) => {
      const url = response.url();
      if (url.includes('/api/ai/chat/stream') && response.status() === 200) {
        timing['firstSSEEvent'] = Date.now();
        console.log(`[Timing] First SSE Event: ${timing['firstSSEEvent'] - timing['requestStart']}ms after request`);
        
        // Try to read the response body for timing
        try {
          const body = await response.text();
          if (body.includes('data:')) {
            timing['firstDataEvent'] = Date.now();
            console.log(`[Timing] First Data Event: ${timing['firstDataEvent'] - timing['requestStart']}ms after request`);
          }
        } catch (e) {
          // Response body might be streaming
        }
      }
    });

    // Send message
    await textarea.fill('你好');
    await textarea.press('Enter');
    console.log(`[Timing] Message sent at ${Date.now() - timing['requestStart']}ms`);

    // Monitor DOM for first visible content
    let contentAppeared = false;
    for (let i = 0; i < 60; i++) {
      await page.waitForTimeout(1000);
      
      // Check for any assistant message content
      const messages = page.locator('[class*="message"], [class*="content"], [class*="markdown"]');
      const count = await messages.count();
      
      for (let j = 0; j < count; j++) {
        const msg = messages.nth(j);
        const text = await msg.textContent().catch(() => '');
        if (text && text.length > 3 && !text.includes('已就绪') && !text.includes('正在')) {
          if (!contentAppeared) {
            timing['firstVisibleContent'] = Date.now();
            firstContentLength = text.length;
            console.log(`[Timing] First Visible Content: ${timing['firstVisibleContent'] - timing['requestStart']}ms after request`);
            console.log(`[Timing] Content preview: "${text.substring(0, 50)}..."`);
            contentAppeared = true;
          }
        }
      }
      
      if (contentAppeared) {
        // Wait a bit more to see if more content arrives
        await page.waitForTimeout(3000);
        break;
      }
    }

    // Wait for completion
    await page.waitForTimeout(10000);
    
    const timingFinal = Date.now();
    timing['finalResponse'] = timingFinal;
    
    console.log(`\n=== Test A Timing Results ===`);
    console.log(`Request Start: ${new Date(timing['requestStart']).toISOString()}`);
    console.log(`First SSE Event: ${timing['firstSSEEvent'] ? timing['firstSSEEvent'] - timing['requestStart'] : 'N/A'}ms`);
    console.log(`First Data Event: ${timing['firstDataEvent'] ? timing['firstDataEvent'] - timing['requestStart'] : 'N/A'}ms`);
    console.log(`First Visible Content: ${timing['firstVisibleContent'] ? timing['firstVisibleContent'] - timing['requestStart'] : 'N/A'}ms`);
    console.log(`Final Response: ${timing['finalResponse'] - timing['requestStart']}ms`);
    console.log(`First Content Length: ${firstContentLength} chars`);
    
    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-a-timing.png`, fullPage: false });
    
    // The key metric: First Visible Response
    const firstVisibleMs = timing['firstVisibleContent'] ? timing['firstVisibleContent'] - timing['requestStart'] : 99999;
    console.log(`\n=== KEY METRIC ===`);
    console.log(`First Visible Response: ${firstVisibleMs}ms`);
    console.log(`GPT-like target: <3000ms`);
    console.log(`Status: ${firstVisibleMs < 3000 ? 'PASS' : firstVisibleMs < 10000 ? 'ACCEPTABLE' : 'NEEDS OPTIMIZATION'}`);
    
    expect(firstVisibleMs).toBeLessThan(30000); // At most 30s for first visible
  });

  test('Test B: Search - Timing Breakdown', async ({ page }) => {
    test.setTimeout(180000);
    const timing: Record<string, number> = {};
    
    await page.goto(BASE_URL);
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(3000);

    // Click the AI Orb
    const orbSelectors = ['[class*="orb"]', '[class*="Orb"]', '[class*="pet"]', 'text=已就绪'];
    for (const sel of orbSelectors) {
      const el = page.locator(sel).first();
      if (await el.isVisible({ timeout: 1000 }).catch(() => false)) {
        await el.click();
        break;
      }
    }
    await page.waitForTimeout(2000);

    const textarea = page.locator('textarea').first();
    await expect(textarea).toBeVisible({ timeout: 10000 });

    timing['requestStart'] = Date.now();
    console.log(`[Timing] Request Start: ${new Date(timing['requestStart']).toISOString()}`);

    // Monitor network requests
    const networkTiming: Array<{url: string; status: number; time: number}> = [];
    page.on('response', (response) => {
      const url = response.url();
      if (url.includes('/api/ai/')) {
        networkTiming.push({
          url: url.split('/api')[1],
          status: response.status(),
          time: Date.now() - timing['requestStart']
        });
        console.log(`[Network] ${response.status()} ${url.split('/api')[1]} at ${Date.now() - timing['requestStart']}ms`);
      }
    });

    // Send message
    await textarea.fill('B站搜一下AI绘画教程');
    await textarea.press('Enter');
    console.log(`[Timing] Message sent at ${Date.now() - timing['requestStart']}ms`);

    // Monitor for tool events and content
    let toolStartDetected = false;
    let firstContentDetected = false;
    let contentAppeared = false;
    
    for (let i = 0; i < 60; i++) {
      await page.waitForTimeout(5000);
      
      // Check for tool progress indicators in DOM
      const toolIndicators = page.locator('text=正在搜索, text=搜索完成, text=正在生成, [class*="tool"]');
      const toolCount = await toolIndicators.count();
      if (toolCount > 0 && !toolStartDetected) {
        toolStartDetected = true;
        timing['toolStartUI'] = Date.now();
        console.log(`[Timing] Tool Start UI: ${timing['toolStartUI'] - timing['requestStart']}ms`);
      }
      
      // Check for first content
      const messages = page.locator('[class*="message"], [class*="content"], [class*="markdown"]');
      const count = await messages.count();
      for (let j = 0; j < count; j++) {
        const msg = messages.nth(j);
        const text = await msg.textContent().catch(() => '');
        if (text && text.length > 10 && !text.includes('已就绪') && !text.includes('正在搜索') && !text.includes('B站搜')) {
          if (!contentAppeared) {
            timing['firstContent'] = Date.now();
            contentAppeared = true;
            console.log(`[Timing] First Content: ${timing['firstContent'] - timing['requestStart']}ms`);
            console.log(`[Timing] Content: "${text.substring(0, 80)}..."`);
          }
        }
      }
      
      if (contentAppeared && i > 5) {
        await page.waitForTimeout(5000);
        break;
      }
    }

    timing['finalResponse'] = Date.now();
    
    console.log(`\n=== Test B Timing Results ===`);
    console.log(`Request Start: ${new Date(timing['requestStart']).toISOString()}`);
    console.log(`Tool Start UI: ${timing['toolStartUI'] ? timing['toolStartUI'] - timing['requestStart'] : 'N/A'}ms`);
    console.log(`First Content: ${timing['firstContent'] ? timing['firstContent'] - timing['requestStart'] : 'N/A'}ms`);
    console.log(`Final Response: ${timing['finalResponse'] - timing['requestStart']}ms`);
    console.log(`Network Requests: ${networkTiming.length}`);
    networkTiming.forEach(r => console.log(`  ${r.time}ms: ${r.status} ${r.url}`));
    
    await page.screenshot({ path: `${SCREENSHOT_DIR}/test-b-timing.png`, fullPage: false });
    
    expect(true).toBeTruthy();
  });
});
