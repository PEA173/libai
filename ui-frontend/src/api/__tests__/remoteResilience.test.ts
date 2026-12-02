// @vitest-environment jsdom
/**
 * 远程/弱网自适应（2026-10-22 手机经 cloudflare 隧道访问实测）：
 * - 远程来源 + 幂等 GET 超时：自动重试一次——隧道冷启动丢首个请求很常见，重试通常即
 *   成功，成功时不再弹「请求超时」（截图反馈的加载即弹超时提示就是这条链路）；
 * - 本机来源：不重试，维持既有口径（cancelledRequest.test 的「真超时仍然要报」不变）；
 * - 远程 GET 重试仍失败：报错 + 触发后端重探；
 * - 非幂等 POST：即使远程也不重试（防重复落库）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import type { AxiosError, AxiosInstance } from 'axios';
import axios from 'axios';
import { errorInterceptor } from '../client';
import { messageBus } from '../../utils/messageBus';
import { isRemoteAccess } from '../../utils/netEnv';

vi.mock('../../utils/netEnv', () => ({
  isRemoteAccess: vi.fn(() => false),
  isPageHidden: vi.fn(() => false),
}));

const mockedRemote = vi.mocked(isRemoteAccess);

const err = (patch: Record<string, unknown>) =>
  Object.assign(new Error(String(patch.message ?? 'failed')), {
    isAxiosError: true,
    config: { headers: {}, method: 'get', url: '/api/novel/list' },
    request: { responseURL: '/api/novel/list' },
    ...patch,
  }) as unknown as AxiosError;

function fakeRetryClient() {
  return {
    request: vi.fn().mockResolvedValue({ data: { success: true } }),
  } as unknown as AxiosInstance & { request: ReturnType<typeof vi.fn> };
}

function capture() {
  const seen: string[] = [];
  const off = messageBus.subscribe((e) => seen.push(`${e.type}:${e.content}`));
  return { seen, stop: () => off() };
}

beforeEach(() => {
  mockedRemote.mockReturnValue(false);
  vi.spyOn(axios, 'get').mockResolvedValue({ data: { status: 'ok' } } as never);
});

afterEach(() => vi.restoreAllMocks());

describe('远程弱网超时自适应', () => {
  it('远程 + 幂等 GET 超时：静默重试一次，不弹「请求超时」', async () => {
    mockedRemote.mockReturnValue(true);
    const { seen, stop } = capture();
    const retryClient = fakeRetryClient();
    const e = err({ code: 'ECONNABORTED', message: 'timeout of 60000ms exceeded' });
    await errorInterceptor(e, retryClient);
    expect(retryClient.request).toHaveBeenCalledTimes(1);
    expect((retryClient.request.mock.calls[0]![0] as Record<string, unknown>).__remoteNetRetry).toBe(1);
    stop();
    expect(seen.filter((m) => m.startsWith('error:'))).toEqual([]);
  });

  it('本机来源维持原口径：不重试、立即报超时', async () => {
    mockedRemote.mockReturnValue(false);
    const { seen, stop } = capture();
    const retryClient = fakeRetryClient();
    const e = err({ code: 'ECONNABORTED', message: 'timeout of 60000ms exceeded' });
    await expect(errorInterceptor(e, retryClient)).rejects.toBeTruthy();
    expect(retryClient.request).not.toHaveBeenCalled();
    stop();
    expect(seen.some((m) => m.includes('超时'))).toBe(true);
  });

  it('远程 GET 重试仍失败：报错一次并触发后端重探', async () => {
    mockedRemote.mockReturnValue(true);
    const { seen, stop } = capture();
    const retryClient = fakeRetryClient();
    retryClient.request.mockRejectedValue(new Error('still down') as never);
    const e = err({ code: 'ECONNABORTED', message: 'timeout of 60000ms exceeded' });
    await expect(errorInterceptor(e, retryClient)).rejects.toBeTruthy();
    expect(retryClient.request).toHaveBeenCalledTimes(1);
    stop();
    // 重试失败必须落到统一报错口径（不静默）；后端重探由 cancelledRequest.test 的
    // 「真超时仍然要报」覆盖——重探有 2s 模块级冷却，跨用例断言会抖
    expect(seen.filter((m) => m.startsWith('error:')).length).toBe(1);
  });

  it('远程 POST 超时不重试（防重复落库），直接报错', async () => {
    mockedRemote.mockReturnValue(true);
    const { seen, stop } = capture();
    const retryClient = fakeRetryClient();
    const e = err({ code: 'ECONNABORTED', message: 'timeout of 300000ms exceeded' });
    (e.config as unknown as Record<string, unknown>).method = 'post';
    await expect(errorInterceptor(e, retryClient)).rejects.toBeTruthy();
    expect(retryClient.request).not.toHaveBeenCalled();
    stop();
    expect(seen.some((m) => m.includes('超时'))).toBe(true);
  });
});
