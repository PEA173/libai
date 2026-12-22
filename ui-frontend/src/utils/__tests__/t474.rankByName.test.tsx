/**
 * T-474 · 排序器与高亮（域C D1-3）
 *
 * a. 打分优先级：前缀 > 有序子序列 > 兜底（参数化 3 组）
 * b. 有序子序列：abc 能匹配 a-b-c，连续对齐分高于分散对齐
 * c. 三个入口同输入同输出
 * d. 高亮区间与字符串下标一致
 */
import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { rankByName } from '../rankByName';
import { rankPaletteEntries, rankSlashCommands, rankCustomSlashCommands } from '../commandRanking';
import { HighlightMatch } from '@/design-system/primitives/HighlightMatch';

/** 排序结果的 name 序列（RankedMatch 把原候选包在 item 里） */
const names = <T extends { name: string }>(rows: ReadonlyArray<{ item: T }>) => rows.map((row) => row.item.name);

/* ------------------------------------------------------------------ *
 * a. 前缀 > 子序列 > 兜底
 * ------------------------------------------------------------------ */
type TierCase = {
  readonly label: string;
  readonly query: string;
  readonly candidates: ReadonlyArray<{ name: string; aliases?: string[] }>;
  /** 期望顺序（按源序输入，断言输出顺序） */
  readonly expected: string[];
};

const TIER_CASES: TierCase[] = [
  {
    label: '拉丁：alpha 在 name 前缀 / name 子序列 / 仅 alias',
    query: 'alpha',
    candidates: [
      { name: 'zzz', aliases: ['alpha-settings'] }, // 兜底：只有别名命中
      { name: 'xalphay' },                          // 子序列：非前缀
      { name: 'alpha' },                            // 前缀
    ],
    expected: ['alpha', 'xalphay', 'zzz'],
  },
  {
    label: '带分隔符：cmd 前缀 / c-o-m-a-n-d 子序列 / 仅别名',
    query: 'cmd',
    candidates: [
      { name: 'zzz', aliases: ['cmd-extra'] },
      { name: 'c-o-m-a-n-d' },
      { name: 'cmdline' },
    ],
    expected: ['cmdline', 'c-o-m-a-n-d', 'zzz'],
  },
  {
    label: '中文：写作 前缀 / 句中子序列 / 仅别名（不做拼音）',
    query: '写作',
    candidates: [
      { name: 'zzz', aliases: ['写作工具集'] },
      { name: 'AI 写作工作台' },
      { name: '写作台' },
    ],
    expected: ['写作台', 'AI 写作工作台', 'zzz'],
  },
];

describe('T-474 a · 打分优先级 前缀 > 子序列 > 兜底', () => {
  it.each(TIER_CASES)('$label', ({ query, candidates, expected }) => {
    const ranked = rankByName(candidates, query);
    expect(names(ranked)).toEqual(expected);
    expect(ranked.map((row) => row.tier)).toEqual(['prefix', 'subsequence', 'fallback']);
  });

  /* 档位优先于对齐分：本体是先分「前缀 / 非前缀」，再在同档内比分数。
     所以兜底档即便对齐分更高，也不能越级——这条钉住了「档位」不是装饰。 */
  it('档位优先于分数：兜底档分数更高也不越级', () => {
    const ranked = rankByName(TIER_CASES[2].candidates, '写作');
    expect(ranked.map((row) => row.tier)).toEqual(['prefix', 'subsequence', 'fallback']);
    expect(ranked[2].score).toBeGreaterThan(ranked[1].score);
  });

  it('同档内按对齐分降序（子序列档）', () => {
    const ranked = rankByName([{ name: 'xaxbxc' }, { name: 'xabc' }], 'abc');
    expect(ranked.map((row) => row.tier)).toEqual(['subsequence', 'subsequence']);
    expect(ranked[0].score).toBeGreaterThan(ranked[1].score);
  });

  it('兜底档内部保持源序（目录/常量序确实是兜底而不是重排）', () => {
    const ranked = rankByName(
      [
        { name: 'bbb', aliases: ['q-target'] },
        { name: 'aaa', aliases: ['q-target'] },
        { name: 'ccc', aliases: ['q-target'] },
      ],
      'q-target',
    );
    expect(names(ranked)).toEqual(['bbb', 'aaa', 'ccc']);
    expect(ranked.every((row) => row.tier === 'fallback')).toBe(true);
  });

  it('完全未命中 ⇒ 丢弃', () => {
    expect(rankByName([{ name: 'alpha' }, { name: 'beta' }], 'zzz')).toHaveLength(0);
  });
});

/* ------------------------------------------------------------------ *
 * b. 有序子序列与对齐程度
 * ------------------------------------------------------------------ */
describe('T-474 b · 有序子序列', () => {
  it('abc 能匹配 a-b-c（被分隔符打断也算命中）', () => {
    const ranked = rankByName([{ name: 'a-b-c' }], 'abc');
    expect(ranked).toHaveLength(1);
    expect(ranked[0].tier).toBe('subsequence');
  });

  it('连续对齐分高于分散对齐（同为子序列档，靠对齐分排序）', () => {
    const ranked = rankByName([{ name: 'xaxbxc' }, { name: 'xabc' }], 'abc');
    expect(names(ranked)).toEqual(['xabc', 'xaxbxc']);
    expect(ranked[0].score).toBeGreaterThan(ranked[1].score);
  });

  /* 本体行为，不是 bug：分隔符边界在 alignmentScore 里值 8 分，高于相邻命中的 4 分，
     所以 a-b-c 这种「每个字母都落在词首」的命中会压过 xabc 这种纯连续命中。
     这条钉住移植保真度——谁想「顺手优化」成纯连续优先，这里会红。 */
  it('分隔符边界加权照本体保留：a-b-c 的对齐分高于 xabc', () => {
    const ranked = rankByName([{ name: 'xabc' }, { name: 'a-b-c' }], 'abc');
    expect(names(ranked)).toEqual(['a-b-c', 'xabc']);
    expect(ranked[0].score).toBeGreaterThan(ranked[1].score);
  });

  it('大小写不敏感', () => {
    expect(rankByName([{ name: 'Alpha' }], 'ALP').map((r) => r.item.name)).toEqual(['Alpha']);
    expect(rankByName([{ name: 'alphaSettings' }], 'alphaset')[0].tier).toBe('prefix');
  });

  it('空查询 ⇒ 原序全量返回（分区策展序 / 常量序不被改动）', () => {
    const items = [{ name: 'b' }, { name: 'a' }, { name: 'c' }];
    const ranked = rankByName(items, '   ');
    expect(names(ranked)).toEqual(['b', 'a', 'c']);
    expect(ranked.every((row) => row.ranges.length === 0)).toBe(true);
  });
});

/* ------------------------------------------------------------------ *
 * c. 三个入口同输入同输出
 * ------------------------------------------------------------------ */
const COMMON = [
  { name: 'alpha', desc: '首个指令' },
  { name: 'xalphay', desc: '次个' },
  { name: 'beta alpha', desc: '尾巴命中' },
  { name: 'gamma', desc: '无关' },
];

describe('T-474 c · 三个入口同一份候选集 ⇒ 同一个顺序', () => {
  it.each(['alpha', 'ALPHA', 'alp', 'a', 'beta'])('query=%s 三个入口顺序一致', (query) => {
    const palette = rankPaletteEntries(COMMON.map((c) => ({ title: c.name, path: `/p/${c.name}`, hint: c.desc })), query)
      .map((row) => row.item.title);
    const slash = rankSlashCommands(COMMON.map((c) => ({ name: c.name, description: c.desc })), query)
      .map((row) => row.item.name);
    const custom = rankCustomSlashCommands(COMMON.map((c) => ({ key: c.name, label: c.name, desc: c.desc })), query)
      .map((row) => row.item.label);
    expect(slash).toEqual(palette);
    expect(custom).toEqual(palette);
  });

  it('空查询三个入口都不排序，全部保留', () => {
    const palette = rankPaletteEntries(COMMON.map((c) => ({ title: c.name, path: '', hint: c.desc })), '').map((r) => r.item.title);
    const slash = rankSlashCommands(COMMON.map((c) => ({ name: c.name, description: c.desc })), '').map((r) => r.item.name);
    expect(palette).toEqual(COMMON.map((c) => c.name));
    expect(slash).toEqual(COMMON.map((c) => c.name));
  });

  it('自定义指令：显示名是主键，触发键退到兜底（高亮才落在看得见的字上）', () => {
    const rows = rankCustomSlashCommands([{ key: 'continue', label: '正文续写', desc: '基于前文续写' }], '正文');
    expect(rows[0].tier).toBe('prefix');
    expect(rows[0].field).toBe('name');
    expect(rankCustomSlashCommands([{ key: 'continue', label: '正文续写', desc: '' }], 'continue')[0].tier).toBe('fallback');
  });
});

/* ------------------------------------------------------------------ *
 * d. 高亮区间
 * ------------------------------------------------------------------ */
describe('T-474 d · 命中区间与字符串下标一致', () => {
  const sliceHit = (text: string, ranges: ReadonlyArray<{ start: number; end: number }>) =>
    ranges.map((range) => text.slice(range.start, range.end)).join('');

  it('前缀命中 ⇒ 区间覆盖整段查询', () => {
    const [row] = rankByName([{ name: 'Alpha Settings' }], 'alpha');
    expect(row.ranges).toEqual([{ start: 0, end: 5 }]);
    expect(sliceHit('Alpha Settings', row.ranges)).toBe('Alpha');
  });

  it('连续子序列 ⇒ 相邻区间合并成一段', () => {
    const [row] = rankByName([{ name: 'xalphay' }], 'alpha');
    expect(row.ranges).toEqual([{ start: 1, end: 6 }]);
    expect(sliceHit('xalphay', row.ranges)).toBe('alpha');
  });

  it('分散子序列 ⇒ 每命中字符一段，下标逐个对齐', () => {
    const text = 'xa-b-c';
    const [row] = rankByName([{ name: text }], 'abc');
    expect(row.ranges).toEqual([
      { start: 1, end: 2 },
      { start: 3, end: 4 },
      { start: 5, end: 6 },
    ]);
    expect(sliceHit(text, row.ranges).toLowerCase()).toBe('abc');
    for (const range of row.ranges) {
      expect(text[range.start].toLowerCase()).toBe('abc'[row.ranges.indexOf(range)]);
    }
  });

  it('中文原样 + 拼音全拼/首字母都匹配（2026-12-22 用户要求拼音搜索）', () => {
    const [row] = rankByName([{ name: 'AI 写作工作台' }], '写作');
    expect(sliceHit('AI 写作工作台', row.ranges)).toBe('写作');
    const [py] = rankByName([{ name: 'AI 写作工作台' }], 'xiezuo');
    expect(sliceHit('AI 写作工作台', py.ranges)).toBe('写作');
    expect(rankByName([{ name: '插件管理' }], 'cj')).toHaveLength(1);
    expect(rankByName([{ name: '插件管理' }], 'chajian')).toHaveLength(1);
  });

  it('HighlightMatch 只包命中段，落地成 mark.ds-highlight-match', () => {
    const html = renderToStaticMarkup(
      <HighlightMatch text="Alpha Settings" ranges={[{ start: 0, end: 5 }]} />,
    );
    expect(html).toBe('<span><mark class="ds-highlight-match">Alpha</mark> Settings</span>');
  });

  it('HighlightMatch 无区间 ⇒ 纯文本，不产生 mark', () => {
    const html = renderToStaticMarkup(<HighlightMatch text="Alpha" />);
    expect(html).toBe('<span>Alpha</span>');
  });
});
