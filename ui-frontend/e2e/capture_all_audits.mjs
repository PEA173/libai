import { chromium } from '@playwright/test';
import fs from 'fs';
import path from 'path';

const destDir = 'C:/Users/91537/.gemini/antigravity/brain/b01efaa1-0bc3-4bee-a500-6412bccfc9ea';
if (!fs.existsSync(destDir)) {
  fs.mkdirSync(destDir, { recursive: true });
}

async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  // 1. Audit MCP Settings (Wait for content inside MCPSettingsSection)
  console.log('Navigating directly to MCP settings (?tab=mcp)...');
  await page.goto('http://localhost:5200/settings?tab=mcp', { waitUntil: 'networkidle', timeout: 45000 });
  await page.waitForSelector('text=暂未配置任何外部服务', { timeout: 30000 });
  await page.waitForTimeout(1000);
  await page.screenshot({ path: path.join(destDir, 'audit_mcp_single_button_verified.png') });
  console.log('Captured audit_mcp_single_button_verified.png');

  // 2. Audit Settings general & left sidebar (Remote access position #6)
  await page.goto('http://localhost:5200/settings?tab=general', { waitUntil: 'networkidle', timeout: 45000 });
  await page.waitForSelector('text=通用与分析策略', { timeout: 30000 });
  await page.waitForTimeout(1000);
  await page.screenshot({ path: path.join(destDir, 'audit_remote_access_position_verified.png') });
  console.log('Captured audit_remote_access_position_verified.png');

  // 3. Audit Bookshelf (Single button)
  await page.goto('http://localhost:5200', { waitUntil: 'networkidle', timeout: 45000 });
  await page.waitForSelector('text=书架主页', { timeout: 30000 });
  await page.waitForTimeout(1000);
  await page.screenshot({ path: path.join(destDir, 'audit_bookshelf_single_button_verified.png') });
  console.log('Captured audit_bookshelf_single_button_verified.png');

  // 4. Audit AI Assistant open in light porcelain theme
  const aiAvatar = page.locator('.ds-ai-avatar, [aria-label*="全局 AI 助手"]');
  if (await aiAvatar.count() > 0) {
    await aiAvatar.first().click();
    await page.waitForSelector('.ai-composer-input, [data-testid="ai-composer"]', { timeout: 15000 }).catch(() => {});
    await page.waitForTimeout(1500);
  }
  await page.screenshot({ path: path.join(destDir, 'audit_ai_composer_light_vvd_verified.png') });
  console.log('Captured audit_ai_composer_light_vvd_verified.png');

  await browser.close();
  console.log('All audit captures completed successfully!');
}

main().catch((err) => {
  console.error('Capture error:', err);
  process.exit(1);
});
