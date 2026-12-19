import { describe, expect, it } from 'vitest';
import { gatewayCallSummary, isRawStepSummary } from '../chat-renderer';

describe('step summary humanize', () => {
  it('raw argument summaries are rejected', () => {
    expect(isRawStepSummary("arguments={'book_title': '全民领主'}")).toBe(true);
    expect(isRawStepSummary('name=deconstruct')).toBe(true);
    expect(isRawStepSummary('fusion read_fusion_source_chapter search_fusion_source')).toBe(true);
    expect(isRawStepSummary('已读取 12 个章节')).toBe(false);
    expect(isRawStepSummary(undefined)).toBe(true);
  });

  it('gateway call summary shows book title, not raw params', () => {
    expect(gatewayCallSummary({
      name: 'read_fusion_source_chapter',
      arguments: { book_title: '全民领主：抽到人族' },
    })).toContain('《全民领主：抽到人族》');
    expect(gatewayCallSummary({ name: 'deconstruct' })).toBe('deconstruct');
    expect(gatewayCallSummary(undefined)).toBe('');
  });
});
