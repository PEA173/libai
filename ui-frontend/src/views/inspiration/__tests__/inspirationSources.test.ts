import { describe, expect, it } from 'vitest';
import {
  SOURCE_FILTERS,
  assignClusters,
  parseTransformContent,
  sourceLabel,
  transformToText,
  usagesOf,
} from '../inspirationSources';

describe('灵感来源口径', () => {
  it('真实生产方来源都有筛选与中文名，不显英文原码', () => {
    const values = SOURCE_FILTERS.map((f) => f.value);
    for (const v of ['reading', 'ai_reader', 'fusion_result', 'ai_generated',
      'world_setting', 'character_lore', 'style_quote', 'imported_work']) {
      expect(values).toContain(v);
      expect(sourceLabel(v)).not.toBe(v);
    }
    expect(sourceLabel('analysis_result')).toBe('分析结果');
  });

  it('去向多值：usages 优先，存量单值 usage 回落且不重复', () => {
    expect(usagesOf({ usages: ['fusion', 'incubate'], usage: 'fusion' }))
      .toEqual(['fusion', 'incubate']);
    expect(usagesOf({ usage: 'outline' })).toEqual(['outline']);
    expect(usagesOf({ usages: [], usage: '' })).toEqual([]);
    expect(usagesOf({ usages: ['bogus'] })).toEqual([]);
  });
});

describe('相似机制簇分配', () => {
  const item = (id: string, mechanisms: string[]) => ({
    id,
    ai_interpretation: { mechanisms },
  });

  it('一条只进一个簇，不重复卡片', () => {
    const items = [
      item('a', ['退婚', '身份反转']),
      item('b', ['退婚', '身份反转']),
      item('c', ['身份反转']),
      item('d', ['古剑成长']),
    ];
    const { groups, singles } = assignClusters(items);
    const clustered = groups.flatMap((g) => g.items.map((i) => i.id));
    expect(new Set(clustered).size).toBe(clustered.length);
    expect(clustered).toContain('a');
    expect(singles.map((i) => i.id)).toContain('d');
    expect(clustered.length + singles.length).toBe(items.length);
  });

  it('单条机制不成簇', () => {
    const { groups, singles } = assignClusters([item('a', ['退婚']), item('b', ['古剑'])]);
    expect(groups).toEqual([]);
    expect(singles).toHaveLength(2);
  });
});

describe('魔改结果结构化', () => {
  const raw = JSON.stringify({
    mechanism: '身份反转',
    plans: [{ title: '方案甲', content: '转译内容甲' }],
  });

  it('JSON 解析为机制+方案，拼文本不露原始 JSON', () => {
    const parsed = parseTransformContent(raw);
    expect(parsed.mechanism).toBe('身份反转');
    expect(parsed.plans[0].title).toBe('方案甲');
    const text = transformToText(raw);
    expect(text).toContain('核心机制：身份反转');
    expect(text).toContain('方案1《方案甲》：转译内容甲');
    expect(text).not.toContain('{');
  });

  it('纯文本回落', () => {
    expect(transformToText('一段纯文本魔改')).toBe('一段纯文本魔改');
    expect(transformToText('')).toBe('');
  });
});
