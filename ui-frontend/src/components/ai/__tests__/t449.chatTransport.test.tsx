// @vitest-environment jsdom
/**
 * T-449 —— 对话流传输层（默认 SSE、卡顿自动切 WS、重放前缀去重）的定向用例。
 *
 * 锁四件事：
 *   d. 卡顿判定与切换：SSE 3 秒内无业务事件 ⇒ 判定「被缓冲」⇒ 切 WS，日志里给出原因、
 *      切换时刻、切换后首个事件（时间戳序列可读）；
 *   e. 不清空已显示内容：切换后重放只追加、不重复、不回退（逐次快照做前缀断言）；
 *   g. 通道同形：WS 帧经传输层后与 SSE 字节流同形（data: {json} + event: 行）；
 *   设置项：三态持久化 + 强制档位不偷偷切换。
 *
 * 不跑真网络：fetch 用桩（可挂起、可一次性吐帧），WebSocket 用可编排的假实现。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import {
  EVENT_GAP_TIMEOUT_MS,
  FIRST_BUSINESS_TIMEOUT_MS,
  FIRST_EVENT_TIMEOUT_MS,
  ReplayDedupe,
  __resetChatTransportModeForTest,
  __setWebSocketFactoryForTest,
  openChatStreamTransport,
  readChatTransportMode,
  writeChatTransportMode,
} from '../../../api/aiWs';
import { ChatTransportSettings } from '../ChatTransportSettings';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

const sseFrame = (obj: Record<string, unknown>) => 'data: ' + JSON.stringify(obj) + '\n\n';

/** 假 WS：send 后按脚本逐帧吐出来，然后自己关掉 */
class FakeSocket {
  onopen: ((ev?: unknown) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev?: unknown) => void) | null = null;
  onerror: ((ev?: unknown) => void) | null = null;
  sent: string[] = [];
  closed = false;
  url: string;
  script: Array<Record<string, unknown>>;
  constructor(url: string, script: Array<Record<string, unknown>>) {
    this.url = url;
    this.script = script;
    setTimeout(() => this.onopen?.(), 0);
  }
  send(data: string) {
    this.sent.push(data);
    if (this.sent.length > 1) return; // 只对第一次（请求体）回放脚本
    let i = 0;
    const tick = () => {
      if (this.closed) return;
      if (i >= this.script.length) {
        this.onclose?.();
        return;
      }
      this.onmessage?.({ data: JSON.stringify(this.script[i]) });
      i += 1;
      setTimeout(tick, 2);
    };
    setTimeout(tick, 2);
  }
  close() {
    if (this.closed) return;
    this.closed = true;
    this.onclose?.();
  }
}

function hangingSseFetch(prefixFrames: Array<Record<string, unknown>> = []) {
  return vi.fn((_url: string, init: { signal?: AbortSignal }) => {
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        const enc = new TextEncoder();
        prefixFrames.forEach((f) => c.enqueue(enc.encode(sseFrame(f))));
        // 之后一个字节都不再来了（边缘缓冲的真实形态）
        init.signal?.addEventListener('abort', () => {
          try {
            c.error(new DOMException('Aborted', 'AbortError'));
          } catch {
            // 流已关
          }
        });
      },
    });
    return Promise.resolve({ ok: true, status: 200, statusText: 'OK', body } as unknown as Response);
  });
}

/** 像 ai.ts 的解析器那样按行增量消费（每行只算一次，不重复累计） */
async function collect(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader();
  const dec = new TextDecoder();
  let raw = '';
  let pending = '';
  const contents: string[] = [];
  let acc = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const text = dec.decode(value, { stream: true });
      raw += text;
      pending += text;
      const lines = pending.split('\n');
      pending = lines.pop() || '';
      for (const line of lines) {
        const t = line.trim();
        if (!t.startsWith('data:')) continue;
        try {
          const obj = JSON.parse(t.slice(5).trim());
          if ((obj.type === 'content' || obj.type === 'chunk') && typeof obj.content === 'string') {
            acc += obj.content;
            contents.push(acc);
          }
        } catch {
          // 非 JSON 行忽略
        }
      }
    }
  } catch {
    // 主动 abort 时流会以 AbortError 收尾，这里按「停止」处理
  }
  return { raw, acc, snapshots: contents };
}

beforeEach(() => {
  __resetChatTransportModeForTest();
  __setWebSocketFactoryForTest(null);
});

afterEach(() => {
  cleanup();
  __setWebSocketFactoryForTest(null);
  vi.restoreAllMocks();
});

describe('ReplayDedupe（切换后只追加）', () => {
  it('重放命中已显示前缀时一个字都不下发', () => {
    const d = new ReplayDedupe('开头');
    expect(d.next('')).toBe('');
    expect(d.next('开')).toBe('');
    expect(d.next('开头')).toBe('');
    expect(d.next('开头然')).toBe('然');
    expect(d.next('开头然后')).toBe('后');
  });

  it('新内容比旧前缀短时绝不回退已显示内容', () => {
    const d = new ReplayDedupe('前四个字');
    expect(d.next('前')).toBe('');
    expect(d.next('前两')).toBe('');
  });

  it('切换时的锚点长度就是界面已显示的字数', () => {
    expect(new ReplayDedupe('一二三').anchorLength).toBe(3);
  });
});

describe('卡顿判定与自动回退（验收 d / e / g）', () => {
  it('SSE 建连后 3 秒无业务事件 ⇒ 判定被缓冲并切 WS，日志给出原因与切换时刻', async () => {
    const logs: string[] = [];
    const switches: Array<{ reason: string; msSinceOpen: number; shownChars: number }> = [];
    const fetchStub = hangingSseFetch([
      { type: 'assistant_trace', event_type: 'REQUEST_RECEIVED', request_id: 'r1' },
    ]);
    vi.stubGlobal('fetch', fetchStub);

    let socket: FakeSocket | null = null;
    __setWebSocketFactoryForTest((url) => {
      socket = new FakeSocket(url, [
        { type: 'session', session_id: 'chat-1' },
        { __ws_event: 'assistant_trace', event_type: 'REQUEST_RECEIVED', request_id: 'r2' },
        { type: 'content', content: '你好' },
        { type: 'done' },
      ]);
      return socket as unknown as WebSocket;
    });

    const t = openChatStreamTransport({
      payload: { messages: [{ role: 'user', content: 'hi' }] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: { 'Content-Type': 'application/json' },
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 40,
      eventGapTimeoutMs: 60,
      onLog: (l) => logs.push(l),
      onSwitch: (info) => switches.push(info),
    });

    const { acc, raw } = await collect(t.stream);

    expect(fetchStub).toHaveBeenCalledTimes(1);
    expect(socket).not.toBeNull();
    // 判定 + 切换日志（原因 / 时刻 / 已显示字数）
    expect(logs.join('\n')).toMatch(/判定被缓冲: reason=first-event/);
    expect(logs.join('\n')).toMatch(/切换 WS: reason=first-event/);
    expect(switches).toHaveLength(1);
    expect(switches[0].reason).toBe('first-event');
    expect(switches[0].msSinceOpen).toBeGreaterThanOrEqual(40);
    // 切换后首个事件真的到了（正文出来了）
    expect(acc).toBe('你好');
    // 请求体原样交给 WS（与 SSE 的 POST body 同一份）
    expect(JSON.parse((socket as unknown as FakeSocket).sent[0]).messages[0].content).toBe('hi');
    // 带名帧被还原成 SSE 的 event: 行（shape 同构）
    expect(raw).toContain('event: assistant_trace');
    expect(raw).toContain('data: {"type":"session"');
  });

  it('事件间隔超过阈值同样触发切换（reason=gap）', async () => {
    const logs: string[] = [];
    // 业务事件（content）之后才开始计 gap；status 不算业务帧。
    const fetchStub = hangingSseFetch([{ type: 'content', content: 'A' }]);
    vi.stubGlobal('fetch', fetchStub);

    __setWebSocketFactoryForTest(
      () =>
        new FakeSocket('ws://test/api/ai/chat/ws', [
          { type: 'content', content: 'A' },
          { type: 'done' },
        ]) as unknown as WebSocket,
    );

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 2000,
      eventGapTimeoutMs: 40,
      onLog: (l) => logs.push(l),
    });

    const { acc } = await collect(t.stream);
    expect(logs.join('\n')).toMatch(/reason=gap/);
    expect(acc).toBe('A');
  });

  it('工具调用后断流不重放 WS：不再次提交请求，明确提示先核对副作用', async () => {
    const fetchStub = hangingSseFetch([
      { type: 'tool_call', tool: 'lzh_save_chapter_content', status: 'running' },
      { type: 'tool_result', tool: 'lzh_save_chapter_content', status: 'success' },
    ]);
    vi.stubGlobal('fetch', fetchStub);
    const wsFactory = vi.fn(() => new FakeSocket('ws://test/api/ai/chat/ws', [
      { type: 'done' },
    ]) as unknown as WebSocket);
    __setWebSocketFactoryForTest(wsFactory);
    const switches: unknown[] = [];

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 2000,
      eventGapTimeoutMs: 40,
      onSwitch: (info) => switches.push(info),
    });

    const { raw } = await collect(t.stream);
    expect(fetchStub).toHaveBeenCalledTimes(1);
    expect(wsFactory).not.toHaveBeenCalled();
    expect(switches).toHaveLength(0);
    expect(raw).toContain('"reason_kind":"turn_connection_lost_after_tool"');
    expect(raw).toContain('请先核对执行结果，再决定是否重试');
  });

  it('带 turn_id 的回合在工具活动后仍切 WS 附着原回合（不重跑、不阻断）', async () => {
    const fetchStub = hangingSseFetch([
      { type: 'tool_call', tool: 'lzh_save_chapter_content', status: 'running' },
      { type: 'tool_result', tool: 'lzh_save_chapter_content', status: 'success' },
    ]);
    vi.stubGlobal('fetch', fetchStub);
    const wsFactory = vi.fn(() => new FakeSocket('ws://test/api/ai/chat/ws', [
      { type: 'content', content: '续传结果' },
      { type: 'done' },
    ]) as unknown as WebSocket);
    __setWebSocketFactoryForTest(wsFactory);
    const switches: unknown[] = [];

    const t = openChatStreamTransport({
      payload: { messages: [], session_id: 's-1', turn_id: 'turn-1' },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 2000,
      eventGapTimeoutMs: 40,
      onSwitch: (info) => switches.push(info),
    });

    const { raw, acc } = await collect(t.stream);
    expect(wsFactory).toHaveBeenCalledTimes(1);
    expect(switches).toHaveLength(1);
    expect(acc).toBe('续传结果');
    expect(raw).not.toContain('turn_connection_lost_after_tool');
    // 重放请求体与原请求一致：同一个 turn_id 才能附着原回合
    const socket = wsFactory.mock.results[0].value as unknown as FakeSocket;
    expect(JSON.parse(socket.sent[0]).turn_id).toBe('turn-1');
  });

  it('显式停止（abort）向服务端发回合取消；旧请求体（无 turn_id）不发', async () => {
    const cancelCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
    const fetchStub = vi.fn((url: string, init?: { body?: string; signal?: AbortSignal }) => {
      if (String(url).includes('/chat/turn/cancel')) {
        cancelCalls.push({ url: String(url), body: JSON.parse(init?.body || '{}') });
        return Promise.resolve({ ok: true, status: 200, statusText: 'OK' } as unknown as Response);
      }
      return hangingSseFetch([])(url, init as { signal?: AbortSignal });
    });
    vi.stubGlobal('fetch', fetchStub);
    __setWebSocketFactoryForTest(null);

    const t = openChatStreamTransport({
      payload: { messages: [], session_id: 's-2', turn_id: 'turn-2' },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: { 'Content-Type': 'application/json' },
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 2000,
    });
    await new Promise((r) => setTimeout(r, 10)); // 等 SSE 建连
    t.abort();
    await new Promise((r) => setTimeout(r, 0));
    expect(cancelCalls).toHaveLength(1);
    expect(cancelCalls[0].url).toBe('/api/ai/chat/turn/cancel');
    expect(cancelCalls[0].body).toEqual({ session_id: 's-2', turn_id: 'turn-2' });

    const legacy = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 2000,
    });
    await new Promise((r) => setTimeout(r, 10));
    legacy.abort();
    await new Promise((r) => setTimeout(r, 0));
    expect(cancelCalls).toHaveLength(1); // 没有 turn_id ⇒ 不打取消接口
  });

  it('切换前后文本是追加不是替换（逐次快照做前缀断言）', async () => {
    const fetchStub = hangingSseFetch([{ type: 'content', content: '开头' }]);
    vi.stubGlobal('fetch', fetchStub);

    __setWebSocketFactoryForTest(
      () =>
        new FakeSocket('ws://test/api/ai/chat/ws', [
          { type: 'content', content: '开' },
          { type: 'content', content: '头' },
          { type: 'content', content: '然' },
          { type: 'content', content: '后' },
          { type: 'done' },
        ]) as unknown as WebSocket,
    );

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 40,
      eventGapTimeoutMs: 60,
    });

    const { snapshots, acc } = await collect(t.stream);
    // 重放出来的「开」「头」被去重吃掉：正文只追加「然后」
    expect(acc).toBe('开头然后');
    // 每一次交给界面的快照都是上一次的超集（追加语义，绝不回退）
    for (let i = 1; i < snapshots.length; i += 1) {
      expect(snapshots[i].startsWith(snapshots[i - 1])).toBe(true);
    }
    expect(snapshots[snapshots.length - 1]).toBe('开头然后');
  });
});

describe('设置项三态', () => {
  it('强制标准档：SSE 卡住也不偷偷切 WS', async () => {
    const fetchStub = hangingSseFetch([]);
    vi.stubGlobal('fetch', fetchStub);
    let created = 0;
    __setWebSocketFactoryForTest(() => {
      created += 1;
      return new FakeSocket('ws://x', []) as unknown as WebSocket;
    });

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      mode: 'sse',
      wsUrl: 'ws://test/api/ai/chat/ws',
      firstEventTimeoutMs: 30,
      eventGapTimeoutMs: 30,
    });
    // 强档下判定不启用：直接把流关掉（模拟用户停止）
    setTimeout(() => t.abort(), 80);
    await collect(t.stream);
    expect(created).toBe(0);
  });

  it('强制备用档：跳过 SSE，直接用 WS', async () => {
    const fetchStub = vi.fn();
    vi.stubGlobal('fetch', fetchStub);
    __setWebSocketFactoryForTest(
      () => new FakeSocket('ws://x', [{ type: 'content', content: '直达' }, { type: 'done' }]) as unknown as WebSocket,
    );

    const t = openChatStreamTransport({
      payload: { messages: [] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: {},
      mode: 'ws',
      wsUrl: 'ws://test/api/ai/chat/ws',
    });
    const { acc } = await collect(t.stream);
    expect(fetchStub).not.toHaveBeenCalled();
    expect(acc).toBe('直达');
  });

  it('默认自动档；三态可持久化并被设置项读回', () => {
    expect(readChatTransportMode()).toBe('auto');
    writeChatTransportMode('ws');
    expect(readChatTransportMode()).toBe('ws');
    expect(window.localStorage.getItem('ai_panel_chat_transport')).toBe('ws');
  });

  it('设置项渲染三态，切换后写入存储', () => {
    writeChatTransportMode('auto');
    render(<ChatTransportSettings />);
    expect(screen.getByText('对话连接方式')).toBeInTheDocument();
    expect(screen.getByText('自动')).toBeInTheDocument();
    expect(screen.getByText('标准')).toBeInTheDocument();
    fireEvent.click(screen.getByText('备用通道'));
    expect(window.localStorage.getItem('ai_panel_chat_transport')).toBe('ws');
  });

  it('判定阈值：首字节 15s / 首个业务帧 25s / 业务帧间隔 20s', () => {
    expect(FIRST_EVENT_TIMEOUT_MS).toBe(15000);
    expect(FIRST_BUSINESS_TIMEOUT_MS).toBe(25000);
    expect(EVENT_GAP_TIMEOUT_MS).toBe(20000);
  });
});
