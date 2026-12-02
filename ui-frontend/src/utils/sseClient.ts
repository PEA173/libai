/**
 * sseClient.ts — SSE 长连接网络抖动退避重连工具模块
 *
 * 解决问题：
 *   原始的 fetch-SSE 实现在网络偶发抖动时会直接抛错，不做任何重连，
 *   导致用户在生成过程中因一次 TCP 丢包而看到红标失败。
 *
 * 机制：
 *   - 断线后自动以指数退避（2s / 4s / 8s，最多 3 次）发起重连
 *   - 重连时携带 `Last-Event-ID` 请求头，让后端知道续点（后端若不支持则从头生成）
 *   - 整个重连期间向调用方广播 `onReconnect` 状态通知
 *   - 外部可随时 `abort()` 终止，终止后不会再尝试重连
 *
 * 用法：
 *   const sse = createSSEConnection({
 *     url: '/api/creative/pipeline/review',
 *     body: JSON.stringify(payload),
 *     onChunk: (chunk) => { ... },
 *     onDone: () => { ... },
 *     onError: (err, retry) => { ... },   // retry=true 表示正在重连，非终态
 *     onReconnect: (attempt) => { ... },  // 可选，重连通知
 *   });
 *   // 需要中止时：
 *   sse.abort();
 */

export interface SSEOptions {
  /** 请求 URL（相对于 /api 的路径，或完整路径） */
  url: string;
  /** 请求方法，默认 POST */
  method?: 'GET' | 'POST';
  /** POST body（JSON 字符串） */
  body?: string;
  /** 额外请求头 */
  headers?: Record<string, string>;
  /** 收到文本块时的回调（每次 SSE event 的 data 字段） */
  onChunk: (chunk: string, eventId?: string) => void;
  /** 流正常结束时的回调 */
  onDone: () => void;
  /**
   * 发生错误时的回调
   * @param err  错误对象
   * @param retry 是否还在重试（true 表示正在等待重连，非最终失败）
   */
  onError: (err: Error, retry: boolean) => void;
  /** 重连通知（可选），参数为第 n 次重试 */
  onReconnect?: (attempt: number) => void;
  /** 最大重连次数，默认 3 */
  maxRetries?: number;
}

export interface SSEHandle {
  /** 中止连接（不再重试） */
  abort: () => void;
}

const BASE_BACKOFF_MS = 2000;
const MAX_BACKOFF_MS = 10000;

function backoffMs(attempt: number): number {
  return Math.min(BASE_BACKOFF_MS * 2 ** attempt, MAX_BACKOFF_MS);
}

/**
 * 创建一个带自动重连的 SSE 长连接。
 * 返回 SSEHandle，可随时调用 abort() 终止。
 */
export function createSSEConnection(options: SSEOptions): SSEHandle {
  const {
    url,
    method = 'POST',
    body,
    headers = {},
    onChunk,
    onDone,
    onError,
    onReconnect,
    maxRetries = 3,
  } = options;

  let aborted = false;
  let attempt = 0;
  let lastEventId: string | undefined;
  let activeController: AbortController | null = null;

  async function connect(): Promise<void> {
    if (aborted) return;

    activeController = new AbortController();
    const signal = activeController.signal;

    const token = typeof localStorage !== 'undefined' ? localStorage.getItem('token') : null;
    const reqHeaders: Record<string, string> = {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    };
    // 携带断点 ID 告知后端续点位置
    if (lastEventId) {
      reqHeaders['Last-Event-ID'] = lastEventId;
    }

    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers: reqHeaders,
        body: method === 'POST' ? body : undefined,
        signal,
      });
    } catch (fetchErr) {
      if (aborted || (fetchErr as Error)?.name === 'AbortError') return;
      await handleRetry(fetchErr as Error);
      return;
    }

    if (!response.ok || !response.body) {
      const err = new Error(`SSE 连接失败 (HTTP ${response.status})`);
      await handleRetry(err);
      return;
    }

    // 重置重试计数（成功连上后清零，之后断线重新计数）
    attempt = 0;

    // 流式读取
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    try {
      while (!aborted) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() ?? '';  // 最后一行可能不完整，保留到下次

        let currentEventId: string | undefined;
        let currentData = '';
        let inEvent = false;

        for (const rawLine of lines) {
          const line = rawLine.trimEnd();

          if (line === '') {
            // 空行 = 事件边界
            if (inEvent && currentData) {
              if (currentEventId) lastEventId = currentEventId;
              onChunk(currentData, currentEventId);
              // 检测终止标记（后端约定：data: [DONE]）
              if (currentData === '[DONE]') {
                aborted = true;
                onDone();
                return;
              }
            }
            currentEventId = undefined;
            currentData = '';
            inEvent = false;
            continue;
          }

          if (line.startsWith('id:')) {
            currentEventId = line.slice(3).trim();
          } else if (line.startsWith('data:')) {
            currentData = currentData
              ? currentData + '\n' + line.slice(5).trim()
              : line.slice(5).trim();
            inEvent = true;
          }
          // event: / retry: 字段忽略（前端自己管重试）
        }
      }

      if (!aborted) {
        onDone();
      }
    } catch (streamErr) {
      if (aborted || (streamErr as Error)?.name === 'AbortError') return;
      await handleRetry(streamErr as Error);
    } finally {
      try { reader.cancel(); } catch { /* ignore */ }
    }
  }

  async function handleRetry(err: Error): Promise<void> {
    if (aborted) return;
    if (attempt >= maxRetries) {
      onError(err, false);
      return;
    }
    attempt++;
    onError(err, true);  // 通知调用方：正在重连（非最终失败）
    if (onReconnect) onReconnect(attempt);
    await new Promise((r) => setTimeout(r, backoffMs(attempt - 1)));
    if (!aborted) await connect();
  }

  // 启动
  void connect();

  return {
    abort() {
      aborted = true;
      if (activeController) {
        activeController.abort();
        activeController = null;
      }
    },
  };
}
