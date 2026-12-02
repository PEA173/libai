import { useEffect, useState } from 'react';
import { getSyncStatus } from '../../services/rankingApi';
import type { SyncStatusResponse } from '../../services/rankingApi';
import { useRankingStore } from '../../stores/useRankingStore';

/**
 * T-242：同步状态（上次同步 / 连续失败 / 最后错误）必须**进页面就拉一次**。
 *
 * 真因（T-241 真跑发现）：MarketRadar 只挂了 30 秒的 setInterval，没有首屏立即拉取，
 * 进页面后 30 秒内 RankingSyncStamp 读到的是 store 初始值（null / 0），
 * 于是把「还没拉到」显示成「暂无记录」——拿不确定冒充结论。
 *
 * 这里把「拉同步状态」收成唯一入口（页面与状态条共用同一个轮询器，按订阅数去重）：
 *  - 第一个订阅者挂上 ⇒ 立刻拉一次（0 秒内就有请求，不等定时器）；
 *  - 之后每 30 秒一轮（周期不变）；
 *  - 标签页切回来 ⇒ 补拉一次（后台标签页的定时器会被浏览器节流）；
 *  - 拉失败 ⇒ phase='error'，界面给中性提示，定时器继续重试，不静默当「没有记录」。
 */

export type SyncStatusPhase =
  /** 首屏请求还没回来（或刚订阅上）：状态未知，界面只许用不确定态 */
  | 'pending'
  /** 真的拉到了（哪怕后端说"没同步过"，那也是"读到了没记录"） */
  | 'ready'
  /** 这次没拉到：不是"没有记录"，是"读不到" */
  | 'error';

/** 与 T-242 之前完全相同的轮询周期 */
export const SYNC_STATUS_POLL_MS = 30000;

let phase: SyncStatusPhase = 'pending';
let platform = 'fanqie';
let subscribers = 0;
let timer: ReturnType<typeof setInterval> | null = null;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((notify) => notify());
}

function setPhase(next: SyncStatusPhase) {
  if (phase === next) return;
  phase = next;
  emit();
}

/** 当前相位（组件与测试共用；没有订阅者时已经复位成 pending） */
export function getSyncStatusPhase(): SyncStatusPhase {
  return phase;
}

/**
 * 把后端同步状态写进 store。
 * 字段映射必须与 `useRankingStore.fetchSyncStatus` 逐项一致——两边不一致就是
 * 「上次同步 / 连续失败 / 最后错误」在不同入口显示不同值的来源，
 * 由 t242 的漂移守卫用例钉住。
 */
export function applySyncStatus(status: SyncStatusResponse | null | undefined) {
  if (!status) return;
  useRankingStore.setState({
    isSyncRunning: status.isRunning,
    lastFullSyncAt: status.last_sync_at ?? status.lastSyncAt ?? null,
    nextSyncAt: status.nextSyncAt,
    lastSyncDurationSeconds: (status as { lastSyncDurationSeconds?: number | null }).lastSyncDurationSeconds ?? null,
    syncFrequency: status.syncFrequency,
    isAutoSync: status.isAutoSync,
    syncProgress: status.progress || null,
    lastSyncError: status.last_sync_error ?? null,
    lastSyncAttemptAt: status.last_sync_attempt_at ?? null,
    consecutiveSyncFailures: status.consecutive_failures ?? 0,
  });
}

/** 拉一次（同一时刻只允许一个在飞，避免切页/双订阅打出两条并行请求） */
async function pull(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      applySyncStatus(await getSyncStatus(platform));
      setPhase('ready');
    } catch (error) {
      console.error('[同步状态] 首屏/定时拉取失败，稍后自动重试:', error);
      setPhase('error');
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

function onVisibilityChange() {
  if (typeof document === 'undefined') return;
  if (document.visibilityState !== 'visible') return;
  void pull();
}

function startPolling() {
  if (timer === null) {
    timer = setInterval(() => { void pull(); }, SYNC_STATUS_POLL_MS);
  }
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibilityChange);
  }
}

function stopPolling() {
  if (timer !== null) {
    clearInterval(timer);
    timer = null;
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', onVisibilityChange);
  }
  // 没人看了 ⇒ 下次挂载必须重新问一次，不许沿用上一轮的结论
  phase = 'pending';
}

/**
 * 订阅共享轮询器：第一个订阅者负责「立刻拉一次 + 起 30 秒轮询」，
 * 后续订阅者只收结果（不会多出一条轮询）。
 */
export function subscribeSyncStatus(nextPlatform: string, listener: () => void): () => void {
  platform = nextPlatform || platform;
  listeners.add(listener);
  subscribers += 1;
  if (subscribers === 1) {
    startPolling();
    void pull();
  }
  return () => {
    listeners.delete(listener);
    subscribers = Math.max(subscribers - 1, 0);
    if (subscribers === 0) stopPolling();
  };
}

export function useRankingSyncStatus(): { phase: SyncStatusPhase; retry: () => void } {
  const selectedPlatform = useRankingStore((s) => s.selectedPlatform);
  const [current, setCurrent] = useState<SyncStatusPhase>(getSyncStatusPhase);

  useEffect(
    () => subscribeSyncStatus(selectedPlatform, () => setCurrent(getSyncStatusPhase())),
    [selectedPlatform],
  );

  return { phase: current, retry: () => { void pull(); } };
}
