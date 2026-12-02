// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { formatDurationCn } from '../ContextBudgetBar';

/**
 * 会话统计时长格式（2026-10-20 用户要求补「模型用时/工具调用用时/TTFT」）
 * 用中文读法，和用户截图里的「1031分41秒」一致。
 */
describe('formatDurationCn 中文时长', () => {
  it('秒级与分级', () => {
    expect(formatDurationCn(51_300)).toBe('51秒');
    expect(formatDurationCn(90_000)).toBe('1分30秒');
  });

  it('小时级带小时/分/秒', () => {
    // 1031 分 41 秒 = 17 小时 11 分 41 秒
    expect(formatDurationCn((1031 * 60 + 41) * 1000)).toBe('17小时11分41秒');
  });

  it('不足 1 秒给毫秒，0 / 非法值给 0秒（不出现 NaN）', () => {
    expect(formatDurationCn(420)).toBe('420毫秒');
    expect(formatDurationCn(0)).toBe('0秒');
    expect(formatDurationCn(Number.NaN)).toBe('0秒');
    expect(formatDurationCn(-5)).toBe('0秒');
  });
});
