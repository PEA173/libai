import React, { useState, useRef, useCallback, useEffect } from 'react';
import {
  AI_CHAT_LIST_WIDTH,
  AI_PANEL_DEFAULT_WIDTH,
} from '@/stores/useGlobalAIAssistantStore';

export interface UseAssistantPanelResizeProps {
  panelWidth: number;
  setPanelWidth: (width: number) => void;
  setChatListAndPanelWidth: (chatListWidth: number, panelWidth: number) => void;
}

export function useAssistantPanelResize({
  panelWidth,
  setPanelWidth,
  setChatListAndPanelWidth,
}: UseAssistantPanelResizeProps) {
  const [isResizingPanel, setIsResizingPanel] = useState(false);
  const rafPanelRef = useRef<number | null>(null);

  /** 双击把手 = 复位默认宽（列表回一列默认宽，面板跟着回默认总宽） */
  const handleChatListReset = useCallback(() => {
    setChatListAndPanelWidth(AI_CHAT_LIST_WIDTH, AI_PANEL_DEFAULT_WIDTH);
  }, [setChatListAndPanelWidth]);

  const handlePanelResizeStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      const startX = e.clientX;
      const startWidth = panelWidth;
      setIsResizingPanel(true);
      document.documentElement.classList.add('ds-resizing');

      let lastDelta = 0;
      const onMove = (ev: MouseEvent) => {
        lastDelta = startX - ev.clientX;
        if (rafPanelRef.current) return; // 本帧已排队，只更新终点
        rafPanelRef.current = requestAnimationFrame(() => {
          rafPanelRef.current = null;
          setPanelWidth(startWidth + lastDelta);
        });
      };

      const onUp = (ev: MouseEvent) => {
        // 松手补提交最后坐标，rAF 里排队的中间值不丢终点
        setPanelWidth(startWidth + (startX - ev.clientX));
        setIsResizingPanel(false);
        document.documentElement.classList.remove('ds-resizing');
        document.body.style.userSelect = '';
        document.body.style.cursor = '';
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        if (rafPanelRef.current) {
          cancelAnimationFrame(rafPanelRef.current);
          rafPanelRef.current = null;
        }
      };

      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'ew-resize';
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    },
    [panelWidth, setPanelWidth]
  );

  useEffect(() => {
    return () => {
      if (rafPanelRef.current) cancelAnimationFrame(rafPanelRef.current);
    };
  }, []);

  return {
    isResizingPanel,
    handleChatListReset,
    handlePanelResizeStart,
  };
}
