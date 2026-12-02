/**
 * T-442 · 会话账本（轨迹面板的新口径）
 *
 * 用户原话：「轨迹改成会话账本：按轮列 输入/输出/思考/模型/工具调用与结果/耗时」。
 *
 * 数据来源只有一个，不另造一份：useTraceStore 里由 projectTrace 产出的轨迹事件
 * （与对话步骤卡同源，见 trace/traceProjection.ts）。本模块只做**投影**：
 *   TraceEvent[] ──buildSessionLedger──▶ 按轮分组的账本行
 *
 * 三条纪律（都是「不许撒谎」的具体化）：
 *  - 取不到就不写：模型名、耗时、输入文案没有对应真值就留空/给 null，不编默认值；
 *  - 不重算：耗时用 turn_end 与 turn_start 的时间戳之差（后端给的事件时间）；
 *  - 不解释内部实现：文案全部来自 plainCopy，本模块不拼中文。
 */
import type { TraceEvent } from '../../stores/useTraceStore';
import { isStreamTraceEvent, TRACE_EVENT } from './trace/traceProjection';

/** 一条工具调用（参数与结果都保留，账本要给排障的人看） */
export interface LedgerToolCall {
  name: string;
  status: 'ok' | 'failed' | 'running';
  /** 事件自带的摘要（后端按真实参数生成的一行） */
  summary: string;
  argumentsText: string;
  resultText: string;
  /** 这一调用自己的耗时（毫秒），取不到就是 null。
   *  T-442：对话里的工具行**不再显示耗时**（本体口径），但账本里要留着 —— 排障要看。 */
  durationMs: number | null;
}

/** 一轮的账本行 */
export interface SessionLedgerTurn {
  /** 第几轮（内核 status 帧里的 turn，拿不到就按到达序） */
  turn: number;
  /** 这一轮的输入（用户那句话）；面板没传就空字符串 */
  input: string;
  /** 这一轮的输出正文（所有 CONTENT 段按到达序拼起来） */
  output: string;
  /** 这一轮的思考正文（按到达序） */
  thinking: string[];
  /** 模型名（面板传，取不到就空字符串） */
  model: string;
  tools: LedgerToolCall[];
  /** turn_start → turn_end 的毫秒差；没有收尾事件就是 null（不猜） */
  elapsedMs: number | null;
  /** 这一轮还没收尾 */
  running: boolean;
  /**
   * 这一轮失败的原因（中性人话，来自 error 帧；T-451）。
   * 空串 = 这一轮没有失败记录 —— 界面就不出那一行（不写「未知错误」凑数）。
   */
  error: string;
}

export interface BuildSessionLedgerOptions {
  /** 当前选的模型（真实值；面板不传就不显示模型那行） */
  model?: string;
  /** 这一会话里用户说过的话，按先后；第 N 轮取第 N 条 */
  prompts?: string[];
}

interface Draft {
  turn: number;
  output: string;
  thinking: string[];
  tools: LedgerToolCall[];
  startedAt: number | null;
  endedAt: number | null;
  error: string;
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** 事件属于第几轮：优先 metadata.turn，其次 generation_id 的 ":tN" 后缀 */
function turnOf(event: TraceEvent): number | null {
  const metaTurn = num((event.metadata || {}).turn);
  if (metaTurn !== null && metaTurn > 0) return Math.floor(metaTurn);
  const match = /:t(\d+)$/.exec(String(event.generation_id || ''));
  if (match) {
    const parsed = Number(match[1]);
    if (Number.isFinite(parsed) && parsed > 0) return Math.floor(parsed);
  }
  return null;
}

function toolStatusOf(event: TraceEvent): LedgerToolCall['status'] {
  const status = String(event.status || '').toUpperCase();
  if (status === 'FAILED' || status === 'ERROR') return 'failed';
  if (status === 'RUNNING' || status === 'PLANNED') return 'running';
  return 'ok';
}

function textOf(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/**
 * 纯函数：轨迹事件 ⇒ 按轮分组的账本。
 *
 * @param events - useTraceStore 里 activeTrace.events（可以只有老链路事件，那就返回空数组）
 * @param options - 面板能提供的真值：当前模型、用户说过的话
 * @returns 按轮号升序的账本行；没有可用的流事件时返回空数组（界面显示空态，不造数据）
 */
export function buildSessionLedger(
  events: TraceEvent[] | null | undefined,
  options?: BuildSessionLedgerOptions,
): SessionLedgerTurn[] {
  const list = Array.isArray(events) ? events : [];
  const drafts = new Map<number, Draft>();
  let lastTurn: number | null = null;

  const draftOf = (turn: number): Draft => {
    const existing = drafts.get(turn);
    if (existing) return existing;
    const created: Draft = {
      turn,
      output: '',
      thinking: [],
      tools: [],
      startedAt: null,
      endedAt: null,
      error: '',
    };
    drafts.set(turn, created);
    return created;
  };

  list.forEach((event) => {
    if (!event || !isStreamTraceEvent(event)) return;
    const type = String(event.event_type || '').toUpperCase();
    if (type === TRACE_EVENT.REQUEST) return;
    const explicit = turnOf(event);
    const turn = explicit ?? lastTurn ?? 1;
    if (explicit !== null) lastTurn = explicit;
    const draft = draftOf(turn);

    if (type === TRACE_EVENT.TURN_START) {
      draft.startedAt = num(event.timestamp) ?? draft.startedAt;
      return;
    }
    if (type === TRACE_EVENT.TURN_END) {
      draft.endedAt = num(event.timestamp) ?? draft.endedAt;
      return;
    }
    if (type === TRACE_EVENT.THINKING) {
      const text = (event.metadata || {}).thinking;
      if (typeof text === 'string' && text.length > 0) draft.thinking.push(text);
      return;
    }
    if (type === TRACE_EVENT.CONTENT) {
      const text = (event.metadata || {}).text;
      if (typeof text === 'string' && text.length > 0) draft.output += text;
      return;
    }
    if (type === TRACE_EVENT.RUN_ERROR && !draft.error) {
      // 失败原因来自收尾事件（ai.ts 的 finalizeTrace('failed', 那句人话)）——
      // 账本只搬它，不在这里重算或改写措辞。
      const reason = (event.metadata || {}).error;
      if (typeof reason === 'string' && reason.trim()) draft.error = reason.trim();
      return;
    }
    if (type === TRACE_EVENT.TOOL_CALL) {
      const meta = event.metadata || {};
      draft.tools.push({
        name: typeof meta.tool === 'string' && meta.tool ? meta.tool : String(event.summary || ''),
        status: toolStatusOf(event),
        summary: typeof event.summary === 'string' ? event.summary : '',
        argumentsText: textOf(meta.arguments),
        resultText: textOf(meta.result),
        durationMs: num(meta.duration_ms) ?? num(event.duration_ms),
      });
    }
  });

  const model = typeof options?.model === 'string' ? options.model : '';
  const prompts = Array.isArray(options?.prompts) ? options!.prompts! : [];

  return [...drafts.values()]
    .sort((a, b) => a.turn - b.turn)
    .map((draft) => ({
      turn: draft.turn,
      input: typeof prompts[draft.turn - 1] === 'string' ? prompts[draft.turn - 1] : '',
      output: draft.output,
      thinking: draft.thinking,
      model,
      tools: draft.tools,
      elapsedMs:
        draft.startedAt !== null && draft.endedAt !== null && draft.endedAt >= draft.startedAt
          ? draft.endedAt - draft.startedAt
          : null,
      running: draft.endedAt === null,
      error: draft.error,
    }));
}

/** 一轮的耗秒数（账本行用；取不到就是 null，界面显示占位符而不是 0） */
export function ledgerSeconds(turn: SessionLedgerTurn): number | null {
  if (turn.elapsedMs === null) return null;
  return turn.elapsedMs / 1000;
}
