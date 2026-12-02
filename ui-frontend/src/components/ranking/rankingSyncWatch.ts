/**
 * T-239：把"同步跑完 ⇒ 刷新榜单 + 刷新 sync-status"焊在一处，两个视图共用。
 * 保持 T-203 的新鲜度三档：fetchSyncStatus 会更新 last_sync_at / last_sync_error，
 * fetchRankingData 会重算 dataAsOf / dataTier。
 */
import { useRankingStore } from '../../stores/useRankingStore';
import { createSyncProgressPoller, type SyncProgressPoller } from './syncProgressPoller';
import type { SyncProgress } from '../../services/rankingApi';

export interface StartRankingSyncWatchOptions {
  intervalMs?: number;
  maxFails?: number;
  onFinished?: (progress: SyncProgress | null) => void;
  onError?: (error: unknown, failCount: number) => void;
}

export function startRankingSyncWatch(options: StartRankingSyncWatchOptions = {}): SyncProgressPoller {
  return createSyncProgressPoller({
    intervalMs: options.intervalMs,
    maxFails: options.maxFails,
    fetchProgress: () => useRankingStore.getState().fetchSyncProgress(),
    isRunning: () => useRankingStore.getState().isSyncRunning,
    onFinished: async () => {
      const store = useRankingStore.getState();
      // 同步真落地了才清缓存再取数，否则会拿到空榜
      store.clearCache();
      await store.fetchRankingData(store.selectedPlatform, store.selectedChannel);
      await store.fetchSyncStatus(store.selectedPlatform);
      options.onFinished?.(useRankingStore.getState().syncProgress ?? null);
    },
    onError: options.onError,
  });
}
