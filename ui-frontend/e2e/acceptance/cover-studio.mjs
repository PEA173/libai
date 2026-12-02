// 封面创作：形态切换 / 作品与模型 / 封面文字 / 生成与预览 / 记录
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 950 } });
const out = { groups: [], issues: [] };

const dump = async () =>
  page.evaluate(() => {
    const vis = (el) => {
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return cs.visibility !== 'hidden' && cs.display !== 'none' && r.width > 0 && r.height > 0;
    };
    const btn = Array.from(document.querySelectorAll('button')).filter(vis);
    return {
      buttons: btn
        .filter((b) => !b.className.toString().match(/ds-topbar|ds-ai-avatar|ds-side-panel-item|ds-editor-tab|ai-sidebar|ai-msg-action/))
        .map((b) => ({
          text: (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40),
          aria: b.getAttribute('aria-label') || '',
          title: b.getAttribute('title') || '',
          disabled: b.disabled,
        })),
      selects: Array.from(document.querySelectorAll('.ant-select-selection-item, .ant-select-selection-placeholder'))
        .filter(vis)
        .map((e) => (e.innerText || '').trim())
        .slice(0, 20),
      switchCount: Array.from(document.querySelectorAll('[role="switch"]')).filter(vis).length,
      textareas: Array.from(document.querySelectorAll('textarea')).filter(vis).length,
      status: Array.from(document.querySelectorAll('.ant-tag')).filter(vis).map((t) => (t.innerText || '').trim()).slice(0, 15),
      testids: Array.from(document.querySelectorAll('[data-testid]')).filter(vis).map((e) => e.getAttribute('data-testid')).slice(0, 60),
    };
  });

try {
  await goto(page, '/cover', { wait: 5000 });
  await page.keyboard.press('Escape').catch(() => {});
  out.head = (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 400);
  out.initial = await dump();
  await shot(page, 'COVER-initial');

  // 1. 形态切换：写描述 <-> 用参考图
  const approach = page.locator('[role="tab"], button, label').filter({ hasText: /参考图|写描述|提示词/ });
  const approachNames = await approach.allInnerTexts().catch(() => []);
  out.approachCandidates = approachNames.map((t) => t.replace(/\s+/g, ' ').trim()).slice(0, 8);
  const refTab = page.getByText(/用参考图|参考图生成/, { exact: false }).first();
  if (await refTab.count()) {
    await refTab.click({ timeout: 4000 }).catch(() => {});
    await page.waitForTimeout(1200);
    out.referenceMode = await dump();
    await shot(page, 'COVER-reference-mode');
    // 分析状态区四态（未上传参考图时应提示）
    const refText = (await visibleText(page)).replace(/\s+/g, ' ');
    out.referenceHint = refText.match(/参考图.{0,120}/)?.[0] || '';
    // 切回
    const promptTab = page.getByText(/写描述|提示词生成/, { exact: false }).first();
    if (await promptTab.count()) await promptTab.click({ timeout: 4000 }).catch(() => {});
    await page.waitForTimeout(800);
  }

  // 2. 作品选择（若未锁定作品）
  const novelSelect = page.locator('[data-testid="cover-group-novel-model"] .ant-select').first();
  out.novelSelect = { found: await novelSelect.count() };
  if (await novelSelect.count()) {
    await novelSelect.click({ timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(700);
    const opts = await page.locator('.ant-select-item-option').allInnerTexts().catch(() => []);
    out.novelSelect.options = opts.slice(0, 10);
    if (opts.length) {
      await page.locator('.ant-select-item-option').first().click().catch(() => {});
      await page.waitForTimeout(900);
    }
  }

  // 3. 封面文字控件
  const titleToggle = page.locator('[data-testid="cover-title-toggle"]').first();
  out.titleToggle = { found: await titleToggle.count(), checked: await titleToggle.getAttribute('aria-checked').catch(() => null) };
  if (await titleToggle.count()) {
    await titleToggle.click().catch(() => {});
    await page.waitForTimeout(500);
    out.titleToggle.afterOff = await page.locator('[data-testid="cover-title-input"]').count();
    await titleToggle.click().catch(() => {});
    await page.waitForTimeout(500);
    const titleInput = page.locator('[data-testid="cover-title-input"]').first();
    if (await titleInput.count()) {
      await titleInput.fill('星海拾遗').catch(() => {});
      await page.waitForTimeout(400);
      out.titleReadabilityHint = await textIfPresent(page, '[data-testid="cover-title-thumb-hint"]');
    }
    const authorInput = page.locator('[data-testid="cover-author-input"]').first();
    if (await authorInput.count()) await authorInput.fill('梨最好食').catch(() => {});
    // 位置分段
    const segs = page.locator('[data-testid="cover-title-position"] label, [data-testid="cover-title-position"] .ant-segmented-item');
    const segTexts = await segs.allInnerTexts().catch(() => []);
    out.titlePositions = segTexts.map((t) => t.trim());
    if (segTexts.length) {
      await segs.nth(1).click().catch(() => {});
      await page.waitForTimeout(300);
    }
  }

  // 4. 生成按钮
  resetLogs(logs);
  const gen = page.locator('[data-testid="cover-generate-button"]').first();
  out.generate = { found: await gen.count(), disabled: await gen.isDisabled().catch(() => null) };
  if (await gen.count() && !out.generate.disabled) {
    await gen.click();
    await page.waitForTimeout(1500);
    out.generate.immediateToast = (await textIfPresent(page, '.ant-message')).slice(0, 120);
    out.generate.failure = await textIfPresent(page, '[data-testid="cover-generate-failure"]');
    // 最多等 90 秒看是否出图或报错
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      const img = await page.locator('[data-testid="cover-preview-panel"] img, canvas').count().catch(() => 0);
      const fail = await textIfPresent(page, '[data-testid="cover-generate-failure"]');
      const toast = await textIfPresent(page, '.ant-message');
      if (img > 0 || fail || toast) {
        out.generate.after = { img, fail, toast: toast.slice(0, 160) };
        break;
      }
      await page.waitForTimeout(3000);
    }
    out.generate.api = summarize(logs).apiCalls.filter((a) => /cover/i.test(a.url)).slice(0, 10);
    out.generate.apiErrors = summarize(logs).apiErrors;
    await shot(page, 'COVER-after-generate');
  }

  // 5. 预览区：下载 / 记录 / 空态
  out.preview = {
    panelText: (await textIfPresent(page, '[data-testid="cover-preview-panel"]')).slice(0, 300),
    downloadDisabled: await page.getByRole('button', { name: /下载/ }).first().isDisabled().catch(() => null),
    records: await page.locator('.ant-card, .ant-list-item').filter({ hasText: /历史|记录/ }).count().catch(() => 0),
  };

  // 6. 生成入口按钮文案与参数分组
  out.final = await dump();
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('cover-studio', out);
  await browser.close();
}
