// @vitest-environment jsdom
/**
 * 底栏今日用量假 0 回归（2026-12-20）：
 * 接口形状异常 / code 非 0 必须抛错（面板显「—」），
 * 不许回空数组冒充「今日用量 0」；无记账行 hasData=false 明示。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const hoisted = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock('../client', () => ({
  default: { get: hoisted.get },
}));

import { tokenApi } from '../token';

describe('tokenApi 今日用量真值口径', () => {
  beforeEach(() => hoisted.get.mockReset());

  it('正常形状：透传 has_data 与总量', async () => {
    hoisted.get.mockResolvedValue({
      code: 0, message: 'success', date: '2026-12-20', timestamp: '2026-12-20 21:00:00',
      has_data: true, request_count: 3, total_tokens: 12345,
      data: [{ date_utc: '2026-12-20', model_name: 'z-ai/glm-5.3-flash', request_count: 3, total_tokens: 12345 }],
    });
    const res = await tokenApi.getTodayUsage();
    expect(res.hasData).toBe(true);
    expect(res.totalTokens).toBe(12345);
    expect(res.requestCount).toBe(3);
  });

  it('无记账行：hasData=false（面板显 —，不是 0）', async () => {
    hoisted.get.mockResolvedValue({
      code: 0, message: 'success', date: '2026-12-20', timestamp: '',
      has_data: false, request_count: 0, total_tokens: 0, data: [],
    });
    const res = await tokenApi.getTodayUsage();
    expect(res.hasData).toBe(false);
    expect(res.data).toEqual([]);
  });

  it('形状异常（无 data 数组）抛错，不回空数组假 0', async () => {
    hoisted.get.mockResolvedValue({ detail: 'warming_up' });
    await expect(tokenApi.getTodayUsage()).rejects.toThrow(/形状异常/);
  });

  it('code 非 0 抛错', async () => {
    hoisted.get.mockResolvedValue({ code: 500, message: 'db locked', data: [] });
    await expect(tokenApi.getTodayUsage()).rejects.toThrow(/code=500/);
  });

  it('历史接口形状异常同样抛错', async () => {
    hoisted.get.mockResolvedValue({ success: false });
    await expect(tokenApi.getHistoryUsage(7)).rejects.toThrow(/形状异常/);
  });
});
