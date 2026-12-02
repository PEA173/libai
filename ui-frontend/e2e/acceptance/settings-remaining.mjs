// 设置补充：上轮被阻塞的按钮 + 健康诊断 + Obsidian + 左栏分组展开
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const TARGETS = {
  general: ['清除', '新增 TXT 站点', '保存', '刷新', '导出设置'],
  agent_security: ['刷新统计', '刷新审计', '刷新工具'],
  mcp: ['刷新状态', '添加外部服务'],
  plugins: ['+ 添加插件', '刷新状态'],
};

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { clicks: [], health: {}, obsidian: {}, nav: {} };

async function closeAi() {
  const btn = page.locator('button[aria-label="关闭 (Esc)"]').first();
  if (await btn.isVisible().catch(() => false)) {
    await btn.click().catch(() => {});
    await page.waitForTimeout(400);
  }
}

async function clickByText(page, target, label) {
  const norm = (s) => (s || '').replace(/\s+/g, '');
  const btns = page.locator('button');
  const n = await btns.count();
  for (let i = 0; i < n; i++) {
    const b = btns.nth(i);
    if (!(await b.isVisible().catch(() => false))) continue;
    const t = await b.innerText().catch(() => '');
    if (norm(t) !== norm(target)) continue;
    if (await b.isDisabled().catch(() => true)) return { target, label, disabled: true };
    resetLogs(logs);
    const ok = await b.click({ timeout: 3500 }).then(() => true).catch(() => false);
    await page.waitForTimeout(1100);
    const s = summarize(logs);
    const rec = {
      target,
      label,
      ok,
      toast: await textIfPresent(page, '.ant-message'),
      modal: await textIfPresent(page, '.ant-modal-title'),
      drawer: await textIfPresent(page, '.ant-drawer-title'),
      url: page.url(),
      api: s.apiCalls.slice(0, 8),
      apiErrors: s.apiErrors,
    };
    // 关闭弹层，取消优先
    if (await page.locator('.ant-popconfirm').first().isVisible().catch(() => false)) {
      await page.locator('.ant-popconfirm').getByRole('button', { name: /取消/ }).first().click().catch(() => {});
    }
    if (rec.modal) {
      const cancel = page.locator('.ant-modal-content').getByRole('button', { name: /取消|关 闭|关闭/ }).first();
      if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
      else await page.keyboard.press('Escape').catch(() => {});
    }
    if (rec.drawer) {
      const close = page.locator('.ant-drawer').locator('button.ant-drawer-close').first();
      if (await close.count()) await close.click().catch(() => {});
      else await page.keyboard.press('Escape').catch(() => {});
    }
    await page.waitForTimeout(400);
    return rec;
  }
  return { target, label, notFound: true };
}

try {
  for (const [tab, targets] of Object.entries(TARGETS)) {
    await goto(page, `/settings?tab=${tab}`, { wait: 2600 });
    await closeAi();
    for (const t of targets) {
      out.clicks.push(await clickByText(page, t, tab));
      // 若被点进别的路由，回分区继续
      if (!page.url().includes(`tab=${tab}`)) {
        await goto(page, `/settings?tab=${tab}`, { wait: 1600 });
        await closeAi();
      }
    }
    await shot(page, `SETTINGS2-${tab}`);
  }

  // 健康诊断分区
  await goto(page, '/settings?tab=health', { wait: 3500 });
  await closeAi();
  out.health.text = (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 700);
  out.health.buttons = await page.evaluate(() =>
    Array.from(document.querySelectorAll('button'))
      .filter((b) => b.offsetParent !== null)
      .map((b) => (b.innerText || '').replace(/\s+/g, ' ').trim())
      .filter(Boolean),
  );
  for (const t of ['重新检测', '刷新', '重新诊断', '导出报告']) {
    if (out.health.buttons.some((b) => b.replace(/\s+/g, '') === t)) out.health.detail = await clickByText(page, t, 'health');
  }
  await shot(page, 'SETTINGS2-health');

  // Obsidian 分区
  await goto(page, '/settings?tab=obsidian', { wait: 3000 });
  await closeAi();
  out.obsidian.text = (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 700);
  out.obsidian.buttons = await page.evaluate(() =>
    Array.from(document.querySelectorAll('button'))
      .filter((b) => b.offsetParent !== null)
      .map((b) => (b.innerText || '').replace(/\s+/g, ' ').trim())
      .filter(Boolean),
  );
  out.obsidian.detect = await clickByText(page, '检测', 'obsidian');
  await shot(page, 'SETTINGS2-obsidian');

  // 左栏分组展开后的子项
  await goto(page, '/settings', { wait: 2500 });
  await closeAi();
  for (const g of ['通用', '模型与 Agent', '插件与连接', '远程访问', '历史与诊断']) {
    const norm = (s) => (s || '').replace(/\s+/g, '');
    const btns = page.locator('button');
    const n = await btns.count();
    let clicked = false;
    for (let i = 0; i < n; i++) {
      const b = btns.nth(i);
      if (!(await b.isVisible().catch(() => false))) continue;
      const t = await b.innerText().catch(() => '');
      if (norm(t) === norm(g)) {
        await b.click().catch(() => {});
        clicked = true;
        break;
      }
    }
    await page.waitForTimeout(600);
    out.nav[g] = {
      clicked,
      buttons: await page.evaluate(() =>
        Array.from(document.querySelectorAll('button'))
          .filter((b) => b.offsetParent !== null)
          .map((b) => (b.innerText || '').replace(/\s+/g, ' ').trim())
          .filter(Boolean)
          .slice(0, 40),
      ),
    };
  }
  await shot(page, 'SETTINGS2-nav');

  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('settings-remaining', out);
  await browser.close();
}
