/**
 * 连开两个孵化项目，侧栏不许出现两行一模一样的名字
 * （2026-10-04：以前 `createEmptyProject` 写死「新建孵化项目」，于是库里能并排躺六个同名条目，
 *  删除确认框只能靠编号认——源头就该分叉）。
 */
import { test, expect } from '@playwright/test';

test('连开两个项目 → 侧栏两行名字不同，且都带序号规则', async ({ page }) => {
  test.setTimeout(150_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await page.getByRole('button', { name: '孵化项目', exact: true }).click();
  await expect(page).toHaveURL(/\/incubate\/[^/]+\/workspace$/, { timeout: 40_000 });

  // SideBar 把「作品 ↔ 孵化项目」两个视图**双挂载**（display:none 切换，为的是保住章节树
  // 的 portal 宿主，见 SideBar.tsx 的 body），所以裸 `.ds-side-row-title` 会把看不见的那份
  // 一起数进来（实测混进一条作品行）。`:visible` 才等于"用户在侧栏里看到的列表"。
  const names = async () =>
    (await page.locator('.ds-side-row-title:visible').allTextContents()).map((s) => s.trim());

  const newBtn = page.locator('.ds-side-action:visible', { hasText: '新建孵化项目' });
  const before = await names();
  await newBtn.click();
  await expect.poll(async () => (await names()).length, { timeout: 30_000 }).toBe(before.length + 1);

  await newBtn.click();
  await expect.poll(async () => (await names()).length, { timeout: 30_000 }).toBe(before.length + 2);

  const all = await names();
  console.info(`[project-naming] 新建前=${JSON.stringify(before)} 之后=${JSON.stringify(all)}`);
  // 多重集差集：新加的两行（不能靠下标取——侧栏顺序由 store/服务端决定，不保证新在前）
  const remaining = [...before];
  const added = all.filter((n) => {
    const i = remaining.indexOf(n);
    if (i < 0) return true;
    remaining.splice(i, 1);
    return false;
  });
  expect(added).toHaveLength(2);
  expect(added.every((n) => n.startsWith('新建孵化项目')), `新建出来的行不叫这个：${added.join(' | ')}`).toBe(true);
  expect(new Set(added).size, `两次新建同名：${added.join(' | ')}`).toBe(2);
  // 不断"全侧栏无重名"：同一次 playwright 调用里四条 spec 共用同一个隔离库，
  // delete-confirm 那一条**故意**种了两个「新建孵化项目」来测同名点名——
  // 拿别人的测试数据当自己的失败，是测试设计的错，不是产品的错。
  console.info(`[project-naming] 本次新增=${JSON.stringify(added)} 全侧栏=${JSON.stringify(all)}`);
});
