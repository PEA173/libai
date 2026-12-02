/**
 * 删除确认对标浏览器/编辑器的"不可逆动作"语义（2026-10-04 用户指着那张只有一句
 * 「确定删除「新建孵化项目」吗？」的截图说：优化一下）。
 *
 * 那句话在这个库里没有指称——列表里能同时躺着六个「新建孵化项目」。
 * 所以本 spec 在真浏览器里量三件 jsdom 量不到的事：
 *  1) 弹框能不能把人带到"是哪一条"（同名点名 + 阶段第几步 + 编号尾号 + 真实代价计数）；
 *  2) **回车不许删**：焦点默认落在「取消」上，按回车只是关框，一条都不能少
 *     （jsdom 里 rc-dialog 会自己搬焦点，这条只能在浏览器里成立）；
 *  3) 确认之后才真删，且删的是被点的那一条。
 *
 * 数据用隔离栈的 PUT 契约直接种两条同名项目：走 UI 连点新建要等两次工作区挂载，
 * 而"同名"这件事本身就是新建出来的默认状态，不需要靠点击复现。
 */
import { test, expect } from '@playwright/test';

const SAME_NAME = '新建孵化项目';

function projectPayload(id: string, stage: string) {
  return JSON.stringify({
    project_id: id,
    project_name: SAME_NAME,
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    current_stage: stage,
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: { outline: { draft: '第三章：青玉坠被当掉' } },
    ai_content: { source_cards: [{ type: 'inspiration' }, { type: 'book_analysis' }] },
    blueprint: { channel: 'male', category: '都市高武', title: '' },
    created_at: '2026-10-01T02:00:00.000Z',
    updated_at: '2026-10-02T03:00:00.000Z',
  });
}

test('侧栏删除确认：点名同名、交代代价、回车不删、确认才删', async ({ page, request }) => {
  test.setTimeout(150_000);
  for (const [id, stage] of [['ip_del_a1', 'outline'], ['ip_del_b2', 'world']] as const) {
    const res = await request.put(`/api/incubate/sync/projects/${id}`, {
      data: { data: projectPayload(id, stage) },
    });
    expect(res.ok(), `种项目 ${id} 失败：${res.status()}`).toBeTruthy();
  }

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await page.getByRole('button', { name: '孵化项目', exact: true }).click();

  const rows = page.locator('.ds-side-row-wrap');
  await expect(rows.filter({ hasText: SAME_NAME })).toHaveCount(2, { timeout: 30_000 });
  // 目检时这一屏出现过"侧栏 3 行 + 主区还没有孵化项目"。上一轮三次探针没复现，我就把结论撤了；
  // 这次它自己红了 —— 说明是**间歇性**的，那更要先把现场记下来再判，不能靠猜修。
  await expect
    .poll(async () => {
      const main = (await page.locator('main').innerText()).replace(/\s+/g, ' ');
      if (main.includes('还没有孵化项目')) {
        console.info(
          `[delete-confirm] 现场 url=${page.url()} 侧栏总行数=${await rows.count()} `
          + `可见行=${JSON.stringify(await page.locator('.ds-side-row-wrap:visible').allInnerTexts())} `
          + `main="${main.slice(0, 44)}"`,
        );
        return false;
      }
      return true;
    }, { timeout: 30_000, message: '侧栏说有项目，主区停在「还没有孵化项目」' })
    .toBe(true);

  // 1) 弹框内容：先回答"是哪一条"，再回答"会丢什么"
  const delBtn = page.getByRole('button', { name: new RegExp(`^删除 ${SAME_NAME}`) }).first();
  await expect(delBtn).toBeVisible();
  await delBtn.click();
  // 用 .ant-modal-confirm 而不是 getByRole('dialog')：壳里还挂着别的（隐藏的）dialog 节点，
  // role 定位会撞上 strict mode 的多匹配，而这个类就是"确认框"本身
  const dialog = page.locator('.ant-modal-confirm');
  await expect(dialog).toBeVisible();
  const text = (await dialog.innerText()).replace(/\s+/g, ' ');
  console.info(`[delete-confirm] 弹框正文 = ${text}`);
  expect(text).toContain(`有 2 个项目的名字都叫「${SAME_NAME}」`);
  expect(text).toContain('当前阶段：主线大纲（第 7/8 步）');
  expect(text).toContain('编号 …del_a1');
  expect(text).toContain('最后保存 2026-10-02');
  // 代价只报真实计数：1 个已填阶段 + 2 张来源卡（灵感 1 · 拆书 1）
  expect(text).toContain('将清掉：1 个已填阶段、2 张来源卡（灵感 1 · 拆书 1）');
  expect(text).toContain('本地库与后端记录一并删除，不可恢复');
  await page.screenshot({ path: 'test-results/delete-confirm-dialog.png' });

  // 2) 回车不许完成一次不可逆删除
  await page.keyboard.press('Enter');
  await expect(dialog).toBeHidden();
  await expect(rows.filter({ hasText: SAME_NAME })).toHaveCount(2, '按回车就把项目删了：默认焦点不在「取消」上');

  // 3) 真删要按下「确认删除」，而且删的是被点的那一条
  await delBtn.click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(dialog).toBeHidden();
  await expect(rows.filter({ hasText: SAME_NAME })).toHaveCount(1);
  await expect(rows.filter({ hasText: '世界观' })).toHaveCount(1, '留下的不是另一条，删错了对象');
});

/**
 * 2026-10-04 第二轮：用户看了第一版改完的截图说「还是需要优化」。那一条正是"空容器"项目——
 * 对话框写着《新建孵化项目》（书名号是给书名的，它还没走到起书名那一步），
 * 又写「将清掉：0 个已填阶段」（还挂着 AI 对话/版本记录时就是漏报）。
 */
test('空容器的确认框：不套书名号、直说没有内容、点名"你现在开着的就是这条"', async ({ page, request }) => {
  test.setTimeout(150_000);
  const id = 'ip_empty_probe';
  const res = await request.put(`/api/incubate/sync/projects/${id}`, {
    data: {
      data: JSON.stringify({
        project_id: id,
        project_name: '空容器探针项目',
        status: 'not_started',
        incubation_step: 1,
        current_step: 'source_selection',
        current_stage: 'source',
        source_selection_status: 'pending',
        selected_sources: [],
        source_processing_status: {},
        stage_progress: {},
        stage_contents: {},
        ai_content: {},
        ai_versions: {},
        user_versions: {},
        blueprint: { channel: '', category: '', title: '' },
        created_at: '2026-08-17T02:00:00.000Z',
        updated_at: '2026-08-17T03:00:00.000Z',
      }),
    },
  });
  expect(res.ok(), `种空项目失败：${res.status()}`).toBeTruthy();

  await page.setViewportSize({ width: 1440, height: 900 });
  // 直接开在这条的工作区上，才能验到"你现在开着的就是这条"那句。
  // 注意：已经在孵化视图里再点活动栏「孵化项目」= 折叠侧栏（VS Code 语义，实测过），
  // 所以只在侧栏收起时才点它。
  await page.goto(`/incubate/${id}/workspace`);
  if ((await page.locator('aside[aria-label="侧边栏"]').count()) === 0) {
    await page.getByRole('button', { name: '孵化项目', exact: true }).click();
  }
  const del = page.getByRole('button', { name: /^删除 空容器探针项目/ });
  await expect(del).toBeVisible({ timeout: 30_000 });
  await del.click();

  const dialog = page.locator('.ant-modal-confirm');
  await expect(dialog).toBeVisible();
  const text = (await dialog.innerText()).replace(/\s+/g, ' ');
  console.info(`[delete-confirm] 空容器弹框 = ${text}`);
  expect(text).toContain('删除孵化项目「空容器探针项目」？');
  expect(text).not.toContain('《');
  expect(text).toContain('除了项目容器本身没有内容');
  expect(text).toContain('这条正是你现在打开着的');
  // 只断"有日期"，不断"N 天前"：工作区一挂载就自动保存（页头那个「● 刚刚」），
  // 打开着的那条的 updated_at 必然被刷成今天。闲置天数的换算由单测钉
  // （projectDelete.test.ts 用固定的 2026-08-17 断（\d+ 天前））。
  expect(text).toMatch(/最后保存 \d{4}-\d{2}-\d{2}/);
  await page.screenshot({ path: 'test-results/delete-confirm-empty.png' });

  // 按下「取消」一条都不能少
  await dialog.getByRole('button', { name: '取 消' }).click();
  await expect(del).toBeVisible();
});
