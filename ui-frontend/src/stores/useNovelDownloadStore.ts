/**
 * 下载管理器全局 Store
 * 管理所有下载任务的状态、进度轮询，供顶部栏 DownloadManagerHeader 消费。
 */

import { create } from 'zustand';
import {
  startDownload, getDownloadProgress, cancelDownload, retryMissingChaptersApi,
  listDownloadTasks, recordDownloadTask, deleteDownloadTaskRecord,
} from '@/api/downloader';
import {
  parseBookId, normalizePlatform, reconcileNovelTasks, keepActiveOnly,
  type BackendTaskRow,
} from './downloadCenter';

export interface DownloadTask {
  bookId: string;
  bookName: string;
  status: 'pending' | 'downloading' | 'completed' | 'completed_with_errors' | 'failed' | 'cancelled' | 'partial' | 'analyzing' | 'interrupted';
  /** 来源平台 fanqie/qidian/jjwxc/qimao/faloo/yanyan；''=未知（存量裸 id 不猜番茄） */
  platform?: string;
  /** 落点（书目录），后端任务表登记，供打开文件夹 */
  destPath?: string;
  percent: number;
  currentChapter: number;
  totalChapters: number;
  maxChapters?: number;
  message: string;
  startedAt: number;
  elapsedSeconds: number;  // V10.2: 已用时间（秒）
  /** 本次任务是否走过 AI 拆解阶段：完成态文案要区分「共 N 章」与「共 N 段」 */
  sawAnalyzing?: boolean;
  /** 是否已见过后端的非终态：用于首帧保护（见 pollProgress） */
  sawLive?: boolean;
}

interface DownloadState {
  tasks: DownloadTask[];
  /** V26.8: 请求打开下载管理面板（Header 监听自动展开） */
  managerOpenRequest: number;
  requestManagerOpen: () => void;
  /** V26.8: 清理后端重启导致的孤儿失败任务 */
  cleanupOrphanFailed: () => Promise<void>;
  /** 添加并启动一个下载任务 */
  addTask: (bookId: string, bookName: string, author?: string, description?: string, maxChapters?: number, platform?: string) => Promise<void>;
  /** 注册一个外部启动的下载任务（如拆书解构），仅跟踪进度不触发下载 */
  registerTask: (bookId: string, bookName: string, maxChapters?: number, platform?: string) => void;
  /** 历史对账：以后端任务表为准合并（跨客户端同历史、遗留进行中标已中断） */
  reconcileFromBackend: () => Promise<BackendTaskRow[] | null>;
  /** 取消指定任务 */
  cancelTask: (bookId: string) => Promise<void>;
  /** V11.2: 精准补全缺失/残缺章节（不重复下载已有章节） */
  retryMissing: (bookId: string) => Promise<void>;
  /** 移除已完成/失败的任务 */
  removeTask: (bookId: string) => void;
  /** 由外部管线（如拆书）把真实失败原因写进任务行，
   *  避免只剩「下载任务丢失（服务器重启）」这种误导性文案 */
  markFailed: (bookId: string, message: string) => void;
  /** 清除历史：只清已结束（完成/失败/取消/中断），进行中保留且不停轮询 */
  clearFinished: () => void;
  /** @deprecated 旧「清除全部」会清掉活跃任务却不取消后端（孤儿）；现等同 clearFinished */
  clearAll: () => void;
  /** 轮询所有活跃任务进度 */
  pollProgress: () => Promise<void>;
  /** 是否有活跃下载 */
  hasActiveDownloads: () => boolean;
}

// 轮询定时器
let pollTimer: ReturnType<typeof setInterval> | null = null;

// 后端进度键口径：只剥 fanqie_（拆书管线 raw_book_id 同口径）；
// 起点/晋江/七猫等外部平台保留前缀——旧实现把 qidian_/jjwxc_ 一并剥掉，
// 平台信息丢失、进度查不到、详情还串台成番茄。平台单独存 task.platform。
function normalizeBookKey(bookId: string): string {
  return parseBookId(bookId).progressKey;
}

// 任务刚提交到后端写入进度之间存在空窗（拆书排队 / 请求在途），
// 空窗内查到 idle 属正常，不能判成「任务丢失」
const IDLE_GRACE_MS = 25000;

/** 进行中状态：这三态持续轮询（拆书 AI 分析阶段后端报 analyzing） */
const ACTIVE_STATUSES: ReadonlySet<DownloadTask['status']> = new Set([
  'pending',
  'downloading',
  'analyzing',
]);

/**
 * 后端进度状态 → 前端任务状态。后端另有 starting/cancelling 中间态，
 * 不在前端枚举内；原样写入会让任务脱离轮询白名单，表现为面板卡死不再更新。
 */
function mapBackendStatus(raw: string): DownloadTask['status'] {
  if (raw === 'starting' || raw === 'cancelling') return 'downloading';
  return raw as DownloadTask['status'];
}

// 正在添加中的 bookId 集合（同步守卫，防止双击竞态导致重复任务）
const addingBookIds = new Set<string>();

// V26.5: 下载记录持久化——刷新/重启后仍保留历史（最多 40 条）
const TASKS_LS_KEY = 'download_tasks_v1';
function loadPersistedTasks(): DownloadTask[] {
  try {
    const raw = localStorage.getItem(TASKS_LS_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(arr)) return [];
    // 历史数据可能带平台前缀（旧版本注册）：归一后按书去重，保留先出现（最新）的一条
    const seen = new Set<string>();
    const out: DownloadTask[] = [];
    for (const t of arr as DownloadTask[]) {
      const key = normalizeBookKey(t?.bookId);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({
        ...t,
        bookId: key,
        platform: normalizePlatform(t?.platform) || parseBookId(t?.bookId).platform || '',
      });
    }
    return out.slice(0, 40);
  } catch {
    return [];
  }
}
function persistTasks(tasks: DownloadTask[]) {
  try {
    localStorage.setItem(TASKS_LS_KEY, JSON.stringify(tasks.slice(0, 40)));
  } catch { /* 存储满时静默跳过 */ }
}

function ensurePolling(get: () => DownloadState) {
  if (pollTimer) return;
  pollTimer = setInterval(() => {
    get().pollProgress();
  }, 2000);
}

function stopPollingIfIdle(get: () => DownloadState) {
  const hasActive = get().tasks.some(t => ACTIVE_STATUSES.has(t.status));
  if (!hasActive && pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

export const useNovelDownloadStore = create<DownloadState>()((set, get) => ({
  // V26.5: 从 localStorage 恢复下载记录（跨刷新保留历史）
  tasks: loadPersistedTasks(),

  managerOpenRequest: 0,

  // V26.8: 清理「后端重启导致的孤儿失败任务」（后端已无此任务 → 记录无效）
  cleanupOrphanFailed: async () => {
    // 先与后端任务表对账（历史真源），再做旧的孤儿失败清理
    await get().reconcileFromBackend();
    const failed = get().tasks.filter((t) => t.status === "failed");
    if (!failed.length) return;
    const orphanIds: string[] = [];
    let revived = 0;
    await Promise.all(
      failed.map(async (t) => {
        try {
          const res: any = await getDownloadProgress(t.bookId);
          const p = res?.data ?? res;
          // V26.8.3 对账：后端任务实际在跑（analyzing/downloading）→ 复活跟踪
          // （拆书跨后端重启/页面刷新时，旧 failed 记录需恢复为真实进度）
          if (p && ["analyzing", "downloading", "running"].includes(p.status)) {
            revived += 1;
            set((s) => ({
              tasks: s.tasks.map((x) =>
                x.bookId === t.bookId
                  ? {
                      ...x,
                      status: (p.status === "analyzing" ? "analyzing" : "downloading") as DownloadTask["status"],
                      percent: p.percent ?? x.percent,
                      currentChapter: p.current_chapter ?? x.currentChapter,
                      totalChapters: p.total_chapters ?? x.totalChapters,
                      elapsedSeconds: p.elapsed_seconds ?? x.elapsedSeconds,
                      message: p.message ?? "任务进行中（对账恢复）",
                    }
                  : x
              ),
            }));
            persistTasks(get().tasks);
          }
          // 后端确认存在且处于终态（completed / partial / completed_with_errors）
          else if (p && ["completed", "completed_with_errors", "partial"].includes(p.status)) {
            let nextCurrent = p.current_chapter ?? t.currentChapter;
            let nextTotal = p.total_chapters ?? t.totalChapters;
            if (t.maxChapters && t.maxChapters > 0) {
              nextTotal = t.maxChapters;
              nextCurrent = Math.min(nextCurrent, nextTotal);
            } else if (nextCurrent > nextTotal && nextTotal > 0) {
              nextTotal = nextCurrent;
            }
            const isFullyCompleted = p.status === "completed" && (!nextTotal || nextCurrent >= nextTotal);
            const targetStatus: DownloadTask["status"] = isFullyCompleted
              ? "completed"
              : (p.status === "completed" ? "partial" : (p.status as DownloadTask["status"]));
            set((s) => ({
              tasks: s.tasks.map((x) =>
                x.bookId === t.bookId
                  ? {
                      ...x,
                      status: targetStatus,
                      percent: isFullyCompleted ? 100 : (p.percent ?? (nextTotal ? Math.min(100, Math.round((nextCurrent / nextTotal) * 100)) : x.percent)),
                      currentChapter: nextCurrent,
                      totalChapters: nextTotal,
                      elapsedSeconds: p.elapsed_seconds ?? x.elapsedSeconds,
                      message: p.message ?? (isFullyCompleted ? "下载完成（对账恢复）" : "部分完成（对账恢复，有缺失章节）"),
                    }
                  : x
              ),
            }));
            persistTasks(get().tasks);
          }
          // 其他情况（idle 等）不清理
        } catch (e: any) {
          if (e?.response?.status === 404) orphanIds.push(t.bookId);
          // 网络错误等不清理（后端可能只是瞬时不可达）
        }
      })
    );
    // 复活出来的进行中任务必须重新挂上轮询定时器，
    // 否则它只是一行状态正确但永不更新的僵尸记录
    if (revived) ensurePolling(get);
    if (orphanIds.length) {
      set((s) => ({
        tasks: s.tasks.filter((t) => !orphanIds.includes(t.bookId)),
      }));
      persistTasks(get().tasks);
    }
  },
  requestManagerOpen: () => set({ managerOpenRequest: Date.now() }),

  addTask: async (rawBookId: string, bookName: string, author?: string, description?: string, maxChapters?: number, platform?: string) => {
    const parsed = parseBookId(rawBookId);
    const bookId = parsed.progressKey;
    const taskPlatform = normalizePlatform(platform) || parsed.platform;
    get().requestManagerOpen(); // V26.8: 触发下载 → 自动打开下载管理
    // 同步守卫：同一 bookId 正在添加时直接返回，杜绝双击竞态重复建任务
    if (addingBookIds.has(bookId)) return;
    addingBookIds.add(bookId);
    try {
      // 检查是否已有同 bookId 的活跃任务
      const existing = get().tasks.find(t => t.bookId === bookId && ACTIVE_STATUSES.has(t.status));
      if (existing) {
        // 向后端确认真的还在下载中
        try {
          const res = await getDownloadProgress(bookId);
          const p = (res as any)?.data ?? res;
          const backendStatus = p?.status ?? 'idle';
          if (['downloading', 'starting', 'analyzing', 'running'].includes(backendStatus)) {
            // 确实在下载/拆解中，不重复添加
            return;
          }
        } catch { /* 查询失败则允许重新下载 */ }
      }

      // 清理同 bookId 的任何残留记录（无论状态），保证每本书只有一条任务
      set({ tasks: get().tasks.filter(t => t.bookId !== bookId) });

      const task: DownloadTask = {
        bookId,
        bookName,
        platform: taskPlatform,
        status: 'pending',
        percent: 0,
        currentChapter: 0,
        totalChapters: (maxChapters && maxChapters > 0) ? maxChapters : 0,
        maxChapters: (maxChapters && maxChapters > 0) ? maxChapters : undefined,
        message: (maxChapters && maxChapters > 0) ? `正在启动下载（前 ${maxChapters} 章）...` : '正在启动下载...',
        startedAt: Date.now(),
        elapsedSeconds: 0,
      };

      set({ tasks: [task, ...get().tasks] });

      try {
        // 外部平台带前缀启动，后端据此走多平台管线；番茄/未知用裸 id
        const startId = taskPlatform && taskPlatform !== 'fanqie' && !bookId.startsWith(`${taskPlatform}_`)
          ? `${taskPlatform}_${parsed.rawId}`
          : bookId;
        await startDownload(startId, maxChapters, bookName, author, description, taskPlatform || undefined);
        set({
          tasks: get().tasks.map(t =>
            t.bookId === bookId ? { ...t, status: 'downloading', message: '下载中...' } : t
          ),
        });
        ensurePolling(get);
        // 立即执行一次轮询，快速捕获启动即失败的任务（如无效 book_id）
        setTimeout(() => get().pollProgress(), 800);
      } catch (err: any) {
        // 提取后端错误信息（如"需要先配置书源"等 400 错误）
        const detail = err?.response?.data?.detail || err?.message || '';
        const failMsg = detail || '启动失败，请检查书源配置';
        set({
          tasks: get().tasks.map(t =>
            t.bookId === bookId ? { ...t, status: 'failed', message: failMsg } : t
          ),
        });
      }
    } finally {
      addingBookIds.delete(bookId);
    }
  },

  registerTask: (rawBookId: string, bookName: string, maxChapters?: number, platform?: string) => {
    const parsed = parseBookId(rawBookId);
    const bookId = parsed.progressKey;
    const taskPlatform = normalizePlatform(platform) || parsed.platform;
    get().requestManagerOpen();
    // V26.8.3 → V26.9 扩展：registerTask 表示「新一轮管线开跑」，旧行一律替换。
    // 原先只清 failed/cancelled，保留 completed → 实测后果：同一本书第二次点
    // 「重新拆书」时新任务被 return 掉，面板整轮都显示上一本的「下载完成」，
    // 本次运行完全隐身（重新拆书 = 显式重来，completed 同样属于历史）。
    if (get().tasks.some(t => t.bookId === bookId)) {
      set((s) => ({ tasks: s.tasks.filter(t => t.bookId !== bookId) }));
      persistTasks(get().tasks);
    }

    const task: DownloadTask = {
      bookId,
      bookName,
      platform: taskPlatform,
      status: 'pending',
      percent: 0,
      currentChapter: 0,
      totalChapters: (maxChapters && maxChapters > 0) ? maxChapters : 0,
      maxChapters: (maxChapters && maxChapters > 0) ? maxChapters : undefined,
      message: (maxChapters && maxChapters > 0) ? `等待下载开始（前 ${maxChapters} 章）...` : '等待下载开始...',
      startedAt: Date.now(),
      elapsedSeconds: 0,
    };

    set({ tasks: [task, ...get().tasks] });
    // 登记后端任务表（标题/平台），另一客户端打开下载中心能看到同一条
    void recordDownloadTask({
      kind: 'novel', ref_id: bookId, title: bookName,
      platform: taskPlatform, status: 'downloading',
      message: task.message,
    }).catch(() => {});
    ensurePolling(get);
    // 立即执行一次轮询，快速获取后端进度
    setTimeout(() => get().pollProgress(), 500);
  },

  reconcileFromBackend: async () => {
    try {
      const { tasks: rows } = await listDownloadTasks(100);
      const merged = reconcileNovelTasks(get().tasks, rows, Date.now());
      set({ tasks: merged as DownloadTask[] });
      persistTasks(get().tasks);
      if (merged.some((t) => ACTIVE_STATUSES.has(t.status as DownloadTask['status']))) {
        ensurePolling(get);
      } else {
        stopPollingIfIdle(get);
      }
      return rows;
    } catch {
      // 后端不可达时保留本地缓存，不把历史清掉
      return null;
    }
  },

  cancelTask: async (rawBookId: string) => {
    const bookId = normalizeBookKey(rawBookId);
    try {
      await cancelDownload(bookId);
    } catch { /* ignore */ }
    set({
      tasks: get().tasks.map(t =>
        t.bookId === bookId ? { ...t, status: 'cancelled', message: '已取消' } : t
      ),
    });
    stopPollingIfIdle(get);
  },

  retryMissing: async (rawBookId: string) => {
    const bookId = normalizeBookKey(rawBookId);
    get().requestManagerOpen();
    const task = get().tasks.find(t => t.bookId === bookId);
    if (!task) return;

    // 立即在前端更新任务状态为 downloading
    set({
      tasks: get().tasks.map(t =>
        t.bookId === bookId
          ? { ...t, status: 'downloading', message: '正在对账并拉取缺失章节...' }
          : t
      ),
    });

    try {
      const resp = await retryMissingChaptersApi(bookId);
      if (resp.success) {
        // 启动轮询跟踪补齐进度
        ensurePolling(get);
        setTimeout(() => get().pollProgress(), 500);
      } else {
        set({
          tasks: get().tasks.map(t =>
            t.bookId === bookId
              ? { ...t, status: 'failed', message: resp.message || '补全失败' }
              : t
          ),
        });
      }
    } catch (err: any) {
      const detail = err?.response?.data?.detail || err?.message || '';
      set({
        tasks: get().tasks.map(t =>
          t.bookId === bookId
            ? { ...t, status: 'failed', message: detail || '补全请求失败' }
            : t
        ),
      });
    }
  },

  removeTask: (rawBookId: string) => {
    const bookId = normalizeBookKey(rawBookId);
    const task = get().tasks.find(t => t.bookId === bookId);
    // 进行中不移除（先取消），杜绝前端清掉、后端还在跑的孤儿
    if (task && ACTIVE_STATUSES.has(task.status)) return;
    set({ tasks: get().tasks.filter(t => t.bookId !== bookId) });
    void deleteDownloadTaskRecord('novel', bookId).catch(() => {});
  },

  markFailed: (rawBookId: string, message: string) => {
    const bookId = normalizeBookKey(rawBookId);
    set({
      tasks: get().tasks.map(t =>
        t.bookId === bookId ? { ...t, status: 'failed' as const, message } : t
      ),
    });
    stopPollingIfIdle(get);
  },

  clearFinished: () => {
    // 只清已结束；进行中保留、轮询不停（旧 clearAll 清活跃+停轮询是孤儿根源）
    set({ tasks: keepActiveOnly(get().tasks) });
    persistTasks(get().tasks);
  },

  clearAll: () => {
    get().clearFinished();
  },

  pollProgress: async () => {
    const activeTasks = get().tasks.filter(t => ACTIVE_STATUSES.has(t.status));
    if (activeTasks.length === 0) {
      stopPollingIfIdle(get);
      return;
    }

    for (const task of activeTasks) {
      try {
        const res = await getDownloadProgress(task.bookId);
        const p = (res as any)?.data ?? res;
        if (!p) continue;

        const rawStatus = String(p.status ?? task.status);
        let status = mapBackendStatus(rawStatus);

        // 后端重启后进度丢失（返回 idle），标记为失败避免永远卡在 0/0。
        // 但刚注册的任务存在空窗（拆书排队 / 请求在途），
        // 空窗内查到 idle 属正常，不能判成「任务丢失」
        if (rawStatus === 'idle' && ACTIVE_STATUSES.has(task.status)) {
          if (Date.now() - task.startedAt > IDLE_GRACE_MS) {
            status = 'interrupted';
            p.message = '任务已中断（后端已无此任务，可能已重启），可重试';
          } else {
            // 保持原进行中状态继续轮询（idle 不在前端状态枚举里，写入会让任务脱轮）
            status = task.status;
            p.message = '已提交，等待后端开始…';
          }
        }

        const isTerminal = ['completed', 'completed_with_errors', 'failed', 'cancelled', 'partial', 'interrupted'].includes(status);
        // 首帧保护：刚注册、且从未见过后端非终态的任务，宽限期内不采信终态——
        // 那一帧读到的极可能是上一条操作（补缺章/上一轮拆书）遗留在同一进度键上的
        // 残留状态，一旦接受就永久停止轮询（实测：拆书正常在跑，面板冻在「下载完成 · 共 100 章」）
        if (isTerminal && !task.sawLive && Date.now() - task.startedAt < IDLE_GRACE_MS) {
          continue;
        }

        const isFinished = isTerminal;

        let nextCurrent = p.current_chapter ?? task.currentChapter;
        let nextTotal = p.total_chapters ?? task.totalChapters;
        if (task.maxChapters && task.maxChapters > 0) {
          nextTotal = task.maxChapters;
          nextCurrent = Math.min(nextCurrent, nextTotal);
        } else if (nextCurrent > nextTotal && nextTotal > 0) {
          nextTotal = nextCurrent;
        }
        let nextPercent = p.percent ?? task.percent;
        if (nextTotal > 0) {
          nextPercent = Math.min(100, Math.max(0, Math.round((nextCurrent / nextTotal) * 100)));
        }
        if (task.maxChapters && task.maxChapters > 0 && nextCurrent >= task.maxChapters && (status === 'downloading' || status === 'completed')) {
          nextPercent = 100;
        }
        const liveElapsed = p.elapsed_seconds
          ? p.elapsed_seconds
          : (task.startedAt ? Math.max(task.elapsedSeconds, Math.floor((Date.now() - task.startedAt) / 1000)) : task.elapsedSeconds);

        set({
          tasks: get().tasks.map(t =>
            t.bookId === task.bookId
              ? {
                  ...t,
                  status,
                  percent: nextPercent,
                  currentChapter: nextCurrent,
                  totalChapters: nextTotal,
                  message: p.message ?? t.message,
                  elapsedSeconds: liveElapsed,
                  sawAnalyzing: t.sawAnalyzing || status === 'analyzing',
                  sawLive: t.sawLive || !isTerminal,
                  platform: normalizePlatform(p.platform) || t.platform || '',
                  destPath: p.dest_path || t.destPath,
                  bookName: p.book_name || t.bookName,
                }
              : t
          ),
        });

        if (isFinished) {
          stopPollingIfIdle(get);
        }
      } catch {
        // 网络抖动不中断轮询
      }
    }
  },

  hasActiveDownloads: () => {
    return get().tasks.some(t => ACTIVE_STATUSES.has(t.status));
  },
}));

/** 兼容旧命名别名（与模型下载 useModelDownloadStore 严格区分） */
export const useDownloadStore = useNovelDownloadStore;

// V26.5: 每次任务集合变化自动持久化（下载记录跨刷新保留）
useNovelDownloadStore.subscribe((state) => {
  persistTasks(state.tasks);
});

// V26.8.4: 刷新页面后，从 localStorage 恢复的进行中任务必须重新挂上轮询——
// 原先只有 addTask/registerTask/retryMissing 会启动定时器，
// 刷新后面板留着一行「下载中」却永远不再刷新（僵尸行）
if (useNovelDownloadStore.getState().tasks.some(t => ACTIVE_STATUSES.has(t.status))) {
  ensurePolling(() => useNovelDownloadStore.getState());
  void useNovelDownloadStore.getState().pollProgress();
}
// 刷新/重启恢复：与后端任务表对账（另一客户端的历史、遗留进行中标已中断）
void useNovelDownloadStore.getState().reconcileFromBackend();
