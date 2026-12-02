// @vitest-environment jsdom
/**
 * T-039 改造的回归闸门：作战大厅必须「只显示数得出来的事实」。
 * 这里锁住四件事：
 *  1) 假六维质量分（发言次数加权成 75/78/80 分）已经死掉——画面里不存在任何 "NN 分"；
 *  2) 议员席位显示真实发言条数 + 最近一条 40 字摘要 + "已发言 N/6 位"；
 *  3) 状态诚实：未开会/已定稿时主操作的文案与禁用态跟真实状态一致，清空类操作必须二次确认；
 *  4) 可访问性：抽屉里有 role="dialog" 且有可读名字，ESC 能关。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { AGENT_MEMBERS, SwarmRoundtablePanel } from '../SwarmRoundtablePanel';
import { REVIEW_TEAM_PANEL_TITLE } from '../../../design-system/copy/plainCopy';

/** 席位卡数量 = 分母（T-212）：测试也动态取，硬编码 6 立刻见红 */
const SEATS = AGENT_MEMBERS.length;
const seatsText = (spoken: number) => new RegExp(spoken + ' / ' + SEATS + ' 位');
import { debateApi } from '../../../api/debate';
import { useDebateStore } from '../../../stores/useDebateStore';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

function resetStore() {
  useDebateStore.setState({
    debateId: null,
    topic: '',
    status: 'unknown',
    activeRound: 0,
    history: [],
    mutedAgents: [],
    streamingAgent: null,
    streamingContent: '',
    snapshot: null,
    loading: false,
    error: null,
  });
}

const LONG_TEXT = '这句话用来验证摘要截断：' + '一二三四五六七八九十'.repeat(6);

let idSeed = 0;
function msg(agent: string, content: string, round = 1) {
  idSeed += 1;
  return { id: idSeed, agent_name: agent, color: '', content, round_number: round, created_at: '' };
}

function renderPanel(props: Record<string, unknown> = {}) {
  const onClose = vi.fn();
  const utils = render(
    <AntdApp>
      <SwarmRoundtablePanel visible onClose={onClose} novelId={1} chapterTitle="第一章" {...props} />
    </AntdApp>
  );
  return { ...utils, onClose };
}

/** 挂载时的 history 拉取会回写 store，所以每个用例都通过它给出"后端返回的那一份" */
let historyPayload: any = { success: true, messages: [], status: 'debating' };

beforeEach(() => {
  resetStore();
  historyPayload = { success: true, messages: [], status: 'debating' };
  vi.spyOn(debateApi, 'history').mockImplementation(async () => historyPayload);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('作战大厅：假分已停，只显示可核对的事实', () => {
  it('空章节零发言：没有任何 NN 分，只有 0 / N 位（N = 席位卡数）与 0 条', async () => {
    renderPanel({ debateId: 7 });
    expect(await screen.findByText(seatsText(0))).toBeInTheDocument();
    expect(screen.getByText(/发言总数/)).toBeInTheDocument();
    // 原来六维假分是 "75分/78分/80分…"，这里必须零命中
    expect(document.body.textContent || '').not.toMatch(/\d+\s*分/);
    expect(document.body.textContent || '').not.toContain('内阁多维质量指标');
    expect(document.body.textContent || '').not.toContain('辩论越充分，指标');
  });

  it('有真实发言时：席位显示真实条数 + 40 字摘要，已发言评委 2 / N 位', async () => {
    const messages = [
      msg('PlotAgent', '第一回合剧情意见'),
      msg('PlotAgent', '第二回合剧情意见'),
      msg('ProseAgent', LONG_TEXT),
    ];
    historyPayload = { success: true, messages, status: 'debating', active_round: 2 };
    useDebateStore.setState({ debateId: 9, status: 'debating', activeRound: 2, history: messages as any });
    renderPanel({ debateId: 9 });

    expect(await screen.findByText(seatsText(2))).toBeInTheDocument();
    expect(screen.getByText('发言 2 条')).toBeInTheDocument();
    expect(screen.getByText('发言 1 条')).toBeInTheDocument();
    // 摘要 = 前 40 字 + 省略号（不是重新生成的一段"评语"）
    const expected = LONG_TEXT.slice(0, 40) + '…';
    expect(screen.getAllByText(expected).length).toBeGreaterThan(0);
    // 未发言席位仍然是"未发言"，不补默认分
    expect(screen.getAllByText('未发言').length).toBeGreaterThanOrEqual(4);
    expect(document.body.textContent || '').not.toMatch(/\d+\s*分/);
  });

  it('状态诚实：已定稿时主操作写着「辩论已定稿」且禁用，未开会时写着「召开并推进首轮」且可点', async () => {
    historyPayload = { success: true, messages: [msg('PlotAgent', '收束意见')], status: 'completed', active_round: 3 };
    const done = renderPanel({ debateId: 11 });
    useDebateStore.setState({ debateId: 11, status: 'completed', history: [msg('PlotAgent', '收束意见')] as any });
    const doneBtn = await screen.findByRole('button', { name: /辩论已定稿/ });
    expect(doneBtn).toBeDisabled();
    done.unmount();

    resetStore();
    renderPanel();
    const idleBtn = await screen.findByRole('button', { name: /召开并推进首轮/ });
    expect(idleBtn).toBeEnabled();
    // 未开会时禁言必须真禁用（旧实现的"点了没反应"）
    expect(screen.getByRole('button', { name: '禁言 剧情主线' })).toBeDisabled();
  });

  it('清空类操作二次确认：点「开启新一轮研讨」只变成「确认清空并重开」，记录不动', async () => {
    historyPayload = { success: true, messages: [msg('PlotAgent', '记录仍在')], status: 'completed', active_round: 1 };
    useDebateStore.setState({ debateId: 13, status: 'completed', history: [msg('PlotAgent', '记录仍在')] as any });
    renderPanel({ debateId: 13 });

    fireEvent.click(await screen.findByRole('button', { name: /开启新一轮研讨/ }));
    expect(await screen.findByRole('button', { name: /确认清空并重开/ })).toBeInTheDocument();
    // 只确认、未执行：store 里的记录与 debateId 必须原样
    expect(useDebateStore.getState().debateId).toBe(13);
    expect(useDebateStore.getState().history).toHaveLength(1);
  });

  it('可访问性：只有 1 个 role="dialog" 且名字可读，ESC 关闭', async () => {
    const { onClose } = renderPanel({ debateId: 15 });
    // 名字来自 Drawer 标题（antd 的 aria-labelledby），不再自己套一层 dialog
    const dialogs = await screen.findAllByRole('dialog');
    expect(dialogs).toHaveLength(1);
    // 名字里带全角括号与 +，直接当正则会变成量词，先整体转义再比
    const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    expect(dialogs[0]).toHaveAccessibleName(new RegExp(escapeRe(REVIEW_TEAM_PANEL_TITLE)));

    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('入口合并的数据流：面板里开会成功后回调 onDebateStarted（对话区才切内联辩论流）', async () => {
    vi.spyOn(debateApi, 'start').mockResolvedValue({ success: true, debate_id: 42 } as any);
    const onDebateStarted = vi.fn();
    renderPanel({ onDebateStarted });

    fireEvent.click(await screen.findByRole('button', { name: /召开会议/ }));
    await waitFor(() => expect(onDebateStarted).toHaveBeenCalledTimes(1));
    expect(debateApi.start).toHaveBeenCalledTimes(1);
  });
});
