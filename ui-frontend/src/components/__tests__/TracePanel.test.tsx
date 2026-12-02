// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { TracePanel } from '../TracePanel';
import { useTraceStore, type TraceEvent } from '../../stores/useTraceStore';

function makeEvent(seq: number, overrides: Partial<TraceEvent> = {}): TraceEvent {
  const started = 1000 + seq;
  return {
    trace_id: 'trace-test',
    request_id: 'request-test-123456',
    generation_id: 'gen-1',
    event_id: `evt-${seq}`,
    seq,
    timestamp: started,
    event_type: 'REQUEST_RECEIVED',
    stage: 'request',
    status: 'COMPLETED',
    summary: '请求已接收',
    metadata: { source: 'test' },
    started_at: started,
    completed_at: started + 0.2,
    duration_ms: 200,
    attempt: 1,
    ...overrides,
  };
}

beforeEach(() => {
  useTraceStore.setState({
    traceFilter: '',
    activeTrace: {
      id: 'trace',
      request_id: 'request-test-123456',
      generation_id: 'gen-1',
      trace_id: 'trace-test',
      events: [
        makeEvent(1),
        makeEvent(2, {
          event_type: 'TOOL_DECISION_COMPLETED',
          stage: 'tool',
          status: 'COMPLETED',
          summary: '选择工具 query_frontend_registry',
          metadata: { tool: 'query_frontend_registry' },
        }),
        makeEvent(3, {
          event_type: 'RESEARCH_ROUND_STARTED',
          stage: 'research',
          status: 'RUNNING',
          summary: '补检第 2 轮证据',
          completed_at: undefined,
          duration_ms: undefined,
        }),
        makeEvent(4, {
          event_type: 'PLAN_GENERATED',
          stage: 'thinking',
          status: 'COMPLETED',
          summary: '生成推演计划',
        }),
      ],
      createdAt: Date.now(),
      updatedAt: Date.now(),
      isActive: true,
    },
  });
});

describe('TracePanel 轨迹面板（DeepSeek Harness 轨迹同构）', () => {
  it('不再渲染冗余的标题栏（标题 / 计数 / 关闭按钮）', () => {
    render(<TracePanel onClose={() => {}} />);
    expect(screen.queryByText('实时处理轨迹')).not.toBeInTheDocument();
    expect(screen.queryByTitle('关闭轨迹')).not.toBeInTheDocument();
  });

  it('渲染工具栏统计、事件标题、状态与耗时', () => {
    render(<TracePanel onClose={() => {}} />);
    expect(screen.getByText('时长')).toBeInTheDocument();
    expect(screen.getByText('轮次')).toBeInTheDocument();
    expect(screen.getByText('调用')).toBeInTheDocument();
    expect(screen.getByText('REQUEST RECEIVED')).toBeInTheDocument();
    expect(screen.getByText('TOOL DECISION COMPLETED')).toBeInTheDocument();
    expect(screen.getByText('选择工具 query_frontend_registry')).toBeInTheDocument();
    expect(screen.getAllByText('完成').length).toBeGreaterThan(0);
    expect(screen.getAllByText('进行中').length).toBeGreaterThan(0);
    expect(screen.getAllByText('200ms').length).toBeGreaterThan(0);
  });

  it('点击事件行即展开完整事件 JSON，再次点击收起', () => {
    render(<TracePanel onClose={() => {}} />);
    const row = screen.getByText('REQUEST RECEIVED').closest('[role="button"]') as HTMLElement;

    expect(row).toHaveAttribute('aria-expanded', 'false');
    expect(row.textContent).not.toContain('"event_id"');

    fireEvent.click(row);
    expect(row).toHaveAttribute('aria-expanded', 'true');
    expect(row.textContent).toContain('"event_id": "evt-1"');
    expect(row.textContent).toContain('"source": "test"');

    fireEvent.click(row);
    expect(row).toHaveAttribute('aria-expanded', 'false');
  });

  it('类型过滤可只保留选中事件类型，并可一键恢复', () => {
    render(<TracePanel onClose={() => {}} />);
    const list = () => document.querySelector('.trace-events-container') as HTMLElement;

    fireEvent.click(screen.getByTitle('按事件类型过滤'));
    const checkbox = screen.getAllByRole('checkbox').find(
      (item) => item.closest('label')?.textContent?.includes('TOOL DECISION COMPLETED'),
    );
    expect(checkbox).toBeTruthy();
    fireEvent.click(checkbox as HTMLElement);

    expect(within(list()).getByText('TOOL DECISION COMPLETED')).toBeInTheDocument();
    expect(within(list()).queryByText('REQUEST RECEIVED')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('全部显示'));
    expect(within(list()).getByText('REQUEST RECEIVED')).toBeInTheDocument();
  });

  it('轮次分组可整轮折叠 / 展开', () => {
    render(<TracePanel onClose={() => {}} />);
    expect(screen.getByText('REQUEST RECEIVED')).toBeInTheDocument();

    fireEvent.click(screen.getByTitle('折叠这一轮'));
    expect(screen.queryByText('REQUEST RECEIVED')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTitle('展开这一轮'));
    expect(screen.getByText('REQUEST RECEIVED')).toBeInTheDocument();
  });

  it('搜索无结果时给出空态，不虚构事件', () => {
    useTraceStore.setState({ traceFilter: '不存在的关键词' });
    render(<TracePanel onClose={() => {}} />);
    expect(screen.getByText('没有匹配的轨迹事件')).toBeInTheDocument();
    expect(screen.queryByText('REQUEST RECEIVED')).not.toBeInTheDocument();
  });

  it('支持快捷分流 Pills（全部 / 工具 / 思考 / 异常）快速筛选', () => {
    render(<TracePanel onClose={() => {}} />);
    const list = () => document.querySelector('.trace-events-container') as HTMLElement;

    // 初始状态包含普通请求与工具决策
    expect(within(list()).getByText('REQUEST RECEIVED')).toBeInTheDocument();
    expect(within(list()).getByText('TOOL DECISION COMPLETED')).toBeInTheDocument();

    // 点击「工具」Pill
    fireEvent.click(screen.getByRole('button', { name: '工具' }));
    expect(within(list()).getByText('TOOL DECISION COMPLETED')).toBeInTheDocument();
    expect(within(list()).queryByText('REQUEST RECEIVED')).not.toBeInTheDocument();

    // 点击「思考」Pill
    fireEvent.click(screen.getByRole('button', { name: '思考' }));
    expect(within(list()).getByText('PLAN GENERATED')).toBeInTheDocument();
    expect(within(list()).queryByText('TOOL DECISION COMPLETED')).not.toBeInTheDocument();

    // 点击「全部」Pill 恢复
    fireEvent.click(screen.getByRole('button', { name: '全部' }));
    expect(within(list()).getByText('REQUEST RECEIVED')).toBeInTheDocument();
    expect(within(list()).getByText('TOOL DECISION COMPLETED')).toBeInTheDocument();
  });

  it('支持一键展开全部与收起全部卡片明细', () => {
    render(<TracePanel onClose={() => {}} />);
    const expandAllBtn = screen.getByText('展开全部');
    expect(expandAllBtn).toBeInTheDocument();

    // 点击展开全部
    fireEvent.click(expandAllBtn);
    expect(screen.getByText('收起全部')).toBeInTheDocument();
    const rows = screen.getAllByTitle('点击展开/收起事件详情');
    expect(rows.length).toBeGreaterThan(0);
    rows.forEach((row) => {
      expect(row).toHaveAttribute('aria-expanded', 'true');
    });

    // 点击收起全部
    fireEvent.click(screen.getByText('收起全部'));
    expect(screen.getByText('展开全部')).toBeInTheDocument();
    rows.forEach((row) => {
      expect(row).toHaveAttribute('aria-expanded', 'false');
    });
  });

  it('支持跟随最新轨迹视图状态切换', () => {
    render(<TracePanel onClose={() => {}} />);
    const followBtn = screen.getByText('跟随最新');
    expect(followBtn).toBeInTheDocument();

    fireEvent.click(followBtn);
    expect(screen.getByText('锁定视图')).toBeInTheDocument();

    fireEvent.click(screen.getByText('锁定视图'));
    expect(screen.getByText('跟随最新')).toBeInTheDocument();
  });

  it('点击甘特图色块可直达定位并自动展开卡片', () => {
    render(<TracePanel onClose={() => {}} />);
    const row = screen.getByText('REQUEST RECEIVED').closest('[role="button"]') as HTMLElement;
    expect(row).toHaveAttribute('aria-expanded', 'false');

    // 查找甘特图中对应的 REQUEST RECEIVED 块
    const ganttSpan = screen.getAllByRole('button').find((b) =>
      b.getAttribute('title')?.includes('REQUEST RECEIVED'),
    );
    expect(ganttSpan).toBeTruthy();

    fireEvent.click(ganttSpan as HTMLElement);
    expect(row).toHaveAttribute('aria-expanded', 'true');
  });
});
