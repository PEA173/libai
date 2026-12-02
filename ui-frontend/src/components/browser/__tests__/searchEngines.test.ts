// @vitest-environment jsdom
/**
 * 搜索引擎 = 一条 URL 模板（T-448）。
 *
 * 用户原话「内置浏览器无法搜索」的根因之一：引擎写死成联合类型 + 按引擎 if 分支。
 * 这里钉的是新机制的四条不变量：
 *   1. 关键词一律 encodeURIComponent（中文、冒号、空格、& ? # 都不能破坏查询串）；
 *   2. 引擎之间没有分支：换模板就换引擎，内置的与用户新加的走同一条路；
 *   3. 模板必须含 %s，否则只是打开一个固定页面，不算「搜索」；
 *   4. 默认引擎被删 → 用剩下第一个；全删光 → 必应兜底。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  DEFAULT_SEARCH_ENGINES,
  FALLBACK_SEARCH_ENGINE,
  LS_SEARCH_ENGINE_DEFAULT,
  LS_SEARCH_ENGINES,
  SEARCH_ENGINE_PRESETS,
  buildSearchUrl,
  createEngineId,
  isUrlLikeInput,
  nextDefaultEngineId,
  readDefaultEngineId,
  readSearchEngines,
  resolveActiveEngine,
  resolveNavigationInput,
  templateError,
  writeDefaultEngineId,
  writeSearchEngines,
  type SearchEngine,
} from '@/components/browser/searchEngines';

const FANQIE = SEARCH_ENGINE_PRESETS[0].engine;

beforeEach(() => {
  localStorage.clear();
});

describe('buildSearchUrl：关键词一律编码，不破坏查询串', () => {
  it('三个引擎参数化：模板不同、拼法完全一致', () => {
    const cases: Array<[SearchEngine, string, string]> = [
      [
        DEFAULT_SEARCH_ENGINES[0],
        '番茄小说',
        'https://www.bing.com/search?q=%E7%95%AA%E8%8C%84%E5%B0%8F%E8%AF%B4',
      ],
      [
        DEFAULT_SEARCH_ENGINES[1],
        '番茄小说',
        'https://www.baidu.com/s?wd=%E7%95%AA%E8%8C%84%E5%B0%8F%E8%AF%B4',
      ],
      [
        FANQIE,
        '死亡游戏:开局欺诈师',
        'https://fanqienovel.com/search/%E6%AD%BB%E4%BA%A1%E6%B8%B8%E6%88%8F%3A%E5%BC%80%E5%B1%80%E6%AC%BA%E8%AF%88%E5%B8%88',
      ],
    ];
    for (const [engine, query, expected] of cases) {
      expect(buildSearchUrl(engine.urlTemplate, query)).toBe(expected);
    }
  });

  it('空格 / & / ? / # 都被编码进查询串', () => {
    const url = buildSearchUrl('https://www.bing.com/search?q=%s', 'a b&c?d#e');
    expect(url).toBe('https://www.bing.com/search?q=a%20b%26c%3Fd%23e');
    // 查询串里只剩模板自带的那个 ?，用户输入没有把参数结构捅破
    expect(url.split('?')).toHaveLength(2);
    expect(url).not.toContain('#');
  });

  it('用户自建的引擎与内置引擎走同一条路（不存在按引擎分支）', () => {
    const mine: SearchEngine = { id: 'mine', label: '我的站', urlTemplate: 'https://example.org/s/%s?lang=zh' };
    expect(buildSearchUrl(mine.urlTemplate, '番茄')).toBe(
      'https://example.org/s/%E7%95%AA%E8%8C%84?lang=zh',
    );
  });
});

describe('isUrlLikeInput：网址与搜索词的分界（4 例）', () => {
  it.each([
    ['example.com', true],
    ['https://a.b/c', true],
    ['番茄小说', false],
    ['死亡游戏:开局欺诈师', false],
  ])('%s → %s', (input, expected) => {
    expect(isUrlLikeInput(input)).toBe(expected);
  });

  it('带空格的整句不当网址', () => {
    expect(isUrlLikeInput('番茄 小说')).toBe(false);
  });
});

describe('resolveNavigationInput：开网址还是搜索', () => {
  it('像网址就补协议直接打开', () => {
    const out = resolveNavigationInput('example.com', DEFAULT_SEARCH_ENGINES, 'bing');
    expect(out.kind).toBe('url');
    expect(out.target).toBe('https://example.com');
  });

  it('不像网址就用当前默认引擎搜（中文已编码）', () => {
    const out = resolveNavigationInput('番茄小说', [FANQIE], 'fanqie');
    expect(out.kind).toBe('search');
    expect(out.engine?.id).toBe('fanqie');
    expect(out.target).toBe('https://fanqienovel.com/search/%E7%95%AA%E8%8C%84%E5%B0%8F%E8%AF%B4');
  });

  it('空输入什么都不做', () => {
    expect(resolveNavigationInput('   ', DEFAULT_SEARCH_ENGINES, 'bing').kind).toBe('none');
  });
});

describe('模板校验：必须含 %s', () => {
  it('缺 %s 的地址不算搜索模板', () => {
    expect(templateError('https://fanqienovel.com/search')).toMatch(/%s/);
    expect(templateError('https://fanqienovel.com/search?q=%s')).toBeNull();
  });

  it('非 http(s) 与空模板都拦下', () => {
    expect(templateError('')).not.toBeNull();
    expect(templateError('fanqienovel.com/search/%s')).toMatch(/http/);
  });
});

describe('引擎列表落库与兜底', () => {
  it('没改过 → 出厂五个；改过 → 用户那份（含删光成空表）', () => {
    expect(readSearchEngines().map((e) => e.id)).toEqual(
      DEFAULT_SEARCH_ENGINES.map((e) => e.id),
    );
    expect(writeSearchEngines([FANQIE])).toBe(true);
    expect(readSearchEngines()).toEqual([FANQIE]);
    expect(writeSearchEngines([])).toBe(true);
    expect(readSearchEngines()).toEqual([]);
    expect(JSON.parse(localStorage.getItem(LS_SEARCH_ENGINES) as string)).toEqual([]);
  });

  it('脏数据（缺 %s / 空名字）在读取时被丢掉，不会渲染半坏的引擎', () => {
    localStorage.setItem(
      LS_SEARCH_ENGINES,
      JSON.stringify([
        { id: 'ok', label: '好的', urlTemplate: 'https://ok.example/s?q=%s' },
        { id: 'bad', label: '坏的', urlTemplate: 'https://bad.example/s' },
        { id: 'empty', label: '  ', urlTemplate: 'https://e.example/s?q=%s' },
      ]),
    );
    expect(readSearchEngines().map((e) => e.id)).toEqual(['ok']);
  });

  it('默认引擎被删 → 落到剩下第一个；全删光 → 必应兜底', () => {
    const remaining = [DEFAULT_SEARCH_ENGINES[1], DEFAULT_SEARCH_ENGINES[2]];
    expect(resolveActiveEngine(remaining, 'bing').id).toBe('baidu');
    expect(resolveActiveEngine([], 'bing').id).toBe(FALLBACK_SEARCH_ENGINE.id);
    expect(resolveActiveEngine([], 'baidu').urlTemplate).toBe(FALLBACK_SEARCH_ENGINE.urlTemplate);
  });

  it('删除默认引擎后要落的新默认：剩下的第一个，全删光为空串', () => {
    const rest = [DEFAULT_SEARCH_ENGINES[2]];
    expect(nextDefaultEngineId(rest, 'bing', 'bing')).toBe('google');
    expect(nextDefaultEngineId(rest, 'google', 'baidu')).toBe('google');
    expect(nextDefaultEngineId([], 'bing', 'bing')).toBe('');
  });

  it('默认引擎 id 落库，重启（重新读）后仍在', () => {
    writeDefaultEngineId('fanqie');
    expect(readDefaultEngineId()).toBe('fanqie');
    expect(localStorage.getItem(LS_SEARCH_ENGINE_DEFAULT)).toBe('fanqie');
  });

  it('新引擎 id 不重名', () => {
    const id = createEngineId('番茄小说', [{ ...FANQIE }]);
    expect(id).not.toBe('fanqie');
    expect(createEngineId('GitHub', DEFAULT_SEARCH_ENGINES)).toBe('github-2');
  });
});
