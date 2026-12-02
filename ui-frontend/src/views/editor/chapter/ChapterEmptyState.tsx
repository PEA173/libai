import React from 'react';
import { Button } from 'antd';
import { FileTextOutlined, PlusOutlined } from '@ant-design/icons';
import type { ThemeColors } from '../editorTypes';

interface ChapterEmptyStateProps {
  theme: ThemeColors;
  onAddChapter: () => void;
}

export const ChapterEmptyState: React.FC<ChapterEmptyStateProps> = React.memo(({
  theme,
  onAddChapter,
}) => {
  return (
    <div
      style={{
        textAlign: 'center',
        padding: '80px 20px',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
      }}
    >
      <FileTextOutlined style={{ fontSize: 44, color: theme.textTertiary, marginBottom: 16 }} />
      <div style={{ fontSize: 16, fontWeight: 500, color: theme.textPrimary, marginBottom: 8 }}>
        当前作品暂无章节
      </div>
      <div style={{ fontSize: 13, color: theme.textSecondary, marginBottom: 24, maxWidth: 360 }}>
        立即创建第一章，开启你的小说创作之旅
      </div>
      <Button
        type="primary"
        icon={<PlusOutlined />}
        size="large"
        onClick={onAddChapter}
        style={{
          borderRadius: 8,
          height: 40,
          padding: '0 24px',
          fontWeight: 500,
        }}
      >
        创建第一章
      </Button>
    </div>
  );
});

ChapterEmptyState.displayName = 'ChapterEmptyState';
