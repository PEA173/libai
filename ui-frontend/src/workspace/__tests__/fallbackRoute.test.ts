// @vitest-environment jsdom
/**
 * 404 兜底路由的顺序契约。
 *
 * react-router 按声明顺序取第一条匹配的 route，所以 `path: '*'` 一旦排在任何真实路径
 * 之前，就会把整张路由表吞掉——而它在页面上的表现只是「内容区变成兜底页」，
 * 不报错、不红屏，tsc 也照过。这类事故只能靠钉顺序来防。
 * 真实渲染由 e2e/404-fallback.spec.ts 负责，这里只管路由表本身的结构。
 */
import { describe, it, expect } from 'vitest';
import routeConfig from '@/router/index';

const FALLBACK_PATH = '*';

/** 顶层路由的 path（meme3 的子路由不在本契约范围内，兜底只可能是顶层最后一条） */
function topLevelPaths(): (string | undefined)[] {
  return routeConfig.map((r) => r.path);
}

describe('404 兜底路由', () => {
  it('路由表里存在且只存在一条 path === "*" 的兜底项', () => {
    const paths = topLevelPaths();
    expect(paths.filter((p) => p === FALLBACK_PATH)).toHaveLength(1);
  });

  it('兜底项是数组最后一条，它后面不允许再挂任何真实路径', () => {
    const lastIndex = routeConfig.length - 1;
    expect(topLevelPaths()[lastIndex]).toBe(FALLBACK_PATH);
    // '*' 之后的路径永远命中不到：这条断言保证没人往兜底下面补路由
    const afterFallback = routeConfig.slice(lastIndex + 1);
    expect(afterFallback).toHaveLength(0);
  });
});
