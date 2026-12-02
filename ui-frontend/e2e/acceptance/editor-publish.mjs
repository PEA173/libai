// 编辑器发布链路：发布按钮 / 版本记录 / 番茄发布助手抽屉
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs } from './probe-lib.mjs';

const NOVEL = '1794659231374';
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { steps: [], headerButtons: [], publish: {}, versions: {}, fanqie: {}, issues: [] };

async function headerDump() {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="chapter-publish-controls"]');
    if (!root) return [];
    return Array.from(root.querySelectorAll('button')).map((b) => ({
      text: (b.innerText || '').replace(/\s+/g, ' ').trim(),
      aria: b.getAttribute('aria-label') || '',
      title: b.getAttribute('title') || '',
      disabled: b.disabled,
      testid: b.getAttribute('data-testid') || '',
    }));
  });
}

try {
  await goto(page, `/chapters/${NOVEL}`, { wait: 5000 });
  await shot(page, 'PUB-editor');

  const controlsVisible = await page.locator('[data-testid="chapter-publish-controls"]').isVisible().catch(() => false);
  out.steps.push({ step: 'publish-controls-visible', ok: controlsVisible });
  out.headerButtons = await headerDump();
  out.publish.beforeBadge = await page.locator('[data-testid="chapter-publish-badge"]').count();

  // 1. 直接点「发布」
  if (controlsVisible) {
    resetLogs(logs);
    const publishBtn = page.locator('[data-testid="chapter-publish-controls"] button').filter({ hasText: '发布' }).first();
    const hasBtn = await publishBtn.count();
    out.publish.buttonCount = hasBtn;
    if (hasBtn) {
      await publishBtn.click();
      await page.waitForTimeout(4000);
      const sum = summarize(logs);
      out.publish.api = sum.apiCalls.filter((a) => /publish|version/i.test(a.url));
      out.publish.apiErrors = sum.apiErrors;
      out.publish.errorText = await page.locator('[data-testid="chapter-publish-error"]').innerText().catch(() => '');
      out.publish.afterBadge = await page.locator('[data-testid="chapter-publish-badge"]').innerText().catch(() => '');
      out.publish.badgeTitle = await page.locator('[data-testid="chapter-publish-badge"]').getAttribute('title').catch(() => '');
      await shot(page, 'PUB-after-publish');
    }
  }

  // 2. 版本记录
  const historyBtn = page.locator('[data-testid="chapter-publish-controls"] button').filter({ has: page.locator('.anticon-history') }).first();
  if (await historyBtn.count()) {
    await historyBtn.click();
    await page.waitForTimeout(2500);
    const panel = page.locator('[data-testid="chapter-version-panel"]');
    out.versions.panelVisible = await panel.isVisible().catch(() => false);
    out.versions.rows = await page.locator('[data-testid^="chapter-version-row-"]').count();
    out.versions.empty = await page.locator('[data-testid="chapter-version-empty"]').count();
    out.versions.unreadable = await page.locator('[data-testid="chapter-version-unreadable"]').count();
    out.versions.text = (await panel.innerText().catch(() => '')).replace(/\s+/g, ' ').trim().slice(0, 400);
    await shot(page, 'PUB-version-panel');
    const firstRow = page.locator('[data-testid^="chapter-version-row-"]').first();
    if (await firstRow.count()) {
      await firstRow.click();
      await page.waitForTimeout(2000);
      out.versions.previewVisible = await page.locator('[data-testid="chapter-version-preview"]').isVisible().catch(() => false);
      out.versions.previewText = (await page.locator('[data-testid="chapter-version-preview"]').innerText().catch(() => '')).slice(0, 120);
      out.versions.previewButtons = await page.locator('[data-testid="chapter-version-panel"] button').allInnerTexts();
      await shot(page, 'PUB-version-preview');
      const back = page.locator('[data-testid="chapter-version-panel"] button').filter({ hasText: '返回' }).first();
      if (await back.count()) await back.click().catch(() => {});
    }
    // 关闭 popover
    await page.mouse.click(20, 400);
    await page.waitForTimeout(500);
  }

  // 3. 番茄发布助手
  resetLogs(logs);
  const fanqieBtn = page.locator('[data-testid="chapter-publish-controls"] button').filter({ hasText: '番茄发布助手' }).first();
  out.fanqie.entryVisible = await fanqieBtn.count();
  if (await fanqieBtn.count()) {
    await fanqieBtn.click();
    await page.waitForTimeout(3500);
    const drawer = page.locator('.ant-drawer-content').filter({ hasText: /番茄/ }).first();
    out.fanqie.drawerVisible = await drawer.isVisible().catch(() => false);
    out.fanqie.text = (await drawer.innerText().catch(() => '')).replace(/\s+/g, ' ').trim().slice(0, 1200);
    out.fanqie.buttons = await drawer.locator('button').allInnerTexts().catch(() => []);
    await shot(page, 'PUB-fanqie-drawer');
    const sum = summarize(logs);
    out.fanqie.loadApi = sum.apiCalls.filter((a) => /fanqie|author-platform/i.test(a.url)).slice(0, 12);
    out.fanqie.loadErrors = sum.apiErrors;

    // 3a. 未绑定直接点「绑定」类按钮 → 应提示
    const bindBtn = drawer.locator('button').filter({ hasText: /绑定/ }).first();
    if (await bindBtn.count()) {
      out.fanqie.bindBtnText = (await bindBtn.innerText()).replace(/\s+/g, ' ').trim();
      await bindBtn.click({ timeout: 4000 }).catch(() => {});
      await page.waitForTimeout(1200);
      out.fanqie.bindToast = (await page.locator('.ant-message').innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
    }
    // 3b. 上传草稿按钮（未绑定时的行为）
    const uploadBtn = drawer.locator('button').filter({ hasText: /上传|草稿/ }).first();
    if (await uploadBtn.count()) {
      out.fanqie.uploadBtnText = (await uploadBtn.innerText()).replace(/\s+/g, ' ').trim();
      await uploadBtn.click({ timeout: 4000 }).catch(() => {});
      await page.waitForTimeout(1500);
      out.fanqie.uploadToast = (await page.locator('.ant-message').innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
      out.fanqie.uploadAlert = (await drawer.locator('.ant-alert').innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
      await shot(page, 'PUB-fanqie-upload-blocked');
    }
    // 关闭抽屉
    const close = drawer.locator('button.ant-drawer-close').first();
    if (await close.count()) await close.click().catch(() => {});
    else await page.keyboard.press('Escape').catch(() => {});
    await page.waitForTimeout(800);
  }

  out.finalUrl = page.url();
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('editor-publish', out);
  await browser.close();
}
