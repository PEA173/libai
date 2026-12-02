// @vitest-environment jsdom
/**
 * T-405 · 轨迹表格视图 + 回合用量胶囊（真渲染，真点击）。
 *
 * 覆盖：
 *  a 表格渲染：6 条轨迹事件 ⇒ 6 行，五列内容正确（相对时间格式逐条断言）
 *  b 排序：时间升/降、用时升/降各一例
 *  c 切换记忆：切到表格 ⇒ 重新挂载后仍是表格；切回时间线同理
 *  d 失败行标色：用令牌（--ds-error），不写死颜色
 *  e 行详情：表格里点开某行 ⇒ 与时间线点开看到的内容完全一致
 *  f 用量胶囊渲染：三枚数值正确（纯函数那条在 t405.usageCapsules.test.ts）
 *  g 缺数据：对应胶囊不渲染（参数化）
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { cleanup, render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { TracePanel } from '../../TracePanel';
import { useTraceStore, type TraceEvent } from '../../../stores/useTraceStore';
import { projectTrace } from '../trace/traceProjection';
import { TraceUsageCapsules } from '../trace/TraceUsageCapsules';
import { TRACE_VIEW_STORAGE_KEY } from '../trace/traceViewPreference';
import type { MessageTimelineItem } from '../../../api/ai';

const T0 = 1_700_000_000_000;

/** 六条轨迹事件：REQUEST + 轮/步标记 + 思考 + 工具（与线上同一份投影产出） */
function sixEvents(): TraceEvent[] {
  const timeline: MessageTimelineItem[] = [
    { kind: 'thinking', text: '先看结构，再决定改哪里。' },
    {
      kind: 'tool',
      call: {
        id: 'call-1',
        name: 'lzh_browser_open',
        arguments: { url: 'http://127.0.0.1:5200' },
        status: 'success',
        result: 'title: 梨最好食',
        duration_ms: 1500,
      },
    },
  ];
  return projectTrace({
    timeline,
    itemSeq: [3, 5],
    itemAt: [T0 + 2_000, T0 + 5_000],
    markers: [
      { kind: 'turn_start', at: T0, seq: 1, turn: 1 },
      { kind: 'step_start', at: T0 + 1_000, seq: 2, turn: 1, step: 1 },
      {
        kind: 'step_end', at: T0 + 9_000, seq: 4, turn: 1, step: 1,
        usage: { input_tokens: 900, output_tokens: 123, cached_tokens: 30 },
      },
    ],
    status: 'running',
    startedAt: T0,
    requestId: 'req-1',
    traceId: 'trace-1',
    generationId: 'gen-1',
  });
}

const evt = (over: Partial<TraceEvent>): TraceEvent => ({
  trace_id: 'trace-1',
  request_id: 'req-1',
  generation_id: 'gen-1::t1',
  event_id: 'evt-' + Math.random().toString(36).slice(2, 8),
  seq: 1,
  timestamp: Math.round(T0 / 1000),
  event_type: 'REQUEST_RECEIVED',
  stage: '',
  status: 'COMPLETED',
  summary: '',
  metadata: {},
  started_at: T0 / 1000,
  completed_at: T0 / 1000,
  attempt: 0,
  ...over,
});

function seed(events: TraceEvent[]) {
  useTraceStore.setState({
    activeTrace: {
      id: 'trace-1',
      request_id: 'req-1',
      generation_id: 'gen-1',
      trace_id: 'trace-1',
      events,
      createdAt: T0,
      updatedAt: T0,
      isActive: false,
    },
    traceFilter: '',
  });
}

const rowTexts = (cellTestId: string): string[] =>
  screen.getAllByTestId('trace-table-row').map((row) => (
    within(row).getByTestId(cellTestId).textContent || ''
  ));

const openTable = () => fireEvent.click(screen.getByTestId('trace-view-table'));

beforeEach(() => {
  cleanup();
  window.localStorage.clear();
  useTraceStore.setState({ activeTrace: null, traceFilter: '' });
});

describe('T-405 · a 表格渲染：6 条事件 ⇒ 6 行，五列内容正确', () => {
  it('a 六行 + 相对时间（+mm:ss.S）+ 事件名 + 用时 + tokens', () => {
    seed(sixEvents());
    const { container } = render(<TracePanel />);
    openTable();

    expect(screen.getByTestId('trace-table')).toBeInTheDocument();
    const rows = screen.getAllByTestId('trace-table-row');
    expect(rows).toHaveLength(6);

    // 五列表头齐全
    ['时间', '事件', '状态', '用时', 'tokens'].forEach((label) => {
      expect(screen.getByText(label)).toBeInTheDocument();
    });

    // 默认按时间升序：相对起点 +mm:ss.S
    expect(rowTexts('trace-cell-time')).toEqual([
      '+00:00.0', '+00:00.0', '+00:01.0', '+00:02.0', '+00:05.0', '+00:09.0',
    ]);
    expect(rowTexts('trace-cell-event')).toEqual([
      'REQUEST RECEIVED', 'TURN START', 'STEP START', 'THINKING', 'TOOL CALL', 'STEP END',
    ]);
    // 用时列：只有真测到的才写数字，其余是「—」
    const durations = rowTexts('trace-cell-duration');
    expect(durations[0]).toBe('—');      // 首个事件没有「到下一个」的间距，不填 0 充数
    expect(durations[2]).toBe('1.0s');   // step_start → 下一事件（1s）
    expect(durations[4]).toBe('1.5s');   // 工具行用后端实测 duration_ms
    // tokens 列：只有 step_end 带 usage
    const tokens = rowTexts('trace-cell-tokens');
    expect(tokens[5]).toBe('输入 900 · 输出 123');
    expect(tokens[0]).toBe('—');
    // 默认升序写在表头上，用户看得见
    expect(screen.getByTestId('trace-sort-time')).toHaveAttribute('aria-sort', 'ascending');
    // 五列同在一行里（不是两套表）
    expect(container.querySelectorAll('[data-testid="trace-table-row-main"]')).toHaveLength(6);
  });
});

describe('T-405 · b 排序：点表头切升/降', () => {
  const events = [
    evt({ seq: 1, event_id: 'e2', event_type: 'CONTENT', started_at: (T0 + 2_000) / 1000, completed_at: (T0 + 4_000) / 1000, duration_ms: 2000 }),
    evt({ seq: 2, event_id: 'e3', event_type: 'THINKING', started_at: T0 / 1000, completed_at: (T0 + 3_000) / 1000, duration_ms: 3000 }),
    evt({ seq: 3, event_id: 'e4', event_type: 'TOOL_CALL', started_at: (T0 + 1_000) / 1000, completed_at: (T0 + 2_000) / 1000, duration_ms: 1000 }),
  ];

  it('b-1 时间：默认升序，再点一次降序', () => {
    seed(events);
    render(<TracePanel />);
    openTable();

    expect(rowTexts('trace-cell-event')).toEqual(['THINKING', 'TOOL CALL', 'CONTENT']);
    fireEvent.click(screen.getByTestId('trace-sort-time'));
    expect(rowTexts('trace-cell-event')).toEqual(['CONTENT', 'TOOL CALL', 'THINKING']);
    expect(screen.getByTestId('trace-sort-time')).toHaveAttribute('aria-sort', 'descending');
  });

  it('b-2 用时：换列从升序开始，再点一次降序', () => {
    seed(events);
    render(<TracePanel />);
    openTable();

    fireEvent.click(screen.getByTestId('trace-sort-duration'));
    expect(rowTexts('trace-cell-event')).toEqual(['TOOL CALL', 'CONTENT', 'THINKING']);
    fireEvent.click(screen.getByTestId('trace-sort-duration'));
    expect(rowTexts('trace-cell-event')).toEqual(['THINKING', 'CONTENT', 'TOOL CALL']);
    expect(screen.getByTestId('trace-sort-duration')).toHaveAttribute('aria-sort', 'descending');
  });
});

describe('T-405 · c 切换记忆：选择写进 localStorage，重新挂载后仍然生效', () => {
  it('c 切到表格 ⇒ 重挂载仍是表格；切回时间线 ⇒ 重挂载仍是时间线', () => {
    seed(sixEvents());
    render(<TracePanel />);
    expect(screen.queryByTestId('trace-table')).toBeNull();
    openTable();
    expect(screen.getByTestId('trace-table')).toBeInTheDocument();
    expect(window.localStorage.getItem(TRACE_VIEW_STORAGE_KEY)).toBe('table');

    // 「刷新」：卸载后重新挂载
    cleanup();
    render(<TracePanel />);
    expect(screen.getByTestId('trace-table')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('trace-view-timeline'));
    expect(screen.queryByTestId('trace-table')).toBeNull();
    expect(window.localStorage.getItem(TRACE_VIEW_STORAGE_KEY)).toBe('timeline');

    cleanup();
    render(<TracePanel />);
    expect(screen.queryByTestId('trace-table')).toBeNull();
    expect(screen.getByTestId('trace-view-timeline')).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('T-405 · d 失败行用错误色令牌标出（不写死颜色）', () => {
  it('d 失败行的 style 里是 --ds-error 令牌，不是 hex', () => {
    seed([
      evt({ seq: 1, event_id: 'e1', event_type: 'TOOL_CALL', status: 'FAILED', summary: '读取失败' }),
      evt({ seq: 2, event_id: 'e2', event_type: 'CONTENT', status: 'COMPLETED' }),
    ]);
    render(<TracePanel />);
    openTable();

    const rows = screen.getAllByTestId('trace-table-row');
    const failed = rows.find((row) => row.getAttribute('data-failed') === '1');
    expect(failed).toBeTruthy();
    const style = failed?.getAttribute('style') || '';
    expect(style).toContain('--ds-error');
    expect(style).not.toMatch(/#[0-9a-fA-F]{3,6}/);
    // 非失败行不标
    expect(rows.filter((row) => row.getAttribute('data-failed') === '1')).toHaveLength(1);
  });
});

describe('T-405 · e 行详情：表格与时间线点开看到同一份内容', () => {
  it('e 同一事件在两个视图里的详情正文完全一致', () => {
    const events = sixEvents();
    const toolEvent = events[5];

    // ① 时间线：点开工具事件那一行
    seed(events);
    const first = render(<TracePanel />);
    const timelineCard = first.container.querySelector(
      `#trace-evt-${toolEvent.event_id} [role="button"]`,
    ) as HTMLElement;
    expect(timelineCard).toBeTruthy();
    fireEvent.click(timelineCard);
    const timelineDetail = screen.getByTestId('trace-event-detail').textContent || '';
    expect(timelineDetail).toContain('入参参数');
    expect(timelineDetail).toContain('http://127.0.0.1:5200');
    expect(timelineDetail).toContain('title: 梨最好食');
    cleanup();

    // ② 表格：点开同一条（另起一次挂载，避免沿用上一个视图的展开态）
    seed(events);
    render(<TracePanel />);
    openTable();
    const rows = screen.getAllByTestId('trace-table-row');
    const toolRow = rows[rowTexts('trace-cell-event').indexOf('TOOL CALL')];
    fireEvent.click(within(toolRow).getByTestId('trace-table-row-main'));
    const tableDetail = screen.getByTestId('trace-event-detail').textContent || '';

    expect(tableDetail).toBe(timelineDetail);
  });
});

describe('T-405 · f 用量胶囊渲染', () => {
  const withUsage = (): TraceEvent[] => [
    evt({ seq: 1, event_type: 'REQUEST_RECEIVED', started_at: T0 / 1000 }),
    evt({
      seq: 2, event_type: 'STEP_END', started_at: (T0 + 9_000) / 1000, completed_at: (T0 + 9_000) / 1000,
      metadata: { usage: { input_tokens: 1000, output_tokens: 123, cached_tokens: 0 } },
    }),
    evt({
      seq: 3, event_type: 'RUN_COMPLETED', started_at: (T0 + 9_000) / 1000, completed_at: (T0 + 9_000) / 1000,
      metadata: { timings: { t_gen_s: 10, t_first_token_s: 1.4 } },
    }),
  ];

  it('f 三枚胶囊数值正确，悬停带一句解释', () => {
    seed(withUsage());
    render(<TracePanel />);

    expect(screen.getByTestId('usage-capsule-speed').textContent).toBe('12.3 tok/s');
    expect(screen.getByTestId('usage-capsule-ttft').textContent).toBe('首字 1.4s');
    expect(screen.getByTestId('usage-capsule-cache').textContent).toBe('缓存 0%');
    expect(screen.getByTestId('usage-capsule-speed').getAttribute('title')).toContain('速度');
  });

  it('f 表格视图里也挂着同一组胶囊', () => {
    seed(withUsage());
    render(<TracePanel />);
    openTable();
    expect(screen.getByTestId('trace-usage-capsules')).toBeInTheDocument();
    expect(screen.getByTestId('usage-capsule-speed').textContent).toBe('12.3 tok/s');
  });
});

describe('T-405 · g 缺数据 ⇒ 对应胶囊不渲染（参数化）', () => {
  const cases: Array<{ name: string; events: TraceEvent[]; absent: string[]; present: string[] }> = [
    {
      name: 'g-1 无 usage ⇒ 没有速度/缓存，首字仍在',
      events: [
        evt({ seq: 1, event_type: 'REQUEST_RECEIVED', started_at: T0 / 1000 }),
        evt({ seq: 2, event_type: 'RUN_COMPLETED', metadata: { timings: { t_first_token_s: 1.4 } } }),
      ],
      absent: ['usage-capsule-speed', 'usage-capsule-cache'],
      present: ['usage-capsule-ttft'],
    },
    {
      name: 'g-2 无 timings 也无正文 ⇒ 没有首字/速度，缓存仍在',
      events: [
        evt({
          seq: 1, event_type: 'STEP_END',
          metadata: { usage: { input_tokens: 1000, output_tokens: 123, cached_tokens: 0 } },
        }),
      ],
      absent: ['usage-capsule-speed', 'usage-capsule-ttft'],
      present: ['usage-capsule-cache'],
    },
    {
      name: 'g-3 无缓存字段 ⇒ 没有缓存胶囊',
      events: [
        evt({ seq: 1, event_type: 'REQUEST_RECEIVED', started_at: T0 / 1000 }),
        evt({
          seq: 2, event_type: 'STEP_END',
          metadata: { usage: { input_tokens: 1000, output_tokens: 123 }, timings: { t_gen_s: 10, t_first_token_s: 1.4 } },
        }),
      ],
      absent: ['usage-capsule-cache'],
      present: ['usage-capsule-speed', 'usage-capsule-ttft'],
    },
    {
      name: 'g-4 一条数据都没有 ⇒ 整块不渲染',
      events: [evt({ seq: 1, event_type: 'REQUEST_RECEIVED' })],
      absent: ['usage-capsule-speed', 'usage-capsule-ttft', 'usage-capsule-cache'],
      present: [],
    },
  ];

  cases.forEach(({ name, events, absent, present }) => {
    it(name, () => {
      render(<TraceUsageCapsules events={events} />);
      absent.forEach((id) => expect(screen.queryByTestId(id)).toBeNull());
      present.forEach((id) => expect(screen.getByTestId(id)).toBeInTheDocument());
    });
  });
});
