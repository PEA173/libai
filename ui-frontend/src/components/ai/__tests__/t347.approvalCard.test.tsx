// @vitest-environment jsdom
/**
 * T-347：确认卡片重做 —— 「能看清要干什么」才算合格。
 *
 * a. 四种场景标题正确（参数化 ×4）
 * b. 命令场景给出完整命令原文（长命令可展开看全，复制的是全文）
 * c. 写文件场景显示目标路径与变更规模
 * d. 风险提示按场景出现，文案来自 plainCopy
 * e. 「只这一次」与「以后都允许」两行说明都在按钮上方
 * f. 「以后都允许」必须先过二次确认
 * g. 「查看原始参数」默认收起、点开显示 JSON
 * h. 键盘（T-393 起按本体）：焦点在卡上时 Enter = 允许、Esc = 拒绝；焦点不在卡上时 Enter 不生效
 * i. 无障碍：role="alertdialog"、出现时不抢焦点（安全缓冲的前提）、Esc = 拒绝
 * j. 位置：卡片贴在输入区上方（dock 是输入区的前一个兄弟）、屏上只留当前一张 + 「还有 N 条」
 *    （C-5：点开是清单，点某条它变当前卡）、收起后布局复原
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import {
  AI_WRITE_CARD_SCOPE_ONCE,
  AI_WRITE_CARD_SCOPE_TOOL,
  AI_WRITE_CARD_TITLE_COMMAND,
  AI_WRITE_CARD_TITLE_DELETE,
  AI_WRITE_CARD_TITLE_OTHER,
  AI_WRITE_CARD_TITLE_WRITE,
  AI_WRITE_CARD_CHANGE_CREATE,
  AI_WRITE_CARD_CHANGE_DELETE,
  AI_WRITE_CARD_CHANGE_UPDATE,
  AI_WRITE_RISK_COMMAND,
  AI_WRITE_RISK_DELETE,
  AI_WRITE_RISK_OUTSIDE,
  AI_WRITE_RISK_WRITE,
  aiWriteAllowToolQuestion,
  aiWritePendingMore,
} from '../../../design-system/copy/plainCopy';
import {
  AIWriteApprovalCard,
  COMMAND_FOLD_CHARS,
  type AIWriteTicket,
} from '../AIWriteApprovalCard';
import { AIWriteApprovalStack } from '../AIWriteApprovalHost';

const LONG_COMMAND = 'git status --short && ' + Array.from({ length: 60 }, (_, i) => 'echo 第' + i + '步').join(' && ');

const commandTicket = (): AIWriteTicket => ({
  ticket_id: 'wt-cmd',
  tool: 'bash',
  tool_label: 'bash: command: ' + LONG_COMMAND,
  summary: ['command: ' + LONG_COMMAND.slice(0, 100)],
  target_path: '',
  status: 'pending',
  status_text: '等你确认',
  created_at: 1,
  expires_at: 301,
  action_kind: 'command',
  command: LONG_COMMAND,
  cwd: 'G:/workspace/novel',
  target_exists: null,
  touches_outside_workspace: false,
  arguments: { command: LONG_COMMAND, cwd: 'G:/workspace/novel' },
  arguments_truncated: false,
  arguments_original_length: LONG_COMMAND.length + 40,
  expires_in_s: 300,
});

const writeTicket = (): AIWriteTicket => ({
  ticket_id: 'wt-write',
  tool: 'write',
  tool_label: 'write: file_path: backend/data/novel/第一章.md',
  summary: ['file_path: backend/data/novel/第一章.md', 'content: 开头两句'],
  target_path: 'backend/data/novel/第一章.md',
  status: 'pending',
  status_text: '等你确认',
  created_at: 1,
  expires_at: 301,
  action_kind: 'write',
  command: '',
  cwd: null,
  target_exists: false,
  touches_outside_workspace: false,
  arguments: {
    file_path: 'backend/data/novel/第一章.md',
    content: '第一行开头\n第二行\n第三行\n第四行（不该出现在前 3 行里）',
  },
  arguments_truncated: false,
  arguments_original_length: 180,
  expires_in_s: 300,
});

const deleteTicket = (): AIWriteTicket => ({
  ...writeTicket(),
  ticket_id: 'wt-del',
  tool: 'unlink',
  action_kind: 'delete',
  target_exists: true,
});

const otherTicket = (): AIWriteTicket => ({
  ...writeTicket(),
  ticket_id: 'wt-other',
  tool: 'some_future_tool',
  action_kind: 'other',
  summary: ['novel_id: 3'],
  target_path: '',
});

const noop = () => {};

const renderCard = (ticket: AIWriteTicket, props: Record<string, unknown> = {}) =>
  render(
    <AIWriteApprovalCard
      ticket={ticket}
      onAllow={noop}
      onDeny={noop}
      onAllowTool={noop}
      {...props}
    />,
  );

let writeText: ReturnType<typeof vi.fn>;

beforeEach(() => {
  writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  });
});

afterEach(() => cleanup());

// a. 四种场景标题
describe('a. 标题按动作类型分叉', () => {
  it.each([
    ['command', commandTicket(), AI_WRITE_CARD_TITLE_COMMAND],
    ['write', writeTicket(), AI_WRITE_CARD_TITLE_WRITE],
    ['delete', deleteTicket(), AI_WRITE_CARD_TITLE_DELETE],
    ['other', otherTicket(), AI_WRITE_CARD_TITLE_OTHER],
  ])('%s 场景的标题就是它自己的动作', (_kind, ticket, expected) => {
    renderCard(ticket as AIWriteTicket);
    const title = screen.getByTestId('ai-write-approval-title');
    expect(title.textContent).toBe(expected);
    expect(screen.getByTestId('ai-write-approval-card').getAttribute('data-action')).toBe(_kind);
  });

  it('旧后端没给 action_kind 时按工具名认（bash → 命令）', () => {
    const legacy = { ...commandTicket() } as AIWriteTicket;
    delete legacy.action_kind;
    renderCard(legacy);
    expect(screen.getByTestId('ai-write-approval-title').textContent).toBe(AI_WRITE_CARD_TITLE_COMMAND);
  });
});

// b. 命令原文
describe('b. 命令场景显示完整命令原文', () => {
  it('长命令先折起，点「展开全部」能看到一个字都不少的全文', () => {
    renderCard(commandTicket());
    const block = screen.getByTestId('ai-write-command-text');
    expect(LONG_COMMAND.length).toBeGreaterThan(COMMAND_FOLD_CHARS);
    expect(block.textContent).toHaveLength(COMMAND_FOLD_CHARS + 1);
    expect(block.textContent?.endsWith('…')).toBe(true);

    fireEvent.click(screen.getByTestId('ai-write-command-expand'));
    expect(screen.getByTestId('ai-write-command-text').textContent).toBe(LONG_COMMAND);
  });

  it('复制拿到的是全文，不是折起后的那一段', async () => {
    renderCard(commandTicket());
    fireEvent.click(screen.getByTestId('ai-write-command-copy'));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(LONG_COMMAND));
    expect(await screen.findByText('已复制')).toBeInTheDocument();
  });

  it('短命令一次显示完整，工作目录跟着显示', () => {
    const ticket = { ...commandTicket(), command: 'git log --oneline -5' };
    renderCard(ticket);
    expect(screen.getByTestId('ai-write-command-text').textContent).toBe('git log --oneline -5');
    expect(screen.getByTestId('ai-write-cwd').textContent).toContain('G:/workspace/novel');
    expect(screen.queryByTestId('ai-write-command-expand')).toBeNull();
  });

  it('没有工作目录就直说没提供，不编一个出来', () => {
    renderCard({ ...commandTicket(), cwd: null });
    expect(screen.getByTestId('ai-write-cwd').textContent).toContain('未提供');
  });
});

// c. 写文件：路径 + 变更规模
describe('c. 写文件场景显示目标路径与变更规模', () => {
  it('目标路径逐字显示，变更规模是「新增」', () => {
    renderCard(writeTicket());
    expect(screen.getByTestId('ai-write-target').textContent).toBe('backend/data/novel/第一章.md');
    expect(screen.getByTestId('ai-write-change').textContent).toBe(AI_WRITE_CARD_CHANGE_CREATE);
  });

  it('目标已存在 ⇒ 「修改」；删除场景 ⇒ 「删除」', () => {
    renderCard({ ...writeTicket(), target_exists: true });
    expect(screen.getByTestId('ai-write-change').textContent).toBe(AI_WRITE_CARD_CHANGE_UPDATE);
    cleanup();
    renderCard(deleteTicket());
    expect(screen.getByTestId('ai-write-change').textContent).toBe(AI_WRITE_CARD_CHANGE_DELETE);
  });

  it('没有 diff 时显示内容前 3 行（第 4 行不出现）', () => {
    renderCard(writeTicket());
    const preview = screen.getByTestId('ai-write-content-preview').textContent || '';
    expect(preview).toContain('第一行开头');
    expect(preview).toContain('第三行');
    expect(preview).not.toContain('第四行');
  });

  it('有前后文本就显示改前 / 改后', () => {
    renderCard({
      ...writeTicket(),
      tool: 'edit',
      action_kind: 'edit',
      arguments: { file_path: 'a.md', old_string: '旧的第一行\n旧的第二行', new_string: '新的第一行' },
    });
    const preview = screen.getByTestId('ai-write-content-preview').textContent || '';
    expect(preview).toContain('改前');
    expect(preview).toContain('旧的第一行');
    expect(preview).toContain('改后');
    expect(preview).toContain('新的第一行');
  });
});

// d. 风险
describe('d. 风险提示按场景出现且文案来自 plainCopy', () => {
  it.each([
    ['command', commandTicket(), AI_WRITE_RISK_COMMAND],
    ['write', writeTicket(), AI_WRITE_RISK_WRITE],
    ['delete', deleteTicket(), AI_WRITE_RISK_DELETE],
  ])('%s 场景的风险是它自己那一句', (_kind, ticket, expected) => {
    renderCard(ticket as AIWriteTicket);
    expect(screen.getByTestId('ai-write-risk').textContent).toContain(expected);
  });

  it('越界路径的风险优先显示「会写入工作区之外的路径」', () => {
    renderCard({ ...writeTicket(), touches_outside_workspace: true });
    const risk = screen.getByTestId('ai-write-risk');
    expect(risk.textContent).toContain(AI_WRITE_RISK_OUTSIDE);
    expect(risk.getAttribute('data-danger')).toBe('true');
  });
});

// e/f. 生效范围与二次确认
describe('e/f. 生效范围与「以后都允许」', () => {
  it('「只这一次」与「以后都允许」两行说明都在按钮上方', () => {
    renderCard(writeTicket());
    expect(screen.getByTestId('ai-write-scope-once').textContent).toContain(AI_WRITE_CARD_SCOPE_ONCE);
    expect(screen.getByTestId('ai-write-scope-tool').textContent).toContain(AI_WRITE_CARD_SCOPE_TOOL);
    const card = screen.getByTestId('ai-write-approval-card');
    const order = Array.from(card.querySelectorAll('[data-testid]')).map((el) => el.getAttribute('data-testid'));
    expect(order.indexOf('ai-write-scope-once')).toBeLessThan(order.indexOf('ai-write-allow'));
    expect(order.indexOf('ai-write-scope-tool')).toBeLessThan(order.indexOf('ai-write-allow'));
  });

  it('「以后都允许」先弹确认，确认之后才真的调接口', async () => {
    const onAllowTool = vi.fn();
    renderCard(writeTicket(), { onAllowTool });
    expect(screen.queryByTestId('ai-write-allow-tool-confirm-box')).toBeNull();

    fireEvent.click(screen.getByTestId('ai-write-allow-tool'));
    expect(onAllowTool).not.toHaveBeenCalled();
    const box = screen.getByTestId('ai-write-allow-tool-confirm-box');
    expect(box.textContent).toContain(aiWriteAllowToolQuestion('write'));

    fireEvent.click(screen.getByTestId('ai-write-allow-tool-confirm'));
    await waitFor(() => expect(onAllowTool).toHaveBeenCalledWith('wt-write', 'write'));
  });

  it('确认框里点取消 ⇒ 什么都不发生', () => {
    const onAllowTool = vi.fn();
    renderCard(writeTicket(), { onAllowTool });
    fireEvent.click(screen.getByTestId('ai-write-allow-tool'));
    fireEvent.click(screen.getByTestId('ai-write-allow-tool-cancel'));
    expect(onAllowTool).not.toHaveBeenCalled();
    expect(screen.queryByTestId('ai-write-allow-tool-confirm-box')).toBeNull();
  });

  it('拒绝可以带一句可选原因（不填也能拒）', () => {
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onDeny });
    fireEvent.change(screen.getByTestId('ai-write-deny-reason'), { target: { value: '改错了' } });
    fireEvent.click(screen.getByTestId('ai-write-deny'));
    expect(onDeny).toHaveBeenCalledWith('wt-write', '改错了');
  });
});

// g. 原始参数
describe('g. 原始参数默认收起', () => {
  it('默认看不到 JSON，点开才有', () => {
    renderCard(commandTicket());
    expect(screen.queryByTestId('ai-write-raw-json')).toBeNull();
    fireEvent.click(screen.getByTestId('ai-write-raw-toggle'));
    const raw = screen.getByTestId('ai-write-raw-json').textContent || '';
    expect(raw).toContain('"command"');
    expect(raw).toContain('git status');
  });

  it('后端截断过长内容时明确告知，不静默', () => {
    renderCard({ ...writeTicket(), arguments_truncated: true });
    expect(screen.getByTestId('ai-write-truncated-notice').textContent).toContain('已截断');
  });
});

// h/i. 键盘与无障碍（T-393：按本体改成 Enter=允许 / Esc=拒绝，并补安全缓冲）
describe('h/i. 键盘约定与无障碍', () => {
  it('卡片是 alertdialog；出现时不抢焦点（安全缓冲的前提）', () => {
    renderCard(writeTicket());
    const card = screen.getByTestId('ai-write-approval-card');
    expect(card.getAttribute('role')).toBe('alertdialog');
    expect(card.getAttribute('aria-labelledby')).toBeTruthy();
    expect(document.activeElement).not.toBe(screen.getByTestId('ai-write-allow'));
  });

  it('焦点在卡上：Enter = 允许（T-393 按本体改，旧的「Enter=拒绝」已作废）', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onAllow, onDeny });
    const card = screen.getByTestId('ai-write-approval-card');
    act(() => { card.focus(); });
    fireEvent.keyDown(card, { key: 'Enter' });
    expect(onAllow).toHaveBeenCalledWith('wt-write');
    expect(onDeny).not.toHaveBeenCalled();
  });

  it('焦点不在卡上：Enter 什么也不做（不许「刚冒出来就误按放行」）', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onAllow, onDeny });
    fireEvent.keyDown(document, { key: 'Enter' });
    expect(onAllow).not.toHaveBeenCalled();
    expect(onDeny).not.toHaveBeenCalled();
  });

  it('Ctrl+Enter 不再有「允许」语义（已移除，不留第二条捷径）', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onAllow, onDeny });
    const card = screen.getByTestId('ai-write-approval-card');
    act(() => { card.focus(); });
    fireEvent.keyDown(card, { key: 'Enter', ctrlKey: true });
    expect(onAllow).not.toHaveBeenCalled();
    expect(onDeny).not.toHaveBeenCalled();
  });

  it('Esc = 拒绝', () => {
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onDeny });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onDeny).toHaveBeenCalledWith('wt-write', undefined);
  });

  it('原因输入框里的 Enter 不抢（那是换行）', () => {
    const onDeny = vi.fn();
    renderCard(writeTicket(), { onDeny });
    fireEvent.keyDown(screen.getByTestId('ai-write-deny-reason'), { key: 'Enter' });
    expect(onDeny).not.toHaveBeenCalled();
  });
});

// j. 位置：贴在输入区上方 / 最多两张 / 收起复原
describe('j. 卡片贴在输入区上方，不盖输入框', () => {
  const mountShell = () => {
    const shell = document.createElement('div');
    shell.id = 't347-shell';
    const conversation = document.createElement('div');
    conversation.setAttribute('data-testid', 'conversation');
    const composer = document.createElement('div');
    composer.setAttribute('data-ai-region', 'composer');
    composer.setAttribute('data-testid', 'composer');
    shell.appendChild(conversation);
    shell.appendChild(composer);
    document.body.appendChild(shell);
    return composer;
  };

  afterEach(() => {
    document.getElementById('t347-shell')?.remove();
  });

  const stack = (tickets: AIWriteTicket[]) => (
    <AIWriteApprovalStack tickets={tickets} onAllow={noop} onDeny={noop} onAllowTool={noop} />
  );

  it('dock 插在输入区前一个兄弟位置：卡片在 DOM 顺序上就在输入框上方', async () => {
    const composer = mountShell();
    render(stack([commandTicket()]));

    const dock = await waitFor(() => {
      const el = document.querySelector('[data-testid="ai-write-approval-dock"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(dock.getAttribute('data-placement')).toBe('above-composer');
    expect(dock.nextElementSibling).toBe(composer);
    expect(composer.previousElementSibling).toBe(dock);
    expect(dock.querySelector('[data-testid="ai-write-approval-card"]')).not.toBeNull();
    // 卡片不在对话区里 ⇒ 不可能盖住最新一条消息
    const conversation = document.querySelector('[data-testid="conversation"]') as HTMLElement;
    expect(conversation.contains(dock)).toBe(false);
  });

  it('只铺当前一张，其余收进「还有 N 条」（点开是清单，不是卡片）', async () => {
    mountShell();
    render(stack([commandTicket(), writeTicket(), deleteTicket()]));
    const dock = await waitFor(() => {
      const el = document.querySelector('[data-testid="ai-write-approval-dock"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    expect(dock.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
    const more = await screen.findByTestId('ai-write-approval-more');
    expect(more.textContent).toBe(aiWritePendingMore(2));

    fireEvent.click(more);
    // C-5：展开的是清单（两条），卡片仍然只有当前那一张 —— 不靠堆卡片
    expect(screen.getByTestId('ai-write-approval-pending-list')).toBeInTheDocument();
    expect(screen.getAllByTestId('ai-write-approval-pending-item')).toHaveLength(2);
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);

    // 再点一次收起，回到「只显示当前」
    fireEvent.click(more);
    expect(screen.queryByTestId('ai-write-approval-pending-list')).toBeNull();
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
  });

  it('只有一张时没有「还有 N 条」', async () => {
    mountShell();
    render(stack([commandTicket()]));
    await waitFor(() => expect(document.querySelector('[data-testid="ai-write-approval-dock"]')).not.toBeNull());
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
    expect(screen.queryByTestId('ai-write-approval-more')).toBeNull();
  });

  it('两张同时存在：一张当前卡 + 「还有 1 条」', async () => {
    mountShell();
    render(stack([commandTicket(), writeTicket()]));
    await waitFor(() => expect(document.querySelector('[data-testid="ai-write-approval-dock"]')).not.toBeNull());
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
    expect(screen.getByTestId('ai-write-approval-more').textContent).toBe(aiWritePendingMore(1));
  });

  it('卡片消失后 dock 一起撤掉，布局复原', async () => {
    const composer = mountShell();
    const { unmount } = render(stack([writeTicket()]));
    await waitFor(() => expect(document.querySelector('[data-testid="ai-write-approval-dock"]')).not.toBeNull());

    unmount();
    await waitFor(() => expect(document.querySelector('[data-testid="ai-write-approval-dock"]')).toBeNull());
    // dock 撤掉后，输入区的上一个兄弟回到对话区本身（布局复原，不多留一个空壳）
    expect(composer.previousElementSibling?.getAttribute('data-testid')).toBe('conversation');
    expect(composer.parentElement?.id).toBe('t347-shell');
  });
});
