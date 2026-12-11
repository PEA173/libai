/**
 * 百书熔炼 ↔ AI 扫榜：平台 / 榜单页签 / 分类三层都要同步（2026-12-11）。
 *
 * 现场两个症状：番茄多出「男频完本榜」（扫榜频道表里没有），番茄短故事只剩
 * 「婚姻家庭」一个分类（扫榜频道表里有 65 个）。根因是页签表凭印象手抄、
 * 分类从「已经取到的书」里反推 —— 反推会自锁成只剩默认那一个。
 * 现在频道表提到 constants/rankingChannels.ts，页签从这里对，分类直接读频道。
 */
import { describe, expect, it } from 'vitest';
import {
  RANKING_PLATFORMS,
  findRankingPlatform,
  rankingBoardParityIssues,
  rankingTabCategories,
} from '@/constants/rankingBoards';
import {
  RANKING_CHANNEL_PLATFORMS,
  findRankingChannel,
  rankingChannelCategories,
} from '@/constants/rankingChannels';

describe('扫榜频道表 ↔ 熔炉页签表', () => {
  it('逐平台核对：不多一个榜、不少一个榜、不多一个平台', () => {
    expect(rankingBoardParityIssues()).toEqual([]);
  });

  it('平台数量与顺序一致', () => {
    expect(RANKING_PLATFORMS.map((p) => p.id)).toEqual(RANKING_CHANNEL_PLATFORMS.map((p) => p.id));
  });

  it('番茄只有扫榜的 5 个榜，没有「男频完本榜」', () => {
    const labels = Object.values(findRankingPlatform('fanqie')!.tabs).map((t) => t.label);
    const channels = RANKING_CHANNEL_PLATFORMS.find((p) => p.id === 'fanqie')!.channels.map((c) => c.name);
    expect(labels).toEqual(channels);
    expect(labels).not.toContain('男频完本榜');
    expect(labels).toContain('短故事');
  });

  it('每个页签的分类都逐字取自扫榜频道', () => {
    for (const platform of RANKING_PLATFORMS) {
      for (const [key, tab] of Object.entries(platform.tabs)) {
        const channel = findRankingChannel(platform.id, tab);
        expect(channel, `${platform.id}/${key} 找不到对应频道`).toBeDefined();
        expect(rankingTabCategories(platform.id, key)).toEqual(rankingChannelCategories(channel!));
      }
    }
  });

  it('番茄短故事不再是「只有婚姻家庭」', () => {
    const cats = rankingTabCategories('fanqie', 'short_story');
    expect(cats.length).toBeGreaterThan(50);
    expect(cats).toContain('婚姻家庭');
    expect(cats).toContain('女生生活');
    expect(cats).toContain('男生生活');
    expect(cats).toContain('玄学');
    expect(cats).not.toContain('全部分类'); // 这是筛选器自带的 UI 项，不是一条真实分类
  });

  it('其它平台常见榜的分类也不为空或只有一项', () => {
    for (const [platformId, key] of [
      ['qimao', 'qm_hot_date'],
      ['qidian', 'qd_yuepiao'],
      ['faloo', 'fl_yuepiao'],
      ['zhihu_yanyan', 'yy_hot'],
      ['hongguo', 'hg_hot'],
    ] as const) {
      expect(rankingTabCategories(platformId, key).length, `${platformId}/${key}`).toBeGreaterThan(1);
    }
  });
});
