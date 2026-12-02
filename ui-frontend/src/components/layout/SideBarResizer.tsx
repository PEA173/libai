/* ========================================
 * SideBarResizer — 侧栏宽度把手
 *
 * 用 pointer events + setPointerCapture：比仓内既有三处手写 mousemove
 * （ChapterEditor.tsx:1374 / :310-385 / GlobalAIAssistant.tsx:230）少一对全局监听。
 * 宽度 clamp 交给 store，本组件不做数学。
 * ======================================== */
import { useCallback, useRef, useState } from 'react';
import type { PointerEvent } from 'react';
import { useLayoutStore } from '@/stores/useLayoutStore';

export default function SideBarResizer() {
  const setSideBarWidth = useLayoutStore((s) => s.setSideBarWidth);
  const startX = useRef(0);
  const startWidth = useRef(0);
  /** 拖拽进行中标志：未按下时 pointermove 一律忽略（鼠标掠过不得改宽度） */
  const dragRef = useRef(false);
  /** 最新光标位置（rAF 回调里合成事件已出栈，用 ref 传递） */
  const pendingX = useRef(0);
  const rafRef = useRef<number | null>(null);
  const [dragging, setDragging] = useState(false);

  const onPointerDown = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      // 合成事件的 pointerId 不是活跃指针时 capture 会抛异常，不能让它中断后续逻辑
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* 无活跃指针：忽略，拖拽链路仍走 document 级监听 */
      }
      startX.current = e.clientX;
      startWidth.current = useLayoutStore.getState().sideBarWidth;
      pendingX.current = e.clientX;
      dragRef.current = true;
      setDragging(true);
      // 拖拽期间全站动画抑制（margin/width transition 会产生拖影掉帧）
      document.documentElement.classList.add('ds-resizing');
    },
    [],
  );

  const onPointerMove = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      if (!dragRef.current) return; // 未按下时不响应 move（鼠标掠过不得改宽度）
      pendingX.current = e.clientX;
      if (rafRef.current != null) return; // 每帧最多写一次 store
      rafRef.current = requestAnimationFrame(() => {
        rafRef.current = null;
        if (!dragRef.current) return;
        setSideBarWidth(startWidth.current + (pendingX.current - startX.current));
      });
    },
    [setSideBarWidth],
  );

  const endDrag = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
      if (rafRef.current != null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      dragRef.current = false;
      setDragging(false);
      document.documentElement.classList.remove('ds-resizing');
    },
    [],
  );

  return (
    <button
      type="button"
      className={`ds-side-bar-resizer${dragging ? ' ds-side-bar-resizer-active' : ''}`}
      role="separator"
      aria-label="调整侧边栏宽度"
      aria-orientation="vertical"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
    />
  );
}
