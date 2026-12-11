/**
 * 孵化项目「分类与标签 → 短篇题材」词库（2026-12-11 用户反馈）。
 *
 * 原来男频/女频各 10 类，大半题材被硬拆到某个频道；实际上短篇题材
 * 绝大多数男女通用，只有个别词天然带频道指向。现在共用一份大词库 +
 * 少量频道专属项，并把题材名与 AI 扫榜「番茄短故事」分类对齐。
 */
import { describe, expect, it } from 'vitest';
import {
  SHORT_STORY_CATEGORIES,
  SHORT_STORY_COMMON_CATEGORIES,
  SHORT_STORY_CHANNEL_ONLY_CATEGORIES,
  categoriesOfChannel,
  CREATION_CATEGORIES,
} from '@/constants/creationLexicon';
import { findRankingChannel, rankingChannelCategories } from '@/constants/rankingChannels';

const OLD_FEMALE = [
  '现言虐恋', '古言宅斗', '悬疑反转', '脑洞规则', '现实情感',
  '爽文打脸', '年代重生', '奇幻志怪', '职场逆袭', '校园甜虐',
];
const OLD_MALE = [
  '爽文打脸', '悬疑反转', '脑洞规则', '都市逆袭', '年代重生',
  '现实情感', '古风权谋', '奇幻志怪', '科幻脑洞', '职场博弈',
];

describe('短篇题材：男女通用为主、频道专属为辅', () => {
  it('题材量大幅扩充，两频道都以通用池为主', () => {
    expect(SHORT_STORY_COMMON_CATEGORIES.length).toBeGreaterThan(50);
    expect(SHORT_STORY_CATEGORIES.male.length).toBeGreaterThan(50);
    expect(SHORT_STORY_CATEGORIES.female.length).toBeGreaterThan(50);
    const overlap = SHORT_STORY_CATEGORIES.male.filter((c) => SHORT_STORY_CATEGORIES.female.includes(c));
    expect(overlap.length).toBe(SHORT_STORY_COMMON_CATEGORIES.length);
    expect(overlap.length / SHORT_STORY_CATEGORIES.male.length).toBeGreaterThan(0.85);
  });

  it('频道专属只有少数几条，且不出现在另一频道', () => {
    expect(SHORT_STORY_CHANNEL_ONLY_CATEGORIES.female.length).toBeLessThanOrEqual(8);
    expect(SHORT_STORY_CHANNEL_ONLY_CATEGORIES.male.length).toBeLessThanOrEqual(8);
    for (const c of SHORT_STORY_CHANNEL_ONLY_CATEGORIES.female) {
      expect(SHORT_STORY_COMMON_CATEGORIES).not.toContain(c);
      expect(SHORT_STORY_CATEGORIES.male).not.toContain(c);
    }
    for (const c of SHORT_STORY_CHANNEL_ONLY_CATEGORIES.male) {
      expect(SHORT_STORY_COMMON_CATEGORIES).not.toContain(c);
      expect(SHORT_STORY_CATEGORIES.female).not.toContain(c);
    }
  });

  it('原有 10 项不丢，老项目的题材仍能选中', () => {
    for (const c of OLD_FEMALE) expect(SHORT_STORY_CATEGORIES.female).toContain(c);
    for (const c of OLD_MALE) expect(SHORT_STORY_CATEGORIES.male).toContain(c);
  });

  it('短篇题材无重复项；长篇分类不受影响', () => {
    for (const channel of ['male', 'female'] as const) {
      const list = SHORT_STORY_CATEGORIES[channel];
      expect(new Set(list).size).toBe(list.length);
      expect(categoriesOfChannel(channel, 'short')).toEqual(list);
      expect(categoriesOfChannel(channel, 'long')).toEqual(CREATION_CATEGORIES[channel]);
    }
  });

  it('与 AI 扫榜「番茄短故事」分类同源，不再另起一套叫法', () => {
    const channel = findRankingChannel('fanqie', { label: '短故事', gender: 'short', rankType: '短故事' });
    expect(channel).toBeDefined();
    const boardCats = rankingChannelCategories(channel!);
    const shared = boardCats.filter((c) => SHORT_STORY_COMMON_CATEGORIES.includes(c));
    expect(shared.length).toBeGreaterThan(20);
    expect(shared).toContain('婚姻家庭');
    expect(shared).toContain('追妻火葬场');
    expect(shared).toContain('豪门总裁');
  });
});
