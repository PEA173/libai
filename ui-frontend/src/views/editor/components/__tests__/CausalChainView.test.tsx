/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { CausalChainView } from '../CausalChainView';
import { eventCausalityApi } from '@/api/creative';

vi.mock('@/api/creative', () => ({
  eventCausalityApi: {
    listEvents: vi.fn(),
    causalView: vi.fn(),
  },
}));

vi.mock('@/api/client', () => ({
  zhErr: (e: any) => String(e?.message || e || '未知错误'),
}));

const mocked = vi.mocked(eventCausalityApi);

const EVENTS = [
  {
    id: 'evt_root',
    description: '朝堂争端',
    event_type: 'political',
    story_position: '第1章',
    parent_event_id: null,
    child_count: 1,
  },
  {
    id: 'evt_war',
    description: '边关开战',
    event_type: 'war',
    story_position: '第3章',
    parent_event_id: 'evt_root',
    child_count: 1,
  },
];

describe('CausalChainView（m2_10 因果视图）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('无事件时明示空态，不拿时间线凑数', async () => {
    mocked.listEvents.mockResolvedValue({
      events: [],
      total: 0,
      linked_total: 0,
      branch_id: 'main',
      truncated: false,
    });
    render(<CausalChainView novelId="1" active />);
    expect(await screen.findByText(/还没有时间线事件/)).toBeDefined();
    expect(screen.getByText(/不拿时间线凑数/)).toBeDefined();
  });

  it('列出真事件，点选后显示前因链与后果', async () => {
    mocked.listEvents.mockResolvedValue({
      events: EVENTS as any,
      total: 2,
      linked_total: 1,
      branch_id: 'main',
      truncated: false,
    });
    mocked.causalView.mockResolvedValue({
      event: EVENTS[1] as any,
      ancestors: [EVENTS[0]] as any,
      descendants: [
        { id: 'evt_death', description: '主将战死', parent_event_id: 'evt_war' },
      ] as any,
      branch_id: 'main',
      ancestors_truncated: false,
      descendants_truncated: false,
      integrity: { is_valid: true, error_code: null, message: null },
    });
    render(<CausalChainView novelId="1" active />);
    expect(await screen.findByText(/时间线事件共 2 个/)).toBeDefined();

    fireEvent.click(screen.getAllByText('边关开战')[0]);
    await waitFor(() => expect(mocked.causalView).toHaveBeenCalledWith('1', 'evt_war'));
    expect(await screen.findByText('前因链（1）')).toBeDefined();
    expect(screen.getByText('后果（1）')).toBeDefined();
    expect(screen.getByText('主将战死')).toBeDefined();
    expect(screen.getAllByText('朝堂争端').length).toBeGreaterThanOrEqual(2);
  });

  it('加载失败明示错误与重试，不伪装空态', async () => {
    mocked.listEvents.mockRejectedValue(new Error('后端未启动'));
    render(<CausalChainView novelId="1" active />);
    expect(await screen.findByText('因果事件加载失败')).toBeDefined();
    expect(screen.getByText('后端未启动')).toBeDefined();
    expect(screen.queryByText(/还没有时间线事件/)).toBeNull();
  });

  it('顶部横轴因果图：parent_event_id 画弧线，点节点联动详情', async () => {
    mocked.listEvents.mockResolvedValue({
      events: EVENTS as any,
      total: 2,
      linked_total: 1,
      branch_id: 'main',
      truncated: false,
    });
    mocked.causalView.mockResolvedValue({
      event: EVENTS[1] as any,
      ancestors: [EVENTS[0]] as any,
      descendants: [] as any,
      branch_id: 'main',
      ancestors_truncated: false,
      descendants_truncated: false,
      integrity: { is_valid: true, error_code: null, message: null },
    });
    render(<CausalChainView novelId="1" active />);
    expect(await screen.findByTestId('causal-linear-scroll')).toBeDefined();
    expect(screen.getAllByTestId('causal-arc')).toHaveLength(1);
    expect(screen.getByText(/弧线箭头表示因果/)).toBeDefined();
    fireEvent.click(screen.getByTestId('causal-node-evt_war'));
    await waitFor(() => expect(mocked.causalView).toHaveBeenCalledWith('1', 'evt_war'));
    expect(await screen.findByText('前因链（1）')).toBeDefined();
  });

  it('未激活时不发请求', () => {
    render(<CausalChainView novelId="1" active={false} />);
    expect(mocked.listEvents).not.toHaveBeenCalled();
  });
});
