// 假模型：测试连通性错误提示 → 删除测试供应商
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'provider-fake-key2.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 900));
};

resetLogs(logs);
await goto(page, '/ai/models', { wait: 8000 });
const card = page.locator('.ant-card').filter({ hasText: 'E2E假Key测试' }).first();
const cardCount = await card.count();
rec('FAKE-card', { cardCount, text: cardCount ? (await card.innerText()).slice(0, 600) : '' });
if (cardCount) {
  const buttons = await card.locator('button').evaluateAll((bs) => bs.map((b) => ({ text: (b.innerText || '').trim(), title: b.getAttribute('title'), aria: b.getAttribute('aria-label'), html: b.innerHTML.slice(0, 80) })));
  rec('FAKE-buttons', { buttons });
  // 点击测试连通性 / 立即连接
  let clicked = false;
  for (const sel of ['button[title*="测试"]', 'button[aria-label*="测试"]', 'button:has-text("立即连接")', 'button:has-text("连接")']) {
    const b = card.locator(sel).first();
    if (await b.count()) {
      await b.click();
      clicked = true;
      break;
    }
  }
  await page.waitForTimeout(6000);
  const state = await page.evaluate(() => ({
    messages: [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()).filter(Boolean),
    cardText: (document.querySelector('.ant-card')?.innerText || '').slice(0, 300),
  }));
  await shot(page, 'PROV-fake-test-result');
  rec('FAKE-test', { clicked, ...state, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });

  // 删除测试供应商
  resetLogs(logs);
  const del = card.locator('button').filter({ hasText: /删\s*除/ }).first();
  if (await del.count()) {
    await del.click();
    await page.waitForTimeout(800);
    const confirm = page.locator('.ant-popconfirm button, .ant-modal-wrap:not([style*="display: none"]) button').filter({ hasText: /确\s*定|确\s*认|删\s*除/ }).first();
    if (await confirm.count()) {
      await confirm.click();
      await page.waitForTimeout(4000);
    }
    await shot(page, 'PROV-fake-deleted');
    const after = await page.evaluate(() => (document.body.innerText || '').slice(0, 500));
    rec('FAKE-delete', { removed: !after.includes('E2E假Key测试'), api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
  } else {
    rec('FAKE-delete', { error: '找不到删除按钮' });
  }
}
await browser.close();
