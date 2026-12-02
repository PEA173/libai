// @vitest-environment jsdom
/**
 * T-471：审批卡按用户裁定落位 —— 面板展开时在面板里，面板收起时用通知弹窗。
 *
 * 用户原话：「全局ai面板展开时放在面板中，面板收起时用通知弹窗」。
 * 铁律：**同一张工单同一时刻只出现在一处**（面板里有了，弹窗就得消失）。
 *
 * a. 面板开 + 有工单 ⇒ 卡片插在面板输入区上方，且没有通知弹窗（互斥）
 * b. 面板关 + 有工单 ⇒ 出现通知弹窗（标题/工具名/路径/两个按钮），且不抢焦点
 * c. 点允许 / 点拒绝 ⇒ 调现有裁决接口 + 弹窗消失 + 一句回执
 * d. 两条工单 ⇒ 只显示 1 张 + 「还有 1 条待确认」；处理完第一条自动切到第二条
 * e. 面板从关到开 ⇒ 弹窗关闭、卡片改在面板内（同一工单只在一处）
 * f. 手动收起 ≠ 拒绝：弹窗消失但后台工单仍在
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, act, fireEvent, waitFor } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
  },
}));

import ApprovalHost from '../ApprovalHost';
import type { AIWriteTicket } from '../AIWriteApprovalCard';

const TARGET = 'backend/data/novel/第一章.md';

const ticket = (id: string, over: Partial<AIWriteTicket> = {}): AIWriteTicket => ({
  ticket_id: id,
  tool: 'write',
  tool_label: 'write: file_path: ' + TARGET,
  summary: ['file_path: ' + TARGET],
  target_path: TARGET,
  status: 'pending',
  status_text: '等你确认',
  created_at: 1,
  expires_at: 301,
  action_kind: 'write',
  command: '',
  cwd: null,
  target_exists: false,
  touches_outside_workspace: false,
  arguments: { file_path: TARGET, content: '第一行' },
  arguments_truncated: false,
  arguments_original_length: 60,
  expires_in_s: 300,
  ...over,
});

const pendingBody = (items: AIWriteTicket[]) => ({ data: { data: { items } } });
const emptyBody = { data: { data: { items: [] } } };

/** 挂一块「AI 面板壳 + 输入区」：open=false 时模仿真实收起（壳推到视口外，DOM 还在） */
function mountShell(open: boolean): { shell: HTMLElement; drop: () => void } {
  const shell = document.createElement('aside');
  shell.setAttribute('data-ai-assistant-shell', '1');
  shell.setAttribute('data-open', open ? 'true' : 'false');
  const composer = document.createElement('div');
  composer.setAttribute('data-ai-region', 'composer');
  shell.appendChild(composer);
  document.body.appendChild(shell);
  return { shell, drop: () => shell.remove() };
}

const flush = async () => { await act(async () => { await Promise.resolve(); }); };

beforeEach(() => {
  getMock.mockReset();
  postMock.mockReset();
  document.body.innerHTML = '';
});

afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
});

/* ───────────────────── a. 面板开 ⇒ 卡片在面板内，没有弹窗 ───────────────────── */
describe('a. 面板展开时：卡片在面板里，不额外弹通知', () => {
  it('卡片 portal 到输入区上方的 dock，通知弹窗一个都没有', async () => {
    mountShell(true);
    getMock.mockResolvedValue(pendingBody([ticket('wt-a')]));

    render(<App><ApprovalHost /></App>);
    await flush();

    const card = await screen.findByTestId('ai-write-approval-card');
    expect(card).toBeInTheDocument();
    const dock = card.closest('[data-testid="ai-write-approval-dock"]');
    expect(dock).not.toBeNull();
    expect(dock?.getAttribute('data-placement')).toBe('above-composer');
    expect(screen.queryByTestId('ai-write-approval-notice')).toBeNull();
  });
});

/* ───────────────────── b. 面板收起 ⇒ 通知弹窗 ───────────────────── */
describe('b. 面板收起时：通知弹窗承接同一张工单', () => {
  it('弹窗给出标题 / 工具名 / 目标路径 / 拒绝-允许两个按钮，且不抢焦点', async () => {
    mountShell(false);
    getMock.mockResolvedValue(pendingBody([ticket('wt-b')]));
    const focusBefore = document.activeElement;

    render(<App><ApprovalHost /></App>);
    await flush();

    const notice = await screen.findByTestId('ai-write-approval-notice');
    expect(notice).toBeInTheDocument();
    expect(screen.getByTestId('ai-write-approval-notice-title')).toHaveTextContent('AI 想修改文件');
    expect(screen.getByTestId('ai-write-approval-notice-tool')).toHaveTextContent('write');
    expect(screen.getByTestId('ai-write-approval-notice-target')).toHaveTextContent(TARGET);
    expect(screen.getByTestId('ai-write-approval-notice-deny')).toBeInTheDocument();
    expect(screen.getByTestId('ai-write-approval-notice-allow')).toBeInTheDocument();
    /* 面板里那份卡片不许同时出现 */
    expect(screen.queryByTestId('ai-write-approval-card')).toBeNull();
    /* 不打断用户：焦点没被弹窗抢走 */
    expect(document.activeElement).toBe(focusBefore);
    /* z 序走 DS_Z.topmost（2100 家族），不写裸数字 */
    expect(notice.style.zIndex).toBe('2100');
  });
});

/* ───────────────────── c. 允许 / 拒绝 ───────────────────── */
describe('c. 点允许 / 点拒绝：调接口 + 弹窗消失 + 一句回执', () => {
  it('允许 ⇒ POST .../approve，弹窗消失，回执「已允许」', async () => {
    mountShell(false);
    let handled = false;
    getMock.mockImplementation(async () => (handled ? emptyBody : pendingBody([ticket('wt-c')])));
    postMock.mockImplementation(async () => { handled = true; return { data: { success: true } }; });

    render(<App><ApprovalHost /></App>);
    await flush();

    fireEvent.click(await screen.findByTestId('ai-write-approval-notice-allow'));

    await waitFor(() => expect(postMock).toHaveBeenCalledTimes(1));
    expect(postMock.mock.calls[0][0]).toBe('/agent/write-permission/tickets/wt-c/approve');
    expect(await screen.findByText('已允许，AI 重试这一步时会执行')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('ai-write-approval-notice')).toBeNull());
  });

  it('拒绝 ⇒ POST .../deny，弹窗消失，回执「已拒绝」', async () => {
    mountShell(false);
    let handled = false;
    getMock.mockImplementation(async () => (handled ? emptyBody : pendingBody([ticket('wt-d')])));
    postMock.mockImplementation(async () => { handled = true; return { data: { success: true } }; });

    render(<App><ApprovalHost /></App>);
    await flush();

    fireEvent.click(await screen.findByTestId('ai-write-approval-notice-deny'));

    await waitFor(() => expect(postMock).toHaveBeenCalledTimes(1));
    expect(postMock.mock.calls[0][0]).toBe('/agent/write-permission/tickets/wt-d/deny');
    expect(await screen.findByText('已拒绝，这一步不会执行')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('ai-write-approval-notice')).toBeNull());
  });
});

/* ───────────────────── d. 多条工单 ───────────────────── */
describe('d. 两条工单：只显示 1 张 + 「还有 1 条」，处理后自动切下一条', () => {
  it('一次只画一张，处理完第一条自动换成第二条', async () => {
    mountShell(false);
    let items: AIWriteTicket[] = [ticket('wt-1'), ticket('wt-2')];
    getMock.mockImplementation(async () => pendingBody(items));
    postMock.mockImplementation(async () => {
      items = items.filter((item) => item.ticket_id !== 'wt-1');
      return { data: { success: true } };
    });

    render(<App><ApprovalHost /></App>);
    await flush();

    const first = await screen.findByTestId('ai-write-approval-notice');
    expect(first).toHaveAttribute('data-ticket-id', 'wt-1');
    expect(screen.getAllByTestId('ai-write-approval-notice')).toHaveLength(1);
    expect(screen.getByTestId('ai-write-approval-notice-more')).toHaveTextContent('还有 1 条待确认');

    fireEvent.click(screen.getByTestId('ai-write-approval-notice-allow'));

    await waitFor(() => {
      const next = screen.getByTestId('ai-write-approval-notice');
      expect(next).toHaveAttribute('data-ticket-id', 'wt-2');
    });
    expect(screen.getAllByTestId('ai-write-approval-notice')).toHaveLength(1);
    expect(screen.queryByTestId('ai-write-approval-notice-more')).toBeNull();
  });
});

/* ───────────────────── e. 面板从关到开 ───────────────────── */
describe('e. 面板从关到开：弹窗关闭，卡片改在面板内（同一工单只在一处）', () => {
  it('data-open 变 true 之后，通知弹窗消失、卡片出现在 dock 里', async () => {
    const { shell } = mountShell(false);
    getMock.mockResolvedValue(pendingBody([ticket('wt-e')]));

    render(<App><ApprovalHost /></App>);
    await flush();
    expect(await screen.findByTestId('ai-write-approval-notice')).toBeInTheDocument();

    act(() => { shell.setAttribute('data-open', 'true'); });

    await screen.findByTestId('ai-write-approval-card');
    /* 面板宿主首帧还没拿到 anchor / dock，卡片会先闪一帧浮动层 —— 等它落进 dock 再断言 */
    await waitFor(() => {
      const card = screen.getByTestId('ai-write-approval-card');
      expect(card.closest('[data-testid="ai-write-approval-dock"]')).not.toBeNull();
    });
    expect(screen.queryByTestId('ai-write-approval-notice')).toBeNull();
    /* 同一张工单只在一处：全文档只有一张卡片，没有第二份 */
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
    expect(screen.getAllByText(TARGET)).toHaveLength(1);
  });
});

/* ───────────────────── f. 手动收起 ≠ 拒绝 ───────────────────── */
describe('f. 手动收起：弹窗消失，工单不进裁决状态', () => {
  it('点 × 之后弹窗消失，但没有发出任何裁决请求', async () => {
    mountShell(false);
    getMock.mockResolvedValue(pendingBody([ticket('wt-f')]));

    render(<App><ApprovalHost /></App>);
    await flush();

    fireEvent.click(await screen.findByTestId('ai-write-approval-notice-dismiss'));

    await waitFor(() => expect(screen.queryByTestId('ai-write-approval-notice')).toBeNull());
    expect(postMock).not.toHaveBeenCalled();
  });
});
