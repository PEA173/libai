import React from 'react';
import { Button } from 'antd';
import { LeftOutlined, RightOutlined, PlusOutlined } from '@ant-design/icons';
import type { ThemeColors } from '../editorTypes';

export interface ChapterNavigationFooterProps {
  selectedChapter: string | null;
  chapterList: Array<{ key: string; title?: string }>;
  currentChapterIndex: number;
  handleSelectChapter: (keys: React.Key[]) => void;
  handleAddChapter: () => void;
  theme: ThemeColors;
}

export const ChapterNavigationFooter: React.FC<ChapterNavigationFooterProps> = ({
  selectedChapter,
  chapterList,
  currentChapterIndex,
  handleSelectChapter,
  handleAddChapter,
  theme,
}) => {
  if (!selectedChapter || chapterList.length === 0) {
    return null;
  }

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '20px 0 12px',
        marginTop: 24,
        borderTop: `1px dashed ${theme.border}`,
      }}
    >
      {currentChapterIndex > 1 ? (
        <Button
          size="small"
          type="text"
          icon={<LeftOutlined />}
          onClick={() => {
            const prevCh = chapterList[currentChapterIndex - 2];
            if (prevCh) handleSelectChapter([prevCh.key]);
          }}
          style={{ color: theme.textSecondary }}
        >
          上一章：{chapterList[currentChapterIndex - 2]?.title || '上一章'}
        </Button>
      ) : (
        <span style={{ fontSize: 12, color: theme.textTertiary }}>已经是第一章</span>
      )}

      <span style={{ fontSize: 12, color: theme.textTertiary }}>
        第 {currentChapterIndex} / {chapterList.length} 章
      </span>

      {currentChapterIndex < chapterList.length ? (
        <Button
          size="small"
          type="text"
          onClick={() => {
            const nextCh = chapterList[currentChapterIndex];
            if (nextCh) handleSelectChapter([nextCh.key]);
          }}
          style={{ color: theme.accent }}
        >
          下一章：{chapterList[currentChapterIndex]?.title || '下一章'} <RightOutlined />
        </Button>
      ) : (
        <Button
          size="small"
          type="dashed"
          icon={<PlusOutlined />}
          onClick={handleAddChapter}
          style={{ color: theme.accent, borderColor: theme.accent }}
        >
          写下一章
        </Button>
      )}
    </div>
  );
};

export default ChapterNavigationFooter;
