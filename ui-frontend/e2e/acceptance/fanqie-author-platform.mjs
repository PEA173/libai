// 番茄作家平台面板：5 个菜单 + 登录引导按钮 + 刷新/清缓存 + Cookie 弹窗
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs } from './probe-lib.mjs';

const MENUS = ['工作台', '作品管理', '数据统计', '收益分析', '互动管理'];

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { steps: [], menus: [], buttons: [], dialogs: [], issues: [] };

try {
  await goto(page, '/', { wait: 2500 });

  // 1. 从书架顶部进入番茄作家平台
  const entry = page.getByRole('button', { name: '番茄作家平台' }).first();
  out.steps.push({ step: 'entry-visible', ok: await entry.isVisible().catch(() => false) });
  if (!(await entry.isVisible().catch(() => false))) throw new Error('番茄作家平台入口不可见');
  await entry.click();
  await page.waitForTimeout(2500);
  out.entryUrl = page.url();
  await shot(page, 'FANQIE-panel');

  // 2. 面板基础信息
  const body = await visibleText(page);
  out.panel = {
    hasTitle: body.includes('番茄作家平台'),
    hasLoginGuide: body.includes('请先登录番茄作家平台'),
    hasCookieEntry: body.includes('手动粘贴 Cookie'),
    hasRefresh: body.includes('刷新数据（清除缓存）'),
    textLen: body.length,
  };

  // 3. 枚举面板全部按钮（文字 + aria + icon-only）
  out.buttons = await page.evaluate(() => {
    const root = document.querySelector('.ant-card')?.closest('div[style*="display: flex"]')?.parentElement || document.body;
    const nodes = Array.from(document.querySelectorAll('button, [role="button"], a'));
    return nodes
      .filter((el) => el.offsetParent !== null)
      .map((el) => ({
        tag: el.tagName.toLowerCase(),
        text: (el.innerText || '').replace(/\s+/g, ' ').trim(),
        aria: el.getAttribute('aria-label') || '',
        title: el.getAttribute('title') || '',
        disabled: el.disabled === true || el.getAttribute('aria-disabled') === 'true',
        cls: (el.className || '').toString().slice(0, 80),
      }))
      .filter((b) => b.text || b.aria || b.title)
      .slice(0, 80);
  });

  // 4. 逐菜单点击（未登录时应统一落到登录引导；记录是否产生变化）
  let prev = body;
  for (const name of MENUS) {
    resetLogs(logs);
    const item = page.locator('div').filter({ hasText: new RegExp(`^${name}$`) }).first();
    const clicked = await item.click({ timeout: 3000 }).then(() => true).catch(() => false);
    await page.waitForTimeout(700);
    const now = await visibleText(page);
    out.menus.push({
      name,
      clicked,
      changed: now !== prev,
      activeMarked: await page.evaluate((n) => {
        const els = Array.from(document.querySelectorAll('div'));
        const hit = els.find((e) => (e.innerText || '').trim() === n);
        if (!hit) return false;
        const cs = getComputedStyle(hit);
        return cs.borderRightWidth !== '0px' && cs.borderRightStyle !== 'none';
      }, name),
      textHead: now.slice(0, 120),
      api: summarize(logs).apiCalls.slice(0, 5),
    });
    prev = now;
  }
  await shot(page, 'FANQIE-menu-last');

  // 5. Cookie 弹窗：空提交校验
  const cookieBtn = page.getByRole('button', { name: /手动粘贴 Cookie/ }).first();
  if (await cookieBtn.isVisible().catch(() => false)) {
    await cookieBtn.click();
    await page.waitForTimeout(800);
    const modal = page.locator('.ant-modal-content').first();
    const modalOpen = await modal.isVisible().catch(() => false);
    let toast = '';
    if (modalOpen) {
      await shot(page, 'FANQIE-cookie-modal');
      const okBtn = modal.getByRole('button', { name: '保存并同步' }).first();
      await okBtn.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(1200);
      toast = await page.locator('.ant-message').innerText().catch(() => '');
      out.dialogs.push({ name: 'cookie-empty-submit', modalOpen, toast: toast.replace(/\s+/g, ' ').trim() });
      const cancel = modal.getByRole('button', { name: '取消' }).first();
      await cancel.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(500);
    } else {
      out.dialogs.push({ name: 'cookie-empty-submit', modalOpen: false });
    }
  } else {
    out.issues.push('未登录引导页未渲染「手动粘贴 Cookie」按钮');
  }

  // 6. 刷新数据（清除缓存）按钮
  resetLogs(logs);
  const refreshBtn = page.getByRole('button', { name: /刷新数据/ }).first();
  const refreshOk = await refreshBtn.isVisible().catch(() => false);
  if (refreshOk) {
    await refreshBtn.click();
    await page.waitForTimeout(3000);
    await shot(page, 'FANQIE-after-refresh');
  }
  const refreshSum = summarize(logs);
  out.refresh = {
    visible: refreshOk,
    api: refreshSum.apiCalls.slice(0, 20),
    apiErrors: refreshSum.apiErrors,
    consoleErrors: refreshSum.consoleErrors.map((c) => c.text).slice(0, 8),
  };

  // 7. 登录按钮（仅确认可点击并进入等待态，不真的扫码）
  resetLogs(logs);
  const loginBtn = page.getByRole('button', { name: /扫码登录/ }).first();
  if (await loginBtn.isVisible().catch(() => false)) {
    await loginBtn.click();
    await page.waitForTimeout(2500);
    const t = await visibleText(page);
    out.login = {
      waiting: t.includes('等待扫码'),
      cancelVisible: t.includes('取消'),
      api: summarize(logs).apiCalls.slice(0, 10),
    };
    await shot(page, 'FANQIE-login-waiting');
    const cancel = page.getByRole('button', { name: '取消' }).first();
    if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
  }

  // 8. 返回书架
  const backBtn = page.getByRole('button', { name: /返回书架/ }).first();
  out.back = await backBtn.isVisible().catch(() => false);
  if (out.back) {
    await backBtn.click();
    await page.waitForTimeout(800);
    out.backToShelf = (await visibleText(page)).includes('导入作品') || (await visibleText(page)).includes('书架');
  }

  // 9. 面板文案异常检测
  const textIssues = out.buttons.filter((b) => !b.text && !b.aria && !b.title);
  if (textIssues.length) out.issues.push(`icon-only 且无 aria/title 的按钮 ${textIssues.length} 个`);
  const spaced = out.buttons.filter((b) => /[\u4e00-\u9fa5]\s+[\u4e00-\u9fa5]/.test(b.text));
  if (spaced.length) out.issues.push(`按钮文字含异常空格：${spaced.map((b) => b.text).join(' | ')}`);

  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('fanqie-author-platform', out);
  await browser.close();
}
