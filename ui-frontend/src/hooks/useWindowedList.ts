import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

/**
 * useWindowedList — 真虚拟化（窗口化渲染）共享 hook（2026-12-23 帧率第二轮）。
 *
 * 背景：书架 78 卡全量渲染滚动 15.7fps、排行榜长列表 35.5fps，第一轮
 * content-visibility 只到 ~40fps（沙箱 1.5 核无 GPU）。本 hook 只渲染
 * 可见区 ± overscan 的行，屏外用等高占位撑总高，滚动条长度/位置不变。
 *
 * 用法：调用方按数据算每行高度数组 heights（行高须可估算/可实测修正），
 * 容器 div 挂 containerRef 并设 height=total，内层以 topSpacer 偏移渲染
 * [start, end) 行。滚动容器自动找最近的 overflow auto/scroll 祖先
 * （MainLayout 的 .ant-layout-content），找不到退回 window。
 * scroll 回调 rAF 节流，且只在窗口范围真变化时 setState——滚动中
 * 不让整页每帧重渲染（这是旧排行榜滚动卡的主因之一）。
 */

export interface WindowRange {
  start: number;
  end: number;
  /** start 行之前的累计高度（占位偏移） */
  topSpacer: number;
  /** end 行之后的累计高度 */
  bottomSpacer: number;
  total: number;
}

/** 纯函数：由行高数组 + 可见区间算窗口范围（单测覆盖）。 */
export function computeWindowRange(
  heights: number[],
  visibleTop: number,
  visibleBottom: number,
  overscan: number,
): WindowRange {
  const n = heights.length;
  const prefix = new Array<number>(n + 1);
  prefix[0] = 0;
  for (let i = 0; i < n; i += 1) prefix[i + 1] = prefix[i] + Math.max(0, heights[i] || 0);
  const total = prefix[n];
  if (n === 0) return { start: 0, end: 0, topSpacer: 0, bottomSpacer: 0, total: 0 };
  const lo = Math.max(0, visibleTop - overscan);
  const hi = Math.min(total, visibleBottom + overscan);
  // start = 第一个底边 > lo 的行；end = 第一个顶边 >= hi 的行（不含）
  let a = 0;
  let b = n;
  while (a < b) {
    const mid = (a + b) >> 1;
    if (prefix[mid + 1] > lo) b = mid;
    else a = mid + 1;
  }
  const start = Math.min(a, n - 1);
  a = start;
  b = n;
  while (a < b) {
    const mid = (a + b) >> 1;
    if (prefix[mid] >= hi) b = mid;
    else a = mid + 1;
  }
  const end = Math.max(a, start + 1);
  return {
    start,
    end,
    topSpacer: prefix[start],
    bottomSpacer: total - prefix[end],
    total,
  };
}

function findScrollAncestor(el: HTMLElement): HTMLElement | null {
  let node: HTMLElement | null = el.parentElement;
  while (node && node !== document.body) {
    const oy = getComputedStyle(node).overflowY;
    if (oy === 'auto' || oy === 'scroll' || oy === 'overlay') return node;
    node = node.parentElement;
  }
  return null;
}

export function useWindowedList(heights: number[], overscan = 700) {
  /* 回调 ref + state：列表容器常在数据到达后才挂载（书架/排行榜首帧是
     骨架/空态），普通 ref + 一次性 effect 会错过挂载、监听永不绑定，
     首屏窗口卡在空范围（实测整页无卡，搜索后才出现）。 */
  const [containerEl, setContainerEl] = useState<HTMLDivElement | null>(null);
  const containerRef = useCallback((el: HTMLDivElement | null) => {
    setContainerEl(el);
  }, []);
  const heightsRef = useRef(heights);
  heightsRef.current = heights;
  const [width, setWidth] = useState(0);
  const [range, setRange] = useState<WindowRange>(() =>
    computeWindowRange(heights, 0, 1000, overscan),
  );
  const rangeRef = useRef(range);
  const rafRef = useRef<number | null>(null);
  /* 帧率第三轮：空闲预挂。窗口稳定后用 requestIdleCallback 逐步扩大
     overscan（+350px/次，上限 +1050），把行/卡的挂载成本挪到空闲帧，
     真滚动时少现挂。数据变化不重置（只是更大的缓冲）。 */
  const idleExtraRef = useRef(0);
  /* 帧率第三轮：缓存滚动祖先。旧实现每次 recompute 都 getComputedStyle
     逐级爬祖先找 overflow，滚动中每帧强制样式计算；容器不变则祖先不变，
     缓存后只在容器更换/祖先脱离文档时重找。 */
  const scrollerRef = useRef<{ el: HTMLElement; scroller: HTMLElement | null } | null>(null);
  const getScroller = useCallback((el: HTMLElement) => {
    const cached = scrollerRef.current;
    if (cached && cached.el === el && (!cached.scroller || cached.scroller.isConnected)) {
      return cached.scroller;
    }
    const scroller = findScrollAncestor(el);
    scrollerRef.current = { el, scroller };
    return scroller;
  }, []);

  const recompute = useCallback(() => {
    const el = containerEl;
    if (!el) return;
    const w = el.clientWidth;
    if (w > 0) setWidth((prev) => (Math.abs(prev - w) > 1 ? w : prev));
    const scroller = getScroller(el);
    const rect = el.getBoundingClientRect();
    let visibleTop: number;
    let visibleBottom: number;
    if (scroller) {
      const sRect = scroller.getBoundingClientRect();
      visibleTop = sRect.top - rect.top;
      visibleBottom = visibleTop + scroller.clientHeight;
    } else {
      visibleTop = -rect.top;
      visibleBottom = visibleTop + window.innerHeight;
    }
    // KeepAlive 隐藏态宽度为 0：不收窄窗口，免得切回来先白屏一帧。
    // 注意不能用 rect.height 判隐藏：数据刚到达时容器高还是上一帧的
    // total=0，用高度判会永远卡在空窗口（实测书架整页空白）。
    if (el.clientWidth === 0 && heightsRef.current.length > 0) return;
    const next = computeWindowRange(heightsRef.current, visibleTop, visibleBottom, overscan + idleExtraRef.current);
    const prev = rangeRef.current;
    if (
      next.start !== prev.start ||
      next.end !== prev.end ||
      Math.abs(next.topSpacer - prev.topSpacer) > 0.5 ||
      Math.abs(next.total - prev.total) > 0.5
    ) {
      rangeRef.current = next;
      setRange(next);
    }
  }, [overscan, containerEl, getScroller]);

  const schedule = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      recompute();
    });
  }, [recompute]);

  // 数据/行高变化（搜索、排序、加载更多、实测修正）后立刻按当前位置重算窗口
  useLayoutEffect(() => {
    recompute();
  }, [heights, recompute]);

  // 空闲预挂：分步扩大缓冲，每步只多挂约一行，成本摊到空闲帧
  useEffect(() => {
    if (!containerEl || typeof requestIdleCallback === 'undefined') return undefined;
    let cancelled = false;
    let handle = 0;
    const step = () => {
      if (cancelled || idleExtraRef.current >= 1050) return;
      idleExtraRef.current = Math.min(1050, idleExtraRef.current + 350);
      recompute();
      handle = requestIdleCallback(step, { timeout: 1200 });
    };
    handle = requestIdleCallback(step, { timeout: 1200 });
    return () => {
      cancelled = true;
      cancelIdleCallback(handle);
    };
  }, [containerEl, recompute]);

  useEffect(() => {
    const el = containerEl;
    if (!el) return undefined;
    const scroller = getScroller(el);
    const target: HTMLElement | Window = scroller ?? window;
    target.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(schedule);
      ro.observe(el);
      if (scroller) ro.observe(scroller);
    }
    recompute();
    return () => {
      target.removeEventListener('scroll', schedule);
      window.removeEventListener('resize', schedule);
      ro?.disconnect();
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    };
  }, [recompute, schedule, containerEl, getScroller]);

  return { containerRef, range, width };
}
