/**
 * L9 题材与封面闭环：选男频「都市高武」→ 点生成（成功，或失败但给出可执行提示）→ 刷新后题材仍在。
 *
 * 选择器的真源（上一版靠「页面上有个文本叫都市高武」猜，红得没有信息量）：
 *   · 频道页签：views/cover/blocks/CoverTextStyleBlock.tsx:228  data-testid=cover-genre-channel-male
 *   · 题材胶囊：同文件 :246                              data-testid=cover-genre-chip-<分类名>
 *   · 生成按钮：views/cover/CoverStudio.tsx:2130         data-testid=cover-generate-button
 * 分类名来自 CoverStudio.tsx:145 的 MALE_CATEGORIES（首屏就有「都市高武」）。
 *
 * 生成上游可能被拒（t048 记录：实名/限流），所以允许「失败但给出可执行提示」这一支：
 * 断言的是用户看得到下一步该做什么，而不是硬要一张图。
 */
import { test, expect } from './lib/fixtures';
import { apiGet } from './lib/api';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'ui-frontend/src/views/cover/blocks/CoverTextStyleBlock.tsx', line: 246, why: '题材胶囊（选中态 aria-pressed 与 onChange）' },
  { file: 'ui-frontend/src/views/cover/CoverStudio.tsx', line: 2130, why: '生成按钮与 handleGenerate（端点由 generateRoute 决定）' },
  { file: 'backend/app/api/cover.py', line: 0, why: '封面生成端点与生成记录落库' },
];

test('L9 题材与封面闭环：选男频都市高武 → 生成或可执行提示 → 刷新后仍在', async ({ page, loop, request }) => {
  const rec = loop('L9', SUSPECTS);

  await rec.phase('ui', '在封面页选中男频「都市高武」', async () => {
    await page.goto('/cover');
    const gen = page.locator('[data-testid="cover-generate-button"]');
    await expect(gen, '封面页没有渲染「生成」按钮（页面没加载出来）').toBeVisible({ timeout: 90_000 });
    await page.locator('[data-testid="cover-genre-channel-male"]').click();
    const chip = page.locator('[data-testid="cover-genre-chip-都市高武"]');
    await expect(chip, '男频频道下没有「都市高武」这个题材胶囊').toBeVisible({ timeout: 30_000 });
    await chip.click();
    await expect(chip, '点了「都市高武」但它的选中态没变（aria-pressed 不是 true）').toHaveAttribute('aria-pressed', 'true', { timeout: 15_000 });
    rec.note('题材选中：男频 / 都市高武（aria-pressed=true）');
  });

  await rec.phase('api', '点生成 → 真的发出封面生成请求（成功或给可执行提示）', async () => {
    const hits: Array<{ url: string; status: number; body: string }> = [];
    page.on('response', async (res) => {
      if (/\/api\/cover\/(generate|records)/.test(res.url())) {
        const body = await res.text().catch(() => '');
        hits.push({ url: res.url().replace(/^https?:\/\/[^/]+/, ''), status: res.status(), body: body.slice(0, 300) });
      }
    });
    const route = await page.locator('[data-testid="cover-generate-button"]').getAttribute('data-generate-route');
    rec.note('生成按钮声明的路由：' + (route || '（无）'));
    await page.locator('[data-testid="cover-generate-button"]').click({ force: true });
    await expect
      .poll(() => hits.filter((h) => h.url.includes('/generate')).length, {
        timeout: 60_000,
        message: '点了生成后 60s 内没有发出任何 /api/cover/generate* 请求',
      })
      .toBeGreaterThan(0);
    const last = hits.filter((h) => h.url.includes('/generate')).pop()!;
    rec.note('生成接口：HTTP ' + last.status + ' ' + last.url + ' ' + last.body.slice(0, 160));
    rec.recordBackendRequests(['/api/cover/generate', '/api/cover/records']);
    if (last.status >= 400) {
      const hint = page.locator('[data-testid="cover-generate-failure"], [role="alert"], .ant-message-notice-content, .ant-alert, .ant-modal-content').first();
      await expect(hint, '生成失败（HTTP ' + last.status + '）但界面没有任何可执行提示').toBeVisible({ timeout: 20_000 });
      rec.note('上游拒绝（HTTP ' + last.status + '）：界面给了可执行提示，符合本用例的允许分支');
    }
  });

  await rec.phase('db', '生成记录接口可用（成功时记录真的落库）', async () => {
    const res = await apiGet(request, '/api/cover/records?limit=5');
    expect(res.ok, 'GET /api/cover/records 返回 HTTP ' + res.status).toBeTruthy();
    const body = JSON.stringify(res.body);
    rec.note('生成记录接口返回长度 ' + body.length + '：' + body.slice(0, 180));
  });

  await rec.phase('reload', '刷新后题材选择仍在', async () => {
    await page.reload();
    const chip = page.locator('[data-testid="cover-genre-chip-都市高武"]');
    await expect(chip, '刷新后题材列表消失').toBeVisible({ timeout: 60_000 });
    await expect(chip, '刷新后「都市高武」的选中态丢了（题材配置没有持久化）').toHaveAttribute('aria-pressed', 'true', { timeout: 15_000 });
  });
});
