/**
 * FloatingAssistantBall —— 全局 AI 悬浮球（批3 布局改版，中改核心）。
 *
 * 形态（借竞品交互思路，梨白自研实现）：
 * - 默认右下角圆形悬浮球，布局占宽 0，内容区不再被常驻右栏挤压；
 * - 编辑器正文纸面在场时自动避让纸面（挪到纸面外空带，两侧无空带贴边半球），
 *   用户亲手拖到纸面上则本张纸面内尊重；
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

/**
 * 球必须让位的上层浮层：antd Modal/Drawer（含 DS Dialog/Sheet，底层同为 antd）
 * 打开时球被遮罩盖住——只降 z 档还不够，半透明遮罩下球仍透出来且键盘可达，
 * 所以检测到这类浮层在场就整球隐藏（visibility + pointer-events + tabIndex）。
 * 同角落的临时浮层（熔炼运行状态条、待审批通知）与球重叠，同样让位，
 * 它们本身就是当时的信号/入口，球的呼吸点不重复占位。
 */
export const BALL_YIELD_SELECTORS = [
  '.ant-modal-wrap',
  '.ant-drawer',
  // 自定义弹窗（非 antd）同样让位：球 890 档低于遮罩，弹窗在场整球隐藏
  '[role="dialog"][aria-modal="true"]',
  '[data-ball-yield="true"]',
  '[data-testid="fusion-run-fab"]',
  '[data-testid="ai-write-approval-notice"]',
] as const;

export function ballCoveredByOverlay(doc: Document = document): boolean {
  // jsdom 无布局：所有 rect 恒 0，此时以「元素在场且未 display:none」判定
  const noLayout = doc.documentElement.getBoundingClientRect().width === 0;
  for (const sel of BALL_YIELD_SELECTORS) {
    for (const el of doc.querySelectorAll(sel)) {
      const cs = doc.defaultView?.getComputedStyle(el as HTMLElement);
      if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) continue;
      if (noLayout) return true;
      const r = (el as HTMLElement).getBoundingClientRect();
      if (r.width > 0 && r.height > 0) return true;
    }
  }
  return false;
}

function useBallCovered(): boolean {
  const [covered, setCovered] = useState(() =>
    typeof document !== 'undefined' ? ballCoveredByOverlay() : false,
  );
  useEffect(() => {
    let raf: number | null = null;
    const check = () => {
      raf = null;
      setCovered((prev) => {
        const next = ballCoveredByOverlay();
        return prev === next ? prev : next;
      });
    };
    const schedule = () => { if (raf === null) raf = requestAnimationFrame(check); };
    schedule();
    const mo = new MutationObserver(schedule);
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
    return () => { mo.disconnect(); if (raf !== null) cancelAnimationFrame(raf); };
  }, []);
  return covered;
}
/** 默认位距右边缘：贴近右下角落，只占角落一条窄带，不压右缘操作列的内侧 */
export const BALL_MARGIN = 14;
/** 默认位距下边缘：状态栏（28px）上方留 14px，球沉到角落避让正文右缘
 *  （边角批1 第9项：原 96px 把球抬进封面参数面板/技能表操作行/设置卡右上角；
 *  页脚主按钮多在左段，角落位只压页脚右端空段）。仍可拖动/贴边半球/双击回位。 */
export const BALL_BOTTOM_MARGIN = 42;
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

/** 正文纸面矩形（视口坐标，取 getBoundingClientRect 的四边） */
export interface PaperRect { left: number; right: number; top: number; bottom: number }

/**
 * 正文纸面避让（2026-12-20 截图：球停在纸面中央右下压正文）。
 * 默认位虽在右下角，但窄窗/宽纸面时角落仍压纸面，旧拖拽记忆位也可能
 * 正落在纸面上。球与纸面相交时挪到纸面外：优先右侧空带，其次左侧空带，
 * 两侧都放不下（纸面铺满宽度）则贴右边缘半球。未相交返回 null 不动。
 */
export function avoidEditorPaperPos(
  pos: AssistantBallPos,
  paper: PaperRect,
  vw: number,
  vh: number,
): { pos: AssistantBallPos; edge: 'right' | null } | null {
  const overlaps =
    pos.x < paper.right && pos.x + BALL_SIZE > paper.left &&
    pos.y < paper.bottom && pos.y + BALL_SIZE > paper.top;
  if (!overlaps) return null;
  const y = clampBallPos(pos, vw, vh).y;
  const rightX = Math.round(paper.right) + 10;
  if (rightX + BALL_SIZE <= vw - 4) return { pos: { x: rightX, y }, edge: null };
  const leftX = Math.round(paper.left) - BALL_SIZE - 10;
  if (leftX >= 4) return { pos: { x: leftX, y }, edge: null };
  return { pos: { x: vw - BALL_SIZE - BALL_MARGIN, y }, edge: 'right' };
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
  const covered = useBallCovered();
  const ballPos = useGlobalAIAssistantStore((s) => s.ballPos);
  const ballEdge = useGlobalAIAssistantStore((s) => s.ballEdge);
  const setBallPos = useGlobalAIAssistantStore((s) => s.setBallPos);
  /* 拖拽走命令式 transform + rAF 合并（2026-12-18 性能修复）：pointermove
     在高回报率鼠标下可达数百 Hz，旧实现每事件 setState 改 left/top，
     重渲染 + 布局 + 大阴影重绘全压在主线程。现拖拽中零 setState（dragging
     只在起/止各翻一次），松手才提交位置到 store。 */
  const [dragging, setDragging] = useState(false);
  /* 松手落位后压住 transition 两帧（2026-12-20 用户报松手弹跳）：
     拖拽靠 transform、落位靠 left/top，松手同帧恢复 transition 时，
     浏览器以帧首样式（left=拖拽原点）为动画起点，球先跳回原位再
     滑回落点。压两帧等 left/top 落稳后再恢复，贴边滑入则延迟一帧
     提交 edge，让它从落点滑向半球位而不是从原点滑。 */
  const [suppressTransition, setSuppressTransition] = useState(false);
  const settleRafRef = useRef<number | null>(null);
  const cancelSettle = useCallback(() => {
    if (settleRafRef.current !== null) cancelAnimationFrame(settleRafRef.current);
    settleRafRef.current = null;
  }, []);
  useEffect(() => cancelSettle, [cancelSettle]);
  const btnRef = useRef<HTMLButtonElement>(null);
  const dragRef = useRef<{
    startX: number; startY: number; origin: AssistantBallPos; moved: boolean;
    raf: number | null; lastX: number; lastY: number;
  } | null>(null);
  /* 单击打开延迟一拍：双击回位要能抢在打开之前取消它，否则第一击就开面板、双击永远到不了 */
  const openTimerRef = useRef<number | null>(null);
  useEffect(() => () => { if (openTimerRef.current) window.clearTimeout(openTimerRef.current); }, []);
  // 弹窗打开瞬间若正排队延迟打开，取消它——不能在遮罩下把面板顶出来
  useEffect(() => {
    if (covered && openTimerRef.current) { window.clearTimeout(openTimerRef.current); openTimerRef.current = null; }
  }, [covered]);

  const [vp, setVp] = useState(() => ({
    w: typeof window !== 'undefined' ? window.innerWidth : 1600,
    h: typeof window !== 'undefined' ? window.innerHeight : 1000,
  }));
  useEffect(() => {
    let raf: number | null = null;
    const onResize = () => {
      if (raf !== null) return;
      raf = requestAnimationFrame(() => { raf = null; setVp({ w: window.innerWidth, h: window.innerHeight }); });
    };
    window.addEventListener('resize', onResize);
    return () => { window.removeEventListener('resize', onResize); if (raf !== null) cancelAnimationFrame(raf); };
  }, []);
  const vw = vp.w;
  const vh = vp.h;
  const basePos = ballPos ? clampBallPos(ballPos, vw, vh) : defaultBallPos(vw, vh);
  const pos = basePos;

  /* 正文纸面避让：编辑器纸面在场且球压纸面时自动挪到纸面外空带/贴边。
     用户亲手把球拖到纸面上则本张纸面内尊重其选择（manualOverride），
     换章/换页纸面重挂后重新避让；双击回默认位同样重新避让。 */
  const paperElRef = useRef<Element | null>(null);
  const manualPaperOverrideRef = useRef(false);
  const draggingRef = useRef(false);
  draggingRef.current = dragging;
  useEffect(() => {
    let raf: number | null = null;
    const check = () => {
      raf = null;
      const paper = document.querySelector('[data-testid="editor-paper"]');
      if (paper !== paperElRef.current) {
        paperElRef.current = paper;
        manualPaperOverrideRef.current = false;
      }
      if (!paper || draggingRef.current || manualPaperOverrideRef.current) return;
      const st = useGlobalAIAssistantStore.getState();
      if (st.ballEdge) return;
      const rect = paper.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const cur = st.ballPos
        ? clampBallPos(st.ballPos, window.innerWidth, window.innerHeight)
        : defaultBallPos(window.innerWidth, window.innerHeight);
      const nudged = avoidEditorPaperPos(cur, rect, window.innerWidth, window.innerHeight);
      if (nudged) st.setBallPos(nudged.pos, nudged.edge);
    };
    const schedule = () => { if (raf === null) raf = requestAnimationFrame(check); };
    schedule();
    const mo = new MutationObserver(schedule);
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
    window.addEventListener('resize', schedule);
    return () => {
      mo.disconnect();
      window.removeEventListener('resize', schedule);
      if (raf !== null) cancelAnimationFrame(raf);
    };
  }, []);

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
      cancelSettle();
      setSuppressTransition(false);
      // origin 用当前显示位（含贴边半球），transform 相对它偏移
      dragRef.current = {
        startX: e.clientX, startY: e.clientY,
        origin: { x: displayX, y: pos.y }, moved: false,
        raf: null, lastX: e.clientX, lastY: e.clientY,
      };
      (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    },
    [cancelSettle, displayX, pos.y],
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
      const raw = { x: drag.origin.x + (drag.lastX - drag.startX), y: drag.origin.y + (drag.lastY - drag.startY) };
      const clamped = clampBallPos(raw, window.innerWidth, window.innerHeight);
      // 贴边半球起拖 origin 在屏外（-26 / vw-26），clamp 下限 4 会首帧跳 30px；
      // 视觉位允许从 origin 平滑滑入，松手提交仍走 clamp+贴边判定。
      const visX = Math.max(Math.min(4, drag.origin.x), Math.min(Math.max(window.innerWidth - BALL_SIZE - 4, drag.origin.x), raw.x));
      el.style.transform = `translate3d(${visX - drag.origin.x}px, ${clamped.y - drag.origin.y}px, 0)`;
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
          manualPaperOverrideRef.current = true; // 用户点开半球，本纸面内不再被避让弹回
          setBallPos(clampBallPos(basePos, window.innerWidth, window.innerHeight), null);
          return;
        }
        if (openTimerRef.current) window.clearTimeout(openTimerRef.current);
        openTimerRef.current = window.setTimeout(() => { openTimerRef.current = null; onOpen(); }, 280);
        return;
      }
      setDragging(false);
      if (!commit) {
        // 取消拖拽同样压 transition，避免 left/top 回原位时被动画拖着滑
        setSuppressTransition(true);
        clearDragVisual(null);
        const el = btnRef.current; if (el) el.style.opacity = hidden ? '0.55' : '1';
        settleRafRef.current = requestAnimationFrame(() => {
          settleRafRef.current = requestAnimationFrame(() => {
            settleRafRef.current = null;
            setSuppressTransition(false);
          });
        });
        return;
      }
      const finalPos = clampBallPos(
        { x: drag.origin.x + (clientX - drag.startX), y: drag.origin.y + (clientY - drag.startY) },
        window.innerWidth, window.innerHeight,
      );
      const edge = edgeSnapFor(finalPos, window.innerWidth);
      // 用户亲手把球放到纸面上：本张纸面内尊重，不被避让立刻弹走
      const paper = document.querySelector('[data-testid="editor-paper"]');
      if (paper && !edge) {
        const rect = paper.getBoundingClientRect();
        if (rect.width > 0 && avoidEditorPaperPos(finalPos, rect, window.innerWidth, window.innerHeight)) {
          manualPaperOverrideRef.current = true;
        }
      }
      // 先把 left/top 落到终点再清 transform，并压住 transition 两帧，
      // 否则浏览器以拖拽原点为动画起点，松手先跳回原位再滑回来（弹跳）。
      setSuppressTransition(true);
      clearDragVisual(finalPos);
      const el = btnRef.current;
      if (el) el.style.opacity = edge ? '0.55' : '1';
      if (edge) {
        // 先落位不贴边，下一帧恢复 transition 再提交 edge，从落点滑入半球
        setBallPos(finalPos, null);
        settleRafRef.current = requestAnimationFrame(() => {
          settleRafRef.current = requestAnimationFrame(() => {
            settleRafRef.current = null;
            setSuppressTransition(false);
            setBallPos(finalPos, edge);
          });
        });
      } else {
        setBallPos(finalPos, null);
        settleRafRef.current = requestAnimationFrame(() => {
          settleRafRef.current = requestAnimationFrame(() => {
            settleRafRef.current = null;
            setSuppressTransition(false);
          });
        });
      }
    },
    [ballEdge, basePos, clearDragVisual, hidden, onOpen, setBallPos],
  );

  useEffect(() => {
    if (!dragging) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault(); e.stopImmediatePropagation();
      const drag = dragRef.current;
      if (drag) finishDrag(drag.lastX, drag.lastY, false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [dragging, finishDrag]);
  const onPointerUp = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e.clientX, e.clientY, true),
    [finishDrag],
  );
  const onPointerCancel = useCallback(
    (e: React.PointerEvent<HTMLButtonElement>) => finishDrag(e.clientX, e.clientY, false),
    [finishDrag],
  );

  const onDoubleClick = useCallback(() => {
    manualPaperOverrideRef.current = false; // 回默认位后重新走纸面避让
    if (openTimerRef.current) { window.clearTimeout(openTimerRef.current); openTimerRef.current = null; }
    cancelSettle();
    setSuppressTransition(false);
    clearDragVisual(null);
    setDragging(false);
    setBallPos(null, null);
  }, [cancelSettle, clearDragVisual, setBallPos]);

  // 2026-12-20 用户要求去掉悬停注释：常态/贴边不再弹 tooltip，
  // 只保留待审批/等拍板这类必要信号提示；aria-label 无障碍保留。
  return (
    <Tooltip
      title={pendingApprovalCount > 0 ? `有 ${pendingApprovalCount} 条待审批工单 · 点击查看` : waiting ? 'Aris 等你拍板 · 点击查看' : undefined}
      placement="left"
      mouseEnterDelay={0.15}
    >
    <button
      ref={btnRef}
      type="button"
      data-testid="assistant-floating-ball"
      data-edge={hidden ? ballEdge : undefined}
      data-covered={covered || undefined}
      aria-hidden={covered || undefined}
      tabIndex={covered ? -1 : undefined}
      aria-label={hidden ? '恢复 Aris 悬浮球' : '打开 Aris · 梨白助手（可拖动，双击回位）'}
      onClick={(e) => {
        // 批2B：键盘 Enter/空格只发 click(detail=0)、不发 pointer 事件，
        // 原实现只认 pointer，键盘聚焦后按回车打不开。鼠标点击 detail>=1
        // 已由 pointerup 的延迟打开处理，这里不重复触发。
        if (e.detail !== 0) return;
        if (ballEdge) {
          manualPaperOverrideRef.current = true; // 用户点开半球，本纸面内不再被避让弹回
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
        // 新 logo 为透明底符号（Antigravity 式只显示符号）：无底图圆盘/边框，
        // 靠符号自身投影保证深浅背景都可辨；贴边半球即符号被视口裁一半。
        border: 'none',
        background: 'transparent',
        overflow: 'visible',
        boxShadow: 'none',
        cursor: dragging ? 'grabbing' : 'grab',
        zIndex: DS_Z.assistantBall,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 0,
        touchAction: 'none',
        userSelect: 'none',
        opacity: hidden ? 0.55 : 1,
        visibility: covered ? 'hidden' : 'visible',
        pointerEvents: covered ? 'none' : 'auto',
        transition: dragging || suppressTransition ? 'none' : 'left 0.22s ease, top 0.22s ease, opacity 0.22s ease',
      }}
    >
      {/* 梨白品牌图标（蓝紫渐变梨符号，透明底）；非角色形象 */}
      <img src="/logo.png" alt="" aria-hidden="true" draggable={false} style={{ width: '100%', height: '100%', objectFit: 'contain', display: 'block', pointerEvents: 'none', filter: 'drop-shadow(0 2px 6px rgba(60,40,160,0.35))' }} />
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
