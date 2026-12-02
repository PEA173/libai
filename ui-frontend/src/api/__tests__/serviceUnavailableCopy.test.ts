// @vitest-environment jsdom
/**
 * 503 的文案不许承诺做不到的事（2026-10-31 实测现场）。
 *
 * 现场：封面创作点「提取风格」，界面弹「服务暂时不可用，正在使用本地缓存数据...」。
 * 那句话来自 axios 拦截器对**所有** 503 的统一处理，而这个接口没有缓存回退 ——
 * 用户被告知"已经在用缓存"，实际什么都没加载（台账 B 类：把状态说成做不到的事）。
 *
 * 新口径：后端给了 detail 就照它说；没有就给中性一句；任何 503 都不许出现「缓存」。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const warning = vi.fn();
const error = vi.fn();
vi.mock('@/utils/messageBus', () => ({
  messageBus: {
    warning: (...a: unknown[]) => warning(...a),
    error: (...a: unknown[]) => error(...a),
    success: vi.fn(),
    info: vi.fn(),
  },
}));

import { errorInterceptor } from '../client';

function make503(detail?: string) {
  const data = detail === undefined ? {} : { detail };
  // 必须带 request：拦截器第 185 行 `if (!error.request) return` 会早退（responseInterceptor
  // 已处理过的 success:false 走那条），缺了它整组用例测的是「没进分支」。
  return Object.assign(new Error('Request failed with status code 503'), {
    code: 'ERR_BAD_RESPONSE',
    request: {},
    config: { method: 'get', url: '/cover/analyze-style', headers: {} },
    response: { status: 503, data, config: { method: 'get', headers: {} } },
  }) as any;
}

const texts = () => warning.mock.calls.map((c) => String(c[0])).join(' | ');

describe('503 文案（T-255）', () => {
  beforeEach(() => {
    warning.mockClear();
    error.mockClear();
  });

  it('有 detail 时照后端说，不自己编', async () => {
    await errorInterceptor(make503('这项功能暂时不可用，请稍后再试')).catch(() => undefined);
    expect(texts()).toContain('这项功能暂时不可用，请稍后再试');
  });

  it('没有 detail 时给中性一句', async () => {
    await errorInterceptor(make503()).catch(() => undefined);
    expect(texts()).toContain('服务暂时不可用，请稍后重试');
  });

  it('任何 503 都不许出现「缓存」这种承诺', async () => {
    await errorInterceptor(make503()).catch(() => undefined);
    await errorInterceptor(make503('这项功能暂时不可用，请稍后再试')).catch(() => undefined);
    expect(texts()).not.toContain('缓存');
  });
});