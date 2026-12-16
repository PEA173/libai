// @vitest-environment jsdom
/**
 * T-451 · 静默失败改成显性可行动（前端四件事）。
 *
 *  a) 传输层：零帧 15 秒 ⇒ 界面收到 waiting 帧；30 秒 ⇒ 自动中止并给结论（不是 AbortError）。
 *  b) 渲染层：15 秒没有新内容 ⇒ 「模型还在响应（已 N 秒）」+ 一句能做到的下一步；
 *     新内容一到就消失（读数归零）。
 *  c) 会话账本：这一轮失败的原因要能查到（不是只在界面上闪一下）。
 *  d) 封面 400：按后端给的步骤标记翻成「哪一步不行 + 下一步做什么」。
 */
import { render, screen, act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  openChatStreamTransport,
  __setWebSocketFactoryForTest,
  CHAT_WAITING_FRAME_TYPE,
  STALL_ABORT_MS,
  STALL_ABORT_MEDIUM_MS,
  STALL_ABORT_LARGE_MS,
  computeAdaptiveStallAbortMs,
} from '../../../api/aiWs';
import { MessageTimelineBlock } from '../chat-renderer';
import { buildSessionLedger } from '../sessionLedger';
import { coverFailureCopy, coverFailureLine, COVER_FAILURE_FALLBACK } from '../../../design-system/copy/plainCopy';
import { coverFailureKindFromError } from '../../../views/cover/coverFailureKind';

const encoder = new TextEncoder();

/** 一条只放过首帧、之后永不关闭的 SSE（模拟「首帧后几十秒零字节」） */
function silentAfterFirstFrame() {
  return vi.fn(async () => {
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(encoder.encode('data: {"type":"assistant_trace","event_type":"REQUEST_RECEIVED"}\n\n'));
      },
    });
    return new Response(stream, { status: 200 });
  });
}

async function readAll(stream: ReadableStream<Uint8Array>): Promise<string> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let text = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    text += decoder.decode(value, { stream: true });
  }
  return text;
}

describe('a) 传输层零帧看门狗', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    __setWebSocketFactoryForTest(() => ({ send: () => {}, close: () => {} } as unknown as WebSocket));
  });
  afterEach(() => {
    __setWebSocketFactoryForTest(null);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('零帧 15 秒 ⇒ 出 waiting 帧；30 秒 ⇒ 自动中止并给结论（不是用户的「停止」）', async () => {
    vi.stubGlobal('fetch', silentAfterFirstFrame());
    const t = openChatStreamTransport({
      payload: { messages: [{ role: 'user', content: 'hi' }] },
      sseEndpoint: '/api/ai/chat/stream',
      authHeaders: { 'Content-Type': 'application/json' },
      wsUrl: 'ws://test/api/ai/chat/ws',
      stallAbortMs: 30000,
    });

    const collected = readAll(t.stream);
    // 1) 15 秒：只有读数，不许自己结束
    await act(async () => {
      await vi.advanceTimersByTimeAsync(16000);
    });
    // 用一份独立读取器看已经推下去的内容比较麻烦：这里通过 state 与后续帧间接断言，
    // 真正的帧内容在下面 30 秒那次一起校验（同一根流）。
    expect(t.state.transport === 'sse' || t.state.transport === 'ws').toBe(true);

    // 2) 30 秒：自动中止 + 结论帧
    await act(async () => {
      await vi.advanceTimersByTimeAsync(16000);
    });
    const raw = await collected;
    expect(raw).toContain('"' + CHAT_WAITING_FRAME_TYPE + '"');
    expect(raw).toContain('"reason_kind":"silent_timeout"');
    expect(raw).toContain('模型一直没有回应');
    expect(raw).toContain('换一个模型再试');
    expect(raw).toContain('"auto_aborted":true');
    // 15 秒那一帧是读数，不是正文/错误
    const waitingFrame = raw.split('\n\n').find((chunk) => chunk.includes('"' + CHAT_WAITING_FRAME_TYPE + '"'));
    expect(waitingFrame).toBeTruthy();
    expect(waitingFrame).toContain('"elapsed_s"');
    expect(waitingFrame).not.toContain('"type":"error"');
  });

  it('自适应看门狗：按请求体大小分层放宽阈值，不误杀长上下文 prefill', () => {
    expect(computeAdaptiveStallAbortMs(500)).toBe(STALL_ABORT_MS);
    expect(computeAdaptiveStallAbortMs(25_000)).toBe(STALL_ABORT_MEDIUM_MS);
    expect(computeAdaptiveStallAbortMs(120_000)).toBe(STALL_ABORT_LARGE_MS);
    expect(STALL_ABORT_LARGE_MS).toBeGreaterThan(STALL_ABORT_MEDIUM_MS);
    expect(STALL_ABORT_MEDIUM_MS).toBeGreaterThan(STALL_ABORT_MS);
  });
});

describe('b) 渲染层：15 秒没有新内容', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('15 秒没有新内容 ⇒ 说明在等模型 + 一句能做到的下一步；新内容一到就消失', () => {
    const first = [{ kind: 'thinking' as const, text: '先想一下' }];
    const { rerender } = render(
      <MessageTimelineBlock timeline={first} isDark={false} isStreaming contentClassName="ai-message-content" />,
    );
    expect(screen.queryByTestId('assistant-stall-notice')).toBeNull();

    act(() => {
      vi.advanceTimersByTime(15000);
    });
    const notice = screen.getByTestId('assistant-stall-notice');
    expect(notice.textContent).toContain('模型还在响应（已 15 秒）');
    // 中性：不解释内部原因、不预报时间
    expect(notice.textContent).not.toMatch(/预计|还需|重试第|网关|端点/);

    rerender(
      <MessageTimelineBlock
        timeline={[{ kind: 'thinking' as const, text: '先想一下，然后写' }]}
        isDark={false}
        isStreaming
        contentClassName="ai-message-content"
      />,
    );
    expect(screen.queryByTestId('assistant-stall-notice')).toBeNull();
  });
});

describe('c) 会话账本里能查到这一轮为什么失败', () => {
  it('收尾失败事件的原因要落到那一轮账本行上', () => {
    const events = [
      {
        trace_id: 't', request_id: 'r', generation_id: 'g:t1', event_type: 'TURN_START',
        summary: '', status: 'RUNNING', timestamp: 1, metadata: { turn: 1 },
      },
      {
        trace_id: 't', request_id: 'r', generation_id: 'g:t1', event_type: 'TURN_END',
        summary: '', status: 'COMPLETED', timestamp: 2, metadata: { turn: 1 },
      },
      {
        trace_id: 't', request_id: 'r', generation_id: 'g:t1', event_type: 'RUN_ERROR',
        summary: '本轮失败', status: 'FAILED', timestamp: 3,
        metadata: { error: '模型服务自己出错了，稍后再试' },
      },
    ] as never;
    const turns = buildSessionLedger(events, { model: 'p/m' });
    expect(turns).toHaveLength(1);
    expect(turns[0].error).toBe('模型服务自己出错了，稍后再试');
  });
});

describe('d) 封面失败：哪一步不行 + 下一步做什么', () => {
  it('每一步都给得出两句话，且不出现内部词', () => {
    const kinds = [
      'no_image_model', 'image_model_missing', 'image_model_not_configured',
      'image_provider_unsupported', 'reference_image_unusable', 'request_invalid', 'upstream_failed',
    ];
    kinds.forEach((kind) => {
      const copy = coverFailureCopy(kind);
      expect(copy.step.length).toBeGreaterThan(0);
      expect(copy.next.length).toBeGreaterThan(0);
      const line = coverFailureLine(kind);
      expect(line).toContain(copy.step);
      expect(line).not.toMatch(/baseUrl|provider|HTTP|400|500|状态码/i);
    });
    // 认不出来的标记给最保守的那句
    expect(coverFailureCopy('nonsense')).toEqual(COVER_FAILURE_FALLBACK);
  });

  it('后端标记优先；拿不到标记按状态码归类，不猜具体步骤', () => {
    expect(coverFailureKindFromError({ response: { headers: { 'x-cover-failure-kind': 'no_image_model' } } }))
      .toBe('no_image_model');
    expect(coverFailureKindFromError({ response: { status: 404 } })).toBe('image_model_missing');
    expect(coverFailureKindFromError({ response: { status: 400 } })).toBe('request_invalid');
    expect(coverFailureKindFromError(new Error('boom'))).toBe('upstream_failed');
  });
});