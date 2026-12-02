// 对照：不发消息时创作 AI 面板会不会自己消失
import { openApp, goto, writeResult, EVIDENCE } from './probe-lib.mjs';
import path from 'node:path';

const { browser, page } = await openApp({ viewport: { width: 1600, height: 1000 } });
await goto(page, '/chapters/1794659231374', { wait: 10000 });
await page.locator('button[aria-label="创作 AI 助手（点击展开/收起）"]').first().click();
await page.waitForTimeout(1500);
const samples = [];
for (let i = 0; i < 8; i++) {
  const st = await page.evaluate(() => {
    const el = document.querySelector('[data-testid="embedded-ai-panel"]');
    return el ? { present: true, w: el.getBoundingClientRect().width } : { present: false };
  });
  samples.push({ t: i * 4, ...st });
  await page.waitForTimeout(4000);
}
writeResult('diag-creative-ai-idle', samples);
console.log(JSON.stringify(samples));
await browser.close();
