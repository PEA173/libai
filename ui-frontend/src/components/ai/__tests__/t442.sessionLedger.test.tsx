// @vitest-environment jsdom
/**
 * T-442 · 轨迹改成会话账本（④）+ 业务审计台账退到「详细日志」二级入口
 *
 * 用户原话：「轨迹改成会话账本：按轮列 输入/输出/思考/模型/工具调用与结果/耗时；
 * 现有业务审计台账移到「详细日志」二级入口（不删，排障要用）」。
 *
 * 本文件锁六件事：
 *  a) 按轮分组：一个 turn 一行，按轮号升序；
 *  b) 输入：只认面板交进来的真实用户原话（第 N 轮取第 N 条），没给就是空字符串（不编）；
 *  c) 输出 / 思考：按到达序拼接，不重排、不丢段；
 *  d) 模型：面板给什么写什么，没选模型就空字符串；
 *  e) 工具调用与结果：名字 / 状态 / 参数 / 结果 / 这个调用自己的耗时都留着；
 *  f) 耗时：只由 turn_start→turn_end 的真实时间戳算；没收到收尾事件就是 null（不猜）；
 *  加 g) 二级入口：账本页头那颗「详细日志」后面才是原来的业务审计台账，不新开一级导航。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

// P1-8：内核原样账 pane 用 client 拉 /agent/ledger/{id}——这里统一 mock，用例内按需改返回值
const kernelGet = vi.fn();
vi.mock('@/api/client', () => ({
  default: { get: (...args: unknown[]) => kernelGet(...args) },
}));
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { buildSessionLedger, ledgerSeconds, type LedgerToolCall } from '../sessionLedger';
import { SessionLedgerView } from '../SessionLedgerView';
import { useTraceStore, type TraceEvent } from '../../../stores/useTraceStore';
import { TRACE_EVENT } from '../trace/traceProjection';
import {
  LEDGER_EMPTY,
  LEDGER_FIELD_ELAPSED,
  LEDGER_FIELD_INPUT,
  LEDGER_FIELD_MODEL,
  LEDGER_FIELD_OUTPUT,
  LEDGER_FIELD_THINKING,
  LEDGER_FIELD_TOOLS,
  LEDGER_NO_INPUT,
  LEDGER_NO_MODEL,
  LEDGER_NO_TOOLS,
  LEDGER_TITLE,
  ledgerTurnTitle,
} from '../../../design-system/copy/plainCopy';

let seq = 0;

interface EvOpts {
  at: number;
  turn?: number;
  metadata?: Record<string, unknown>;
  status?: string;
  summary?: string;
  durationMs?: number;
}

/** 造一条与 projectTrace 同形的轨迹事件（字段一个不少，测试不靠 as any） */
function ev(type: string, opts: EvOpts): TraceEvent {
  seq += 1;
  const metadata: Record<string, unknown> = { ...(opts.metadata || {}) };
  if (typeof opts.turn === 'number') metadata.turn = opts.turn;
  return {
    trace_id: 'trace-1',
    request_id: 'req-1',
    generation_id: 'gen-1',
    event_id: 'ev-' + seq,
    seq,
    timestamp: opts.at,
    event_type: type,
    stage: type.toLowerCase(),
    status: opts.status || 'COMPLETED',
    summary: opts.summary || '',
    metadata,
    duration_ms: opts.durationMs,
    attempt: 1,
  };
}

function setTrace(events: TraceEvent[]) {
  useTraceStore.setState({
    activeTrace: {
      id: 'trace-1',
      request_id: 'req-1',
      generation_id: 'gen-1',
      trace_id: 'trace-1',
      events,
      createdAt: 0,
      updatedAt: 0,
      isActive: false,
    },
  });
}

beforeEach(() => {
  seq = 0;
  setTrace([]);
});

afterEach(() => {
  cleanup();
  useTraceStore.setState({ activeTrace: null });
});

describe('T-442 a/b/c · 纯函数：按轮分组与三栏内容', () => {
  it('a) 两个 turn 的事件 ⇒ 两行账，按轮号升序（不按到达序乱排）', () => {
    const ledger = buildSessionLedger([
      ev(TRACE_EVENT.TURN_START, { at: 1000, turn: 1 }),
      ev(TRACE_EVENT.CONTENT, { at: 1100, turn: 1, metadata: { text: '第一轮回答。' } }),
      ev(TRACE_EVENT.TURN_END, { at: 2000, turn: 1 }),
      ev(TRACE_EVENT.TURN_START, { at: 3000, turn: 2 }),
      ev(TRACE_EVENT.CONTENT, { at: 3100, turn: 2, metadata: { text: '第二轮回答。' } }),
      ev(TRACE_EVENT.TURN_END, { at: 4000, turn: 2 }),
    ]);
    expect(ledger.map((t) => t.turn)).toEqual([1, 2]);
    expect(ledger[0].output).toBe('第一轮回答。');
    expect(ledger[1].output).toBe('第二轮回答。');
  });

  it('b) 输入只认面板交进来的真实原话；没给就是空字符串（不编一条出来）', () => {
    const events = [
      ev(TRACE_EVENT.TURN_START, { at: 1, turn: 1 }),
      ev(TRACE_EVENT.TURN_END, { at: 2, turn: 1 }),
    ];
    expect(buildSessionLedger(events)[0].input).toBe('');
    const withPrompts = buildSessionLedger(events, { prompts: ['第一句问话', '第二句问话'] });
    expect(withPrompts[0].input).toBe('第一句问话');
  });

  it('c) 输出与思考：多段按到达序拼接，不重排、不丢段', () => {
    const ledger = buildSessionLedger([
      ev(TRACE_EVENT.TURN_START, { at: 1, turn: 1 }),
      ev(TRACE_EVENT.THINKING, { at: 2, turn: 1, metadata: { thinking: '先看伏笔。' } }),
      ev(TRACE_EVENT.CONTENT, { at: 3, turn: 1, metadata: { text: '第一段。' } }),
      ev(TRACE_EVENT.THINKING, { at: 4, turn: 1, metadata: { thinking: '再核对时间线。' } }),
      ev(TRACE_EVENT.CONTENT, { at: 5, turn: 1, metadata: { text: '第二段。' } }),
      ev(TRACE_EVENT.TURN_END, { at: 6, turn: 1 }),
    ]);
    expect(ledger[0].output).toBe('第一段。第二段。');
    expect(ledger[0].thinking).toEqual(['先看伏笔。', '再核对时间线。']);
  });
});

describe('T-442 d/e/f · 纯函数：模型、工具调用与结果、耗时', () => {
  it('d) 模型照面板给的真值写；没给就是空字符串', () => {
    const events = [
      ev(TRACE_EVENT.TURN_START, { at: 1, turn: 1 }),
      ev(TRACE_EVENT.TURN_END, { at: 2, turn: 1 }),
    ];
    expect(buildSessionLedger(events)[0].model).toBe('');
    expect(buildSessionLedger(events, { model: 'deepseek-chat' })[0].model).toBe('deepseek-chat');
  });

  it('e) 工具调用：名字 / 状态 / 参数 / 结果 / 自己的耗时都留着（耗时从工具行搬到了账本）', () => {
    const ledger = buildSessionLedger([
      ev(TRACE_EVENT.TURN_START, { at: 1, turn: 1 }),
      ev(TRACE_EVENT.TOOL_CALL, {
        at: 2,
        turn: 1,
        status: 'COMPLETED',
        summary: 'win_bash · 查目录',
        metadata: { tool: 'win_bash', arguments: { command: 'ls' }, result: 'a.ts b.ts', duration_ms: 1500 },
      }),
      ev(TRACE_EVENT.TOOL_CALL, {
        at: 3,
        turn: 1,
        status: 'FAILED',
        summary: 'win_bash · 跑测试',
        metadata: { tool: 'win_bash', arguments: { command: 'npm test' }, result: 'exit 2' },
      }),
      ev(TRACE_EVENT.TURN_END, { at: 4, turn: 1 }),
    ]);
    const tools: LedgerToolCall[] = ledger[0].tools;
    expect(tools).toHaveLength(2);
    expect(tools[0].name).toBe('win_bash');
    expect(tools[0].status).toBe('ok');
    expect(tools[0].argumentsText).toContain('"command": "ls"');
    expect(tools[0].resultText).toBe('a.ts b.ts');
    expect(tools[0].durationMs).toBe(1500);
    expect(tools[1].status).toBe('failed');
    expect(tools[1].durationMs).toBeNull();
  });

  it('f) 耗时只由 turn_start→turn_end 的真时间戳算；没收到收尾就是 null（不猜）', () => {
    const done = buildSessionLedger([
      ev(TRACE_EVENT.TURN_START, { at: 1000, turn: 1 }),
      ev(TRACE_EVENT.CONTENT, { at: 1500, turn: 1, metadata: { text: '答。' } }),
      ev(TRACE_EVENT.TURN_END, { at: 4500, turn: 1 }),
    ]);
    expect(done[0].elapsedMs).toBe(3500);
    expect(ledgerSeconds(done[0])).toBe(3.5);
    expect(done[0].running).toBe(false);

    const open = buildSessionLedger([
      ev(TRACE_EVENT.TURN_START, { at: 1000, turn: 1 }),
      ev(TRACE_EVENT.CONTENT, { at: 1500, turn: 1, metadata: { text: '还在写' } }),
    ]);
    expect(open[0].elapsedMs).toBeNull();
    expect(ledgerSeconds(open[0])).toBeNull();
    expect(open[0].running).toBe(true);
  });

  it('老链路事件（不是这条流的投影）不参与账本：没有可用内容就返回空数组', () => {
    expect(buildSessionLedger([
      ev('REQUEST_RECEIVED', { at: 1 }),
      ev('SOMETHING_ELSE', { at: 2, metadata: { text: '不算正文' } }),
    ])).toEqual([]);
    expect(buildSessionLedger(null)).toEqual([]);
    expect(buildSessionLedger(undefined)).toEqual([]);
  });
});

describe('T-442 · 账本页 DOM', () => {
  const events = () => [
    ev(TRACE_EVENT.TURN_START, { at: 1000, turn: 1 }),
    ev(TRACE_EVENT.THINKING, { at: 1100, turn: 1, metadata: { thinking: '先看伏笔有没有回收。' } }),
    ev(TRACE_EVENT.TOOL_CALL, {
      at: 1200,
      turn: 1,
      status: 'COMPLETED',
      summary: 'lzh_read_chapter · 读第 3 章',
      metadata: { tool: 'lzh_read_chapter', arguments: { chapter: 3 }, result: '正文…', duration_ms: 800 },
    }),
    ev(TRACE_EVENT.CONTENT, { at: 1300, turn: 1, metadata: { text: '回收了两处伏笔。' } }),
    ev(TRACE_EVENT.TURN_END, { at: 3500, turn: 1 }),
  ];

  it('一轮 = 一张卡：输入/输出/思考/模型/工具/耗时 六栏都在，值是真实内容', () => {
    setTrace(events());
    render(<SessionLedgerView model="deepseek-chat" prompts={['伏笔收了吗？']} />);

    expect(screen.getByTestId('assistant-ledger')).toBeInTheDocument();
    expect(screen.getAllByTestId('assistant-ledger-turn')).toHaveLength(1);
    expect(screen.getByTestId('assistant-ledger-turn')).toHaveAttribute('data-turn', '1');
    expect(screen.getByText(ledgerTurnTitle(1))).toBeInTheDocument();

    expect(screen.getByTestId('assistant-ledger-input').textContent).toBe('伏笔收了吗？');
    expect(screen.getByTestId('assistant-ledger-output').textContent).toContain('回收了两处伏笔。');
    expect(screen.getByTestId('assistant-ledger-thinking').textContent).toContain('先看伏笔有没有回收。');
    expect(screen.getByTestId('assistant-ledger-model').textContent).toBe('deepseek-chat');
    expect(screen.getByTestId('assistant-ledger-tools').textContent).toContain('lzh_read_chapter');
    expect(screen.getByTestId('assistant-ledger-elapsed').textContent).toBe('用时 2.5 秒');

    // 六个字段名都对得上（文案来自 plainCopy，不在组件里手写）
    [LEDGER_FIELD_INPUT, LEDGER_FIELD_OUTPUT, LEDGER_FIELD_THINKING, LEDGER_FIELD_MODEL, LEDGER_FIELD_TOOLS, LEDGER_FIELD_ELAPSED]
      .forEach((label) => expect(document.body.textContent).toContain(label));
  });

  it('工具行点开才给参数/结果/耗时（默认收起，不占版面）', () => {
    setTrace(events());
    render(<SessionLedgerView model="deepseek-chat" prompts={['伏笔收了吗？']} />);
    expect(screen.queryByTestId('assistant-ledger-tool-detail')).toBeNull();
    fireEvent.click(screen.getByTestId('assistant-ledger-tool-name'));
    const detail = screen.getByTestId('assistant-ledger-tool-detail');
    expect(detail.textContent).toContain('"chapter": 3');
    expect(detail.textContent).toContain('正文…');
    expect(screen.getByTestId('assistant-ledger-tool-duration').textContent).toBe('耗时：用时 0.8 秒');
  });

  it('面板交不出输入/模型时就照实说没有，不编占位数字', () => {
    setTrace(events());
    render(<SessionLedgerView />);
    expect(screen.getByTestId('assistant-ledger-input').textContent).toBe(LEDGER_NO_INPUT);
    expect(screen.getByTestId('assistant-ledger-model').textContent).toBe(LEDGER_NO_MODEL);
  });

  it('没有可记账的事件：空态一句话，标题与「详细日志」入口仍在', () => {
    setTrace([]);
    render(<SessionLedgerView />);
    expect(screen.getByTestId('assistant-ledger-empty').textContent).toBe(LEDGER_EMPTY);
    expect(screen.getByText(LEDGER_TITLE)).toBeInTheDocument();
    expect(screen.getByTestId('assistant-ledger-detail-toggle')).toBeInTheDocument();
    expect(screen.queryAllByTestId('assistant-ledger-turn')).toHaveLength(0);
  });

  it('业务审计台账退到二级入口后面：点开才有，且不新开一级导航', () => {
    setTrace(events());
    render(<SessionLedgerView />);
    expect(screen.queryByTestId('assistant-ledger-detail-pane')).toBeNull();

    fireEvent.click(screen.getByTestId('assistant-ledger-detail-toggle'));
    expect(screen.getByTestId('assistant-ledger-detail-pane')).toBeInTheDocument();
    // 二级入口打开时账本让位（同一时刻只有一个视图，不叠罗汉）
    expect(screen.queryByTestId('assistant-ledger')).toBeNull();

    // 再点一次回账本
    fireEvent.click(screen.getByTestId('assistant-ledger-detail-toggle'));
    expect(screen.getByTestId('assistant-ledger')).toBeInTheDocument();
    expect(screen.queryByTestId('assistant-ledger-detail-pane')).toBeNull();
  });

  it('没有工具调用的一轮：写明「这一轮没有工具调用」，不渲染空壳工具行', () => {
    setTrace([
      ev(TRACE_EVENT.TURN_START, { at: 1, turn: 1 }),
      ev(TRACE_EVENT.TURN_END, { at: 2, turn: 1 }),
    ]);
    render(<SessionLedgerView />);
    expect(screen.getByTestId('assistant-ledger-tools').textContent).toBe(LEDGER_NO_TOOLS);
    expect(screen.queryByTestId('assistant-ledger-tool')).toBeNull();
  });
});


// ---------------------------------------------------------------- P1-8 · 内核原样账
describe('P1-8 · 内核原样账入口（与 DSH session log 逐条对应的那份）', () => {
  beforeEach(() => {
    kernelGet.mockReset();
  });

  it('给 chatSessionId 才有入口；点开渲染聚合段与导出链接，不编数据', async () => {
    kernelGet.mockResolvedValueOnce({
      data: {
        found: true,
        count: 6,
        segments: [
          { kind: 'system', event_type: 'session', event: { type: 'session', session_id: 's1' } },
          { kind: 'message', event_type: 'thinking', text: '先想一下', chars: 4, seq_start: 2, seq_end: 3 },
          { kind: 'message', event_type: 'assistant_text', text: '水的沸点是100°C。', chars: 11, seq_start: 4, seq_end: 5 },
        ],
      },
    });
    render(<SessionLedgerView chatSessionId="chat-x" />);
    // 给了会话键 ⇒ 入口一直在页头（不依赖账本里有没有轮次）
    const toggle = screen.getByTestId('assistant-ledger-kernel-toggle');
    expect(toggle).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(await screen.findByTestId('assistant-kernel-ledger')).toBeInTheDocument();
    expect(screen.getByText('先想一下')).toBeInTheDocument();
    expect(screen.getByText('水的沸点是100°C。')).toBeInTheDocument();
    expect(screen.getByText(/共 6 条原始事件/)).toBeInTheDocument();
    const link = screen.getByTestId('assistant-kernel-ledger-export');
    expect(link.getAttribute('href')).toBe('/api/agent/ledger/chat-x/export');
    expect(kernelGet).toHaveBeenCalledWith('/agent/ledger/chat-x');
  });

  it('没给 chatSessionId：入口整个隐藏（能用的才展示，不给空壳）', () => {
    setTrace([]);
    render(<SessionLedgerView />);
    expect(screen.queryByTestId('assistant-ledger-kernel-toggle')).toBeNull();
  });

  it('内核账读取失败：如实显示失败文案，不编一份账', async () => {
    kernelGet.mockRejectedValueOnce(new Error('network down'));
    render(<SessionLedgerView chatSessionId="chat-y" />);
    fireEvent.click(screen.getByTestId('assistant-ledger-kernel-toggle'));
    expect(await screen.findByText('账本读取失败，请稍后再试。')).toBeInTheDocument();
  });
});
