// @vitest-environment jsdom
/**
 * T-211 渲染后文本闸门：创作评审团抽屉里不许再出现任何内部叫法。
 *
 * 源码正则在 components/__tests__/plainCopy.termGuard.test.tsx；这里是「双保险」的另一半：
 * 真把抽屉挂起来，读 document.body.textContent，逐词断言 0 命中。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { SwarmRoundtablePanel } from '../SwarmRoundtablePanel';
import { debateApi } from '../../../api/debate';
import { useDebateStore } from '../../../stores/useDebateStore';
import * as PLAIN from '@/design-system/copy/plainCopy';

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

let idSeed = 0;
function msg(agent: string, content: string, round = 1) {
  idSeed += 1;
  return { id: idSeed, agent_name: agent, color: '', content, round_number: round, created_at: '' };
}

const FORBIDDEN = /内阁|守卫|神谕|降谕|大厅|轮次/;

beforeEach(() => {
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
  vi.spyOn(debateApi, 'history').mockResolvedValue({ success: true, messages: [], status: 'debating' } as never);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('T-211 创作评审团抽屉：渲染后文本里内部术语 0 命中', () => {
  it('未开会的空面板：标题与统计行都是人话', async () => {
    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={() => {}} novelId={1} />
      </AntdApp>,
    );
    expect(await screen.findByText(/启动本章评审团推演会议/)).toBeInTheDocument();
    const text = document.body.textContent || '';
    expect(text).not.toMatch(FORBIDDEN);
    expect(text).toContain(PLAIN.JUDGES_SPOKEN);
    expect(text).toContain(PLAIN.JUDGE);
  });

  it('有真实发言时：已发言评委 / 第 N 轮 / 你的意见 都在，旧词一个都没有', async () => {
    const history = [
      msg('PlotAgent', '第一轮剧情意见', 1),
      msg('ProseAgent', '文笔意见', 2),
      { ...msg('UserOracle', '驳回后宫走向', 2), is_oracle: 1 },
    ];
    useDebateStore.setState({
      debateId: 21,
      status: 'debating',
      activeRound: 2,
      history: history as never,
      mutedAgents: [],
      streamingAgent: null,
    });
    vi.spyOn(debateApi, 'history').mockResolvedValue({ success: true, messages: history, status: 'debating', active_round: 2 } as never);

    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={() => {}} novelId={1} />
      </AntdApp>,
    );

    expect(await screen.findByText(PLAIN.JUDGES_SPOKEN)).toBeInTheDocument();
    const text = document.body.textContent || '';
    expect(text).not.toMatch(FORBIDDEN);
    // 事实行：第 2 轮 / 你的意见 3 条
    expect(text).toMatch(/第\s*2\s*轮/);
    expect(text).toContain(PLAIN.MY_OPINION);
    // 底部动作：提交意见 + 关闭（文字就是按钮上的字，不再有「降谕」「关闭大厅」）
    expect(screen.getAllByText(PLAIN.SUBMIT_OPINION).length).toBeGreaterThan(0);
    expect(screen.getAllByText('关闭').length).toBeGreaterThan(0);
    // 抽屉的可读名字也换了
    const dialogs = await screen.findAllByRole('dialog');
    expect(dialogs[0].textContent || '').toContain(PLAIN.REVIEW_TEAM_PANEL_TITLE);
  });
});
