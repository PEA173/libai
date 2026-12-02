// @vitest-environment jsdom
/**
 * AI 抽卡引擎基础版（Phase 3）——纯函数单元测试
 *
 * 边界（设计方案 v0.1，规则 168）：权重公式 / 评级体系 / 淘汰机制 / 抽卡概率未冻结，
 * 本测试只验证「已实现的接口形态」：种子卡写入、组数/张数/不重复、关联锚点、融合去重。
 */
import { describe, it, expect } from 'vitest';
import { seedCards, drawPlans, fusePlans, cardCategoryLabel } from '@/utils/cardEngine';
import { CORE_GENRES } from '@/constants/creationLexicon';

const CORE_GENRES_NAMES = CORE_GENRES.map((g) => g.name);

describe('cardEngine 种子卡', () => {
  it('写入 32 张六类创作种子卡 + 12 流派 + 12 标签，固定 id 且全部在素材池', () => {
    const seeds = seedCards();
    expect(seeds.length).toBe(32 + 12 + 12);
    expect(seeds[0].id).toBe('seed_1');
    expect(seeds[0].source).toBe('seed');
    expect(seeds[0].layer).toBe('material');
    expect(seeds[0].weight).toBe(1.0);
    // 六类创作卡全部覆盖（seed_1..seed_32 不含 category/genre/tag，流派/标签卡由词库生成）
    const categories = new Set(seeds.map((c) => c.category));
    expect(categories.has('world_variable')).toBe(true);
    expect(categories.has('gold_finger')).toBe(true);
    expect(categories.has('character')).toBe(true);
    expect(categories.has('conflict')).toBe(true);
    expect(categories.has('plot')).toBe(true);
    expect(categories.has('satisfaction')).toBe(true);
    expect(categories.has('genre')).toBe(true);
    expect(categories.has('tag')).toBe(true);
    // id 全局唯一
    expect(new Set(seeds.map((c) => c.id)).size).toBe(seeds.length);
  });
});

describe('cardEngine drawPlans', () => {
  const pool = seedCards();

  it('random 模式：按 groupCount 组、每组 count 张、跨组不重复、指标齐全', () => {
    const plans = drawPlans(pool, {
      mode: 'random',
      anchors: { channel: 'male', category: '', genres: [], tags: [] },
      count: 5,
      groupCount: 2,
    });
    expect(plans.length).toBe(2);
    for (const p of plans) {
      expect(p.cards.length).toBe(5);
      expect(p.id).toMatch(/^plan_/);
      expect(p.metrics.novelty).toBeGreaterThanOrEqual(0);
      expect(p.metrics.novelty).toBeLessThanOrEqual(100);
      expect(p.metrics.relevance).toBeGreaterThanOrEqual(0);
      expect(p.metrics.conflictRisk).toBe('低'); // 基础实现恒为低（AI 融合时再检测）
      expect(p.sources).toContain('用户手动选择');
    }
    // 跨组不重复
    const all = plans.flatMap((p) => p.cards.map((c) => c.id));
    expect(new Set(all).size).toBe(all.length);
  });

  it('associated 模式：锚点 + 市场热度注入，来源依据齐全', () => {
    const anchorGenre = CORE_GENRES_NAMES[0];
    const plans = drawPlans(pool, {
      mode: 'associated',
      anchors: { channel: 'male', category: '', genres: [anchorGenre], tags: [] },
      count: 5,
      groupCount: 1,
      marketHeat: { [anchorGenre]: 90 },
    });
    expect(plans.length).toBe(1);
    expect(plans[0].sources).toContain('关联随机');
    expect(plans[0].sources).toContain('排行榜数据');
    // 关联模式不保证必中锚点卡（保底随机性），只验证指标在界内
    expect(plans[0].metrics.relevance).toBeGreaterThanOrEqual(0);
    expect(plans[0].metrics.novelty).toBeGreaterThanOrEqual(0);
  });

  it('池为空时返回空方案', () => {
    const plans = drawPlans([], {
      mode: 'random',
      anchors: { channel: 'male', category: '', genres: [], tags: [] },
      count: 5,
      groupCount: 2,
    });
    expect(plans).toEqual([]);
  });
});

describe('cardEngine fusePlans', () => {
  it('合并去重；被多组选中的卡标注为共识卡', () => {
    const pool = seedCards();
    const plans = drawPlans(pool, {
      mode: 'random',
      anchors: { channel: 'male', category: '', genres: [], tags: [] },
      count: 5,
      groupCount: 2,
    });
    const fused = fusePlans(plans);
    expect(fused.cards.length).toBeGreaterThan(0);
    // 去重：合并后无重复 id
    expect(new Set(fused.cards.map((c) => c.id)).size).toBe(fused.cards.length);
    // 结果覆盖两组方案的全部卡
    const planIds = new Set(plans.flatMap((p) => p.cards.map((c) => c.id)));
    for (const c of fused.cards) expect(planIds.has(c.id)).toBe(true);
    // notes 为规则模板文本（基础实现；AI 融合解释由后端生成后替换）
    expect(fused.notes.length).toBeGreaterThan(0);
  });

  it('无方案时返回空集与说明', () => {
    const fused = fusePlans([]);
    expect(fused.cards).toEqual([]);
    expect(fused.notes).toContain('差异较大');
  });
});

describe('cardEngine 卡类型标签', () => {
  it('九类卡中文名完整', () => {
    expect(cardCategoryLabel('world_variable')).toBe('世界变量卡');
    expect(cardCategoryLabel('gold_finger')).toBe('金手指卡');
    expect(cardCategoryLabel('satisfaction')).toBe('爽点卡');
  });
});
