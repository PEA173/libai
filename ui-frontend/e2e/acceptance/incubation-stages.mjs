// 孵化项目：列表页 + 八阶段工作区逐阶段控件与安全交互
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const PROJECT = 'ip_mwgdnhh0_anbkul';
const STAGES = ['创作来源', '分类与标签', '书名与简介', '世界观', '金手指', '核心人设', '主线大纲', '孵化完成'];

const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 950 } });
const out = { list: {}, stages: [] };

async function controls() {
  return page.evaluate(() => {
    const vis = (el) => {
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return cs.visibility !== 'hidden' && cs.display !== 'none' && r.width > 0 && r.height > 0;
    };
    const bs = Array.from(document.querySelectorAll('button')).filter(vis);
    return {
      buttons: bs
        .filter((b) => !b.className.toString().match(/ds-topbar|ds-ai-avatar|ds-side-panel-item|ds-editor-tab|ai-sidebar|ai-msg-action/))
        .map((b) => ({
          text: (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40),
          aria: b.getAttribute('aria-label') || '',
          title: b.getAttribute('title') || '',
          disabled: b.disabled,
        })),
      textareas: Array.from(document.querySelectorAll('textarea')).filter(vis).length,
      inputs: Array.from(document.querySelectorAll('input')).filter(vis).map((i) => i.placeholder || i.type).slice(0, 20),
      tabs: Array.from(document.querySelectorAll('[role="tab"]')).filter(vis).map((t) => (t.innerText || '').trim()).slice(0, 20),
    };
  });
}

try {
  // 1. 孵化列表页
  await goto(page, '/incubate', { wait: 3000 });
  await page.keyboard.press('Escape').catch(() => {});
  out.list.text = (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 500);
  out.list.controls = await controls();
  await shot(page, 'INC-list');

  // 新建孵化作品弹窗（打开后取消）
  const newBtn = page.getByRole('button', { name: /新建孵化|新建作品/ }).first();
  out.list.newBtn = await newBtn.count();
  if (await newBtn.count()) {
    await newBtn.click().catch(() => {});
    await page.waitForTimeout(1200);
    out.list.modalTitle = await textIfPresent(page, '.ant-modal-title');
    out.list.modalButtons = await page.locator('.ant-modal-content button').allInnerTexts().catch(() => []);
    await shot(page, 'INC-new-modal');
    const cancel = page.locator('.ant-modal-content').getByRole('button', { name: /取消|关 闭|关闭/ }).first();
    if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
  }

  // 2. 工作区逐阶段
  await goto(page, `/incubate/${PROJECT}/workspace`, { wait: 5500 });
  await page.keyboard.press('Escape').catch(() => {});
  out.workspaceHead = (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 400);
  await shot(page, 'INC-workspace');

  for (const stage of STAGES) {
    resetLogs(logs);
    const nav = page.getByText(stage, { exact: true }).first();
    const clicked = await nav.click({ timeout: 4000 }).then(() => true).catch(() => false);
    await page.waitForTimeout(1500);
    const rec = {
      stage,
      clicked,
      controls: await controls(),
      bodyHead: (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 260),
    };
    // 打开非破坏性的管理/添加弹层，确认弹层存在后取消
    const safeBtns = rec.controls.buttons.filter(
      (b) => !b.disabled && b.text && /管理|添加|选择|查看|展开|导入|设置|编辑|预览/.test(b.text) && !/生成|分析|拆解|检查|优化|跳过|完成|创建|AI/.test(b.text),
    );
    rec.opened = [];
    for (const b of safeBtns.slice(0, 3)) {
      const loc = page.getByRole('button', { name: b.text, exact: true }).first();
      const ok = await loc.click({ timeout: 2500 }).then(() => true).catch(() => false);
      await page.waitForTimeout(900);
      const modal = await textIfPresent(page, '.ant-modal-title');
      const drawer = await textIfPresent(page, '.ant-drawer-title');
      const toast = await textIfPresent(page, '.ant-message');
      rec.opened.push({ text: b.text, ok, modal, drawer, toast: toast.slice(0, 80) });
      if (modal) {
        const cancel = page.locator('.ant-modal-content').getByRole('button', { name: /取消|关 闭|关闭/ }).first();
        if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
        else await page.keyboard.press('Escape').catch(() => {});
      } else if (drawer) {
        const close = page.locator('.ant-drawer').filter({ hasText: drawer }).locator('button.ant-drawer-close').first();
        if (await close.count()) await close.click().catch(() => {});
        else await page.keyboard.press('Escape').catch(() => {});
      }
      await page.waitForTimeout(400);
    }
    rec.summary = summarize(logs);
    rec.shot = await shot(page, `INC-stage-${STAGES.indexOf(stage) + 1}`);
    out.stages.push(rec);
  }

  // 3. 底部操作栏（上一步/下一步）只读快照
  out.footerButtons = (await controls()).buttons.filter((b) => /上一步|下一步|标记|保存/.test(b.text));
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('incubation-stages', out);
  await browser.close();
}
