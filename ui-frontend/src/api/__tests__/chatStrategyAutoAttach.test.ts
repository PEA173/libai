// @vitest-environment jsdom
/**
 * 批次 H：任何 AI 对话入口（全局助手/编辑器助手/孵化对话）只要带 novel_id，
 * 前端 API 层就自动携带该作者的创作策略，后端统一注入 system。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const hoisted = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  aiClient: { post: hoisted.post },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { aiChatWithUsage } from '../ai';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { POLICY_STORAGE_KEY_PREFIX } from '@/views/editor/enhancementTypes';

const MODEL = {
  id: 'm1',
  name: 'test-model',
  provider: 'test',
  model: 'test-model',
  maxTokens: 4096,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
};

beforeEach(() => {
  hoisted.post.mockReset();
  hoisted.post.mockResolvedValue({ data: { response: 'ok', usage: null, sources: [] } });
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm1',
    reasoningEffort: 'off',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
  localStorage.clear();
});

describe('AI 对话入口自动携带创作策略', () => {
  it('带 novelId 时把 localStorage 策略归一后放进请求体', async () => {
    localStorage.setItem(
      POLICY_STORAGE_KEY_PREFIX + '42',
      JSON.stringify({
        goals: ['de_ai'],
        boundaries: ['pov'],
        lockedSpans: [{ text: ' 锁定句。 ' }],
        customPrompt: '不要写雨夜',
      }),
    );

    await aiChatWithUsage([{ role: 'user', content: '继续写' }], { novelId: 42 });
    const payload = hoisted.post.mock.calls[0][1] as Record<string, any>;

    expect(payload.novel_id).toBe(42);
    expect(payload.strategy).toMatchObject({
      goals: ['de_ai'],
      boundaries: ['pov'],
      locked_spans: [{ index: 0, text: '锁定句。' }],
      custom_prompt: '不要写雨夜',
    });
  });

  it('没有 novelId / 没有策略时不塞空 strategy', async () => {
    await aiChatWithUsage([{ role: 'user', content: '你好' }]);
    const payload = hoisted.post.mock.calls[0][1] as Record<string, any>;
    expect(payload.novel_id).toBeUndefined();
    expect(payload.strategy).toBeUndefined();
  });
});
