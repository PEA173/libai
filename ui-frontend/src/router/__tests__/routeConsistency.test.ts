// @vitest-environment jsdom
/**
 * 路由一致性（T-208）
 *
 * 起因：某个「模型与设置」标签页恢复后主区是 404 页。根因是标签里存着已经搬家的旧路径
 * （/ai-tools/model-config），刷新后按旧路径渲染，兜底路由就接管了主区。
 *
 * 本文件用**真实的 router 配置**遍历断言三件事：
 *   f. router 里登记的每条路径都能命中自己（不是兜底 '*'），且不渲染 404 页；
 *   e. 旧路径标签会被映射到现地址，映射不到就丢弃，任何一种都不会落到 404 页；
 *   h. routePaths.ts 的清单与 routeConfig 完全一致（改了一边没改另一边即红）。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { matchRoutes } from 'react-router-dom';
import routeConfigDefault, { NOT_FOUND_VIEW } from '@/router/index';
import {
  LEGACY_PATH_REDIRECTS,
  ROUTE_PATHS,
  isRegisteredRoutePath,
  reconcileTabPaths,
  resolveRoutePath,
} from '@/router/routePaths';

type AnyRoute = {
  path?: string;
  element?: { type?: unknown; props?: { children?: { type?: unknown } } };
  children?: AnyRoute[];
};

const routeConfig = routeConfigDefault as unknown as AnyRoute[];

interface FlatRoute { path: string; route: AnyRoute }

function flatten(routes: AnyRoute[], parent = ''): FlatRoute[] {
  const out: FlatRoute[] = [];
  for (const route of routes) {
    if (!route || typeof route !== 'object' || typeof route.path !== 'string') continue;
    const abs = route.path.startsWith('/') ? route.path : `${parent}/${route.path}`;
    out.push({ path: abs, route });
    if (route.children?.length) out.push(...flatten(route.children, abs));
  }
  return out;
}

const flat = flatten(routeConfig);
const legacyKeys = new Set(Object.keys(LEGACY_PATH_REDIRECTS));

/** 这条路由是不是兜底页（path '*' 或直接把 NotFound 渲染出来） */
function isNotFoundRoute(route: AnyRoute): boolean {
  if (route.path === '*') return true;
  const el = route.element;
  if (!el) return false;
  if (el.type === NOT_FOUND_VIEW) return true;
  return el.props?.children?.type === NOT_FOUND_VIEW;
}

/** 把路由模式变成可以真的喂给 matchRoutes 的具体地址 */
function concreteUrl(path: string): string {
  const segs = path.split('/').map((seg) => (seg.startsWith(':') ? 'sample' : seg));
  return segs.join('/') || '/';
}

function matches404(url: string): boolean {
  const matched = matchRoutes(routeConfig as never, url) || [];
  if (!matched.length) return true;
  return matched.some((m) => isNotFoundRoute(m.route as unknown as AnyRoute));
}

describe('路由一致性（真实 router 配置遍历）', () => {
  it('h. routePaths 清单与 routeConfig 逐条一致（一边改了另一边没改即红）', () => {
    const declared = new Set(
      flat
        .map((r) => r.path)
        .filter((p) => !p.split('/').includes('*') && !legacyKeys.has(p)),
    );
    const listed = new Set(ROUTE_PATHS.filter((p) => !legacyKeys.has(p)));
    const missingInConfig = [...listed].filter((p) => !declared.has(p));
    const missingInList = [...declared].filter((p) => !listed.has(p));
    expect({ missingInConfig, missingInList }).toEqual({ missingInConfig: [], missingInList: [] });
  });

  it('f. 每条登记路径都能命中自己，且不渲染 404 页', () => {
    const broken: Array<{ path: string; why: string }> = [];
    for (const path of ROUTE_PATHS) {
      if (path === '/404') continue; // 兜底页自己就是 404 内容，不在此口径内
      const url = concreteUrl(path);
      const matched = matchRoutes(routeConfig as never, url) || [];
      const tail = matched[matched.length - 1];
      if (!matched.length) broken.push({ path, why: '没有任何路由匹配' });
      else if (!tail) broken.push({ path, why: '匹配结果为空' });
      else if ((tail.route as unknown as AnyRoute).path === '*') broken.push({ path, why: '落到了兜底路由' });
      else if (matched.some((m) => isNotFoundRoute(m.route as unknown as AnyRoute))) {
        broken.push({ path, why: '渲染了 404 页' });
      }
    }
    expect(broken).toEqual([]);
  });

  it('f2. 旧地址在 router 里有重定向条目，目标仍是活路由', () => {
    const problems: string[] = [];
    for (const [from, to] of Object.entries(LEGACY_PATH_REDIRECTS)) {
      const entry = flat.find((r) => r.path === from);
      if (!entry) { problems.push(`${from} 没有重定向条目`); continue; }
      if (!isRegisteredRoutePath(to)) problems.push(`${to} 不是活路由`);
      if (matches404(to)) problems.push(`${to} 会渲染 404 页`);
      if (isNotFoundRoute(entry.route)) problems.push(`${from} 的重定向条目被兜底页顶替`);
    }
    expect(problems).toEqual([]);
  });

  it('e. 旧路径标签被映射到现地址，映射不到就丢弃 —— 都不会落到 404 页', () => {
    expect(resolveRoutePath('/ai-tools/model-config')).toBe('/ai/models');
    expect(resolveRoutePath('/ai-tools/model-config?tab=providers')).toBe('/ai/models?tab=providers');
    expect(resolveRoutePath('/settings?tab=mobile')).toBe('/settings?tab=mobile');
    expect(resolveRoutePath('/this/route/never/existed')).toBeNull();

    const { keep, drop } = reconcileTabPaths([
      { key: 'page:models', path: '/ai-tools/model-config' },
      { key: 'page:settings', path: '/settings?tab=mobile' },
      { key: 'page:ghost', path: '/this/route/never/existed' },
    ]);
    expect(keep.map((t) => t.path)).toEqual(['/ai/models', '/settings?tab=mobile']);
    expect(drop).toEqual(['page:ghost']);

    // 映射后的地址必须仍然渲染出真实内容（不是 404 页）
    for (const tab of keep) {
      expect(matches404(tab.path.split('?')[0])).toBe(false);
    }
  });

  it('g. 404 兜底页只说人话：无内部路径/术语，保留返回首页，且埋了诊断日志', () => {
    const src = readFileSync(join(process.cwd(), 'src/views/NotFound.tsx'), 'utf8');
    // 先抹掉注释，只检查用户会读到的字
    const copy = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    expect(copy).toContain('页面不存在');
    expect(copy).toContain('返回首页');
    expect(copy).toMatch(/console\.warn\(/);
    expect(copy).not.toMatch(/\/ai\/|\/settings|tool_call|T-\d|routePaths/);
  });
});
