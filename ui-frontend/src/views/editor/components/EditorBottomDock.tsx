import React, { useMemo } from 'react';
import { Modal, Space } from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';

export const EDITOR_BOTTOM_DOCK_HOST_ID = 'editor-bottom-dock-host';

export interface EditorBottomDockProps {
  open: boolean;
  onClose: () => void;
  title?: React.ReactNode;
  extra?: React.ReactNode;
  children: React.ReactNode;
  /** 保留兼容属性（居中弹窗模式自适应高度） */
  defaultHeight?: number;
  /** 弹窗宽度（px），按内容类型自动匹配 720~920 */
  width?: number;
  /** 面板主体内边距，默认 16 */
  bodyPadding?: number | string;
  /** 可选自定义主体样式 */
  bodyStyle?: React.CSSProperties;
  /** 可选测试标识 */
  dockId?: string;
}

const WIDE_DOCK_IDS = new Set([
  'chapter-snapshot',
  'three-tier-outline',
  'world-timeline',
  'm2-control',
]);

/**
 * 编辑器工具统一居中弹窗容器（改法 1）：
 * - 100% 释放正文编辑高度，不再切扁正文区；
 * - 接入 panelWidth 视口约束与 DS_Z.modal 层级规范，柔和圆角、Esc 关闭。
 */
export const EditorBottomDock: React.FC<EditorBottomDockProps> = ({
  open,
  onClose,
  title,
  extra,
  children,
  width,
  bodyPadding = 16,
  bodyStyle,
  dockId,
}) => {
  const modalW = useMemo(() => {
    if (width) return width;
    if (dockId && WIDE_DOCK_IDS.has(dockId)) return 900;
    return 760;
  }, [width, dockId]);

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      destroyOnClose
      width={panelWidth(modalW)}
      zIndex={DS_Z.modal}
      title={
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            paddingRight: 28,
            minHeight: 28,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            {title}
          </div>
          {extra ? <Space size={6} style={{ flexShrink: 0 }}>{extra}</Space> : null}
        </div>
      }
      styles={{
        header: {
          borderBottom: '1px solid var(--ds-border)',
          paddingBottom: 12,
          marginBottom: 0,
        },
        body: {
          padding: bodyPadding,
          maxHeight: '76vh',
          overflowY: 'auto',
          overflowX: 'hidden',
          background: 'var(--ds-surface)',
          ...bodyStyle,
        },
      }}
    >
      <div data-testid="editor-tool-modal" data-dock-id={dockId}>
        {children}
      </div>
    </Modal>
  );
};

export default EditorBottomDock;
