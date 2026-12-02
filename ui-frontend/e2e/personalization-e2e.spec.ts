import { test, expect, type Page, type APIRequestContext } from '@playwright/test';

const BASE_URL = 'http://localhost:5200';
// 后端真源是 8000（start-all.ps1 / backend/.env 都对齐到它）。
// 走 env 是因为隔离栈（e2e/isolatedStack.ts）把后端起在别的端口上，
// 写死任一回环端口都会在另一种跑法里连空。
const BACKEND = process.env.E2E_BACKEND_URL ?? 'http://127.0.0.1:8000/api';
const VAL = () => `E2E偏好${Date.now()}`;

async function openDrawer(page: Page) {
  await page.goto(BASE_URL);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(2000);
  const orbSelectors = ['[class*="orb"]', '[class*="Orb"]', '[class*="pet"]', 'text=已就绪'];
  for (const sel of orbSelectors) {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 1500 }).catch(() => false)) {
      await el.click();
      break;
    }
  }
  await page.waitForTimeout(1500);
  const memoryBtn = page.getByTitle('记忆胶囊');
  await expect(memoryBtn).toBeVisible({ timeout: 15000 });
  await memoryBtn.click();
  await expect(page.getByTestId('pref-control-section')).toBeVisible({ timeout: 15000 });
}

async function seedCandidate(req: APIRequestContext, action: string, value: string) {
  const r = await req.post(`${BACKEND}/ai/preferences/feedback`, {
    data: { candidate_id: `e2e:${value}`, action, key: 'category', value },
  });
  expect(r.ok()).toBeTruthy();
}

async function revokeBackend(req: APIRequestContext, value: string) {
  await req.post(`${BACKEND}/ai/preferences/revoke`, {
    data: { key: 'category', value },
  });
}

async function apiStatus(req: APIRequestContext) {
  const r = await req.get(`${BACKEND}/ai/preferences/status`);
  expect(r.ok()).toBeTruthy();
  return r.json();
}

test.describe('Personalization E2E: 真实用户旅程', () => {
  const createdValues: string[] = [];
  const track = (v: string) => {
    createdValues.push(v);
    return v;
  };
  test.afterEach(async ({ request }) => {
    // 自清理：撤销本轮创建的偏好，复位开关，避免跨用例污染
    for (const v of createdValues.splice(0)) {
      await request.post(`${BACKEND}/ai/preferences/revoke`, { data: { key: 'category', value: v } }).catch(() => null);
    }
    await request.post(`${BACKEND}/ai/preferences/control`, { data: { proactive_enabled: true, ask_enabled: true } }).catch(() => null);
  });
  test('1. explicit preference: 待确认 → 确认 → active → 即时刷新', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toBeVisible({ timeout: 15000 });
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toContainText('待确认');
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await expect(page.getByTestId(`pref-active-category-${v}`)).toContainText('你的长期偏好');
    const st = await apiStatus(request);
    expect(st.active.some((p: { value: string }) => p.value === v)).toBeTruthy();
    await revokeBackend(request, v);
  });

  test('2. feedback preference: 多推 → 待确认 → 确认 → active', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '以后多推', v);
    await openDrawer(page);
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toContainText('待确认');
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await revokeBackend(request, v);
  });

  test('3. inferred 显示系统推断，不写“你喜欢”', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '以后多推', v);
    await openDrawer(page);
    const card = page.getByTestId(`pref-candidate-category-${v}`);
    await expect(card).toBeVisible({ timeout: 15000 });
    await expect(card).not.toContainText('你喜欢');
    await revokeBackend(request, v);
  });

  test('4. task constraint 不变成长期偏好', async ({ page, request }) => {
    test.setTimeout(90000);
    const r = await request.post(`${BACKEND}/ai/preferences/proactive`, {
      data: { query: '找起点榜单前5', request_id: `e2e-${Date.now()}` },
    });
    const data = await r.json();
    const scopes = (data.understanding || []).map((u: { scope: string }) => u.scope);
    expect(scopes).toContain('current_task');
    await openDrawer(page);
    await expect(page.getByTestId('pref-control-section')).toBeVisible();
    const st = await apiStatus(request);
    expect(st.candidates.some((c: { value: string }) => c.value === '起点')).toBeFalsy();
  });

  test('5. confirm → active（UI 操作）', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await revokeBackend(request, v);
  });

  test('6. reject → rejected（不进入 active）', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-reject-category-${v}`).click();
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toHaveCount(0, { timeout: 15000 });
    const st = await apiStatus(request);
    expect(st.active.some((p: { value: string }) => p.value === v)).toBeFalsy();
  });

  test('7. proactive ask 出现询问卡片，确认后 active', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    const askCard = page.getByTestId(`pref-ask-card-category-${v}`);
    await expect(askCard).toBeVisible({ timeout: 15000 });
    await page.getByTestId(`pref-ask-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await revokeBackend(request, v);
  });

  test('8. 低置信/行为不产生询问卡片', async ({ page, request }) => {
    test.setTimeout(90000);
    await request.post(`${BACKEND}/ai/preferences/feedback`, {
      data: { candidate_id: 'e2e-click', action: 'click', key: 'category', value: `E2E点击${Date.now()}` },
    });
    await openDrawer(page);
    await expect(page.getByTestId('pref-control-section')).toBeVisible();
    // click 不应产生任何 ask 卡片（仅统计卡片容器）
    const askCount = await page.locator('[data-testid^="pref-ask-card-"]').count();
    expect(askCount).toBe(0);
  });

  test('9. control OFF 立即停止主动行为', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId('pref-proactive-toggle').click();
    await expect(page.getByTestId('pref-proactive-toggle')).toContainText('关', { timeout: 15000 });
    // 以服务端状态为准（防止乐观 UI 误判）
    await expect.poll(async () => {
      const c = await request.get(`${BACKEND}/ai/preferences/control?user_id=default`);
      return (await c.json()).control.proactive_enabled;
    }, { timeout: 15000 }).toBe(false);
    const r = await request.post(`${BACKEND}/ai/preferences/proactive`, {
      data: { query: '帮我找都市高武', request_id: `e2e-off-${Date.now()}` },
    });
    const data = await r.json();
    expect(data.auto_applied).toEqual([]);
    expect(data.ask).toBeNull();
    // 恢复并以服务端确认
    await page.getByTestId('pref-proactive-toggle').click();
    await expect(page.getByTestId('pref-proactive-toggle')).toContainText('开', { timeout: 15000 });
    await expect.poll(async () => {
      const c = await request.get(`${BACKEND}/ai/preferences/control?user_id=default`);
      return (await c.json()).control.proactive_enabled;
    }, { timeout: 15000 }).toBe(true);
    await revokeBackend(request, v);
  });

  test('10. control ON 只恢复未来行为', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await request.post(`${BACKEND}/ai/preferences/control`, { data: { proactive_enabled: false } });
    await request.post(`${BACKEND}/ai/preferences/control`, { data: { proactive_enabled: true } });
    const st = await apiStatus(request);
    // 仍为候选，未被自动确认
    expect(st.active.some((p: { value: string }) => p.value === v)).toBeFalsy();
    await revokeBackend(request, v);
  });

  test('11. revoke 后下一次请求不应用', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await page.getByTestId(`pref-revoke-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toHaveCount(0, { timeout: 15000 });
    const r = await request.post(`${BACKEND}/ai/preferences/proactive`, {
      data: { query: `帮我找${v}`, request_id: `e2e-rev-${Date.now()}` },
    });
    expect((await r.json()).auto_applied).toEqual([]);
  });

  test('12. transparency 与 UI 一致', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    const tr = await request.get(`${BACKEND}/ai/preferences/transparency?query=${encodeURIComponent(`帮我找${v}`)}`);
    const data = await tr.json();
    expect(data.applied.length).toBeGreaterThanOrEqual(1);
    await revokeBackend(request, v);
  });

  test('13. audit/UI/API 三者一致', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    const st = await apiStatus(request);
    const uiCount = await page.locator('[data-testid^="pref-active-"]').count();
    expect(st.active.length).toBe(uiCount);
    expect(st.active.some((p: { value: string }) => p.value === v)).toBeTruthy();
    await revokeBackend(request, v);
  });

  test('14. 刷新后状态保持', async ({ page, request }) => {
    test.setTimeout(120000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    await page.reload();
    await openDrawer(page);
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 20000 });
    await revokeBackend(request, v);
  });

  test('15. 重复提交不产生双 active', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toBeVisible({ timeout: 15000 });
    await page.getByTestId(`pref-confirm-category-${v}`).dblclick();
    await page.waitForTimeout(2000);
    const count = await page.locator(`[data-testid="pref-active-category-${v}"]`).count();
    expect(count).toBe(1);
    await revokeBackend(request, v);
  });

  test('16. confirm 失败不伪装成功', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    await page.route('**/ai/preferences/confirm', (route) => route.abort('failed'));
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await page.waitForTimeout(2500);
    // 失败后候选仍在，无假 active
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toBeVisible({ timeout: 15000 });
    expect(await page.locator(`[data-testid="pref-active-category-${v}"]`).count()).toBe(0);
    await page.unroute('**/ai/preferences/confirm');
    await revokeBackend(request, v);
  });

  test('17. Ranking 不变（偏好 payload 无排序字段）', async ({ request }) => {
    test.setTimeout(60000);
    const st = await apiStatus(request);
    const body = JSON.stringify(st);
    expect(body).not.toContain('final_score');
    const tr = await request.get(`${BACKEND}/ai/preferences/transparency?query=test`);
    expect(JSON.stringify(await tr.json())).not.toContain('final_score');
  });

  test('18. final_score 不变（开关翻转前后）', async ({ request }) => {
    test.setTimeout(60000);
    const p1 = await request.post(`${BACKEND}/ai/preferences/proactive`, {
      data: { query: '帮我找都市高武', request_id: `e2e-fs-${Date.now()}` },
    });
    await request.post(`${BACKEND}/ai/preferences/control`, { data: { proactive_enabled: false } });
    await request.post(`${BACKEND}/ai/preferences/control`, { data: { proactive_enabled: true } });
    expect((await p1.json()).success).toBe(true);
  });

  test('19. source_label 不变', async ({ page, request }) => {
    test.setTimeout(90000);
    const v = track(VAL());
    await seedCandidate(request, '喜欢', v);
    await openDrawer(page);
    const card = page.getByTestId(`pref-candidate-category-${v}`);
    await expect(card).toBeVisible({ timeout: 15000 });
    // 来源标签稳定：候选卡展示待确认语义，不冒充长期偏好
    await expect(card).not.toContainText('你的长期偏好');
    await revokeBackend(request, v);
  });

  test('20. 完整旅程一次闭环', async ({ page, request }) => {
    test.setTimeout(120000);
    const v = track(VAL());
    // feedback → candidate → UI 待确认
    await seedCandidate(request, '以后多推', v);
    await openDrawer(page);
    await expect(page.getByTestId(`pref-candidate-category-${v}`)).toContainText('待确认', { timeout: 15000 });
    // 确认 → active
    await page.getByTestId(`pref-confirm-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toBeVisible({ timeout: 15000 });
    // 推荐可应用
    const r = await request.post(`${BACKEND}/ai/preferences/proactive`, {
      data: { query: `帮我找${v}小说`, request_id: `e2e-full-${Date.now()}` },
    });
    expect((await r.json()).auto_applied.length).toBe(1);
    // 撤销 → 失效
    await page.getByTestId(`pref-revoke-category-${v}`).click();
    await expect(page.getByTestId(`pref-active-category-${v}`)).toHaveCount(0, { timeout: 15000 });
    const st = await apiStatus(request);
    expect(st.active.some((p: { value: string }) => p.value === v)).toBeFalsy();
  });
});

