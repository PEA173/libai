// @vitest-environment jsdom
/**
 * T-343 f) 请求体真的带上了这个字段，字段名与后端一致（backend/app/api/ai.py:1578 读的是 reasoning_effort）。
 *
 * 这里只断言「前端选择 → 请求体」这一段，桩掉 axios；
 * 后端那一段（reasoning_effort → 上游 payload）由 backend/tests/test_t343_effort_wire.py 断言。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const hoisted = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  aiClient: { post: hoisted.post },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { aiChatWithUsage } from '../ai';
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

async function sent(): Promise<Record<string, any>> {
  await aiChatWithUsage([{ role: 'user', content: 'hi' }]);
  const call = hoisted.post.mock.calls[hoisted.post.mock.calls.length - 1];
  expect(call[0]).toBe('/ai/chat');
  return call[1] as Record<string, any>;
}

beforeEach(() => {
  hoisted.post.mockReset();
  hoisted.post.mockResolvedValue({ data: { response: 'ok', usage: null, sources: [] } });
});

describe('T-343 f) 请求体字段（与后端同名字段 reasoning_effort）', () => {
  it.each([
    ['auto', 'off'],
    ['off', 'off'],
    ['low', 'low'],
    ['medium', 'medium'],
    ['high', 'high'],
  ])('选择 %s → 请求体 reasoning_effort=%s', async (selected, expected) => {
    setEffort(selected);
    const payload = await sent();
    expect(payload.reasoning_effort).toBe(expected);
    expect(payload.enable_thinking).toBe(expected !== 'off');
  });

  it('「自动」在拿到判定结果之前不发任何档位（按默认发）', async () => {
    setEffort('auto');
    const payload = await sent();
    // auto 不是发给模型的 effort：没有新鲜判定结果时解析为 off = 不发送
    expect(payload.reasoning_effort).not.toBe('auto');
    expect(payload.reasoning_effort).toBe('off');
  });

  it('模型未声明档位时，通用档位照样透传（后端对未声明模型只放行这三档）', async () => {
    useSettingsStore.setState({
      models: [{ ...MODEL, reasoningEfforts: undefined }] as never,
      currentModelId: 'm1',
      reasoningEffort: 'high',
    });
    const payload = await sent();
    expect(payload.reasoning_effort).toBe('high');
  });
});
