/**
 * pageTitle — 地址 → 页面名
 *
 * 钉住 2026-09-29 修掉的那类 bug：旧实现按 key 长度倒序 startsWith，'/' 因此命中一切，
 * /meme3、/pipeline/*、/404、/books/1/detail 全显示「书架主页」。
 * 单元测试比 e2e 便宜，所以精确匹配这条放在这里；e2e/shell-sweep.spec.ts 再逐页验一遍。
 */
import { describe, expect, it } from 'vitest';

import { getPageTitle, lookupPageTitle } from '../pageTitle';

describe('静态地址', () => {
  it('书架主页只属于自己的那一条地址', () => {
    expect(lookupPageTitle('/')).toBe('书架主页');
  });

  it('未登记的地址不再冒充别的页面', () => {
    expect(lookupPageTitle('/nope')).toBeNull();
    expect(lookupPageTitle('/pipeline')).toBeNull();
    expect(lookupPageTitle('/books/1')).toBeNull();
    // 兜底由调用方决定，品牌名而不是某个页面名
    expect(getPageTitle('/nope')).toBe('梨白 · 笔最好使');
  });
});

describe('动态地址', () => {
  it('带 id 的作品页各有名字', () => {
    expect(lookupPageTitle('/books/1785351239165/detail')).toBe('作品详情');
    expect(lookupPageTitle('/books/1785351239165/settings')).toBe('作品设置');
    expect(lookupPageTitle('/incubate/ip_x/workspace')).toBe('孵化工作区');
    expect(lookupPageTitle('/chapters/1785351239165')).toBe('章节编辑器');
  });

  it('历史对话页有自己的名字（T-206 登记）', () => {
    // 不登记时面包屑回落成品牌名「梨最好食」，用户看不出这是历史对话页
    expect(lookupPageTitle('/history')).toBe('历史对话');
    expect(getPageTitle('/history')).toBe('历史对话');
  });

  it('内置浏览器标签页有自己的名字，不回落成品牌名', () => {
    // 不登记时 /browser/:tabId 会走 getPageTitle 的品牌名兜底，
    // 面包屑上显示「梨最好食」——用户看不出这是内置浏览器页。
    expect(lookupPageTitle('/browser/browser-1785351239165')).toBe('内置浏览器');
    expect(getPageTitle('/browser/browser-1785351239165')).toBe('内置浏览器');
  });

  it('正则锚死：少一段或多一段都不算命中', () => {
    expect(lookupPageTitle('/incubate/ip_x')).toBeNull();
    expect(lookupPageTitle('/books/1')).toBeNull();
    expect(lookupPageTitle('/chapters/1/extra')).toBeNull();
    expect(lookupPageTitle('/browser')).toBeNull();
    expect(lookupPageTitle('/browser/a/extra')).toBeNull();
  });
});

describe('创作工具子页', () => {
  it('名字取自 reader/toolLabels，与工具条同一来源', () => {
    expect(lookupPageTitle('/chapters/bridge-1/tools/outline')).toBe('大纲设定总览');
    expect(lookupPageTitle('/chapters/bridge-1/tools/analysis')).toBe('阅读分析');
  });

  it('未知工具 key 不猜、不回落第一个', () => {
    expect(lookupPageTitle('/chapters/bridge-1/tools/nope')).toBeNull();
  });
});

describe('梗库分区', () => {
  it('五个一级区域的名字与 MemeAppShell 的切换器一致', () => {
    expect(lookupPageTitle('/meme3')).toBe('梗雷达');
    expect(lookupPageTitle('/meme3/workshop')).toBe('梗分析台');
    expect(lookupPageTitle('/meme3/space')).toBe('梗空间');
    expect(lookupPageTitle('/meme3/apply')).toBe('作品应用');
    expect(lookupPageTitle('/meme3/incubation')).toBe('孵化记录');
    expect(lookupPageTitle('/meme3/meme/m_1')).toBe('梗详情');
  });
});

describe('每条路由都有名字', () => {
  /**
   * 路由表和名字表是两处声明，漏一条就是顶栏面包屑显示品牌名
   * （2026-12-19 用户截图：/ranking/insight 标签写「AI 解读」，
   * 面包屑却写「AI 扫榜/排行榜 › 梨白 · 笔最好使」）。
   * 旧版只扫静态非重定向 path，动态段（/read/:bookId 等）与重定向条目
   * 全是盲区；现在遍历 router 全部 path + 旧地址表，一条不漏：
   * 含动态段、/meme3 嵌套子路由、<Navigate> 重定向（按落点命名）。
   */
  it('router 全部 path（含动态段与重定向）都能查到名字且不是品牌名', async () => {
    const { readFileSync } = await import('node:fs');
    const routerSrc = readFileSync(new URL('../../router/index.tsx', import.meta.url), 'utf8');
    const routePathsSrc = readFileSync(new URL('../../router/routePaths.ts', import.meta.url), 'utf8');

    const patterns = new Set<string>();
    for (const m of routerSrc.matchAll(/path: '([^']*)'/g)) {
      const p = m[1];
      if (p === '*') continue;
      // 嵌套子路由是相对段（/meme3 的 workshop/space/apply/incubation）
      patterns.add(p.startsWith('/') ? p : `/meme3/${p}`);
    }
    // 旧地址表展开进 router 的重定向条目（源码里没有 path: 字面量）
    const legacyBlock = /LEGACY_PATH_REDIRECTS[^=]*=\s*\{([\s\S]*?)\n\};/.exec(routePathsSrc)?.[1] ?? '';
    for (const m of legacyBlock.matchAll(/'([^']*)':/g)) patterns.add(m[1]);

    // 下限守「解析没跑出来时别空跑通过」；2026-12-19 实测 74 条
    expect(patterns.size).toBeGreaterThan(60);

    const concrete = (pattern: string) =>
      pattern
        .split('/')
        // :tool 必须换成真工具 key：未知工具故意返回 null（不猜名字），见上方用例
        .map((seg) => (seg === ':tool' ? 'outline' : seg.startsWith(':') ? 'sample' : seg))
        .join('/');
    const missing = [...patterns].filter((p) => {
      const title = lookupPageTitle(concrete(p));
      return title === null || title === '梨白 · 笔最好使';
    });
    expect(missing).toEqual([]);
  });

  it('独立工作区标签页的名字与标签标题同值（面包屑靠同名去重）', () => {
    expect(lookupPageTitle('/ranking/insight')).toBe('AI 解读');
    expect(lookupPageTitle('/ranking/cross-platform')).toBe('全网趋势与机会');
    expect(lookupPageTitle('/bookshelf/rag')).toBe('跨书 AI 智能检索');
    expect(lookupPageTitle('/read/book-1')).toBe('阅读');
    expect(lookupPageTitle('/fusion/session-1')).toBe('百书熔炉');
    expect(lookupPageTitle('/bookshelf/downloaded/book-1')).toBe('已下载小说');
    expect(lookupPageTitle('/plugins/run/some-plugin')).toBe('微插件');
  });
});
