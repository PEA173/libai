/**
 * T-048 缺口 2／6：改写与发布。
 *
 * 真实能力边界（2026-11 实测，见测试末尾的两条 soft 断言与 docs 报告）：
 *   ✅ /api/creative/revision/plan → /execute 是**确定性**实现（planner 按定型短语映射替换，
 *      executor 按 char_start 倒序应用），不需要 LLM，可稳定断言「正文真的变了」；
 *   ✅ 改完正文能落库（PUT 章节 → GET 回读 → 编辑器里读到新正文）；
 *   ✅ 「版本记录」与「发布后编辑页显示已发布状态」已补齐：
 *      后端 c85… 加了 GET .../versions、GET .../versions/{v}、POST .../publish；
 *      前端 T-261 在编辑页加了「发布」入口 + 「已发布 vN」徽标 + 版本记录面板。
 *      2b 的 test.fail() 因此删除，断言改为真断言（见该用例的断言链）。
 *
 * 断言链（第 1 条用例）：
 *   ① 造一段含「沉默了几秒」的正文 → plan 返回 ≥1 个可执行 action（args.original 命中该短语）
 *   ② execute 该 action → revised_text 与原文不同，且短语已被替换
 *   ③ 把 revised_text 写回章节 → GET 回读正文含替换词、不含原短语、字数变化（落库）
 *   ④ 打开编辑页 → 正文区读到新正文（界面与库一致）
 */
import { test, expect } from '@playwright/test';
import { apiUrl, htmlToText, pickChapterWithContent, restoreChapter, textToHtml, type ChapterFixture } from './t048-fixtures';

const MOUNT = 30_000;
const PHRASE = '沉默了几秒';
const REPLACEMENTS = ['顿了顿', '沉默了一下', '停了片刻'];

test.describe('T-048-2 改写与发布', () => {
  let fixture: ChapterFixture | null = null;

  test.afterEach(async ({ request }) => {
    if (!fixture) return;
    await restoreChapter(request, fixture).catch((err) => {
      console.log('[T-048-2 cleanup] 还原章节失败（需要人工看一眼）：' + String(err));
    });
    const check = await request.get(apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId));
    if (check.ok()) {
      const body: any = await check.json();
      const html = String(body?.data?.content ?? '');
      console.log(
        '[T-048-2 cleanup] 章节已还原？' +
          (html === fixture.contentHtml ? ' 是（逐字节一致）' : ' 否（长度 ' + html.length + ' vs 原 ' + fixture.contentHtml.length + '）'),
      );
    }
    fixture = null;
  });

  test('T-048-2a revision/plan → execute → 正文真变化 → 落库 → 编辑页读到新正文', async ({ page, request }) => {
    test.setTimeout(180_000);
    fixture = await pickChapterWithContent(request);

    // 造输入：真实正文 + 一段含定型短语的句子（planner 只处理这类可执行 code）
    const stamp = String(Date.now());
    const marker = 'T048改写标记' + stamp;
    const baseText = fixture.contentText + '\n\n' + marker + '。\n他' + PHRASE + '，才开口。';
    const offset = baseText.indexOf(PHRASE);
    expect(offset, '构造的正文里找不到「' + PHRASE + '」——用例自身的前提坏了').toBeGreaterThan(-1);

    const finding = {
      source: 'anti_ai',
      code: 'CHEN_MO_JI_MIAO',
      severity: 'warning',
      message: 'AI 套话：沉默了几秒',
      evidence: PHRASE,
      suggestion: '',
      location: { char_start: offset, char_end: offset + PHRASE.length },
    };

    // ① plan：findings → 可执行改写动作
    const planRes = await request.post(apiUrl('/api/creative/revision/plan'), {
      data: { text: baseText, findings: [finding] },
    });
    expect(planRes.ok(), 'POST /api/creative/revision/plan 返回 HTTP ' + planRes.status()).toBeTruthy();
    const planBody: any = await planRes.json();
    const actions: any[] = Array.isArray(planBody?.data?.actions) ? planBody.data.actions : [];
    expect(actions.length, 'plan 没产出任何可执行动作：' + JSON.stringify(planBody).slice(0, 400)).toBeGreaterThan(0);
    expect(
      String(actions[0]?.args?.original ?? ''),
      'plan 的动作没指向「' + PHRASE + '」：实际 ' + JSON.stringify(actions[0]?.args ?? null),
    ).toBe(PHRASE);

    // ② execute：把动作应用到正文，正文必须真的变
    const execRes = await request.post(apiUrl('/api/creative/revision/execute'), {
      data: { text: baseText, actions },
    });
    expect(execRes.ok(), 'POST /api/creative/revision/execute 返回 HTTP ' + execRes.status()).toBeTruthy();
    const execBody: any = await execRes.json();
    const revised: string = String(execBody?.data?.revised_text ?? '');
    const changes: number = Number(execBody?.data?.changes_count ?? 0);
    expect(changes, 'execute 报告 applied 变更 0 条，正文不可能变').toBeGreaterThan(0);
    expect(revised === baseText, 'execute 返回的正文与原文逐字节相同 → 改写没有发生').toBeFalsy();
    expect(revised.includes(PHRASE), '改写后仍含原短语「' + PHRASE + '」→ 替换没落地').toBeFalsy();
    expect(
      REPLACEMENTS.some((r) => revised.includes(r)),
      '改写后找不到任何候选替换词（' + REPLACEMENTS.join('/') + '）：' + revised.slice(-120),
    ).toBeTruthy();

    // ③ 落库：写回章节 → 回读
    const putRes = await request.put(apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId), {
      data: { content: textToHtml(revised) },
    });
    expect(putRes.ok(), 'PUT 章节正文返回 HTTP ' + putRes.status()).toBeTruthy();

    const readRes = await request.get(apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId));
    expect(readRes.ok(), 'GET 章节返回 HTTP ' + readRes.status()).toBeTruthy();
    const readBody: any = await readRes.json();
    const storedHtml = String(readBody?.data?.content ?? '');
    const storedText = htmlToText(storedHtml);
    expect(storedText.includes(marker), '回读正文里没有用例写入的标记「' + marker + '」→ 没落库').toBeTruthy();
    expect(storedText.includes(PHRASE), '回读正文仍是未被改写的原短语 → 改写结果没落库').toBeFalsy();
    expect(
      Number(readBody?.data?.word_count ?? 0),
      '字数没变：改写前后都是 ' + Number(readBody?.data?.word_count ?? 0) + ' 字',
    ).not.toBe(fixture.wordCount);

    // ④ 界面：编辑页读到新正文
    await page.goto('/chapters/' + fixture.novelId + '?chapter=' + fixture.chapterId);
    const body = page.locator('.tiptap');
    await expect(body, '编辑页正文区没挂载').toBeVisible({ timeout: MOUNT });
    await expect(body, '编辑页读不到刚写入的正文标记').toContainText(marker, { timeout: MOUNT });
    await expect(body, '编辑页仍显示被改写掉的旧短语').not.toContainText(PHRASE);
  });

  /**
   * 版本记录 + 发布状态（后端提交 c85… 补齐，前端 T-261 接上，故 test.fail 已删）。
   *
   * 断言链：
   *   ① 正文改动落库 ⇒ 新增一版（同一正文按 skip_if_same 跳过，所以必须先改正文）
   *   ② GET .../versions 返回 200 且有内容，且**列表不带正文**（一版上万字，不能进列表）
   *   ③ GET .../versions/{v} 能读到这一版正文
   *   ④ 编辑页存在「发布」入口
   *   ⑤ 点它 ⇒ 后端真的记下发布（published_version > 0），界面出现「已发布 vN」徽标
   *
   * 副作用说明：POST publish 会把这一章标记为已发布；本仓库没有「取消发布」端点，
   * 因此 afterEach 只能还原正文，发布标记会留在章上（重复跑同样成立）。
   */
  test('T-048-2b 版本记录新增 + 编辑页「已发布」状态', async ({ page, request }) => {
    test.setTimeout(180_000);
    fixture = await pickChapterWithContent(request);

    // ① 先改正文：正文与上一版逐字节相同会被 skip_if_same 跳过，版本号就不会前进
    const stamp = String(Date.now());
    const bumped = fixture.contentText + '\n\nT048发布标记' + stamp + '。';
    const putRes = await request.put(
      apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId),
      { data: { content: textToHtml(bumped) } },
    );
    expect(putRes.ok(), 'PUT 章节正文返回 HTTP ' + putRes.status()).toBeTruthy();

    // ② 版本列表：端点存在 + 这一章确实有版本 + 列表不带正文
    const versionsUrl = apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId + '/versions');
    const versionsRes = await request.get(versionsUrl);
    expect(versionsRes.status(), '章节版本记录端点不存在：期望 200，实际 ' + versionsRes.status()).toBe(200);
    const versionsBody: any = await versionsRes.json();
    const versions: any[] = Array.isArray(versionsBody?.data) ? versionsBody.data : [];
    expect(versions.length, '改完正文后这一章仍然一个版本都没有：' + JSON.stringify(versionsBody).slice(0, 200)).toBeGreaterThan(0);
    expect(
      Object.prototype.hasOwnProperty.call(versions[0], 'content'),
      '版本列表带回了正文（会把响应撑爆）：' + Object.keys(versions[0] ?? {}).join(','),
    ).toBeFalsy();
    for (const key of ['version', 'created_at', 'word_count', 'source', 'published']) {
      expect(Object.prototype.hasOwnProperty.call(versions[0], key), '版本列表缺字段 ' + key).toBeTruthy();
    }

    // ③ 单版正文可读
    const latest = Number(versions[0].version);
    const oneRes = await request.get(versionsUrl + '/' + latest);
    expect(oneRes.ok(), 'GET 单版正文返回 HTTP ' + oneRes.status()).toBeTruthy();
    const oneBody: any = await oneRes.json();
    expect(String(oneBody?.data?.content ?? '').length, 'v' + latest + ' 的正文是空的').toBeGreaterThan(0);

    // ④ 编辑页有「发布」入口
    await page.goto('/chapters/' + fixture.novelId + '?chapter=' + fixture.chapterId);
    await expect(page.locator('.tiptap')).toBeVisible({ timeout: MOUNT });
    // 工具栏晚于正文区挂载：这里必须**等**按钮出现（数瞬时的 count 会读到 0）
    const publishEntry = page.getByRole('button', { name: '发布' });
    await expect(publishEntry.first(), '编辑页没有「发布」入口').toBeVisible({ timeout: MOUNT });

    // ⑤ 点发布 ⇒ 后端记下发布状态 + 界面出现徽标
    await publishEntry.first().click();
    const publishedBadge = page.getByTestId('chapter-publish-badge');
    await expect(publishedBadge, '点发布后编辑页没有出现「已发布」徽标').toBeVisible({ timeout: MOUNT });

    const readRes = await request.get(
      apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId),
    );
    const readBody: any = await readRes.json();
    expect(
      Number(readBody?.data?.published_version ?? 0),
      '点了「发布」但后端没记发布状态（published_version 仍是 0）',
    ).toBeGreaterThan(0);
    expect(String(readBody?.data?.published_at ?? ''), '发布后 published_at 仍为空').not.toBe('');
    // 徽标必须带版本号（不是一句空「已发布」）
    await expect(publishedBadge).toContainText(/已发布 v\d+/);

    // ⑥ 刷新编辑页：徽标必须来自章节自身的发布状态，而不是刚点出来的一次性 state。
    //    这里对**刷新后**的后端读值做比对：Playwright 的 click 在按钮位置抖动时会重试，
    //    一次「发布最新版」可能落到下一版上，所以不能拿点之前读到的那个版本号死比。
    await page.reload();
    await expect(page.locator('.tiptap')).toBeVisible({ timeout: MOUNT });
    const afterReloadRes = await request.get(
      apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId),
    );
    const afterReload: any = await afterReloadRes.json();
    const serverVersion = Number(afterReload?.data?.published_version ?? 0);
    expect(serverVersion, '刷新后后端 published_version 变成 0，发布状态没落库').toBeGreaterThan(0);
    await expect(
      publishedBadge,
      '刷新后徽标与后端 published_version 对不上（或压根没渲染）',
    ).toContainText('已发布 v' + serverVersion, { timeout: MOUNT });
  });
});
