// @vitest-environment jsdom
/**
 * T-393：审批改成「接管式」—— 首卡即时 + Enter 放行 / Esc 拒绝。
 *
 * 本体依据（docs/audit/ai-panel-parity.md §1.8、§5 Step 5）：
 *   G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3\packages\client\ui-approval\src\client\ApprovalPanel.tsx
 *   键盘判据 :51-58（焦点须在本面板内 / 可编辑元素里让位 / 按钮上的 Enter 让位 / 合成态不响应）。
 *
 * a. 首卡时延：桩「工单已存在」⇒ 从发送到卡片出现 < 1000ms；拉不到时退避序列 = 500/1000/2000/4000 → 稳态 4000
 * b. 焦点在卡上：Enter ⇒ approve、Esc ⇒ deny
 * c. 安全缓冲：焦点不在卡上时 Enter **不**批准
 * d. 卡片存在时输入区 Enter 不发送消息（send 未被调用），且那一下把焦点交给卡片
 * e. 拒绝后焦点回到输入框（document.activeElement）
 * f. 多卡时只有最上面那张吃键盘
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, act } from '@testing-library/react';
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

import {
  AIWriteApprovalHost,
  AIWriteApprovalStack,
  PULL_BACKOFF_MS,
  APPROVAL_NUDGE_EVENT,
  nudgeApprovalPull,
} from '../AIWriteApprovalHost';
import { AIWriteApprovalCard, type AIWriteTicket } from '../AIWriteApprovalCard';

const ticket = (id: string): AIWriteTicket => ({
  ticket_id: id,
  tool: 'write',
  tool_label: 'write: file_path: backend/data/novel/第一章.md',
  summary: ['file_path: backend/data/novel/第一章.md'],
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
  arguments: { file_path: 'backend/data/novel/第一章.md', content: '第一行' },
  arguments_truncated: false,
  arguments_original_length: 60,
  expires_in_s: 300,
});

const pendingBody = (items: AIWriteTicket[]) => ({ data: { data: { count: items.length, items } } });
const emptyBody = pendingBody([]);

const noop = () => {};

/** 假输入区：真的把 Enter 当成发送（用来证明「被卡片拦住」） */
const mountComposer = () => {
  const shell = document.createElement('div');
  shell.id = 't393-shell';
  const composer = document.createElement('div');
  composer.setAttribute('data-ai-region', 'composer');
  composer.setAttribute('data-testid', 'composer');
  const textarea = document.createElement('textarea');
  textarea.setAttribute('data-testid', 'composer-input');
  composer.appendChild(textarea);
  shell.appendChild(composer);
  document.body.appendChild(shell);
  return textarea;
};
const unmountComposer = () => document.getElementById('t393-shell')?.remove();

beforeEach(() => {
  getMock.mockReset();
  postMock.mockReset();
  getMock.mockResolvedValue(emptyBody);
  postMock.mockResolvedValue({ data: { success: true } });
});

afterEach(() => {
  cleanup();
  unmountComposer();
  // 每例都从干净 DOM 起步：宿主靠 document.querySelector 找输入区，残留节点会让断言指错人
  document.body.innerHTML = '';
  vi.useRealTimers();
});

/* ────────────────────────── a. 首卡即时 ────────────────────────── */
describe('a. 首卡时延与拉取节奏', () => {
  it('发送后 500ms 就拉到工单，卡片在 1000ms 内出现（不是等满 4 秒）', async () => {
    vi.useFakeTimers();
    const t0 = Date.now();
    const pulls: number[] = [];
    let hasTicket = false;
    getMock.mockImplementation(async () => {
      pulls.push(Date.now() - t0);
      return hasTicket ? pendingBody([ticket('wt-a')]) : emptyBody;
    });

    render(<AIWriteApprovalHost />);
    await act(async () => { await Promise.resolve(); });
    // 挂载即拉一次（面板刚打开就可能有积压工单）
    expect(pulls).toEqual([0]);
    expect(screen.queryByTestId('ai-write-approval-card')).toBeNull();

    // 用户按下发送 ⇒ 后端在这一轮里会生成工单
    hasTicket = true;
    act(() => { nudgeApprovalPull(); });

    await act(async () => { await vi.advanceTimersByTimeAsync(499); });
    expect(pulls).toEqual([0]); // 499ms 前一次都没多拉（不是「立刻狂拉」）

    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(pulls).toEqual([0, 500]);
    const elapsed = Date.now() - t0;
    expect(elapsed).toBe(500);
    expect(elapsed).toBeLessThan(1000);
    expect(screen.getByTestId('ai-write-approval-card')).toBeInTheDocument();
  });

  it('拉不到工单时按 500/1000/2000/4000 退避，之后退回 4000 稳态', async () => {
    vi.useFakeTimers();
    const t0 = Date.now();
    const pulls: number[] = [];
    getMock.mockImplementation(async () => {
      pulls.push(Date.now() - t0);
      return emptyBody;
    });

    render(<AIWriteApprovalHost />);
    await act(async () => { await Promise.resolve(); });
    act(() => { nudgeApprovalPull(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(20000); });

    expect(pulls).toEqual([0, 500, 1500, 3500, 7500, 11500, 15500, 19500]);
    const gaps = pulls.slice(1).map((at, i) => at - pulls[i]);
    expect(PULL_BACKOFF_MS).toEqual([500, 1000, 2000, 4000]);
    expect(gaps).toEqual([500, 1000, 2000, 4000, 4000, 4000, 4000]);
  });

  it('拉取失败静默重试：不弹提示，且继续按节奏拉', async () => {
    vi.useFakeTimers();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    let calls = 0;
    getMock.mockImplementation(async () => {
      calls += 1;
      if (calls === 1) throw new Error('boom');
      return emptyBody;
    });

    render(<AIWriteApprovalHost />);
    await act(async () => { await Promise.resolve(); });
    expect(warn).toHaveBeenCalled();
    expect(document.body.textContent || '').not.toContain('boom');

    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(calls).toBe(2);
    warn.mockRestore();
  });
});

/* ────────────────────── b/c. 键盘接管与安全缓冲 ────────────────────── */
describe('b/c. Enter 放行、Esc 拒绝，焦点不在卡上时不放行', () => {
  it('焦点在卡上：Enter ⇒ approve，Esc ⇒ deny', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    render(
      <AIWriteApprovalCard ticket={ticket('wt-b')} onAllow={onAllow} onDeny={onDeny} onAllowTool={noop} />,
    );
    const card = screen.getByTestId('ai-write-approval-card');
    act(() => { card.focus(); });
    expect(document.activeElement).toBe(card);

    fireEvent.keyDown(card, { key: 'Enter' });
    expect(onAllow).toHaveBeenCalledWith('wt-b');
    expect(onDeny).not.toHaveBeenCalled();

    onAllow.mockClear();
    fireEvent.keyDown(card, { key: 'Escape' });
    expect(onDeny).toHaveBeenCalledWith('wt-b', undefined);
    expect(onAllow).not.toHaveBeenCalled();
  });

  it('焦点不在卡上（停在别处）：Enter 不批准 —— 这就是安全缓冲', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    const outside = document.createElement('button');
    outside.textContent = '别处';
    document.body.appendChild(outside);
    render(
      <AIWriteApprovalCard ticket={ticket('wt-c')} onAllow={onAllow} onDeny={onDeny} onAllowTool={noop} />,
    );
    act(() => { outside.focus(); });
    fireEvent.keyDown(outside, { key: 'Enter' });
    fireEvent.keyDown(document, { key: 'Enter' });
    expect(onAllow).not.toHaveBeenCalled();
    expect(onDeny).not.toHaveBeenCalled();
    outside.remove();
  });

  it('卡片出现时**不**抢焦点（否则「刚冒出来就误按 Enter」就防不住）', () => {
    const before = document.createElement('button');
    before.textContent = '输入区';
    document.body.appendChild(before);
    act(() => { before.focus(); });

    render(
      <AIWriteApprovalCard ticket={ticket('wt-c2')} onAllow={noop} onDeny={noop} onAllowTool={noop} />,
    );
    expect(document.activeElement).toBe(before);
    expect(document.activeElement).not.toBe(screen.getByTestId('ai-write-allow'));
    before.remove();
  });

  it('Ctrl+Enter 的「允许」语义已移除（不再有第二条捷径）', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    render(
      <AIWriteApprovalCard ticket={ticket('wt-b2')} onAllow={onAllow} onDeny={onDeny} onAllowTool={noop} />,
    );
    const card = screen.getByTestId('ai-write-approval-card');
    act(() => { card.focus(); });
    fireEvent.keyDown(card, { key: 'Enter', ctrlKey: true });
    expect(onAllow).not.toHaveBeenCalled();
    expect(onDeny).not.toHaveBeenCalled();
  });

  it('拒绝原因输入框里 Enter / Esc 都不抢（那是编辑区）', () => {
    const onAllow = vi.fn();
    const onDeny = vi.fn();
    render(
      <AIWriteApprovalCard ticket={ticket('wt-b3')} onAllow={onAllow} onDeny={onDeny} onAllowTool={noop} />,
    );
    const input = screen.getByTestId('ai-write-deny-reason');
    act(() => { input.focus(); });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(onAllow).not.toHaveBeenCalled();
    expect(onDeny).not.toHaveBeenCalled();
  });
});

/* ──────────────── d. 卡片存在时输入区 Enter 不发送消息 ──────────────── */
describe('d. 输入区的 Enter 被卡片拦住', () => {
  it('卡片在：输入区 Enter 不发送，且那一下把焦点交给卡片', async () => {
    const send = vi.fn();
    const input = mountComposer();
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    });

    render(
      <div
        onKeyDown={(event) => {
          if ((event.target as HTMLElement).tagName === 'TEXTAREA' && event.key === 'Enter') send();
        }}
      >
        <AIWriteApprovalStack tickets={[ticket('wt-d')]} onAllow={noop} onDeny={noop} onAllowTool={noop} />
      </div>,
    );
    await waitFor(() => expect(screen.getByTestId('ai-write-approval-card')).toBeInTheDocument());

    act(() => { input.focus(); });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(send).not.toHaveBeenCalled();
    // 拦住 ≠ 白按：焦点交给卡片，再按一次才是「批准」
    expect(document.activeElement).toBe(screen.getByTestId('ai-write-approval-card'));
  });

  it('卡片不在：输入区 Enter 照常发送（拦截只在有卡时生效）', async () => {
    const send = vi.fn();
    const input = mountComposer();
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        send();
      }
    });

    render(
      <AIWriteApprovalStack tickets={[]} onAllow={noop} onDeny={noop} onAllowTool={noop} />,
    );
    await act(async () => { await Promise.resolve(); });
    act(() => { input.focus(); });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(send).toHaveBeenCalledTimes(1);
  });
});

/* ──────────────────── e. 拒绝后焦点回到输入框 ──────────────────── */
describe('e. 拒绝之后焦点回输入框', () => {
  /**
   * 假时钟泵：把微任务与「0ms 定时器」冲干净，**但不推进**到 500ms 退避 / 4000ms 稳态，
   * 所以这一例里既不会有第二轮拉取，也不会被真实定时器抢跑。
   */
  const pump = async () => {
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  };

  it('点「拒绝」⇒ 焦点落回输入区的输入框（假时钟，不看真实定时器）', async () => {
    /* 这一例原来用真实定时器 + waitFor：满负载（60+ 文件并发）时，
       「拒绝 → load() → setTimeout(0) 还焦点」这条链会被机器调度拖到 waitFor 的等待窗口之外，
       偶发 getMock 次数不对 / 5s 超时。改成假时钟后整条链是**确定性的**：
       每推进一步都由 pump() 显式驱动，与机器负载无关。 */
    vi.useFakeTimers();
    const input = mountComposer();
    /* 桩：拒绝之前工单一直在；拒绝之后工单消失 —— 正好演「拒绝 → 卡片撤下 → 焦点回输入框」这条链 */
    let decided = false;
    getMock.mockImplementation(async () => (decided ? emptyBody : pendingBody([ticket('wt-e')])));
    postMock.mockImplementation(async () => {
      decided = true;
      return { data: { success: true } };
    });

    render(
      <App>
        <AIWriteApprovalHost />
      </App>,
    );
    // 挂载即拉一次（useEffect 里同步发起）：假时钟下这次拉取是确定的，不受并发负载影响
    await pump();
    expect(getMock).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('ai-write-deny'));
    await pump();
    expect(postMock).toHaveBeenCalledTimes(1);
    expect(postMock.mock.calls[0][0]).toContain('/deny');
    expect(screen.queryByTestId('ai-write-approval-card')).toBeNull();

    // 焦点回收是「条件式等待」：只要 activeElement 还不是输入框，就再泵一次（次数有界，不会空转）
    for (let i = 0; i < 5 && document.activeElement !== input; i += 1) {
      await pump();
    }
    expect(document.activeElement).toBe(input);
  });
});

/* ───────────────────── f. 多卡时只最上面那张吃键盘 ───────────────────── */
describe('f. 多卡时只有最上面那张响应键盘', () => {
  it('屏上只铺当前一张：Enter 只批当前那张，其余进「还有 N 条」清单', async () => {
    const onAllow = vi.fn();
    render(
      <AIWriteApprovalStack
        tickets={[ticket('wt-first'), ticket('wt-second')]}
        onAllow={onAllow}
        onDeny={noop}
        onAllowTool={noop}
      />,
    );
    const cards = await waitFor(() => {
      const found = document.querySelectorAll('[data-testid="ai-write-approval-card"]');
      // C-5：屏上只铺 1 张（当前那张），第二张不再作为卡片出现
      expect(found).toHaveLength(1);
      return found;
    });

    act(() => { (cards[0] as HTMLElement).focus(); });
    fireEvent.keyDown(cards[0], { key: 'Enter' });
    expect(onAllow).toHaveBeenCalledTimes(1);
    expect(onAllow).toHaveBeenCalledWith('wt-first');
  });

  it('非当前卡（active=false）不响应 Enter —— 键盘只归当前那一张', () => {
    const onAllow = vi.fn();
    render(
      <AIWriteApprovalCard
        ticket={ticket('wt-idle')}
        active={false}
        onAllow={onAllow}
        onDeny={noop}
        onAllowTool={noop}
      />,
    );
    const card = screen.getByTestId('ai-write-approval-card');
    act(() => { card.focus(); });
    fireEvent.keyDown(card, { key: 'Enter' });
    expect(onAllow).not.toHaveBeenCalled();
  });
});

/* ───────────── 契约自检：事件名与顺序常量（面板靠它唤醒） ───────────── */
describe('契约', () => {
  it('唤醒事件名与退避序列是这套实现的单一真源', () => {
    expect(APPROVAL_NUDGE_EVENT).toBe('ai-write-approval-nudge');
    expect(PULL_BACKOFF_MS[0]).toBeLessThan(1000);
  });

  it('nudgeApprovalPull 真的推出事件（面板发消息 / 工具动静都调它）', () => {
    const seen = vi.fn();
    window.addEventListener(APPROVAL_NUDGE_EVENT, seen);
    nudgeApprovalPull();
    window.removeEventListener(APPROVAL_NUDGE_EVENT, seen);
    expect(seen).toHaveBeenCalledTimes(1);
  });
});
