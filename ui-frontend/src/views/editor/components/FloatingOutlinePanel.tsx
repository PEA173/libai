import React from 'react';
import type { ThemeColors } from '../editorTypes';
import OutlineManagementPanel from '../OutlineManagementPanel';
import { DS_Z } from '../../../design-system/tokens/layers';

export interface FloatingOutlinePanelProps {
  outlineOpen: boolean;
  outlineDocked: boolean;
  outlinePanelRef: React.RefObject<HTMLDivElement | null>;
  handleOutlineDragStart: (e: React.MouseEvent) => void;
  handleOutlineResizeStart: (e: React.MouseEvent) => void;
  outlineFreePos: { x: number; y: number; w: number; h: number } | null;
  outlinePosition: 'left' | 'right';
  workbenchWidth: number;
  theme: ThemeColors;
  isDark: boolean;
  activeNovelId: string;
  setOutlineOpen: (open: boolean) => void;
  handleOutlineDock: () => void;
  onWriteWithOutline: (item: { title: string; content: string }) => void;
  /** 左栏资料树受控 Tab/视图/新建信号（与停靠面板共用同一份状态） */
  outlineActiveTab?: string;
  onOutlineActiveTabChange?: (tab: string) => void;
  outlineViewMode?: 'card' | 'markdown' | 'canvas';
  onOutlineViewModeChange?: (mode: 'card' | 'markdown' | 'canvas') => void;
  outlineCreateSignal?: number;
  onOutlineCreateHandled?: () => void;
}

export const FloatingOutlinePanel: React.FC<FloatingOutlinePanelProps> = ({
  outlineOpen,
  outlineDocked,
  outlinePanelRef,
  handleOutlineDragStart,
  handleOutlineResizeStart,
  outlineFreePos,
  outlinePosition,
  workbenchWidth,
  theme,
  isDark,
  activeNovelId,
  setOutlineOpen,
  handleOutlineDock,
  onWriteWithOutline,
  outlineActiveTab,
  onOutlineActiveTabChange,
  outlineViewMode,
  onOutlineViewModeChange,
  outlineCreateSignal,
  onOutlineCreateHandled,
}) => {
  if (!outlineOpen || outlineDocked) {
    return null;
  }

  return (
    <div
      data-testid="outline-float-panel"
      ref={outlinePanelRef}
      onMouseDown={handleOutlineDragStart}
      style={{
        position: 'absolute',
        zIndex: DS_Z.panel,
        ...(outlineFreePos
          ? { left: outlineFreePos.x, top: outlineFreePos.y, width: outlineFreePos.w, height: outlineFreePos.h }
          : {
              width: '30%',
              top: 108,
              bottom: 0,
              ...(outlinePosition === 'left' ? { left: 12 } : { right: workbenchWidth + 12 }),
            }),
        background: theme.cardBg,
        border: `1px solid ${theme.border}`,
        borderRadius: 12,
        boxShadow: 'var(--ds-shadow-modal)',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      <OutlineManagementPanel
        novelId={String(activeNovelId)}
        theme={theme}
        isDark={isDark}
        onClose={() => setOutlineOpen(false)}
        onDock={handleOutlineDock}
        onWriteWithOutline={onWriteWithOutline}
        activeTab={outlineActiveTab}
        onActiveTabChange={onOutlineActiveTabChange}
        viewMode={outlineViewMode}
        onViewModeChange={onOutlineViewModeChange}
        createRequestSignal={outlineCreateSignal}
        onCreateRequestHandled={onOutlineCreateHandled}
      />
      {/* 右下角拖拽缩放手柄 */}
      <div
        data-resize-handle
        onMouseDown={handleOutlineResizeStart}
        style={{
          position: 'absolute',
          right: 0,
          bottom: 0,
          width: 16,
          height: 16,
          cursor: 'nwse-resize',
          zIndex: DS_Z.inPanel,
        }}
      >
        <div
          style={{
            position: 'absolute',
            right: 3,
            bottom: 3,
            width: 8,
            height: 8,
            borderRight: `2px solid ${theme.textTertiary}`,
            borderBottom: `2px solid ${theme.textTertiary}`,
            borderBottomRightRadius: 2,
            opacity: 0.5,
          }}
        />
      </div>
    </div>
  );
};

export default FloatingOutlinePanel;
