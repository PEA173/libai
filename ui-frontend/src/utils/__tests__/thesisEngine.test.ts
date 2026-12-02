/**
 * thesisEngine 单元测试：三种随机组合模式 + 频道过滤 + 指标范围
 */
import { describe, it, expect } from 'vitest';
import { generateCombinations, type ThesisParams } from '@/utils/thesisEngine';
import { CORE_GENRES, KEY_TAGS } from '@/constants/creationLexicon';

/** 固定随机种子，保证测试可复现 */
const seedRandom = () => {
  let s = 42;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
};

const baseParams: ThesisParams = {
  mode: 'associated',
  channel: 'male',
  category: '东方仙侠',
  lockedGenres: [],
  lockedTags: [],
  genreCount: 3,
  tagCount: 4,
  random: seedRandom(),
};

describe('thesisEngine 随机组合', () => {
  it('词库规模：100+ 流派、80+ 标签', () => {
    expect(CORE_GENRES.length).toBeGreaterThanOrEqual(100);
    expect(KEY_TAGS.length).toBeGreaterThanOrEqual(80);
  });

  it('完全随机：输出 3 组，每组 3 流派 + 4 标签，来源为完全随机', () => {
    const combos = generateCombinations({ ...baseParams, mode: 'pure_random' }, 3);
    expect(combos).toHaveLength(3);
    combos.forEach((c) => {
      expect(c.genres).toHaveLength(3);
      expect(c.tags).toHaveLength(4);
      expect(c.sources).toContain('完全随机');
      // 指标范围
      expect(c.metrics.marketAffinity).toBeGreaterThanOrEqual(0);
      expect(c.metrics.marketAffinity).toBeLessThanOrEqual(100);
      expect(c.metrics.novelty).toBeGreaterThanOrEqual(0);
      expect(c.metrics.novelty).toBeLessThanOrEqual(100);
      expect(['低', '中', '高']).toContain(c.metrics.conflictRisk);
    });
  });

  it('关联随机：流派名必须来自词库且适配频道/分类', () => {
    const combos = generateCombinations(baseParams, 3);
    combos.forEach((c) => {
      c.genres.forEach((g) => {
        const node = CORE_GENRES.find((x) => x.name === g);
        expect(node).toBeDefined();
        expect(node!.channels).toContain('male');
        if (node!.categories && node!.categories.length > 0) {
          expect(node!.categories).toContain('东方仙侠');
        }
      });
      expect(c.sources).toContain('关联随机');
    });
  });

  it('定向随机：锁定流派必须出现在结果中', () => {
    const combos = generateCombinations(
      { ...baseParams, mode: 'directed', lockedGenres: ['系统流'] },
      3
    );
    combos.forEach((c) => {
      expect(c.genres).toContain('系统流');
      expect(c.sources).toContain('定向随机');
      expect(c.sources).toContain('用户手动选择');
    });
  });

  it('频道过滤：女频不输出男频专属流派（如凡人流）', () => {
    const combos = generateCombinations(
      { ...baseParams, mode: 'pure_random', channel: 'female', category: '青春甜宠' },
      5
    );
    const all = combos.flatMap((c) => c.genres);
    expect(all.some((g) => g === '凡人流' || g === '战神流' || g === '赘婿流')).toBe(false);
  });

  it('市场热度注入：样本数进入 metrics.sampleCount 与来源', () => {
    const combos = generateCombinations(
      {
        ...baseParams,
        marketHeat: { 系统流: 80, 金手指: 70 },
        sampleCount: 2208,
      },
      1
    );
    expect(combos[0].metrics.sampleCount).toBe(2208);
    expect(combos[0].sources).toContain('排行榜数据');
  });

  it('锁定标签参与组合', () => {
    const combos = generateCombinations(
      { ...baseParams, mode: 'directed', lockedGenres: ['甜宠流'], lockedTags: ['萌宝'], channel: 'female', category: '青春甜宠' },
      1
    );
    expect(combos[0].tags).toContain('萌宝');
  });
});
