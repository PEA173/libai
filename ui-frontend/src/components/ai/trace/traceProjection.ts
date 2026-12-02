/**
 * T-360：轨迹面板的唯一数据源投影。
 *
 * 背景（根因见 docs/T-360-轨迹与对话同步.md）：
 * 轨迹面板读的是 useTraceStore 里由后端 TraceEventBus 推的 assistant_trace 帧；
 * 而助手改成内核（DSH）真流式之后，那一层只发得出 REQUEST_RECEIVED，其余
 * thinking / tool_call / tool_result / status / content / done 全是**另一条** SSE 事件流
 * （api/ai.ts 里已经解析成 MessageTimelineItem[]，供对话步骤卡渲染）。
 * 于是轨迹永远停在「收到请求」，且没有任何一帧把状态收尾 ⇒ 永久「进行中」。
 *
 * 本模块把「对话用的同一条时间线」投影成轨迹事件（纯函数，无副作用）：
 *   MessageTimelineItem（对话步骤卡数据源） ──projectTrace──▶ TraceEvent[]（轨迹面板数据源）
 * 解析只做一次（appendTimelineEvent），这里只做投影 ⇒ 两处不会再有第二套解析。
 * 轮次/步/token 用量来自同一流里的 status 帧（对话侧不消费，随投影一并成为标记行）。
 */
import type { MessageTimelineItem } from '../../../api/ai';
import type { TraceEvent } from '../../../stores/useTraceStore';

/** status 帧里的阶段（内核 --json 的 turn/step 生命周期） */
export type TraceMarkerKind = 'turn_start' | 'turn_end' | 'step_start' | 'step_end';

export interface TraceMarker {
  kind: TraceMarkerKind;
  /** 到达时间（epoch ms） */
  at: number;
  /** 到达序：与时间线条目共用同一个递增计数器 */
  seq: number;
  turn?: number | null;
  step?: number | null;
  usage?: Record<string, unknown> | null;
}

/** 整轮状态：running 进行中 / completed 正常收尾 / failed 出错 / interrupted 流提前结束 */
export type TraceRunStatus = 'running' | 'completed' | 'failed' | 'interrupted';

export interface TraceProjectionInput {
  /** 对话步骤卡的同一份时间线（唯一数据源） */
  timeline: MessageTimelineItem[];
  /** 与 timeline 等长：每条时间线条目的到达序 */
  itemSeq: number[];
  /** 与 timeline 等长：每条时间线条目首次到达的时间（epoch ms） */
  itemAt: number[];
  markers: TraceMarker[];
  status: TraceRunStatus;
  /** 本轮开始时间（epoch ms） */
  startedAt: number;
  /** 收尾时间（epoch ms）；进行中传 undefined */
  endedAt?: number;
  requestId: string;
  traceId: string;
  /** 基础 generation_id：每轮会在其后拼 :tN，供面板按轮分组 */
  generationId: string;
  /** 失败/中断时的原因（中性人话，来自 error 帧） */
  errorMessage?: string;
}

const TERMINAL_TYPES = new Set(['RUN_COMPLETED', 'RUN_ERROR', 'RUN_INTERRUPTED']);

/** 轨迹事件类型（大写事件名，沿用面板的 EVENT_TYPE 展示口径） */
export const TRACE_EVENT = {
  REQUEST: 'REQUEST_RECEIVED',
  TURN_START: 'TURN_START',
  TURN_END: 'TURN_END',
  STEP_START: 'STEP_START',
  STEP_END: 'STEP_END',
  THINKING: 'THINKING',
  TOOL_CALL: 'TOOL_CALL',
  CONTENT: 'CONTENT',
  RUN_COMPLETED: 'RUN_COMPLETED',
  RUN_ERROR: 'RUN_ERROR',
  RUN_INTERRUPTED: 'RUN_INTERRUPTED',
} as const;

const EVENT_TYPES: ReadonlySet<string> = new Set(Object.values(TRACE_EVENT));

/** 是否是本模块产出的轨迹事件（老链路事件不参与新口径统计） */
export function isStreamTraceEvent(event: TraceEvent): boolean {
  return EVENT_TYPES.has(String(event.event_type || '').toUpperCase());
}

function seconds(ms: number | undefined): number | undefined {
  return typeof ms === 'number' && Number.isFinite(ms) ? ms / 1000 : undefined;
}

function textLength(text: string | undefined): number {
  return typeof text === 'string' ? text.length : 0;
}

const INPUT_TOKEN_KEYS: ReadonlyArray<string> = ['input_tokens', 'prompt_tokens', 'inputTokens', 'promptTokens'];
const OUTPUT_TOKEN_KEYS: ReadonlyArray<string> = ['output_tokens', 'completion_tokens', 'outputTokens', 'completionTokens'];

/**
 * status 帧的 phase → 轨迹标记类型。
 * 内核（dsh-headless json-stream）目前发 turn_start / step_start / turn_end / step_end，
 * 这里按「词根 + 起止词」判定，免得内核改叫 begin/finish 就整条轨迹丢掉轮次。
 */
export function markerKindOfPhase(phase: string): TraceMarkerKind | null {
  const text = String(phase || '').toLowerCase();
  if (!text) return null;
  const isStart = text.includes('start') || text.includes('begin');
  const isEnd = text.includes('end') || text.includes('finish') || text.includes('complete');
  if (text.includes('turn') && isStart) return 'turn_start';
  if (text.includes('turn') && isEnd) return 'turn_end';
  if (text.includes('step') && isStart) return 'step_start';
  if (text.includes('step') && isEnd) return 'step_end';
  return null;
}

function pickNumber(obj: Record<string, unknown>, keys: ReadonlyArray<string>): number | null {
  for (const key of keys) {
    const value = obj[key];
    if (typeof value === 'number' && Number.isFinite(value)) return value;
  }
  return null;
}

/** token 用量摘要：只认真实字段，缺就不写（不编数字） */
function usageText(usage: Record<string, unknown> | null | undefined): string {
  if (!usage || typeof usage !== 'object') return '';
  let input = pickNumber(usage, INPUT_TOKEN_KEYS);
  let output = pickNumber(usage, OUTPUT_TOKEN_KEYS);
  for (const value of Object.values(usage)) {
    if (value && typeof value === 'object') {
      const nested = value as Record<string, unknown>;
      if (input == null) input = pickNumber(nested, INPUT_TOKEN_KEYS);
      if (output == null) output = pickNumber(nested, OUTPUT_TOKEN_KEYS);
    }
  }
  const parts: string[] = [];
  if (input != null) parts.push('输入 ' + input);
  if (output != null) parts.push('输出 ' + output);
  return parts.length ? ' · ' + parts.join(' / ') + ' tokens' : '';
}

interface Draft {
  /** 到达序（决定展示顺序）；首行 REQUEST 用 -1，收尾行用极大值 */
  seq: number;
  at: number;
  event_type: string;
  status: string;
  summary: string;
  stage?: string;
  metadata: Record<string, unknown>;
  /** 后端实测耗时（工具结果带回来）；缺省时按相邻事件间距推算 */
  durationMs?: number;
  turn: number;
}

function draftFromMarker(marker: TraceMarker, turn: number): Draft {
  if (marker.kind === 'turn_start') {
    return {
      seq: marker.seq,
      at: marker.at,
      turn,
      event_type: TRACE_EVENT.TURN_START,
      status: 'COMPLETED',
      stage: 'turn',
      summary: '第 ' + turn + ' 轮开始',
      metadata: { turn },
    };
  }
  if (marker.kind === 'turn_end') {
    return {
      seq: marker.seq,
      at: marker.at,
      turn,
      event_type: TRACE_EVENT.TURN_END,
      status: 'COMPLETED',
      stage: 'turn',
      summary: '第 ' + turn + ' 轮结束',
      metadata: { turn },
    };
  }
  const step = typeof marker.step === 'number' ? marker.step : null;
  const stepText = step != null ? '第 ' + step + ' 步' : '步';
  return {
    seq: marker.seq,
    at: marker.at,
    turn,
    stage: 'step',
    status: 'COMPLETED',
    event_type: marker.kind === 'step_start' ? TRACE_EVENT.STEP_START : TRACE_EVENT.STEP_END,
    summary: marker.kind === 'step_start' ? stepText + '开始' : stepText + '结束' + usageText(marker.usage),
    metadata: { turn, step, usage: marker.usage ?? null },
  };
}

function draftFromItem(item: MessageTimelineItem, seq: number, at: number, turn: number): Draft {
  if (item.kind === 'thinking') {
    return {
      seq,
      at,
      turn,
      event_type: TRACE_EVENT.THINKING,
      status: 'COMPLETED',
      stage: 'thinking',
      summary: '思考 ' + textLength(item.text) + ' 字',
      metadata: { chars: textLength(item.text), thinking: item.text },
    };
  }
  if (item.kind === 'text') {
    return {
      seq,
      at,
      turn,
      event_type: TRACE_EVENT.CONTENT,
      status: 'COMPLETED',
      stage: 'content',
      summary: '正文 ' + textLength(item.text) + ' 字',
      metadata: { chars: textLength(item.text), text: item.text },
    };
  }
  const call = item.call;
  const failed = call.status === 'error';
  return {
    seq,
    at,
    turn,
    event_type: TRACE_EVENT.TOOL_CALL,
    stage: 'tool',
    status:
      call.status === 'success' ? 'COMPLETED'
        : failed ? 'FAILED'
          : call.status === 'pending_confirm' ? 'PLANNED'
            : 'RUNNING',
    summary: [call.name, call.summary || call.message || ''].filter(Boolean).join(' · '),
    metadata: {
      tool: call.name,
      kind: call.kind === 'code' ? 'code' : 'tool',
      arguments: call.arguments ?? null,
      result: call.result ?? null,
      error: call.error ?? null,
      duration_ms: call.duration_ms ?? null,
      // 对话侧 tool_call 与 tool_result 本来就归并成一条，这里如实标出来源
      covers: ['tool_call', 'tool_result'],
    },
    durationMs: typeof call.duration_ms === 'number' ? call.duration_ms : undefined,
  };
}

/**
 * 纯函数：时间线 + 轮/步标记 ⇒ 轨迹事件数组。
 * 顺序 = 真实到达序；一条时间线条目对应一条轨迹条目（同源、不二次解析）。
 */
export function projectTrace(input: TraceProjectionInput): TraceEvent[] {
  const {
    timeline, itemSeq, itemAt, markers, status, startedAt, endedAt,
    requestId, traceId, generationId, errorMessage,
  } = input;

  const merged: Array<{ seq: number; at: number; marker?: TraceMarker; itemIndex?: number }> = [];
  markers.forEach((marker) => {
    merged.push({ seq: marker.seq, at: marker.at, marker });
  });
  timeline.forEach((_, index) => {
    // seq === 0 表示「这一段还没真的到达」（流首占位段），不占轨迹行
    const seq = typeof itemSeq[index] === 'number' ? itemSeq[index] : 0;
    if (seq <= 0) return;
    const at = typeof itemAt[index] === 'number' && itemAt[index] > 0 ? itemAt[index] : startedAt;
    merged.push({ seq, at, itemIndex: index });
  });
  merged.sort((a, b) => a.seq - b.seq || a.at - b.at);

  const drafts: Draft[] = [];
  let turn = 1;
  let seenTurnStart = false;
  merged.forEach((entry) => {
    if (entry.marker) {
      if (entry.marker.kind === 'turn_start') {
        turn = typeof entry.marker.turn === 'number'
          ? entry.marker.turn
          : (seenTurnStart ? turn + 1 : turn);
        seenTurnStart = true;
      }
      drafts.push(draftFromMarker(entry.marker, turn));
      return;
    }
    const index = entry.itemIndex as number;
    drafts.push(draftFromItem(timeline[index], entry.seq, entry.at, turn));
  });

  const turnCount = Math.max(1, drafts.filter((d) => d.event_type === TRACE_EVENT.TURN_START).length);
  const generationOf = (turnNumber: number) => generationId + ':t' + turnNumber;
  const runOver = status !== 'running';
  const lastAt = drafts.length ? drafts[drafts.length - 1].at : startedAt;
  const closedAt = endedAt ?? lastAt;

  const rows: Draft[] = [
    {
      seq: -1,
      at: startedAt,
      turn: drafts.length ? drafts[0].turn : 1,
      event_type: TRACE_EVENT.REQUEST,
      status: status === 'running' ? 'RUNNING' : status === 'completed' ? 'COMPLETED' : 'FAILED',
      stage: 'run',
      summary: '请求已接收',
      metadata: { request_id: requestId },
    },
    ...drafts,
  ];

  // 收尾行：完成 / 失败 / 中断（进行中不追加，最后一条就代表「还在跑」）
  if (runOver) {
    const type = status === 'completed'
      ? TRACE_EVENT.RUN_COMPLETED
      : status === 'interrupted' ? TRACE_EVENT.RUN_INTERRUPTED : TRACE_EVENT.RUN_ERROR;
    rows.push({
      seq: Number.MAX_SAFE_INTEGER,
      at: closedAt,
      turn: drafts.length ? drafts[drafts.length - 1].turn : 1,
      event_type: type,
      status: status === 'completed' ? 'COMPLETED' : 'FAILED',
      stage: 'run',
      summary: status === 'completed'
        ? '本轮完成 · ' + turnCount + ' 轮'
        : status === 'interrupted'
          ? '本轮中断（未收到完成信号）'
          : '本轮失败',
      metadata: errorMessage ? { error: errorMessage } : {},
    });
  }

  return rows.map((row, index) => {
    const nextAt = rows[index + 1]?.at;
    const derived = typeof nextAt === 'number' && nextAt > row.at ? nextAt - row.at : undefined;
    const durationMs = row.durationMs ?? derived;
    // 收尾之后仍在「进行中」的条目一律落定（失败/中断/正常结束都不许再挂进行中）
    const settledStatus = runOver && row.status === 'RUNNING' ? 'CANCELLED' : row.status;
    const event: TraceEvent = {
      trace_id: traceId,
      request_id: requestId,
      generation_id: generationOf(row.turn),
      event_id: requestId + '-' + (index + 1),
      seq: index + 1,
      timestamp: Math.round(row.at / 1000),
      event_type: row.event_type,
      stage: row.stage || '',
      status: settledStatus,
      summary: row.summary,
      metadata: row.metadata,
      started_at: seconds(row.at),
      completed_at: durationMs != null ? seconds(row.at + durationMs) : seconds(row.at),
      duration_ms: durationMs,
      attempt: 0,
    };
    return event;
  });
}

export interface TraceStats {
  turnCount: number;
  callCount: number;
  durationMs: number;
  running: boolean;
  startedAtMs: number | null;
  endedAtMs: number | null;
}

/** 头部统计：轮次 = turn 数；调用 = 工具条目数；时长 = 首事件→收尾（进行中随时间增长） */
export function traceStats(events: TraceEvent[], now: number = Date.now()): TraceStats {
  const stream = events.filter(isStreamTraceEvent);
  if (stream.length === 0) {
    return { turnCount: 0, callCount: 0, durationMs: 0, running: false, startedAtMs: null, endedAtMs: null };
  }
  const turnCount = Math.max(1, stream.filter((e) => e.event_type === TRACE_EVENT.TURN_START).length);
  const callCount = stream.filter((e) => e.event_type === TRACE_EVENT.TOOL_CALL).length;
  const terminal = stream.find((e) => TERMINAL_TYPES.has(e.event_type));
  const startedAtMs = Math.min(...stream.map((e) => (e.started_at ?? e.timestamp) * 1000));
  const lastMs = Math.max(...stream.map((e) => (e.completed_at ?? e.timestamp) * 1000));
  const endedAtMs = terminal ? Math.max(lastMs, terminal.timestamp * 1000) : null;
  const running = !terminal;
  const durationMs = Math.max(0, (running ? now : (endedAtMs as number)) - startedAtMs);
  return { turnCount, callCount, durationMs, running, startedAtMs, endedAtMs };
}

export type QuickCategory = 'all' | 'tools' | 'thinking' | 'errors';

/** 快捷筛选：工具 = 工具调用/结果条目；思考 = 思考条目；异常 = 任何失败条目 */
export function matchesQuickCategory(event: TraceEvent, category: QuickCategory): boolean {
  if (category === 'all') return true;
  const type = String(event.event_type || '').toUpperCase();
  const status = String(event.status || '').toUpperCase();
  if (category === 'tools') {
    if (EVENT_TYPES.has(type)) return type === TRACE_EVENT.TOOL_CALL;
    // 老链路（研究任务）沿用原有口径
    return type.startsWith('TOOL_DECISION') || type.startsWith('PAGE_FETCH')
      || type.startsWith('QUERY') || type.startsWith('RESEARCH');
  }
  if (category === 'thinking') {
    if (EVENT_TYPES.has(type)) return type === TRACE_EVENT.THINKING;
    const stage = String(event.stage || '').toLowerCase();
    return type.includes('THINK') || type.startsWith('REQUEST_UNDERSTOOD') || type.startsWith('INTENT_')
      || type.startsWith('PLAN_') || type.startsWith('SYNTHESIS')
      || stage === 'thinking' || stage === 'reasoning';
  }
  if (status === 'FAILED' || status === 'BLOCKED') return true;
  return type.includes('ERROR') || type.includes('FAILED') || type === TRACE_EVENT.RUN_INTERRUPTED;
}

/** 「复制轨迹」的正文（包含新事件；与面板列表同源同口径） */
export function traceToCopyText(events: TraceEvent[]): string {
  return JSON.stringify(events, null, 2);
}
