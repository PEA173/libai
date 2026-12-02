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
   * 路由表和名字表是两处声明，漏一条就是界面上显示品牌名。
   * 这里用 router/index.tsx 的源码扫一遍静态 path，防止加了页面忘了报名字。
   * 重定向条目（element 是 <Navigate>）本身不渲染页面，不该有名字，排除掉。
   */
  it('router 里的静态 path 全部能在名字表里查到', async () => {
    const { readFileSync } = await import('node:fs');
    const src = readFileSync(new URL('../../router/index.tsx', import.meta.url), 'utf8');
    const routeLines = src.split('\n').filter((line) => /path: '(\/[^':]*)'/.test(line));
    const staticPaths = routeLines
      .filter((line) => !line.includes('<Navigate'))
      .map((line) => /path: '(\/[^']*)'/.exec(line)![1])
      .filter((p) => p !== '*');
    // 下限而非精确值：功能是会删的（2026-09-30 删掉创作流水线七页，22→15）。
    // 它守的是「路由表没解析出来时别让下一条断言空跑通过」。
    expect(staticPaths.length).toBeGreaterThan(10);
    expect(staticPaths.filter((p) => lookupPageTitle(p) === null)).toEqual([]);
  });
});
