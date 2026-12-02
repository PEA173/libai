/**
 * T-405：轨迹「表格」视图的数据层（纯函数，可单测）。
 *
 * 数据来源与时间线**同一个**：projectTrace 产出的 TraceEvent[]，本模块只做四件事
 * ——量相对时间、量用时、读 tokens、排序。不新造事件类型，也不补任何假数字：
 * 没测到用时就返回 null（界面显示「—」），没有 usage 就返回空串。
 */
import type { TraceEvent } from '../../../stores/useTraceStore';
import { readTokenUsage } from './tokenUsage';

export type TraceSortKey = 'time' | 'duration';
export type SortDirection = 'asc' | 'desc';

export interface TraceTableRow {
  event: TraceEvent;
  /** 相对本轮起点（毫秒） */
  offsetMs: number;
  /** 用时（毫秒）；没有实测值就是 null */
  durationMs: number | null;
  /** tokens 列的原文；没有用量就是空串 */
  tokens: string;
  /** 失败行（表格里用错误色标出） */
  failed: boolean;
}

/** 事件开始时刻（毫秒）。started_at 与 completed_at 同源，都是「秒」 */
export function traceEventStartMs(event: TraceEvent): number {
  if (typeof event.started_at === 'number' && Number.isFinite(event.started_at)) return event.started_at * 1000;
  return (event.timestamp || 0) * 1000;
}

/** 事件结束时刻（毫秒） */
export function traceEventEndMs(event: TraceEvent): number {
  if (typeof event.completed_at === 'number' && Number.isFinite(event.completed_at)) return event.completed_at * 1000;
  return traceEventStartMs(event);
}

/** 用时（毫秒）：优先后端实测 duration_ms，其次 started_at → completed_at */
export function traceEventDurationMs(event: TraceEvent): number | null {
  if (typeof event.duration_ms === 'number' && event.duration_ms > 0) return event.duration_ms;
  const start = traceEventStartMs(event);
  const end = traceEventEndMs(event);
  if (Number.isFinite(start) && Number.isFinite(end) && end > start) return end - start;
  return null;
}

/** 用时展示：1 秒以内给 ms，1 分钟以内给 s，再长给 m s（与轨迹其余位置同口径） */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '—';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;
}

/**
 * 相对起点的时间戳：+mm:ss.S（例：+00:01.5 / +01:05.2）。
 * 先按 0.1 秒取整再拆分秒 —— 这样 59.96s 会进到 +01:00.0，不会出现 +00:60.0。
 */
export function formatRelativeClock(offsetMs: number): string {
  if (!Number.isFinite(offsetMs)) return '—';
  const tenths = Math.max(0, Math.round(offsetMs / 100)) / 10; // 毫秒 ⇒ 0.1 秒
  const minutes = Math.floor(tenths / 60);
  const rest = tenths - minutes * 60;
  const seconds = rest.toFixed(1).padStart(4, '0');
  return `+${String(minutes).padStart(2, '0')}:${seconds}`;
}

/** tokens 列：有输入/输出就都写出来，只有输出就只写输出，都没有就空串 */
export function traceTokenText(event: TraceEvent): string {
  const usage = readTokenUsage((event.metadata || {}).usage);
  const parts: string[] = [];
  if (usage.input != null) parts.push('输入 ' + usage.input);
  if (usage.output != null) parts.push('输出 ' + usage.output);
  return parts.join(' · ');
}

/** 失败行判定：与时间线的错误色同一口径（FAILED / BLOCKED） */
export function isFailedEvent(event: TraceEvent): boolean {
  const status = String(event.status || '').toUpperCase();
  return status === 'FAILED' || status === 'BLOCKED';
}

/**
 * 事件 ⇒ 表格行。相对时间以本批事件的最早时刻为原点（与头部「时长」同一起点），
 * 行序保持投影给的到达序 —— 排序是用户点了表头才发生的事。
 */
export function buildTraceRows(events: TraceEvent[]): TraceTableRow[] {
  if (events.length === 0) return [];
  const start = Math.min(...events.map(traceEventStartMs));
  return events.map((event) => ({
    event,
    offsetMs: Math.max(0, traceEventStartMs(event) - start),
    durationMs: traceEventDurationMs(event),
    tokens: traceTokenText(event),
    failed: isFailedEvent(event),
  }));
}

/**
 * 按「时间」或「用时」排序。同一个方向键值相等时按到达序（seq）稳定排，
 * 免得相等用时的两行在升/降之间来回跳。未知用时（null）永远沉底，不参与比较。
 */
export function sortTraceRows(
  rows: TraceTableRow[],
  key: TraceSortKey,
  direction: SortDirection,
): TraceTableRow[] {
  const factor = direction === 'desc' ? -1 : 1;
  return [...rows].sort((a, b) => {
    if (key === 'duration') {
      if (a.durationMs == null && b.durationMs == null) return a.event.seq - b.event.seq;
      if (a.durationMs == null) return 1;
      if (b.durationMs == null) return -1;
      if (a.durationMs !== b.durationMs) return (a.durationMs - b.durationMs) * factor;
    } else if (a.offsetMs !== b.offsetMs) {
      return (a.offsetMs - b.offsetMs) * factor;
    }
    return a.event.seq - b.event.seq;
  });
}
