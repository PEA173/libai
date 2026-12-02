// @vitest-environment jsdom
/**
 * C-5（T-406）：审批「还有 N 条待确认」改成**可展开清单**。
 *
 * 之前多工单只是把卡片堆上去或干脆藏起来一句话；现在：
 *   · 屏上只留当前一张卡 + 「还有 N 条待确认」入口；
 *   · 点入口 ⇒ 展开清单，每条只说三件事：工具名 / 目标路径 / 等待时长；
 *   · 点清单里某一条 ⇒ 它变成当前卡，清单随之收起（回到「只显示当前」）；
 *   · 展开态是组件状态（当前会话内记住），不落 localStorage。
 *
 * 三例（验收 b）：3 张 ⇒ 「还有 2 条」；点开 ⇒ 列出 2 条；点第 2 条 ⇒ 它成为当前卡、清单收起。
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { AIWriteApprovalStack, waitingSeconds } from '../AIWriteApprovalHost';
import { type AIWriteTicket } from '../AIWriteApprovalCard';
import { aiWritePendingMore } from '../../../design-system/copy/plainCopy';

const noop = () => {};

/** 一张等了一会儿的待确认工单（created_at 是**服务端时钟秒**，所以按秒造） */
const tk = (id: string, tool: string, target: string, waitedSec = 12): AIWriteTicket => ({
  ticket_id: id,
  tool,
  tool_label: tool + ': ' + target,
  summary: [target],
  target_path: target,
  status: 'pending',
  status_text: '等你确认',
  created_at: Date.now() / 1000 - waitedSec,
  expires_at: Date.now() / 1000 + 300,
  action_kind: tool === 'bash' ? 'command' : 'write',
  command: '',
  cwd: null,
  target_exists: false,
  touches_outside_workspace: false,
  arguments: { file_path: target, content: '第一行' },
  arguments_truncated: false,
  arguments_original_length: 60,
  expires_in_s: 300,
});

const three = () => [
  tk('wt-1', 'write', 'backend/data/novel/第一章.md'),
  tk('wt-2', 'bash', 'backend/data/novel/第二章.md'),
  tk('wt-3', 'edit', 'backend/data/novel/第三章.md'),
];

beforeEach(() => {
  // 不留输入区 ⇒ 卡片栈走右下悬浮分支（这一组只验清单，不验位置）
  document.body.innerHTML = '';
});
afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
});

const openList = async () => {
  const items = [
    tk('wt-1', 'write', 'backend/data/novel/第一章.md'),
    tk('wt-2', 'bash', 'backend/data/novel/第二章.md'),
    tk('wt-3', 'edit', 'backend/data/novel/第三章.md'),
  ];
  render(<AIWriteApprovalStack tickets={items} onAllow={noop} onDeny={noop} onAllowTool={noop} />);
  const more = await screen.findByTestId('ai-write-approval-more');
  fireEvent.click(more);
  return items;
};

describe('C-5 待确认清单', () => {
  it('3 张工单 ⇒ 只显示当前 1 张 + 「还有 2 条待确认」', async () => {
    render(<AIWriteApprovalStack tickets={three()} onAllow={noop} onDeny={noop} onAllowTool={noop} />);
    expect(await screen.findByTestId('ai-write-approval-card')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
    const more = screen.getByTestId('ai-write-approval-more');
    expect(more.textContent).toBe(aiWritePendingMore(2));
    // 默认收起：清单还没出现
    expect(screen.queryByTestId('ai-write-approval-pending-list')).toBeNull();
  });

  it('点「还有 2 条」⇒ 列出那 2 条，每条给出 工具名 / 目标路径 / 等待时长', async () => {
    await openList();
    expect(screen.getByTestId('ai-write-approval-pending-list')).toBeInTheDocument();
    const items = screen.getAllByTestId('ai-write-approval-pending-item');
    expect(items).toHaveLength(2);

    // 当前卡是 wt-1，所以清单里是 wt-2 / wt-3
    expect(items[0].querySelector('[data-testid="ai-write-approval-pending-tool"]')?.textContent).toBe('bash');
    expect(items[0].querySelector('[data-testid="ai-write-approval-pending-target"]')?.textContent)
      .toBe('backend/data/novel/第二章.md');
    expect(items[0].querySelector('[data-testid="ai-write-approval-pending-wait"]')?.textContent)
      .toMatch(/^已等 \d+ 秒$/);
    expect(items[1].getAttribute('data-ticket-id')).toBe('wt-3');
    // 展开清单**不会**多铺卡片（还是只有当前那 1 张）
    expect(document.querySelectorAll('[data-testid="ai-write-approval-card"]')).toHaveLength(1);
  });

  it('点第 2 条 ⇒ 它成为当前卡，清单收起（回到只显示当前）', async () => {
    await openList();
    const items = screen.getAllByTestId('ai-write-approval-pending-item');
    fireEvent.click(items[1]);

    // 清单收起
    await waitFor(() => expect(screen.queryByTestId('ai-write-approval-pending-list')).toBeNull());
    // 屏上仍然只有 1 张卡，但换成被点的那条
    const cards = document.querySelectorAll('[data-testid="ai-write-approval-card"]');
    expect(cards).toHaveLength(1);
    expect(screen.getByTestId('ai-write-approval-tool').textContent).toBe('edit');
    expect(screen.getByTestId('ai-write-target').textContent).toBe('backend/data/novel/第三章.md');
    // 其余两张退回清单（当前卡不再出现在清单里）
    fireEvent.click(screen.getByTestId('ai-write-approval-more'));
    const rest = screen.getAllByTestId('ai-write-approval-pending-item');
    expect(rest).toHaveLength(2);
    expect(rest.map((el) => el.getAttribute('data-ticket-id'))).toEqual(['wt-1', 'wt-2']);
  });

  it('等待时长算不出来（缺 created_at / 不可信）⇒ 不显示那一项，不编数字', () => {
    const broken = { ...tk('wt-x', 'write', 'a.md'), created_at: 0 };
    expect(waitingSeconds(broken)).toBeNull();
    // 明显是占位值 / 时钟不一致（几十年前）⇒ 也不显示
    expect(waitingSeconds({ ...tk('wt-y', 'write', 'a.md'), created_at: 1 })).toBeNull();
    // 正常值：按现在的时间算出来的秒数
    const ok = waitingSeconds(tk('wt-z', 'write', 'a.md', 12));
    expect(ok).not.toBeNull();
    expect(Math.round(ok as number)).toBe(12);
  });
});
