/**
 * T-455 截图台：只负责出图，不参与回归断言（断言在 vitest 里）。
 * 直开 T-388 实测台上的**真实** ModelManagerModal（真实 antd / 真实 CSS），
 * 自定义中转站不可真连 ⇒ 只把 /api/ai/models/fetch-remote 这一次响应换成固定 3 条。
 */
import { expect, test } from '@playwright/test';

const SHOTS = '../docs/screenshots';

test('T-455 自定义模型 API：禁用态 / 拉取弹窗 / 确认后填充', async ({ page }) => {
  /** 「未读目录」的现场证据：真浏览器里把每一次请求都记下来 */
  const sent: string[] = [];
  let fetchRemoteBody = '';
  page.on('request', req => {
    sent.push(req.method() + ' ' + req.url());
    if (req.url().includes('/ai/models/fetch-remote')) fetchRemoteBody = req.postData() || '';
  });
  await page.route('**/api/ai/models/fetch-remote', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      code: 0,
      message: 'success',
      data: {
        models: [
          { id: 'qwen-max', name: 'qwen-max' },
          { id: 'qwen-plus', name: 'qwen-plus' },
          { id: 'qwen-turbo', name: 'qwen-turbo' },
        ],
        count: 3,
        reason: null,
        adapter: 'openai',
        catalog: { source: 'network' },
      },
    }),
  }));

  await page.setViewportSize({ width: 900, height: 780 });
  await page.goto('/t388-harness.html?panel=model-manager');
  await page.getByTestId('mm-tabs').waitFor();

  // 1) 自定义模型 API：未填地址 ⇒ 按钮禁用，悬停说明「先填接口地址」
  await page.getByText('自定义模型 API').click();
  await page.getByTestId('mm-custom-baseurl').waitFor();
  await page.getByTestId('mm-custom-fetch-wrap').hover();
  await page.waitForTimeout(600);
  await page.screenshot({ path: SHOTS + '/t455-1-custom-fetch-disabled.png' });

  // 2) 填地址 + 密钥 ⇒ 点获取 ⇒ 既有选择框
  await page.getByTestId('mm-custom-baseurl').fill('https://gateway.example.com/v1');
  await page.getByTestId('mm-custom-apikey').fill('sk-t455-demo');
  await page.getByTestId('mm-custom-fetch').click();
  await page.getByText('选择要添加的模型').waitFor();
  await page.waitForTimeout(400);
  await page.screenshot({ path: SHOTS + '/t455-2-custom-fetch-picker.png' });

  // 3) 勾 2 个 ⇒ 添加所选 ⇒ 模型 ID 已填充
  await page.locator('[data-testid="mm-picker-row"][data-model-id="qwen-max"] input[type="checkbox"]').check();
  await page.locator('[data-testid="mm-picker-row"][data-model-id="qwen-plus"] input[type="checkbox"]').check();
  await page.getByTestId('mm-picker-add').click();
  await page.getByText('选择要添加的模型').waitFor({ state: 'hidden' });
  await page.waitForTimeout(400);
  await page.screenshot({ path: SHOTS + '/t455-3-custom-model-ids-filled.png' });

  // 4) 现场证据（打印到 stdout）：请求体只有 provider/baseUrl/apiKey，且没有任何 catalog 请求
  // eslint-disable-next-line no-console
  console.log('[T-455] fetch-remote 请求体 =', fetchRemoteBody);
  // eslint-disable-next-line no-console
  console.log('[T-455] 本轮全部请求 =\n' + sent.join('\n'));
  // 只看接口调用：dev server 的模块源码（providerCatalog.ts 等）不算接口请求
  expect(sent.filter(u => u.includes('/api/') && /catalog/i.test(u))).toEqual([]);
  expect(Object.keys(JSON.parse(fetchRemoteBody))).toEqual(['provider', 'baseUrl', 'apiKey']);
});
