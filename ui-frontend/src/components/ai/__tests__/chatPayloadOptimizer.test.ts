import { describe, expect, it } from 'vitest';
import {
  ATTACHMENT_INLINE_MAX_CHARS,
  ATTACHMENT_INLINE_TOTAL_MAX_CHARS,
  HISTORY_OLD_MESSAGE_MAX_CHARS,
  shouldOffloadAttachment,
  slimHistoryEntry,
  slimHistoryMessageContent,
} from '../chatPayloadOptimizer';

describe('chatPayloadOptimizer', () => {
  it('大附件按单文件 3 万字 / 合计 5 万字触发无损托管，不再硬截断', () => {
    expect(shouldOffloadAttachment(10_000, ATTACHMENT_INLINE_TOTAL_MAX_CHARS)).toBe(false);
    expect(shouldOffloadAttachment(ATTACHMENT_INLINE_MAX_CHARS + 1, ATTACHMENT_INLINE_TOTAL_MAX_CHARS)).toBe(true);
    expect(shouldOffloadAttachment(25_000, 20_000)).toBe(true);
  });

  it('早期超长历史消息自动折叠中间内容，保留头尾与原长提示', () => {
    const shortMsg = '普通短消息';
    expect(slimHistoryMessageContent(shortMsg)).toBe(shortMsg);

    const longMsg = '开头核心指令' + '正'.repeat(10_000) + '结尾关键要求';
    const slimmed = slimHistoryMessageContent(longMsg);
    expect(slimmed.length).toBeLessThan(HISTORY_OLD_MESSAGE_MAX_CHARS + 200);
    expect(slimmed).toContain('开头核心指令');
    expect(slimmed).toContain('结尾关键要求');
    expect(slimmed).toContain('已自动折叠');
  });

  it('最近 4 条消息（2 轮对话）保持 100% 原文，更早轮次才折叠', () => {
    const longMsg = 'A'.repeat(6000);
    // total = 6: indices 2,3,4,5 are last 4 (kept intact); indices 0,1 are older (slimmed)
    expect(slimHistoryEntry(longMsg, 5, 6)).toBe(longMsg);
    expect(slimHistoryEntry(longMsg, 2, 6)).toBe(longMsg);
    expect(slimHistoryEntry(longMsg, 1, 6).length).toBeLessThan(3000);
    expect(slimHistoryEntry(longMsg, 0, 6).length).toBeLessThan(3000);
  });
});
