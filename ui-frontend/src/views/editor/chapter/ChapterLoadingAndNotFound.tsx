import React from 'react';
import { Skeleton, Divider, Result, Button } from 'antd';
import type { ThemeColors } from '../editorTypes';

export interface ChapterEditorSkeletonProps {
  theme: ThemeColors;
}

export const ChapterEditorSkeleton: React.FC<ChapterEditorSkeletonProps> = ({ theme }) => {
  return (
    <div
      style={{
        display: 'flex',
        height: '100%',
        background: theme.bg,
        borderRadius: 8,
        overflow: 'hidden',
      }}
    >
      {/* 左侧骨架 */}
      <div
        style={{
          width: 280,
          minWidth: 280,
          height: '100%',
          borderRight: `1px solid ${theme.border}`,
          padding: 16,
          background: theme.cardBg,
        }}
      >
        <Skeleton active title={false} paragraph={{ rows: 3, width: ['100%', '90%', '80%'] }} />
        <Divider style={{ borderColor: theme.border, margin: '16px 0' }} />
        <Skeleton
          active
          title={false}
          paragraph={{ rows: 8, width: ['100%', '95%', '90%', '85%', '100%', '95%', '90%', '85%'] }}
        />
      </div>
      {/* 中央骨架 */}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: '24px 48px' }}>
        <Skeleton active title={{ width: '60%' }} paragraph={{ rows: 0 }} style={{ marginBottom: 24 }} />
        <Skeleton
          active
          title={false}
          paragraph={{
            rows: 12,
            width: ['100%', '98%', '96%', '94%', '100%', '98%', '96%', '94%', '100%', '98%', '96%', '94%'],
          }}
        />
      </div>
      {/* 右侧骨架 */}
      <div
        style={{
          width: 360,
          minWidth: 360,
          height: '100%',
          borderLeft: `1px solid ${theme.border}`,
          padding: 16,
          background: theme.cardBg,
        }}
      >
        <Skeleton active title={{ width: '40%' }} paragraph={{ rows: 0 }} style={{ marginBottom: 16 }} />
        <Skeleton
          active
          title={false}
          paragraph={{ rows: 6, width: ['100%', '90%', '80%', '100%', '90%', '80%'] }}
        />
      </div>
    </div>
  );
};

export interface ChapterNotFoundProps {
  novelId: string | undefined;
  theme: ThemeColors;
  onNavigateHome: () => void;
}

export const ChapterNotFound: React.FC<ChapterNotFoundProps> = ({ novelId, theme, onNavigateHome }) => {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        background: theme.bg,
        padding: 24,
      }}
    >
      <Result
        status="404"
        title="作品未找到"
        subTitle={`作品 ID (${novelId}) 不存在或已被删除，请返回书架重新选择`}
        extra={
          <Button type="primary" onClick={onNavigateHome}>
            返回书架
          </Button>
        }
      />
    </div>
  );
};
