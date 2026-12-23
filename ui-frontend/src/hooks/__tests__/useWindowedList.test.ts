// @vitest-environment jsdom
/** 帧率第二轮：窗口化范围纯函数——书架/排行榜虚拟化共用，逐条钉语义。 */
import { describe, it, expect } from 'vitest';
import { computeWindowRange } from '../useWindowedList';

describe('computeWindowRange', () => {
  const heights = Array.from({ length: 20 }, () => 100); // 总高 2000

  it('顶部可见 0-1000 + overscan 700 只渲染前 17 行', () => {
    const r = computeWindowRange(heights, 0, 1000, 700);
    expect(r).toMatchObject({ start: 0, end: 17, topSpacer: 0, bottomSpacer: 300, total: 2000 });
  });

  it('滚到中部窗口跟随，占位合计等于总高', () => {
    const r = computeWindowRange(heights, 1000, 2000, 200);
    expect(r.start).toBe(8);
    expect(r.end).toBe(20);
    expect(r.topSpacer + (r.end - r.start) * 100 + r.bottomSpacer).toBe(r.total);
  });

  it('列表在视口下方（visibleTop 为负）不渲染屏外行', () => {
    const r = computeWindowRange(heights, -3000, -2000, 700);
    expect(r.start).toBe(0);
    expect(r.end).toBe(1); // 至少一行，防空白
  });

  it('滚过底部钳到最后一行', () => {
    const r = computeWindowRange(heights, 5000, 6000, 700);
    expect(r.start).toBe(19);
    expect(r.end).toBe(20);
    expect(r.bottomSpacer).toBe(0);
  });

  it('空列表与变高行', () => {
    expect(computeWindowRange([], 0, 1000, 700).total).toBe(0);
    const r = computeWindowRange([50, 200, 50], 60, 240, 0);
    expect(r).toMatchObject({ start: 1, end: 2, topSpacer: 50, bottomSpacer: 50, total: 300 });
  });
});
