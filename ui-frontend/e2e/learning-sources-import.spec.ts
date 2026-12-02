/**
 * 学习来源导入端到端（2026-10-03 用户：「没有学习来源导入啊，你没仔细看啊」）。
 *
 * 这条链在跑通之前是四层叠在一起断的，界面上一律表现为「没有这个功能」：
 * ① 路由没挂进 app → 打过去 404；
 * ② 全项目唯一一处 tsc 报错（TS1484）→ `npm run build` 直接失败，这页从没被构建出来过；
 * ③ 列表接口把 row_factory 覆盖掉 → 空表看着正常，**导入第一条才 500**；
 * ④ 前端按 AxiosResponse 读 `r.data.data` → 六个方法全体拿到 undefined，
 *    于是永远「加载失败」，而后端日志里全是 200。
 *
 * 所以这条 spec 量的是「粘贴 → 入库 → 计数 +1 → 读全文（清洗后的真实正文）→ 删掉 → 计数复原」
 * 整圈在真浏览器里走不走得通，外加一条必须失败的上传负控制。
 * 计数一律用"前后差值"而不是"等于 1"：用例之间共用同一个隔离库，写死 1 会因为上一条
 * 残留而假红，也会因为跳过一条而假绿。
 *
 * 必须带 E2E_ISOLATED=1 跑（隔离栈自建后端 + 独立数据目录），否则会把测试数据写进开发库。
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import { blockIncubationWrites } from './blockIncubationWrites';
import { MOUNT_TIMEOUT } from './openProject';

const TITLE = `E2E自检·矛盾论${process.env.PLAYWRIGHT_TEST_TITLE_SUFFIX ?? ''}`;
const BODY = '矛盾论第一段\r\n第二段带 \r 回车\n　第三段：主要矛盾与次要矛盾。';

/** 与后端 _clean_text 同规则：去 BOM、CRLF→LF、CR→LF、删控制字符、首尾 trim */
const cleanedByBackend = (raw: string) =>
  raw.replace(/^﻿/, '').replace(/\r\n/g, '\n').replace(/\r/g, '\n')
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '').trim();

async function openSourcesPanel(page: Page): Promise<{ panel: Locator; listCard: Locator }> {
  // 学习引擎现在是独立页面（/learning）：2026-10-04 起不再从书架动作区开抽屉，
  // 所以容器从 role=dialog 换成壳的 <main>，标题「学习引擎」由页面自己的 h2 提供
  await page.goto('/learning');
  const panel = page.locator('main').filter({ hasText: '学习引擎' });
  const tab = panel.getByRole('tab', { name: '方法来源' });
  await expect(tab).toBeVisible({ timeout: MOUNT_TIMEOUT });
  await tab.click();
  // 顶层分域不能把原来那层流水线产物挤掉
  await expect(panel.getByRole('tab', { name: '作品分析' })).toBeVisible();

  // 用 .ant-card + hasText 定位整张列表卡；XPath 的 contains(@class,"ant-card")
  // 会把 ant-card-head / ant-card-body 一起匹配上，strict mode 当场冲突
  const listCard = panel.locator('.ant-card').filter({ hasText: '来源列表' }).first();
  await expect(listCard).toBeVisible();
  return { panel, listCard };
}

/** 读列表卡片标题上的计数（「来源列表（N）」）；N 就是当前真正在库里的条数 */
async function countIn(listCard: Locator): Promise<number> {
  const head = await listCard.locator('.ant-card-head-title').innerText();
  const m = head.match(/（(\d+)）/);
  expect(m, `列表头部没读出计数，实际文本：${head}`).not.toBeNull();
  return Number(m![1]);
}

test.beforeEach(async ({ page }) => {
  await blockIncubationWrites(page);
});

test('学习来源：粘贴导入 → 计数 +1 → 读全文 → 删除 → 计数复原', async ({ page }) => {
  test.setTimeout(180_000);
  const { listCard } = await openSourcesPanel(page);
  const before = await countIn(listCard);

  await page.getByRole('button', { name: '导入文本' }).click();
  const modal = page.getByRole('dialog').filter({ hasText: '导入学习来源（粘贴文本）' });
  await modal.locator('input[placeholder^="标题"]').fill(TITLE);
  await modal.locator('textarea').fill(BODY);
  // 未落库前先报"你粘了多少字"，落库后报"真正进去多少字"，两个数当场不一样
  const rawLen = await modal.getByText(/\d+\s*字/).innerText();
  await modal.getByRole('button', { name: /导\s*入/ }).click();

  const stored = cleanedByBackend(BODY);
  await expect(page.getByText(new RegExp(`已导入「${TITLE}」`))).toBeVisible({ timeout: 15_000 });
  await expect(listCard.getByText(`（${before + 1}）`)).toBeVisible({ timeout: 15_000 });

  const row = listCard.locator('.ant-list-item', { hasText: TITLE });
  await expect(row).toBeVisible();
  await expect(row.getByText('经典著作')).toBeVisible();
  // 行上报的字数 = 后端清洗后的真实字数，不是粘贴框里的原始长度
  await expect(row.getByText(`${stored.length.toLocaleString()} 字`)).toBeVisible();
  // textarea 的 value 在浏览器里就把 CRLF 归一成 LF 了（实测粘 33 个字符的原文，
  // 框里报的是 32 字），所以"粘贴框计数 vs 入库计数"在走 UI 这条路时相等是正常态；
  // 真正把 \r 吃掉的是后端 _clean_text，那条由 backend/tests/test_learning_sources.py 直接测。
  expect(Number(rawLen.replace(/\D/g, ''))).toBe(stored.length);
  // 预览来自 SQL 截断，列表不搬全文
  await expect(row.getByText('第三段：主要矛盾与次要矛盾')).toBeVisible();

  await row.getByRole('button', { name: /阅读全文/ }).click();
  // 学习引擎已是独立页面（不再有第二层抽屉），这里的 .last() 只是对 portal 追加顺序兜底
  const reader = page.getByRole('dialog').filter({ hasText: TITLE }).last();
  await expect(reader.getByText('主要矛盾与次要矛盾')).toBeVisible({ timeout: 15_000 });
  // antd 6 的 Typography.Paragraph 在这棵树里渲染成 generic（不是 <p>），
  // 取抽屉 body 的整段文本更稳；换行在内核层已被浏览器折叠，比对时两边都去空白
  const shown = await reader.locator('.ant-drawer-body').innerText();
  expect(shown.replace(/\s+/g, '')).toBe(stored.replace(/\s+/g, ''));

  await reader.getByRole('button', { name: /Close|关闭/ }).click();

  await row.getByRole('button', { name: /删除/ }).click();
  const confirm = page.getByRole('dialog').filter({ hasText: `删除学习来源「${TITLE}」？` });
  await confirm.getByRole('button', { name: /删\s*除/ }).click();
  await expect(listCard.getByText(`（${before}）`)).toBeVisible({ timeout: 15_000 });
  await expect(listCard.locator('.ant-list-item', { hasText: TITLE })).toHaveCount(0);
});

test('负控制：上传 .docx 必须被拒，原因写到脸上，且不许混进库里', async ({ page }) => {
  test.setTimeout(150_000);
  const { panel, listCard } = await openSourcesPanel(page);
  const before = await countIn(listCard);

  const fileInput = panel.locator('input[type="file"]');
  await expect(fileInput).toHaveCount(1);
  await fileInput.setInputFiles({
    name: '伪造的学习来源.docx',
    mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    buffer: Buffer.from('这不是纯文本'),
  });

  // 拒绝必须给出后端原话（HTTPException 被全局处理器改写成 {success:false,msg}，
  // 前端只读 detail 的话这里就只剩一句没有信息的兜底）
  await expect(page.getByText(/仅支持/)).toBeVisible({ timeout: 15_000 });
  await expect(listCard.getByText(`（${before}）`)).toBeVisible();
  await expect(listCard.locator('.ant-list-item', { hasText: '伪造的学习来源' })).toHaveCount(0);
});
