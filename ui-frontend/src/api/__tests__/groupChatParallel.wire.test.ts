// @vitest-environment jsdom
/** 批次 F：协作模式必须写进请求体（后端据此做动态策略/混合评审）。 */
import { describe, it, expect, vi, afterEach } from 'vitest';

import { groupChatStream } from '../ai';

function sseResponse(frames: Array<Record<string, unknown>>): Response {
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      const enc = new TextEncoder();
      frames.forEach((f) => c.enqueue(enc.encode('data: ' + JSON.stringify(f) + '\n\n')));
      c.close();
    },
  });
  return { ok: true, status: 200, statusText: 'OK', body } as unknown as Response;
}

const MODELS = [
  { id: 'a', provider: 'deepseek', name: 'A', modelId: 'a-model' },
  { id: 'b', provider: 'deepseek', name: 'B', modelId: 'b-model' },
];

function stubFetch() {
  const fetchStub = vi.fn(() =>
    Promise.resolve(sseResponse([{ event: 'complete', success: true, conversation: [] }])),
  );
  vi.stubGlobal('fetch', fetchStub);
  return fetchStub;
}

function requestBody(fetchStub: ReturnType<typeof vi.fn>): Record<string, any> {
  return JSON.parse(String((fetchStub.mock.calls[0] as unknown as [string, { body: string }])[1].body));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('groupChatStream collaboration mode wire', () => {
  it('mode=auto 原样写进请求体，parallel 兜底为 false', async () => {
    const fetchStub = stubFetch();
    await groupChatStream(MODELS, [{ role: 'user', content: '聊聊选题' }], 2, { mode: 'auto' });
    const body = requestBody(fetchStub);
    expect(body.mode).toBe('auto');
    expect(body.parallel).toBe(false);
  });

  it('mode=parallel 同时置 parallel=true（旧后端兜底）', async () => {
    const fetchStub = stubFetch();
    await groupChatStream(MODELS, [{ role: 'user', content: '聊聊选题' }], 1, { mode: 'parallel' });
    const body = requestBody(fetchStub);
    expect(body.mode).toBe('parallel');
    expect(body.parallel).toBe(true);
  });

  it('不传 mode 时保持旧协议（只有 parallel 布尔）', async () => {
    const fetchStub = stubFetch();
    await groupChatStream(MODELS, [{ role: 'user', content: '聊聊选题' }], 1, { parallel: true });
    const body = requestBody(fetchStub);
    expect(body.mode).toBeUndefined();
    expect(body.parallel).toBe(true);
  });

  it('混合模式把评审模型 id 写进请求体', async () => {
    const fetchStub = stubFetch();
    await groupChatStream(MODELS, [{ role: 'user', content: '聊聊选题' }], 1, {
      mode: 'hybrid',
      reviewerModelId: 'b',
    });
    const body = requestBody(fetchStub);
    expect(body.mode).toBe('hybrid');
    expect(body.reviewer_model_id).toBe('b');
  });
});
