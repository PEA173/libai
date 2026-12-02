/**
 * mentionCount / mentionUnit —— 着墨口径回归（对应审计断言 C：mentions 实为分段命中数）。
 *
 * - 新记录有 text_mentions（正文 str.count 词频真值）→ 报「次」；
 * - 旧记录缺字段 → 退回 mentions，但单位必须是「段」，不许把命中段数读成着墨次数；
 * - 双键兼容 text_mentions / textMentions（cov 两条到达路径）。
 */
import { describe, it, expect } from 'vitest';
import { mentionCount, mentionUnit } from '../deconAssets';

describe('mentionCount / mentionUnit 着墨口径', () => {
  it('有词频字段时用真值、单位「次」', () => {
    const e = { mentions: 8, text_mentions: 6400 };
    expect(mentionCount(e)).toBe(6400);
    expect(mentionUnit(e)).toBe('次');
  });

  it('旧记录缺词频字段 → 退回命中段数、单位必须是「段」', () => {
    const e = { mentions: 8 };
    expect(mentionCount(e)).toBe(8);
    expect(mentionUnit(e)).toBe('段'); // 「8 段」不许显示成「8 次」
  });

  it('camelCase 键 textMentions 同样识别', () => {
    const e = { mentions: 3, textMentions: 42 };
    expect(mentionCount(e)).toBe(42);
    expect(mentionUnit(e)).toBe('次');
  });

  it('snake 与 camel 同时存在时 snake 优先（与后端字段直读一致）', () => {
    const e = { text_mentions: 10, textMentions: 99 };
    expect(mentionCount(e)).toBe(10);
  });

  it('两个字段都没有 → 0/段（不崩溃）', () => {
    expect(mentionCount({})).toBe(0);
    expect(mentionUnit({})).toBe('段');
    expect(mentionCount({ mentions: 0 })).toBe(0);
  });
});
