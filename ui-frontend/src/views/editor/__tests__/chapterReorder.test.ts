import { describe, it, expect } from 'vitest';
import { reorderChapterKeys } from '../chapterReorder';

const base = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '10'];

describe('章节拖拽落点（批3：向下拖错位一格）', () => {
  it('向下拖到目标之后：落点与放手位置一致，不多走一格', () => {
    expect(reorderChapterKeys(base, '2', '5', 1)).toEqual(
      ['1', '3', '4', '5', '2', '6', '7', '8', '9', '10']);
  });
  it('向下拖到目标之前', () => {
    expect(reorderChapterKeys(base, '2', '5', -1)).toEqual(
      ['1', '3', '4', '2', '5', '6', '7', '8', '9', '10']);
  });
  it('向上拖到目标之前/之后保持正确', () => {
    expect(reorderChapterKeys(base, '8', '3', -1)).toEqual(
      ['1', '2', '8', '3', '4', '5', '6', '7', '9', '10']);
    expect(reorderChapterKeys(base, '8', '3', 1)).toEqual(
      ['1', '2', '3', '8', '4', '5', '6', '7', '9', '10']);
  });
  it('拖到相邻章、首尾互换', () => {
    expect(reorderChapterKeys(base, '1', '2', 1)?.slice(0, 3)).toEqual(['2', '1', '3']);
    expect(reorderChapterKeys(base, '10', '1', -1)?.slice(0, 3)).toEqual(['10', '1', '2']);
    expect(reorderChapterKeys(base, '1', '10', 1)?.slice(-3)).toEqual(['9', '10', '1']);
  });
  it('原地/不存在返回 null，不乱动顺序', () => {
    expect(reorderChapterKeys(base, '3', '3', 1)).toBeNull();
    expect(reorderChapterKeys(base, 'x', '3', 1)).toBeNull();
  });
});
