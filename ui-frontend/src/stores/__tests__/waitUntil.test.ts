/**
 * `waitUntil` 的定时器纪律（useSettingsStore.fetchModels 的两处等待用的就是它）。
 *
 * 旧写法是 `check()` 每 100ms 自我重排 + 旁边挂一个 `setTimeout(resolve, N)` 兜底。
 * 兜底到点把 promise resolve 了，却没人叫停 check —— 于是页面上永久留下一个
 * 每 100ms 醒一次的轮询（每来一次并发 fetchModels 就多一个）。
 * 功能上看不出毛病，代价是 CPU 与唤醒一直花着，测试环境里还会把定时器带到
 * 环境拆除之后。下面两条断言量的就是"到点之后还剩几个定时器"。
 */
// @vitest-environment jsdom
import { describe, it, expect, afterEach, vi } from 'vitest';
import { waitUntil } from '../useSettingsStore';

afterEach(() => {
  vi.useRealTimers();
});

describe('waitUntil', () => {
  it('条件一直不成立：到点必须 resolve，且轮询自己停干净', async () => {
    vi.useFakeTimers();
    let resolved = false;
    const p = waitUntil(() => false, 5000).then(() => { resolved = true; });

    await vi.advanceTimersByTimeAsync(5000);
    await p;
    expect(resolved).toBe(true);

    // 让最后一个已排程的 tick 跑完，再看有没有人继续续命
    await vi.advanceTimersByTimeAsync(500);
    expect(vi.getTimerCount(), `兜底超时之后还剩 ${vi.getTimerCount()} 个定时器在跑`).toBe(0);
  });

  it('条件成立：立刻 resolve，不再等到兜底，也不留定时器', async () => {
    vi.useFakeTimers();
    let flag = false;
    const p = waitUntil(() => flag, 5000);

    await vi.advanceTimersByTimeAsync(300);
    flag = true;
    await vi.advanceTimersByTimeAsync(100);
    await p;

    await vi.advanceTimersByTimeAsync(6000);
    expect(vi.getTimerCount(), `条件已成立却还有 ${vi.getTimerCount()} 个定时器活着`).toBe(0);
  });
});
