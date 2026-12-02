// @vitest-environment jsdom
/**
 * T-355 a) 「自动」判定被真正调用（发送路径断言，不许"函数存在但无人调"）
 *       c) 判定结果随消息记录且不抖动
 *       e) 四档映射请求体正确（thinking true/false + 附加提示文本）
 *
 * 只桩掉 axios / fetch，断言**真正要发出去的请求体**。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const hoisted = vi.hoisted(() => ({ post: vi.fn(), fetch: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  aiClient: { post: hoisted.post },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { aiChatWithUsage, aiChatStream } from '../ai';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  getAutoVerdictHistory,
  getLastAutoVerdict,
  noteToolActivity,
  resetAutoThinking,
} from '@/lib/autoThinking';
import { THINKING_HINT_HIGH, THINKING_HINT_MEDIUM } from '@/lib/reasoning';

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

function setEffort(effort: string) {
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm1',
    reasoningEffort: effort,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
}

const LONG_QUESTION = '请帮我分析一下：为什么这段对话的节奏让人出戏？给出三种改法并对比利弊。';

async function sent(text: string, effort: string): Promise<Record<string, any>> {
  setEffort(effort);
  await aiChatWithUsage([{ role: 'user', content: text }]);
  const call = hoisted.post.mock.calls[hoisted.post.mock.calls.length - 1];
  expect(call[0]).toBe('/ai/chat');
  return call[1] as Record<string, any>;
}

beforeEach(() => {
  hoisted.post.mockReset();
  hoisted.post.mockResolvedValue({ data: { response: 'ok', usage: null, sources: [] } });
  resetAutoThinking();
});

describe('a) 选「自动」时，发送路径真的判了一次', () => {
  it('长且带分析类词：判定为想 → 请求体 reasoning_effort=medium / enable_thinking=true / 带附加提示', async () => {
    const payload = await sent(LONG_QUESTION, 'auto');
    expect(payload.auto_thinking).toBeTruthy();
    expect(payload.auto_thinking.rule).toBe('analytical');
    expect(payload.auto_thinking.think).toBe(true);
    expect(payload.reasoning_effort).toBe('medium');
    expect(payload.enable_thinking).toBe(true);
    // 附加提示真的并进了请求体（第一条 system 消息）
    expect(Array.isArray(payload.messages)).toBe(true);
    expect(payload.messages[0]).toEqual({ role: 'system', content: THINKING_HINT_MEDIUM });
    expect(payload.messages[1]).toEqual({ role: 'user', content: LONG_QUESTION });
    // 判定记录真的写下了（不是"函数存在但无人调"）
    expect(getLastAutoVerdict()?.ruleId).toBe('analytical');
    expect(getAutoVerdictHistory()).toHaveLength(1);
  });

  it('很短的一句话：判定为不想 → reasoning_effort=off / enable_thinking=false / 不加提示', async () => {
    const payload = await sent('在吗', 'auto');
    expect(payload.auto_thinking.rule).toBe('short-simple');
    expect(payload.auto_thinking.think).toBe(false);
    expect(payload.reasoning_effort).toBe('off');
    expect(payload.enable_thinking).toBe(false);
    expect(payload.messages).toEqual([{ role: 'user', content: '在吗' }]);
    expect(getLastAutoVerdict()?.think).toBe(false);
  });

  it('规则 R1（重来口令）走的是发送路径，不是只写在文档里', async () => {
    const payload = await sent('重来一遍', 'auto');
    expect(payload.auto_thinking.rule).toBe('retry');
    expect(payload.enable_thinking).toBe(true);
  });

  it('规则 R2（会话里用过工具）走的是发送路径', async () => {
    noteToolActivity();
    const payload = await sent('继续', 'auto');
    expect(payload.auto_thinking.rule).toBe('multi-step');
    expect(payload.enable_thinking).toBe(true);
  });

  it('流式路径同一处口径：SSE 的请求体也带上判定结果（两条路径不分叉）', async () => {
    setEffort('auto');
    const encoder = new TextEncoder();
    hoisted.fetch.mockResolvedValue({
      ok: true,
      body: new ReadableStream({
        start(controller) {
          controller.enqueue(encoder.encode('data: {"type":"content","content":"好"}\n\n'));
          controller.enqueue(encoder.encode('data: [DONE]\n\n'));
          controller.close();
        },
      }),
    });
    vi.stubGlobal('fetch', hoisted.fetch as unknown as typeof fetch);
    await new Promise<void>((resolve) => {
      aiChatStream([{ role: 'user', content: LONG_QUESTION }], {}, {
        onChunk: () => {},
        onDone: () => resolve(),
        onError: () => resolve(),
      });
    });
    const body = JSON.parse(String(hoisted.fetch.mock.calls[0][1].body));
    expect(body.auto_thinking.think).toBe(true);
    expect(body.reasoning_effort).toBe('medium');
    expect(body.enable_thinking).toBe(true);
    expect(body.messages[0]).toEqual({ role: 'system', content: THINKING_HINT_MEDIUM });
    vi.unstubAllGlobals();
  });
});

describe('c) 判定随消息记录，同一条消息不抖动', () => {
  it('同一条长消息发两次：请求体里的判定完全一致，判定记录指向同一条', async () => {
    const first = await sent(LONG_QUESTION, 'auto');
    const firstVerdict = getLastAutoVerdict();
    const second = await sent(LONG_QUESTION, 'auto');
    const secondVerdict = getLastAutoVerdict();
    expect(second.auto_thinking).toEqual(first.auto_thinking);
    expect(secondVerdict).toBe(firstVerdict);
    expect(getAutoVerdictHistory()).toHaveLength(2); // 两次发送各记一次，但结论是同一份
  });

  it('不选「自动」时不写判定记录，也不带附加提示', async () => {
    const payload = await sent(LONG_QUESTION, 'high');
    expect(payload.auto_thinking).toBeUndefined();
    expect(getAutoVerdictHistory()).toHaveLength(0);
    expect(getLastAutoVerdict()).toBeNull();
  });
});

describe('e) 四档映射：请求体里的 thinking 与附加提示', () => {
  it('关闭：thinking=false、无提示', async () => {
    const payload = await sent(LONG_QUESTION, 'off');
    expect(payload.reasoning_effort).toBe('off');
    expect(payload.enable_thinking).toBe(false);
    expect(payload.messages).toHaveLength(1);
  });

  it('低：thinking=true、无提示（差别只在开关）', async () => {
    const payload = await sent(LONG_QUESTION, 'low');
    expect(payload.reasoning_effort).toBe('low');
    expect(payload.enable_thinking).toBe(true);
    expect(payload.messages).toHaveLength(1);
  });

  it('中：thinking=true + 先列要点', async () => {
    const payload = await sent(LONG_QUESTION, 'medium');
    expect(payload.enable_thinking).toBe(true);
    expect(payload.messages[0]).toEqual({ role: 'system', content: THINKING_HINT_MEDIUM });
  });

  it('高：thinking=true + 要点 + 自查', async () => {
    const payload = await sent(LONG_QUESTION, 'high');
    expect(payload.enable_thinking).toBe(true);
    expect(payload.messages[0]).toEqual({ role: 'system', content: THINKING_HINT_HIGH });
    expect(THINKING_HINT_HIGH).toContain('自查');
  });
});
