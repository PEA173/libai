import { chromium } from '@playwright/test';
import fs from 'fs';
import path from 'path';

const destDir = 'C:/Users/91537/.gemini/antigravity/brain/cbc0a7b9-43d2-40be-83f6-825c11ae6de7/screenshots';
if (!fs.existsSync(destDir)) {
  fs.mkdirSync(destDir, { recursive: true });
}

async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  console.log('Navigating to incubation workspace...');
  await page.goto('http://localhost:5200/incubate/ip_mvak1li6_xvsx46/workspace', {
    waitUntil: 'networkidle',
    timeout: 30000,
  });
  await page.waitForTimeout(2000);

  // 1. Overview screenshot
  await page.screenshot({ path: path.join(destDir, 'incubate_workspace_overview.png') });
  console.log('Saved overview screenshot');

  // Check if AI Copilot embedded panel is open
  const composerInput = page.locator('[data-testid="incubation-input"]');
  if (await composerInput.count() === 0) {
    const openBtn = page.locator('button:has-text("AI 助手"), button:has-text("AI"), [aria-label*="AI"]');
    if (await openBtn.count() > 0) {
      await openBtn.first().click();
      await page.waitForTimeout(1000);
    }
  }

  if (await composerInput.count() > 0) {
    // 2. Type /
    await composerInput.fill('/');
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(destDir, 'incubate_slash_menu.png') });
    console.log('Saved slash menu screenshot');

    // 3. Type @
    await composerInput.fill('@');
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(destDir, 'incubate_mention_menu.png') });
    console.log('Saved mention menu screenshot');
  }

  await browser.close();
  console.log('All screenshots completed successfully!');
}

main().catch((err) => {
  console.error('Capture error:', err);
  process.exit(1);
});
