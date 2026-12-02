/**
 * 上下文只能由 URL 派生，不能由 store 持有。
 * 这条测试锁的是「侧栏说一套、地址栏说一套」这一类 bug：
 * 只要 activeView / 当前作品存在第二份真相，它就一定会漂移。
 */
import { describe, it, expect } from 'vitest';
import { deriveWorkspaceContext, contextSatisfies } from '../context';

describe('deriveWorkspaceContext', () => {
  it('章节编辑器 → 作品上下文，id 为路径参数', () => {
    expect(deriveWorkspaceContext('/chapters/42')).toEqual({ kind: 'novel', id: '42' });
  });

  it('核心工具工作台 → 作品上下文', () => {
    expect(deriveWorkspaceContext('/chapters/42/tools/graph')).toEqual({ kind: 'novel', id: '42' });
  });

  it('工具路由上带 bridge- 前缀时，归一成创作库 id（否则高亮比对不上、二次转换会变成 bridge-bridge-）', () => {
    expect(deriveWorkspaceContext('/chapters/bridge-42/tools/graph')).toEqual({ kind: 'novel', id: '42' });
    expect(deriveWorkspaceContext('/chapters/bridge-42')).toEqual({ kind: 'novel', id: '42' });
  });

  it('作品设置页 → 作品上下文', () => {
    expect(deriveWorkspaceContext('/books/7/settings')).toEqual({ kind: 'novel', id: '7' });
  });

  it('孵化项目工作区 → 项目上下文（与作品同级，不是作品的子级）', () => {
    expect(deriveWorkspaceContext('/incubate/ip_01/workspace')).toEqual({ kind: 'project', id: 'ip_01' });
  });

  it('融合会话 → 会话上下文', () => {
    expect(deriveWorkspaceContext('/fusion/fs_9')).toEqual({ kind: 'session', id: 'fs_9' });
  });

  it('新建孵化入口 /incubate 无项目 id → 无上下文（不能误判成 id 为空的 project）', () => {
    expect(deriveWorkspaceContext('/incubate')).toEqual({ kind: 'none', id: null });
  });

  it('全局工具页 → 无上下文', () => {
    expect(deriveWorkspaceContext('/market')).toEqual({ kind: 'none', id: null });
    expect(deriveWorkspaceContext('/settings')).toEqual({ kind: 'none', id: null });
  });

  it('书架带 tab 参数时 pathname 不含 query，仍为无上下文', () => {
    expect(deriveWorkspaceContext('/')).toEqual({ kind: 'none', id: null });
  });
});

/**
 * contextSatisfies 是活动栏灰显的依据：判错一次，用户要么点到空壳视图，
 * 要么在明明有上下文的时候被拦住。这里锁它的三个边界。
 */
describe('contextSatisfies', () => {
  it('未声明要求 → 任何上下文都可访问', () => {
    expect(contextSatisfies({ kind: 'none', id: null }, undefined)).toBe(true);
    expect(contextSatisfies({ kind: 'novel', id: '42' }, undefined)).toBe(true);
  });

  it('kind 匹配但 id 为 null → 不可访问（防止拼出 /chapters/null 这种坏 URL）', () => {
    expect(contextSatisfies({ kind: 'novel', id: null }, 'novel')).toBe(false);
  });

  it('kind 不匹配 → 不可访问，即使另一边有 id', () => {
    expect(contextSatisfies({ kind: 'project', id: 'ip_1' }, 'novel')).toBe(false);
    expect(contextSatisfies({ kind: 'novel', id: '42' }, 'project')).toBe(false);
  });

  it('kind 与 id 都齐 → 可访问', () => {
    expect(contextSatisfies({ kind: 'novel', id: '42' }, 'novel')).toBe(true);
  });
});
