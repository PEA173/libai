// 番茄作家平台面板 v2：五个菜单 / Cookie 弹窗 / 刷新 / 扫码登录 / 返回
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { menus: [], dialogs: [] };

const norm = (s) => (s || '').replace(/\s+/g, '');

async function clickNorm(target) {
  const btns = page.locator('button, [role="button"]');
  const n = await btns.count();
  for (let i = 0; i < n; i++) {
    const b = btns.nth(i);
    if (!(await b.isVisible().catch(() => false))) continue;
    if (norm(await b.innerText().catch(() => '')) !== norm(target)) continue;
    return b.click({ timeout: 4000 }).then(() => true).catch(() => false);
  }
  return false;
}

try {
  await goto(page, '/', { wait: 2600 });
  await clickNorm('番茄作家平台');
  await page.waitForTimeout(2800);
  await shot(page, 'FANQIE2-panel');

  // 面板容器文本：从「作品管理」菜单起算，避开整页噪音
  const panelText = await page.evaluate(() => {
    const el = Array.from(document.querySelectorAll('div')).find(
      (d) => (d.innerText || '').includes('刷新数据（清除缓存）') && (d.innerText || '').includes('请先登录番茄作家平台'),
    );
    return el ? el.innerText.replace(/\s+/g, ' ').slice(0, 900) : '';
  });
  out.panelText = panelText;

  // 五个菜单：点击后读取面板容器文本是否变化（未登录时应统一登录引导）
  let prev = panelText;
  for (const name of ['工作台', '作品管理', '数据统计', '收益分析', '互动管理']) {
    resetLogs(logs);
    const clicked = await clickNorm(name);
    await page.waitForTimeout(800);
    const now = await page.evaluate(() => {
      const el = Array.from(document.querySelectorAll('div')).find(
        (d) => (d.innerText || '').includes('刷新数据（清除缓存）') && (d.innerText || '').includes('请先登录番茄作家平台'),
      );
      return el ? el.innerText.replace(/\s+/g, ' ').slice(0, 900) : '';
    });
    out.menus.push({
      name,
      clicked,
      changed: now !== prev,
      stillLoginGuide: now.includes('请先登录番茄作家平台'),
      api: summarize(logs).apiCalls.slice(0, 4),
    });
    prev = now;
  }
  await shot(page, 'FANQIE2-menu');

  // Cookie 弹窗（等待异步挂载，最多 8s）
  const cookieBtn = page.getByRole('button', { name: /手动粘贴Cookie/ }).first();
  out.cookieBtn = await cookieBtn.count();
  if (await cookieBtn.count()) {
    await cookieBtn.click();
    let modalVisible = false;
    for (let i = 0; i < 16; i++) {
      modalVisible = await page.locator('.ant-modal-content').first().isVisible().catch(() => false);
      if (modalVisible) break;
      await page.waitForTimeout(500);
    }
    out.dialogs.push({ name: 'cookie-modal', modalVisible });
    if (modalVisible) {
      await shot(page, 'FANQIE2-cookie-modal');
      out.cookieModalText = (await page.locator('.ant-modal-content').first().innerText()).replace(/\s+/g, ' ').slice(0, 300);
      await clickNorm('保存并同步');
      await page.waitForTimeout(1000);
      out.dialogs.push({ name: 'cookie-empty-submit', toast: await textIfPresent(page, '.ant-message') });
      await clickNorm('取消');
      await page.waitForTimeout(500);
    }
  }

  // 刷新数据（清除缓存）
  resetLogs(logs);
  out.refresh = { clicked: await clickNorm('刷新数据（清除缓存）') };
  await page.waitForTimeout(2600);
  const s = summarize(logs);
  out.refresh.api = s.apiCalls.filter((a) => /author-platform|downloader/i.test(a.url)).slice(0, 12);
  out.refresh.apiErrors = s.apiErrors;
  out.refresh.toast = await textIfPresent(page, '.ant-message');
  await shot(page, 'FANQIE2-refresh');

  // 扫码登录 → 等待态 → 取消
  resetLogs(logs);
  out.login = { clicked: await clickNorm('扫码登录') };
  await page.waitForTimeout(2500);
  const t = await visibleText(page);
  out.login.waiting = t.includes('等待扫码');
  out.login.cancelVisible = t.includes('取消');
  out.login.api = summarize(logs).apiCalls.slice(0, 6);
  await shot(page, 'FANQIE2-login-waiting');
  out.login.cancelled = await clickNorm('取消');

  // 返回书架
  out.backClicked = await clickNorm('返回书架');
  await page.waitForTimeout(1500);
  out.backToShelf = (await visibleText(page)).includes('导入作品') || (await visibleText(page)).includes('新建作品');
  await shot(page, 'FANQIE2-back');

  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('fanqie-author-platform2', out);
  await browser.close();
}
