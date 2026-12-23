/**
 * deferIdle — 冷启动分帧初始化工具（2026-12-23 帧率修复）。
 *
 * 背景：编辑器冷启动前 5 秒长任务合计约 3.9 秒（590/716/695ms 三大块）：
 * 壳层大包解析、编辑器首渲染、目录/资料/体检等初始化挤在同一批主线程任务里。
 * 非首屏必需的初始化（实体高亮数据、备忘录、避讳词、体检条挂载、AI 悬浮球）
 * 一律挪到浏览器空闲帧执行，首屏先出目录+正文骨架与内容。
 */
import { useEffect, useState } from 'react';

/**
 * 在浏览器空闲时执行 cb；timeout 到点仍未空闲则强制执行（功能不无限期缺席）。
 * 返回取消函数。无 requestIdleCallback 的环境退化为 setTimeout(0) 分帧。
 */
export function scheduleIdle(cb: () => void, timeout = 2000, delayMs = 0): () => void {
  if (typeof window === 'undefined') return () => {};
  /* 错峰：多个 idle 任务若同一空闲期连环执行，等于把长任务拆成一串中任务
     仍堵主线程；delayMs 让各初始化彼此错开（目录/正文先行，其余排队）。 */
  if (delayMs > 0) {
    let cancelInner: (() => void) | null = null;
    const t = window.setTimeout(() => { cancelInner = scheduleIdle(cb, timeout); }, delayMs);
    return () => { window.clearTimeout(t); cancelInner?.(); };
  }
  const ric = (window as unknown as {
    requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
    cancelIdleCallback?: (id: number) => void;
  }).requestIdleCallback;
  if (typeof ric === 'function') {
    const id = ric(cb, { timeout });
    return () => {
      const cic = (window as unknown as { cancelIdleCallback?: (id: number) => void }).cancelIdleCallback;
      if (typeof cic === 'function') cic(id);
    };
  }
  const t = window.setTimeout(cb, 0);
  return () => window.clearTimeout(t);
}

/**
 * 延迟挂载开关：首帧返回 false，空闲帧（或 timeout 到点）后返回 true。
 * 用于把非首屏必需组件的挂载（及其 chunk 加载/首渲染）移出冷启动长任务。
 * immediate=true 时直接返回 true（如用户已主动打开该面板，不让其等空闲帧）。
 */
export function useDeferredMount(timeout = 2500, immediate = false, delayMs = 0): boolean {
  const [ready, setReady] = useState(immediate);
  useEffect(() => {
    if (ready) return undefined;
    if (immediate) {
      setReady(true);
      return undefined;
    }
    return scheduleIdle(() => setReady(true), timeout, delayMs);
  }, [ready, immediate, timeout, delayMs]);
  return ready || immediate;
}
