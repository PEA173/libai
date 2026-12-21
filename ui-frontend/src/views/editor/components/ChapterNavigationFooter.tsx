import React from 'react';
import { Button } from 'antd';
import { LeftOutlined, RightOutlined, PlusOutlined } from '@ant-design/icons';
import type { ThemeColors } from '../editorTypes';

/** 页脚章名与目录同口径：「第{位置}章 + 纯章名」。
 * 原始标题可能内嵌旧章号（插章/删章后未改名，如排第 2 的章题为「第一章 雨夜车站」），
 * 直接显示会与目录「第2章 雨夜车站」对不上、看似章号错位。剥掉内嵌序号，按位置重编。 */
export function chapterNavLabel(position: number, title?: string): string {
  const plain = (title || '')
    .replace(/^第\s*[\d一二三四五六七八九十百千零两]+\s*[章话卷]\s*/i, '')
    .replace(/^chapter\s*\d+\s*/i, '')
    .trim();
  return plain ? `第${position}章 ${plain}` : `第${position}章`;
}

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
          上一章：{chapterNavLabel(currentChapterIndex - 1, chapterList[currentChapterIndex - 2]?.title)}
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
          下一章：{chapterNavLabel(currentChapterIndex + 1, chapterList[currentChapterIndex]?.title)} <RightOutlined />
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
