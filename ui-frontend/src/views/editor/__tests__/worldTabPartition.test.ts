/**
 * 大纲管理三页签单一分类口径：世界观百科 / 地理空间 / 势力与冲突。
 * 一条 world 条目只进一个页签，三页签条数相加 = 全部，不重复计。
 */
import { describe, it, expect } from 'vitest';
import { classifyWorldTab, partitionWorldTabItems } from '../worldAspects';

describe('世界观三页签分类', () => {
  it('category 命中地理/势力各归其页签，其余归百科', () => {
    expect(classifyWorldTab({ category: '地理据点' })).toBe('geography');
    expect(classifyWorldTab({ category: '宗门势力' })).toBe('factions');
    expect(classifyWorldTab({ category: '力量体系' })).toBe('world');
    expect(classifyWorldTab({})).toBe('world');
  });

  it('旧口径漏网：category 含「冲突」、tags 含地理/势力，不再与百科重复', () => {
    expect(classifyWorldTab({ category: '核心冲突' })).toBe('factions');
    expect(classifyWorldTab({ category: '设定', tags: '地理' })).toBe('geography');
    expect(classifyWorldTab({ category: '设定', tags: '势力' })).toBe('factions');
  });

  it('category 同时命中两边只进一处（先出现的关键词那一边）', () => {
    expect(classifyWorldTab({ category: '宗门据点' })).toBe('factions');
    expect(classifyWorldTab({ category: '据点势力' })).toBe('geography');
  });

  it('category 权重高于 tags', () => {
    expect(classifyWorldTab({ category: '地理据点', tags: '势力' })).toBe('geography');
    expect(classifyWorldTab({ category: '宗门势力', tags: '地理' })).toBe('factions');
  });

  it('分区互不重叠、合起来是全部，条数不重复计', () => {
    const items = [
      { title: '青云城', category: '地理据点' },
      { title: '青云宗', category: '宗门势力' },
      { title: '宗门据点·外门', category: '宗门据点' },
      { title: '正邪冲突', category: '核心冲突' },
      { title: '灵气复苏', category: '力量体系', tags: '地理' },
      { title: '境界划分', category: '力量体系' },
      { title: '无分类设定' },
    ];
    const parts = partitionWorldTabItems(items);
    const total = parts.world.length + parts.geography.length + parts.factions.length;
    expect(total).toBe(items.length);
    const titles = [...parts.world, ...parts.geography, ...parts.factions].map((i) => i.title);
    expect(new Set(titles).size).toBe(items.length);
    expect(parts.geography.map((i) => i.title)).toEqual(['青云城', '灵气复苏']);
    expect(parts.factions.map((i) => i.title)).toEqual(['青云宗', '宗门据点·外门', '正邪冲突']);
    expect(parts.world.map((i) => i.title)).toEqual(['境界划分', '无分类设定']);
  });
});
