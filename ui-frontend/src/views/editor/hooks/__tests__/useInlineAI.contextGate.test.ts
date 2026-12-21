/**
 * P0-2 选区 AI 上下文口径：contextEnabled 关时只送选区本身，
 * 不塞本章前 2000 字 / 选区前 1500 字；开时才带，并给出标注文案。
 */
import { describe, expect, it } from 'vitest';
import { buildInlineContext } from '../useInlineAI';

const selected = '他推开门，雨声扑面而来。';
const preceding = '前文'.repeat(800);
const chapterHead = '章首'.repeat(1000);

describe('buildInlineContext (P0-2)', () => {
  it('关：只带选区，不带前文与章首，标注明示', () => {
    const ctx = buildInlineContext({ contextEnabled: false, selectedText: selected, precedingText: preceding, chapterHead });
    expect(ctx.contextBlock).toContain(selected);
    expect(ctx.contextBlock).not.toContain('前文前文');
    expect(ctx.chapterHeadForPrompt).toBe('');
    expect(ctx.precedingForPrompt).toBe('');
    expect(ctx.contextNote).toContain('仅带选区');
    expect(ctx.contextNote).toContain('正文前文未带入');
    expect(ctx.contextNote).toContain('非正文上下文');
  });

  it('开：带前文与章首（截断），标注写清字数', () => {
    const ctx = buildInlineContext({ contextEnabled: true, selectedText: selected, precedingText: preceding, chapterHead });
    expect(ctx.precedingForPrompt.length).toBeGreaterThan(0);
    expect(ctx.chapterHeadForPrompt.length).toBeLessThanOrEqual(2000);
    expect(ctx.contextBlock).toContain('前文上下文');
    expect(ctx.contextNote).toContain('上下文关联已开');
  });

  it('开：前文字数按面板设定走，不写死 1500', () => {
    const ctx = buildInlineContext({ contextEnabled: true, contextCharCount: 5000, selectedText: selected, precedingText: '前'.repeat(6000), chapterHead });
    expect(ctx.precedingForPrompt.length).toBe(5000);
    const small = buildInlineContext({ contextEnabled: true, contextCharCount: 500, selectedText: selected, precedingText: preceding, chapterHead });
    expect(small.precedingForPrompt.length).toBe(500);
    expect(small.chapterHeadForPrompt.length).toBeLessThanOrEqual(500);
  });

  it('默认（未传开关）按关处理：正文不自动进模型', () => {
    const ctx = buildInlineContext({ selectedText: selected, precedingText: preceding, chapterHead });
    expect(ctx.precedingForPrompt).toBe('');
    expect(ctx.chapterHeadForPrompt).toBe('');
  });
});
