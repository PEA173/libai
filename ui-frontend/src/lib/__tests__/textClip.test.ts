/**
 * clipWithEllipsis —— P1 输出卫生：前端截断唯一实现（与后端 _clip_text 同规则）。
 *
 * 审计实锤：deconDimensions/SourceStagePanel 的 storyline 摘要 `slice(0,120)`
 * 无省略号 → 半截句混进摘要且截断不可感知。回归锚点：
 * - 句边界回退（切在句末标点/换行，不切半句）
 * - 截断必带「…」，未超限不加噪点
 */
import { describe, it, expect } from 'vitest';
import { clipWithEllipsis } from '../textClip';

describe('clipWithEllipsis', () => {
  it('未超限原样返回，不加省略号', () => {
    expect(clipWithEllipsis('苏烬推开门。', 120)).toBe('苏烬推开门。');
    expect(clipWithEllipsis('x'.repeat(120), 120)).toBe('x'.repeat(120));
  });

  it('超限切在句边界，省略号前是完整句末标点', () => {
    const long = '第1句事件推进。'.repeat(40); // 440 字 > 120
    const out = clipWithEllipsis(long, 120);
    expect(out.length).toBeLessThanOrEqual(121);
    expect(out.endsWith('…')).toBe(true);
    expect(out.slice(0, -1).endsWith('。')).toBe(true); // 非半截句
    expect(out).not.toBe(long.slice(0, 120)); // 确实不是硬切
  });

  it('无标点时硬切 + 省略号（长度 = limit + 1）', () => {
    const out = clipWithEllipsis('无标点'.repeat(300), 120);
    expect(out).toBe('无标点'.repeat(300).slice(0, 120) + '…');
    expect(out.length).toBe(121);
  });

  it('切在换行上时清理尾部换行', () => {
    expect(clipWithEllipsis('句子甲。\n后面还有一段', 4)).toBe('句子甲。…');
  });

  it('空值与非字符串安全', () => {
    expect(clipWithEllipsis(null, 120)).toBe('');
    expect(clipWithEllipsis(undefined, 120)).toBe('');
    expect(clipWithEllipsis(12345, 3)).toBe('123…');
  });
});
