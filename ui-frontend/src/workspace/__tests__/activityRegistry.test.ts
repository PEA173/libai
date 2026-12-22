// @vitest-environment jsdom
/**
 * 活动栏是导航唯一入口之后，注册表错一项用户就再也找不到那个功能。
 * 浮层导航被撤掉，没有「反正汉堡菜单里还有」这层网了。
 * 所以这里逐条拿真实路由表回验，而不是靠人肉数。
 */
import { describe, it, expect } from 'vitest';
import { ACTIVITY_ITEMS, matchActivityId, findActivityItem, pageTabForPath } from '../activityRegistry';
import { navigationItems } from '@/navigation/navigationRegistry';
import { navIconName } from '@/design-system/navigation/navIcons';
import routeConfig from '@/router/index';
import { Navigate } from 'react-router-dom';
import { LEGACY_PATH_REDIRECTS } from '@/router/routePaths';

type RouteEntry = { path?: string; element?: { type?: unknown; props?: { to?: string } } };
const routeEntries = routeConfig as unknown as RouteEntry[];

/**
 * 纯重定向条目（`<Navigate>`）**不是视图**：用户永远看不到这一页，它只负责把旧地址送走。
 * 它没有侧栏可切，也不该被要求有活动归属 —— 需要断言的是"重定向目标本身有人认领"
 * （见下面那条用例），而不是"旧地址有人认领"。
 */
function isRedirectOnly(route: RouteEntry | undefined): boolean {
  return route?.element?.type === Navigate;
}

describe('activityRegistry', () => {
  it('恰好 6 项（按用户指令顺序排列：作品、孵化、封面、扫榜、素材在顶部核心区，设置在底部综合区；漫剧工坊已于 2026-12-22 下架）', () => {
    expect(ACTIVITY_ITEMS).toHaveLength(6);
    expect(ACTIVITY_ITEMS.map((i) => i.id)).toEqual(['novels', 'incubation', 'cover', 'market', 'materials', 'system']);
    expect(ACTIVITY_ITEMS.filter((i) => i.zone === 'top')).toHaveLength(5);
    expect(ACTIVITY_ITEMS.filter((i) => i.zone === 'bottom')).toHaveLength(1);
  });

  it('同一条前缀不许被两个活动项同时认领', () => {
    // 拆组/并组时最容易留下"两边都写了一遍"：最长前缀会静默选一个，
    // 高亮与侧栏就随数组顺序变，改顺序的人完全看不出来
    const seen = new Map<string, string>();
    for (const item of ACTIVITY_ITEMS) {
      for (const prefix of item.pathPrefixes) {
        expect(seen.has(prefix), `前缀 ${prefix} 同时被 ${seen.get(prefix)} 和 ${item.id} 认领`).toBe(false);
        seen.set(prefix, item.id);
      }
    }
  });

  it('素材与灵感、梗库与学习引擎统一归属 materials 组，/market 与 /ranking 归扫榜', () => {
    expect(matchActivityId('/meme3')).toBe('materials');
    expect(matchActivityId('/meme3/workshop')).toBe('materials');
    expect(matchActivityId('/meme2/incubation')).toBe('materials');
    expect(matchActivityId('/trope-library')).toBe('materials');
    expect(matchActivityId('/learning')).toBe('materials');
    expect(matchActivityId('/inspirations')).toBe('materials');
    expect(matchActivityId('/market')).toBe('market');
    expect(matchActivityId('/ranking')).toBe('market');
  });

  it('id 不重复', () => {
    const ids = ACTIVITY_ITEMS.map((i) => i.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('每个 itemIds 引用的 id 都存在于 navigationRegistry', () => {
    const known = new Set(navigationItems.map((n) => n.id));
    for (const item of ACTIVITY_ITEMS) {
      for (const ref of item.itemIds ?? []) {
        expect(known.has(ref), `${item.id} 引用了不存在的导航项 ${ref}`).toBe(true);
      }
    }
  });

  it('每条 pathPrefixes 都能在真实路由表里找到定义', () => {
    const patterns = routeConfig
      .map((r) => r.path)
      .filter((p): p is string => typeof p === 'string');
    for (const item of ACTIVITY_ITEMS) {
      for (const prefix of item.pathPrefixes) {
        if (prefix === '/') continue;
        const hit = patterns.some((p) => p === prefix || p.startsWith(`${prefix}/`));
        expect(hit, `${item.id} 的前缀 ${prefix} 不匹配任何路由`).toBe(true);
      }
    }
  });

  it('有 defaultPath 的项，该路径必须是路由表里的精确条目', () => {
    // defaultPath 可带 query（孵化列表 /?tab=incubation，C-2），比对时剥 query 后精确匹配路由表
    const patterns = routeConfig
      .map((r) => r.path)
      .filter((p): p is string => typeof p === 'string');
    for (const item of ACTIVITY_ITEMS.filter((i) => i.defaultPath)) {
      expect(
        patterns.includes(item.defaultPath!.split('?')[0]),
        `${item.id} 的 defaultPath ${item.defaultPath} 不在路由表里`,
      ).toBe(true);
    }
  });

  it('每个活动项都必须能产生导航：defaultPath 与 resolvePath 至少有一个', () => {
    // activeView 只由 URL 派生，点了不导航 = 侧栏永远切不过去
    for (const item of ACTIVITY_ITEMS) {
      expect(
        Boolean(item.defaultPath) || typeof item.resolvePath === 'function',
        `${item.id} 既无 defaultPath 也无 resolvePath，点击后不会切换视图`,
      ).toBe(true);
    }
  });

  it('首页归作品，全局工具页各自命中', () => {
    expect(matchActivityId('/')).toBe('novels');
    expect(matchActivityId('/market')).toBe('market');
    expect(matchActivityId('/cover')).toBe('cover');
    expect(matchActivityId('/ai/skills')).toBe('system');
    expect(matchActivityId('/settings/health')).toBe('system');
  });

  it('无主地址返回 null，不再回落作品（回落会让壳替没人认领的页面编归属）', () => {
    // 这三条是现状：/404 与 /500 是错误页，'*' 兜底吃掉任意拼错的地址。
    // 曾经的 `let best = 'novels'` 让它们点亮作品图标、把侧栏换成作品列表、
    // 面包屑写「作品 ›」，三处一起说谎。
    expect(matchActivityId('/404')).toBeNull();
    expect(matchActivityId('/500')).toBeNull();
    expect(matchActivityId('/this-route-does-not-exist')).toBeNull();
    expect(matchActivityId('/pipeline')).toBeNull();
    // 无主时不给任何活动项，而不是给一个 undefined id
    expect(findActivityItem(matchActivityId('/404'))).toBeUndefined();
  });

  it('路由表里每条绝对地址都有归属，无主的只有错误页与浏览器标签', () => {
    // 加一条新路由却忘了登记 pathPrefixes 时，它不会报错，只是静默变成无主页面
    // （活动栏不亮、侧栏空白）。这条守卫把它拦在单测里，而不是等用户走到那儿。
    //
    // /browser/:tabId 是**故意无主**的：内置浏览器标签是「文档」不是「视图」，
    // 它没有侧栏可切；点亮某个活动项只会让侧栏换成无关列表（与 /404 那次事故同源）。
    // 无主 = 三处都不表态，正是这里要的行为。豁免名单因此比原来多一条。
    const UNOWNED = ['/404', '/500', '/browser/:tabId'];
    const absolute = routeEntries
      .filter((r) => !isRedirectOnly(r))
      .map((r) => r.path)
      .filter((p): p is string => typeof p === 'string' && p.startsWith('/'));
    const orphans = absolute.filter((p) => matchActivityId(p) === null && !UNOWNED.includes(p));
    expect(orphans, `这些路由没有任何活动项认领：${orphans.join(', ')}`).toEqual([]);
    // 反向也要成立：登记成「无主」的几条真该无主，别哪天给它们配了归属还留着豁免名单
    for (const p of UNOWNED) expect(matchActivityId(p), `${p} 已有归属，该从豁免名单删掉`).toBeNull();
  });

  it('旧地址重定向：每个源都是纯重定向，且目标真实存在、有活动归属', () => {
    // 旧路径（例：/model-config）只是"送客"，不该逼着活动栏给它编归属；
    // 但它的目标必须是真页面并且有人认领，否则用户从旧地址进来照样落到无主页/兜底页。
    const problems: string[] = [];
    for (const [from, to] of Object.entries(LEGACY_PATH_REDIRECTS)) {
      const entry = routeEntries.find((r) => r.path === from);
      if (!entry) problems.push(`${from} 没有登记进路由表`);
      else if (!isRedirectOnly(entry)) problems.push(`${from} 不是纯重定向条目`);
      else if (entry.element?.props?.to !== to) problems.push(`${from} 的重定向目标不是 ${to}`);
      if (matchActivityId(to) === null) problems.push(`${to} 没有任何活动项认领`);
    }
    expect(problems, problems.join('；')).toEqual([]);
  });

  it('章节编辑器与工具页都归作品组（tools 活动项已撤）', () => {
    expect(matchActivityId('/chapters/42')).toBe('novels');
    expect(matchActivityId('/chapters/bridge-42/tools/graph')).toBe('novels');
    expect(matchActivityId('/incubate/ip_1/workspace')).toBe('incubation');
    expect(matchActivityId('/fusion/fs_9')).toBe('materials');
  });

  it('视图归属只由 pathname 决定（不再收 query 参数）', () => {
    // 曾经「质检」靠 ?view=quality 承载，matchActivityId 因此收第二个参数，
    // 副作用是同一页面换个 query 就换侧栏。该项已移除，这里钉住签名只剩 pathname。
    expect(matchActivityId.length).toBe(1);
    expect(matchActivityId('/ai/skills')).toBe('system');
    // 学习引擎已并入「素材与灵感」统一导航入口
    expect(matchActivityId('/learning')).toBe('materials');
    expect(matchActivityId('/settings')).toBe('system');
  });

  it('「创作工具」活动项已彻底移除（入口搬到面包屑行 ToolNavLinks）', () => {
    expect(findActivityItem('tools')).toBeUndefined();
  });
});

describe('历史对话（T-206 登记进导航注册表）', () => {
  it('/history 归「模型与设置」组，不再是无主地址', () => {
    // 修前 matchActivityId('/history') 是 null：壳按无主渲染
    // 「这个地址不属于任何视图，从活动栏选一个入口」，活动栏一条都不亮。
    // navigationRegistry 里早就登记了 history 项，缺的只是这里的前缀。
    expect(matchActivityId('/history')).toBe('system');
    expect(findActivityItem(matchActivityId('/history'))?.title).toBe('模型与设置');
  });

  it('侧栏入口列表引用了「历史对话」，标题与路径同源 navigationRegistry', () => {
    expect(findActivityItem('system')?.itemIds).toContain('history');
    expect(navigationItems.find((n) => n.id === 'history')).toMatchObject({
      title: '历史对话',
      path: '/history',
    });
  });

  it('侧栏图标取自图标集，不落到占位圆点', () => {
    // navIconName 没登记时返回 'circle'：入口列表里长出一个没有辨识度的圆
    expect(navIconName('history')).not.toBe('circle');
  });
});

describe('pageTabForPath（功能页标签身份）', () => {
  it('功能页按页开标签（C-4：同组子页不共享覆盖），/ai/models 归「模型与设置」', () => {
    expect(pageTabForPath('/inspirations')).toMatchObject({ key: 'page:/inspirations', id: 'materials', title: '素材与灵感' });
    expect(pageTabForPath('/market')).toMatchObject({ key: 'page:/market', id: 'market', title: 'AI 扫榜/排行榜' });
    expect(pageTabForPath('/meme3/abc')).toMatchObject({ key: 'page:/meme3/abc', id: 'materials' });
    expect(pageTabForPath('/learning')).toMatchObject({ key: 'page:/learning', id: 'materials' });
    expect(pageTabForPath('/cover')).toMatchObject({ key: 'page:/cover', id: 'cover', title: '封面创作' });
    expect(pageTabForPath('/ai/skills')).toMatchObject({ key: 'page:/ai/skills', id: 'system' });
    expect(pageTabForPath('/ai/models')).toMatchObject({ key: 'page:/ai/models', id: 'system' });
    expect(pageTabForPath('/settings')).toMatchObject({ key: 'page:/settings', id: 'system' });
    // 同组两页 key 不同，可并存
    expect(pageTabForPath('/meme3')!.key).not.toBe(pageTabForPath('/melt')!.key);
  });

  it('书架与对象页返回 null（对象页走 EditorTabRow 自己的对象标签逻辑）', () => {
    expect(pageTabForPath('/')).toBeNull();
    expect(pageTabForPath('/books/7')).toBeNull();
    expect(pageTabForPath('/chapters/42')).toBeNull();
    expect(pageTabForPath('/incubate/ip_1/workspace')).toBeNull();
    // /fusion 是独立工作区（openWorkspaceTab 自开标签），不归素材组共享
    expect(pageTabForPath('/fusion')).toBeNull();
    expect(pageTabForPath('/fusion/fs_9')).toMatchObject({ key: 'page:/fusion/fs_9', id: 'materials' });
  });
});
