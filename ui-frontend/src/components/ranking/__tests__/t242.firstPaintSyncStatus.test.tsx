/**
 * T-242：首屏不拉同步状态 ⇒「上次同步 / 连续失败 / 最后错误」前 30 秒全是空的。
 *
 * 真因（T-241 真跑发现）：MarketRadar:983-988 只挂了 30 秒定时器，没有首屏立即拉取，
 * 于是进页面后 30 秒内 RankingSyncStamp 读到的是 store 初始值（null / 0），
 * 把「还没拉到」显示成「暂无记录」——拿不确定冒充结论（B 类）。
 *
 * 钉住六件事：
 *  a) 挂载即发请求（0 秒内就有，不必等 30 秒）；反向验证：去掉首屏拉取 ⇒ 本组必红；
 *  b) 首屏请求未回 ⇒ 不确定态（省略号），不许出现「暂无记录」；
 *  c) 首屏失败 ⇒ 中性提示 + 定时器继续重试（重试后提示撤掉）；
 *  d) 周期仍是 30 秒，且页面 + 状态条共用同一个轮询器（不叠加成两条）；
 *  e) 同步没跑到 done 就停 ⇒「可能没跑完」，不许说「同步结束了」；
 *  f) 共享轮询器写 store 的字段映射与 useRankingStore.fetchSyncStatus 一致（防漂移）。
 */
// @vitest-environment jsdom
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const syncMock = vi.hoisted(() => ({
  /** 每次 getSyncStatus 被调用的时间戳（证明"0 秒内就有请求"和 30 秒周期） */
  calls: [] as number[],
  impl: null as null | ((platform: string) => Promise<any>),
}));

vi.mock('../../../services/rankingApi', () => ({
  getSyncStatus: (platform: string = 'fanqie') => {
    syncMock.calls.push(Date.now());
    return syncMock.impl ? syncMock.impl(platform) : Promise.resolve(fullStatus());
  },
  getSyncConfig: async () => ({}),
  updateSyncConfig: async () => ({}),
  getSyncProgress: async () => ({
    isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0,
    phase: 'idle', current_category: '', started_at: null,
  }),
  getRanking: async () => ({ books: [], total: 0 }),
  triggerSyncNow: async () => ({ success: true, message: '' }),
  clearRankingCache: () => {},
}));

import RankingSyncStamp, { syncAgeDisplay } from '../RankingSyncStamp';
import { describeSyncFinish } from '../syncProgressModel';
import { applySyncStatus, useRankingSyncStatus } from '../useRankingSyncStatus';
import { useRankingStore } from '../../../stores/useRankingStore';
import {
  AGE_NEVER_RECORDED,
  SYNC_MAYBE_UNFINISHED,
  SYNC_STATUS_PENDING,
  SYNC_STATUS_UNREADABLE,
} from '../../../design-system/copy/plainCopy';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, '../../..'); // …/ui-frontend/src
const BASE = new Date('2026-11-01T08:00:00Z').getTime();

/** 后端真返回的一份同步状态（字段名就是后端 snake_case 原样） */
function fullStatus(over: Record<string, unknown> = {}) {
  return {
    platform: 'fanqie',
    isRunning: false,
    lastSyncAt: null,
    nextSyncAt: null,
    syncFrequency: '6hours',
    isAutoSync: true,
    progress: null,
    last_sync_at: '2026-11-01T07:50:00Z',
    last_sync_error: null,
    last_sync_attempt_at: '2026-11-01T07:50:00Z',
    consecutive_failures: 0,
    ...over,
  };
}

const baseState = {
  selectedPlatform: 'fanqie',
  isSyncRunning: false,
  lastFullSyncAt: null as string | null,
  nextSyncAt: null as string | null,
  lastSyncError: null as string | null,
  lastSyncAttemptAt: null as string | null,
  consecutiveSyncFailures: 0,
  dataTier: 'unknown' as const,
  dataAsOf: null as string | null,
  lastSyncTime: null as string | null,
  fetchedAt: null as string | null,
  consecutiveFetchFailures: 0,
  lastFetchFailedAt: null as string | null,
  isBackgroundRefreshing: false,
};

beforeEach(() => {
  useRankingStore.setState({ ...baseState });
  syncMock.calls = [];
  syncMock.impl = null;
});

afterEach(() => {
  vi.useRealTimers();
});

const flush = async () => {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
};

const setVisibility = (value: 'visible' | 'hidden') => {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => value });
};

/** 页面 + 状态条：MarketRadar 用的就是这个共享轮询器，这里用同一个组合压"不叠加" */
function PageAndStamp() {
  useRankingSyncStatus();
  return <RankingSyncStamp />;
}

describe('T-242 a) 挂载即拉一次（0 秒内，不等 30 秒）', () => {
  it('挂载同步渲染完就有一次 getSyncStatus，时间戳就是挂载时刻', () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    render(<RankingSyncStamp />);
    // 没有推进任何定时器
    expect(syncMock.calls).toEqual([BASE]);
  });

  it('页面 + 状态条同时挂载 ⇒ 仍然只有一次请求（共用一个轮询器）', () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    render(<PageAndStamp />);
    expect(syncMock.calls).toEqual([BASE]);
  });
});

describe('T-242 b) 首屏请求未回 ⇒ 不确定态，不许「暂无记录」', () => {
  it('请求悬着 ⇒ 显示省略号，且界面上没有"暂无记录"', async () => {
    let resolveHanging: ((value: unknown) => void) | null = null;
    syncMock.impl = () => new Promise((resolve) => { resolveHanging = resolve; });
    render(<RankingSyncStamp />);

    expect(screen.queryByText(new RegExp(AGE_NEVER_RECORDED))).toBeNull();
    expect(screen.getByText(new RegExp('上次同步：' + SYNC_STATUS_PENDING))).toBeInTheDocument();

    // 收尾：让悬着的请求落地，别把 inflight 留到下一个用例
    await act(async () => { resolveHanging?.(fullStatus()); });
    await flush();
  });

  it('请求回来且后端说"没同步过" ⇒ 这时才敢说「暂无记录」', async () => {
    syncMock.impl = async () => fullStatus({ last_sync_at: null });
    render(<RankingSyncStamp />);
    await flush();
    expect(screen.getByText(new RegExp('上次同步：' + AGE_NEVER_RECORDED))).toBeInTheDocument();
  });

  it('三态判据（纯函数）：pending 只给省略号，ready 才给"没记录"', () => {
    expect(syncAgeDisplay('pending', { kind: 'none' })).toBe(SYNC_STATUS_PENDING);
    expect(syncAgeDisplay('ready', { kind: 'none' })).toBe(AGE_NEVER_RECORDED);
    expect(syncAgeDisplay('error', { kind: 'none' })).toBeNull();
    // 手上真有时间时，pending 也照旧显示真实时距（不白白藏掉已知信息）
    expect(syncAgeDisplay('pending', { kind: 'age', text: '3 分钟前' })).toBe('3 分钟前');
  });
});

describe('T-242 c) 首屏失败 ⇒ 中性提示 + 定时器继续重试', () => {
  it('失败给中性人话（提到自动重试），30 秒后自动重试成功即撤掉提示', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    let firstCall = true;
    syncMock.impl = async () => {
      if (firstCall) { firstCall = false; throw new Error('boom'); }
      return fullStatus({ last_sync_at: null });
    };
    render(<RankingSyncStamp />);
    await flush();

    expect(screen.getByText(SYNC_STATUS_UNREADABLE)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(AGE_NEVER_RECORDED))).toBeNull();

    const before = syncMock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(syncMock.calls.length).toBe(before + 1); // 定时器真的重试了
    await flush();

    expect(screen.queryByText(SYNC_STATUS_UNREADABLE)).toBeNull();
    expect(screen.getByText(new RegExp('上次同步：' + AGE_NEVER_RECORDED))).toBeInTheDocument();
  });
});

describe('T-242 d) 周期仍是 30 秒，且切回来不叠加成两条轮询', () => {
  it('30 秒一格；切标签页补拉一次；卸载重挂不叠加', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    const view = render(<PageAndStamp />);
    expect(syncMock.calls).toHaveLength(1);
    await flush();

    // 后台再切回来 ⇒ 补拉一次（后台定时器会被节流，所以必须补）
    setVisibility('hidden');
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    setVisibility('visible');
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); });
    expect(syncMock.calls).toHaveLength(2);
    await flush();

    // 之后 30 秒只多一条（不是两条：页面与状态条共用同一个轮询器）
    for (let i = 0; i < 3; i += 1) {
      const before = syncMock.calls.length;
      await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
      expect(syncMock.calls.length).toBe(before + 1);
      await flush();
    }

    // 切页面回来（卸载再挂）⇒ 首屏立即再拉一次，之后依旧 30 秒一条
    view.unmount();
    render(<PageAndStamp />);
    const afterRemount = syncMock.calls.length;
    expect(afterRemount).toBeGreaterThan(0);
    await flush();
    const before = syncMock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(syncMock.calls.length).toBe(before + 1);
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(syncMock.calls.length).toBe(before + 2);
  });

  it('前三次请求的时序：t0、t0+30s、t0+60s', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE);
    render(<RankingSyncStamp />);
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    await flush();
    const offsets = syncMock.calls.slice(0, 3).map((t) => t - BASE);
    expect(offsets).toEqual([0, 30000, 60000]);
  });
});

describe('T-242 e) 没跑到 done 就停 ⇒「可能没跑完」，不许说「同步结束了」', () => {
  it('phase=syncing 且已停下 ⇒ 含「可能没跑完」、不含「同步结束了」', () => {
    const copy = describeSyncFinish({ phase: 'syncing', isRunning: false, success: 3, total: 74, failed: 0, skipped: 0 });
    expect(copy.level).toBe('warning');
    expect(copy.text).toContain(SYNC_MAYBE_UNFINISHED);
    expect(copy.text).not.toContain('同步结束了');
    expect(copy.text).toContain('成功 3/74');
  });

  it('phase 压根没有（老响应）⇒ 同样只说「可能没跑完」', () => {
    const copy = describeSyncFinish({ phase: undefined, isRunning: false, success: 1, total: 2, failed: 0, skipped: 0 });
    expect(copy.text).toContain(SYNC_MAYBE_UNFINISHED);
    expect(copy.text).not.toContain('同步结束了');
  });

  it('回归：真跑到 done 且没错 ⇒ 仍是「同步完成」，失败/零成功仍是中性收尾', () => {
    expect(describeSyncFinish({ phase: 'done', isRunning: false, success: 74, total: 74, failed: 0, skipped: 0 }))
      .toEqual({ level: 'success', text: '同步完成：成功 74/74' });
    const withFail = describeSyncFinish({ phase: 'done', isRunning: false, success: 70, total: 74, failed: 4, skipped: 2 });
    expect(withFail.level).toBe('warning');
    expect(withFail.text).toContain('同步结束了');
    expect(withFail.text).toContain('失败 4');
    expect(withFail.text).toContain('跳过 2');
  });
});

describe('T-242 f) 双入口字段映射不许漂移', () => {
  const KEYS = [
    'isSyncRunning', 'lastFullSyncAt', 'nextSyncAt', 'lastSyncDurationSeconds',
    'syncFrequency', 'isAutoSync', 'syncProgress', 'lastSyncError',
    'lastSyncAttemptAt', 'consecutiveSyncFailures',
  ] as const;
  const snapshot = () => {
    const state = useRankingStore.getState() as unknown as Record<string, unknown>;
    const picked: Record<string, unknown> = {};
    for (const key of KEYS) picked[key] = state[key];
    return picked;
  };

  it('applySyncStatus ≡ useRankingStore.fetchSyncStatus', async () => {
    const payload = fullStatus({
      isRunning: true,
      nextSyncAt: '2026-11-01T14:00:00Z',
      last_sync_error: '第三方站点超时',
      consecutive_failures: 2,
      lastSyncDurationSeconds: 512.5,
      progress: { total: 74, completed: 3, success: 3, failed: 0, skipped: 0, phase: 'syncing' },
    });

    useRankingStore.setState({ ...baseState });
    syncMock.impl = async () => payload;
    await useRankingStore.getState().fetchSyncStatus('fanqie');
    const viaStore = snapshot();

    useRankingStore.setState({ ...baseState });
    applySyncStatus(payload);
    const viaPoller = snapshot();

    expect(viaPoller).toEqual(viaStore);
    expect(viaStore.lastSyncError).toBe('第三方站点超时');
    expect(viaStore.consecutiveSyncFailures).toBe(2);
  });
});

describe('T-242 g) 源码守卫：首屏拉取不许回退成"只挂定时器"', () => {
  it('MarketRadar 用共享轮询器，且不再只挂 setInterval(fetchSyncStatus)', () => {
    const src = fs.readFileSync(path.resolve(SRC, 'views/market/MarketRadar.tsx'), 'utf-8');
    expect(src.includes('useRankingSyncStatus()')).toBe(true);
    expect(/setInterval\(\(\) => \{\s*fetchSyncStatus\(/m.test(src)).toBe(false);
  });

  it('状态条自己也会拉（拆出去单独用时不是空白）', () => {
    const src = fs.readFileSync(path.resolve(SRC, 'components/ranking/RankingSyncStamp.tsx'), 'utf-8');
    expect(src.includes('useRankingSyncStatus()')).toBe(true);
    expect(src.includes('SYNC_STATUS_UNREADABLE')).toBe(true);
  });
});
