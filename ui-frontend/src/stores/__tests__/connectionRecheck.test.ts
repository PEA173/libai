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
    fakeStatus = 'connected';
    return Promise.resolve();
  },
}));

import { useConnectionStore } from '@/stores/useConnectionStore';

beforeEach(() => {
  order.length = 0;
  fakeStatus = 'disconnected';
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
});
