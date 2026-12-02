// @vitest-environment jsdom
/**
 * 首帧不许指控后端。
 *
 * 页面加载时还没有任何探测结果，但模块与 store 的初值曾经写成 'disconnected'，
 * 状态栏于是先亮一下「后端服务: 连接异常」再变绿 —— 一个从没发生过的故障被演给用户看。
 * 判"坏"必须有证据，初态只能是「检测中」。
 *
 * 用 vi.resetModules() 拿一份全新模块实例：心跳状态是 client.ts 的模块级变量，
 * 直接读会被同目录其它用例的 startHeartbeat 污染。
 */
import { describe, it, expect, vi } from 'vitest';

describe('连接信号首帧', () => {
  it('client 层未探测时的状态不是 disconnected', async () => {
    vi.resetModules();
    const mod = await import('../client');
    expect(mod.getCloudStatus().status).toBe('testing');
  });

  it('store 初值同样不能是 disconnected（壳直接用它渲染状态栏）', async () => {
    vi.resetModules();
    const { useConnectionStore } = await import('@/stores/useConnectionStore');
    expect(useConnectionStore.getState().cloudStatus).toBe('testing');
  });
});
