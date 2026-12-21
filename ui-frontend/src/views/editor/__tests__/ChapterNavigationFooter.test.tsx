// @vitest-environment jsdom
/** 边角批2-15：页脚上一/下一章章名须与目录同口径（第{位置}章+纯章名），
 * 原始标题内嵌旧章号时不得显示错位章号。 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ChapterNavigationFooter, { chapterNavLabel } from '../components/ChapterNavigationFooter';

const theme = {
  border: '#ddd', textSecondary: '#555', textTertiary: '#999', accent: '#06c',
} as never;

const list = [
  { key: '1', title: '第1章' },
  { key: '2', title: '第一章 雨夜车站' },
  { key: '3', title: '第3章 铜钥匙与十三下钟声' },
];

describe('ChapterNavigationFooter 章号', () => {
  it('chapterNavLabel 剥内嵌旧章号按位置重编', () => {
    expect(chapterNavLabel(2, '第一章 雨夜车站')).toBe('第2章 雨夜车站');
    expect(chapterNavLabel(1, '第3章 铜钥匙')).toBe('第1章 铜钥匙');
    expect(chapterNavLabel(4, '雾桥第5夜')).toBe('第4章 雾桥第5夜');
    expect(chapterNavLabel(2, '')).toBe('第2章');
    expect(chapterNavLabel(2, undefined)).toBe('第2章');
  });

  it('当前第一章时下一章显示第二章标题，点击跳第二章', () => {
    const onSelect = vi.fn();
    render(<ChapterNavigationFooter selectedChapter="1" chapterList={list}
      currentChapterIndex={1} handleSelectChapter={onSelect}
      handleAddChapter={() => {}} theme={theme} />);
    expect(screen.getByText(/下一章：第2章 雨夜车站/)).toBeTruthy();
    expect(screen.queryByText(/下一章：第一章/)).toBeNull();
    fireEvent.click(screen.getByText(/下一章：第2章 雨夜车站/));
    expect(onSelect).toHaveBeenCalledWith(['2']);
  });

  it('当前第二章时上一章/下一章位置正确', () => {
    render(<ChapterNavigationFooter selectedChapter="2" chapterList={list}
      currentChapterIndex={2} handleSelectChapter={() => {}}
      handleAddChapter={() => {}} theme={theme} />);
    expect(screen.getByText(/上一章：第1章/)).toBeTruthy();
    expect(screen.getByText(/下一章：第3章 铜钥匙与十三下钟声/)).toBeTruthy();
  });
});
