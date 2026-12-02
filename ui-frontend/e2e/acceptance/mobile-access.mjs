// 手机访问：设置页二维码/局域网地址 + 移动端页面（视口模拟）与灵感闪记
import fs from 'node:fs';
import path from 'node:path';
import { openApp, goto, shot, EVIDENCE, summarize, resetLogs, BASE } from './probe-lib.mjs';

const OUT = path.join(EVIDENCE, 'mobile-access.jsonl');
fs.writeFileSync(OUT, '', 'utf-8');
const rec = (id, data) => {
  fs.appendFileSync(OUT, JSON.stringify({ id, ...data }) + '\n', 'utf-8');
  console.log(id, JSON.stringify(data).slice(0, 800));
};

// ---------- A. 桌面：设置页二维码 ----------
const desktop = await openApp({ viewport: { width: 1600, height: 1000 } });
{
  const { browser, page, logs } = desktop;
  resetLogs(logs);
  await goto(page, '/settings?tab=mobile', { wait: 6000 });
  const info = await page.evaluate(async () => {
    const text = document.body.innerText || '';
    const url = (text.match(/http:\/\/\d+\.\d+\.\d+\.\d+:\d+\/mobile/) || [])[0] || '';
    const canvases = [...document.querySelectorAll('canvas')].map((c) => ({ w: c.width, h: c.height }));
    let decoded = [];
    try {
      if ('BarcodeDetector' in window) {
        const det = new window.BarcodeDetector({ formats: ['qr_code'] });
        for (const c of document.querySelectorAll('canvas')) {
          try {
            const codes = await det.detect(c);
            decoded.push(...codes.map((x) => x.rawValue));
          } catch (e) {
            decoded.push('detect-error:' + String(e).slice(0, 80));
          }
        }
      } else {
        decoded.push('BarcodeDetector-unavailable');
      }
    } catch (e) {
      decoded.push('detector-error:' + String(e).slice(0, 80));
    }
    return { url, canvases, decoded, textHead: text.slice(0, 1200) };
  });
  await shot(page, 'MOBILE-settings-qr');
  rec('MOBILE-settings', { ...info, errors: summarize(logs) });
  await browser.close();
}

// ---------- B. 手机视口：/mobile ----------
const mobile = await openApp({
  viewport: { width: 390, height: 844 },
  contextOptions: {
    isMobile: true,
    hasTouch: true,
    deviceScaleFactor: 2,
    userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
  },
});
{
  const { browser, page, logs } = mobile;
  resetLogs(logs);
  await goto(page, '/mobile', { wait: 6000 });
  const head = await page.evaluate(() => ({ url: location.href, text: (document.body.innerText || '').slice(0, 1200) }));
  await shot(page, 'MOBILE-page');
  rec('MOBILE-page', { ...head, errors: summarize(logs) });
  // 切换模式
  for (const label of ['审批与指令', '码字与审阅']) {
    const el = page.getByText(label, { exact: false }).first();
    if (await el.count()) {
      await el.click();
      await page.waitForTimeout(1200);
      const t = await page.evaluate(() => (document.body.innerText || '').slice(0, 700));
      rec(`MOBILE-mode-${label}`, { text: t });
      await shot(page, `MOBILE-mode-${label}`);
    }
  }
  // 字号 A+ / A-
  const fontBefore = await page.evaluate(() => getComputedStyle(document.querySelector('[class*="editor"], [contenteditable="true"], body')).fontSize);
  const plus = page.getByText('A+', { exact: true }).first();
  if (await plus.count()) {
    await plus.click();
    await page.waitForTimeout(600);
  }
  const fontAfter = await page.evaluate(() => getComputedStyle(document.querySelector('[class*="editor"], [contenteditable="true"], body')).fontSize);
  rec('MOBILE-font', { before: fontBefore, after: fontAfter });

  // 灵感闪记页
  resetLogs(logs);
  await goto(page, '/mobile/memo', { wait: 5000 });
  const memoHead = await page.evaluate(() => ({ url: location.href, text: (document.body.innerText || '').slice(0, 800) }));
  rec('MEMO-page', memoHead);
  const title = page.locator('input[placeholder*="九龙拉棺"]').first();
  const content = page.locator('textarea[placeholder*="随手记"]').first();
  if (await title.count()) {
    await title.fill('【E2E-验收】手机灵感闪记');
    await content.fill('在手机上记录的一条验收灵感：潮汐信标的坐标指向旧港地下。');
    await page.getByText('记录闪现灵感', { exact: false }).first().click();
    await page.waitForTimeout(1800);
    const afterAdd = await page.evaluate(() => (document.body.innerText || '').slice(0, 900));
    await shot(page, 'MEMO-after-add');
    rec('MEMO-add', { hasItem: afterAdd.includes('手机灵感闪记'), text: afterAdd, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
    // 同步到电脑
    const sync = page.getByText('同步到电脑', { exact: false }).first();
    if (await sync.count()) {
      resetLogs(logs);
      await sync.click();
      await page.waitForTimeout(3000);
      const msgs = await page.evaluate(() => [...document.querySelectorAll('.ant-message-notice-content')].map((e) => e.innerText));
      rec('MEMO-sync', { messages: msgs, api: logs.api.filter((a) => a.method !== 'GET'), errors: summarize(logs) });
    }
  }
  // /m/memo 路由
  await goto(page, '/m/memo', { wait: 4000 });
  const m = await page.evaluate(() => ({ url: location.href, text: (document.body.innerText || '').slice(0, 500) }));
  rec('MEMO-m-route', m);
  await shot(page, 'MEMO-m-route');
  await browser.close();
}
