// 供应商假 Key：自定义模型 API → 不可达地址 + 假密钥 → 观察错误提示
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'provider-fake-key.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const { browser, page, logs } = await openApp({ viewport: { width: 1600, height: 1000 } });
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 900));
};

resetLogs(logs);
await goto(page, '/ai/models', { wait: 8000 });
await page.getByText('连接提供商 (货架)', { exact: false }).first().click();
await page.waitForTimeout(1200);
await page.getByText('自定义模型 API', { exact: true }).first().click();
await page.waitForTimeout(1000);
const root = page.locator('.ant-modal-wrap:not([style*="display: none"])').first();
await root.locator('input[placeholder*="我的中转站"]').fill('E2E假Key测试');
await root.locator('input[placeholder*="api.example.com"]').fill('http://127.0.0.1:9/v1');
await root.locator('input[placeholder*="deepseek-chat"]').fill('e2e-fake-model');
const pwd = root.locator('input[type="password"]').last();
if (await pwd.count()) await pwd.fill('sk-e2e-invalid-key');
else await root.locator('input').last().fill('sk-e2e-invalid-key');
await shot(page, 'PROV-fake-filled');
resetLogs(logs);
await root.locator('button').filter({ hasText: /保存并连接/ }).first().click();

const t0 = Date.now();
let messages = [];
while (Date.now() - t0 < 60000) {
  await page.waitForTimeout(1500);
  messages = await page.evaluate(() => [
    ...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice'),
  ].map((e) => (e.innerText || '').trim()).filter(Boolean));
  const modalOpen = await page.locator('.ant-modal-wrap:not([style*="display: none"])').count();
  if (messages.length > 0 || modalOpen === 0) break;
}
await shot(page, 'PROV-fake-result');
const state = await page.evaluate(async () => {
  const cfg = await (await fetch('/api/ai/model-config')).json();
  const models = cfg?.data?.models || [];
  return {
    modalOpen: !!document.querySelector('.ant-modal-wrap:not([style*="display: none"])'),
    messages: [...document.querySelectorAll('.ant-message-notice-content, .ant-notification-notice')].map((e) => (e.innerText || '').trim()),
    fakeModels: models.filter((m) => String(m.name || '').includes('e2e-fake') || String(m.modelId || '').includes('e2e-fake')).map((m) => ({ id: m.id, name: m.name, provider: m.provider, providerId: m.providerId, baseUrl: m.baseUrl })),
    body: (document.body.innerText || '').slice(0, 800),
  };
});
rec('PROV-fake', { waitedMs: Date.now() - t0, ...state, api: logs.api.filter((a) => a.method !== 'GET').slice(-15), errors: summarize(logs) });
await browser.close();
