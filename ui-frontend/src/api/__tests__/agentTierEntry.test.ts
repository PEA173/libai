// @vitest-environment jsdom
/**
 * T-013o：创作面板入口切换的路径判定（纯函数 + 开关读取）。
 *
 * 钉三件事：
 * ① 开关关闭（默认）走老路径 /api/ai/chat/stream —— 行为与今天逐位一致；
 * ② 开关打开才切到 /api/agent/chat/stream（服务端固定 creative 档）；
 * ③ 开关查询失败/超时/非 true 一律按关闭处理（绝不因探测失败静默换入口）。
 * 判定逻辑只有 resolveChatStreamEndpoint 一处实现，组件不做二次判断。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();

vi.mock('../client', () => ({
  default: { get: (...a: unknown[]) => get(...a) },
  aiClient: { get: (...a: unknown[]) => get(...a) },
}));

import {
  CREATIVE_CHAT_STREAM_ENDPOINT,
  LEGACY_CHAT_STREAM_ENDPOINT,
  creativeTierEntryEnabled,
  resetCreativeTierEntryCache,
  resolveChatStreamEndpoint,
  resolveCreativePanelEndpoint,
} from '../agentTierEntry';

beforeEach(() => {
  get.mockReset();
  resetCreativeTierEntryCache();
});

describe('创作面板端点选择（开关关闭 = 老路径）', () => {
  it('开关关闭走老路径，且就是改造前的字面 URL', () => {
    expect(resolveChatStreamEndpoint(false)).toBe(LEGACY_CHAT_STREAM_ENDPOINT);
    expect(resolveChatStreamEndpoint(false)).toBe('/api/ai/chat/stream');
  });

  it('开关打开走服务端固定 creative 档的新入口', () => {
    expect(resolveChatStreamEndpoint(true)).toBe(CREATIVE_CHAT_STREAM_ENDPOINT);
    expect(resolveChatStreamEndpoint(true)).toBe('/api/agent/chat/stream');
  });

  it('后端判 false → 创作面板仍走老路径', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { enabled: false } });
    await expect(resolveCreativePanelEndpoint()).resolves.toBe('/api/ai/chat/stream');
    expect(get).toHaveBeenCalledWith('/agent/creative-tier-entry');
  });

  it('后端判 true → 创作面板切到新入口', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { enabled: true } });
    await expect(resolveCreativePanelEndpoint()).resolves.toBe('/api/agent/chat/stream');
  });

  it('查询失败按关闭处理（不静默换入口）', async () => {
    get.mockRejectedValue(new Error('network down'));
    await expect(creativeTierEntryEnabled()).resolves.toBe(false);
    await expect(resolveCreativePanelEndpoint()).resolves.toBe('/api/ai/chat/stream');
  });

  it('返回值不是布尔 true（如字符串 "1"）也按关闭处理', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { enabled: '1' } });
    await expect(creativeTierEntryEnabled()).resolves.toBe(false);
  });

  it('开关状态进程内只查一次', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { enabled: true } });
    await resolveCreativePanelEndpoint();
    await resolveCreativePanelEndpoint();
    expect(get).toHaveBeenCalledTimes(1);
  });
});
