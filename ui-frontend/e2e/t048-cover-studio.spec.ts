/**
 * T-048 缺口 3／6：封面创作 —— 选风格预设 → 生成 → 记录进「生成记录」列表。
 *
 * 选择器按**本仓库现状**（T-231 起风格预设是紧凑条，不是旧网格）：
 *   · 紧凑条：      [data-testid="style-preset-strip"]
 *   · 条内卡片：    [data-testid="style-preset-strip-card-{id}"]（选中态 data-selected="true"）
 *   · 触发器：      [data-testid="style-preset-trigger"]（data-selected-style = 当前预设 id）
 *   · 标题：        [data-testid="style-preset-trigger-label"]
 *   · 卡片视觉标记：data-style-id / data-style-thumb
 *
 * ⚠️ 本环境实测：生图模型（agnes-image-2.5-flash）被上游拒绝——
 *   POST /api/cover/generate → HTTP 502
 *   {"type":"AgnesAI_error","code":"rate_limit_exceeded",
 *    "message":"请登录platform进行实名认证以获取更高rpm"}
 * 所以「生成成功 → 记录落库 → 列表可见」这一段目前**跑不通**，按任务书 §h 记为 ❌：
 *   · 3a（绿）断言链到「点生成 → 真实 POST 带上了选中的 style_preset → 界面反馈与 HTTP 状态一致」；
 *   · 3b 保留完整断言（生成成功 + 记录落库 + 列表可见），用 test.fail() 标注预期失败，
 *     生图账号修好后它会变成「意外通过」把门禁顶红，逼人回来把 test.fail() 删掉。
 *   责任方：需要用户给生图账号做实名认证/提额，或换一个可用的生图模型（不是代码缺陷）。
 */
import { test, expect } from '@playwright/test';
import { apiUrl } from './t048-fixtures';

const MOUNT = 30_000;
const GENERATE_TIMEOUT = 240_000;

/** 封面词预填是产品自己的入口（扫榜/书籍详情 → 封面创作），不是 mock */
async function seedPromptPrefill(page: import('@playwright/test').Page, prompt: string, title: string) {
  await page.addInitScript(
    ([p, t]) => {
      sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: p, title: t }));
    },
    [prompt, title],
  );
}

type Picked = { targetId: string; label: string };

/** 在紧凑条上挑一张「不是当前选中」的卡片并点掉它，返回选中的 id 与标签 */
async function pickStripPreset(page: import('@playwright/test').Page, labels: Map<string, string>): Promise<Picked> {
  const trigger = page.getByTestId('style-preset-trigger');
  const stripCards = page.locator('[data-testid^="style-preset-strip-card-"]');
  await expect(stripCards.first(), '风格预设紧凑条上一张卡片都没有').toBeVisible({ timeout: MOUNT });

  const currentStyle = String((await trigger.getAttribute('data-selected-style')) ?? '');
  const cardIds: string[] = await stripCards.evaluateAll((nodes) =>
    nodes.map((n) => (n as HTMLElement).getAttribute('data-style-id') ?? ''),
  );
  const targetId = cardIds.find((id) => id && id !== currentStyle) ?? cardIds[0] ?? '';
  expect(targetId, '条上的卡片都没有 id，无法验证选中态：' + JSON.stringify(cardIds)).not.toBe('');

  const card = page.getByTestId('style-preset-strip-card-' + targetId);
  await expect(card, '风格预设条上找不到 id=' + targetId + ' 的卡片').toBeVisible({ timeout: MOUNT });
  await card.click();

  await expect(card, '点了预设卡片但 data-selected 没变成 true（选中态没生效）').toHaveAttribute('data-selected', 'true');
  await expect(trigger, '触发器的 data-selected-style 没跟着变成 ' + targetId).toHaveAttribute(
    'data-selected-style',
    targetId,
  );
  const label = labels.get(targetId) ?? '';
  await expect(page.getByTestId('style-preset-trigger-label'), '触发器标题没跟着变成「' + label + '」').toHaveText(
    label,
  );
  return { targetId, label };
}

test.describe('T-048-3 封面创作', () => {
  test('T-048-3a 选风格预设 → 生成请求真的带上该预设 → 界面反馈与接口状态一致', async ({ page, request }) => {
    test.setTimeout(300_000);

    const presetsRes = await request.get(apiUrl('/api/cover/style-presets'));
    expect(presetsRes.ok(), 'GET /api/cover/style-presets 返回 HTTP ' + presetsRes.status()).toBeTruthy();
    const presetsBody: any = await presetsRes.json();
    const presets: any[] = Array.isArray(presetsBody?.data) ? presetsBody.data : [];
    expect(presets.length, '后端没有返回任何风格预设，无法选风格').toBeGreaterThan(0);
    const labels = new Map<string, string>(presets.map((p) => [String(p.id), String(p.label ?? '')]));

    const stamp = String(Date.now());
    const marker = 'T048COVER' + stamp;
    const promptText = 'dramatic book cover, ' + marker + ', lone figure under rain';
    await seedPromptPrefill(page, promptText, 'T048 封面');

    await page.goto('/cover');
    await expect(page.getByTestId('style-preset-trigger'), '封面页没渲染风格预设控件').toBeVisible({ timeout: MOUNT });
    await pickStripPreset(page, labels);

    // 记录真实发出的 POST 请求体：选择结果必须进入生成参数，而不是只改了个高亮
    const sent: any[] = [];
    page.on('request', (req) => {
      if (req.url().includes('/api/cover/generate') && req.method() === 'POST' && !req.url().includes('generate-prompt')) {
        try {
          sent.push(req.postDataJSON());
        } catch (err) {
          sent.push({ parse_error: String(err) });
        }
      }
    });

    const generateResponse = page.waitForResponse(
      (r) => r.url().includes('/api/cover/generate') && !r.url().includes('generate-prompt'),
      { timeout: GENERATE_TIMEOUT },
    );
    await page.getByRole('button', { name: /生成封面/ }).click();

    const resp = await generateResponse;
    expect(sent.length, '整个过程没有发出 POST /api/cover/generate').toBeGreaterThan(0);
    const payload = sent[0] ?? {};
    expect(String(payload.prompt ?? ''), '生成请求里没有本次预填的提示词').toContain(marker);

    const selectedStyle = String((await page.getByTestId('style-preset-trigger').getAttribute('data-selected-style')) ?? '');
    expect(
      String(payload.style_preset ?? ''),
      '生成请求里的 style_preset 与界面上选中的预设不一致：期望 ' +
        selectedStyle +
        '，实际 ' +
        JSON.stringify(payload.style_preset),
    ).toBe(selectedStyle);

    // 界面反馈必须与 HTTP 状态一致：成功给成功提示，失败给失败提示（不许静默吞掉）
    if (resp.status() === 200) {
      await expect(page.getByText('封面生成成功'), '接口 200 但界面没有成功提示').toBeVisible({ timeout: 60_000 });
    } else {
      const bodyText = await resp.text().catch(() => '');
      console.log('[T-048-3a] 生图接口非 200：HTTP ' + resp.status() + ' → ' + bodyText.slice(0, 300));
      await expect(
        page.getByText(/封面生成失败/),
        '生图接口返回 HTTP ' + resp.status() + '，但界面没有失败提示（错误被吞了）',
      ).toBeVisible({ timeout: 60_000 });
    }
  });

  /**
   * 完整闭环：生成成功 → 记录落库 → 「生成记录」栏可见。
   * 现在被生图账号额度/实名认证卡住（见文件头证据），按 §h 标 ❌，断言一条不删。
   */
  test('T-048-3b 生成成功 → 生成记录落库 → 记录出现在生成记录列表（受阻，见报告）', async ({ page, request }) => {
    test.fail(
      true,
      '上游生图模型拒绝：agnes-image-2.5-flash → rate_limit_exceeded（请登录platform进行实名认证以获取更高rpm）',
    );
    test.setTimeout(420_000);

    const stamp = String(Date.now());
    const marker = 'T048COVERB' + stamp;
    const promptText = 'dramatic book cover, ' + marker + ', lone figure under rain';
    await seedPromptPrefill(page, promptText, 'T048 封面');

    await page.goto('/cover');
    await expect(page.getByTestId('style-preset-trigger')).toBeVisible({ timeout: MOUNT });

    const presetsRes = await request.get(apiUrl('/api/cover/style-presets'));
    const presetsBody: any = await presetsRes.json();
    const presets: any[] = Array.isArray(presetsBody?.data) ? presetsBody.data : [];
    const labels = new Map<string, string>(presets.map((p) => [String(p.id), String(p.label ?? '')]));
    await pickStripPreset(page, labels);

    await page.getByRole('button', { name: /生成封面/ }).click();
    await expect(page.getByText('封面生成成功'), '封面生成没有成功（上游生图模型不可用）').toBeVisible({
      timeout: GENERATE_TIMEOUT,
    });

    // 落库：最新一条记录的 prompt 就是本次提示词（记录列表有 limit 上限，只比最新一条）
    const afterRes = await request.get(apiUrl('/api/cover/records'));
    const afterBody: any = await afterRes.json();
    const afterRecords: any[] = Array.isArray(afterBody?.data) ? afterBody.data : [];
    expect(afterRecords.length, '生成记录列表是空的').toBeGreaterThan(0);
    const newest = afterRecords[0] ?? {};
    expect(
      String(newest.prompt ?? ''),
      '最新一条生成记录不是本次提示词：实际 ' + JSON.stringify(newest.prompt ?? null).slice(0, 160),
    ).toContain(marker);
    expect(String(newest.image_url ?? ''), '最新生成记录没有图片地址').not.toBe('');

    // 界面：生成记录栏里出现这条
    await expect(page.getByText(marker), '「生成记录」栏里看不到刚生成的记录（' + marker + '）').toBeVisible({
      timeout: MOUNT,
    });
  });
});
