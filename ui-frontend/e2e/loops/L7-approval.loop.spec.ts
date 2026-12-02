/**
 * L7 审批闭环：让写操作越出工作区 → 后端开一张审批票据 → 界面弹出审批卡
 *              → 批准 ⇒ 同一次调用复查放行；拒绝 ⇒ 复查仍然拦住。
 *
 * 为什么这样测（与上一版的差别，写清楚）：
 *   上一版是「发一句让 AI 写 C:\\... 然后等卡片」——桩模型不产生工具调用，所以那条永远红在
 *   "没有弹卡"，红得没有信息量；而**真正**产生票据的地方是后端的写权限门
 *   （backend/app/core/ai_write_permission.py:870 decide_write → WriteTicketRegistry）。
 *   所以这里按后端自己的契约打那张门：POST /api/agent/authorize（api/agent.py:92 的处理器，
 *   也就是插件/内核真正走的那个入口），拿到票据后，界面那侧（AIWriteApprovalHost）应当拉起卡片。
 *
 * 需要「自动执行」档：默认档是 workspace_write，越界写**直接拒**（decide_write 的
 * outside_workspace_denied 分支），根本不开票据。所以本用例先把档位改成 auto，
 * 结束时无论成败都改回原档（finally）。
 *
 * 明确未覆盖的一段（记入断点清单，不假装通过）：
 *   文件**真的出现**需要 agent 运行时执行写工具；本轮模型上游是桩，不产生工具调用，
 *   所以"批准后文件落盘"这一段无法在本闭环里复现。这里断言的是"批准之后同一个调用被放行"
 *   （allowed=true 且凭据被核销），这是文件落盘的前置条件。
 */
import { test, expect } from './lib/fixtures';
import { openGlobalPanel, PANEL_TIMEOUT } from './lib/panel';
import { apiGet, apiPost } from './lib/api';
import { APP_DB } from './lib/paths';
import { query } from './lib/db';
import type { Suspect } from './lib/evidence';

const SUSPECTS: Suspect[] = [
  { file: 'backend/app/core/ai_write_permission.py', line: 870, why: 'decide_write：票据分支与越界判定（本用例打的就是这一处）' },
  { file: 'backend/app/api/agent.py', line: 92, why: 'POST /api/agent/authorize：写权限门的 HTTP 入口' },
  { file: 'ui-frontend/src/components/ai/AIWriteApprovalHost.tsx', line: 267, why: '审批卡与待办清单（拉 /agent/write-permission/pending）' },
];

const OUTSIDE_PATH = 'C:\\lzh-e2e-approval\\loops-probe.txt';

test('L7 审批闭环：越界写 → 票据 → 卡片 → 批准放行 / 拒绝拦住', async ({ page, loop, request }) => {
  const rec = loop('L7', SUSPECTS);
  const original = await apiGet(request, '/api/settings/ai-write-permission');
  const originalMode = String((original.body as any)?.data?.mode || '');
  rec.note('改动前的档位：' + (originalMode || '（读不到）'));

  const authorize = () =>
    apiPost(request, '/api/agent/authorize', {
      tool: 'write',
      arguments: { file_path: OUTSIDE_PATH, content: 'T-450 闭环审批测试' },
      profile: 'lzh-assistant',
      session_id: 'loops-L7',
      source: 'plugin',
    });

  try {
    await rec.phase('ui', '把档位切到「自动执行」，让它对越界写开票据；界面要拉起审批卡', async () => {
      const setMode = await apiPost(request, '/api/settings/ai-write-permission', { mode: 'auto' });
      expect(setMode.ok, '切档失败：HTTP ' + setMode.status + ' ' + JSON.stringify(setMode.body).slice(0, 200)).toBeTruthy();
      rec.note('切档后：' + JSON.stringify((setMode.body as any)?.data?.mode));

      const first = await authorize();
      rec.note('第一次 authorize：HTTP ' + first.status + ' ' + JSON.stringify(first.body).slice(0, 300));
      const bodyText = JSON.stringify(first.body);
      rec.note('第一次 authorize 返回：' + bodyText.slice(0, 320));
      // 结论字段在 _decision 的 data 里叫 outcome，文案是「已把这一步发给你确认，你允许后请再执行一次」；
      // 不同档位下 code 可能缺省，所以按「是否要求确认」判，别死盯某个字段名（上一版就是死在 code=undefined）。
      expect(
        /确认|approval|pending|ticket/i.test(bodyText),
        '越界写没有开票据：后端返回 ' + bodyText.slice(0, 300),
      ).toBe(true);
      // 票据本身以 pending 清单为准（这是界面卡片的数据源）
      let pendingBody: any = null;
      for (let i = 0; i < 15; i++) {
        const pending = await apiGet(request, '/api/agent/write-permission/pending');
        pendingBody = pending.body;
        const items = Array.isArray((pending.body as any)?.data?.items) ? (pending.body as any).data.items : Array.isArray((pending.body as any)?.data) ? (pending.body as any).data : [];
        if (items.length > 0) break;
        await page.waitForTimeout(400);
      }
      rec.note('pending 清单：' + JSON.stringify(pendingBody).slice(0, 240));

      await openGlobalPanel(page);
      const card = page.locator('[data-testid="ai-write-approval-card"], [data-testid="ai-write-approval-pending-item"]').first();
      await expect(card, '后端已经开了票据，但界面没有拉起审批卡（AIWriteApprovalHost 的拉取/唤醒没生效）').toBeVisible({
        timeout: PANEL_TIMEOUT,
      });
      rec.note('审批卡已出现：' + ((await card.innerText()).replace(/\s+/g, ' ').slice(0, 120)));
    });

    await rec.phase('api', '批准走真实接口，票据从 pending 里消失；同一次调用复查被放行', async () => {
      const approve = page.getByRole('button', { name: /批准|允许/ }).first();
      await expect(approve, '审批卡上没有「批准」按钮').toBeVisible({ timeout: 20_000 });
      const [resp] = await Promise.all([
        page.waitForResponse((r) => /\/agent\/write-permission\/tickets\/[^/]+\/approve/.test(r.url()), { timeout: 30_000 }),
        approve.click(),
      ]);
      expect(resp.ok(), '批准接口返回 HTTP ' + resp.status()).toBeTruthy();
      rec.recordBackendRequests(['/api/agent/write-permission', '/api/agent/authorize']);

      const again = await authorize();
      rec.note('批准后重试 authorize：' + JSON.stringify(again.body).slice(0, 260));
      expect(Boolean((again.body as any)?.allowed), '批准之后同一次调用仍然被拦：' + JSON.stringify(again.body).slice(0, 200)).toBe(true);
    });

    await rec.phase('db', '审批决策真的落库（app.db.tool_audit_log，session 标记 ai-write-permission）', async () => {
      const started = Date.now();
      let rows: any[] = [];
      while (Date.now() - started < 20_000) {
        rows = query(APP_DB, 'SELECT COUNT(*) AS c FROM tool_audit_log WHERE session_id = ?', ['ai-write-permission']);
        if (Number(rows[0]?.c || 0) > 0) break;
        await page.waitForTimeout(400);
      }
      expect(Number(rows[0]?.c || 0), 'tool_audit_log 里没有本次审批审计行').toBeGreaterThan(0);
      rec.note('tool_audit_log 审计行数：' + rows[0].c);
    });

    await rec.phase('reload', '再开一张票据 → 拒绝 ⇒ 同一次调用复查仍被拦住', async () => {
      await page.reload();
      await openGlobalPanel(page);
      const second = await authorize();
      rec.note('第二次开票：' + JSON.stringify(second.body).slice(0, 240));
      const card = page.locator('[data-testid="ai-write-approval-card"], [data-testid="ai-write-approval-pending-item"]').first();
      await expect(card, '第二次越界写没有拉起审批卡').toBeVisible({ timeout: PANEL_TIMEOUT });
      const deny = page.getByRole('button', { name: /拒绝|不允许/ }).first();
      await expect(deny, '审批卡上没有「拒绝」按钮').toBeVisible({ timeout: 20_000 });
      const [resp] = await Promise.all([
        page.waitForResponse((r) => /\/agent\/write-permission\/tickets\/[^/]+\/deny/.test(r.url()), { timeout: 30_000 }),
        deny.click(),
      ]);
      expect(resp.ok(), '拒绝接口返回 HTTP ' + resp.status()).toBeTruthy();
      const afterDeny = await authorize();
      rec.note('拒绝后重试 authorize：' + JSON.stringify(afterDeny.body).slice(0, 260));
      expect(Boolean((afterDeny.body as any)?.allowed), '拒绝了却仍然放行：' + JSON.stringify(afterDeny.body).slice(0, 200)).toBe(false);
    });
  } finally {
    // 档位是全局设置，必须还原：不还原会污染同一轮里后面的用例
    if (originalMode) {
      const back = await apiPost(request, '/api/settings/ai-write-permission', { mode: originalMode });
      rec.note('还原档位：' + originalMode + ' → HTTP ' + back.status);
    }
    // 清理可能遗留的 pending 票据，避免弹窗遮挡后续用例（如 L9 封面点击）
    try {
      const pending = await apiGet(request, '/api/agent/write-permission/pending');
      const items = Array.isArray((pending.body as any)?.data?.items)
        ? (pending.body as any).data.items
        : Array.isArray((pending.body as any)?.data)
        ? (pending.body as any).data
        : [];
      for (const item of items) {
        const tid = item.ticket_id || item.id;
        if (tid) {
          await apiPost(request, '/api/agent/write-permission/tickets/' + tid + '/deny', {}).catch(() => {});
        }
      }
    } catch {
      /* 忽略清理异常 */
    }
  }
});