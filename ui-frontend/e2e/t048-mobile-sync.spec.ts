/**
 * T-048 缺口 4／6：手机同步 —— 手机端视图与桌面端**同一份数据**。
 *
 * 明确不是「正文离线保存重试」（critical-paths.spec.ts:184 的 Offline Sync Flow 是那一套）。
 * 这里要证明的是两个视口读同一行数据：
 *   ① 桌面 1920 视口打开某章正文，追加一段带唯一标记的文字并 Ctrl+S 保存（真实 PUT 落库）；
 *   ② 手机 390 视口（同一后端、全新上下文）打开同一章，刷新后读到**同一段**标记文字；
 *   ③ 手机端确实处于手机布局（底部导航在），不是把桌面页面缩小；
 *   ④ 两端的章标题一致（同一章，不是串章）。
 *
 * 清理：跑完把章节正文还原成原始 HTML，并回读确认逐字节一致。
 */
import { test, expect } from '@playwright/test';
import { apiUrl, pickChapterWithContent, restoreChapter, type ChapterFixture } from './t048-fixtures';

const MOUNT = 30_000;

test('T-048-4 手机同步：桌面改一章 → 手机端刷新看到同一章同一段', async ({ page, browser, request }) => {
  test.setTimeout(240_000);
  const fixture: ChapterFixture = await pickChapterWithContent(request);
  const stamp = String(Date.now());
  const marker = '手机同步校验' + stamp;
  const chapterUrl = '/chapters/' + fixture.novelId + '?chapter=' + fixture.chapterId;

  try {
    // ── ① 桌面端：改正文并保存 ─────────────────────────────
    await page.setViewportSize({ width: 1920, height: 1080 });
    const saves: { url: string; body: string | null }[] = [];
    page.on('request', (req) => {
      if (req.method() === 'PUT' && req.url().includes('/api/novel/')) {
        saves.push({ url: req.url(), body: req.postData() });
      }
    });

    await page.goto(chapterUrl);
    const desktopBody = page.locator('.tiptap');
    await expect(desktopBody, '桌面端编辑器正文区没挂载').toBeVisible({ timeout: MOUNT });
    await expect(desktopBody, '桌面端没读到原始正文片段').toContainText(fixture.contentText.slice(0, 12), {
      timeout: MOUNT,
    });

    await desktopBody.click();
    await page.keyboard.press('Control+End');
    await page.keyboard.type(marker + '。');
    // 先钉住「字确实进了编辑器」：否则下面的保存失败会指向错误的原因
    await expect(desktopBody, '输入的文字没进编辑器正文区').toContainText(marker, { timeout: 10_000 });

    /**
     * 保存的判定用「PUT 真的发出去 + 请求体带新正文 + 后端回读得到」三件硬证据。
     * 不用「保存成功」toast 当判据：它是 3s 自动消失的浮层，实测会偶发扑空（假红）。
     */
    const putPromise = page.waitForRequest(
      (req) => req.method() === 'PUT' && req.url().includes('/chapters/' + fixture.chapterId),
      { timeout: 30_000 },
    );
    await page.keyboard.press('Control+s');
    const putReq = await putPromise;
    const putBody = putReq.postData() ?? '';
    expect(
      putBody,
      'PUT 请求体里没有刚输入的标记「' + marker + '」：实际前 120 字 ' + JSON.stringify(putBody.slice(0, 120)),
    ).toContain(marker);
    expect(saves.length, '没有记录到任何 PUT（监听器没挂上）').toBeGreaterThan(0);

    // 后端回读：标记真的落库了（不是只改了前端状态）
    await expect
      .poll(
        async () => {
          const res = await request.get(apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId));
          if (!res.ok()) return 'HTTP ' + res.status();
          const body: any = await res.json();
          return String(body?.data?.content ?? '');
        },
        { timeout: 20_000, message: '后端正文 20s 内没有出现「' + marker + '」→ 桌面端没落库' },
      )
      .toContain(marker);

    // ── ② 手机端：全新上下文、390 宽，读同一章 ────────────────
    const mobileContext = await browser.newContext({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
      deviceScaleFactor: 3,
    });
    const mobilePage = await mobileContext.newPage();
    await mobilePage.goto(chapterUrl);

    const mobileBody = mobilePage.locator('.tiptap');
    await expect(mobileBody, '手机端编辑器正文区没挂载（390 宽下渲染不出来）').toBeVisible({ timeout: MOUNT });
    await expect(mobileBody, '手机端读不到桌面端刚写入的同一段正文「' + marker + '」').toContainText(marker, {
      timeout: MOUNT,
    });

    // ③ 手机端确实是手机布局（底部导航），不是缩小的桌面页
    await expect(
      mobilePage.getByLabel('移动端底部导航'),
      '390 宽视口下没有出现移动端底部导航 → 不是手机布局',
    ).toBeVisible({ timeout: MOUNT });

    // ④ 同一章：标题一致
    await expect(mobilePage.getByText(fixture.chapterTitle).first(), '手机端显示的章标题与桌面端不是同一章').toBeVisible({
      timeout: MOUNT,
    });

    await mobileContext.close();
  } finally {
    await restoreChapter(request, fixture).catch((err) => {
      console.log('[T-048-4 cleanup] 还原章节失败（需要人工看一眼）：' + String(err));
    });
    const check = await request.get(apiUrl('/api/novel/' + fixture.novelId + '/chapters/' + fixture.chapterId));
    if (check.ok()) {
      const body: any = await check.json();
      const html = String(body?.data?.content ?? '');
      console.log(
        '[T-048-4 cleanup] 章节已还原？' +
          (html === fixture.contentHtml ? ' 是（逐字节一致）' : ' 否（长度 ' + html.length + ' vs 原 ' + fixture.contentHtml.length + '）'),
      );
    }
  }
});
