/**
 * /incubate 承载页与侧栏必须说同一句话（2026-10-04 目检时发现：侧栏列着 3 个项目，
 * 主区却写「还没有孵化项目」——同一屏两份真相）。
 *
 * 这条 spec 钉的是应有语义：库里只要还有活项目，点活动栏「孵化项目」就必须落到
 * 那个项目的工作区，而不是停在空态引导页上。
 */
import { test, expect } from '@playwright/test';

function payload(id: string, name: string) {
  return JSON.stringify({
    project_id: id,
    project_name: name,
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    current_stage: 'source',
    source_selection_status: 'pending',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: {},
    blueprint: { channel: 'male', category: '都市高武', title: '' },
    created_at: '2026-10-01T02:00:00.000Z',
    updated_at: '2026-10-03T03:00:00.000Z',
  });
}

test('有活项目时点活动栏「孵化项目」不许停在空态', async ({ page, request }) => {
  test.setTimeout(150_000);
  const res = await request.put('/api/incubate/sync/projects/ip_entry_01', {
    data: { data: payload('ip_entry_01', '承载页一致性探针') },
  });
  expect(res.ok(), `种项目失败：${res.status()}`).toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await page.getByRole('button', { name: '孵化项目', exact: true }).click();

  // 侧栏先证明"库里有"，再看主区怎么说
  await expect(page.locator('.ds-side-row-wrap').filter({ hasText: '承载页一致性探针' })).toHaveCount(1, {
    timeout: 30_000,
  });
  await expect(page.locator('main')).not.toContainText('还没有孵化项目', { timeout: 15_000 });
  // 落到"哪一个"由 updated_at 决定（隔离栈自己种的 e2e 冒烟项目时间更新），
  // 这条测的是"不许停在空态"，不是测排序——所以只要求落到某个工作区
  await expect(page).toHaveURL(/\/incubate\/[^/]+\/workspace$/);

  console.info(`[incubate-entry] 最终地址 = ${page.url()}`);
});

/**
 * 目检时那一屏是"侧栏三行 + 主区还没有孵化项目"——唯一能同时成立的路径是
 * 承载页重定向出去之后又被弹回 /incubate（弹回来时 latest 为空就渲染空态）。
 * 这条把"弹回来"钉成不变量：落到工作区之后 5 秒内地址不许再变回承载页。
 */
test('落到工作区之后不许被弹回承载页', async ({ page, request }) => {
  test.setTimeout(150_000);
  const res = await request.put('/api/incubate/sync/projects/ip_entry_02', {
    data: { data: payload('ip_entry_02', '弹回探针') },
  });
  expect(res.ok()).toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await page.getByRole('button', { name: '孵化项目', exact: true }).click();
  await expect(page).toHaveURL(/\/incubate\/[^/]+\/workspace$/, { timeout: 40_000 });

  const trail: string[] = [];
  for (let i = 0; i < 10; i++) {
    trail.push(new URL(page.url()).pathname);
    await page.waitForTimeout(500);
  }
  console.info(`[incubate-entry] 5 秒地址轨迹 = ${JSON.stringify(trail)}`);
  expect(
    trail.every((p) => /\/incubate\/[^/]+\/workspace$/.test(p)),
    `地址被弹回承载页：${trail.join(' → ')}`,
  ).toBe(true);
  await expect(page.locator('main')).not.toContainText('还没有孵化项目');
});
