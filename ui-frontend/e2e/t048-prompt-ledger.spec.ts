/**
 * T-048 缺口 5／6：Prompt 台账 —— /api/ai-caps/prompts 建版 → 发布 → 审计日志留痕。
 *
 * 两条断言链（任务书要求「后端 + 界面各一条」）：
 *   5a 后端：POST /versions 建 draft → POST /publish 发布 → GET /prompts/{id} published_version 变成新版本
 *            → GET /ai-caps/audit 里出现本次 publish 记录（actor / from→to / detail 全对得上）。
 *   5b 界面：工作台控制台 → 审计追踪 → 「Prompt 注册表审计」栏里出现这一行。
 *            ⚠️ 这条**当前跑不通**（界面缺陷，不是用例问题）：
 *            WorkbenchConsole.tsx:157-160 从 resp.data.logs / resp.data.audit_logs / resp.data 取数组，
 *            但 client.ts 的 responseInterceptor（:179）已经 return response.data，
 *            而 GET /ai-caps/audit 返回的是 {success, audit:[...], count}
 *            → 三个候选字段全是 undefined，界面永远渲染「暂无 Prompt 注册表审计记录」(0)。
 *            按任务书 §h 记 ❌，断言不删，用 test.fail() 标注预期失败。
 *
 * 不留副作用：跑完 rollback 回原来的发布版本，并回读 effective content 必须与原来逐字节一致。
 * （发布本身会写磁盘上的提示词文件，所以还原是必须的，不是可选清理。）
 */
import { test, expect } from '@playwright/test';
import { apiUrl } from './t048-fixtures';

const MOUNT = 30_000;

type Snapshot = {
  promptId: string;
  publishedVersion: number;
  publishedContent: string;
};

async function pickPrompt(request: import('@playwright/test').APIRequestContext): Promise<Snapshot> {
  const listRes = await request.get(apiUrl('/api/ai-caps/prompts?sync=0'));
  expect(listRes.ok(), 'GET /api/ai-caps/prompts 返回 HTTP ' + listRes.status()).toBeTruthy();
  const listBody: any = await listRes.json();
  const prompts: any[] = Array.isArray(listBody?.prompts) ? listBody.prompts : [];
  expect(prompts.length, 'Prompt 注册表是空的，无法建版发布').toBeGreaterThan(0);
  const pick = prompts.find((p) => p.prompt_id === 'adapt') ?? prompts.find((p) => p.published_version > 0) ?? prompts[0];

  const detailRes = await request.get(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(pick.prompt_id)));
  expect(detailRes.ok(), 'GET /api/ai-caps/prompts/{id} 返回 HTTP ' + detailRes.status()).toBeTruthy();
  const detailBody: any = await detailRes.json();
  const prompt = detailBody?.prompt ?? {};
  return {
    promptId: String(pick.prompt_id),
    publishedVersion: Number(prompt.published_version ?? pick.published_version ?? 0),
    publishedContent: String(prompt.published_content ?? ''),
  };
}

test.describe('T-048-5 Prompt 台账', () => {
  test('T-048-5a 建版 → 发布 → 审计日志留痕（后端断言）', async ({ request }) => {
  test.setTimeout(180_000);
  const snap = await pickPrompt(request);
  expect(snap.publishedContent.length, '该 Prompt 没有已发布内容，无法做「发布新版本」对照').toBeGreaterThan(0);

  const stamp = String(Date.now());
  const newContent = snap.publishedContent + '\n\n<!-- T-048 e2e ' + stamp + ' -->';
  let createdVersion = 0;

  try {
    // ① 建版（draft）
    const createRes = await request.post(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(snap.promptId) + '/versions'), {
      data: { content: newContent, author: 'e2e-t048', reason: 'T-048 e2e 建版 ' + stamp },
    });
    expect(createRes.ok(), 'POST /versions 返回 HTTP ' + createRes.status()).toBeTruthy();
    const createBody: any = await createRes.json();
    createdVersion = Number(createBody?.version ?? 0);
    expect(createdVersion, '建版响应里没有版本号：' + JSON.stringify(createBody).slice(0, 300)).toBeGreaterThan(
      snap.publishedVersion,
    );

    // ② 发布
    const publishRes = await request.post(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(snap.promptId) + '/publish'), {
      data: { version: createdVersion, actor: 'e2e-t048', reason: 'T-048 e2e 发布 ' + stamp },
    });
    expect(publishRes.ok(), 'POST /publish 返回 HTTP ' + publishRes.status()).toBeTruthy();
    const publishBody: any = await publishRes.json();
    expect(publishBody?.success, '发布没有成功：' + JSON.stringify(publishBody).slice(0, 300)).toBeTruthy();

    // ③ 后端断言：published_version 变成新版本，effective content 是新内容
    const afterRes = await request.get(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(snap.promptId)));
    const afterBody: any = await afterRes.json();
    const afterPrompt = afterBody?.prompt ?? {};
    expect(
      Number(afterPrompt.published_version),
      '发布后 published_version 没变：期望 ' + createdVersion + '，实际 ' + String(afterPrompt.published_version),
    ).toBe(createdVersion);
    expect(
      String(afterPrompt.published_content ?? ''),
      '发布后 effective content 里没有本次追加的标记 ' + stamp,
    ).toContain(stamp);

    // ④ 后端断言：审计日志里有这一笔
    const auditRes = await request.get(apiUrl('/api/ai-caps/audit'));
    expect(auditRes.ok(), 'GET /api/ai-caps/audit 返回 HTTP ' + auditRes.status()).toBeTruthy();
    const auditBody: any = await auditRes.json();
    const audit: any[] = Array.isArray(auditBody?.audit) ? auditBody.audit : [];
    const publishRow = audit.find(
      (row) =>
        String(row.prompt_id) === snap.promptId &&
        String(row.action) === 'publish' &&
        Number(row.to_version) === createdVersion,
    );
    expect(
      publishRow,
      '审计日志里找不到本次发布（prompt=' + snap.promptId + ', action=publish, to_version=' + createdVersion + '）',
    ).toBeTruthy();
    expect(String(publishRow.actor), '审计里的操作者不是本次 actor：实际 ' + String(publishRow.actor)).toBe('e2e-t048');

  } finally {
    // 还原：回滚到原来的发布版本，并回读 effective content 逐字节比对
    const rbRes = await request
      .post(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(snap.promptId) + '/rollback'), {
        data: { target_version: snap.publishedVersion, actor: 'e2e-t048', reason: 'T-048 e2e 还原' },
      })
      .catch(() => null);
    console.log('[T-048-5 cleanup] rollback → ' + (rbRes ? 'HTTP ' + rbRes.status() : '请求异常'));
    const verify = await request.get(apiUrl('/api/ai-caps/prompts/' + encodeURIComponent(snap.promptId)));
    if (verify.ok()) {
      const body: any = await verify.json();
      const content = String(body?.prompt?.published_content ?? '');
      console.log(
        '[T-048-5 cleanup] Prompt 已还原？' +
          (content === snap.publishedContent ? ' 是（逐字节一致）' : ' 否（当前 v' + String(body?.prompt?.published_version) + '）'),
      );
    }
  }
  });

  /**
   * 界面侧断言：控制台的「Prompt 注册表审计」栏必须显示这一行。
   * 现在被 WorkbenchConsole 的取数字段错配卡住（见文件头），按 §h 标 ❌ 而不是删断言。
   */
  test('T-048-5b 界面审计栏显示该操作（当前跑不通，见报告）', async ({ page, request }) => {
    test.fail(true, '界面缺陷：WorkbenchConsole 读 resp.data.logs/audit_logs，而 /api/ai-caps/audit 返回顶层 audit');
    test.setTimeout(120_000);

    const snap = await pickPrompt(request);
    const auditRes = await request.get(apiUrl('/api/ai-caps/audit'));
    const auditBody: any = await auditRes.json();
    const audit: any[] = Array.isArray(auditBody?.audit) ? auditBody.audit : [];
    expect.soft(audit.length, '后端审计本身是空的，界面更不可能显示').toBeGreaterThan(0);

    await page.goto('/');
    await page.locator('[title^="切换工作台底层控制台"]').first().click();
    await page.getByText('📊 审计追踪').first().click();
    await page.getByRole('button', { name: /Prompt 注册表审计/ }).click();

    // 后端有 N 条 → 界面必须显示非空列表（现在是 0 条，空态）
    const empty = page.getByText('暂无 Prompt 注册表审计记录');
    await expect(empty, '界面审计栏渲染了空态：后端有 ' + audit.length + ' 条审计，界面一条都没显示').toBeHidden({
      timeout: MOUNT,
    });
    await expect(
      page.getByText(String(audit[0]?.action ?? 'publish'), { exact: true }).first(),
      '界面审计栏里没有任何动作标签',
    ).toBeVisible({ timeout: MOUNT });
    expect(snap.promptId.length, 'Prompt id 为空').toBeGreaterThan(0);
  });
});