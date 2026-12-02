// @vitest-environment jsdom
/**
 * 用户自己点「停止」不是网络故障。
 *
 * 实测（2026-09-26 21:5x 浏览器）：整模块重写到第 2 轮时点「停止」，界面上同时出现
 * 两条互相打脸的提示——「已停止：这一篇整模块结果没有写入」和「网络请求失败，请稍后重试」。
 * 后者来自全局响应拦截器：它把 AbortController 触发的取消当成"没拿到响应"。
 * 小白读到"网络请求失败"只会去检查自己的网，而真正该知道的是"我按了停止"。
 *
 * 直接测拦截器本身：走真 axios 时 jsdom 里还有一颗 localStorage 崩溃会把错误对象换掉，
 * 断言会变成在测框架而不是在测这段逻辑。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import type { AxiosError } from 'axios';
import axios from 'axios';
import { errorInterceptor } from '../client';
import { messageBus } from '../../utils/messageBus';

const err = (patch: Record<string, unknown>) =>
  Object.assign(new Error(String(patch.message ?? 'failed')), {
    isAxiosError: true,
    config: { headers: {} },
    request: { responseURL: '/api/incubate/generate-stage' },
    ...patch,
  }) as unknown as AxiosError;

function capture() {
  const seen: string[] = [];
  const off = messageBus.subscribe((e) => seen.push(`${e.type}:${e.content}`));
  return { seen, stop: () => off() };
}

afterEach(() => vi.restoreAllMocks());

describe('中断请求的提示口径', () => {
  it('自己取消的请求不弹"网络请求失败"，但错误照旧抛回调用方', async () => {
    const { seen, stop } = capture();
    const canceled = err({ code: 'ERR_CANCELED', message: 'canceled' });
    await expect(errorInterceptor(canceled)).rejects.toBe(canceled);
    stop();
    expect(seen.filter((m) => m.startsWith('error:'))).toEqual([]);
  });

  it('axios 自己的 Cancel 对象同样静默', async () => {
    const { seen, stop } = capture();
    const e = err({ message: 'canceled' });
    (e as unknown as { __CANCEL__: boolean }).__CANCEL__ = true;
    await expect(errorInterceptor(e)).rejects.toBe(e);
    stop();
    expect(seen.filter((m) => m.startsWith('error:'))).toEqual([]);
  });

  it('真超时仍然要报：防住"为了安静把错误全咽下去"', async () => {
    const { seen, stop } = capture();
    // 超时路径现在会请连接层**重探一次**（不等 30 秒心跳）。这里不打桩的话，
    // 用例会在测试环境里真发一个 /api/health 请求。
    const probe = vi.spyOn(axios, 'get').mockResolvedValue({ data: { status: 'ok' } } as any);
    await expect(
      errorInterceptor(err({ code: 'ECONNABORTED', message: 'timeout of 60000ms exceeded' }))
    ).rejects.toBeTruthy();
    expect(probe).toHaveBeenCalledTimes(1);
    stop();
    expect(seen.some((m) => m.includes('超时'))).toBe(true);
  });

  it('后端真回 502 时仍然要报出原因', async () => {
    const { seen, stop } = capture();
    await expect(
      errorInterceptor(
        err({ message: 'Request failed with status code 502', response: { status: 502, data: { detail: '模型不可用' } } })
      )
    ).rejects.toBeTruthy();
    stop();
    expect(seen.filter((m) => m.startsWith('error:')).length).toBeGreaterThan(0);
  });
});
