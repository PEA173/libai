// @vitest-environment jsdom
/**
 * T-360：「轨迹」与「对话」完全不同步 → 同源。
 *
 * 这些用例不 mock 业务代码：真跑 aiChatStream（只把 fetch 换成桩 SSE 帧），
 * 断言的是**生产链路**的结果——同一个流既喂对话时间线（MessageTimelineItem）又投影成
 * 轨迹事件（useTraceStore.activeTrace.events）。所以「同源」不是靠约定，是被跑出来的。
 *
 * 覆盖：a 逐 kind 顺序/条数 · b 头部统计与时长 · c 收尾后无「进行中」· d error 收尾
 * · e 三档筛选 · f 中途断开 · g 复制 · h 与对话步骤卡同源 · 面板真实渲染。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { cleanup, render } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { aiChatStream, type MessageTimelineItem } from '../../../api/ai';
import { useTraceStore, type TraceEvent } from '../../../stores/useTraceStore';
import { TracePanel } from '../../TracePanel';
import { MessageTimelineBlock } from '../chat-renderer';
import {
  TRACE_EVENT,
  matchesQuickCategory,
  projectTrace,
  traceStats,
  traceToCopyText,
} from '../trace/traceProjection';

/* ---------- SSE 桩：帧格式与后端 emit() / _emit_trace() 完全一致 ---------- */

const dataFrame = (payload: Record<string, unknown>): string => 'data: ' + JSON.stringify(payload) + '\n\n';

const traceFrame = (payload: Record<string, unknown>): string =>
  'event: assistant_trace\ndata: ' + JSON.stringify({ type: 'assistant_trace', ...payload }) + '\n\n';

const requestReceived = (): string => traceFrame({
  trace_id: 'trace-1',
  request_id: 'req-1',
  generation_id: 'gen-1',
  event_id: 'ev-1',
  seq: 1,
  timestamp: Math.round(Date.now() / 1000),
  event_type: 'REQUEST_RECEIVED',
  stage: '',
  status: 'RUNNING',
  summary: '请求已接收',
  metadata: {},
  attempt: 0,
});

const turnFrames = (): string[] => [
  dataFrame({ type: 'status', phase: 'turn_start', turn: 1 }),
  dataFrame({ type: 'status', phase: 'step_start', turn: 1, step: 1 }),
];

const thinkingFrame = (): string => dataFrame({ type: 'thinking', content: '先看结构，再决定改哪里。' });

const toolFrames = (status = 'done'): string[] => [
  dataFrame({
    type: 'tool_call',
    tool: 'lzh_browser_open',
    tool_call_id: 'call-1',
    arguments: { url: 'http://127.0.0.1:5200' },
    summary: 'http://127.0.0.1:5200',
    kind: 'tool',
    status: 'running',
  }),
  dataFrame({
    type: 'tool_result',
    tool: 'lzh_browser_open',
    tool_call_id: 'call-1',
    status,
    result: status === 'done' ? 'title: 梨最好食' : '',
    duration_ms: 1200,
    ...(status === 'done' ? {} : { error: '读取失败' }),
  }),
];

const contentFrame = (): string => dataFrame({ type: 'content', content: '这是一段正文。' });

const stepEndFrame = (): string =>
  dataFrame({ type: 'status', phase: 'step_end', turn: 1, step: 1, usage: { input_tokens: 120, output_tokens: 45 } });

const turnEndFrame = (): string => dataFrame({ type: 'status', phase: 'turn_end', turn: 1 });

const doneFrame = (): string => dataFrame({ type: 'done', engine: 'dsh', elapsed_s: 3.2 });

/** 完整一轮：turn_start → step_start → thinking → tool_call → tool_result → content → step_end → turn_end → done */
const fullRunBody = (): string => [
  requestReceived(),
  ...turnFrames(),
  thinkingFrame(),
  ...toolFrames(),
  contentFrame(),
  stepEndFrame(),
  turnEndFrame(),
  doneFrame(),
].join('');

const errorRunBody = (): string => [
  requestReceived(),
  ...turnFrames(),
  thinkingFrame(),
  ...toolFrames('error'),
  dataFrame({ type: 'error', content: '模型服务暂时不可用，请稍后再试' }),
].join('');

/** 只到 tool_call：流提前结束（内核崩了/连接断了） */
const truncatedBody = (): string => [
  requestReceived(),
  ...turnFrames(),
  thinkingFrame(),
  toolFrames()[0],
].join('');

interface RunResult {
  timeline: MessageTimelineItem[];
  events: TraceEvent[];
  errors: string[];
}

async function runStream(body: string): Promise<RunResult> {
  useTraceStore.getState().clearTraceHistory();
  vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status: 200 })));
  let timeline: MessageTimelineItem[] = [];
  const errors: string[] = [];
  await new Promise<void>((resolve) => {
    aiChatStream([{ role: 'user', content: '帮我看一下这一章' }], {}, {
      onChunk: () => {},
      onThinking: () => {},
      onTimeline: (next) => { timeline = next; },
      onDone: (_usage, final) => {
        if (final?.timeline) timeline = final.timeline;
        resolve();
      },
      onError: (message) => { errors.push(message); resolve(); },
    });
  });
  vi.unstubAllGlobals();
  const events = useTraceStore.getState().activeTrace?.events ?? [];
  return { timeline, events, errors };
}

const typesOf = (events: TraceEvent[]): string[] => events.map((e) => e.event_type);

const itemRows = (events: TraceEvent[]): TraceEvent[] =>
  events.filter((e) => e.stage === 'thinking' || e.stage === 'tool' || e.stage === 'content');

beforeEach(() => {
  cleanup();
  useTraceStore.getState().clearTraceHistory();
});

describe('T-360 a：内核流事件逐条进轨迹', () => {
  it('完整一轮：事件类型逐个对得上，条数与顺序不丢不错', async () => {
    const { events } = await runStream(fullRunBody());
    expect(typesOf(events)).toEqual([
      TRACE_EVENT.REQUEST,
      TRACE_EVENT.TURN_START,
      TRACE_EVENT.STEP_START,
      TRACE_EVENT.THINKING,
      TRACE_EVENT.TOOL_CALL,
      TRACE_EVENT.CONTENT,
      TRACE_EVENT.STEP_END,
      TRACE_EVENT.TURN_END,
      TRACE_EVENT.RUN_COMPLETED,
    ]);
    expect(events).toHaveLength(9);
  });

  it('思考/工具/正文条目带字数、参数摘要、结果与耗时；步结束带 token 用量', async () => {
    const { events } = await runStream(fullRunBody());
    const thinking = events.find((e) => e.event_type === TRACE_EVENT.THINKING);
    // '先看结构，再决定改哪里。' 是 12 个字（含句号）；投影按 text.length 计数，
    // 与下面「正文 7 字」（'这是一段正文。' = 7）同一口径。原断言写的 11 是笔误。
    expect(thinking?.summary).toBe('思考 12 字');
    expect(thinking?.metadata.thinking).toBe('先看结构，再决定改哪里。');

    const tool = events.find((e) => e.event_type === TRACE_EVENT.TOOL_CALL);
    expect(tool?.summary).toContain('lzh_browser_open');
    expect(tool?.summary).toContain('http://127.0.0.1:5200');
    expect(tool?.metadata.arguments).toEqual({ url: 'http://127.0.0.1:5200' });
    expect(tool?.metadata.result).toBe('title: 梨最好食');
    expect(tool?.duration_ms).toBe(1200);
    expect(tool?.status).toBe('COMPLETED');

    const content = events.find((e) => e.event_type === TRACE_EVENT.CONTENT);
    expect(content?.summary).toBe('正文 7 字');

    const stepEnd = events.find((e) => e.event_type === TRACE_EVENT.STEP_END);
    expect(stepEnd?.summary).toContain('输入 120');
    expect(stepEnd?.summary).toContain('输出 45');
  });
});

describe('T-360 b：头部统计', () => {
  it('调用 = tool_call 数（非 0）、轮次 = turn 数、时长 > 0', async () => {
    const { events } = await runStream(fullRunBody());
    const stats = traceStats(events);
    expect(stats.callCount).toBe(1);
    expect(stats.turnCount).toBe(1);
    expect(stats.durationMs).toBeGreaterThan(0);
    expect(stats.running).toBe(false);
  });

  it('时长：进行中每秒增长，收尾后定格（不再随时间变化）', async () => {
    const running = projectTrace({
      timeline: [{ kind: 'thinking', text: '思考一段' }],
      itemSeq: [2],
      itemAt: [2000],
      markers: [{ kind: 'turn_start', at: 1000, seq: 1, turn: 1 }],
      status: 'running',
      startedAt: 1000,
      requestId: 'r',
      traceId: 't',
      generationId: 'g',
    });
    expect(traceStats(running, 4000).durationMs).toBe(3000);
    expect(traceStats(running, 7000).durationMs).toBe(6000);

    const { events } = await runStream(fullRunBody());
    const frozen = traceStats(events, Date.now() + 60_000).durationMs;
    expect(frozen).toBe(traceStats(events).durationMs);
  });
});

describe('T-360 c：done 之后不许再挂「进行中」', () => {
  it('全部条目落定为完成/取消，REQUEST RECEIVED 也收尾', async () => {
    const { events } = await runStream(fullRunBody());
    expect(events.filter((e) => String(e.status).toUpperCase() === 'RUNNING')).toHaveLength(0);
    const request = events[0];
    expect(request.event_type).toBe(TRACE_EVENT.REQUEST);
    expect(request.status).toBe('COMPLETED');
    const terminal = events[events.length - 1];
    expect(terminal.event_type).toBe(TRACE_EVENT.RUN_COMPLETED);
    expect(terminal.status).toBe('COMPLETED');
  });
});

describe('T-360 d：error ⇒ 失败条目 + 整轮失败', () => {
  it('工具失败条目 + RUN_ERROR 收尾，且没有进行中', async () => {
    const { events } = await runStream(errorRunBody());
    const tool = events.find((e) => e.event_type === TRACE_EVENT.TOOL_CALL);
    expect(tool?.status).toBe('FAILED');
    const terminal = events[events.length - 1];
    expect(terminal.event_type).toBe(TRACE_EVENT.RUN_ERROR);
    expect(terminal.status).toBe('FAILED');
    expect(terminal.summary).toBe('本轮失败');
    expect(String(terminal.metadata.error)).toContain('模型服务暂时不可用');
    expect(events[0].status).toBe('FAILED');
    expect(events.filter((e) => String(e.status).toUpperCase() === 'RUNNING')).toHaveLength(0);
  });
});

describe('T-360 e：三档筛选对得上新 kind', () => {
  it('「工具」只剩工具条目（调用 + 结果合成一条）', async () => {
    const { events } = await runStream(fullRunBody());
    const filtered = events.filter((e) => matchesQuickCategory(e, 'tools'));
    expect(filtered.map((e) => e.event_type)).toEqual([TRACE_EVENT.TOOL_CALL]);
  });

  it('「思考」只剩思考条目', async () => {
    const { events } = await runStream(fullRunBody());
    const filtered = events.filter((e) => matchesQuickCategory(e, 'thinking'));
    expect(filtered.map((e) => e.event_type)).toEqual([TRACE_EVENT.THINKING]);
  });

  it('「异常」= 失败的工具结果 + 整轮失败', async () => {
    const { events } = await runStream(errorRunBody());
    const filtered = events.filter((e) => matchesQuickCategory(e, 'errors'));
    // 首行 REQUEST_RECEIVED 在整轮失败时也落定为 FAILED（见上一条用例 d：
    // 「REQUEST RECEIVED 也收尾」），所以「异常」筛选必然含它 —— 这是"谁失败了看谁"，
    // 不是多出来的假条目。
    expect(filtered.map((e) => e.event_type)).toEqual([
      TRACE_EVENT.REQUEST,
      TRACE_EVENT.TOOL_CALL,
      TRACE_EVENT.RUN_ERROR,
    ]);
  });
});

describe('T-360 f：流中途断开', () => {
  it('保留已收到的事件，收尾为中断，不卡「进行中」', async () => {
    const { events, timeline } = await runStream(truncatedBody());
    expect(typesOf(events)).toEqual([
      TRACE_EVENT.REQUEST,
      TRACE_EVENT.TURN_START,
      TRACE_EVENT.STEP_START,
      TRACE_EVENT.THINKING,
      TRACE_EVENT.TOOL_CALL,
      TRACE_EVENT.RUN_INTERRUPTED,
    ]);
    expect(timeline.length).toBe(2);
    const terminal = events[events.length - 1];
    expect(terminal.summary).toContain('中断');
    expect(terminal.status).toBe('FAILED');
    expect(events.some((e) => String(e.status).toUpperCase() === 'RUNNING')).toBe(false);
    // 断在半路的工具条目落定为「已取消」，不是永远进行中
    expect(events.find((e) => e.event_type === TRACE_EVENT.TOOL_CALL)?.status).toBe('CANCELLED');
  });
});

describe('T-360 g：复制轨迹', () => {
  it('复制文本包含新事件（思考/工具/正文/完成）', async () => {
    const { events } = await runStream(fullRunBody());
    const text = traceToCopyText(events);
    expect(text).toContain('"event_type": "THINKING"');
    expect(text).toContain('"event_type": "TOOL_CALL"');
    expect(text).toContain('"event_type": "CONTENT"');
    expect(text).toContain('"event_type": "RUN_COMPLETED"');
    expect(text).toContain('lzh_browser_open');
  });
});

describe('T-360 h：与对话步骤卡同源', () => {
  it('同一条流：轨迹条目与对话时间线数量/顺序一致（不是两套解析）', async () => {
    const { events, timeline } = await runStream(fullRunBody());
    const rows = itemRows(events);
    expect(rows).toHaveLength(timeline.length);
    expect(rows.map((e) => e.stage)).toEqual(
      timeline.map((item) => (item.kind === 'text' ? 'content' : item.kind)),
    );

    // 对话步骤卡（同一份 timeline 渲染）与轨迹里的思考/工具条目一一对应
    const conversationSteps = timeline.filter((item) => item.kind !== 'text');
    const traceSteps = rows.filter((e) => e.stage !== 'content');
    expect(traceSteps).toHaveLength(conversationSteps.length);
    const markup = renderToStaticMarkup(
      <MessageTimelineBlock timeline={timeline} isDark={false} isStreaming={false} contentClassName="ai-message-content" />,
    );
    expect((markup.match(/data-testid="assistant-step"/g) || []).length).toBe(conversationSteps.length);
    expect(markup).toContain('lzh_browser_open');
  });
});

describe('T-360 面板：轨迹页真实渲染', () => {
  /**
   * 面板读的是 useTraceStore（zustand v5）。v5 的 useSyncExternalStore 在"服务端快照"
   * 里取的是 getInitialState()，所以 renderToStaticMarkup 永远看不到挂载后写入的事件
   * —— 那不是面板的 bug，是"用 SSR 测订阅式组件"这件事本身不成立（会恒等于空态
   * 「暂无轨迹数据」）。这里改成真 DOM 渲染（同仓 components/__tests__/TracePanel.test.tsx
   * 的既有做法），断言的就是用户在面板里看到的那一份。
   */
  it('一轮问答后轨迹页把思考/工具/正文/完成都画出来，且没有「进行中」', async () => {
    const { events } = await runStream(fullRunBody());
    const { container } = render(<TracePanel />);
    const text = container.textContent || '';
    expect(container.querySelectorAll('[id^="trace-evt-"]').length).toBe(events.length);
    expect(text).toContain('TURN START');
    expect(text).toContain('THINKING');
    expect(text).toContain('TOOL CALL');
    expect(text).toContain('CONTENT');
    expect(text).toContain('RUN COMPLETED');
    expect(text).toContain('思考 12 字');
    // 「进行中」在面板底部是一颗**静态状态图例**（完成 / 失败 / 进行中），不是某条事件的现状；
    // 这里要断言的是"没有任何一条事件还挂着进行中"，所以逐行看，而不是全文 grep。
    const rows = Array.from(container.querySelectorAll('[id^="trace-evt-"]'));
    for (const row of rows) expect(row.textContent || '').not.toContain('进行中');
  });
});
