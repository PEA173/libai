/**
 * 从壳自己的侧栏点开一个真实孵化项目，返回地址里的 project id。
 *
 * 为什么走 UI 而不是打 `/api/incubate/sync/projects`：那个接口返回的条数比本地
 * store 认得多（实测 24 vs 8），拿到的 id 很可能是「孵化项目不存在」——
 * 而那个错误态页面也有按钮，会让「正文非空白」这类断言假绿。
 * 走 UI 取 id 顺带证明了这条地址真的打得开。
 *
 * 刻意不等 networkidle：本应用常驻轮询 /api/health/vram-status 与
 * /api/incubate/sync/version，空闲态基本不可能出现，等它就是给自己造偶发超时。
 */
import { expect, type Page } from '@playwright/test';

/** 等页面挂载用的超时（lazy 页在 dev server 上首次编译实测会越过 20s） */
export const MOUNT_TIMEOUT = 30000;

/**
 * 等"刚创建出来的项目"挂上工作区的超时。
 * 比 MOUNT_TIMEOUT 更宽是因为这里多了一段真实链路：createProject → IndexedDB 落库
 * → PUT → store 重新 loadProjects，页头才会认领壳的第二行；认领之前第二行显示的是
 * 普通面包屑（「孵化项目 › 孵化工作区 › 孵化项目」），30s 在冷编译的隔离栈里实测会抢跑
 * （同一份代码两次跑一次过一次不过）。
 * 这只放宽"等挂载"，不放宽语义：等到的仍然是"页头确实认领了"这件事。
 */
export const CREATED_PROJECT_MOUNT_TIMEOUT = 60000;

export async function openProjectFromSideBar(page: Page): Promise<string | null> {
  await page.goto('/');
  // T-408：活动栏已并入侧栏，面板行是这个 landmark（原 name: '活动栏' 随组件删除，
  // 留着它只会让所有走这个 helper 的用例在 beforeEach 里等满 MOUNT_TIMEOUT 再红）。
  const panelRows = page.getByRole('navigation', { name: '活动项' });
  await expect(panelRows).toBeVisible({ timeout: MOUNT_TIMEOUT });
  await panelRows.getByRole('button', { name: '孵化项目', exact: true }).click();
  // 必须先确认侧栏真的换成了项目视图：不换就直接取行，
  // 抢到的会是上一视图（作品列表）的行，点进去是章节编辑器而不是项目地址。
  // 2026-10-01 侧栏头部加了「作品 ↔ 孵化项目」分段切换，头部文字变成两项都在，
  // 所以查的是"哪一项被选中"，不再查头部整段文本（查文本会永远等不到）。
  // 头部「作品 ↔ 孵化」分段的标签是短名（SWAP_OPTIONS：作品 / 孵化），不是活动项标题「孵化项目」
  await expect(page.getByRole('radio', { name: '孵化' })).toBeChecked({ timeout: MOUNT_TIMEOUT });
  // 取行内的标题节点、点它所在的整行。两个约束：
  // ① 不能用 `.ds-side-row`（18626e8 把容器类改名成 `ds-side-row-wrap` 后
  //    这个 waitFor 永远等不到 → 返回 null → 7 条用例静默 skip）；
  // ② 必须限定 `:visible`——d8ab936 之后「作品/孵化」两个视图**同时挂载**
  //    （display:none 切换保住章节树的 portal 宿主），DOM 里第一个标题
  //    属于被藏起来的那个视图，不限定可见性就会等到一个点不到的节点。
  const row = page.locator('aside .ds-side-row-title:visible').first();
  // 项目列表要等 store 把同步拉回来才出现（全新上下文实测 8-12s），
  // 抢早会拿到 0 个而静默 skip 掉整组用例
  try {
    await row.waitFor({ timeout: MOUNT_TIMEOUT });
  } catch {
    const seen = await page.evaluate(() => {
      const aside = document.querySelector('aside');
      return {
        text: (aside?.textContent ?? '').replace(/\s+/g, ' ').slice(0, 100),
        rows: aside?.querySelectorAll('[role="button"]').length ?? 0,
        titles: aside?.querySelectorAll('.ds-side-row-title').length ?? 0,
      };
    });
    // 只有"侧栏真的一个项目都没有"才允许 skip。有行却取不到可见的标题节点
    // （类名被改 / 那一列被 display:none 藏着）必须红：
    // 18626e8 把容器类改名后这里静默 skip 了 7 条用例，门禁仍是一片绿。
    if (seen.rows > 0 || seen.titles > 0) {
      throw new Error(
        `侧栏有 ${seen.rows} 个 role=button 行、${seen.titles} 个 .ds-side-row-title，` +
          `但没有一个可见可点（头部：${seen.text}）——行标记或视图切换变了，` +
          `更新本函数的选择器，不许让它静默 skip`,
      );
    }
    return null;
  }
  await row.click();
  await page.waitForURL(/\/incubate\/[^/]+\/workspace/, { timeout: MOUNT_TIMEOUT });
  return /\/incubate\/([^/]+)\/workspace/.exec(page.url())?.[1] ?? null;
}
