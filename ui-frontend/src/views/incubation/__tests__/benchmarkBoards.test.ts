/**
 * 「今日爆款榜对标」数据层的规则测试。
 *
 * 锁的是四条用户明确要求过的硬规则：
 *   1. 长篇不许抓番茄短故事与盐言；短篇只抓这两个；
 *   2. 红果短剧已下架，任何篇幅都不许再出现；
 *   3. 男频不许把女频书推给用户（女频同理）；
 *   4. 热门题材胶囊必须从真实榜单聚合（出现次数优先），不能是写死词库。
 */
import { describe, expect, it } from 'vitest';
import {
  aggregateTopicChips,
  boardSpecs,
  buildBenchmarkDigest,
  buildBenchmarkText,
  expandTopicSynonyms,
  filterByChannel,
  filterByTopic,
  formatHeat,
  heatTextOf,
  platformCategoryFor,
  type PlatformGroup,
} from '../benchmarkBoards';
import type { Book } from '@/services/rankingApi';

const book = (over: Partial<Book>): Book => ({
  id: 'b1',
  rank: 1,
  name: '测试书',
  author: '作者',
  category: '都市高武',
  words: 100000,
  status: '连载中',
  platform: 'fanqie',
  heat: 189000,
  heatTrend: 'up',
  collectionCount: 0,
  rating: 0,
  tags: [],
  ...over,
});

describe('篇幅 → 平台榜单', () => {
  it('长篇男频：只含长篇平台，排除番茄短故事、盐言、红果', () => {
    const specs = boardSpecs('long', 'male');
    const platforms = specs.map((s) => s.platform);
    expect(platforms).toEqual(expect.arrayContaining(['fanqie', 'qimao', 'qidian', 'faloo']));
    expect(platforms).not.toContain('zhihu_yanyan');
    expect(platforms).not.toContain('hongguo');
    expect(specs.some((s) => s.rankType === '短故事')).toBe(false);
  });

  it('长篇女频：不含盐言（短篇专供），含晋江', () => {
    const specs = boardSpecs('long', 'female');
    const platforms = specs.map((s) => s.platform);
    expect(platforms).not.toContain('zhihu_yanyan');
    expect(platforms).toContain('jjwxc');
  });

  it('短篇：只有番茄短故事 + 盐言两个榜单', () => {
    const specs = boardSpecs('short', 'male');
    expect(specs).toHaveLength(2);
    expect(specs.map((s) => s.platform)).toEqual(['fanqie', 'zhihu_yanyan']);
    expect(specs[0].rankType).toBe('短故事');
  });

  it('未选频道时按男频抓，不空手', () => {
    expect(boardSpecs('long', '').length).toBeGreaterThan(0);
  });
});

describe('男女频清洗', () => {
  it('男频丢掉明确的女频题材，保留两边都成立的题材', () => {
    const books = [
      book({ id: 'a', category: '都市高武' }),
      book({ id: 'b', category: '古风世情' }),
      book({ id: 'c', category: '科幻末世' }),
      book({ id: 'd', category: '' }),
    ];
    const kept = filterByChannel(books, 'male').map((b) => b.id);
    expect(kept).toContain('a');
    expect(kept).toContain('c');
    expect(kept).toContain('d');
    expect(kept).not.toContain('b');
  });

  it('女频丢掉明确的男频题材', () => {
    const books = [book({ id: 'x', category: '战神赘婿' }), book({ id: 'y', category: '现言脑洞' })];
    const kept = filterByChannel(books, 'female').map((b) => b.id);
    expect(kept).toEqual(['y']);
  });

  it('短篇不做题材清洗（上游只有一个短故事频道）', () => {
    const books = [book({ id: 's', category: '古风世情' })];
    expect(filterByChannel(books, 'short')).toHaveLength(1);
  });
});

describe('题材范围', () => {
  it('给定题材时只留命中的书（题材或标签命中）', () => {
    const books = [
      book({ id: '1', category: '悬疑脑洞', tags: ['规则怪谈'] }),
      book({ id: '2', category: '都市高武', tags: ['签到'] }),
    ];
    expect(filterByTopic(books, ['规则怪谈']).map((b) => b.id)).toEqual(['1']);
    expect(filterByTopic(books, [''])).toHaveLength(2);
  });
});

describe('热门题材胶囊', () => {
  it('按出现次数排序，拼成「题材+玩法」，过滤泛词，同书同名不重复计', () => {
    const books = [
      book({ id: '1', tags: ['神豪', '爽文'], category: '都市脑洞', heat: 10000 }),
      book({ id: '2', tags: ['神豪', '返利'], category: '都市脑洞', heat: 30000 }),
      book({ id: '3', tags: ['末世', '囤货'], category: '科幻末世', heat: 5000 }),
    ];
    const chips = aggregateTopicChips(books, 5);
    // 「都市脑洞」4 字 + 「神豪」2 字 = 6 字，读起来是一个题材名，不会拆成「神豪」「脑洞神豪」两条
    expect(chips[0]).toMatchObject({ name: '都市脑洞神豪', count: 2, platforms: 1 });
    expect(chips.map((c) => c.name)).not.toContain('都市脑洞爽文');
    expect(chips.map((c) => c.name)).toContain('都市脑洞返利');
    expect(chips.map((c) => c.name)).toContain('科幻末世囤货');
  });

  it('有二级分类时优先用它：七猫「都市/都市高武」只出一条「都市高武」', () => {
    const chips = aggregateTopicChips([
      book({ platform: 'qimao', category: '都市', subCategory: '都市高武', tags: ['都市', '都市高武'] }),
      book({ platform: 'qimao', category: '都市', subCategory: '都市高武', tags: ['都市', '都市高武'] }),
    ]);
    expect(chips.map((c) => c.name)).toEqual(['都市高武']);
    expect(chips[0]).toMatchObject({ count: 2, platforms: 1 });
  });

  it('晋江的结构串分类不产出胶囊（「言情」「近代现代」不是题材）', () => {
    const chips = aggregateTopicChips([
      book({ platform: 'jjwxc', category: '原创-言情-近代现代-爱情', tags: ['原创', '言情', '近代现代', '爱情'] }),
      book({ platform: 'jjwxc', category: '原创-纯爱-幻想未来-剧情', tags: ['原创', '纯爱', '幻想未来', '剧情'] }),
    ]);
    expect(chips).toEqual([]);
  });

  it('同一题材跨平台出现时 platforms 累加，排序看次数与名次不看热度', () => {
    const chips = aggregateTopicChips([
      book({ platform: 'fanqie', category: '都市高武', tags: ['都市高武'], rank: 1 }),
      book({ platform: 'qimao', category: '都市', subCategory: '都市高武', tags: ['都市高武'], rank: 2 }),
    ]);
    expect(chips[0]).toMatchObject({ name: '都市高武', count: 2, platforms: 2 });
  });

  it('没有标签数据时回退题材计数，不返回空', () => {
    const chips = aggregateTopicChips([book({ tags: [] }), book({ tags: [] })]);
    expect(chips[0]).toMatchObject({ name: '都市高武', count: 2 });
  });
});

describe('展示格式', () => {
  it('数值按万/亿格式化，未知不编 0', () => {
    expect(formatHeat(189000)).toBe('18.9万');
    expect(formatHeat(620000)).toBe('62.0万');
    expect(formatHeat(120000000)).toBe('1.2亿');
    expect(formatHeat(0)).toBe('未知');
    expect(formatHeat(undefined)).toBe('未知');
  });

  it('单位随平台走：在读 / 积分 / 月票 各自标注，取不到说未取到', () => {
    expect(heatTextOf({ heat: 189000, heatLabel: '在读' })).toBe('18.9万在读');
    expect(heatTextOf({ heat: 22365419520, heatLabel: '积分' })).toBe('223.7亿积分');
    expect(heatTextOf({ heat: 47000, heatLabel: '月票' })).toBe('4.7万月票');
    expect(heatTextOf({ heat: 0, heatLabel: '在读' })).toBe('在读未取到');
    // 后端没给口径时退回「热度」，不冒充「在读」
    expect(heatTextOf({ heat: 189000 })).toBe('18.9万热度');
  });

  it('对标文本按样例格式输出，标题带平台与频道', () => {
    const groups: PlatformGroup[] = [{
      spec: { platform: 'fanqie', platformLabel: '番茄小说', rankType: '阅读榜', gender: 'male' },
      books: [book({ rank: 1, name: '红楼：我每天十个技能点！！', category: '历史脑洞', heat: 189000, description: '贾瑾穿越了，进入了红楼里。' })],
    }];
    const text = buildBenchmarkText(groups, { length: 'long', channel: 'male' });
    expect(text).toContain('【今日番茄小说男频爆款榜 Top1 对标】');
    expect(text).toContain('1. 《红楼：我每天十个技能点！！》[历史脑洞 · 18.9万热度]：贾瑾穿越了');

    // 番茄书带 heatLabel=在读 时照实标「在读」，不再是笼统的「热度」
    const tagged: PlatformGroup[] = [{
      spec: { platform: 'fanqie', platformLabel: '番茄小说', rankType: '阅读榜', gender: 'male' },
      books: [book({ rank: 1, name: '诡秘之主', category: '悬疑脑洞', heat: 189000, heatLabel: '在读' })],
    }];
    expect(buildBenchmarkText(tagged, { length: 'long', channel: 'male' })).toContain('· 18.9万在读]');
  });

  it('输入框摘要只放前 3 书名，不把整张榜塞进去', () => {
    const groups: PlatformGroup[] = [{
      spec: { platform: 'fanqie', platformLabel: '番茄小说', rankType: '阅读榜', gender: 'male' },
      books: [1, 2, 3, 4, 5].map((i) => book({ rank: i, id: `b${i}`, name: `书${i}` })),
    }];
    const digest = buildBenchmarkDigest(groups, { length: 'long', channel: 'male' });
    expect(digest).toContain('《书1》');
    expect(digest).toContain('《书3》');
    expect(digest).not.toContain('《书4》');
    expect(digest).toContain('共性题材');
  });
});

describe('跨平台分类映射与同义词兜底', () => {
  it('番茄标准分类「东方仙侠」翻译为各平台原生分类名', () => {
    expect(platformCategoryFor('fanqie', ['东方仙侠'], 'male')).toBe('东方仙侠');
    expect(platformCategoryFor('qidian', ['东方仙侠'], 'male')).toBe('仙侠');
    expect(platformCategoryFor('qimao', ['东方仙侠'], 'male')).toBe('武侠仙侠');
    expect(platformCategoryFor('faloo', ['东方仙侠'], 'male')).toBe('武侠仙侠');
    // 女频同名分类按七猫女频原生名映射
    expect(platformCategoryFor('qimao', ['科幻末世'], 'female')).toBe('未来科幻');
    expect(platformCategoryFor('qimao', ['游戏体育'], 'female')).toBe('网游电竞');
  });

  it('filterByTopic 选「东方仙侠」时能跨平台命中起点仙侠、飞卢武侠修真与七猫武侠仙侠', () => {
    const books = [
      book({ id: 'qd', platform: 'qidian', name: '玄鉴仙族', category: '仙侠', tags: ['仙侠'] }),
      book({ id: 'fl', platform: 'faloo', name: '综武修真', category: '武侠修真', tags: ['武侠修真'] }),
      book({ id: 'qm', platform: 'qimao', name: '剑道独尊', category: '武侠仙侠', tags: ['武侠仙侠'] }),
      book({ id: 'fq', platform: 'fanqie', name: '盖世神医', category: '都市日常', tags: ['都市'] }),
    ];
    const hit = filterByTopic(books, ['东方仙侠']);
    expect(hit.map((b) => b.id)).toEqual(['qd', 'fl', 'qm']);
    expect(expandTopicSynonyms(['东方仙侠'])).toContain('仙侠');
  });
});

