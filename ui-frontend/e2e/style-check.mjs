/* 临时视觉验证脚本：DOM computed style 验证 Typography/Button 几何 token 生效 */
import { chromium } from '@playwright/test';

const BASE = 'http://localhost:5200';

const browser = await chromium.launch({ channel: 'chrome' });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
await page.route('**/api/ai/model-config', route =>
  route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ code: 0, data: { models: [], defaultModelId: null } }) })
);

async function styleOf(selector, prop, nth = 0) {
  return page.evaluate(
    ([sel, prop, i]) => {
      const els = document.querySelectorAll(sel);
      const el = els[i];
      if (!el) return `MISSING(${sel})`;
      return getComputedStyle(el)[prop];
    },
    [selector, prop, nth]
  );
}

async function check(label, actual, expectPart) {
  const ok = String(actual).includes(expectPart);
  console.log(`${ok ? 'PASS' : 'FAIL'} ${label}: ${actual} (期望含 ${expectPart})`);
}

// 1. 书架页标题（antd h4 → 应 18px / 600）
await page.goto(BASE + '/', { waitUntil: 'networkidle' });
await page.waitForTimeout(800);
await check('书架页标题字号(h4)', await styleOf('h4.ant-typography', 'fontSize'), '18');
await check('书架页标题字重', await styleOf('h4.ant-typography', 'fontWeight'), '600');
// 2. 顶栏 pageTitle（16px strong）
await check('顶栏 pageTitle 字号', await styleOf('.ant-layout-header .ant-typography', 'fontSize', 0), '16');
// 3. 按钮几何（antd Button → controlHeight 34）
await check('按钮高度', await styleOf('.ant-btn', 'height'), '34');
// 4. 正文基底字号（antd fontSize 14 → body）
await check('body 字号', await styleOf('body', 'fontSize'), '14');

// 5. 设置页标题 h4
await page.goto(BASE + '/settings', { waitUntil: 'networkidle' });
await page.waitForTimeout(800);
await check('设置页标题字号(h4)', await styleOf('h4.ant-typography', 'fontSize'), '18');
// 6. 模型配置页标题
await page.goto(BASE + '/ai/models', { waitUntil: 'networkidle' });
await page.waitForTimeout(800);
await check('模型配置页标题字号(h4)', await styleOf('h4.ant-typography', 'fontSize'), '18');

await browser.close();
console.log('done');