/**
 * #44：未拆书的对标书必须「写到脸上」——叫「仅标题参考」，不混进「对标 N 本」的实质情报里
 *
 * 起因：《末日供应商：我卖方案给全小区》全部素材是 5 张扫榜卡（零拆书），
 * 但注入清单显示「对标书 5 本 · 带实质情报 5 本」，预览说满话；模型拿到的
 * 只是榜单书名 + 简介，于是把「小区 × 方案 × 供应商」三个词当作设定依据复述，
 * 产出概念级拼贴。这里锁住三件事：
 * ① 只带榜单标题/简介的本，分节标题写「仅标题参考」而不是「拆书情报」；
 * ② intelBooks 只数真正有机制分析情报的本，未拆书的单列 titleOnlyNames；
 * ③ 注入文本里带一句使用限制，模型侧与 UI 侧同一口径（后端 SOURCE_USAGE_RULES
 *    引用同一个词「仅标题参考」，两处不得各说各话）。
 */
import { describe, it, expect } from 'vitest';
import {
  composeSourcesText,
  describeStageInjection,
  type IncubationSnapshot,
} from '@/utils/incubationContext';

const snap = (cards: any[]): IncubationSnapshot =>
  ({ blueprint: {}, stage_contents: {}, ai_content: { source_cards: cards } }) as unknown as IncubationSnapshot;

const RANKING_ONLY = {
  type: 'ranking',
  book_title: '末日生存方案供应商',
  category: '科幻末世',
  tags: ['末世', '空间'],
  description: '主角绑定小区团购系统，向全小区出售生存方案。',
  heat: 0,
};

const DECON_BOOK = {
  type: 'book_analysis',
  book_title: '已拆过的对标书',
  coverage: { report: { genre_track: '末世基建流', one_line_story: '一句话主线测试' } },
};

const RANKED_DECON = {
  type: 'ranking',
  book_title: '已拆过的对标书',
  category: '科幻末世',
  tags: ['末世'],
  description: '榜单简介一句。',
};

describe('仅标题参考：未拆书的本不冒充拆书情报', () => {
  it('纯扫榜书在本阶段的分节标题写「仅标题参考」，不写「拆书情报」', () => {
    const text = composeSourcesText(snap([RANKING_ONLY]), 'world');
    expect(text).toContain('【仅标题参考·末日生存方案供应商】');
    expect(text).not.toContain('【拆书情报·');
  });

  it('注入文本里带上一句使用限制，点明不得当作设定依据', () => {
    const text = composeSourcesText(snap([RANKING_ONLY]), 'world');
    expect(text).toContain('设定依据');
  });

  it('intelBooks 不计入仅标题参考的本，未拆书名单单独给出', () => {
    const info = describeStageInjection(snap([RANKING_ONLY]), 'world');
    expect(info.bookCount).toBe(1);
    expect(info.intelBooks).toBe(0);
    expect(info.titleOnlyNames).toEqual(['末日生存方案供应商']);
  });

  it('拆过书的本仍走「拆书情报」，并计入实质情报', () => {
    const text = composeSourcesText(snap([RANKED_DECON, DECON_BOOK]), 'world');
    expect(text).toContain('【拆书情报·已拆过的对标书】');
    expect(text).not.toContain('【仅标题参考·');
    const info = describeStageInjection(snap([RANKED_DECON, DECON_BOOK]), 'world');
    expect(info.intelBooks).toBe(1);
    expect(info.titleOnlyNames ?? []).toEqual([]);
  });

  it('仅标题参考的本在清单里带着未拆书原因，供 UI 直接显示', () => {
    const info = describeStageInjection(snap([RANKING_ONLY]), 'world');
    const book = (info.keptBooks ?? []).find((b) => b.title === '末日生存方案供应商');
    expect(book?.rankingOnly).toBe(true);
    expect(book?.legacyNote).toContain('未拆书');
  });

  it('拆过的与没拆的同时在场时，两种标题各归各的，限制说明只出现一次', () => {
    const text = composeSourcesText(snap([RANKING_ONLY, RANKED_DECON, DECON_BOOK]), 'world');
    expect(text).toContain('【仅标题参考·末日生存方案供应商】');
    expect(text).toContain('【拆书情报·已拆过的对标书】');
    expect(text.match(/设定依据/g)?.length).toBe(1);
    const info = describeStageInjection(snap([RANKING_ONLY, RANKED_DECON, DECON_BOOK]), 'world');
    expect(info.intelBooks).toBe(1);
    expect(info.titleOnlyNames).toEqual(['末日生存方案供应商']);
  });

  it('本阶段什么对标情报都没带时不谎报限制（无仅标题参考就不出现该分节）', () => {
    const text = composeSourcesText(snap([]), 'world');
    expect(text).not.toContain('仅标题参考');
  });
});
