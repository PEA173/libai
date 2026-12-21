import { describe, expect, it } from 'vitest';
import {
  PLOT_CARDS,
  PLOT_CONSTRAINTS,
  PLOT_GENRES,
  buildPlotCombo,
  filterPlotCards,
  plotCardToPrompt,
} from '../plotLibraryData';

describe('剧情库数据', () => {
  it('12 类题材齐全，每类有阶段链和 5 张卡', () => {
    expect(PLOT_GENRES).toHaveLength(12);
    for (const genre of PLOT_GENRES) {
      expect(genre.chain.length).toBeGreaterThanOrEqual(5);
      expect(PLOT_CARDS.filter((c) => c.genreId === genre.id)).toHaveLength(5);
    }
    expect(PLOT_CARDS).toHaveLength(60);
  });

  it('每张卡字段写实：四问、代价、钩子、改造提示都不空', () => {
    const ids = new Set<string>();
    for (const card of PLOT_CARDS) {
      expect(ids.has(card.id)).toBe(false);
      ids.add(card.id);
      for (const field of [
        card.precondition, card.want, card.resistance,
        card.conflict, card.payoff, card.cost, card.hook, card.remix, card.diff,
      ]) {
        expect(field.trim().length).toBeGreaterThan(3);
      }
      expect(card.functions.length).toBeGreaterThan(0);
      expect(card.stuck.length).toBeGreaterThan(0);
      expect(card.cliche).toBeGreaterThanOrEqual(1);
      expect(card.cliche).toBeLessThanOrEqual(5);
    }
  });

  it('按卡文类型/题材/功能/关键词筛选', () => {
    expect(filterPlotCards({ stuck: 'no-conflict' }).length).toBeGreaterThan(10);
    expect(filterPlotCards({ genreId: 'xuanhuan' })).toHaveLength(5);
    expect(filterPlotCards({ func: '打脸' }).every((c) => c.functions.includes('打脸'))).toBe(true);
    expect(filterPlotCards({ keyword: '拍卖会' }).map((c) => c.id)).toContain('xh3');
    expect(filterPlotCards({ keyword: '不存在的词xyz' })).toHaveLength(0);
  });

  it('卡片送进创作的文本带改造约束四问', () => {
    const prompt = plotCardToPrompt(PLOT_CARDS[0]);
    expect(prompt).toContain('剧情库卡片');
    expect(prompt).toContain('谁想要什么');
    expect(prompt).toContain('答不出不要用');
  });

  it('组合器跨类抽 2-3 张并强制限制条件，同种子可复现', () => {
    for (const seed of [1, 42, 20261221, 987654]) {
      const combo = buildPlotCombo(seed);
      expect(combo.cards.length).toBeGreaterThanOrEqual(2);
      expect(combo.cards.length).toBeLessThanOrEqual(3);
      expect(new Set(combo.cards.map((c) => c.genreId)).size).toBe(combo.cards.length);
      expect(PLOT_CONSTRAINTS).toContain(combo.constraint);
      expect(combo.prompt).toContain('强制限制条件');
      expect(buildPlotCombo(seed).prompt).toBe(combo.prompt);
    }
  });
});
