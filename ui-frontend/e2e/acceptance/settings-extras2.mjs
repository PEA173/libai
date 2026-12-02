// 设置补充二：插件下拉 / Obsidian 自动检测 / 远程访问 / 字体下载
import { openApp, goto, shot, writeResult, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = {};

async function closeAi() {
  const btn = page.locator('button[aria-label="关闭 (Esc)"]').first();
  if (await btn.isVisible().catch(() => false)) await btn.click().catch(() => {});
}

async function clickNormalized(target) {
  const norm = (s) => (s || '').replace(/\s+/g, '');
  const btns = page.locator('button');
  const n = await btns.count();
  for (let i = 0; i < n; i++) {
    const b = btns.nth(i);
    if (!(await b.isVisible().catch(() => false))) continue;
    if (norm(await b.innerText().catch(() => '')) !== norm(target)) continue;
    if (await b.isDisabled().catch(() => true)) return { disabled: true };
    resetLogs(logs);
    const ok = await b.click({ timeout: 3500 }).then(() => true).catch(() => false);
    await page.waitForTimeout(1300);
    const s = summarize(logs);
    return {
      ok,
      toast: await textIfPresent(page, '.ant-message'),
      modal: await textIfPresent(page, '.ant-modal-title'),
      drawer: await textIfPresent(page, '.ant-drawer-title'),
      menu: await page.locator('[role="menuitem"]').evaluateAll((els) =>
        els.filter((e) => e.offsetParent !== null).map((e) => (e.innerText || '').replace(/\s+/g, ' ').trim())),
      api: s.apiCalls.slice(0, 8),
      apiErrors: s.apiErrors,
    };
  }
  return { notFound: true };
}

try {
  // 1. 插件：添加插件下拉
  await goto(page, '/settings?tab=plugins', { wait: 2800 });
  await closeAi();
  out.plugins = {
    addMenu: await clickNormalized('+ 添加插件'),
    refresh: await clickNormalized('刷新状态'),
  };
  await page.keyboard.press('Escape').catch(() => {});
  await shot(page, 'SETTINGS3-plugins');

  // 2. Obsidian 自动检测
  await goto(page, '/settings?tab=obsidian', { wait: 2800 });
  await closeAi();
  out.obsidian = {
    detect: await clickNormalized('自动检测本机 Obsidian'),
  };
  out.obsidian.inputs = await page.evaluate(() =>
    Array.from(document.querySelectorAll('input')).filter((i) => i.offsetParent !== null).map((i) => ({ v: i.value, ph: i.placeholder })).slice(0, 10));
  await shot(page, 'SETTINGS3-obsidian');

  // 3. 远程访问
  await goto(page, '/settings?tab=mobile', { wait: 2800 });
  await closeAi();
  out.mobile = {};
  for (const t of ['刷新配置', '复制链接', '检测公网连通性', '连通测试', '在新标签打开']) {
    out.mobile[t] = await clickNormalized(t);
    if (out.mobile[t]?.ok === false) {
      // 失败一次就不再尝试同一目标
    }
  }
  await shot(page, 'SETTINGS3-mobile');

  // 4. 字体下载
  await goto(page, '/settings?tab=fonts', { wait: 2800 });
  await closeAi();
  out.fonts = { clicks: [] };
  const dl = page.getByRole('button', { name: /下\s*载/ });
  const n = await dl.count();
  out.fonts.count = n;
  for (let i = 0; i < n; i++) {
    const b = dl.nth(i);
    if (!(await b.isVisible().catch(() => false)) || (await b.isDisabled().catch(() => true))) continue;
    resetLogs(logs);
    const label = await b.evaluate((el) => (el.closest('.ant-card')?.innerText || '').replace(/\s+/g, ' ').slice(0, 60)).catch(() => '');
    await b.click({ timeout: 4000 }).catch(() => {});
    await page.waitForTimeout(2200);
    const s = summarize(logs);
    out.fonts.clicks.push({
      label,
      toast: await textIfPresent(page, '.ant-message'),
      requests: s.apiCalls.filter((a) => /font|\.ttf|\.woff|download/i.test(a.url)).slice(0, 8),
      failed: s.failedRequests,
    });
  }
  out.fonts.reset = await clickNormalized('恢复默认字体');
  await shot(page, 'SETTINGS3-fonts');

  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('settings-extras2', out);
  await browser.close();
}
