// @vitest-environment jsdom
/**
 * 预期重启窗（2026-12-23 安装版实测）：点补丁「立即重启」后后端按计划退出、
 * 桌面壳看门狗拉起，瞬断期间全局心跳/请求报错弹常驻「无法连接到后端服务，
 * 请确认后端已启动」，与「正在重启…」同屏。窗内瞬断不许弹警告不许进离线；
 * 恢复自动关窗；窗到期仍不通必须按真故障明示，不无限抑制。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import axios from 'axios';
import type { AxiosError } from 'axios';
import {
  startHeartbeat,
  stopHeartbeat,
  getCloudStatus,
  isOfflineMode,
  resetOfflineMode,
  beginExpectedBackendRestart,
  endExpectedBackendRestart,
  isExpectedBackendRestart,
  errorInterceptor,
} from '../client';
import { messageBus } from '../../utils/messageBus';

vi.mock('../../utils/netEnv', () => ({
  isRemoteAccess: vi.fn(() => false),
  isPageHidden: vi.fn(() => false),
}));

const okResp = () => Promise.resolve({ data: { status: 'ok' } });
const proxyDownErr = () =>
  Promise.reject(
    Object.assign(new Error('Request failed with status code 500'), {
      code: 'ERR_BAD_RESPONSE',
      response: { status: 500, data: '' },
    }),
  );

function mockHealth(...outcomes: Array<() => Promise<any>>) {
  let i = 0;
  return vi.spyOn(axios, 'get').mockImplementation(() => {
    const fn = i < outcomes.length ? outcomes[i] : outcomes[outcomes.length - 1];
    i += 1;
    return fn();
  });
}

function capture() {
  const seen: string[] = [];
  const off = messageBus.subscribe((e) => seen.push(`${e.type}:${e.content}`));
  return { seen, stop: () => off() };
}

let clockFloor = Date.now();
beforeEach(() => {
  vi.useFakeTimers();
  clockFloor += 300_000;
  vi.setSystemTime(new Date(clockFloor));
  resetOfflineMode();
  endExpectedBackendRestart();
});

afterEach(() => {
  stopHeartbeat();
  endExpectedBackendRestart();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('预期重启窗', () => {
  it('窗内心跳探不通：不判红、不置离线、不弹无法连接', async () => {
    const { seen, stop } = capture();
    mockHealth(proxyDownErr, proxyDownErr);
    beginExpectedBackendRestart(90_000);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    stop();
    expect(getCloudStatus().status).toBe('testing');
    expect(isOfflineMode()).toBe(false);
    expect(seen.filter((m) => m.includes('无法连接到后端'))).toEqual([]);
  });

  it('窗内普通请求失败：不弹无法连接，错误照旧抛给调用方', async () => {
    const { seen, stop } = capture();
    beginExpectedBackendRestart(90_000);
    const e = Object.assign(new Error('connect ECONNREFUSED'), {
      isAxiosError: true,
      code: 'ECONNREFUSED',
      config: { headers: {}, method: 'get', url: '/api/novel/list' },
      request: {},
    }) as unknown as AxiosError;
    await expect(errorInterceptor(e)).rejects.toBeTruthy();
    stop();
    expect(isOfflineMode()).toBe(false);
    expect(seen.filter((m) => m.includes('无法连接到后端'))).toEqual([]);
  });

  it('后端恢复：自动关窗回绿，不留离线', async () => {
    mockHealth(proxyDownErr, proxyDownErr, okResp);
    beginExpectedBackendRestart(90_000);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(getCloudStatus().status).toBe('testing');
    // 窗内快探（5s 档）确认恢复
    await vi.advanceTimersByTimeAsync(6_000);
    expect(getCloudStatus().status).toBe('connected');
    expect(isOfflineMode()).toBe(false);
    expect(isExpectedBackendRestart()).toBe(false);
  });

  it('窗到期仍不通：按真故障明示，不无限抑制', async () => {
    const { seen, stop } = capture();
    mockHealth(proxyDownErr);
    beginExpectedBackendRestart(10_000);
    startHeartbeat();
    await vi.advanceTimersByTimeAsync(0);
    expect(isOfflineMode()).toBe(false);
    await vi.advanceTimersByTimeAsync(11_000);
    stop();
    expect(getCloudStatus().status).toBe('disconnected');
    expect(isOfflineMode()).toBe(true);
    expect(seen.some((m) => m.includes('无法连接到后端'))).toBe(true);
  });
});
