/**
 * `apiJson` 的三条契约（2026-10-02 统一跨源请求归因时加）。
 *
 * 背景：项目里 54 处裸 fetch，其中两处拼绝对地址 `http://127.0.0.1:8001`
 * （跨源、绕开 vite 代理与 axios 拦截器），另有几处**不判 `resp.ok`**——
 * 后端 500 时 `resp.json()` 抛的是 JSON 解析错误，界面只剩"没有数据"。
 * 这个包装存在的意义就是把这两类"失败被说成正常"堵在入口。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';

// vi.mock 会被提到文件顶部，工厂函数又在 import 时被执行，
// 所以 spy 必须用 vi.hoisted 建，否则命中 "Cannot access before initialization"
const syncConnectionStatus = vi.hoisted(() => vi.fn());
const recheckBackend = vi.hoisted(() => vi.fn());

vi.mock('@/stores/useConnectionStore', () => ({
  useConnectionStore: {
    getState: () => ({ isOnline: true, syncConnectionStatus, recheckBackend }),
  },
}));

import { apiJson, ApiHttpError } from '@/lib/apiFetch';

afterEach(() => {
  vi.unstubAllGlobals();
  syncConnectionStatus.mockClear();
  recheckBackend.mockClear();
});

describe('apiJson', () => {
  it('绝对地址在发请求前就抛——不许悄悄变成跨源 CORS 玄学', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    await expect(apiJson('http://127.0.0.1:8001/api/market/compatibility/1'))
      .rejects.toThrow(/同源相对路径/);
    expect(fetchSpy, '绝对地址应该在触网之前就被拦下').not.toHaveBeenCalled();
  });

  it('相对但缺前导斜杠也拒绝（会被浏览器解析成奇怪的路径）', async () => {
    vi.stubGlobal('fetch', vi.fn());
    await expect(apiJson('api/health')).rejects.toThrow(/以 \/ 开头/);
  });

  it('非 2xx 抛 ApiHttpError，并带出后端 detail（而不是让 resp.json() 抛解析错误）', async () => {
    // Response 的 body 只能读一次，必须每次给新实例（用 mockResolvedValue 复用同一
    // 实例会让第二次调用读到已消费 body，detail 悄悄变 undefined——那是测试的假红）
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(new Response(
      JSON.stringify({ detail: '模型未配置' }),
      { status: 500, statusText: '', headers: { 'Content-Type': 'application/json' } },
    ))));
    await expect(apiJson('/api/ai/chat')).rejects.toBeInstanceOf(ApiHttpError);
    const err = await apiJson('/api/ai/chat').catch((e) => e) as ApiHttpError;
    expect(err.status).toBe(500);
    expect(err.detail).toBe('模型未配置');
  });

  it('空 body 的 500（vite 代理在后端停机时的形状）也要成为可归因的错误', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 500 })));
    const err = await apiJson('/api/health').catch((e) => e) as ApiHttpError;
    expect(err).toBeInstanceOf(ApiHttpError);
    expect(err.status).toBe(500);
    expect(err.message).toMatch(/HTTP 500/);
    // 代理形态的 5xx 不是 fetch 拒绝，传输层那个 catch 抓不到它——
    // 而它恰恰是"8001 停机时浏览器看到的形状"，所以这里必须请连接层重探一次。
    expect(recheckBackend).toHaveBeenCalledTimes(1);
  });

  it('后端给了 detail 的 5xx 不算停机：不许每个业务错误都触发一次重探', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(
      new Response(JSON.stringify({ detail: '模型未配置' }), {
        status: 500,
        headers: { 'Content-Type': 'application/json' },
      },
    ))));
    await expect(apiJson('/api/health')).rejects.toBeInstanceOf(ApiHttpError);
    expect(recheckBackend).not.toHaveBeenCalled();
  });

  it('传输层失败必须顺手让连接层重探一次（顶栏不该继续亮 30 秒"已连接"）', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => {
      throw new TypeError('Failed to fetch');
    }));
    await expect(apiJson('/api/health')).rejects.toThrow('Failed to fetch');
    // 必须走"真发一次探测"那条路。这里原先钉的是 syncConnectionStatus，
    // 而它只把模块缓存抄进 store、不发包——用例绿着，机制却是空转。
    expect(recheckBackend).toHaveBeenCalledTimes(1);
    expect(syncConnectionStatus).not.toHaveBeenCalled();
  });

  it('2xx 正常返回 JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ ok: 1 }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )));
    await expect(apiJson('/api/health')).resolves.toEqual({ ok: 1 });
    expect(recheckBackend).not.toHaveBeenCalled();
    expect(syncConnectionStatus).not.toHaveBeenCalled();
  });
});
