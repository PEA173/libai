// @vitest-environment jsdom
/**
 * 用系统浏览器打开当前页的通道钉子：
 *  1. 桌面壳优先 shell 通道，http 页也走 shell（壳已放行 http）
 *  2. 壳拒绝（旧壳只放行 https）→ 退后端兜底，不直接失败
 *  3. 网页版先开新标签，被拦退后端
 *  4. 全失败如实报错带复制网址出路；非 http/https 不动手
 */
import { describe, expect, it, vi } from 'vitest';
import { openUrlInSystemBrowser } from '../openInSystemBrowser';

describe('openUrlInSystemBrowser', () => {
  it('桌面壳优先 shell，https 与 http 都走 shell', async () => {
    const shellOpen = vi.fn(async () => true);
    const backendOpen = vi.fn(async () => ({}));
    await expect(
      openUrlInSystemBrowser('https://example.com/a', { shellOpen, backendOpen }),
    ).resolves.toEqual({ ok: true, via: 'shell' });
    await expect(
      openUrlInSystemBrowser('http://example.com/old', { shellOpen, backendOpen }),
    ).resolves.toEqual({ ok: true, via: 'shell' });
    expect(backendOpen).not.toHaveBeenCalled();
  });

  it('壳拒绝 http（旧壳）时退后端兜底打开', async () => {
    const shellOpen = vi.fn(async () => false);
    const backendOpen = vi.fn(async () => ({}));
    await expect(
      openUrlInSystemBrowser('http://example.com/old', { shellOpen, backendOpen }),
    ).resolves.toEqual({ ok: true, via: 'backend' });
    expect(backendOpen).toHaveBeenCalledWith('http://example.com/old');
  });

  it('网页版先开新标签，被弹窗拦截退后端', async () => {
    const backendOpen = vi.fn(async () => ({}));
    await expect(
      openUrlInSystemBrowser('https://example.com', {
        shellOpen: null,
        windowOpen: () => ({}),
        backendOpen,
      }),
    ).resolves.toEqual({ ok: true, via: 'window' });
    await expect(
      openUrlInSystemBrowser('https://example.com', {
        shellOpen: null,
        windowOpen: () => null,
        backendOpen,
      }),
    ).resolves.toEqual({ ok: true, via: 'backend' });
  });

  it('全失败如实报错，不假成功；非网页地址不动手', async () => {
    const result = await openUrlInSystemBrowser('https://example.com', {
      shellOpen: async () => false,
      backendOpen: async () => {
        throw Object.assign(new Error('Request failed'), {
          response: { data: { detail: '没找到可用的系统浏览器，网址没有打开' } },
        });
      },
    });
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toContain('没找到可用的系统浏览器');
      expect(result.error).toContain('复制网址');
    }
    const backendOpen = vi.fn(async () => ({}));
    const bad = await openUrlInSystemBrowser('about:blank', { shellOpen: null, backendOpen });
    expect(bad.ok).toBe(false);
    expect(backendOpen).not.toHaveBeenCalled();
  });
});
