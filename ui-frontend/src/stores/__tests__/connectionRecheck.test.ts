// @vitest-environment jsdom
/**
 * `recheckBackend` 必须"先探再抄"。
 *
 * 现场缺陷：调用方（apiFetch、全局助手）手上已经有一只请求失败了，想让界面立刻承认
 * 后端不通。原先它们调的是 `syncConnectionStatus()`——那只把 client 的缓存抄进 store，
 * 缓存本身没变，等于原地空转；状态栏要等 2 秒轮询 + 最长 30 秒心跳才动。
 * 这里钉的是"真的发一次探测"这件事，以及它的先后顺序：
 * 探完再抄，抄早了还是旧状态。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

type FakeStatus = 'disconnected' | 'connected';

const order: string[] = [];
let fakeStatus: FakeStatus = 'disconnected';
let probeSucceeds = true;

vi.mock('@/api/client', () => ({
  startHeartbeat: vi.fn(),
  stopHeartbeat: vi.fn(),
  startLocalHeartbeat: vi.fn(),
  stopLocalHeartbeat: vi.fn(),
  isOfflineMode: () => false,
  resetOfflineMode: vi.fn(),
  getLocalStatus: () => ({ status: 'offline', vram: '' }),
  getCloudStatus: () => {
    order.push('copy');
    return { status: fakeStatus };
  },
  forceBackendRecheck: () => {
    order.push('probe');
    if (probeSucceeds) fakeStatus = 'connected';
    return Promise.resolve();
  },
}));

// retryConnection 成功后会调 syncOfflineChanges；真实现走 IndexedDB，
// jsdom 没有 indexedDB 会炸出 unhandled error，这里只 stub 掉这一路。
vi.mock('../useNovelStore', () => ({
  useNovelStore: { getState: () => ({ syncOfflineChanges: vi.fn() }) },
}));

import { useConnectionStore } from '@/stores/useConnectionStore';

beforeEach(() => {
  order.length = 0;
  fakeStatus = 'disconnected';
  probeSucceeds = true;
  vi.unstubAllGlobals();
  useConnectionStore.setState({ cloudStatus: 'disconnected' });
});

describe('连接层按需重探', () => {
  it('recheckBackend 先真探测、再把结果抄进 store，状态当场翻转', async () => {
    await useConnectionStore.getState().recheckBackend();

    expect(order).toEqual(['probe', 'copy']);
    expect(useConnectionStore.getState().cloudStatus).toBe('connected');
  });

  it('syncConnectionStatus 单独调用不许被当成重探（它一个包都不发）', async () => {
    useConnectionStore.getState().syncConnectionStatus();
    expect(order).not.toContain('probe');
  });
  it('retryConnection 探测不通时请 dev server 拉起后端，拉起后再探并返回 true', async () => {
    probeSucceeds = false;
    const fetchMock = vi.fn(async () => {
      order.push('reconnect');
      probeSucceeds = true;
      return { ok: true } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);

    const ok = await useConnectionStore.getState().retryConnection();

    expect(fetchMock).toHaveBeenCalledWith('/__dev/backend/reconnect', { method: 'POST' });
    expect(order).toEqual(['probe', 'copy', 'reconnect', 'probe', 'copy']);
    expect(ok).toBe(true);
    expect(useConnectionStore.getState().cloudStatus).toBe('connected');
  });

  it('retryConnection 拉起失败时返回 false，不假装连上', async () => {
    probeSucceeds = false;
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false }) as Response));

    const ok = await useConnectionStore.getState().retryConnection();

    expect(ok).toBe(false);
    expect(useConnectionStore.getState().cloudStatus).toBe('disconnected');
  });

  it('retryConnection 失败原因明示进 retryError，按钮状态复位（不许点了没反应）', async () => {
    probeSucceeds = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: false,
        status: 502,
        json: async () => ({ ok: false, error: '端口 8000 被其他程序占用' }),
      }) as unknown as Response),
    );

    const ok = await useConnectionStore.getState().retryConnection();

    expect(ok).toBe(false);
    expect(useConnectionStore.getState().retrying).toBe(false);
    expect(useConnectionStore.getState().retryError).toContain('端口 8000 被其他程序占用');
  });

  it('开发版看门狗状态同步进 store 给横幅明示（自动重启中）', async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => ({
          ok: true,
          json: async () => ({
            ok: true,
            phase: 'restarting',
            message: '后端无响应，正在自动重启…（第 1/3 次）',
          }),
        }) as unknown as Response),
      );
      useConnectionStore.getState().startHeartbeat();
      await vi.advanceTimersByTimeAsync(2000);
      expect(useConnectionStore.getState().watchdogPhase).toBe('restarting');
      expect(useConnectionStore.getState().watchdogMessage).toContain('正在自动重启');
    } finally {
      useConnectionStore.getState().stopHeartbeat();
      vi.useRealTimers();
    }
  });

  it('retryConnection 成功后清掉 retryError', async () => {
    probeSucceeds = true;
    useConnectionStore.setState({ retryError: '上次失败' });

    const ok = await useConnectionStore.getState().retryConnection();

    expect(ok).toBe(true);
    expect(useConnectionStore.getState().retryError).toBe('');
    expect(useConnectionStore.getState().retrying).toBe(false);
  });
});
