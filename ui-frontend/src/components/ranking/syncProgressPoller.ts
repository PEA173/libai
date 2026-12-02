/**
 * T-239：同步进度轮询。2 秒一次，isRunning 变 false 立刻停（只停一次，只收尾一次）。
 * 抽成纯工厂是为了能用假时钟断言"调用次数不再增长"，而不是靠肉眼看界面。
 */
export interface SyncProgressPollerOptions {
  fetchProgress: () => Promise<void>;
  isRunning: () => boolean;
  /** isRunning 由 true→false 时调用一次（刷新榜单 + sync-status） */
  onFinished?: () => void | Promise<void>;
  onError?: (error: unknown, failCount: number) => void;
  intervalMs?: number;
  /** 连续失败这么多次就停（后端挂了不无限轮询） */
  maxFails?: number;
}

export interface SyncProgressPoller {
  start: () => void;
  stop: () => void;
  tick: () => Promise<void>;
  isActive: () => boolean;
}

export function createSyncProgressPoller(options: SyncProgressPollerOptions): SyncProgressPoller {
  const intervalMs = options.intervalMs ?? 2000;
  const maxFails = options.maxFails ?? 5;
  let timer: ReturnType<typeof setInterval> | null = null;
  let fails = 0;
  let active = false;

  const stop = () => {
    active = false;
    if (timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };

  const tick = async (): Promise<void> => {
    if (!active) return;
    try {
      await options.fetchProgress();
      fails = 0;
      if (!options.isRunning()) {
        stop();
        await options.onFinished?.();
      }
    } catch (error) {
      fails += 1;
      options.onError?.(error, fails);
      if (fails >= maxFails) stop();
    }
  };

  const start = () => {
    if (active) return; // 连点/多视图同时挂载：复用同一个轮询，不重复发请求
    active = true;
    fails = 0;
    timer = setInterval(() => {
      void tick();
    }, intervalMs);
  };

  return { start, stop, tick, isActive: () => active };
}
