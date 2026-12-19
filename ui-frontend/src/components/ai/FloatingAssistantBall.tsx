/**
 * FloatingAssistantBall —— 全局 AI 悬浮球（批3 布局改版，中改核心）。
 *
 * 形态（借竞品交互思路，梨白自研实现）：
 * - 默认右下角圆形悬浮球，布局占宽 0，内容区不再被常驻右栏挤压；
 * - 按住拖动改位置（位置持久化在 useGlobalAIAssistantStore.ballPos）；
 * - 拖到左/右边缘松手 → 贴边隐藏成半球，点半球恢复悬浮球；
 * - 双击恢复右下角默认位；单击打开悬浮卡片面板；
 * - 拖动与点击靠位移阈值区分（>5px 算拖动，不触发打开）。
 *
 * 只负责球本身的几何与手势；打开面板/会话状态由调用方经 onOpen 处理。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { Tooltip } from '@/design-system/overlays';
import {
  useGlobalAIAssistantStore,
  type AssistantBallPos,
} from '@/stores/useGlobalAIAssistantStore';

export const BALL_SIZE = 52;
/** 默认位距右/下边缘 */
export const BALL_MARGIN = 22;
/** C-6：默认位抬高到状态栏+页脚动作条之上，右下角不再压住页面主按钮（如封面「出图」） */
export const BALL_BOTTOM_MARGIN = 96;
/** 贴边判定：球心距边缘小于此值即吸附隐藏 */
const EDGE_SNAP = 36;
/** 拖动判定阈值（px） */
const DRAG_THRESHOLD = 5;

export function defaultBallPos(vw: number, vh: number): AssistantBallPos {
  return { x: vw - BALL_SIZE - BALL_MARGIN, y: vh - BALL_SIZE - BALL_BOTTOM_MARGIN };
}

export function clampBallPos(pos: AssistantBallPos, vw: number, vh: number): AssistantBallPos {
  return {
    x: Math.max(4, Math.min(vw - BALL_SIZE - 4, Math.round(pos.x))),
    y: Math.max(4, Math.min(vh - BALL_SIZE - 4, Math.round(pos.y))),
  };
}

/** 松手时是否贴边隐藏：返回吸附侧或 null */
export function edgeSnapFor(pos: AssistantBallPos, vw: number): 'left' | 'right' | null {
  const centerX = pos.x + BALL_SIZE / 2;
  if (centerX < EDGE_SNAP) return 'left';
  if (centerX > vw - EDGE_SNAP) return 'right';
  return null;
}

export default function FloatingAssistantBall({
  onOpen,
  waiting = false,
  pendingApprovalCount = 0,
}: {
  onOpen: () => void;
  /** 有提问卡等用户拍板时球上亮呼吸点，收起面板也不丢信号 */
  waiting?: boolean;
  /** A1：待审批工单数（>0 同样亮点，tooltip 明说几条） */
  pendingApprovalCount?: number;
}) {
  const ballPos = useGlobalAIAssistantStore((s) => s.ballPos);
  const ballEdge = useGlobalAIAssistantStore((s) => s.ballEdge);
  const setBallPos = useGlobalAIAssistantStore((s) => s.setBallPos);
  /* 拖拽走命令式 transform + rAF 合并（2026-12-18 性能修复）：pointermove
     在高回报率鼠标下可达数百 Hz，旧实现每事件 setState 改 left/top，
     重渲染 + 布局 + 大阴影重绘全压在主线程。现拖拽中零 setState（dragging
     只在起/止各翻一次），松手才提交位置到 store。 */
  const [dragging, setDragging] = useState(false);
  const btnRef = useRef<HTMLButtonElement>(null);
  const dragRef = useRef<{
    startX: number; startY: number; origin: AssistantBallPos; moved: boolean;
    raf: number | null; lastX: number; lastY: number;
  } | null>(null);
  /* 单击打开延迟一拍：双击回位要能抢在打开之前取消它，否则第一击就开面板、双击永远到不了 */
  const openTimerRef = useRef<number | null>(null);
  useEffect(() => () => { if (openTimerRef.current) window.clearTimeout(openTimerRef.current); }, []);

  const vw = typeof window !== 'undefined' ? window.innerWidth : 1600;
  const vh = typeof window !== 'undefined' ? window.innerHeight : 1000;
  const basePos = ballPos ? clampBallPos(ballPos, vw, vh) : defaultBallPos(vw, vh);
  const pos = basePos;

  // 窗口缩放后球别停在视口外：渲染期 clamp 已兜底，这里把持久化值也收回来
  useEffect(() => {
    const onResize = () => {
      const st = useGlobalAIAssistantStore.getState();
      if (st.ballPos) {
        const clamped = clampBallPos(st.ballPos, window.innerWidth, window.innerHeight);
        if (clamped.x !== st.ballPos.x || clamped.y !== st.ballPos.y) {
          st.setBallPos(clamped, st.ballEdge);
        }
      }
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const hidden = ballEdge !== null;
  const displayX = hidden
    ? ballEdge === 'left'
      ? -BALL_SIZE / 2
      : vw - BALL_SIZE / 2
    : pos.x;

  const clearDragVisual = useCallback((final: AssistantBallPos | null) => {
    const el = btnRef.current;
    if (!el) return;
    if (final) { el.style.left = `${final.x}px`; el.style.top = `${final.y}px`; }
    el.style.transform = '';
    el.style.willChange = '';
  }, []);

  const onPointerDown = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => {
      if (e.button !== 0) return;
      // origin 用当前显示位（含贴边半球），transform 相对它偏移
      dragRef.current = {
        startX: e.clientX, startY: e.clientY,
        origin: { x: displayX, y: pos.y }, moved: false,
        raf: null, lastX: e.clientX, lastY: e.clientY,
      };
      (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    },
    [displayX, pos.y],
  );

  const onPointerMove = useCallback((e: React.PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    drag.lastX = e.clientX; drag.lastY = e.clientY;
    if (!drag.moved) {
      if (Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) < DRAG_THRESHOLD) return;
      drag.moved = true;
      const el = btnRef.current;
      if (el) { el.style.willChange = 'transform'; el.style.opacity = '1'; }
      setDragging(true);
    }
    if (drag.raf !== null) return; // 本帧已排队，只更新坐标
    drag.raf = requestAnimationFrame(() => {
      drag.raf = null;
      const el = btnRef.current;
      if (!el || dragRef.current !== drag) return;
      const clamped = clampBallPos(
        { x: drag.origin.x + (drag.lastX - drag.startX), y: drag.origin.y + (drag.lastY - drag.startY) },
        window.innerWidth, window.innerHeight,
      );
      el.style.transform = `translate3d(${clamped.x - drag.origin.x}px, ${clamped.y - drag.origin.y}px, 0)`;
    });
  }, []);

  const finishDrag = useCallback(
    (clientX: number, clientY: number, commit: boolean) => {
      const drag = dragRef.current;
      dragRef.current = null;
      if (!drag) return;
      if (drag.raf !== null) cancelAnimationFrame(drag.raf);
      if (!drag.moved) {
        if (!commit) return;
        if (ballEdge) {
          setBallPos(clampBallPos(basePos, window.innerWidth, window.innerHeight), null);
          return;
        }
        if (openTimerRef.current) window.clearTimeout(openTimerRef.current);
        openTimerRef.current = window.setTimeout(() => { openTimerRef.current = null; onOpen(); }, 280);
        return;
      }
      setDragging(false);
      if (!commit) { clearDragVisual(null); const el = btnRef.current; if (el) el.style.opacity = hidden ? '0.55' : '1'; return; }
      const finalPos = clampBallPos(
        { x: drag.origin.x + (clientX - drag.startX), y: drag.origin.y + (clientY - drag.startY) },
        window.innerWidth, window.innerHeight,
      );
      const edge = edgeSnapFor(finalPos, window.innerWidth);
      // 先把 left/top 落到终点再清 transform，避免 React 重渲染前一帧跳回原位；
      // 贴边时随后渲染的半球位靠 transition 滑过去（与旧行为一致）。
      clearDragVisual(finalPos);
      const el = btnRef.current;
      if (el) el.style.opacity = edge ? '0.55' : '1';
      setBallPos(finalPos, edge);
    },
    [ballEdge, basePos, clearDragVisual, hidden, onOpen, setBallPos],
  );

  const onPointerUp = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e.clientX, e.clientY, true),
    [finishDrag],
  );
  const onPointerCancel = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e.clientX, e.clientY, false),
    [finishDrag],
  );

  const onDoubleClick = useCallback(() => {
    if (openTimerRef.current) { window.clearTimeout(openTimerRef.current); openTimerRef.current = null; }
    clearDragVisual(null);
    setDragging(false);
    setBallPos(null, null);
  }, [clearDragVisual, setBallPos]);

  return (
    <Tooltip
      title={hidden ? '恢复 Aris 悬浮球' : pendingApprovalCount > 0 ? `有 ${pendingApprovalCount} 条待审批工单 · 点击查看` : waiting ? 'Aris 等你拍板 · 点击查看' : 'Aris 助手 · Ctrl+K 打开，可拖动'}
      placement="left"
      mouseEnterDelay={0.15}
    >
    <button
      ref={btnRef}
      type="button"
      data-testid="assistant-floating-ball"
      data-edge={hidden ? ballEdge : undefined}
      aria-label={hidden ? '恢复 Aris 悬浮球' : '打开 Aris · 梨白助手（可拖动，双击回位）'}
      onClick={(e) => {
        // 批2B：键盘 Enter/空格只发 click(detail=0)、不发 pointer 事件，
        // 原实现只认 pointer，键盘聚焦后按回车打不开。鼠标点击 detail>=1
        // 已由 pointerup 的延迟打开处理，这里不重复触发。
        if (e.detail !== 0) return;
        if (ballEdge) {
          setBallPos(clampBallPos(basePos, window.innerWidth, window.innerHeight), null);
          return;
        }
        onOpen();
      }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onDoubleClick={onDoubleClick}
      style={{
        position: 'fixed',
        left: displayX,
        top: pos.y,
        width: BALL_SIZE,
        height: BALL_SIZE,
        borderRadius: '50%',
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        overflow: 'hidden',
        boxShadow: 'var(--ds-shadow-floating)',
        cursor: dragging ? 'grabbing' : 'grab',
        zIndex: DS_Z.fab,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 0,
        touchAction: 'none',
        userSelect: 'none',
        opacity: hidden ? 0.55 : 1,
        transition: dragging ? 'none' : 'left 0.22s ease, top 0.22s ease, opacity 0.22s ease',
      }}
    >
      {/* 梨白品牌图标（笔尖宝石标），圆形满幅裁切；非角色形象 */}
      <img src="/logo.png" alt="" aria-hidden="true" draggable={false} style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block', pointerEvents: 'none' }} />
      {(waiting || pendingApprovalCount > 0) && (
        <span
          aria-hidden="true"
          data-testid="assistant-ball-waiting-dot"
          style={{
            position: 'absolute',
            top: 2,
            right: 2,
            width: 12,
            height: 12,
            borderRadius: '50%',
            background: 'var(--ds-warning)',
            border: '2px solid var(--ds-surface)',
          }}
        />
      )}
    </button>
    </Tooltip>
  );
}
