/**
 * loadingProgress.ts — 顶部加载进度条的数值模型（T-448）
 *
 * 用户原话「跳转页面时加载条从一半开始」。根因不是玄学：
 *   1. 原来那条进度条的宽度写死 45%，并且 `animation: browser-progress …`
 *      引用的 @keyframes 在整个工程里根本不存在 —— 于是它一出现就已经是「一半」，
 *      而且永远不动；
 *   2. 进度值和「哪一次导航」没有绑定，连续导航时复用的是上一次的残值。
 *
 * 现在的规则只有两条，可被单测直接钉住：
 *   · 每次导航（seq 变）先归零，再从 0 往上爬；
 *   · 加载结束时归零并隐藏，下一次重新从 0 开始。
 */
import { useEffect, useState } from 'react';

/** 爬升节拍：越小越顺滑，但会多渲染几次；180ms 与 Chrome 的观感接近 */
export const PROGRESS_TICK_MS = 180;
/** 真实加载完成前最多爬到 90%：剩下的 10% 只留给「真的加载完」，不然进度条会撒谎 */
export const PROGRESS_CEILING = 0.9;

/** 从当前值往 90% 逼近（永远不越过天花板，也永远不倒退） */
export function creepProgress(current: number): number {
  if (!Number.isFinite(current) || current < 0) return 0;
  if (current >= PROGRESS_CEILING) return PROGRESS_CEILING;
  const next = current + (PROGRESS_CEILING - current) * 0.18;
  return Math.min(PROGRESS_CEILING, Math.round(next * 1000) / 1000);
}

/** 0~1 的进度 → 百分比整数（宽度用），夹在 0~100 之间 */
export function progressPercent(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0;
  if (value >= 1) return 100;
  return Math.round(value * 100);
}

interface ProgressState {
  /** 这次进度属于第几次导航 */
  seq: number;
  active: boolean;
  value: number;
}

/**
 * 导航进度：seq 是「第几次导航」，active 是「现在在不在加载」。
 * 返回值**在 effect 之前**就已经是 0（seq 对不上就返回 0），
 * 所以「先归零再开始」不依赖 effect 的时序，也不会闪一下上一轮的残值。
 */
export function useLoadingProgress(seq: number, active: boolean): number {
  const [state, setState] = useState<ProgressState>({ seq: -1, active: false, value: 0 });

  useEffect(() => {
    if (!active) {
      // 收尾：留下 active=false，下一次 active 变 true 时不会拿旧值冒充
      setState((cur) => (cur.active ? { seq: cur.seq, active: false, value: 0 } : cur));
      return undefined;
    }
    setState({ seq, active: true, value: 0 });
    const timer = setInterval(() => {
      setState((cur) =>
        cur.seq === seq && cur.active ? { seq, active: true, value: creepProgress(cur.value) } : cur,
      );
    }, PROGRESS_TICK_MS);
    return () => clearInterval(timer);
  }, [seq, active]);

  return active && state.active && state.seq === seq ? state.value : 0;
}
