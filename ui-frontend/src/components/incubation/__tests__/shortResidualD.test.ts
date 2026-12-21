// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { cleanStageFields, SHORT_FIELD_LABELS } from '../StageAiGenerateButton';
import { SHORT_SECTIONS } from '../OutlinePanel';

describe('D 短篇残留：采纳清洗与短篇格名', () => {
  it('原始 JSON 污染逐格抢救，不写进付费卡点格', () => {
    const { cleaned, dropped } = cleanStageFields({
      main_goal: 'JSON 合法。直接输出结果：{"starting_point":"第1节直入冲突","core_conflict":"净身出户之争","main_goal":"截断',
    });
    expect(cleaned.starting_point).toBe('第1节直入冲突');
    expect(cleaned.core_conflict).toBe('净身出户之争');
    expect(Object.values(cleaned).join('')).not.toContain('starting_point');
    expect(dropped).toEqual([]);
  });
  it('救不回的 JSON 残片丢弃并报出', () => {
    const { cleaned, dropped } = cleanStageFields({ main_goal: '{"main_goal":"截断' });
    expect(cleaned).toEqual({});
    expect(dropped).toEqual(['main_goal']);
  });
  it('短篇大纲格名与表单一致（5 格）', () => {
    for (const s of SHORT_SECTIONS) {
      expect(SHORT_FIELD_LABELS.outline[s.key]).toBe(s.label.replace('（1 / 2 / 3…）', ''));
    }
  });
});
