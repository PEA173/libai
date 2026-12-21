// ui-frontend/src/views/editor/__tests__/OutlineMountGuard.test.ts
/**
 * 大纲管理挂载守卫（菜单合并线B，2026-12-20）
 *
 * 大纲只留右栏一住所：悬浮面板/独立页/移侧钮已下线。
 * 本测试锁定：
 * 1. ChapterEditor 只在右栏工作台挂载 OutlineManagementPanel；
 * 2. 不得回挂悬浮面板/旧版 Outline 单列表/标题为「大纲管理」的 Drawer；
 * 3. 面板五页签（史诗时间线已下线）+ AI 细化入口 + outlines 数据源完整。
 */
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const editorSrc = readFileSync(resolve(HERE, '../ChapterEditor.tsx'), 'utf-8');
const panelSrc = readFileSync(resolve(HERE, '../OutlineManagementPanel.tsx'), 'utf-8');
const workbenchSrc = readFileSync(resolve(HERE, '../chapter/ChapterWorkbenchArea.tsx'), 'utf-8');

describe('大纲管理挂载守卫（右栏唯一住所）', () => {
  it('ChapterEditor 只在右栏挂载新版 OutlineManagementPanel', () => {
    expect(editorSrc).toContain("from './OutlineManagementPanel'");
    expect(editorSrc).toContain('<OutlineManagementPanel');
    expect(editorSrc).toContain('<ChapterWorkbenchPanel');
    // 悬浮/移侧/解除固定不得回潮
    expect(editorSrc).not.toContain('FloatingOutlinePanel');
    expect(editorSrc).not.toContain('outlineDocked');
    expect(editorSrc).not.toContain('dockedSide');
    expect(workbenchSrc).not.toContain('移至左侧');
    expect(workbenchSrc).not.toContain('解除固定');
    expect(existsSync(resolve(HERE, '../components/FloatingOutlinePanel.tsx'))).toBe(false);
    expect(existsSync(resolve(HERE, '../../../reader/pages/OutlinePage.tsx'))).toBe(false);
  });

  it('不得存在标题为"大纲管理"的 antd Drawer（旧挂载形态已移除）', () => {
    expect(editorSrc).not.toMatch(/<Drawer[\s\S]{0,600}大纲管理/);
  });

  it('ChapterEditor 不得重新引入旧版 Outline 单列表组件', () => {
    expect(editorSrc).not.toContain("from './Outline'");
    expect(editorSrc).not.toMatch(/<OutlinePanel[\s/>]/);
  });

  it('面板五页签 + 大纲 AI 细化入口 + outlines 数据源，史诗时间线不回潮', () => {
    for (const marker of ["key: 'outline'", "key: 'world'", "key: 'character'", "key: 'geography'", "key: 'factions'"]) {
      expect(panelSrc).toContain(marker);
    }
    expect(panelSrc).not.toContain("key: 'timeline'");
    expect(panelSrc).not.toContain('onOpenGeopolitics');
    expect(panelSrc).toContain('onRefine');
    expect(panelSrc).toContain('outlinesApi');
    expect(panelSrc).toContain('searchPlaceholder="搜索章节大纲与剧情线索..."');
  });

  it('旧版 Outline.tsx 不得被编辑器域内任何文件重新引用', () => {
    const editorDir = resolve(HERE, '..');
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) {
          if (name === '__tests__') continue;
          walk(p);
          continue;
        }
        if (!/\.(tsx?|jsx?)$/.test(name)) continue;
        const src = readFileSync(p, 'utf-8');
        if (/from\s+['"]\.\/Outline['"]/.test(src) || /from\s+['"]\.\.\/Outline['"]/.test(src)) {
          offenders.push(p);
        }
      }
    };
    walk(editorDir);
    expect(offenders).toEqual([]);
  });

  it('左右两栏可同时打开：无自动收栏互斥（2026-12-21 用户改口径）', () => {
    expect(editorSrc).toContain('左右两栏同时打开');
    expect(editorSrc).not.toContain('左右不双占不变量');
    expect(editorSrc).not.toMatch(
      /!workbenchCollapsed &&\s*workbenchView === 'outline' &&\s*chapterColumnOpen/,
    );
    expect(editorSrc).toContain('aria-label="收起左栏"');
    expect(editorSrc).toContain('onCollapse={() => setWorkbenchCollapsed(true)}');
    expect(editorSrc).toContain('editor-left-column-resizer');
    expect(editorSrc).toContain('P1_PANEL_LEFT_WIDTH_KEY');
    expect(editorSrc).toMatch(/onOpenWorkbench=\{\(\) => \{\s*\/\/[^\n]*\n(?:.*\n)*?\s*setWorkbenchView\('workbench'\);/);
  });
});
