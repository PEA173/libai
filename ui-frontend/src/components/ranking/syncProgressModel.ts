/**
 * T-239：同步进度与"下次同步"的唯一换算口径（纯函数，不碰 React、不发请求）。
 *
 * 用户口径：
 *  1) 同步中要看得见进度（已完成 X/Y · NN% · 当前分类 · 已用时间），失败数 >0 才说；
 *  2) "下次同步"必须真按频率算 —— 后端枚举是唯一真源，未知键显式暴露，
 *     不许再用 `?? FREQ_MS.daily` 静默回落成 24 小时（那正是界面显示成"明天同一时刻"的元凶）；
 *  3) 卡住超过 10 分钟只说"似乎中断了（可重试）"，不冒充成功。
 */
import type { SyncProgress, SyncProgressDetail } from '../../services/rankingApi';
import {
  SYNC_LAST_FAILED,
  SYNC_MAYBE_UNFINISHED,
  SYNC_NEXT_PENDING,
  SYNC_NEXT_UNKNOWN,
  SYNC_NOT_ADVANCED,
  SYNC_PROGRESS_STALLED,
} from '../../design-system/copy/plainCopy';

/** 进度超过这么久没推进 ⇒ 视为疑似中断（中性文案，不冒充成功） */
export const SYNC_STALL_MS = 10 * 60 * 1000;
/** 同步完成后进度条再留多久，让用户看见最后那组成败数字 */
export const SYNC_DONE_LINGER_MS = 6000;

/**
 * 后端频率枚举唯一真源：GET /api/v1/ranking/sync/frequency-options
 * 实测：realtime(15) | hourly(60) | 6hours(360) | daily(1440) | weekly(10080) | manual(0)
 * manual ⇒ null：手动同步，界面不显示"下次"。
 */
export const SYNC_FREQUENCY_PERIOD_MS: Readonly<Record<string, number | null>> = {
  realtime: 15 * 60 * 1000,
  hourly: 60 * 60 * 1000,
  '6hours': 6 * 60 * 60 * 1000,
  daily: 24 * 60 * 60 * 1000,
  weekly: 7 * 24 * 60 * 60 * 1000,
  manual: null,
};

export type SyncFrequencyPeriod =
  | { kind: 'period'; frequency: string; ms: number }
  | { kind: 'manual'; frequency: string }
  | { kind: 'unknown'; frequency: string };

export function resolveSyncFrequencyPeriod(frequency: string | null | undefined): SyncFrequencyPeriod {
  const key = (frequency ?? '').trim();
  if (!key) return { kind: 'unknown', frequency: key };
  if (!Object.prototype.hasOwnProperty.call(SYNC_FREQUENCY_PERIOD_MS, key)) {
    // 后端加枚举而前端没跟：显式报出来，界面写"未知"，绝不假装 daily
    console.warn('[syncProgress] 未识别的同步频率（不按 24 小时猜）:', key);
    return { kind: 'unknown', frequency: key };
  }
  const ms = SYNC_FREQUENCY_PERIOD_MS[key];
  return ms === null ? { kind: 'manual', frequency: key } : { kind: 'period', frequency: key, ms };
}

export interface NextSyncReadout {
  iso: string | null;
  source: 'computed' | 'backend' | 'none';
  frequency: SyncFrequencyPeriod;
}

/**
 * 下次同步时刻 = 上次全量同步 + 频率周期（确定性换算），算不出来才退回后端字段。
 * 后端 next_sync_at 历史上曾冻结在过去（T-205），所以不无条件采信它。
 */
export function resolveNextSyncAt(input: {
  lastFullSyncAt: string | null | undefined;
  nextSyncAt: string | null | undefined;
  frequency: string | null | undefined;
  now?: number;
}): NextSyncReadout {
  const now = input.now ?? Date.now();
  const frequency = resolveSyncFrequencyPeriod(input.frequency);
  if (frequency.kind !== 'period') return { iso: null, source: 'none', frequency };

  const asFuture = (iso?: string | null): string | null => {
    if (!iso) return null;
    const t = new Date(iso).getTime();
    return Number.isFinite(t) && t > now ? iso : null;
  };

  const last = input.lastFullSyncAt ? new Date(input.lastFullSyncAt).getTime() : NaN;
  if (Number.isFinite(last)) {
    const computed = new Date(last + frequency.ms).toISOString();
    if (asFuture(computed)) return { iso: computed, source: 'computed', frequency };
  }
  const backend = asFuture(input.nextSyncAt);
  if (backend) return { iso: backend, source: 'backend', frequency };
  return { iso: null, source: 'none', frequency };
}

/** 已用时间：12 秒 / 2 分 05 秒 / 1 小时 03 分 */
export function formatSyncElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours} 小时 ${String(minutes).padStart(2, '0')} 分`;
  if (minutes > 0) return `${minutes} 分 ${String(seconds).padStart(2, '0')} 秒`;
  return `${seconds} 秒`;
}

export interface SyncProgressView {
  visible: boolean;
  phase: 'idle' | 'syncing' | 'done';
  total: number;
  completed: number;
  percent: number;
  headline: string;
  currentCategory: string | null;
  elapsedText: string | null;
  failedCount: number;
  failedText: string | null;
  stalled: boolean;
  stalledText: string | null;
  detailRows: SyncProgressDetail[];
}

/** 只比较"进度真的变了"，用来判断轮询是否还有推进（卡住判定靠它） */
export function progressAdvanceKey(progress: SyncProgress | null | undefined): string {
  if (!progress) return '';
  return [
    progress.phase,
    progress.total,
    progress.completed,
    progress.success,
    progress.failed,
    progress.skipped,
    progress.current_category,
  ].join('|');
}

export function describeSyncProgress(input: {
  isRunning: boolean;
  progress: SyncProgress | null | undefined;
  now: number;
  lastAdvanceAt?: number | null;
  stallMs?: number;
}): SyncProgressView {
  const { isRunning, progress, now } = input;
  const total = progress?.total ?? 0;
  const completed = progress?.completed ?? 0;
  const failedCount = progress?.failed ?? 0;
  const percent = total > 0 ? Math.max(0, Math.min(100, Math.round((completed / total) * 100))) : 0;

  const phase: SyncProgressView['phase'] = isRunning
    ? 'syncing'
    : progress?.phase === 'done'
      ? 'done'
      : progress?.phase === 'syncing'
        ? 'syncing'
        : 'idle';

  const doneText = total > 0 ? `刚刚同步完成 · ${total} 个分类` : '刚刚同步完成';
  const headline = isRunning
    ? total > 0
      ? `已完成 ${completed}/${total} · ${percent}%`
      : '正在同步…'
    : phase === 'done'
      ? doneText
      : '';

  const startedMs = progress?.started_at ? new Date(progress.started_at).getTime() : NaN;
  const elapsedText = isRunning && Number.isFinite(startedMs)
    ? `已用 ${formatSyncElapsed(now - startedMs)}`
    : null;

  const stalled = Boolean(
    isRunning
    && input.lastAdvanceAt
    && now - input.lastAdvanceAt > (input.stallMs ?? SYNC_STALL_MS),
  );

  return {
    visible: isRunning || phase === 'done',
    phase,
    total,
    completed,
    percent,
    headline,
    currentCategory: isRunning && progress?.current_category ? progress.current_category : null,
    elapsedText,
    failedCount,
    failedText: failedCount > 0 ? `失败 ${failedCount}` : null,
    stalled,
    stalledText: stalled ? SYNC_PROGRESS_STALLED : null,
    detailRows: Array.isArray(progress?.details) ? progress!.details! : [],
  };
}

/**
 * T-241：同步黄条的**三态**判据（纯函数，界面与测试共用这一个口径）。
 *
 * 后端 `GET /ranking/sync/progress` 在本进程没跑过全量同步时原样返回
 * `{isRunning:false,total:0,completed:0,success:0,failed:0,skipped:0,phase:"idle"}`
 * （2026-10-31 01:2x 实测）。"从来没跑过"不是"跑失败"——旧判据
 * `isSyncRunning === false && phase !== 'done'` 把前者说成了后者。
 *
 * 三态：
 *  1) `isRunning === false`、本轮也没发起同步 ⇒ none：什么都不显示（idle 就是 idle）；
 *  2) 本轮发起过同步、已停下、`completed === 0` ⇒ not-advanced：中性「没有推进（可重试）」；
 *  3) `last_sync_error` 非空 ⇒ failed：真失败，沿用 T-234 的中性人话。
 *
 * 判据只认 `progress.completed`（"是否真的推进"）与 `last_sync_error`；
 * `POST /ranking/sync/now` 里的 totalCategories/successCount/failCount 是后端硬编码 0
 * （同步走 BackgroundTasks，响应必须先返回），拿它做判据永远判不出推进。
 */
export type SyncNoticeKind = 'none' | 'not-advanced' | 'failed';

export interface SyncNotice {
  kind: SyncNoticeKind;
  /** 界面上真正显示的那一句话；kind==='none' 时是 null（不说话） */
  text: string | null;
}

export function judgeSyncNotice(input: {
  isRunning: boolean;
  progress: SyncProgress | null | undefined;
  /** 用户**本轮**点过"同步/刷新"吗（决定我们有没有资格对结果下结论） */
  requestedThisRound: boolean;
  lastSyncError?: string | null;
}): SyncNotice {
  // 正在跑：进度面板自己会说，黄条闭嘴
  if (input.isRunning) return { kind: 'none', text: null };
  // 后端明确报了错：这才是失败，说真实原因（中性人话，不回显异常原文）
  if (String(input.lastSyncError ?? '').trim()) return { kind: 'failed', text: SYNC_LAST_FAILED };
  // 本轮压根没发起同步（含"从没跑过"的 idle）：没有任何结论可说
  if (!input.requestedThisRound) return { kind: 'none', text: null };
  // 发起过、已经停下、却一个分类都没推进 ⇒ 中性提示，不编原因
  if ((input.progress?.completed ?? 0) > 0) return { kind: 'none', text: null };
  // 如果所有分类都是近期已同步（skipped > 0 且 phase === 'done'），属于正常结束，不是未推进
  if ((input.progress?.skipped ?? 0) > 0 && input.progress?.phase === 'done') return { kind: 'none', text: null };
  return { kind: 'not-advanced', text: SYNC_NOT_ADVANCED };
}

/** 「下次同步」这一刻的展示文案（唯一口径：手动不显示、未知就说未知） */
export function formatNextSyncLabel(readout: NextSyncReadout): string | null {
  if (readout.frequency.kind === 'manual') return null;
  if (readout.frequency.kind === 'unknown') return SYNC_NEXT_UNKNOWN;
  if (!readout.iso) return SYNC_NEXT_PENDING;
  const date = new Date(readout.iso);
  if (Number.isNaN(date.getTime())) return SYNC_NEXT_UNKNOWN;
  return date.toLocaleString('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/**
 * T-242：同步收尾那句话（纯函数，唯一口径）。
 *
 * phase 不是 'done' 说明这一轮并没有跑到收尾就又不动了（比如停在 syncing），
 * 此时既不能说「同步结束了（成功 X/Y）」（那是冒充跑完），也不能说成功——
 * 只能说「可能没跑完」，并把已知的计数如实摆出来。
 */
export interface SyncFinishCopy {
  level: 'success' | 'warning';
  text: string;
}

export function describeSyncFinish(input: {
  phase?: string | null;
  isRunning?: boolean;
  success: number;
  total: number;
  failed: number;
  skipped: number;
}): SyncFinishCopy {
  const parts = ['成功 ' + input.success + '/' + input.total];
  if (input.failed > 0) parts.push('失败 ' + input.failed);
  if (input.skipped > 0) parts.push('跳过 ' + input.skipped + '（近期已同步）');
  const detail = parts.join('，');
  // 只有「确实跑到 done 且已经停下」才敢说收尾
  const reachedDone = input.phase === 'done' && input.isRunning !== true;
  if (!reachedDone) {
    return { level: 'warning', text: '同步' + SYNC_MAYBE_UNFINISHED + '（' + detail + '）' };
  }
  if (input.failed === 0 && input.success > 0) {
    return { level: 'success', text: '同步完成：' + detail };
  }
  return { level: 'warning', text: '同步结束了（' + detail + '）' };
}
/**
 * 后端把「已有同步任务正在运行」写成 success:false（HTTP 200），
 * 而 client.ts:163 会把 success:false 直接 reject 成 Error ⇒ 前端一路当失败弹红。
 * 这是**正常态**：真有一个同步在跑。这里统一识别它。
 */
const SYNC_ALREADY_RUNNING_PATTERN = /已有同步任务|已有任务|正在运行|already (running|in progress)/i;

export function isAlreadyRunningSyncMessage(text: string | null | undefined): boolean {
  return typeof text === 'string' && SYNC_ALREADY_RUNNING_PATTERN.test(text);
}
