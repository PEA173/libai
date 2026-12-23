/**
 * ChatListResizeHandle —— 列表左外沿（与面板左边界重合）的宽度把手（T-229）
 *
 * 用户口径（2026-10-26 拍板 A 案 + 双向）：
 *  · 向左拖 ⇒ 列表变宽、面板往左伸、**对话区宽度不变**；
 *  · 向右拖 ⇒ 列表变窄、面板往右缩、对话区宽度不变；
 *  · 两个端点都停住，且**列表与面板同步停**（不许出现「列表不动、面板还在变」）。
 *
 * 为什么把手在面板左缘而不是列表右侧分隔线上：用户报「怎么变成拖拽整个 AI 面板了」
 * —— 他要的是「列表变宽、对话区不变」。把手放在面板左缘，多出来的空间才明确是给列表的，
 * 数学上也只有这一个位置能同时满足「面板往左伸 + 对话区不变」。
 *
 * 数学本体在 store 的 applyChatListDrag（拖拽/键盘/双击复位共用一套，边界只写一处）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AI_CHAT_LIST_WIDTH,
  AI_PANEL_DEFAULT_WIDTH,
  CHAT_LIST_KEYBOARD_STEP,
  CHAT_LIST_MIN_WIDTH,
  applyChatListDrag,
  chatListMaxWidthFor,
  clampChatListWidth,
} from '@/stores/useGlobalAIAssistantStore';
import { CHAT_LIST_COLLAPSE_LABEL, CHAT_LIST_RESIZE_LABEL } from '@/design-system/copy/plainCopy';
import { DS_Z } from '@/design-system/tokens/layers';

export interface ChatListResizeHandleProps {
  /** 当前列表宽度 */
  listWidth: number;
  /** 当前面板总宽（与列表同加同减） */
  panelWidth: number;
  viewportWidth?: number;
  /** 提交一次拖拽结果（两个量同一帧落地） */
  onChange: (next: { chatListWidth: number; panelWidth: number }) => void;
  /** 双击复位：列表回默认宽，面板跟着回默认宽 */
  onReset: () => void;
  /** 拖到最窄时那颗「收起」按钮 */
  onCollapse: () => void;
  isDark: boolean;
}

export const ChatListResizeHandle: React.FC<ChatListResizeHandleProps> = ({
  listWidth,
  panelWidth,
  viewportWidth,
  onChange,
  onReset,
  onCollapse,
  isDark,
}) => {
  const [dragging, setDragging] = useState(false);
  const draggingRef = useRef(false);
  const startRef = useRef({ x: 0, panelWidth: AI_PANEL_DEFAULT_WIDTH, chatListWidth: AI_CHAT_LIST_WIDTH });
  const cleanupRef = useRef<(() => void) | null>(null);

  const effectivePanel = Math.round(panelWidth || AI_PANEL_DEFAULT_WIDTH);
  const effectiveList = clampChatListWidth(listWidth, viewportWidth);
  const maxList = chatListMaxWidthFor(viewportWidth);
  const atMin = effectiveList <= CHAT_LIST_MIN_WIDTH;

  const commit = useCallback(
    (dx: number) => {
      const next = applyChatListDrag(
        { chatListWidth: startRef.current.chatListWidth, panelWidth: startRef.current.panelWidth },
        dx,
        viewportWidth,
      );
      onChange(next);
    },
    [onChange, viewportWidth],
  );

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
    (e: React.PointerEvent) => {
      if (e.button !== 0) return;
      // preventDefault：不把输入框的焦点抢走、也不起选区
      // stopPropagation：这一下到不了面板级拖拽/侧栏点击
      e.preventDefault();
      e.stopPropagation();
      if (draggingRef.current) return;
      draggingRef.current = true;
      setDragging(true);
      startRef.current = { x: e.clientX, panelWidth: effectivePanel, chatListWidth: effectiveList };
      document.documentElement.classList.add('ds-resizing');
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'ew-resize';
      /* rAF 合并（2026-12-18 性能修复）：mousemove 在高回报率鼠标下远超
         刷新率，逐事件 commit 会让整个助手面板整树重渲染排队。合并到每帧
         一次，松手时用最后坐标补提交，不丢终点。 */
      let raf: number | null = null;
      let lastClientX = e.clientX;
      const startList = startRef.current.chatListWidth;
      const startPanel = startRef.current.panelWidth;
      const onKey = (ev: KeyboardEvent) => {
        if (ev.key !== 'Escape') return;
        ev.preventDefault(); ev.stopImmediatePropagation();
        if (raf !== null) { cancelAnimationFrame(raf); raf = null; }
        onChange({ chatListWidth: startList, panelWidth: startPanel });
        endDrag();
      };
      const onMove = (ev: PointerEvent) => {
        if (!draggingRef.current) return;
        lastClientX = ev.clientX;
        if (raf !== null) return;
        raf = requestAnimationFrame(() => {
          raf = null;
          // 向左为正：左拖 → dx > 0 → 列表/面板同时 +dx
          commit(startRef.current.x - lastClientX);
        });
      };
      const onUp = (ev: PointerEvent) => {
        if (raf !== null) { cancelAnimationFrame(raf); raf = null; }
        // mouseup 坐标缺失/为 0 而最后 move 不为 0 时用最后 move 坐标（合成事件兜底）
        const finalX = ev.clientX === 0 && lastClientX !== 0 ? lastClientX : ev.clientX;
        commit(startRef.current.x - finalX);
        endDrag();
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('mousemove', onMove as unknown as EventListener);
      window.addEventListener('mouseup', onUp as unknown as EventListener);
      window.addEventListener('pointercancel', onUp);
      window.addEventListener('keydown', onKey, true);
      cleanupRef.current = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('mousemove', onMove as unknown as EventListener);
        window.removeEventListener('mouseup', onUp as unknown as EventListener);
        window.removeEventListener('pointercancel', onUp);
        window.removeEventListener('keydown', onKey, true);
      };
    },
    [commit, effectiveList, effectivePanel, endDrag, onChange],
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        // ← 变宽 16、→ 变窄 16（与拖拽同一段数学）
        const dx = e.key === 'ArrowLeft' ? CHAT_LIST_KEYBOARD_STEP : -CHAT_LIST_KEYBOARD_STEP;
        const next = applyChatListDrag(
          { chatListWidth: effectiveList, panelWidth: effectivePanel },
          dx,
          viewportWidth,
        );
        onChange(next);
      } else if (e.key === 'Home') {
        e.preventDefault();
        onReset();
      }
    },
    [effectiveList, effectivePanel, onChange, onReset, viewportWidth],
  );

  useEffect(() => () => endDrag(), [endDrag]);

  const accent = 'var(--ds-accent)';
  // T-246：手把与「收起」的取色改成令牌（浅/暗各一档；为什么成对见 tokens/alias.css 的 T-246 段）
  const handleHoverBg = isDark ? 'var(--ds-chat-list-handle-hover-bg-dark)' : 'var(--ds-chat-list-handle-hover-bg)';
  const handleFocusBg = isDark ? 'var(--ds-chat-list-handle-focus-bg-dark)' : 'var(--ds-chat-list-handle-focus-bg)';
  const collapseBg = isDark ? 'var(--ds-chat-list-collapse-bg-dark)' : 'var(--ds-chat-list-collapse-bg)';
  const collapseBorder = isDark ? 'var(--ds-chat-list-collapse-border-dark)' : 'var(--ds-chat-list-collapse-border)';

  return (
    <div
      data-testid="chat-list-resize-handle-wrap"
      style={{
        position: 'absolute',
        // 列表左外沿 === 面板左边界；-3 让 6px 的命中区跨在边界上
        left: -3,
        top: 0,
        bottom: 0,
        width: 6,
        // T-246：档位从 tokens/layers.ts 取（原先是裸数字 4）。
        // 面板展开时面板级把手不渲染（GlobalAIAssistant.tsx「同一位置只许有一个把手」），
        // 所以这里抬到 panel 档不会把面板级把手的手感抢过来。
        zIndex: DS_Z.panel,
      }}
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={CHAT_LIST_RESIZE_LABEL}
        title={CHAT_LIST_RESIZE_LABEL}
        aria-valuenow={effectiveList}
        aria-valuemin={CHAT_LIST_MIN_WIDTH}
        aria-valuemax={maxList}
        tabIndex={0}
        data-testid="chat-list-resize-handle"
        data-dragging={dragging ? '1' : '0'}
        onPointerDown={handleMouseDown}
        onMouseDown={handleMouseDown as unknown as React.MouseEventHandler}
        onKeyDown={handleKeyDown}
        onDoubleClick={(e) => { e.preventDefault(); onReset(); }}
        style={{
          position: 'absolute',
          inset: 0,
          cursor: 'ew-resize',
          touchAction: 'none',
          background: dragging ? accent + '55' : 'transparent',
          transition: dragging ? 'none' : 'background 0.15s ease',
          outline: 'none',
        }}
        onMouseEnter={(e) => { if (!dragging) e.currentTarget.style.background = handleHoverBg; }}
        onMouseLeave={(e) => { if (!dragging) e.currentTarget.style.background = 'transparent'; }}
        onFocus={(e) => { e.currentTarget.style.background = handleFocusBg; }}
        onBlur={(e) => { e.currentTarget.style.background = 'transparent'; }}
      />
      {atMin && (
        <button
          type="button"
          data-testid="chat-list-collapse-btn"
          onClick={onCollapse}
          title={CHAT_LIST_COLLAPSE_LABEL}
          aria-label={CHAT_LIST_COLLAPSE_LABEL}
          style={{
            position: 'absolute',
            bottom: 6,
            left: 10,
            // 这颗按钮是上面那个把手盒子的子节点（父级已建层叠上下文），
            // 只要不低于把手条带就在它之上；沿用同一档，不为面板内局部层另立档位。
            zIndex: DS_Z.panel,
            whiteSpace: 'nowrap',
            border: '1px solid ' + collapseBorder,
            borderRadius: 6,
            background: collapseBg,
            color: 'var(--ds-text-secondary)',
            cursor: 'pointer',
            fontSize: 11.5,
            padding: '3px 8px',
            boxShadow: '0 1px 4px var(--ds-chat-list-collapse-shadow)',
          }}
        >
          {CHAT_LIST_COLLAPSE_LABEL}
        </button>
      )}
    </div>
  );
};

export default ChatListResizeHandle;
