// @vitest-environment node
/**
 * 导航目标必须落得到一条真实路由（棘轮式守卫）
 *
 * 起因：书架上「创作来源处理」状态的卡片 `navigate('/incubate/:id/process')`，
 * 而路由表里从来没有这条 → 点进去就是 404 页（`path:'*'` 兜底之后从"空白"变成"看得见"）。
 * 这类错静态类型查不出来（就是个字符串），运行时也不报错，只有用户点得到。
 *
 * 口径：扫 src 下所有 `navigate('/…')` 与 `to="/…"` 字面量，把 `${}` 参数段换成占位符，
 * 逐条对到 router 声明的路径上。命中不了就进基线；**基线只许变短，不许变长**。
 * 新增一条打不进基线的死链 → 本用例红。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/** 已知且已定性的死链：路径 → 为什么还没修。空基线 = 一条死链都没有，新增即红。 */
const BASELINE: Record<string, string> = {};

function declaredRoutes(): string[] {
  const src = readFileSync(join(process.cwd(), 'src/router/index.tsx'), 'utf8');
  const out: string[] = [];
  let parent = '';
  for (const line of src.split('\n')) {
    const m = /path:\s*'([^']*)'/.exec(line);
    if (!m) continue;
    const p = m[1];
    if (p === '*') continue;
    if (p.startsWith('/')) {
      parent = p === '/' ? '' : p.replace(/\/$/, '');
      out.push(p);
    } else if (p) {
      // 嵌套子路由（/meme3 的 workshop/space/apply/incubation）
      out.push(`${parent}/${p}`);
    }
  }
  return out;
}

function toRegex(path: string): RegExp {
  const segs = path.split('/').map((s) => (s.startsWith(':') ? '[^/]+' : s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  return new RegExp('^' + segs.join('/') + '/?$');
}

function sourceFiles(dir: string, acc: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (['node_modules', 'dist', '__tests__'].includes(name)) continue;
      sourceFiles(p, acc);
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
      const posix = p.replace(/\\/g, '/');
      if (posix.endsWith('src/router/index.tsx')) continue;
      acc.push(p);
    }
  }
  return acc;
}

describe('导航目标对得上路由表', () => {
  const routes = declaredRoutes().map(toRegex);

  it('路由表本身被解析出来了（解析坏掉时别把死链全放过去）', () => {
    // 下限而不是精确值：活动栏增删、功能增删都会改变这个数，
    // 它的唯一职责是抓「路由表没解析出来」这种全员放行的崩法。
    // 2026-09-30 删掉创作流水线七页后由 40+ 降到 36，阈值同步下调。
    expect(declaredRoutes().length).toBeGreaterThan(30);
  });

  it('每个字面导航目标都能命中一条路由，新增死链为 0', () => {
    const offenders = new Map<string, string[]>();

    for (const file of sourceFiles(join(process.cwd(), 'src'))) {
      const lines = readFileSync(file, 'utf8').split('\n');
      lines.forEach((line, i) => {
        for (const m of line.matchAll(/(?:navigate\(\s*|to=\{?\s*)["'`](\/[^"'`?#]*)/g)) {
          const target = m[1].replace(/\$\{[^}]*\}/g, 'X');
          if (target === '/' || target.startsWith('//')) continue;
          if (routes.some((re) => re.test(target))) continue;
          const key = target;
          if (!offenders.has(key)) offenders.set(key, []);
          offenders.get(key)!.push(`${file.replace(process.cwd() + '/', '')}:${i + 1}`);
        }
      });
    }

    const found = [...offenders.keys()];
    const added = found.filter((p) => !(p in BASELINE));
    // 死链被修掉后要收紧基线，别让它变成"永远绿"
    const stale = Object.keys(BASELINE).filter((p) => !found.includes(p));

    expect({ added, staleFixedSoRemoveFromBaseline: stale }).toEqual({
      added: [],
      staleFixedSoRemoveFromBaseline: [],
    });
  });
});
