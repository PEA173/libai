/**
 * T-405：轨迹面板「时间线 / 表格」的选择（用户要求：记住选择，刷新后还在）。
 *
 * 存在 localStorage 里，键名与面板其余偏好同一套命名（ai_ 前缀）。
 * 读写各自兜异常：存不了就只在本次会话内生效，不因为一个偏好把面板搞崩。
 */

export type TraceViewMode = 'timeline' | 'table';

export const TRACE_VIEW_STORAGE_KEY = 'ai_trace_view_mode';

/** 读选择；没存过/存坏了都按时间线（老用户默认看到的就是原来的界面） */
export function readTraceViewMode(): TraceViewMode {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return 'timeline';
    return window.localStorage.getItem(TRACE_VIEW_STORAGE_KEY) === 'table' ? 'table' : 'timeline';
  } catch (e: any) {
    console.warn('[TracePanel] 视图偏好读取失败，按时间线显示:', e?.message);
    return 'timeline';
  }
}

export function writeTraceViewMode(mode: TraceViewMode): void {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return;
    window.localStorage.setItem(TRACE_VIEW_STORAGE_KEY, mode);
  } catch (e: any) {
    console.warn('[TracePanel] 视图偏好保存失败（本次会话内仍然生效）:', e?.message);
  }
}
