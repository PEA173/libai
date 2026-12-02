/**
 * 孵化项目「显示名」纪律守卫（纯源码扫描）
 *
 * 为什么要有这条：同一个项目在 2026-10-04 被实测到有两张脸——侧栏行写
 * 《末日供应商：我卖方案给全小区》，标题栏命令中心 / 面包屑 / 标签行 / 各条 toast
 * 写「新建孵化项目」（那是从没改过的默认项目名）。根因不是某处写错，而是
 * `project_name`（存储字段）和 `projectDisplayName`（给用户看的名字）两把尺并存，
 * 谁都可以顺手拿前者。所以：
 *
 *  1. 任何**新增**的 `project_name` 引用都必须进白名单并写清理由，否则红——
 *     白名单里每一条都是"这里确实在处理存储字段/代生成名字"，不是显示；
 *  2. 唯一允许把 `project_name` 摆给用户看的地方，是删除确认框里那行
 *     「侧栏显示名：xxx」——它的职责恰恰是交代"两个名字为什么不一样"；
 *  3. `projectDisplayName` 的口径本身钉死：书名 → 项目名 → 「未命名」。
 *
 * 没测到的部分（别把这条当"页面上已验证"）：各表面在真浏览器里到底渲染成什么，
 * 由 `ShellWiring.test.tsx` 的「同一个项目在标签行与标题栏只许有一个名字」钉，
 * 那条会在把两处任一尺改回 `project_name` 时立刻红。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { projectDisplayName } from '../projectDelete';
import type { IncubationProject } from '@/types/incubation';

/** 扫描根必须是整个 src：上一版写成 ../.. 只到 src/components，views/stores 全在盲区里 */
const SRC = resolve(__dirname, '../../../');

/** 白名单：文件 → 允许出现 `project_name` 的行内特征 + 为什么允许 */
const ALLOW: Array<{ file: string; needle: string; reason: string }> = [
  {
    file: 'components/incubation/projectDelete.ts',
    needle: "return (p.blueprint?.title || '').trim() || stripAutoSuffix(p.project_name || '').trim()",
    reason: '显示名规则的唯一定义处本身',
  },
  {
    file: 'components/incubation/projectDelete.ts',
    needle: '侧栏显示名：',
    reason: '删除确认框刻意补一行原名，用来交代两个名字为什么不一样',
  },
  {
    file: 'components/incubation/projectDelete.ts',
    needle: 'const rawName = stripAutoSuffix(p.project_name',
    reason: 'T-212：删除框里的「原名」也剥掉系统序号，读的是存储字段但不是直接显示',
  },
  {
    file: 'components/layout/sidebarViews/ProjectListView.tsx',
    needle: '// 侧栏以前只读 project_name',
    reason: '注释，不是取值',
  },
  { file: 'api/fusion.ts', needle: 'payload: { project_id: string; project_name?: string }', reason: '请求体字段名' },
  {
    file: 'stores/useFusionStore.ts',
    needle: 'apiIncubate(blueprint.id, { project_id: projectId, project_name: projectName })',
    reason: '写给后端的字段，不是标签',
  },
  { file: 'stores/useIncubationStore.ts', needle: 'uniqueName(', reason: '代生成项目名（写路径），本来就该动这个字段' },
  { file: 'stores/useIncubationStore.ts', needle: 'project_name: trimmed', reason: '用户重命名写入' },
  { file: 'stores/useIncubationStore.ts', needle: '.map((p) => p.project_name)', reason: '取重名参照集' },
  { file: 'stores/useIncubationStore.ts', needle: "project_name: uniqueName('新建孵化项目'", reason: '新建时 mint 默认名' },
  { file: 'stores/useIncubationStore.ts', needle: "uniqueName('未命名孵化项目'", reason: '空名回退时 mint' },
  { file: 'stores/useIncubationStore.ts', needle: ' 副本', reason: '复制时基于原名生成新名' },
  { file: 'types/incubation.ts', needle: 'project_name: string;', reason: '字段定义本身' },
  {
    file: 'utils/incubationToNovel.ts',
    needle: 'stripAutoSuffix(project.project_name).trim() ||',
    reason: '转作品时的书名回退（写出去的新作品标题，不是界面标签）',
  },
  { file: 'views/bookshelf/Bookshelf.tsx', needle: 'setRenameDraft(p.project_name)', reason: '重命名框回填的是原始字段' },
  {
    file: 'views/incubation/IncubationWorkspace.tsx',
    needle: 'setRenameDraft(project?.project_name',
    reason: '重命名框回填的是原始字段',
  },
  {
    file: 'views/fusion/FusionWorkspace.tsx',
    needle: 'incubate(target.project_id, target.project_name)',
    reason: '传给后端的 project_name 字段（改成书名会把项目重命名）',
  },
  {
    file: 'views/inspiration/InspirationBox.tsx',
    needle: 'project_name: name,',
    reason: '从灵感新建项目时写入的初始名',
  },
  {
    file: 'components/ranking/CreationTrendPanel.tsx',
    needle: 'project_name: fullTitle,',
    reason: '从风向新建项目时写入的初始名',
  },
  {
    file: 'views/fusion/FusionWorkspace.tsx',
    needle: 'project_name: projectName,',
    reason: '从融合台生成项目时写入的初始名',
  },
  {
    file: 'views/market/MarketRadar.tsx',
    needle: 'project_name: fullTitle,',
    reason: '从行情雷达榜单新建项目时写入的初始名',
  },
  {
    file: 'views/ranking/Ranking.tsx',
    needle: 'project_name: fullTitle,',
    reason: '从榜单新建项目时写入的初始名',
  },
];

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === '__tests__' || name === 'node_modules') continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else if (/\.tsx?$/.test(name)) out.push(p);
  }
  return out;
}

/** 扫出一段源码里所有 `project_name` 引用，并标出白名单没覆盖的 */
export function findRawNameRefs(text: string, relFile: string) {
  const hits: Array<{ line: number; code: string; allowed: boolean; reason?: string }> = [];
  text.split('\n').forEach((ln, i) => {
    if (!ln.includes('project_name')) return;
    const hit = ALLOW.find((a) => a.file === relFile && ln.includes(a.needle));
    hits.push({ line: i + 1, code: ln.trim(), allowed: !!hit, reason: hit?.reason });
  });
  return hits;
}

describe('孵化项目显示名纪律', () => {
  it('扫描函数能抓到未授权的 project_name（负控制，不靠真改代码来验守卫）', () => {
    const bad = findRawNameRefs('      message.success(`已删除孵化项目「${p.project_name}」`);', 'views/SomePage.tsx');
    expect(bad).toHaveLength(1);
    expect(bad[0].allowed).toBe(false);

    const inAllowList = findRawNameRefs(
      "  return (p.blueprint?.title || '').trim() || stripAutoSuffix(p.project_name || '').trim() || '未命名';",
      'components/incubation/projectDelete.ts',
    );
    expect(inAllowList[0].allowed).toBe(true);

    // 白名单是"文件 + 行内特征"两段都命中才算放行：换个文件用同一行照样红
    expect(findRawNameRefs("  return (p.blueprint?.title || '').trim() || p.project_name;", 'views/Other.tsx')[0].allowed).toBe(false);
  });

  it('全库没有一处未授权的 project_name 引用', () => {
    const files = walk(SRC).map((abs) => abs.slice(SRC.length + 1).replace(/\\/g, '/'));
    // 先钉扫描范围：根目录一旦算错（曾经只到 src/components），这条会"全绿"但其实什么都没看
    expect(files.length).toBeGreaterThan(200);
    for (const must of ['stores/useIncubationStore.ts', 'views/bookshelf/Bookshelf.tsx', 'components/layout/WorkbenchToolbar.tsx']) {
      expect(files, `扫描根漏了 ${must}`).toContain(must);
    }
    const offenders: string[] = [];
    for (const abs of walk(SRC)) {
      const rel = abs.slice(SRC.length + 1).replace(/\\/g, '/');
      for (const h of findRawNameRefs(readFileSync(abs, 'utf-8'), rel)) {
        if (!h.allowed) offenders.push(`${rel}:${h.line}  ${h.code}`);
      }
    }
    expect(offenders, `显示名只许走 projectDisplayName（要动字段就进白名单并写清理由）：\n${offenders.join('\n')}`).toEqual([]);
  });

  it('口径钉死：书名 → 项目名 → 「未命名」，空白书名不算书名', () => {
    const p = (over: Partial<IncubationProject>) => ({ project_name: '新建孵化项目', ...over }) as IncubationProject;
    expect(projectDisplayName(p({ blueprint: { title: '末日供应商' } as never }))).toBe('末日供应商');
    expect(projectDisplayName(p({ blueprint: { title: '   ' } as never }))).toBe('新建孵化项目');
    expect(projectDisplayName(p({ blueprint: undefined, project_name: '   ' }))).toBe('未命名');
    expect(projectDisplayName(p({ project_name: '' }))).toBe('未命名');
  });
});
