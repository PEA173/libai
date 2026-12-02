/**
 * 方法卡屏（原文 → 方法卡 → 技能）的界面对账。
 *
 * 2026-10-03 这条链已经真跑过模型（证据写在 .trae/rules/project_memory.md 第十二条：
 * 同一篇文本同一块，提示词 card-v1 的证据逐字回查通过率 25% → card-v2 100%）。
 * 所以这里**故意不打真模型**：distill 用 page.route 打成固定响应，
 * 量的是三件"钱花下去之后界面有没有说实话"的事：
 *  1. 烧钱之前先把「真调用几次 / 还剩多少字没处理」摆在确认框里；
 *  2. 坏块与空手块必须点名，不许只报"调用 2 块、新增 0 张"；
 *  3. 卡片收起时点确认**不发写请求**（没看证据就不许裁决），pending 卡上没有「登记为技能」。
 *
 * 跑法：需要本机 8000 后端 + 5200 dev server（非隔离栈，因为要读开发库里那几张真卡）。
 * 本 spec 不写库：确认/驳回/登记只在 stub 里发生，resolve 一次都不许真发出去。
 */
import { expect, test, type Page } from '@playwright/test';

const CARDS = [
  {
    id: 90001, source_id: 15, source_title: '对话处理技巧', title: '信息分流降问答',
    origin_theme: '对话不该只承担信息', novel_translation: '把问答式信息改成旁白或动作',
    apply_scope: '章节 / 场景', check_prompt: '这章有没有连续三段问答？',
    training_question: '不用对话，读者怎么知道这件事？', creation_action: '把第二段问答改成动作',
    evidence_quote: '信息分流：将部分信息转化为情节、心理描写、旁白、环境等形式',
    evidence_verified: 1, chunk_index: 0, chunk_chars: 3900, status: 'pending',
    fingerprint: 'f1', skill_name: '', reject_reason: '',
    created_at: '', updated_at: '', resolved_at: '',
  },
  {
    id: 90002, source_id: 15, source_title: '对话处理技巧', title: '名台词依附结构',
    origin_theme: '名台词靠背景', novel_translation: '先搭共情背景再写台词',
    apply_scope: '作品', check_prompt: '这句台词单独拿出来还打动人吗？',
    training_question: '读者真的共情了吗？', creation_action: '补一段铺垫',
    evidence_quote: '这是模型改写出来的一句，原文里没有',
    evidence_verified: 0, chunk_index: 1, chunk_chars: 3900, status: 'pending',
    fingerprint: 'f2', skill_name: '', reject_reason: '',
    created_at: '', updated_at: '', resolved_at: '',
  },
];

const ENVELOPE = (data: unknown) => ({ code: 0, message: 'success', data });

async function openMethodCards(page: Page) {
  // 学习引擎现在是独立页面（/learning）：2026-10-04 起不再从书架动作区开抽屉
  await page.goto('/learning');
  const panel = page.locator('main').filter({ hasText: '学习引擎' });
  await expect(panel.getByRole('tab', { name: '方法卡' })).toBeVisible({ timeout: 30_000 });
  await panel.getByRole('tab', { name: '方法卡' }).click();
  return panel;
}

test.beforeEach(async ({ page }: { page: Page }) => {
  // 三个读接口 + 一个写接口全部 stub 成固定形状：这条 spec 只验界面，不碰开发库
  await page.route('**/api/learning/methods/list**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify(ENVELOPE({ items: CARDS, total: CARDS.length })),
  }));
  await page.route('**/api/learning/methods/summary**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify(ENVELOPE({
      pending: 2, confirmed: 0, rejected: 0,
      evidence_unverified: 1, promoted_to_skill: 0,
      never_used: 0, total_uses: 3, author_rejections: 1, total: 2,
    })),
  }));
  await page.route('**/api/learning/methods/estimate**', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify(ENVELOPE({
      source_id: 15, source_title: '对话处理技巧', total_chars: 21945, chunks_total: 6,
      chunks_planned: 4, chunks_already_done: 1, chunks_to_call: 3, fed_chars: 15600,
      chunks_dropped: 2, dropped_chars: 6345, max_chunks: 4,
      cards_per_chunk_cap: 4, prompt_version: 'card-v2',
      author_rejections: 1, reburn_due_to_feedback: false,
    })),
  }));
});

test('方法卡屏：烧钱前报数、坏块点名、收起态不许裁决', async ({ page }: { page: Page }) => {
  test.setTimeout(150_000);
  const resolveCalls: string[] = [];
  page.on('request', (r) => {
    if (r.url().includes('/api/learning/methods/resolve')) resolveCalls.push(r.url());
  });

  const panel = await openMethodCards(page);

  // 1）预演的数字必须摆在屏上，被砍的那两块不能隐形
  await expect(panel.getByText(/全篇 6 块/)).toBeVisible({ timeout: 20_000 });
  await expect(panel.getByText(/本次真调用 3 次/)).toBeVisible();
  await expect(panel.getByText(/未处理 2 块/)).toBeVisible();
  await expect(panel.getByText(/已烧过 1 块/)).toBeVisible();
  // 盘点条报的是真正生效的量，含"证据查不到"
  await expect(panel.getByText('证据查不到 1')).toBeVisible();

  // 2）卡片收起态：没展开就点确认，一次写请求都不许发出去
  await expect(panel.getByText('信息分流降问答')).toBeVisible();
  await expect(panel.getByText('展开后才能裁决')).toHaveCount(2);
  await panel.getByRole('button', { name: /展开再确认/ }).first().click();
  await expect(panel.getByText(/信息分流：将部分信息转化为情节/)).toBeVisible();
  await page.waitForTimeout(500);
  expect(resolveCalls, '收起态点确认只该展开，不该写库').toHaveLength(0);
  // pending 卡上没有登记成技能的入口
  expect(await panel.getByRole('button', { name: /登记为技能/ }).count()).toBe(0);
  // 编造的那张挂着黄牌，而且收起就能看到
  await expect(panel.getByText('原文里找不到这句')).toBeVisible();

  // 3）distill 结果里坏块与空手块必须点名（stub 成真实跑出来的那种混合形状）
  await page.route('**/api/learning/methods/distill', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify(ENVELOPE({
      source_id: 15, source_title: '对话处理技巧', source_revision: 'r',
      stats: {
        chunks_planned: 4, chunks_used: 2, chunks_skipped_cost: 1, chunks_dropped: 2,
        chunks_failed: 1, chunks_empty: 1, cards_new: 2, cards_unverified: 1,
        cards_deduped: 0, fed_chars: 7800,
      },
      failed_chunks: [1],
      failed_reasons: ['第 1 块：503: AI 服务暂时不可用 (Provider nvidia timed out after 120s)'],
      empty_shapes: ['第 2 块：顶层键=[\'cards\']，cards 是空数组（模型判定这段没有可提炼的方法）'],
      card_ids: [1, 2], cards: [], dropped_chars: 6345, chunks_total: 6,
      next_can_run: true, persisted: true,
    })),
  }));

  await panel.getByRole('button', { name: /开始提炼/ }).click();
  const dlg = page.getByRole('dialog').filter({ hasText: '开始提炼《对话处理技巧》？' });
  await expect(dlg.getByText(/本次调用模型：/)).toBeVisible();
  await expect(dlg.getByText(/未处理 2 块 \/ 6,345 字/)).toBeVisible();
  await dlg.getByRole('button', { name: /开始提炼/ }).click();

  const report = page.getByRole('dialog').filter({ hasText: /1 块调用失败、1 块没出可用卡/ });
  await expect(report).toBeVisible({ timeout: 20_000 });
  await expect(report.getByText(/Provider nvidia timed out/)).toBeVisible();
  await expect(report.getByText(/cards 是空数组/)).toBeVisible();
  await report.getByRole('button', { name: /知道了/ }).click();
});

test('负控制：distill 整体 502 时不许长得像跑成功了', async ({ page }: { page: Page }) => {  test.setTimeout(120_000);
  await page.route('**/api/learning/methods/distill', (route) => route.fulfill({
    status: 502, contentType: 'application/json',
    body: JSON.stringify({ success: false, msg: '方法卡提炼失败: 503 AI 服务暂时不可用', data: [], status_code: 502 }),
  }));
  const panel = await openMethodCards(page);
  await panel.getByRole('button', { name: /开始提炼/ }).click();
  const dlg = page.getByRole('dialog').filter({ hasText: '开始提炼《对话处理技巧》？' });
  await dlg.getByRole('button', { name: /开始提炼/ }).click();
  // 红条要说清原因，卡片列表保持原样（不许把失败渲染成"这篇还没有方法卡"）
  await expect(panel.getByText('这一屏的数据不可信').first())
    .toBeVisible({ timeout: 20_000 });
  await expect(panel.getByText(/503 AI 服务暂时不可用/)).toBeVisible();
  await expect(panel.getByText('信息分流降问答')).toBeVisible();
});

/**
 * 编辑器创作 AI 助手是否真带上作者确认的方法卡。
 *
 * 对话通道是前端直连 `/api/ai/chat/stream` 的**透传**口（后端不拼 system），
 * 所以"接没接上"只能在浏览器里看发出去的请求体。
 * 两头都打桩：prompt-block 给固定块（不依赖开发库里那几张真卡），
 * chat/stream 直接回 [DONE]（不产生模型调用）。断言的是"带没带"，不是模型答什么。
 */
test('编辑器助手：发出去的 system 里真带上作者确认的方法卡', async ({ page }: { page: Page }) => {
  test.setTimeout(150_000);
  const STUB_BLOCK = '【作者确认过的创作方法卡（从学习来源提炼、经作者裁决，可直接用于检查本作品）】\n'
    + '- 【E2E桩卡·辨主要矛盾】删掉它故事不成立的那条才是主线｜查：这章的决定性冲突是哪一条？'
    + '｜训练题：删掉次要冲突本章还成立吗？｜适用：章节｜来自「E2E 桩来源」第 0 块';
  let promptBlockRequested = false;
  await page.route('**/api/learning/methods/prompt-block', async (route) => {
    promptBlockRequested = true;
    // 故意慢 1.2s：真数据实测过，"打开面板就发消息"若不等齐，system 里根本没有方法卡。
    // 桩零延迟会让这条竞态永远测不到，所以延迟是这条用例的关键部分，不是装饰。
    await new Promise((res) => setTimeout(res, 1200));
    return route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify(ENVELOPE({
        block: STUB_BLOCK, card_ids: [90001], cards_used: 1, cards_dropped: 0,
        budget_chars: 700, limit: 6,
      })),
    });
  });
  let sentBody: string | null = null;
  await page.route('**/api/ai/chat/stream', (route) => {
    sentBody = route.request().postData();
    return route.fulfill({
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
      body: 'data: [DONE]\n\n',
    });
  });

  await page.goto('/');
  const assistantBtn = page.getByRole('button', { name: '全局 AI 助手' }).first();
  await expect(assistantBtn).toBeVisible({ timeout: 30_000 });
  await assistantBtn.click();

  const input = page.getByPlaceholder(/输入问题/).first();
  await expect(input).toBeVisible({ timeout: 20_000 });
  await input.fill('这章对话太干，帮我看看');
  await input.press('Enter');

  await expect.poll(() => sentBody, { timeout: 30_000, message: '助手没发出对话请求' }).toBeTruthy();
  expect(promptBlockRequested, '助手没去取方法卡注入块').toBe(true);
  const payload = JSON.parse(sentBody as string);
  const messages: Array<{ role: string; content: string }> = payload.messages || [];
  const system = messages.find((m) => m.role === 'system');
  expect(system, '请求里没有 system 消息').toBeTruthy();
  expect(system!.content).toContain('E2E桩卡·辨主要矛盾');
  // 基础人设不能被方法卡顶掉：方法只是附加段
  expect(system!.content).toContain('AI 写作总编辑');
});
