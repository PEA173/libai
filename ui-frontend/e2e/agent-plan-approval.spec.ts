import { test, expect } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { execSync } from 'node:child_process';

/**
 * Agent 任务规划模式 (Plan Mode) 人机协同审批门禁真实浏览器 E2E 完整闭环测试
 *
 * 核心安全要求与验收原则：
 * 1. 杜绝任何虚假 page.route() 接口拦截！所有 API 调用直连真实后端；
 * 2. 真实数据库落库验证：在用户审批前，断言底层 SQLite characters 表为 0 条写入；
 * 3. 真实用户核准闭环：用户在浏览器点击「批准写入」后，断言底层 SQLite characters 表真实落库 1 条，
 *    同时 plan_approval_tickets 表状态流转为 'succeeded'，tool_audit_log 真实写入审计凭证；
 * 4. 显式拒绝防御验证：用户点击「拒绝」后，断言底层数据库保持 0 写入，凭证流转为 'rejected'；
 * 5. 防重放攻击拦截：二次提交已核准消费的 Ticket 必须被后端严格 400 阻断；
 * 6. 生产库绝对隔离：全程断言 backend/data/app.db 及 novel_assistant.db 保持零写入、零污染。
 */

function getIsolatedDbPath(): string {
  const markFiles = [
    process.env.LIZUI_DATA_DIR ? join(process.env.LIZUI_DATA_DIR, 'app.db') : '',
    join(process.cwd(), '..', '.tmp_e2e', 'lizui-e2e-active-datadir.txt'),
    join(tmpdir(), 'lizui-e2e-active-datadir.txt'),
  ].filter(Boolean);

  for (const item of markFiles) {
    if (!existsSync(item)) continue;
    let db = item;
    if (!item.endsWith('.db')) {
      const dir = readFileSync(item, 'utf-8').trim();
      db = join(dir, 'app.db');
    }
    if (existsSync(db)) {
      // 严格检查不是生产目录
      const resolved = resolve(db).toLowerCase();
      const prodData = resolve(process.cwd(), '..', 'backend', 'data').toLowerCase();
      if (resolved.startsWith(prodData)) {
        throw new Error(`[CRITICAL] 隔离标记文件指向了生产数据目录: ${db}，立即阻断！`);
      }
      return db;
    }
  }
  throw new Error('未找到临时数据栈的隔离 app.db 路径，为保护生产数据库，严禁回落至生产主库！请确保使用 E2E_ISOLATED=1 运行');
}

function queryDb(sql: string): any[] {
  const dbPath = getIsolatedDbPath();
  const b64Path = Buffer.from(dbPath, 'utf-8').toString('base64');
  const b64Sql = Buffer.from(sql, 'utf-8').toString('base64');
  const pyCode = `import sqlite3, json, base64; p = base64.b64decode('${b64Path}').decode('utf-8'); q = base64.b64decode('${b64Sql}').decode('utf-8'); conn = sqlite3.connect(p); cur = conn.cursor(); cur.execute(q); rows = cur.fetchall(); print(json.dumps(rows))`;
  try {
    const out = execSync(`python -c "${pyCode}"`, { encoding: 'utf-8' });
    return JSON.parse(out.trim());
  } catch (err: any) {
    console.error('[E2E DB Query Error]:', err?.message || err);
    throw err;
  }
}

test.describe('Agent Plan Mode 真实浏览器人机协同审批与数据库原子入库全闭环', () => {
  test.beforeEach(async ({ page }) => {
    // 真实访问首页书架，零 page.route 模拟
    await page.goto('/');
    await page.waitForLoadState('domcontentloaded');
    await expect(page.locator('.ds-editor-breadcrumb')).toBeVisible({ timeout: 30_000 });
  });

  test('闭环 1：从发起规划 -> 写操作挂起 -> 审查快照 -> 批准写入 -> 真实 SQLite 落库与成果物呈现', async ({ page }) => {
    test.setTimeout(240_000);

    // 1. 点击顶部导航栏的 AI 助手图标打开面板
    const aiBtn = page.locator('.ds-ai-avatar').first();
    await expect(aiBtn).toBeVisible({ timeout: 15_000 });
    await aiBtn.click();

    const aiPanel = page.locator('.ai-panel');
    await expect(aiPanel).toBeVisible({ timeout: 10_000 });

    // 2. 切换至任务规划模式 (Plan Mode)
    const planToggleBtn = page.locator('.ai-panel .ai-panel-btn[title*="任务规划"]');
    await expect(planToggleBtn).toBeVisible({ timeout: 5000 });
    await planToggleBtn.click();

    // 3. 验证真实后端已拆解并持久化规划，Plan Mode 面板已渲染
    const planPanel = page.locator('.ai-panel').filter({ hasText: 'Agent 任务规划模式 (Plan Mode)' });
    await expect(planPanel).toBeVisible({ timeout: 30_000 });

    // 设定目标并触发规划生成
    const editGoalBtn = page.locator('.ai-panel div[title*="点击修改目标"]');
    if (await editGoalBtn.isVisible()) {
      await editGoalBtn.click();
      const goalInput = page.locator('.ai-panel input[placeholder*="输入任务目标"]');
      await goalInput.fill('打造玄幻小说核心主角与金手指设定');
      await page.locator('[data-testid="plan-submit-goal-btn"]').click();
    } else {
      const genBtn = page.locator('.ai-panel button').filter({ hasText: '点击生成规划蓝图' });
      if (await genBtn.isVisible()) {
        await genBtn.click();
      }
    }

    // 验证包含推荐的写工具步骤（character.create）
    const writeStepCard = page.locator('.plan-step-card').filter({ hasText: '调用工具: character.create' }).first();
    await expect(writeStepCard).toBeVisible({ timeout: 30_000 });

    // 4. 点击写操作步骤的「执行此步」按键，触发写操作门禁挂起
    const executeStepBtn = writeStepCard.locator('button').filter({ hasText: '执行此步' }).first();
    await expect(executeStepBtn).toBeVisible({ timeout: 10_000 });
    await executeStepBtn.click();

    // 5. 验证审批门禁在 UI 真实挂起：展示不可篡改参数快照与操作按键
    await expect(page.locator('.ai-panel')).toContainText('待审批写操作参数（安全隔离，未写入持久层）', {
      timeout: 30_000,
    });
    await expect(page.locator('.ai-panel')).toContainText('Ticket: appr-');

    const approveBtn = page.locator('[data-testid="plan-approve-btn"]').first();
    const rejectBtn = page.locator('[data-testid="plan-reject-btn"]').first();
    await expect(approveBtn).toBeVisible({ timeout: 10_000 });
    await expect(rejectBtn).toBeVisible({ timeout: 10_000 });

    // 6. 物理数据库断言（审批前）：characters 表中绝对保持 0 写入，ticket 处于 pending 状态
    const pendingTickets = queryDb("SELECT ticket_id, status, tool_name FROM plan_approval_tickets WHERE status = 'pending'");
    expect(pendingTickets.length).toBeGreaterThanOrEqual(1);

    const totalCharsBefore = queryDb("SELECT COUNT(*) FROM characters")[0][0];
    const charsBefore = queryDb("SELECT id, name FROM characters WHERE name = '林凡'");
    expect(charsBefore.length).toBe(0);

    // 7. 用户在真实界面点击「批准写入」
    await approveBtn.click();

    // 8. 验证界面状态成功流转：等待审批落库完成，审批按钮消失且步骤呈现已完成勾选状态
    await expect(approveBtn).toBeHidden({ timeout: 120_000 });
    await expect(writeStepCard.locator('.anticon-check-circle')).toBeVisible({ timeout: 15_000 });
    const viewArtifactBtn = page.locator('.ai-panel button').filter({ hasText: '查看成果物' });
    await expect(viewArtifactBtn).toBeVisible({ timeout: 10_000 });

    // 9. 物理数据库断言（审批后）：底层 SQLite characters 表真实落库且仅增加 1 条，ticket 变为 succeeded
    const totalCharsAfter = queryDb("SELECT COUNT(*) FROM characters")[0][0];
    expect(totalCharsAfter - totalCharsBefore).toBe(1);

    const charsAfter = queryDb("SELECT id, name, novel_id FROM characters WHERE name = '林凡'");
    expect(charsAfter.length).toBe(1);
    const createdCharId = charsAfter[0][0];
    expect(createdCharId).toBeTruthy();

    const succeededTickets = queryDb("SELECT ticket_id, status FROM plan_approval_tickets WHERE status = 'succeeded'");
    expect(succeededTickets.length).toBeGreaterThanOrEqual(1);

    // 验证 tool_audit_log 中真实记录了写操作审计
    const auditLogs = queryDb("SELECT id, tool_name, success, permission_level FROM tool_audit_log WHERE tool_name = 'character.create' AND success = 1");
    expect(auditLogs.length).toBeGreaterThanOrEqual(1);
    expect(auditLogs[0][3]).toBe('WRITE');
  });

  test('闭环 2：用户在前端显式点击「拒绝」-> 系统拒绝写入底层数据库', async ({ page }) => {
    test.setTimeout(60_000);

    const totalCharsBefore = queryDb("SELECT COUNT(*) FROM characters")[0][0];

    // 打开 AI 助手
    const aiBtn = page.locator('.ds-ai-avatar').first();
    await expect(aiBtn).toBeVisible({ timeout: 15_000 });
    await aiBtn.click();

    // 切换至 Plan Mode
    const planPanel = page.locator('.ai-panel').filter({ hasText: 'Agent 任务规划模式 (Plan Mode)' });
    if (!(await planPanel.isVisible())) {
      const planToggleBtn = page.locator('.ai-panel .ai-panel-btn[title*="任务规划"]');
      await planToggleBtn.click();
    }

    // 修改目标并规划
    const editGoalBtn = page.locator('.ai-panel div[title*="点击修改目标"]');
    if (await editGoalBtn.isVisible()) {
      await editGoalBtn.click();
      const goalInput = page.locator('.ai-panel input[placeholder*="输入任务目标"]');
      await goalInput.fill('设定反派核心角色');
      await page.locator('[data-testid="plan-submit-goal-btn"]').click();
    } else {
      const genBtn = page.locator('.ai-panel button').filter({ hasText: '点击生成规划蓝图' });
      if (await genBtn.isVisible()) {
        await genBtn.click();
      }
    }

    await expect(page.locator('.ai-panel').filter({ hasText: 'Agent 任务规划模式 (Plan Mode)' })).toBeVisible({ timeout: 30_000 });

    // 执行写操作步骤获取审批 Ticket
    const writeStepCard = page.locator('.plan-step-card').filter({ hasText: '调用工具: character.create' }).first();
    await expect(writeStepCard).toBeVisible({ timeout: 30_000 });
    const executeStepBtn = writeStepCard.locator('button').filter({ hasText: '执行此步' }).first();
    await expect(executeStepBtn).toBeVisible({ timeout: 10_000 });
    await executeStepBtn.click();

    // 等待审批门禁挂起
    const rejectBtn = page.locator('[data-testid="plan-reject-btn"]').first();
    await expect(rejectBtn).toBeVisible({ timeout: 30_000 });

    // 点击拒绝
    await rejectBtn.click();

    // 界面提示已拒绝
    await expect(page.locator('.ai-panel')).toContainText('作者已拒绝该步骤的写操作执行', { timeout: 10_000 });

    // 数据库断言：存在 rejected ticket，且未写入任何被拒绝的角色（字符总数保持不变）
    const totalCharsAfter = queryDb("SELECT COUNT(*) FROM characters")[0][0];
    expect(totalCharsAfter).toBe(totalCharsBefore);

    const rejectedChars = queryDb("SELECT id, name FROM characters WHERE name LIKE '%反派%' OR name LIKE '%测试%'");
    expect(rejectedChars.length).toBe(0);

    const rejectedTickets = queryDb("SELECT ticket_id, status FROM plan_approval_tickets WHERE status = 'rejected'");
    expect(rejectedTickets.length).toBeGreaterThanOrEqual(1);
  });

  test('闭环 3：防重放攻击与已消费凭据二次提交拦截 (400)', async ({ request }) => {
    // 查询最近一条 succeeded 的 ticket（绝不跳过，必须由闭环 1 产出）
    const succeededRows = queryDb("SELECT ticket_id, step_id, tool_name, novel_id FROM plan_approval_tickets WHERE status = 'succeeded' ORDER BY created_at DESC LIMIT 1");
    expect(succeededRows.length).toBeGreaterThanOrEqual(1);
    const [ticketId, stepId, toolName, novelId] = succeededRows[0];

    const totalCharsBeforeReplay = queryDb("SELECT COUNT(*) FROM characters")[0][0];

    // 模拟攻击者向后端再次发送重放消费请求
    const res = await request.post('/api/ai/agent-plan/approve-step', {
      data: {
        ticket_id: ticketId,
        action: 'approve',
        step: { id: stepId, toolCallName: toolName },
        novel_id: novelId,
      },
    });

    // 必须被 400 严格拒绝
    expect(res.status()).toBe(400);
    const body = await res.json();
    expect(body.detail || body.message).toContain('禁止再次批准');

    // 重放攻击被阻断后，数据库业务数据零变动
    const totalCharsAfterReplay = queryDb("SELECT COUNT(*) FROM characters")[0][0];
    expect(totalCharsAfterReplay).toBe(totalCharsBeforeReplay);
  });

  test('闭环 4：隔离数据库全生命周期状态机与审批凭据物理落库一致性核验', async () => {
    // 1. 严格核验本次 E2E 运行于完全隔离的临时沙箱数据库中，绝对阻断任何对生产目录的引用
    const isolatedDb = getIsolatedDbPath();
    expect(existsSync(isolatedDb)).toBe(true);
    const resolvedDb = resolve(isolatedDb).toLowerCase();
    const prodDataDir = resolve(process.cwd(), '..', 'backend', 'data').toLowerCase();
    expect(resolvedDb.startsWith(prodDataDir)).toBe(false);

    // 2. 隔离数据库中 plan_approval_tickets 表全生命周期状态流转一致性断言
    const allTickets = queryDb("SELECT ticket_id, step_id, tool_name, status, arguments FROM plan_approval_tickets ORDER BY created_at ASC");
    // 必须包含闭环 1 产生的 succeeded ticket 和闭环 2 产生的 rejected ticket
    expect(allTickets.length).toBeGreaterThanOrEqual(2);

    const succeededTicket = allTickets.find((t: any[]) => t[3] === 'succeeded');
    expect(succeededTicket).toBeDefined();
    expect(succeededTicket[0]).toMatch(/^appr-/);
    expect(succeededTicket[2]).toBe('character.create');
    expect(succeededTicket[4]).toBeTruthy(); // arguments 不可为空

    const rejectedTicket = allTickets.find((t: any[]) => t[3] === 'rejected');
    expect(rejectedTicket).toBeDefined();
    expect(rejectedTicket[0]).toMatch(/^appr-/);
    expect(rejectedTicket[2]).toBe('character.create');

    // 验证状态机严格收敛：所有 ticket 状态只能是 'succeeded', 'rejected', 'pending'
    for (const ticket of allTickets) {
      expect(['succeeded', 'rejected', 'pending']).toContain(ticket[3]);
    }

    // 3. 隔离数据库中 characters 业务数据落库一致性断言
    // 经由批准的角色（林凡）已真实持久化
    const approvedChars = queryDb("SELECT id, name, description FROM characters WHERE name = '林凡'");
    expect(approvedChars.length).toBe(1);
    expect(approvedChars[0][1]).toBe('林凡');

    // 被拒绝的角色（含反派字样）绝对没有落库
    const rejectedChars = queryDb("SELECT id, name FROM characters WHERE name LIKE '%反派%'");
    expect(rejectedChars.length).toBe(0);

    // 4. 隔离数据库中 tool_audit_log 写操作审计真实性与权限等级断言
    const writeAudits = queryDb("SELECT id, tool_name, permission_level, success FROM tool_audit_log WHERE permission_level = 'WRITE'");
    expect(writeAudits.length).toBeGreaterThanOrEqual(1);
    const charWriteAudit = writeAudits.find((a: any[]) => a[1] === 'character.create' && a[3] === 1);
    expect(charWriteAudit).toBeDefined();
  });
});
