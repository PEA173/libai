// 孵化完成页：质量门 / 检测 / AI 质量检查 / 前往修复 / 创建正式作品禁用态
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const PROJECT = 'ip_mwgdnhh0_anbkul';
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 950 } });
const out = {};

const norm = (s) => (s || '').replace(/\s+/g, '');

async function clickNorm(target) {
  const btns = page.locator('button');
  const n = await btns.count();
  for (let i = 0; i < n; i++) {
    const b = btns.nth(i);
    if (!(await b.isVisible().catch(() => false))) continue;
    if (norm(await b.innerText().catch(() => '')) !== norm(target)) continue;
    if (await b.isDisabled().catch(() => true)) return { disabled: true };
    resetLogs(logs);
    const ok = await b.click({ timeout: 4000 }).then(() => true).catch(() => false);
    await page.waitForTimeout(1200);
    return { ok, ...(await snap()) };
  }
  return { notFound: true };
}

async function snap() {
  const s = summarize(logs);
  return {
    toast: await textIfPresent(page, '.ant-message'),
    modal: await textIfPresent(page, '.ant-modal-title'),
    api: s.apiCalls.slice(0, 10),
    apiErrors: s.apiErrors,
    url: page.url(),
  };
}

try {
  await goto(page, `/incubate/${PROJECT}/workspace`, { wait: 6000 });
  await clickNorm('孵化完成');
  await page.waitForTimeout(1500);
  await shot(page, 'INC-actions-complete');

  const body = (await visibleText(page)).replace(/\s+/g, ' ');
  out.banner = body.match(/创建正式作品的确认流程[^。]*。/)?.[0] || '';
  out.qualityHead = body.match(/作品孵化检查.{0,200}/)?.[0] || '';
  out.createButton = await page.evaluate(() => {
    const b = Array.from(document.querySelectorAll('button')).find((x) => (x.innerText || '').includes('创建正式作品'));
    return b ? { text: b.innerText.replace(/\s+/g, ' ').trim(), disabled: b.disabled, aria: b.getAttribute('aria-label') || '' } : null;
  });

  // 检测（确定性检查）
  out.detect = await clickNorm('检测');
  await page.waitForTimeout(1500);
  await shot(page, 'INC-actions-detect');

  // 执行 AI 质量检查（一次 AI 调用，最多等 90s）
  resetLogs(logs);
  out.aiCheck = await clickNorm('执行 AI 质量检查');
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    const t = (await visibleText(page)).replace(/\s+/g, ' ');
    const toast = await textIfPresent(page, '.ant-message');
    if (/质量检查(完成|通过|未通过)|检查完成|发现\s*\d+\s*项/.test(t) || toast) break;
    await page.waitForTimeout(3000);
  }
  out.aiCheck.afterText = (await visibleText(page)).replace(/\s+/g, ' ').match(/质量检查.{0,300}/)?.[0] || '';
  out.aiCheck.toast = await textIfPresent(page, '.ant-message');
  out.aiCheck.api = summarize(logs).apiCalls.filter((a) => /quality|check|incubate/i.test(a.url)).slice(0, 10);
  out.aiCheck.apiErrors = summarize(logs).apiErrors;
  await shot(page, 'INC-actions-aicheck');

  // 前往修复：点第一个，验证是否跳到对应阶段
  out.fix = await clickNorm('前往修复');
  await page.waitForTimeout(1800);
  out.fix.stageAfter = (await visibleText(page)).replace(/\s+/g, ' ').match(/第\s*\d\s*\/\s*8\s*步\s*([^\s]+)/)?.[1] || '';
  await shot(page, 'INC-actions-fix');

  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('incubation-actions', out);
  await browser.close();
}
