import React, { useEffect } from 'react';
import { Button, Space } from 'antd';
import { ArrowLeftOutlined } from '@ant-design/icons';

export interface InlineSplitPanelProps {
  /** 是否切换到详情视图 */
  detailOpen: boolean;
  /** 详情页标题 */
  detailTitle?: React.ReactNode;
  /** 详情页标题右侧操作区 */
  detailExtra?: React.ReactNode;
  /** 返回列表回调 */
  onCloseDetail: () => void;
  /** 详情页主体内容 */
  detailContent: React.ReactNode;
  /** 保留兼容属性（页内整页切换模式下占满主区） */
  detailWidth?: string;
  /** 列表页主内容 */
  children: React.ReactNode;
  /** 可选容器样式 */
  style?: React.CSSProperties;
  /** 可选测试标识 */
  testId?: string;
}

/**
 * 页内整页切换容器（改法 1 · 列表页 ↔ 详情页）：
 * - 未打开详情时 100% 宽度展示列表，避免三栏挤压截断；
 * - 打开详情后原地占满主区，顶部提供「← 返回列表」导航，支持 Esc 返回，零浮层零遮罩。
 */
export const InlineSplitPanel: React.FC<InlineSplitPanelProps> = ({
  detailOpen,
  detailTitle,
  detailExtra,
  onCloseDetail,
  detailContent,
  children,
  style,
  testId,
}) => {
  useEffect(() => {
    if (!detailOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseDetail();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [detailOpen, onCloseDetail]);

  if (!detailOpen) {
    return <>{children}</>;
  }

  return (
    <section
      data-testid={testId || 'inline-detail-page'}
      style={{
        width: '100%',
        background: 'var(--ds-surface-elevated, var(--ds-surface))',
        border: '1px solid var(--ds-border)',
        borderRadius: 12,
        boxShadow: 'var(--ds-shadow-sm)',
        overflow: 'hidden',
        ...style,
      }}
    >
      {/* 顶部返回导航栏 */}
      <div
        data-testid="inline-detail-header"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          padding: '12px 18px',
          background: 'var(--ds-surface-subtle, var(--ds-surface))',
          borderBottom: '1px solid var(--ds-border)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
          <Button
            size="small"
            icon={<ArrowLeftOutlined />}
            onClick={onCloseDetail}
            data-testid="inline-detail-back"
          >
            返回列表
          </Button>
          <div
            style={{
              fontWeight: 600,
              fontSize: 15,
              color: 'var(--ds-text-primary)',
              minWidth: 0,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {detailTitle}
          </div>
        </div>
        {detailExtra ? <Space size={6} style={{ flexShrink: 0 }}>{detailExtra}</Space> : null}
      </div>

      {/* 宽敞详情正文区 */}
      <div
        data-testid="inline-split-detail"
        style={{
          padding: '18px 22px',
          background: 'var(--ds-surface)',
        }}
      >
        {detailContent}
      </div>
    </section>
  );
};

export default InlineSplitPanel;
