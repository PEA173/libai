/**
 * T-449 —— 对话流传输层：默认 SSE，判定「被缓冲」就自动切 WS，用户无感。
 *
 * 为什么要有这一层（T-445 实测，同一份后端代码）：
 *   本机 SSE：首个事件 16ms，心跳 15s 正常；
 *   经 Cloudflare 快速隧道：只过首帧（0.89~2.66s），之后 50~70 秒零字节，quic 更差（11s → 502）。
 *   X-Accel-Buffering: no 与心跳都救不了 —— 缓冲在边缘。
 * 于是公网下用户看到的是「转圈不出字」。WS 走另一条升级通道，不被边缘缓冲吞掉。
 *
 * 本模块只做传输，不解析业务：它输出的是**和 SSE 一样的字节流**（data: {json}\n\n），
 * 下游 ai.ts 里那份既有解析器一个字都没改 —— 两条通道共用同一个解析器，
 * 事件 shape 不可能分叉（这是本任务「同构」要求的实现方式，不是靠人工对齐）。
 *
 * 判定口径（任务书）：
 *   ① 连接建立后 3s 内没有任何业务事件；
 *   ② 或事件间隔 > 5s；
 * 命中其一 ⇒ 判定「被缓冲」⇒ 掐断 SSE、切 WS 重放本轮。
 * 「业务事件」= 除保活（ping）与轨迹（assistant_trace/dsh_raw）以外的帧 ——
 * 轨迹帧是请求刚到时的一发，不能代表模型在出字。
 *
 * 回退时的续接策略（二选一，本实现选**从头重放 + 前缀去重**）：
 *   WS 这一轮是重新发起的同一轮请求（后端不提供「从游标续写」，续写也只能重跑一遍），
 *   所以必然从头出字；前端用 ReplayDedupe 把「已显示过的前缀」吃掉，
 *   只把超出部分追加给界面 ⇒ 已显示内容不清空、也不重复。
 */

export type ChatTransportMode = 'auto' | 'sse' | 'ws';

/** 三处面板共用一个 localStorage 键（与联网开关同一套单例口径） */
export const CHAT_TRANSPORT_STORAGE_KEY = 'ai_panel_chat_transport';

/** 共享件自己写的 DOM 标记 */
export const CHAT_TRANSPORT_TESTID = 'ai-chat-transport';

/**
 * 判定阈值：连接建立后多久**一个字节都没有**就算「被缓冲」。
 * T-451 改的是口径而不是数字：内核冷启动 8~15 秒期间本来就没有业务事件，
 * 只有隧道/会话这类非业务帧 —— 按「首个业务事件」计时会在冷启动正常的时候就白切通道。
 */
export const FIRST_EVENT_TIMEOUT_MS = 15000;
/**
 * 「已经在过字节、但还没有业务事件」的预算。
 *
 * T-452：上面 3 秒那条只管**一个字节都没有**的情形（真被隧道/代理缓冲）。
 * 一旦开始过字节（trace/session 这类非业务帧也算），就不能再用 3 秒判死：
 * 内核冷启动实测 10 秒左右（常驻内核挂载 9.875s），这期间后端只吐得到零散的非业务帧，
 * 3 秒一到客户端就掐断 SSE、切 WS，而 WS 那条又没接上 ⇒ 整轮白丢，
 * 界面只长出「正在思考」那十来个字（L1 反复红成"只长 0~2 次"的真正原因）。
 * 预算与 T-451 的「零帧读数」同口径：15 秒还没业务帧就按卡死处理。
 */
export const FIRST_BUSINESS_TIMEOUT_MS = 25000;
/** 判定阈值：两条事件之间最长等多久 */
export const EVENT_GAP_TIMEOUT_MS = 20000;

/**
 * T-451 · 零帧看门狗：多久没有业务帧就告诉用户「模型还在响应」，以及多久自动中止。
 * 为什么要它：首帧之后模型/内核可能几十秒一个字都不吐，用户只能盯着秒数猜。
 * 15 秒给一句中性读数；自动中止阈值按请求体量分层（2.5~4.75 分钟，与后端 300s 推理超时对齐），
 * 避免长上下文 prefill 或推理模型深度思考时被 75 秒硬切误杀，同时仍防止无限挂死。
 */
export const STALL_NOTICE_MS = 15000;
export const STALL_ABORT_MS = 150000;
export const STALL_ABORT_MEDIUM_MS = 210000;
export const STALL_ABORT_LARGE_MS = 285000;
/** 后端持续发 ping 心跳时的宽限上限（与后端 llm_helper 300s 读超时对齐） */
export const STALL_HEARTBEAT_ALIVE_ABORT_MS = 240000;
export const HEARTBEAT_FRESH_WINDOW_MS = 25000;

/** 按请求体大小动态计算零帧中止阈值：短请求 2.5m、中请求 3.5m、超长上下文 4.75m */
export function computeAdaptiveStallAbortMs(requestBodyLength: number): number {
  if (requestBodyLength > 60_000) return STALL_ABORT_LARGE_MS;
  if (requestBodyLength > 15_000) return STALL_ABORT_MEDIUM_MS;
  return STALL_ABORT_MS;
}
/**
 * 工具执行期间的零帧上限（2026-12-08）。
 *
 * 一次工具调用（写文件 / 跑命令 / 抓网页）可能几分钟没有任何业务帧 —— tool_call
 * 之后要等 tool_result，这期间按 75 秒掐断就是「任务执行时间一长就中断」。
 * 后端单轮已有自己的兜底上限（空闲 + 硬上限），这里只防连接彻底失联，给足 15 分钟。
 */
export const TOOL_RUNNING_ABORT_MS = 15 * 60 * 1000;
/** 看门狗通知帧的类型名（下游 ai.ts 只当读数，不当正文） */
export const CHAT_WAITING_FRAME_TYPE = 'waiting';

/** 零帧自动中止时的两句话：哪一步不行 + 下一步做什么（中性人话，不回显端点/状态码） */
export const SILENT_TIMEOUT_MESSAGE = '模型一直没有回应';
export const SILENT_TIMEOUT_SUGGESTION = '换一个模型再试';

/** 后端 WS 端点（与 SSE 端点同构：同一个事件生产者） */
export const CHAT_WS_PATH = '/api/ai/chat/ws';

export function isChatTransportMode(v: unknown): v is ChatTransportMode {
  return v === 'auto' || v === 'sse' || v === 'ws';
}

let cachedMode: ChatTransportMode | null = null;
const listeners = new Set<() => void>();

function storage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    return null; // 隐私模式 / 禁用存储：只保留本次会话内的状态
  }
}

export function readChatTransportMode(): ChatTransportMode {
  // 全修批3A：连接方式手动档已移出设置，传输恒为自动判定（被缓冲自动切备用通道）。
  // 旧版本存下的手动值不再生效，避免用户被一个再也找不到的开关长期钉死在某条通道上。
  if (cachedMode) return cachedMode;
  cachedMode = 'auto';
  try {
    storage()?.removeItem(CHAT_TRANSPORT_STORAGE_KEY);
  } catch {
    // 存储不可用：忽略，本次会话内已是 auto
  }
  return cachedMode;
}

export function writeChatTransportMode(mode: ChatTransportMode): void {
  cachedMode = mode;
  try {
    storage()?.setItem(CHAT_TRANSPORT_STORAGE_KEY, mode);
  } catch {
    // 存储不可用：只保留会话内状态（与联网开关同口径）
  }
  listeners.forEach((fn) => fn());
}

export function subscribeChatTransportMode(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** 测试用：把单例打回冷启动（真实用户刷新页面走的也是这条路） */
export function __resetChatTransportModeForTest(): void {
  cachedMode = null;
  listeners.forEach((fn) => fn());
}

export function chatWsUrl(): string {
  const proto = typeof window !== 'undefined' && window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = typeof window !== 'undefined' ? window.location.host : '127.0.0.1:8000';
  return proto + '//' + host + CHAT_WS_PATH;
}

/**
 * 重放去重器：把「WS 从头重放」里已经显示过的前缀吃掉，只放行新增部分。
 *
 * 语义（也是验收 e「切换前后文本是追加不是替换」的机制）：
 *   · 重放文本还没超过切换时已显示的长度 ⇒ 一个字都不下发（不重复、不清空）；
 *   · 超过之后 ⇒ 只追加超出部分；
 *   · 新生成的内容比旧前缀短（模型换了说法）⇒ 仍然不下发，绝不回退已显示内容。
 */
export class ReplayDedupe {
  private readonly anchorLen: number;
  private emitted: number;

  constructor(anchor: string) {
    this.anchorLen = anchor.length;
    this.emitted = anchor.length;
  }

  /** 传入「到目前为止的完整重放文本」，返回本轮应当追加的增量（可能为空串） */
  next(fullSoFar: string): string {
    const full = typeof fullSoFar === 'string' ? fullSoFar : '';
    if (full.length <= this.emitted) return '';
    const delta = full.slice(this.emitted);
    this.emitted = full.length;
    return delta;
  }

  /** 切换时已显示的长度（测试与日志用） */
  get anchorLength(): number {
    return this.anchorLen;
  }
}

export interface ChatStreamTransportState {
  transport: 'sse' | 'ws';
  mode: ChatTransportMode;
  switchedAt: number | null;
  switchReason: '' | 'first-event' | 'gap' | 'sse-error' | 'forced-ws';
  frames: number;
  businessFrames: number;
  firstBusinessMs: number | null;
  openedAt: number;
}

export interface ChatStreamTransportOptions {
  payload: Record<string, unknown>;
  /** 已序列化好的请求体（调用方 ai.ts 里 JSON.stringify(payload) 的那一份）。
   *  显式传进来是为了让「线上发出去的 body 就是 ai.ts 里那个 payload」
   *  这件事仍然写在 ai.ts 里（t383 的线缆防截断断言读的就是那一行）。 */
  body?: string;
  sseEndpoint: string;
  authHeaders: Record<string, string>;
  signal?: AbortSignal;
  mode?: ChatTransportMode;
  wsUrl?: string;
  firstEventTimeoutMs?: number;
  eventGapTimeoutMs?: number;
  /** T-452：已有字节但还没业务帧时的预算（内核冷启动 10s 量级，默认 15s） */
  firstBusinessTimeoutMs?: number;
  /** T-451：零帧提示阈值 / 零帧自动中止阈值（测试注入用，生产走默认值） */
  stallNoticeMs?: number;
  stallAbortMs?: number;
  /** 切换发生时回调（日志/埋点用；界面无感，不弹提示） */
  onSwitch?: (info: {
    reason: 'first-event' | 'gap' | 'sse-error';
    at: number;
    msSinceOpen: number;
    shownChars: number;
  }) => void;
  /** 逐行日志（调用方决定往哪写；测试用它断言判定原因与切换时刻） */
  onLog?: (line: string) => void;
  now?: () => number;
}

export interface ChatStreamTransport {
  /** 与 SSE 完全同形的字节流（data: {json}\n\n），交给既有解析器 */
  stream: ReadableStream<Uint8Array>;
  state: ChatStreamTransportState;
  /** 立刻停掉本轮（掐断 SSE / 给后端发 cancel 再关 WS） */
  abort: () => void;
  /** 暂停零帧看门狗（等用户回答提问期间不能按“模型卡死”掐断） */
  pauseStall: () => void;
  /** 恢复零帧看门狗并从当前时刻重新计时 */
  resumeStall: () => void;
}

/** 建 WS 的注入点（测试替换；生产走真 WebSocket） */
export type WebSocketFactory = (url: string) => WebSocket;

let wsFactory: WebSocketFactory | null = null;
export function __setWebSocketFactoryForTest(f: WebSocketFactory | null): void {
  wsFactory = f;
}

function makeAbortError(): Error {
  if (typeof DOMException === 'function') return new DOMException('Aborted', 'AbortError') as unknown as Error;
  const err = new Error('Aborted');
  err.name = 'AbortError';
  return err;
}

/** 业务事件判定：保活、会话与轨迹帧不算（这些是请求刚到时的控制帧，不代表模型在出字） */
function isBusinessType(type: string): boolean {
  return !!type && type !== 'ping' && type !== 'assistant_trace' && type !== 'dsh_raw' && type !== 'session' && type !== 'status';
}

export function openChatStreamTransport(options: ChatStreamTransportOptions): ChatStreamTransport {
  const encoder = new TextEncoder();
  const now = options.now ?? (() => Date.now());
  const mode = options.mode ?? readChatTransportMode();
  const firstMs = options.firstEventTimeoutMs ?? FIRST_EVENT_TIMEOUT_MS;
  const gapMs = options.eventGapTimeoutMs ?? EVENT_GAP_TIMEOUT_MS;
  const firstBusinessMs = options.firstBusinessTimeoutMs ?? FIRST_BUSINESS_TIMEOUT_MS;
  const noticeMs = options.stallNoticeMs ?? STALL_NOTICE_MS;
  const log = (line: string) => options.onLog?.(line);
  const requestBody = options.body ?? JSON.stringify(options.payload);
  const hasExplicitStallAbort = typeof options.stallAbortMs === 'number';
  const abortMs = hasExplicitStallAbort
    ? (options.stallAbortMs as number)
    : computeAdaptiveStallAbortMs(requestBody.length);

  // 批次 D：可恢复回合。payload 同时带 session_id + turn_id 时，后端把同一轮的
  // 重复请求「附着」到原回合（回放+续传，不重复执行工具），断连也不再杀回合；
  // 因此这类回合允许在工具活动后切 WS 续传；显式停止/放弃则单独通知服务端取消。
  const payloadSessionId = String((options.payload as Record<string, unknown>)?.session_id ?? '');
  const payloadTurnId = String((options.payload as Record<string, unknown>)?.turn_id ?? '');
  const canResumeTurn = !!payloadSessionId && !!payloadTurnId;
  const cancelServerTurn = () => {
    if (!payloadTurnId) return;
    try {
      void fetch('/api/ai/chat/turn/cancel', {
        method: 'POST',
        headers: options.authHeaders,
        body: JSON.stringify({ session_id: payloadSessionId, turn_id: payloadTurnId }),
        keepalive: true,
      }).catch(() => {
        // 取消是尽力而为：服务端没收到时，最迟在本轮自然收尾
      });
    } catch {
      // fetch 同步异常（旧运行环境）：忽略
    }
  };

  const state: ChatStreamTransportState = {
    transport: mode === 'ws' ? 'ws' : 'sse',
    mode,
    switchedAt: null,
    switchReason: mode === 'ws' ? 'forced-ws' : '',
    frames: 0,
    businessFrames: 0,
    firstBusinessMs: null,
    openedAt: now(),
  };

  // 切换时已经显示在前端的内容（去重锚点）
  const shown = { content: '', thinking: '' };

  let controller: ReadableStreamDefaultController<Uint8Array> | null = null;
  let closed = false;
  let stopped = false;
  const sseAbort = new AbortController();
  let socket: WebSocket | null = null;

  const push = (text: string) => {
    if (closed || stopped || !text) return;
    try {
      controller?.enqueue(encoder.encode(text));
    } catch {
      // 流已被下游 cancel：不再写
      closed = true;
    }
  };

  const pushFrame = (obj: Record<string, unknown>) => {
    push('data: ' + JSON.stringify(obj) + '\n\n');
  };

  const abort = () => {
    if (stopped || closed) return;
    stopped = true;
    // 显式停止：先通知服务端真正取消回合（断连本身只停止接收，回合会继续跑完）
    cancelServerTurn();
    try {
      sseAbort.abort();
    } catch {
      // 已结束
    }
    const ws = socket;
    if (ws) {
      try {
        ws.send(JSON.stringify({ type: 'cancel' }));
      } catch {
        // 已关闭
      }
      try {
        ws.close();
      } catch {
        // 已关闭
      }
    }
    // 外部取消（停止生成）必须让下游拿到 AbortError，保持改造前的中断语义
    closed = true;
    try {
      controller?.error(makeAbortError());
    } catch {
      // 流已关
    }
  };

  if (options.signal) {
    if (options.signal.aborted) {
      abort();
    } else {
      options.signal.addEventListener('abort', () => abort(), { once: true });
    }
  }

  /* ── T-451 · 零帧看门狗 ─────────────────────────────────────────────
   * lastAliveAt  = 任何业务帧（含合成帧）到达的时刻
   * 15 秒没有 ⇒ 往流里塞一帧 waiting（界面改成「模型还在响应（已 N 秒）」）
   * 30 秒没有 ⇒ 自动中止 + 给结论（不是用户的「停止」，所以不当 AbortError）
   * 看门狗在整轮结束时停掉，绝不在结束后继续塞帧。 */
  const stall = { lastAliveAt: now(), lastHeartbeatAt: 0, noticedSecs: -1, aborted: false };
  // 等用户回答提问期间：没有业务帧是正常的，看门狗必须暂停，否则会把 SSE 掐断
  let stallPaused = false;
  const pauseStall = () => {
    stallPaused = true;
    noteAlive();
    stopWatchdog();
  };
  const resumeStall = () => {
    stallPaused = false;
    noteAlive();
    startWatchdog();
  };
  // 工具在飞计数：tool_call 之后等 tool_result 期间没有业务帧是正常的，
  // 这期间按 TOOL_RUNNING_ABORT_MS（15 分钟）判死，见其注释。
  let pendingToolCalls = 0;
  // 只要本轮出现过工具调用，就不能把完整用户请求重新提交一遍。
  // 工具结果可能已经写文件/执行命令，正文前缀去重无法消除副作用重复。
  let sawToolActivity = false;
  const noteToolFrame = (type: string) => {
    if (type === 'tool_call') {
      pendingToolCalls += 1;
      sawToolActivity = true;
    } else if (type === 'tool_result') {
      pendingToolCalls = Math.max(0, pendingToolCalls - 1);
      sawToolActivity = true;
    }
  };
  let stallTimer: ReturnType<typeof setInterval> | null = null;
  const stopWatchdog = () => {
    if (stallTimer) {
      clearInterval(stallTimer);
      stallTimer = null;
    }
  };
  const noteAlive = () => {
    const t = now();
    stall.lastAliveAt = t;
    stall.lastHeartbeatAt = t;
    stall.noticedSecs = -1;
  };
  const noteHeartbeat = () => {
    stall.lastHeartbeatAt = now();
  };
  const finishAfterStall = () => {
    if (closed) return;
    stopped = true;
    closed = true;
    // 看门狗放弃本轮：和用户点停止一样，必须让服务端真正取消，不能留它空跑
    cancelServerTurn();
    try {
      sseAbort.abort();
    } catch {
      // 已结束
    }
    const ws = socket;
    if (ws) {
      try {
        ws.send(JSON.stringify({ type: 'cancel' }));
      } catch {
        // 已关闭
      }
      try {
        ws.close();
      } catch {
        // 已关闭
      }
    }
    try {
      controller?.close();
    } catch {
      // 流已关
    }
  };
  const startWatchdog = () => {
    if (stallTimer) return;
    stallTimer = setInterval(() => {
      if (stopped || closed || stall.aborted) return;
      if (stallPaused) {
        noteAlive();
        return;
      }
      const nowMs = now();
      const silence = nowMs - stall.lastAliveAt;
      // 工具执行中：15 分钟；否则按请求体量自适应（2.5~4.75 分钟）。
      // 若后端仍在持续发 ping/status 心跳（连接未死，只是模型在做长上下文 prefill / 思考），
      // 至少给足 STALL_HEARTBEAT_ALIVE_ABORT_MS（4 分钟），不抢在后端 300s 超时前误杀。
      const heartbeatAlive =
        !hasExplicitStallAbort &&
        stall.lastHeartbeatAt > 0 &&
        nowMs - stall.lastHeartbeatAt <= HEARTBEAT_FRESH_WINDOW_MS;
      const effectiveAbortMs = heartbeatAlive
        ? Math.max(abortMs, STALL_HEARTBEAT_ALIVE_ABORT_MS)
        : abortMs;
      const abortBudget = pendingToolCalls > 0 ? TOOL_RUNNING_ABORT_MS : effectiveAbortMs;
      if (silence >= abortBudget) {
        stall.aborted = true;
        stopWatchdog();
        log('[chat-transport] 零帧 ' + Math.round(silence / 1000) + 's ⇒ 自动中止并给结论');
        pushFrame({
          type: 'error',
          reason_kind: 'silent_timeout',
          content: SILENT_TIMEOUT_MESSAGE,
          suggestion: SILENT_TIMEOUT_SUGGESTION,
          auto_aborted: true,
        });
        finishAfterStall();
        return;
      }
      if (silence >= noticeMs) {
        const secs = Math.round(silence / 1000);
        if (secs !== stall.noticedSecs) {
          stall.noticedSecs = secs;
          log('[chat-transport] 零帧 ' + secs + 's ⇒ 通知界面「模型还在响应」');
          pushFrame({ type: CHAT_WAITING_FRAME_TYPE, elapsed_s: secs, reason_kind: 'model_silent' });
        }
      }
    }, 1000);
  };

  /** 工具已执行/正在执行时，重连只能查询原回合，不能重新提交同一请求。 */
  const refuseReplayAfterToolActivity = (reason: 'gap' | 'sse-error') => {
    // 批次 D：带 session_id + turn_id 的回合在后端可「附着」续传（同一回合只跑一份生产者），
    // 工具后的断流不再等于重放副作用 —— 直接切 WS 附着原回合，不重复执行、也不丢结果。
    if (canResumeTurn && mode !== 'sse') {
      log('[chat-transport] 已出现工具活动，按 turn_id 附着原回合（不重跑）');
      return { fallback: true, reason };
    }
    log('[chat-transport] 已出现工具活动，禁止整轮重放；保留现有结果并提示核对');
    pushFrame({
      type: 'error',
      reason_kind: 'turn_connection_lost_after_tool',
      content: '连接中断，已完成的操作和文件结果可能已保留',
      suggestion: '请先核对执行结果，再决定是否重试',
      transport_replay_blocked: true,
    });
    return { fallback: false, reason, replayBlocked: true };
  };

  /** SSE 分支：返回 fallback=true 表示「判定被缓冲，应该切 WS」 */
  async function runSse(): Promise<{
    fallback: boolean;
    reason: 'first-event' | 'gap' | 'sse-error';
    replayBlocked?: boolean;
  }> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stallReason: 'first-event' | 'gap' | null = null;
    let sawBusiness = false;
    /** 这一轮 SSE 有没有真的过过字节（T-452：区分「被缓冲」与「冷启动」的关键事实） */
    let sawAnyByte = false;
    let lastByteAt = now();
    const clear = () => {
      if (timer) clearTimeout(timer);
      timer = undefined;
    };

    const arm = () => {
      clear();
      if (mode === 'sse') return; // 强制 SSE：不做卡顿判定，绝不偷偷切
      // T-451：两种口径的基准都是「最后一个字节」，不是「连接建立时刻」
      const base = lastByteAt;
      // T-452：只有「一个字节都还没到」才用 3 秒的缓冲判定；
      // 有字节在流（哪怕只是 trace/session）就按「业务帧预算」等，别把冷启动掐死。
      const limit = sawBusiness ? gapMs : sawAnyByte ? firstBusinessMs : firstMs;
      const remain = Math.max(0, limit - (now() - base));
      timer = setTimeout(() => {
        // 等用户回答提问期间：静默是业务等待，不判「被缓冲」、不掐断 SSE
        if (stallPaused) return;
        stallReason = sawBusiness ? 'gap' : 'first-event';
        log('[chat-transport] 判定被缓冲: reason=' + stallReason + ' 已等 ' + (now() - base) + 'ms，掐断 SSE');
        try {
          sseAbort.abort();
        } catch {
          // 已结束
        }
      }, remain);
    };
    arm();

    try {
      const resp = await fetch(options.sseEndpoint, {
        method: 'POST',
        headers: options.authHeaders,
        body: requestBody,
        signal: sseAbort.signal,
      });
      if (!resp.ok) {
        clear();
        log('[chat-transport] SSE 建连失败 HTTP ' + resp.status);
        pushFrame({ type: 'error', content: 'HTTP ' + resp.status + ': ' + resp.statusText });
        return { fallback: false, reason: 'sse-error' };
      }
      const reader = resp.body?.getReader();
      if (!reader) {
        clear();
        pushFrame({ type: 'error', content: '无法读取响应流' });
        return { fallback: false, reason: 'sse-error' };
      }
      const decoder = new TextDecoder();
      let buf = '';
      let pendingEventName = '';
      while (true) {
        const step = await reader.read();
        if (step.done) break;
        lastByteAt = now();
        sawAnyByte = true;
        // 任何字节（含 ping 心跳）都证明连接活着：长工具/等回答期间后端只发心跳，
        // 不重arm 会在 20s 后误判被缓冲、掐断 SSE 切 WS，提问卡随之丢失。
        arm();
        // 原样转发（SSE 分支一个字节都不改），旁路「探针」只看类型与正文（用于去重锚点）
        const text = decoder.decode(step.value, { stream: true });
        buf += text;
        const lines = buf.split('\n');
        buf = lines.pop() || '';
        for (const line of lines) {
          const trimmed = line.trim();
          if (trimmed.startsWith('event:')) {
            pendingEventName = trimmed.slice(6).trim();
            continue;
          }
          if (!trimmed.startsWith('data:')) continue;
          let parsed: any = null;
          try {
            parsed = JSON.parse(trimmed.slice(5).trim());
          } catch {
            parsed = null;
          }
          const typeName = String((parsed && parsed.type) || pendingEventName || '');
          pendingEventName = '';
          if (parsed && typeof parsed === 'object') {
            state.frames += 1;
            if (typeName === 'content' || typeName === 'chunk') shown.content += String(parsed.content ?? '');
            else if (typeName === 'thinking' || typeName === 'reasoning') shown.thinking += String(parsed.content ?? '');
            else if (typeName === 'text_retract' && parsed.scope === 'turn') { shown.content = ''; shown.thinking = ''; }
          }
          if (typeName === 'ping' || typeName === 'status') {
            noteHeartbeat();
          }
          if (isBusinessType(typeName)) {
            noteToolFrame(typeName);
            sawBusiness = true;
            noteAlive();
            state.businessFrames += 1;
            if (state.firstBusinessMs === null) state.firstBusinessMs = now() - state.openedAt;
            arm();
          }
        }
        push(text);
      }
      clear();
      if (stallReason) {
        if (sawToolActivity) return refuseReplayAfterToolActivity('gap');
        return { fallback: mode !== 'sse', reason: stallReason };
      }
      return { fallback: false, reason: 'sse-error' };
    } catch (err: any) {
      clear();
      if (stopped) return { fallback: false, reason: 'sse-error' };
      if (stallReason) {
        if (sawToolActivity) return refuseReplayAfterToolActivity('gap');
        return { fallback: mode !== 'sse', reason: stallReason };
      }
      log('[chat-transport] SSE 读流异常: ' + (err?.name || 'Error') + ' ' + (err?.message || ''));
      // 建连/读流自身出错（网络断、代理 502）：自动档可换 WS；已有工具活动则先核对结果。
      if (mode === 'auto') {
        if (sawToolActivity) return refuseReplayAfterToolActivity('sse-error');
        return { fallback: true, reason: 'sse-error' };
      }
      pushFrame({ type: 'error', content: '流式请求失败: ' + String(err?.message || err).slice(0, 120) });
      return { fallback: false, reason: 'sse-error' };
    }
  }

  /** WS 分支：帧 → 与 SSE 同形的 data: 行（重放期间按前缀去重） */
  async function runWs(): Promise<void> {
    const url = options.wsUrl ?? chatWsUrl();
    // 锚点 = 切换那一刻界面已经显示的字数；重放文本单独累计，别和「已显示」混成一个变量，
    // 否则第二帧就会算错（T-449 实测：混用会多吐一段前缀，正是 4 遍重复的同款症状）。
    let contentDedupe = new ReplayDedupe(shown.content);
    let thinkingDedupe = new ReplayDedupe(shown.thinking);
    let replayContent = '';
    let replayThinking = '';
    log('[chat-transport] 建立 WS: ' + url + '（已显示 ' + shown.content.length + ' 字，将从头重放并去重）');

    await new Promise<void>((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        resolve();
      };
      let ws: WebSocket;
      try {
        ws = wsFactory ? wsFactory(url) : new WebSocket(url);
      } catch (err: any) {
        log('[chat-transport] WS 建连异常: ' + (err?.message || err));
        pushFrame({ type: 'error', content: '连接异常，请稍后再试' });
        finish();
        return;
      }
      socket = ws;

      ws.onopen = () => {
        log('[chat-transport] WS 已连接 ' + now() + '（首帧请求已发出）');
        try {
          ws.send(requestBody);
        } catch (err: any) {
          log('[chat-transport] WS 请求发送失败: ' + (err?.message || err));
          pushFrame({ type: 'error', content: '连接异常，请稍后再试' });
          finish();
        }
      };

      ws.onmessage = (ev: MessageEvent) => {
        if (stopped || closed) return;
        const raw = typeof ev.data === 'string' ? ev.data : '';
        if (!raw) return;
        let parsed: any;
        try {
          parsed = JSON.parse(raw);
        } catch {
          return;
        }
        if (!parsed || typeof parsed !== 'object') return;
        const eventName = typeof parsed.__ws_event === 'string' ? parsed.__ws_event : '';
        delete parsed.__ws_event;
        const typeName = String(parsed.type || eventName || '');
        if (!typeName) return;
        state.frames += 1;
        if (typeName === 'ping') {
          noteHeartbeat();
          return; // 保活帧只算活性，不进业务流
        }
        if (typeName === 'status') {
          noteHeartbeat();
        }
        if (isBusinessType(typeName)) {
          noteToolFrame(typeName);
          noteAlive();
        }
        if (eventName) {
          // 带名帧：还原成 SSE 的 event: 行（下游解析器对两条通道一视同仁）
          push('event: ' + eventName + '\ndata: ' + JSON.stringify(parsed) + '\n\n');
          return;
        }
        if (typeName === 'text_retract' && parsed.scope === 'turn') {
          // 重放中的轮级撤回：shown 仍是第一遍前缀=下游还没撤，转发并全重置；
          // shown 已是第二遍=切换前已撤过，只重置重放累计、锚点对齐 shown，不重复转发
          const notYetApplied = !shown.content || replayContent.startsWith(shown.content);
          replayContent = '';
          replayThinking = '';
          if (notYetApplied) {
            shown.content = '';
            shown.thinking = '';
            contentDedupe = new ReplayDedupe('');
            thinkingDedupe = new ReplayDedupe('');
            pushFrame(parsed);
          } else {
            contentDedupe = new ReplayDedupe(shown.content);
            thinkingDedupe = new ReplayDedupe(shown.thinking);
          }
          return;
        }
        if (typeName === 'content' || typeName === 'chunk') {
          replayContent += String(parsed.content ?? '');
          const delta = contentDedupe.next(replayContent);
          if (!delta) return; // 重放命中已显示前缀：不重复、不清空
          shown.content += delta; // 只把真正下发的增量计入「已显示」
          parsed.content = delta;
        } else if (typeName === 'thinking' || typeName === 'reasoning') {
          replayThinking += String(parsed.content ?? '');
          const delta = thinkingDedupe.next(replayThinking);
          if (!delta) return;
          shown.thinking += delta;
          parsed.content = delta;
        } else if (isBusinessType(typeName)) {
          state.businessFrames += 1;
        }
        pushFrame(parsed);
      };

      ws.onerror = () => {
        if (stopped) return;
        log('[chat-transport] WS 出错');
        pushFrame({ type: 'error', content: '连接中断，请稍后再试' });
      };

      ws.onclose = () => {
        log('[chat-transport] WS 已关闭 ' + now());
        finish();
      };
    });
  }

  async function run(): Promise<void> {
    startWatchdog();
    try {
      if (mode === 'ws') {
        log('[chat-transport] 强制 WS（设置项）：跳过 SSE');
        await runWs();
      } else {
        const outcome = await runSse();
        if (stopped) return;
        if (outcome.fallback) {
          state.transport = 'ws';
          state.switchedAt = now();
          state.switchReason = outcome.reason;
          options.onSwitch?.({
            reason: outcome.reason,
            at: state.switchedAt,
            msSinceOpen: state.switchedAt - state.openedAt,
            shownChars: shown.content.length,
          });
          log(
            '[chat-transport] 切换 WS: reason=' + outcome.reason +
              ' at=' + state.switchedAt + ' (+' + (state.switchedAt - state.openedAt) + 'ms)' +
              ' 已显示=' + shown.content.length + '字 ⇒ 从头重放并去重',
          );
          await runWs();
        }
      }
    } catch (err: any) {
      log('[chat-transport] 传输层异常: ' + (err?.message || err));
      pushFrame({ type: 'error', content: '连接异常，请稍后再试' });
    } finally {
      stopWatchdog();
      if (!stopped && !closed) {
        closed = true;
        try {
          controller?.close();
        } catch {
          // 流已关
        }
      }
    }
  }

  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
      if (stopped) {
        closed = true;
        try {
          c.error(makeAbortError());
        } catch {
          // 已关
        }
        return;
      }
      void run();
    },
    cancel() {
      abort();
    },
  });

  return { stream, state, abort, pauseStall, resumeStall };
}
