// 字体分区：下载按钮的网络行为与恢复默认
import { openApp, goto, shot, writeResult, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { fonts: [], clicks: [] };

try {
  resetLogs(logs);
  await goto(page, '/settings?tab=fonts', { wait: 3000 });
  const closeAiBtn = page.locator('button[aria-label="关闭 (Esc)"]').first();
  if (await closeAiBtn.isVisible().catch(() => false)) await closeAiBtn.click().catch(() => {});

  out.text = (await page.locator('body').innerText()).replace(/\s+/g, ' ').slice(0, 600);
  out.buttons = await page.evaluate(() =>
    Array.from(document.querySelectorAll('button'))
      .filter((b) => b.offsetParent !== null)
      .map((b) => ({ text: (b.innerText || '').replace(/\s+/g, ' ').trim(), disabled: b.disabled }))
      .filter((b) => b.text),
  );
  // 字体卡片名
  out.cards = await page.evaluate(() =>
    Array.from(document.querySelectorAll('.ant-card-head-title, [class*="font"]'))
      .filter((e) => e.offsetParent !== null)
      .map((e) => (e.innerText || '').replace(/\s+/g, ' ').trim())
      .filter((t) => t && t.length < 40)
      .slice(0, 20),
  );

  // 逐个点「下载」
  const dl = page.getByRole('button', { name: /下\s*载/ });
  const n = await dl.count();
  out.downloadCount = n;
  for (let i = 0; i < n; i++) {
    resetLogs(logs);
    const btn = dl.nth(i);
    if (!(await btn.isVisible().catch(() => false)) || (await btn.isDisabled().catch(() => true))) continue;
    const label = await btn.evaluate((b) => {
      const card = b.closest('.ant-card') || b.parentElement?.parentElement;
      return (card?.innerText || '').replace(/\s+/g, ' ').slice(0, 40);
    }).catch(() => '');
    await btn.click({ timeout: 4000 }).catch(() => {});
    await page.waitForTimeout(2500);
    const s = summarize(logs);
    out.clicks.push({
      index: i,
      label,
      toast: await textIfPresent(page, '.ant-message'),
      requests: s.apiCalls.filter((a) => /font|ttf|woff|oss|cdn|download/i.test(a.url)).slice(0, 10),
      failed: s.failedRequests,
      apiErrors: s.apiErrors,
    });
    await shot(page, `FONT-download-${i + 1}`);
  }

  // 恢复默认
  resetLogs(logs);
  const reset = page.getByRole('button', { name: /恢复默认字体/ }).first();
  if (await reset.count()) {
    await reset.click().catch(() => {});
    await page.waitForTimeout(1500);
    const s = summarize(logs);
    out.reset = { toast: await textIfPresent(page, '.ant-message'), api: s.apiCalls.filter((a) => /font/i.test(a.url)) };
    await shot(page, 'FONT-reset');
  }
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('fonts-download', out);
  await browser.close();
}
