// 番茄发布助手抽屉：结构、按钮、未绑定拦截提示
import { openApp, goto, shot, writeResult, summarize, resetLogs } from './probe-lib.mjs';

const NOVEL = '1794659231374';
const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = {};

try {
  await goto(page, `/chapters/${NOVEL}`, { wait: 5000 });
  const btn = page.locator('[data-testid="chapter-publish-controls"] button').filter({ hasText: '番茄发布助手' }).first();
  await btn.click();
  await page.waitForTimeout(4000);

  out.drawerCount = await page.locator('.ant-drawer').count();
  out.drawerClasses = await page.evaluate(() =>
    Array.from(document.querySelectorAll('[class*="drawer"], [role="dialog"]'))
      .filter((e) => e.offsetParent !== null)
      .slice(0, 12)
      .map((e) => ({ cls: e.className.toString().slice(0, 120), text: (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120) })),
  );
  const drawer = page.locator('.ant-drawer').filter({ hasText: '番茄小说' }).first();
  out.visible = await drawer.isVisible().catch(() => false);
  out.text = (await drawer.innerText().catch(() => '')).replace(/\s+/g, ' ').trim().slice(0, 1500);
  out.buttons = await drawer.locator('button').evaluateAll((bs) =>
    bs.map((b) => ({ text: (b.innerText || '').replace(/\s+/g, ' ').trim(), disabled: b.disabled, aria: b.getAttribute('aria-label') || '' })),
  );
  await shot(page, 'PUB-fanqie-drawer2');

  // 切到手动输入模式，验证「确认绑定」禁用态与输入后可用
  const manualTab = drawer.getByRole('button', { name: '手动输入作品ID' }).first();
  if (await manualTab.count()) {
    await manualTab.click();
    await page.waitForTimeout(500);
    const confirm = drawer.getByRole('button', { name: '确认绑定' }).first();
    out.manual = {
      confirmDisabledEmpty: await confirm.isDisabled().catch(() => null),
      inputs: await drawer.locator('input').evaluateAll((els) => els.map((e) => e.placeholder)),
    };
    await drawer.locator('input[placeholder*="作品ID"]').first().fill('7123456789').catch(() => {});
    await page.waitForTimeout(300);
    out.manual.confirmEnabledAfterInput = !(await confirm.isDisabled().catch(() => true));
    // 不真的绑定（会写库并依赖番茄登录），只验证交互态
  }

  // 上传按钮在未绑定时应为 disabled；点击「应用内打开作家后台」应新开内置浏览器标签
  resetLogs(logs);
  const upload = drawer.getByRole('button', { name: /一键上传到草稿箱/ }).first();
  out.uploadDisabled = await upload.isDisabled().catch(() => null);
  const openCenter = drawer.getByRole('button', { name: /应用内打开作家后台/ }).first();
  if (await openCenter.count()) {
    await openCenter.click();
    await page.waitForTimeout(2500);
    const s = summarize(logs);
    out.openCenter = {
      url: page.url(),
      tabsCreated: s.apiCalls.filter((a) => /browser/i.test(a.url)).slice(0, 6),
      toast: (await page.locator('.ant-message').innerText().catch(() => '')).replace(/\s+/g, ' ').trim(),
    };
    await shot(page, 'PUB-fanqie-open-center');
    await page.goBack().catch(() => {});
    await page.waitForTimeout(1200);
  }

  // 关闭抽屉（用关闭按钮，不用盲点坐标）
  const closeBtn = page.locator('.ant-drawer').filter({ hasText: '番茄小说' }).locator('button.ant-drawer-close').first();
  if (await closeBtn.count()) await closeBtn.click().catch(() => {});
  await page.waitForTimeout(800);
  out.closed = !(await page.locator('.ant-drawer').filter({ hasText: '番茄小说' }).first().isVisible().catch(() => false));
  out.finalUrl = page.url();
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('fanqie-publish-drawer', out);
  await browser.close();
}
