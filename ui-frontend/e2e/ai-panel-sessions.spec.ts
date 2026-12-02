/**
 * 孵化 AI 面板的多会话层（方案 b：各面板自己加 sessions 数组，随项目 payload 同步）
 *
 * 为什么值得单独一条：会话层横跨「面板 UI → store → 项目 JSON → 同步 → 刷新回读」，
 * 任何一环漏了都会表现成"我刚才那条对话没了"，而这类丢失不会报错。
 * 所以这里既量 UI（新建/切换/删除/刷新后还在），也直接读后端那份项目 JSON
 * 验证落库形态（chat_sessions 是真值、chat_history 是当前会话的镜像）——
 * 只测 UI 会放过"点了没存"，只测接口会放过"存了显示不出来"。
 *
 * 必须跑在隔离栈（E2E_ISOLATED=1）：这条要真的写项目，不能落到开发库。
 */
import { test, expect, type Page } from '@playwright/test';
import { MOUNT_TIMEOUT, openProjectFromSideBar } from './openProject';

/**
 * 面板根节点（aria-label="AI 助手"）。
 * 必须限定在它内部：全局 AI 助手面板里同样有「新建对话」按钮
 * （GlobalAIAssistant.tsx:3522）和「展开/收起对话列表」开关，
 * 整页取就会拿错对象——本轮第一次跑就是这么假通过的。
 */
const panel = (page: Page) => page.getByLabel('AI 助手', { exact: true });

/**
 * 展开孵化 AI 面板。
 *
 * 为什么要重试点击：IncubationWorkspace 在 loading 翻转时会整体卸载重挂，
 * 而它有一条「组件卸载就把 embeddedOpen 复位」的安全阀
 * （IncubationWorkspace.tsx:75）——刚进页面就点开的面板会被这次重挂关掉。
 * 实测隔离栈里进页面后 1-2s 内仍会有同步写入，所以点开这件事要允许再来一次。
 * 最后一次断言不放宽：真打不开就该红。
 */
async function openPanel(page: Page) {
  const target = panel(page).getByRole('button', { name: '新建对话' });
  const avatar = page.locator('.ds-ai-avatar');
  await expect(avatar).toBeVisible({ timeout: MOUNT_TIMEOUT });
  for (let attempt = 0; attempt < 3; attempt++) {
    if (await target.isVisible().catch(() => false)) return;
    await avatar.click();
    const ok = await target
      .waitFor({ state: 'visible', timeout: 5000 })
      .then(() => true)
      .catch(() => false);
    if (ok) return;
  }
  await expect(target, '点了悬浮 AI 按钮三次仍没有孵化 AI 面板').toBeVisible({ timeout: MOUNT_TIMEOUT });
}

/** 打开对话列表浮层，返回其中的会话行（按删除按钮定位一行一条） */
async function openSessionList(page: Page) {
  await panel(page).getByRole('button', { name: /对话列表/ }).click();
  const pop = page.locator('.ant-popover:not(.ant-popover-hidden)');
  await expect(pop).toBeVisible();
  return pop.locator('button[aria-label^="删除对话 "]');
}

test.describe('孵化 AI 会话层', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('新建两条 → 列表两条 → 删一条 → 刷新后还剩一条', async ({ page, request }) => {
    const projectId = await openProjectFromSideBar(page);
    test.skip(!projectId, '侧栏里没有可打开的孵化项目');
    await openPanel(page);

    const newBtn = panel(page).getByRole('button', { name: '新建对话' });
    await newBtn.click();
    await newBtn.click();

    // UI 侧：两行，且都是 0 条（新建不带走上一条的消息）
    const rows = await openSessionList(page);
    await expect(rows).toHaveCount(2);
    await expect(page.locator('.ant-popover:not(.ant-popover-hidden)').getByText('0 条').first()).toBeVisible();
    await page.keyboard.press('Escape');

    // 落库侧：读后端那份项目 JSON，确认 chat_sessions 是真值、镜像跟着当前会话。
    // /sync/projects 返回的 projects 是**JSON 字符串数组**（调用方自行 parse），
    // 不是对象数组——按 {data} 取会一条都读不到（第一版就是这么假的"没同步"）。
    let seen = '一次都没读到该项目';
    const saved = await (async () => {
      for (let i = 0; i < 30; i++) {
        const res = await request.get('/api/incubate/sync/projects');
        const body = (await res.json()) as { projects?: unknown[] };
        const list = Array.isArray(body.projects) ? body.projects : [];
        const hit = list
          .map((raw) => (typeof raw === 'string' ? raw : ((raw as { data?: string })?.data ?? '')))
          .find((s) => s.includes(`"project_id":"${projectId}"`));
        if (hit) {
          const proj = JSON.parse(hit) as {
            current_stage: string;
            ai_content: Record<string, { chat_sessions?: unknown[]; chat_active?: string | null; chat_history?: unknown[] }>;
          };
          const stageAI = proj.ai_content?.[proj.current_stage] ?? {};
          seen = `stage=${proj.current_stage} ai_content 键=${Object.keys(proj.ai_content ?? {}).join(',')} 该阶段键=${Object.keys(stageAI).join(',')} chat_sessions=${Array.isArray(stageAI.chat_sessions) ? stageAI.chat_sessions.length : typeof stageAI.chat_sessions}`;
          if (Array.isArray(stageAI.chat_sessions) && stageAI.chat_sessions.length === 2) return stageAI;
        } else {
          seen = `接口没返回该项目（返回 ${list.length} 条，首条类型 ${typeof list[0]}）`;
        }
        await page.waitForTimeout(1000);
      }
      return null;
    })();
    expect(saved, `两条会话没有落到项目 payload。最后读到：${seen}`).not.toBeNull();
    expect(Array.isArray(saved!.chat_history) && saved!.chat_history).toHaveLength(0);
    expect(typeof saved!.chat_active).toBe('string');

    // 删一条 → 列表剩一条
    const remaining = await openSessionList(page);
    await expect(remaining).toHaveCount(2);
    await remaining.first().click();
    await expect(remaining).toHaveCount(1);
    await page.keyboard.press('Escape');

    // 刷新：会话层跟着项目走，不是组件内存态
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.locator('.ds-editor-breadcrumb')).toBeVisible({ timeout: MOUNT_TIMEOUT });
    await openPanel(page);
    await expect(await openSessionList(page)).toHaveCount(1);
  });
});
