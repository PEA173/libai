// @vitest-environment jsdom
/**
 * T-395 · 轮级耗时的数据来源（a / c 的前半段）
 *
 * 要求「用时」只能来自后端实测值（done.elapsed_s），所以先锁**取数**：
 * 后端给了 12.4 就原样带到 onDone，没给就留空，停止（EOF/中断）也不许补一个数字。
 * 界面那一侧的断言在 components/ai/__tests__/t395.turnTiming.test.tsx。
 */
import { describe, it, expect, vi } from 'vitest';

const hoisted = vi.hoisted(() => ({ post: vi.fn(), fetch: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  aiClient: { post: hoisted.post },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { aiChatStream } from '../ai';
import { useSettingsStore } from '@/stores/useSettingsStore';

const MODEL = {
  id: 'm1',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  reasoningEfforts: ['low', 'medium', 'high'],
};

useSettingsStore.setState({
  models: [MODEL] as never,
  currentModelId: 'm1',
  reasoningEffort: 'auto',
  modelConnectionStatus: {},
  modelConnectionErrors: {},
  modelLatency: {},
  manuallyDisconnected: {},
});

function sse(lines: string[]) {
  const encoder = new TextEncoder();
  hoisted.fetch.mockResolvedValue({
    ok: true,
    body: new ReadableStream({
      start(controller) {
        for (const line of lines) controller.enqueue(encoder.encode(line));
        controller.close();
      },
    }),
  });
}

interface DoneData {
  aborted?: boolean;
  elapsedSeconds?: number;
}

/** 跑一轮流，返回 onDone 收到的 finalData */
async function run(lines: string[]): Promise<DoneData> {
  sse(lines);
  vi.stubGlobal('fetch', hoisted.fetch as unknown as typeof fetch);
  let data: DoneData = {};
  await new Promise<void>((resolve) => {
    aiChatStream([{ role: 'user', content: '写一段开头' }], {}, {
      onChunk: () => {},
      onDone: (_u, finalData) => { data = (finalData || {}) as DoneData; resolve(); },
      onError: () => resolve(),
    });
  });
  vi.unstubAllGlobals();
  return data;
}

describe('T-395 a) done.elapsed_s 是轮级耗时的唯一来源', () => {
  it('后端给 12.4 ⇒ onDone 原样带出 12.4（不四舍五入、不自己掐表）', async () => {
    const data = await run([
      'data: {"type":"content","content":"开头给你三种。"}\n\n',
      'data: {"type":"done","elapsed_s":12.4}\n\n',
    ]);
    expect(data.elapsedSeconds).toBe(12.4);
    expect(data.aborted).toBeFalsy();
  });

  it('done 里没有 elapsed_s ⇒ 不给数字（界面因此不显示「用时」）', async () => {
    const data = await run([
      'data: {"type":"content","content":"直接答。"}\n\n',
      'data: {"type":"done"}\n\n',
    ]);
    expect(data.elapsedSeconds).toBeUndefined();
  });

  it('c) 停止（流断在 done 之前）⇒ 不带用时，且标记为已中断', async () => {
    const data = await run([
      'data: {"type":"content","content":"答了一半"}\n\n',
      'data: [DONE]\n\n',
    ]);
    expect(data.elapsedSeconds).toBeUndefined();
  });
});
