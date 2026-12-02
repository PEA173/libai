/**
 * T-239：同步进度"看得见、说得准"，且「已有任务在跑」不许当失败弹红。
 *
 * 钉住这些事：
 *  a) 同步中要有进度条 + 「已完成 X/Y · NN%」+ 当前分类 + 已用时间；
 *  b) 跑完变完成态（几秒后淡出，不常挂）；
 *  c) 轮询 2s 一次，isRunning 变 false 就停（调用次数不再增长）；
 *  d) 后端回「已有同步任务正在运行」= 正常态：不弹红，直接显示当前进度；
 *  e) 真失败（last_sync_error 非空）才给中性错误 + 重试；
 *  f) 跑完自动刷新榜单与 sync-status；
 *  g) 10 分钟没推进 ⇒ 「同步似乎中断了（可重试）」；
 *  h) 频率键以后端枚举为唯一真源，不认识就显式"未知"，绝不静默回落成 daily。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, render, screen, act } from '@testing-library/react';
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

const api = vi.hoisted(() => ({
  progress: { value: null as any },
  progressCalls: 0,
  rankingCalls: 0,
  statusCalls: 0,
  trigger: { value: (async (_p?: string, _c?: string): Promise<any> => ({ success: true, message: '' })) },
}));

vi.mock('../../../services/rankingApi', () => ({
  getSyncProgress: async () => {
    api.progressCalls += 1;
    return api.progress.value;
  },
  getRanking: async () => {
    api.rankingCalls += 1;
    return { books: [], total: 0 };
  },
  getSyncStatus: async () => {
    api.statusCalls += 1;
    return {
      platform: 'fanqie', isRunning: false, lastSyncAt: null, nextSyncAt: null,
      syncFrequency: '6hours', isAutoSync: true, progress: null, last_sync_error: null,
    };
  },
  triggerSyncNow: (p?: string, c?: string) => api.trigger.value(p, c),
  getSyncConfig: async () => ({ platform: 'fanqie', syncFrequency: '6hours', isAutoSync: true, lastSyncAt: null, nextSyncAt: null }),
  updateSyncConfig: async () => ({ platform: 'fanqie', syncFrequency: '6hours', isAutoSync: true, lastSyncAt: null, nextSyncAt: null }),
  clearRankingCache: async () => {},
}));

import SyncProgressPanel from '../SyncProgressPanel';
import { useRankingStore } from '../../../stores/useRankingStore';
import { createSyncProgressPoller } from '../syncProgressPoller';
import { startRankingSyncWatch } from '../rankingSyncWatch';
import {
  SYNC_STALL_MS,
  formatNextSyncLabel,
  resolveNextSyncAt,
  resolveSyncFrequencyPeriod,
} from '../syncProgressModel';

const runningProgress = (over: Record<string, unknown> = {}) => ({
  isRunning: true,
  total: 74,
  completed: 73,
  success: 73,
  failed: 0,
  skipped: 0,
  current_category: '民国言情',
  phase: 'syncing' as const,
  started_at: new Date(Date.now() - 125000).toISOString(),
  details: [
    { category: '都市高武', status: 'success', count: 30, source: 'playwright' },
    { category: '民国言情', status: 'syncing' },
  ],
  ...over,
});

beforeEach(() => {
  api.progress.value = null;
  api.progressCalls = 0;
  api.rankingCalls = 0;
  api.statusCalls = 0;
  api.trigger.value = async () => ({ success: true, message: '' });
  useRankingStore.setState({
    _hasHydrated: true,
    isSyncRunning: false,
    syncProgress: null,
    syncProgressUpdatedAt: null,
    lastSyncError: null,
    lastError: null,
    selectedPlatform: 'fanqie',
    selectedChannel: 'fanqie-male-read',
  } as any);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('T-239 a) 同步中：进度条 + 已完成 X/Y · NN% + 当前分类 + 已用时间', () => {
  it('渲染进度条与文字，且 0 失败时不写「0 失败」这种噪音', () => {
    render(
      <SyncProgressPanel
        progress={runningProgress() as any}
        isRunning
        lastSyncError={null}
        progressUpdatedAt={Date.now()}
      />,
    );
    expect(screen.getByTestId('sync-progress-bar')).toBeInTheDocument();
    const headline = screen.getByTestId('sync-progress-headline').textContent || '';
    expect(headline).toContain('已完成 73/74');
    expect(headline).toContain('99%');
    expect(screen.getByTestId('sync-progress-category').textContent).toContain('当前分类 民国言情');
    expect(screen.getByTestId('sync-progress-elapsed').textContent).toMatch(/已用 \d+ 分/);
    expect(screen.queryByTestId('sync-progress-failed')).toBeNull();
  });

  it('失败数 >0 才显示红色失败计数', () => {
    render(
      <SyncProgressPanel
        progress={runningProgress({ failed: 3 }) as any}
        isRunning
        lastSyncError={null}
        progressUpdatedAt={Date.now()}
      />,
    );
    expect(screen.getByTestId('sync-progress-failed').textContent).toContain('失败 3');
  });
});

describe('T-239 b) 跑完：完成态短暂停留后淡出', () => {
  it('isRunning=false ⇒ 显示「刚刚同步完成 · 74 个分类」，6 秒后整块消失', async () => {
    vi.useFakeTimers();
    const done = { ...runningProgress(), isRunning: false, phase: 'done', completed: 74, success: 74, current_category: '' };
    render(
      <SyncProgressPanel progress={done as any} isRunning={false} lastSyncError={null} progressUpdatedAt={Date.now()} />,
    );
    const headline = screen.getByTestId('sync-progress-headline').textContent || '';
    expect(headline).toContain('刚刚同步完成');
    expect(headline).toContain('74 个分类');
    expect(screen.getByTestId('sync-progress-bar')).toBeInTheDocument();
    expect(screen.queryByTestId('sync-progress-category')).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6100);
    });
    expect(screen.queryByTestId('sync-progress-panel')).toBeNull();
  });
});

describe('T-239 c) 轮询：2s 一次，isRunning 变 false 后不再增长', () => {
  it('调用次数在结束后停住，onFinished 只收尾一次', async () => {
    vi.useFakeTimers();
    let running = true;
    const fetchProgress = vi.fn(async () => {});
    const onFinished = vi.fn();
    const poller = createSyncProgressPoller({
      fetchProgress,
      isRunning: () => running,
      onFinished,
      intervalMs: 2000,
    });
    poller.start();
    await vi.advanceTimersByTimeAsync(2000);
    await vi.advanceTimersByTimeAsync(2000);
    expect(fetchProgress).toHaveBeenCalledTimes(2);
    expect(poller.isActive()).toBe(true);

    running = false;
    await vi.advanceTimersByTimeAsync(2000);
    expect(fetchProgress).toHaveBeenCalledTimes(3);
    expect(onFinished).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(20000);
    expect(fetchProgress).toHaveBeenCalledTimes(3);
    expect(onFinished).toHaveBeenCalledTimes(1);
    expect(poller.isActive()).toBe(false);
  });

  it('连点/重复 start 不会并行发第二轮请求', async () => {
    vi.useFakeTimers();
    const fetchProgress = vi.fn(async () => {});
    const poller = createSyncProgressPoller({ fetchProgress, isRunning: () => true, intervalMs: 2000 });
    poller.start();
    poller.start();
    await vi.advanceTimersByTimeAsync(2000);
    expect(fetchProgress).toHaveBeenCalledTimes(1);
    poller.stop();
  });
});

describe('T-239 d) 「已有同步任务正在运行」= 正常态，不弹红', () => {
  it('后端回已有任务 ⇒ store 返回 alreadyRunning，界面显示当前进度而不是错误', async () => {
    api.progress.value = runningProgress();
    api.trigger.value = async () => {
      throw new Error('已有同步任务正在运行，请等待完成');
    };

    const result = await useRankingStore.getState().triggerManualSync('fanqie');
    expect(result.alreadyRunning).toBe(true);
    expect(result.message).toBe('已在同步中');
    expect(result.message).not.toContain('失败');
    expect(useRankingStore.getState().lastError).toBeNull();
    expect(useRankingStore.getState().isSyncRunning).toBe(true);

    render(<SyncProgressPanel />);
    expect(screen.getByTestId('sync-progress-bar')).toBeInTheDocument();
    expect(screen.getByTestId('sync-progress-headline').textContent).toContain('已完成 73/74');
    expect(screen.queryByTestId('sync-progress-error')).toBeNull();
    expect(screen.queryByText(/同步失败/)).toBeNull();
  });

  it('后端用 success:false + HTTP 200 回已有任务（拦截器抛错那条路）同样不报错', async () => {
    api.progress.value = runningProgress();
    api.trigger.value = async () => ({ success: false, message: '已有同步任务正在运行，请等待完成' });
    const result = await useRankingStore.getState().triggerManualSync('fanqie');
    expect(result.alreadyRunning).toBe(true);
    expect(result.message).toBe('已在同步中');
  });
});

describe('T-239 e) 真失败才报错，且是中性人话', () => {
  it('last_sync_error 非空 ⇒ 中性错误 + 重试，不回显后端原文', () => {
    render(
      <SyncProgressPanel
        progress={null}
        isRunning={false}
        lastSyncError={'HTTP 500: Internal Server Error at /ranking/sync/now'}
      />,
    );
    const err = screen.getByTestId('sync-progress-error');
    expect(err.textContent).toContain('上次同步没成功');
    expect(err.textContent).not.toContain('500');
    expect(err.textContent).not.toContain('/ranking');
    expect(screen.getAllByText(/重\s*试/).length).toBeGreaterThan(0);
  });

  it('store 触发真失败时给中性文案，不把异常原文塞进 message', async () => {
    api.trigger.value = async () => {
      throw new Error('HTTP 500 端口拒绝连接');
    };
    const result = await useRankingStore.getState().triggerManualSync('fanqie');
    expect(result.success).toBe(false);
    expect(result.alreadyRunning).toBeUndefined();
    expect(result.message).not.toContain('500');
    expect(useRankingStore.getState().isSyncRunning).toBe(false);
  });
});

describe('T-239 f) 跑完自动刷新榜单与 sync-status', () => {
  it('isRunning 由 true→false 时重新拉榜单', async () => {
    vi.useFakeTimers();
    api.progress.value = runningProgress();
    useRankingStore.setState({ isSyncRunning: true, syncProgress: runningProgress(), syncProgressUpdatedAt: Date.now() } as any);
    const rankingBefore = api.rankingCalls;

    const watch = startRankingSyncWatch({ intervalMs: 2000 });
    watch.start();
    await vi.advanceTimersByTimeAsync(2000);
    expect(api.rankingCalls).toBe(rankingBefore);

    api.progress.value = { ...runningProgress(), isRunning: false, phase: 'done', completed: 74, success: 74 };
    await vi.advanceTimersByTimeAsync(2000);
    expect(api.rankingCalls).toBeGreaterThan(rankingBefore);
    expect(api.statusCalls).toBeGreaterThan(0);
    expect(watch.isActive()).toBe(false);
  });
});

describe('T-239 g) 10 分钟没推进 = 疑似中断（不冒充成功）', () => {
  it('进度停住但 isRunning 仍 true ⇒ 「同步似乎中断了（可重试）」', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-10-31T02:00:00'));
    const now = Date.now();
    render(
      <SyncProgressPanel
        progress={runningProgress() as any}
        isRunning
        lastSyncError={null}
        progressUpdatedAt={now - (SYNC_STALL_MS + 60000)}
      />,
    );
    expect(screen.getByTestId('sync-progress-stalled').textContent).toContain('同步似乎中断了');
    expect(screen.queryByTestId('sync-progress-error')).toBeNull();
  });

  it('9 分钟内不动不算中断（别乱下结论）', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-10-31T02:00:00'));
    const now = Date.now();
    render(
      <SyncProgressPanel
        progress={runningProgress() as any}
        isRunning
        lastSyncError={null}
        progressUpdatedAt={now - (SYNC_STALL_MS - 60000)}
      />,
    );
    expect(screen.queryByTestId('sync-progress-stalled')).toBeNull();
  });

  it('进度没推进时 store 不刷新时间戳（中断判定靠它）', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-10-31T01:00:00'));
    api.progress.value = runningProgress();
    await useRankingStore.getState().fetchSyncProgress();
    const first = useRankingStore.getState().syncProgressUpdatedAt;
    expect(first).toBe(Date.parse('2026-10-31T01:00:00'));

    // 30 秒后拿到一模一样的一份进度：时间戳不许动
    vi.setSystemTime(new Date('2026-10-31T01:00:30'));
    await useRankingStore.getState().fetchSyncProgress();
    expect(useRankingStore.getState().syncProgressUpdatedAt).toBe(first);

    // 真推进了（73→74）才刷新时间戳
    vi.setSystemTime(new Date('2026-10-31T01:01:00'));
    api.progress.value = runningProgress({ completed: 74, success: 74 });
    await useRankingStore.getState().fetchSyncProgress();
    expect(useRankingStore.getState().syncProgressUpdatedAt).toBe(Date.parse('2026-10-31T01:01:00'));
  });
});

describe('T-239 h) 频率映射：后端枚举是唯一真源，不认识就显式"未知"', () => {
  // 实测 GET /api/v1/ranking/sync/frequency-options
  const BACKEND_FREQUENCIES = ['realtime', 'hourly', '6hours', 'daily', 'weekly', 'manual'];

  it.each(BACKEND_FREQUENCIES)('后端频率 %s 必须显式映射，不许落进"未知"', (frequency) => {
    expect(resolveSyncFrequencyPeriod(frequency).kind).not.toBe('unknown');
  });

  it('6hours 就是 6 小时（实测 lastSyncAt 01:16 → nextSyncAt 07:16，不是 24 小时后）', () => {
    const last = '2026-10-31T01:16:01';
    const readout = resolveNextSyncAt({
      lastFullSyncAt: last,
      nextSyncAt: '2026-10-31T07:16:01',
      frequency: '6hours',
      now: new Date('2026-10-31T01:18:00').getTime(),
    });
    expect(readout.iso).toBe(new Date(new Date(last).getTime() + 6 * 3600 * 1000).toISOString());
    const formatter = (iso: string) => new Date(iso).toLocaleString('zh-CN', {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    });
    // 界面上那一行必须就是 +6h 那一刻（而不是 +24h 的"明天同一时刻"）
    expect(formatNextSyncLabel(readout)).toBe(formatter(readout.iso as string));
    expect(formatNextSyncLabel(readout)).not.toBe(formatter(new Date(new Date(last).getTime() + 24 * 3600 * 1000).toISOString()));
  });

  it('未知频率不许静默回落成 daily，要显式「未知」并告警', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const period = resolveSyncFrequencyPeriod('12hours');
    expect(period.kind).toBe('unknown');
    expect(formatNextSyncLabel({ iso: null, source: 'none', frequency: period })).toBe('未知');
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it('manual 不显示"下次"', () => {
    const readout = resolveNextSyncAt({ lastFullSyncAt: '2026-10-31T01:16:01', nextSyncAt: null, frequency: 'manual' });
    expect(formatNextSyncLabel(readout)).toBeNull();
  });
});
