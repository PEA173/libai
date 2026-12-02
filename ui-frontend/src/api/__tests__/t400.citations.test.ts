// @vitest-environment jsdom
/**
 * T-400（C-12）· done.citations 的取数与结构（前端一侧）
 *
 * 后端逐条回查后把结论放在 done.citations；前端只**照搬**，不重算、不猜。
 * 这里钉：结构对就原样带出、结构缺字段就按空处理、没给就不塞一个空壳
 * （那一行提示的出现与否只看后端结论，前端不自己判路径存不存在）。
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
  citations?: { total: number; verified: number; missing: string[]; unreachable: string[] };
}

async function run(lines: string[]): Promise<DoneData> {
  sse(lines);
  vi.stubGlobal('fetch', hoisted.fetch as unknown as typeof fetch);
  let data: DoneData = {};
  await new Promise<void>((resolve) => {
    aiChatStream([{ role: 'user', content: '哪些文件？' }], {}, {
      onChunk: () => {},
      onDone: (_u, finalData) => { data = (finalData || {}) as DoneData; resolve(); },
      onError: () => resolve(),
    });
  });
  vi.unstubAllGlobals();
  return data;
}

describe('T-400 e) done.citations 取数与结构', () => {
  it('后端给了结论 ⇒ 原样带出（total / verified / missing / unreachable）', async () => {
    const data = await run([
      'data: {"type":"content","content":"见 \`backend/ags/agents.md\`。"}\n\n',
      'data: {"type":"done","citations":{"total":5,"verified":4,"missing":["backend/ags/agents.md"],"unreachable":[]}}\n\n',
    ]);
    expect(data.citations).toEqual({
      total: 5,
      verified: 4,
      missing: ['backend/ags/agents.md'],
      unreachable: [],
    });
  });

  it('后端没给 citations ⇒ 不带这个字段（界面因此不显示那一行）', async () => {
    const data = await run([
      'data: {"type":"content","content":"直接答。"}\n\n',
      'data: {"type":"done"}\n\n',
    ]);
    expect(data.citations).toBeUndefined();
  });

  it('结构脏（缺字段 / 类型不对）⇒ 归一成空清单，不炸', async () => {
    const data = await run([
      'data: {"type":"done","citations":{"total":"x","missing":"nope","unreachable":[1,"https://a.b/c"]}}\n\n',
    ]);
    expect(data.citations).toEqual({
      total: 0,
      verified: 0,
      missing: [],
      unreachable: ['https://a.b/c'],
    });
  });
});
