/**
 * CoverParamResizeHandle —— 右侧「封面参数」面板左外沿的宽度把手（T-230）
 *
 * 手感与 T-229（对话列表）逐项对齐，用户不该在两处学两个手势：
 *  · 同样的 6px 命中区、同样的 cursor: ew-resize、同样的 hover 变色；
 *  · 双击复位默认宽（语义同 T-229 的双击复位）；
 *  · 键盘 ←/→ 每次 16px（同 CHAT_LIST_KEYBOARD_STEP），Home 也复位；
 *  · 拖拽期间挂 html.ds-resizing + body.user-select:none（复用仓库既有抑制机制），
 *    并且 mousedown 就 preventDefault —— 不抢输入框焦点、不起文字选区。
 *
 * 数学本体在 coverParamPanelResize.ts（拖拽 / 键盘 / 双击复位共用一套边界）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  COVER_PARAM_HANDLE_WIDTH,
  COVER_PARAM_KEYBOARD_STEP,
  COVER_PARAM_MIN_WIDTH,
  applyCoverParamDrag,
  clampCoverParamWidth,
  coverParamMaxWidthFor,
} from './coverParamPanelResize';
import { DS_Z } from '../../design-system/tokens/layers';
import { COVER_PARAM_RESIZE_LABEL } from '../../design-system/copy/plainCopy';

export interface CoverParamResizeHandleProps {
  /** 当前参数面板宽 */
  width: number;
  viewportWidth?: number;
  /** 提交一个新宽度（拖拽 / 键盘都走这里，边界已在 math 里夹过） */
  onChange: (next: number) => void;
  /** 双击复位默认宽 */
  onReset: () => void;
}

export const CoverParamResizeHandle: React.FC<CoverParamResizeHandleProps> = ({
  width,
  viewportWidth,
  onChange,
  onReset,
}) => {
  const [dragging, setDragging] = useState(false);
  const draggingRef = useRef(false);
  const startRef = useRef({ x: 0, width: 0 });
  const cleanupRef = useRef<(() => void) | null>(null);

  const effective = clampCoverParamWidth(width, viewportWidth);
  const maxWidth = coverParamMaxWidthFor(viewportWidth);

  const endDrag = useCallback(() => {
    draggingRef.current = false;
    setDragging(false);
    document.documentElement.classList.remove('ds-resizing');
    document.body.style.userSelect = '';
    document.body.style.cursor = '';
    cleanupRef.current?.();
    cleanupRef.current = null;
  }, []);

  const handleMouseDown = useCallback(
    (e: React.MouseEvent) => {
      if (e.button !== 0) return;
      // preventDefault：不把输入框的焦点抢走、也不起选区
      // stopPropagation：这一下到不了面板内部的点击/拖拽
      e.preventDefault();
      e.stopPropagation();
      if (draggingRef.current) return;
      draggingRef.current = true;
      setDragging(true);
      startRef.current = { x: e.clientX, width: effective };
      document.documentElement.classList.add('ds-resizing');
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'ew-resize';
      const onMove = (ev: MouseEvent) => {
        if (!draggingRef.current) return;
        // 向左为正：左拖 → dx > 0 → 面板变宽
        onChange(applyCoverParamDrag(startRef.current.width, startRef.current.x - ev.clientX, viewportWidth));
      };
      const onUp = () => endDrag();
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
      cleanupRef.current = () => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
      };
    },
    [effective, endDrag, onChange, viewportWidth],
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        // ← 变宽 16、→ 变窄 16（与拖拽同一段数学）
        const dx = e.key === 'ArrowLeft' ? COVER_PARAM_KEYBOARD_STEP : -COVER_PARAM_KEYBOARD_STEP;
        onChange(applyCoverParamDrag(effective, dx, viewportWidth));
      } else if (e.key === 'Home') {
        e.preventDefault();
        onReset();
      }
    },
    [effective, onChange, onReset, viewportWidth],
  );

  useEffect(() => () => endDrag(), [endDrag]);

  // 颜色一律取设计令牌：把手在两套主题（深/浅）下都不该写 rgba 字面量
  const bgDragging = 'var(--ds-accent-soft)';
  const bgHover = 'var(--ds-surface-hover)';
  const bgFocus = 'var(--ds-surface-pressed)';

  return (
    <div
      data-testid="cover-param-resize-handle-wrap"
      style={{
        position: 'absolute',
        // 面板左外沿的命中区：贴在左边界内侧，6px 全部可命中
        left: 0,
        top: 0,
        bottom: 0,
        width: COVER_PARAM_HANDLE_WIDTH,
        zIndex: DS_Z.panel,
      }}
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={COVER_PARAM_RESIZE_LABEL}
        title={COVER_PARAM_RESIZE_LABEL}
        aria-valuenow={effective}
        aria-valuemin={COVER_PARAM_MIN_WIDTH}
        aria-valuemax={maxWidth}
        tabIndex={0}
        data-testid="cover-param-resize-handle"
        data-dragging={dragging ? '1' : '0'}
        onMouseDown={handleMouseDown}
        onKeyDown={handleKeyDown}
        onDoubleClick={(e) => { e.preventDefault(); onReset(); }}
        style={{
          position: 'absolute',
          inset: 0,
          cursor: 'ew-resize',
          touchAction: 'none',
          background: dragging ? bgDragging : 'transparent',
          transition: dragging ? 'none' : 'background 0.15s ease',
          outline: 'none',
        }}
        onMouseEnter={(e) => { if (!dragging) e.currentTarget.style.background = bgHover; }}
        onMouseLeave={(e) => { if (!dragging) e.currentTarget.style.background = 'transparent'; }}
        onFocus={(e) => { e.currentTarget.style.background = bgFocus; }}
        onBlur={(e) => { e.currentTarget.style.background = 'transparent'; }}
      />
    </div>
  );
};

export default CoverParamResizeHandle;