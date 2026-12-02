// 复核：孵化列表「新建孵化作品」点击后的落点（是否白屏）
import { openApp, goto, shot, writeResult, visibleText, summarize } from './probe-lib.mjs';

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = {};

try {
  await goto(page, '/incubate', { wait: 3000 });
  // 记录所有按钮文本
  out.buttons = await page.evaluate(() =>
    Array.from(document.querySelectorAll('button')).filter((b) => b.offsetParent !== null).map((b) => (b.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean),
  );
  const btn = page.locator('button').filter({ hasText: /新建孵化作品|新建孵化项目/ }).first();
  out.entryText = (await btn.innerText().catch(() => '')).trim();
  out.clicked = await btn.click({ timeout: 5000 }).then(() => true).catch(() => false);
  for (const wait of [1500, 3000, 6000, 10000]) {
    await page.waitForTimeout(wait === 1500 ? 1500 : wait - (wait === 3000 ? 1500 : wait === 6000 ? 3000 : 6000));
    const body = (await visibleText(page)).replace(/\s+/g, ' ').trim();
    out[`t${wait}`] = { url: page.url(), len: body.length, head: body.slice(0, 200) };
    if (wait === 10000) await shot(page, 'INC-new-after10s');
  }
  out.summary = summarize(logs);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('incubation-new-entry', out);
  await browser.close();
}
