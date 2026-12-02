/**
 * T-424 / (1)(2) 题材按频道分组：清单与后端分类表一致、配色映射完整
 *
 * 清单真源 = 番茄榜单分类表（backend/app/services/crawler_simple.py:658 CATEGORY_MAP），
 * 前端取 constants/creationLexicon.ts 的镜像。本测试**直接解析后端源码**逐条比对，
 * 于是「清单条数 == 番茄分类条数」不是嘴上说的，而是每次跑测试都验一遍。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { CREATION_CATEGORIES } from '@/constants/creationLexicon';
import { COVER_TEXT_GENRES, resolveGenreId, type CoverTextGenreId } from '../coverTextStyleSpecs';
import { DEFAULT_GENRE } from '../coverTextStyleState';
import {
  CATEGORY_PALETTE_GENRE,
  COVER_CHANNELS,
  DEFAULT_COVER_CATEGORY,
  categoriesOfChannel,
  channelOfCategory,
  channelsOfCategory,
  isCategoryInChannel,
  paletteGenreOf,
} from '../coverCategoryPalette';

const read = (rel: string): string => readFileSync(resolve(process.cwd(), rel), 'utf8');

/** 从后端源码里抠出 CATEGORY_MAP 的 male / female 两个分类键集合 */
function backendCategoryMap(): { male: string[]; female: string[] } {
  const source = read('../backend/app/services/crawler_simple.py');
  const start = source.indexOf('CATEGORY_MAP = {');
  expect(start).toBeGreaterThan(-1);
  const block = source.slice(start, source.indexOf('\n    }', start));
  const maleStart = block.indexOf('"male": {');
  const femaleStart = block.indexOf('"female": {');
  expect(maleStart).toBeGreaterThan(-1);
  expect(femaleStart).toBeGreaterThan(maleStart);
  const male = block.slice(maleStart, femaleStart);
  const female = block.slice(femaleStart, block.indexOf('\n        },', femaleStart));
  const keys = (text: string): string[] =>
    [...text.matchAll(/"([^"]+)"\s*:\s*\d+/g)].map((m) => m[1]);
  return { male: keys(male), female: keys(female) };
}

const GENRE_IDS: CoverTextGenreId[] = ['xuanhuan', 'dushi', 'xuanyi', 'kehuan', 'yanqing', 'xifang'];

describe('a 清单条数与逐条内容 == 番茄频道分类表', () => {
  it('男频 19 / 女频 18，与后端 CATEGORY_MAP 逐条一致', () => {
    const backend = backendCategoryMap();
    expect(backend.male).toHaveLength(19);
    expect(backend.female).toHaveLength(18);
    expect(categoriesOfChannel('male')).toEqual(backend.male);
    expect(categoriesOfChannel('female')).toEqual(backend.female);
  });

  it('前端镜像与后端同一份：不多一类也不少一类（顺序也照抄，不重排）', () => {
    expect(CREATION_CATEGORIES.male).toEqual(categoriesOfChannel('male'));
    expect(CREATION_CATEGORIES.female).toEqual(categoriesOfChannel('female'));
  });

  it('只有男频 = male、只有女频 = female，别把两个频道搅和', () => {
    expect(COVER_CHANNELS).toEqual(['male', 'female']);
    expect(channelOfCategory('东方仙侠')).toBe('male');
    expect(channelOfCategory('豪门总裁')).toBe('female');
    expect(channelsOfCategory('不存在分类')).toEqual([]);
  });
});

describe('b 配色映射完整率 100%：每个番茄分类都有样式，且样式都合法', () => {
  it('两个频道里出现的每个分类都在映射表里（缺一个就报出来）', () => {
    const missing: string[] = [];
    for (const channel of COVER_CHANNELS) {
      for (const category of categoriesOfChannel(channel)) {
        if (!(category in CATEGORY_PALETTE_GENRE)) missing.push(category);
      }
    }
    expect(missing).toEqual([]);
  });

  it('映射结果只允许是现有 6 套配色样式之一', () => {
    for (const category of Object.keys(CATEGORY_PALETTE_GENRE)) {
      expect(GENRE_IDS).toContain(paletteGenreOf(category));
      expect(COVER_TEXT_GENRES[paletteGenreOf(category)]).toBeDefined();
    }
  });

  it('映射表里没有不存在的分类（防手滑写错名字后静默失效）', () => {
    const known = new Set([...categoriesOfChannel('male'), ...categoriesOfChannel('female')]);
    const stray = Object.keys(CATEGORY_PALETTE_GENRE).filter((category) => !known.has(category));
    expect(stray).toEqual([]);
  });

  it('默认分类落在默认频道里，且派生的样式就是默认样式（打开面板不会色不对）', () => {
    expect(isCategoryInChannel(DEFAULT_COVER_CATEGORY, 'male')).toBe(true);
    expect(paletteGenreOf(DEFAULT_COVER_CATEGORY)).toBe(DEFAULT_GENRE);
  });
});

describe('c 两频道通用的分类：两边都在，归属互不影响', () => {
  it('悬疑脑洞 / 科幻末世 / 游戏体育 两个频道都有', () => {
    for (const category of ['悬疑脑洞', '科幻末世', '游戏体育']) {
      expect(channelsOfCategory(category)).toEqual(['male', 'female']);
    }
  });

  it('通用分类在两个频道派生出同一个样式（同一份配色，不因频道变）', () => {
    expect(paletteGenreOf('悬疑脑洞')).toBe('xuanyi');
    expect(paletteGenreOf('科幻末世')).toBe('kehuan');
    expect(paletteGenreOf('游戏体育')).toBe('dushi');
  });
});

describe('d 归属表：独占项不许互换（以后谁想挪，先看这条）', () => {
  it('男频独占：东方仙侠 / 西方奇幻 / 都市系', () => {
    for (const category of ['东方仙侠', '西方奇幻', '都市高武', '都市修真', '传统玄幻', '战神赘婿']) {
      expect(channelsOfCategory(category)).toEqual(['male']);
    }
  });

  it('女频独占：言情系', () => {
    for (const category of ['豪门总裁', '职场婚恋', '青春甜宠', '古风世情', '宫斗宅斗']) {
      expect(channelsOfCategory(category)).toEqual(['female']);
    }
  });

  it('配色归属与题材归属一致：西方奇幻→xifang，玄幻言情→yanqing，女频悬疑→xuanyi', () => {
    expect(paletteGenreOf('西方奇幻')).toBe('xifang');
    expect(paletteGenreOf('玄幻言情')).toBe('yanqing');
    expect(paletteGenreOf('女频悬疑')).toBe('xuanyi');
    expect(paletteGenreOf('东方仙侠')).toBe('xuanhuan');
  });
});

describe('e 文案与兼容：言情改名但旧写法照样认', () => {
  it('言情/女频 显示名改成「言情」，id 不变', () => {
    expect(COVER_TEXT_GENRES.yanqing.genreLabel).toBe('言情');
    expect(COVER_TEXT_GENRES.yanqing.id).toBe('yanqing');
  });

  it('旧写法「言情/女频」「女频」仍解析到 yanqing（历史数据不受影响）', () => {
    expect(resolveGenreId('言情/女频')).toBe('yanqing');
    expect(resolveGenreId('女频')).toBe('yanqing');
    expect(resolveGenreId('言情')).toBe('yanqing');
  });
});
