/* ========================================
 * HighlightMatch — 搜索命中的唯一渲染件（T-474）
 *
 * 为什么放进 design-system：命令面板与 / 菜单都要高亮命中字符，
 * 三处各写一遍 <mark> 就会出现三种底色、三种圆角、三种边界处理。
 * 这里只认「文本 + 区间」，区间由 utils/rankByName 算出，组件不自己匹配。
 *
 * 颜色走令牌（components.css 的 .ds-highlight-match），不写颜色字面量——
 * python verify_style.py 会拦新增硬编码颜色。
 * ======================================== */
import React from 'react';
import type { TextRange } from '../../utils/rankByName';

export interface HighlightMatchProps {
  /** 原始文本（区间下标属于这个字符串，大小写敏感地切） */
  text: string;
  /** 命中区间：start 含、end 不含；空 / 缺省即原样输出 */
  ranges?: readonly TextRange[];
  /** 外层 className，用于跟随所在行的字号与颜色 */
  className?: string;
  /** 高亮片段上额外的行内样式（只放排版，不放颜色） */
  markStyle?: React.CSSProperties;
}

/**
 * 把文本按区间切成「普通段 / 高亮段」。
 * 区间会先排序并合并：贪心匹配出来的相邻单字符区间不必产生 3 个 <mark>。
 */
export function splitByRanges(
  text: string,
  ranges: readonly TextRange[] | undefined,
): Array<{ text: string; hit: boolean }> {
  if (!ranges || ranges.length === 0) return [{ text, hit: false }];
  const sorted = [...ranges]
    .filter((range) => range.end > range.start && range.start < text.length)
    .sort((a, b) => a.start - b.start);
  const parts: Array<{ text: string; hit: boolean }> = [];
  let cursor = 0;
  for (const range of sorted) {
    const start = Math.max(range.start, cursor);
    const end = Math.min(range.end, text.length);
    if (end <= start) continue;
    if (start > cursor) parts.push({ text: text.slice(cursor, start), hit: false });
    parts.push({ text: text.slice(start, end), hit: true });
    cursor = end;
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), hit: false });
  return parts;
}

export function HighlightMatch({ text, ranges, className, markStyle }: HighlightMatchProps) {
  const parts = splitByRanges(text, ranges);
  if (parts.length === 1 && !parts[0].hit) {
    return <span className={className}>{text}</span>;
  }
  return (
    <span className={className}>
      {parts.map((part, index) =>
        part.hit ? (
          <mark key={index} className="ds-highlight-match" style={markStyle}>
            {part.text}
          </mark>
        ) : (
          <React.Fragment key={index}>{part.text}</React.Fragment>
        ),
      )}
    </span>
  );
}

export default HighlightMatch;
