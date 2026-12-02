// @vitest-environment jsdom
/**
 * 后端服务状态灯不许说谎（2026-10-03 实测复盘）。
 *
 * 现场：状态栏显示「后端服务: 连接异常」，同一时刻 `curl /api/health` 返回 200。
 * 三条机制叠在一起，全部在 startHeartbeat 的 catch 分支上（探针实测到的老行为）：
 *  1) 一次 5s 超时就把灯写成 disconnected —— 后端忙（扫榜 74 任务并发 10、FTS 重建
 *     这类堵住事件循环的活）时 /api/health 排队超 5s 是常态，一次抖动就焊死在红。
 *  2) 掉红立刻、回绿要等 30 秒后的下一跳 —— 后端已经好了，界面还能说半分钟连接异常。
 *  3) 超时分支不置 offlineMode —— 顶栏「已连接」与状态栏「连接异常」同屏，
 *     两条通道各说各话，用户只能得出"软件在数错"。
 *
 * 新口径：失败先立刻复查一次，两次都不行才定性；明确不可达=红灯+离线，
 * 连续超时=黄灯「响应超时」（不谎报断线）；非绿灯期间每 5 秒重探。
 * 判据是"两次确认"，不是"宽容到永不判红"：下面第 2、3 条专门钉住这一点。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import axios from 'axios';
import {
  startHeartbeat,
  stopHeartbeat,
  getCloudStatus,
  isOfflineMode,
  resetOfflineMode,
  forceBackendRecheck,
} from '../client';

/** 必须是**被拒绝的 promise**：返回裸 Error 对象会被 await 当成成功，
 *  整组用例就变成在测"没失败"（本轮第一版就这么静默假通过了一次）。 */
const okResp = () => Promise.resolve({ data: { status: 'ok' } });
const timeoutErr = () =>
  Promise.reject(
    Object.assign(new Error('timeout of 5000ms exceeded'), { code: 'ECONNABORTED' })
  );
/** vite 代理在 8001 停机时给的东西：收到了响应（HTTP 500 + 空 body），但进程不在 */
const proxyDownErr = () =>
  Promise.reject(
    Object.assign(new Error('Request failed with status code 500'), {
      code: 'ERR_BAD_RESPONSE',
      response: { status: 500, data: '' },
    })
  );

function mockHealth(...outcomes: Array<() => Promise<any>>) {
  let i = 0;
  return vi.spyOn(axios, 'get').mockImplementation(() => {
    const fn = i < outcomes.length ? outcomes[i] : outcomes[outcomes.length - 1];
    i += 1;
    return fn();
  });
}

// 每条用例都重装 fake 时钟，时钟基准会退回"真实 now"，于是上一条用例写下的重探冷却
// 时间戳会落到下一条的前面（负差值 = 永远在冷却里）。这里让时钟在用例之间单调前移，
// 冷却自然过期，生产代码不必为测试开后门。
let clockFloor = Date.now();

beforeEach(() => {
  vi.useFakeTimers();
  clockFloor += 120_000;
  vi.setSystemTime(new Date(clockFloor));
  resetOfflineMode();
});

afterEach(() => {
  stopHeartbeat();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('后端心跳的诚实性', () => {
  it('一次超时不算断线：立刻复查，复查通了就不许亮红', async () => {
    const spy = mockHealth(timeoutErr, okResp);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);

    expect(getCloudStatus().status).toBe('connected');
    expect(isOfflineMode()).toBe(false);
    // 必须真的复查过，而不是"干脆不判"
    expect(spy.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('连得上但一直不答话要说「响应超时」：既不谎报断线，也不焊死在绿', async () => {
    mockHealth(timeoutErr, timeoutErr);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);

    expect(getCloudStatus().status).toBe('unresponsive');
    // 「连接异常」会让用户去重启一个没坏的后端，所以这里不许置离线标志
    expect(isOfflineMode()).toBe(false);
  });

  it('明确不可达才判红，且判红必须同置离线标志（不许与「已连接」同屏）', async () => {
    mockHealth(proxyDownErr, proxyDownErr);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);

    expect(getCloudStatus().status).toBe('disconnected');
    expect(isOfflineMode()).toBe(true);
  });

  it('判红之后必须快速重探：后端好了不能在 30 秒里一直说连接异常', async () => {
    mockHealth(proxyDownErr, proxyDownErr);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(getCloudStatus().status).toBe('disconnected');

    // 此刻后端已经恢复，/api/health 立刻能回 200
    mockHealth(okResp);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(getCloudStatus().status).toBe('connected');
    expect(isOfflineMode()).toBe(false);
  });

  it('黄灯同样要快速重探：不答话结束之后自动回绿', async () => {
    mockHealth(timeoutErr, timeoutErr);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(getCloudStatus().status).toBe('unresponsive');

    mockHealth(okResp);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(getCloudStatus().status).toBe('connected');
  });

  it('健康时仍然只按 30s 一跳，不变成 5s 轮询风暴', async () => {
    const spy = mockHealth(okResp);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(spy.mock.calls.length).toBe(1);

    await vi.advanceTimersByTimeAsync(30_000);
    expect(spy.mock.calls.length).toBe(2);
  });

  it('卸载时探测还在途：stopHeartbeat 之后不许再续约', async () => {
    // 改成自续约定时器带来的新风险：老写法用 setInterval，卸载时清掉定时器就完了；
    // 新写法若不在续约前查一次"还在跑吗"，在途请求回来就会把心跳重新点着，
    // 于是心跳活过组件、每 30 秒继续打后端（和 ChapterEditor 那笔卸载期欠账同一类）。
    let release: (v: any) => void = () => {};
    const inflight = new Promise<any>((r) => { release = r; });
    const spy = vi.spyOn(axios, 'get').mockImplementation(() => inflight);

    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(spy.mock.calls.length).toBe(1);

    stopHeartbeat();
    release({ data: { status: 'ok' } });
    await vi.advanceTimersByTimeAsync(60_000);

    expect(spy.mock.calls.length).toBe(1);
  });
});

/**
 * 按需重探：手上已经有一只请求失败了，就不该再等下一次心跳。
 *
 * 这条是给 apiFetch 与全局助手的流式通道用的。那两处原先调的是
 * syncConnectionStatus()，它只把模块缓存抄进 store、**不发包**，
 * 于是"注释写着重探、实际什么都没探"——真停机时界面要撑到下一跳（实测 24 秒）
 * 才承认后端没了，而用户已经点过好几个失败按钮了。
 */
describe('按需重探后端', () => {
  it('心跳没跑也能当场定性：真停机 → 红灯 + 离线', async () => {
    mockHealth(proxyDownErr);
    await forceBackendRecheck();
    expect(getCloudStatus().status).toBe('disconnected');
    expect(isOfflineMode()).toBe(true);
  });

  it('并发失败只飞一次重探：不许把失败风暴放大成探测风暴', async () => {
    const spy = mockHealth(proxyDownErr);
    const a = forceBackendRecheck();
    const b = forceBackendRecheck();
    expect(a).toBe(b);
    await a;
    // 一次探测 + 一次抖动复查 = 2，不是 2×2
    expect(spy.mock.calls.length).toBe(2);
  });

  it('重探之后心跳按新状态重排：判红就 5 秒再看一次，不等 30 秒', async () => {
    mockHealth(okResp);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(getCloudStatus().status).toBe('connected');

    mockHealth(proxyDownErr);
    await forceBackendRecheck();
    expect(getCloudStatus().status).toBe('disconnected');

    // 后端回来了：重探已经把排程改成 5 秒，这里不该再等满 30 秒
    mockHealth(okResp);
    await vi.advanceTimersByTimeAsync(6_000);
    expect(getCloudStatus().status).toBe('connected');
  });

  it('一次故障里的连续失败只探一次：2 秒冷却内不许重复打 /api/health', async () => {
    // 实测代价：浏览器里挂机 24 秒打了 51 次 /api/health——只挡并发不够，
    // 串行的每个失败请求都会重新点一次探测。
    const spy = mockHealth(proxyDownErr);
    await forceBackendRecheck();
    expect(spy.mock.calls.length).toBe(2); // 1 次探测 + 1 次抖动复查

    await forceBackendRecheck();
    await forceBackendRecheck();
    expect(spy.mock.calls.length).toBe(2);

    await vi.advanceTimersByTimeAsync(2_100);
    await forceBackendRecheck();
    expect(spy.mock.calls.length).toBeGreaterThan(2);
  });
});
