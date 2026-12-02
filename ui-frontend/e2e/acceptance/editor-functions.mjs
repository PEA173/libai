// 编辑器全功能入口：保存 / 剧情沙盘 / AI成文 / 大纲管理 / 灵感 / 深度推演 / 格式与导出 / 审稿 / 快照 / 策略 / 上下文
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const NOVEL = '1794659231374';
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 950 } });
const out = { groups: [], issues: [] };

const closeOverlays = async () => {
  for (let i = 0; i < 3; i++) {
    await page.keyboard.press('Escape').catch(() => {});
    await page.waitForTimeout(250);
  }
};

const visibleDrawerTitle = async () => textIfPresent(page, '.ant-drawer-title');
const menuItems = async () => page.locator('[role="menuitem"]').evaluateAll((els) =>
  els.filter((e) => e.offsetParent !== null).map((e) => (e.innerText || '').replace(/\s+/g, ' ').trim()));
// 顶栏与编辑器工具栏存在同名 aria（如「灵感暂存箱」）：工具栏在 DOM 更靠后，统一取 last()
const editorBtn = (aria) => page.locator(`button[aria-label="${aria}"]`).last();
const ensureEditor = async () => {
  if (!page.url().includes('/chapters/')) {
    await goto(page, `/chapters/${NOVEL}`, { wait: 4200 });
    await closeOverlays();
  }
};

try {
  await goto(page, `/chapters/${NOVEL}`, { wait: 5500 });
  await closeOverlays();
  await shot(page, 'EDITOR-functions');

  // 0. 工具栏全部可见按钮
  out.toolbar = await page.evaluate(() => {
    const els = Array.from(document.querySelectorAll('button, [role="switch"]')).filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && el.offsetParent !== null;
    });
    return els
      .map((el) => ({
        text: (el.innerText || '').replace(/\s+/g, ' ').trim(),
        aria: el.getAttribute('aria-label') || '',
        title: el.getAttribute('title') || '',
        role: el.getAttribute('role') || '',
        disabled: el.disabled === true,
      }))
      .filter((b) => b.text || b.aria || b.title)
      .filter((b) => !/关闭标签|浏览器|书架主页|作品孵化|下载书库|番茄作家平台$/.test(b.text))
      .slice(0, 80);
  });

  // 1. 保存
  resetLogs(logs);
  const saveBtn = page.locator('button[aria-label="保存"]').first();
  out.save = { found: await saveBtn.count() };
  if (await saveBtn.count()) {
    await saveBtn.click();
    await page.waitForTimeout(2200);
    const s = summarize(logs);
    out.save.api = s.apiCalls.filter((a) => /PUT|POST/.test(a.method)).slice(0, 5);
    out.save.label = (await saveBtn.innerText().catch(() => '')).trim();
  }

  // 2. 剧情沙盘
  resetLogs(logs);
  await editorBtn('剧情沙盘').click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(800);
  const sandItems = await menuItems();
  await shot(page, 'EDITOR-sandbox-menu');
  if (sandItems.length) {
    await page.locator('[role="menuitem"]').filter({ hasText: sandItems[0] }).first().click().catch(() => {});
    await page.waitForTimeout(2000);
    out.sandbox = {
      items: sandItems,
      drawerTitle: await visibleDrawerTitle(),
      tabs: await page.locator('.ant-drawer [role="tab"]').allInnerTexts().catch(() => []),
      body: (await visibleText(page)).replace(/\s+/g, ' ').match(/剧情沙盘.{0,160}/)?.[0] || '',
      api: summarize(logs).apiCalls.slice(0, 8),
    };
    await shot(page, 'EDITOR-sandbox-drawer');
    const close = page.locator('.ant-drawer').locator('button.ant-drawer-close').first();
    if (await close.count()) await close.click().catch(() => {});
    await page.waitForTimeout(800);
  } else {
    out.sandbox = { items: [] };
  }

  // 3. AI 成文
  resetLogs(logs);
  await editorBtn('打开AI成文工作台').click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(1800);
  const t1 = await visibleText(page);
  out.aiWriting = { opened: /AI ?成文工作台|AI成文/.test(t1), api: summarize(logs).apiCalls.slice(0, 5) };
  await shot(page, 'EDITOR-ai-writing');

  // 4. 大纲管理
  resetLogs(logs);
  await editorBtn('大纲管理').click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(1800);
  out.outline = {
    tabs: await page.locator('[role="tab"]').allInnerTexts().catch(() => []),
    body: (await visibleText(page)).replace(/\s+/g, ' ').match(/大纲管理.{0,200}/)?.[0] || '',
    api: summarize(logs).apiCalls.slice(0, 8),
  };
  await shot(page, 'EDITOR-outline-panel');
  await closeOverlays();

  // 5. 灵感暂存箱（顶栏同名入口会跳页面，必须取编辑器工具栏那颗）
  resetLogs(logs);
  await editorBtn('灵感暂存箱').click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(1500);
  out.inspiration = {
    modal: await textIfPresent(page, '.ant-modal-title'),
    buttons: await page.locator('.ant-modal-content button').allInnerTexts().catch(() => []),
    api: summarize(logs).apiCalls.slice(0, 5),
  };
  await shot(page, 'EDITOR-inspiration-modal');
  await closeOverlays();
  await ensureEditor();

  // 6. 深度推演下拉
  await editorBtn('深度推演').click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(800);
  out.deepMenu = await menuItems();
  await shot(page, 'EDITOR-deep-menu');
  await closeOverlays();

  // 7. 格式与导出下拉
  const formatBtn = page.getByRole('button', { name: /格式与导出|格式/ }).first();
  await formatBtn.click({ timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(800);
  out.formatMenu = await menuItems();
  await shot(page, 'EDITOR-format-menu');
  // 7a. 撤销 / 重做
  for (const item of ['撤销', '重做']) {
    const it = page.locator('[role="menuitem"]').filter({ hasText: item }).first();
    if (await it.count()) await it.click().catch(() => {});
    await page.waitForTimeout(400);
    if (!(await page.locator('[role="menuitem"]').first().isVisible().catch(() => false))) {
      await formatBtn.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(400);
    }
  }
  // 7b. 查找与替换
  resetLogs(logs);
  const findItem = page.locator('[role="menuitem"]').filter({ hasText: '查找与替换' }).first();
  if (await findItem.count()) {
    await findItem.click().catch(() => {});
    await page.waitForTimeout(1200);
    out.findReplace = {
      visible: /查找|替换/.test(await visibleText(page)),
      inputs: await page.locator('input[placeholder*="查找"], input[placeholder*="搜索"]').count().catch(() => 0),
    };
    await shot(page, 'EDITOR-find-replace');
    await closeOverlays();
  }
  // 7c. 一键排版（仅在有确认时取消）
  if (await formatBtn.isVisible().catch(() => false)) {
    await formatBtn.click().catch(() => {});
    await page.waitForTimeout(500);
    const fmt = page.locator('[role="menuitem"]').filter({ hasText: '一键排版' }).first();
    if (await fmt.count()) {
      await fmt.click().catch(() => {});
      await page.waitForTimeout(1200);
      const toast = await textIfPresent(page, '.ant-message');
      const modal = await textIfPresent(page, '.ant-modal-title');
      out.oneClickFormat = { toast: toast.slice(0, 100), modal };
      if (modal) {
        const cancel = page.locator('.ant-modal-content').getByRole('button', { name: /取消/ }).first();
        if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
      }
      await shot(page, 'EDITOR-oneclick-format');
      await closeOverlays();
    }
  }

  // 8. 打字机模式
  resetLogs(logs);
  const tw = page.locator('button[aria-label="打字机模式"]').first();
  out.typewriter = { found: await tw.count() };
  if (await tw.count()) {
    await tw.click().catch(() => {});
    await page.waitForTimeout(800);
    out.typewriter.after = await tw.getAttribute('type').catch(() => null);
    await shot(page, 'EDITOR-typewriter');
    await tw.click().catch(() => {});
  }

  // 9. 快照
  resetLogs(logs);
  const snap = page.locator('button[aria-label="章节快照"]').first();
  out.snapshot = { found: await snap.count() };
  if (await snap.count()) {
    await snap.click();
    await page.waitForTimeout(2000);
    out.snapshot.drawer = await visibleDrawerTitle();
    out.snapshot.body = (await visibleText(page)).replace(/\s+/g, ' ').match(/快照.{0,160}/)?.[0] || '';
    out.snapshot.api = summarize(logs).apiCalls.slice(0, 6);
    await shot(page, 'EDITOR-snapshot');
    await closeOverlays();
  }

  // 10. 策略设置
  resetLogs(logs);
  const policy = page.locator('button[aria-label="策略设置"]').first();
  out.policy = { found: await policy.count() };
  if (await policy.count()) {
    await policy.click();
    await page.waitForTimeout(1500);
    out.policy.modal = await textIfPresent(page, '.ant-modal-title');
    out.policy.drawer = await visibleDrawerTitle();
    out.policy.api = summarize(logs).apiCalls.slice(0, 6);
    await shot(page, 'EDITOR-policy');
    await closeOverlays();
  }

  // 11. 上下文关联
  resetLogs(logs);
  const ctx = page.locator('button[aria-label="上下文关联选项"]').first();
  out.context = { found: await ctx.count() };
  if (await ctx.count()) {
    await ctx.click();
    await page.waitForTimeout(1000);
    out.context.popoverText = (await textIfPresent(page, '.ant-popover')).slice(0, 200);
    await shot(page, 'EDITOR-context-popover');
    await closeOverlays();
    const ctxSwitch = page.locator('button[aria-label="上下文关联开关"]').first();
    if (await ctxSwitch.count()) {
      const before = await ctxSwitch.getAttribute('aria-checked');
      await ctxSwitch.click().catch(() => {});
      await page.waitForTimeout(600);
      out.context.switch = { before, after: await ctxSwitch.getAttribute('aria-checked') };
      await ctxSwitch.click().catch(() => {});
    }
  }

  // 12. 审稿下拉（只枚举，不跑 AI）
  const reviewBtn = page.getByRole('button', { name: '审稿' }).first();
  out.review = { found: await reviewBtn.count() };
  if (await reviewBtn.count()) {
    await reviewBtn.click();
    await page.waitForTimeout(700);
    out.review.items = await menuItems();
    await shot(page, 'EDITOR-review-menu');
    await closeOverlays();
  }

  // 13. 平台节奏预设
  const preset = page.locator('button').filter({ hasText: /番茄|节奏|平台/ }).last();
  out.platformPreset = { found: await preset.count(), text: (await preset.innerText().catch(() => '')).trim() };
  if (await preset.count()) {
    await preset.click().catch(() => {});
    await page.waitForTimeout(800);
    out.platformPreset.menu = await menuItems();
    await shot(page, 'EDITOR-platform-preset');
    await closeOverlays();
  }

  out.finalUrl = page.url();
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('editor-functions', out);
  await browser.close();
}
