/**
 * @vitest-environment jsdom
 *
 * T-257 · 审计栏「界面显示的和实际做的不一致」
 *
 * 后端 /api/ai-caps/audit 返回顶层 audit，且 client 拦截器已 return response.data；
 * 旧代码再从 resp.data.logs 里取 ⇒ 永远空 ⇒ 界面一直「暂无记录 (0)」。
 * 另外「读不到」被塌成「没有记录」也是不诚实的。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { WorkbenchConsole, pickAuditRecords } from '../WorkbenchConsole';
import { useWorkbenchConsoleStore } from '../../../stores/useWorkbenchConsoleStore';

const auditState = vi.hoisted(() => ({ mode: 'ok' as 'ok' | 'fail', rows: [] as any[] }));

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      if (url === '/ai-caps/audit') {
        if (auditState.mode === 'fail') throw new Error('500 /api/ai-caps/audit exploded: HTTPError');
        return { success: true, audit: auditState.rows, count: auditState.rows.length };
      }
      if (url === '/mcp/servers') return { servers: [] };
      if (url === '/mcp/tools') return { data: { tools: [] } };
      return { success: true, allow_terminal: true, active_processes: [], events: [] };
    }),
    post: vi.fn(async () => ({ success: true, data: {} })),
    delete: vi.fn(async () => ({ success: true })),
  },
}));

const SRC = readFileSync(resolve(__dirname, '../WorkbenchConsole.tsx'), 'utf-8');

const ROWS = [
  { id: 'a1', timestamp: '2026-10-26 10:00:00', action: 'publish', user: 'author', detail: '发布 v3' },
  { id: 'a2', timestamp: '2026-10-26 10:01:00', action: 'rollback', user: 'author', detail: '回滚 v2' },
  { id: 'a3', timestamp: '2026-10-26 10:02:00', action: 'create_version', user: 'author', detail: '新建草稿' },
];

function openAuditTab() {
  useWorkbenchConsoleStore.setState({
    isOpen: true,
    activeTab: 'audit',
    allowTerminal: true,
    isRunning: false,
    terminalLines: [],
    commandHistory: [],
    historyIndex: -1,
    activeProcesses: [],
  });
  render(<MemoryRouter><WorkbenchConsole /></MemoryRouter>);
}

async function showPromptAuditList() {
  fireEvent.click(await screen.findByRole('button', { name: /Prompt 注册表审计/ }));
}

describe('T-257 · 审计栏按真实响应字段渲染', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auditState.mode = 'ok';
    auditState.rows = ROWS;
  });

  it('a-1 后端返回 {audit:[3 条]} ⇒ 渲染出 3 条（不是 0 条）', async () => {
    openAuditTab();
    await showPromptAuditList();
    await waitFor(() => {
      expect(screen.getByText('发布 v3')).toBeInTheDocument();
    });
    expect(screen.getByText('回滚 v2')).toBeInTheDocument();
    expect(screen.getByText('新建草稿')).toBeInTheDocument();
    // 计数按钮显示真实条数
    expect(screen.getByRole('button', { name: /Prompt 注册表审计 \(3\)/ })).toBeInTheDocument();
    // 有数据时不许出现「暂无记录」
    expect(screen.queryByText('暂无审计记录。')).not.toBeInTheDocument();
    expect(screen.queryByTestId('audit-empty')).not.toBeInTheDocument();
  });

  it('a-2 后端返回空数组 ⇒ 「暂无记录」', async () => {
    auditState.rows = [];
    openAuditTab();
    await showPromptAuditList();
    await waitFor(() => {
      expect(screen.getByTestId('audit-empty')).toBeInTheDocument();
    });
    expect(screen.getByText('暂无审计记录。')).toBeInTheDocument();
    expect(screen.queryByText(/没读到审计记录/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Prompt 注册表审计 \(0\)/ })).toBeInTheDocument();
  });

  it('a-3 请求失败 ⇒ 「读不到」，而不是「暂无记录」', async () => {
    auditState.mode = 'fail';
    openAuditTab();
    await showPromptAuditList();
    await waitFor(() => {
      expect(screen.getByTestId('audit-unreadable')).toBeInTheDocument();
    });
    expect(screen.getByText('这次没读到审计记录，稍后再试一次。')).toBeInTheDocument();
    // 关键：不许把「读不到」说成「没有」
    expect(screen.queryByText('暂无审计记录。')).not.toBeInTheDocument();
    expect(screen.queryByTestId('audit-empty')).not.toBeInTheDocument();
    // 失败文案不回显端点/内部码
    const body = document.body.textContent || '';
    for (const leak of ['/api/ai-caps/audit', 'HTTPError', '500', 'exploded']) {
      expect(body).not.toContain(leak);
    }
  });

  it('a-4 真实后端字段（created_at/actor）照实渲染，不编造操作者', async () => {
    // 实测 /api/ai-caps/audit 返回：{id, prompt_id, action, actor, detail, created_at}
    auditState.rows = [
      { id: 206, prompt_id: 'adapt', action: 'rollback', actor: 'e2e-t048', detail: '以 v11 恢复 v9 并发布', created_at: '2026-10-31T04:52:33' },
    ];
    openAuditTab();
    await showPromptAuditList();
    await waitFor(() => {
      expect(screen.getByText('以 v11 恢复 v9 并发布')).toBeInTheDocument();
    });
    expect(screen.getByText('[2026-10-31T04:52:33]')).toBeInTheDocument();
    expect(screen.getByText('操作者: e2e-t048')).toBeInTheDocument();
    // 不许编造操作者
    expect(screen.queryByText(/操作者: author/)).not.toBeInTheDocument();
    expect(screen.queryByText('[undefined]')).not.toBeInTheDocument();
  });

  it('b 源码不再从已剥壳的数据里再取 .data/.logs', () => {
    // 旧写法（永远取到 undefined）
    expect(SRC).not.toMatch(/resp\?\.data\?\.logs/);
    expect(SRC).not.toMatch(/resp\?\.data\?\.audit_logs/);
    // 审计取数必须走单一出口
    expect(SRC).toContain('pickAuditRecords(resp)');
    // 顶层 audit 必须是首选键
    expect(SRC).toMatch(/body\?\.audit \?\?/);
    // 不许编造操作者 / 结论
    expect(SRC).not.toContain("item.user || 'author'");
    expect(SRC).not.toContain("'操作成功执行'");
  });

  it('d 不支持负向约束时有中性说法可用（不许假装用了）', async () => {
    const copy = await import('../../../design-system/copy/plainCopy');
    expect(copy.CONSOLE_AUDIT_EMPTY).toBe('暂无审计记录。');
    expect(copy.CONSOLE_AUDIT_UNREADABLE).toBe('这次没读到审计记录，稍后再试一次。');
    expect(copy.COVER_NEGATIVE_UNSUPPORTED).toBe('该模型不支持负向约束');
    // 中性：不出现端点/内部码/框架名
    for (const s of [copy.CONSOLE_AUDIT_UNREADABLE, copy.COVER_NEGATIVE_UNSUPPORTED]) {
      expect(s).not.toMatch(/api|http|500|agnes|error/i);
    }
  });

  it('b-2 pickAuditRecords 兼容顶层 audit / 旧信封 / 裸数组，且不会把 JSON 本体当成数组', () => {
    expect(pickAuditRecords({ success: true, audit: ROWS, count: 3 })).toHaveLength(3);
    expect(pickAuditRecords({ data: { audit: ROWS } })).toHaveLength(3);
    expect(pickAuditRecords({ data: { logs: ROWS } })).toHaveLength(3);
    expect(pickAuditRecords(ROWS)).toHaveLength(3);
    expect(pickAuditRecords({ success: true, audit: [], count: 0 })).toEqual([]);
    // 信封本身不是数组：旧代码会把整个 body 当 list
    expect(pickAuditRecords({ success: true, count: 0 })).toEqual([]);
    expect(pickAuditRecords(null)).toEqual([]);
  });
});
