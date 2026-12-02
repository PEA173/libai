// @vitest-environment jsdom
/**
 * T-452 —— 「流式只长 2 次」到底是不是前后端合并？这组用例把两个口径钉死：
 *
 *  a. **传输层不合并帧**：12 个 content 帧进来，12 个增量原样出去（1:1），
 *     中间不攒批、不覆盖；界面那侧的渲染节流（rAF）只可能把**同一帧内**的多个分片
 *     并成一次绘制，而这个单测证明"跨帧不合并"这一层没有丢帧的地方。
 *  b. **冷启动不许被当缓冲**：只要有字节在流（trace/session 这类非业务帧也算），
 *     就不能用一个"首事件"小预算把一条健康连接掐死 —— 那是本轮 L1 反复红成
 *     「只长 0~2 次」的真正原因（内核冷启动 8~10s，3s 一到客户端就切 WS）。
 *     零字节的情形仍然按原判据切 WS（T-449 的缓冲判定不能被削弱）。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';

import {
  __resetChatTransportModeForTest,
  __setWebSocketFactoryForTest,
  openChatStreamTransport,
} from '../../../api/aiWs';

const sseFrame = (obj: Record<string, unknown>) => 'data: ' + JSON.stringify(obj) + '\n\n';

/** 假 fetch：按脚本（帧 + 该帧前的等待毫秒）逐段吐字节；结束后不关流，由 abort 收尾 */
function streamFetch(
  script: Array<{ waitMs: number; frame?: Record<string, unknown> }>,
  opts: { holdOpen?: boolean } = {},
) {
  return vi.fn(async (_url: string, init: any) => {
    const enc = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        let i = 0;
        const step = () => {
          if (init?.signal?.aborted) return;
          if (i >= script.length) {
            if (opts.holdOpen) return; // 连接一直挂着、一个字节都不来（边缘缓冲的真实形态）
            // 剧本走完就关流：否则传输层会一直等下一个字节，被判成"卡顿"
            try {
              c.close();
            } catch {
              /* 已关 */
            }
            return;
          }
          const item = script[i];
          i += 1;
          setTimeout(() => {
            if (init?.signal?.aborted) return;
            if (item.frame) {
              try {
                c.enqueue(enc.encode(sseFrame(item.frame)));
              } catch {
                return;
              }
            }
            step();
          }, item.waitMs);
        };
        step();
        init?.signal?.addEventListener('abort', () => {
          try {
            c.error(new DOMException('Aborted', 'AbortError'));
          } catch {
            /* 流已关 */
          }
        });
      },
    });
    return { ok: true, status: 200, statusText: 'OK', body } as unknown as Response;
  });
}

/** 像 ai.ts 的解析器那样按行增量消费，记录每次 content 的累计长度 */
async function collect(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader();
  const dec = new TextDecoder();
  let pending = '';
  let acc = '';
  const snapshots: number[] = [];
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += dec.decode(value, { stream: true });
      const lines = pending.split('\n');
      pending = lines.pop() || '';
      for (const line of lines) {
        const t = line.trim();
        if (!t.startsWith('data:')) continue;
        try {
          const obj = JSON.parse(t.slice(5).trim());
          if (obj.type === 'content' && typeof obj.content === 'string') {
            acc += obj.content;
            snapshots.push(acc.length);
          }
        } catch {
          /* 非 JSON 行忽略 */
        }
      }
    }
  } catch {
    /* abort 收尾 */
  }
  return { acc, snapshots };
}

class SilentSocket {
  onopen: ((ev?: unknown) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev?: unknown) => void) | null = null;
  onerror: ((ev?: unknown) => void) | null = null;
  sent: string[] = [];
  url: string;
  constructor(url: string) {
    this.url = url;
  }
  send(d: string) {
    this.sent.push(d);
  }
  close() {
    this.onclose?.();
  }
}

afterEach(() => {
  __setWebSocketFactoryForTest(null);
  __resetChatTransportModeForTest();
  vi.restoreAllMocks();
});

describe('T-452 传输层：帧到前端不合并', () => {
  it('12 个 content 帧 ⇒ 12 次增量（1:1，一个都不许并）', async () => {
    __resetChatTransportModeForTest();
    const frames = Array.from({ length: 12 }, (_, i) => ({
      waitMs: 8,
      frame: { type: 'content', content: '段' + (i + 1) },
    }));
    vi.stubGlobal('fetch', streamFetch([{ waitMs: 1, frame: { type: 'assistant_trace', event_type: 'x' } }, ...frames]));

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      mode: 'auto',
      firstEventTimeoutMs: 200,
      firstBusinessTimeoutMs: 800,
      eventGapTimeoutMs: 400,
    });
    const { snapshots } = await collect(t.stream);
    t.abort();

    expect(snapshots.length, 'content 增量数 ' + snapshots.length + '（期望 12，被合并了就是这个数变小）').toBe(12);
    // 累计长度严格递增：没有覆盖、没有回退
    for (let i = 1; i < snapshots.length; i++) {
      expect(snapshots[i]).toBeGreaterThan(snapshots[i - 1]);
    }
    expect(t.state.transport).toBe('sse');
  }, 15000);

  it('冷启动：有字节在流但还没有业务帧 ⇒ 不切通道（旧实现 60ms 就把它掐了）', async () => {
    __resetChatTransportModeForTest();
    const socket = new SilentSocket('ws://x/api/ai/chat/ws');
    __setWebSocketFactoryForTest(() => socket as unknown as WebSocket);
    // 先来一发 trace（非业务帧），然后沉默 150ms（超过 firstEvent 60，但没到 business 400）
    vi.stubGlobal(
      'fetch',
      streamFetch([
        { waitMs: 1, frame: { type: 'assistant_trace', event_type: 'request' } },
        { waitMs: 150, frame: { type: 'assistant_trace', event_type: 'session' } },
        { waitMs: 20, frame: { type: 'content', content: '回' } },
        { waitMs: 20, frame: { type: 'content', content: '答' } },
        { waitMs: 20, frame: { type: 'done' } },
      ]),
    );

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      mode: 'auto',
      firstEventTimeoutMs: 60,
      firstBusinessTimeoutMs: 400,
      eventGapTimeoutMs: 300,
    });
    const { acc } = await collect(t.stream);
    t.abort();

    expect(t.state.transport, '有字节在流却被掐断切成 WS 了（冷启动被当成缓冲）').toBe('sse');
    expect(t.state.switchReason).toBe('');
    expect(acc).toBe('回答');
  }, 15000);

  it('零字节仍按缓冲处理：一条字节都不来 ⇒ 照旧切 WS（不削弱 T-449 的判定）', async () => {
    __resetChatTransportModeForTest();
    const socket = new SilentSocket('ws://x/api/ai/chat/ws');
    __setWebSocketFactoryForTest(() => socket as unknown as WebSocket);
    vi.stubGlobal('fetch', streamFetch([], { holdOpen: true }));

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      mode: 'auto',
      firstEventTimeoutMs: 60,
      firstBusinessTimeoutMs: 400,
      eventGapTimeoutMs: 300,
    });
    const done = collect(t.stream);
    await new Promise((r) => setTimeout(r, 200));
    t.abort();
    await done;

    expect(t.state.transport).toBe('ws');
    expect(t.state.switchReason).toBe('first-event');
  }, 15000);
});
