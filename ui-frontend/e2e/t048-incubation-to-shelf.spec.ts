/**
 * T-048 缺口 1／6：孵化项目 →「一键转正式书架」→ 作品进书架 + linked_novel_id 回写。
 *
 * 为什么这条是硬门槛：删除 8,398 行旧代码前必须证明「孵化成果落地成书」没漏。
 * 断言链（每一步都是上一步的**结果**，不是"按钮存在"）：
 *   ① 点「一键转正式书架」→ POST /api/novel/from-incubation 真的发生且返回作品 id；
 *   ② 页面被带到 /chapters/{该 id}（不是停在原地、不是跳到 404）；
 *   ③ 回到书架，书名可见（作品真的进了书架）；
 *   ④ 后端同步表里该孵化项目 linked_novel_id = 刚才那个 id、status = completed_linked（回写落库）；
 *   ⑤ /api/novel/list 里标题与 id 都对得上（同一本书，不是同名两本）。
 *
 * 数据策略：本文件**要写库**（转书架这个动作本身就是写），所以不复用
 * blockIncubationWrites；改为自己造一个唯一命名的种子项目，跑完在 finally 里
 * 删作品 + 删项目，并把删除结果打在日志里（不许静默留垃圾）。
 */
import { test, expect, type APIRequestContext } from '@playwright/test';
import { apiUrl } from './t048-fixtures';

const MOUNT = 30_000;

type Seeded = { projectId: string; title: string };

async function seedProject(request: APIRequestContext): Promise<Seeded> {
  const stamp = Date.now();
  const projectId = 'ip_e2e_t048_' + stamp;
  const title = 'T048孵化' + stamp;
  const now = new Date().toISOString();
  const project = {
    project_id: projectId,
    project_name: title,
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration_ideation'],
    source_processing_status: {},
    stage_progress: { source: 'completed', complete: 'in_progress', title: 'in_progress' },
    current_stage: 'title',
    stage_contents: {},
    blueprint: {
      title,
      author: 'E2E',
      intro: 'T-048 用例：验证孵化项目转正式书架后 linked_novel_id 回写。',
      one_liner: '一句话概念',
      genre: '男频-东方仙侠',
      channel: 'male',
      category: '东方仙侠',
      core_genres: ['仙侠'],
      key_tags: ['测试'],
      thesis_source: '',
      target_reader: '',
      selling_point: '',
      story_core: '',
      world_direction: '',
      character_direction: '',
      plot_direction: '',
    },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    last_saved_at: now,
    linked_novel_id: null,
    archived: false,
    created_at: now,
    updated_at: now,
  };

  const res = await request.put(apiUrl('/api/incubate/sync/projects/' + projectId), {
    data: { data: JSON.stringify(project) },
  });
  expect(
    res.ok(),
    '种子孵化项目没写进去：PUT /api/incubate/sync/projects/' + projectId + ' → HTTP ' + res.status(),
  ).toBeTruthy();
  return { projectId, title };
}

test('T-048-1 孵化项目「一键转正式书架」→ 作品进书架 + linked_novel_id 回写', async ({ page, request }) => {
  test.setTimeout(180_000);
  const seeded = await seedProject(request);
  const createdNovels: string[] = [];

  try {
    await page.goto('/incubate/' + seeded.projectId + '/workspace');

    // 蓝图卡在「孵化 AI 助手」右侧栏里（AICopilotPanel）：面板没开就先开
    const block = page.getByTestId('incubation-blueprint-block');
    if ((await block.count()) === 0) {
      await page.getByRole('button', { name: '孵化 AI 助手（点击展开/收起）' }).click();
    }
    await expect(block, '孵化工作区里没有「孵化蓝图」卡（AI 助手面板没打开？）').toBeVisible({ timeout: MOUNT });
    if ((await block.getAttribute('data-collapsed')) === 'true') {
      await page.getByTestId('incubation-blueprint-block-summary').click();
    }
    const convertButton = page.getByRole('button', { name: '一键转正式书架' });
    await expect(convertButton, '孵化工作区里找不到「一键转正式书架」入口').toBeVisible({ timeout: MOUNT });

    // ① 因果：点按钮 → 真发 POST /api/novel/from-incubation
    const fromIncubation = page.waitForResponse(
      (r) => r.url().includes('/api/novel/from-incubation') && r.request().method() === 'POST',
      { timeout: MOUNT },
    );
    await convertButton.click();

    const dialog = page.getByRole('dialog');
    await expect(dialog, '点「一键转正式书架」后没有出现建书确认框').toBeVisible({ timeout: MOUNT });
    // 确认框必须把后果讲清楚（不是裸确认）
    await expect(dialog).toContainText('书架');
    await dialog.getByRole('button', { name: '确认立即建书并导入设定' }).click();

    const resp = await fromIncubation;
    expect(resp.status(), 'POST /api/novel/from-incubation 失败 → 作品根本没建出来').toBe(200);
    const body: any = await resp.json();
    const novelId = String(body?.data?.id ?? '');
    if (novelId) createdNovels.push(novelId);
    expect(novelId, '建书响应里没有作品 id：' + JSON.stringify(body).slice(0, 300)).not.toBe('');

    // ② 因果：转完直接进作品编辑器
    await expect(page, '转完没有进入 /chapters/{id}').toHaveURL(new RegExp('/chapters/' + novelId), {
      timeout: MOUNT,
    });

    // ③ 因果：作品真的在书架里（书名可见）
    await page.goto('/');
    await expect(page.getByText(seeded.title).first(), '书架里看不到刚转出来的作品「' + seeded.title + '」').toBeVisible({
      timeout: MOUNT,
    });

    // ④ 因果（后端断言）：linked_novel_id 已回写到孵化项目行
    const syncRes = await request.get(apiUrl('/api/incubate/sync/projects'));
    expect(syncRes.ok(), 'GET /api/incubate/sync/projects 返回 HTTP ' + syncRes.status()).toBeTruthy();
    const syncBody: any = await syncRes.json();
    const rows: string[] = Array.isArray(syncBody?.projects) ? syncBody.projects : [];
    const row = rows
      .map((s) => {
        try {
          return JSON.parse(s);
        } catch {
          return null;
        }
      })
      .find((p: any) => p && String(p.project_id) === seeded.projectId);
    expect(row, '同步表里找不到种子项目 ' + seeded.projectId).toBeTruthy();
    expect(
      String(row.linked_novel_id ?? ''),
      'linked_novel_id 没有回写：期望 ' + novelId + '，实际 ' + JSON.stringify(row.linked_novel_id),
    ).toBe(novelId);
    expect(row.status, '项目状态没落成 completed_linked，实际 ' + String(row.status)).toBe('completed_linked');

    // ⑤ 因果：书架接口里的同一本（id 与标题都对得上）
    const listRes = await request.get(apiUrl('/api/novel/list'));
    const listBody: any = await listRes.json();
    const novels: any[] = Array.isArray(listBody?.data?.novels) ? listBody.data.novels : [];
    const found = novels.find((n) => String(n.id) === novelId);
    expect(found, '/api/novel/list 里找不到刚建的作品 ' + novelId).toBeTruthy();
    expect(found.title, '书架接口里的书名与孵化项目名不一致：期望 ' + seeded.title + '，实际 ' + String(found.title)).toBe(
      seeded.title,
    );
  } finally {
    for (const id of createdNovels) {
      const del = await request.delete(apiUrl('/api/novel/' + id)).catch(() => null);
      console.log('[T-048-1 cleanup] 删除测试作品 ' + id + ' → ' + (del ? 'HTTP ' + del.status() : '请求异常'));
    }
    const delProject = await request
      .delete(apiUrl('/api/incubate/sync/projects/' + seeded.projectId))
      .catch(() => null);
    console.log(
      '[T-048-1 cleanup] 删除测试孵化项目 ' +
        seeded.projectId +
        ' → ' +
        (delProject ? 'HTTP ' + delProject.status() : '请求异常'),
    );
  }
});
