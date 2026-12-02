// @vitest-environment jsdom
/**
 * T-359 · 时间线占位段（首字等待期）
 *
 * 内核 headless 首字要 8~20s（CLI 冷启动 + 模型思考），这段窗口里 SSE 一条事件都
 * 没有。若不落占位段，消息没有时间线，渲染层就退回旧的等待态（只有「正在思考」
 * 四个字、没有秒数、也不显示「正在准备…」）。这里断言占位段真的落下去、真的被合并、
 * 收尾时真的被清掉。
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

/** 回放一段 SSE：lines 依次入队后关闭 */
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

/** 跑一轮流，返回每一次 onTimeline 快照与 onDone 的收尾时间线 */
async function run(lines: string[]) {
  sse(lines);
  vi.stubGlobal('fetch', hoisted.fetch as unknown as typeof fetch);
  const snapshots: Array<Array<{ kind: string; text?: string }>> = [];
  let finalTimeline: Array<{ kind: string; text?: string }> | undefined;
  await new Promise<void>((resolve) => {
    aiChatStream([{ role: 'user', content: '写一段开头' }], {}, {
      onChunk: () => {},
      onTimeline: (tl) => { snapshots.push(tl as never); },
      onDone: (_u, data) => { finalTimeline = data?.timeline as never; resolve(); },
      onError: () => resolve(),
    });
  });
  vi.unstubAllGlobals();
  return { snapshots, finalTimeline };
}

describe('T-359 · 占位段把首字等待期交给渲染层', () => {
  it('流一开就有占位段（第一条时间线快照 = 一个空思考段）', async () => {
    const { snapshots } = await run([
      'data: {"type":"status","phase":"turn_start"}\n\n',
      'data: {"type":"thinking","content":"先看结构。"}\n\n',
      'data: {"type":"content","content":"开头给你三种。"}\n\n',
      'data: {"type":"done"}\n\n',
    ]);
    expect(snapshots.length).toBeGreaterThan(1);
    expect(snapshots[0]).toEqual([{ kind: 'thinking', text: '' }]);
  });

  it('占位段被首条思考原地合并（不新开段、不丢字）', async () => {
    const { snapshots } = await run([
      'data: {"type":"thinking","content":"先看结构。"}\n\n',
      'data: {"type":"thinking","content":"再看节奏。"}\n\n',
      'data: {"type":"content","content":"三种改法如下。"}\n\n',
      'data: {"type":"done"}\n\n',
    ]);
    const withThinking = snapshots.find((s) => s[0]?.text === '先看结构。');
    expect(withThinking).toBeTruthy();
    expect(snapshots.at(-1)).toEqual([
      { kind: 'thinking', text: '先看结构。再看节奏。' },
      { kind: 'text', text: '三种改法如下。' },
    ]);
  });

  it('没有思考内容的轮次：收尾把占位段清掉，历史里不留空段', async () => {
    const { finalTimeline } = await run([
      'data: {"type":"content","content":"直接给答案。"}\n\n',
      'data: {"type":"done"}\n\n',
    ]);
    expect(finalTimeline).toEqual([{ kind: 'text', text: '直接给答案。' }]);
  });

  it('中断（用户停止生成）也不留占位段', async () => {
    const { finalTimeline } = await run([
      'data: {"type":"thinking","content":"想了一半。"}\n\n',
      'data: [DONE]\n\n',
    ]);
    expect(finalTimeline).toEqual([{ kind: 'thinking', text: '想了一半。' }]);
  });
});
