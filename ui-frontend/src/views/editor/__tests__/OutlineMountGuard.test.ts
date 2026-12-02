// ui-frontend/src/views/editor/__tests__/OutlineMountGuard.test.ts
/**
 * 大纲管理挂载守卫（P0 UI 回归 tripwire）
 *
 * 背景：曾出现"大纲管理"入口被挂回旧版单列表组件（Outline.tsx Drawer），
 * 而新版 OutlineManagementPanel（大纲/世界观/人设/物品 + AI 细化）零引用沦为死代码。
 * 后经用户截图确认：真新版 = 悬浮形态挂载（目录与正文之间，无 mask，
 * 左右可锚定），而非左侧抽屉。
 *
 * 本测试锁定：
 * 1. ChapterEditor 必须以悬浮浮层挂载新版 OutlineManagementPanel（并支持 dock 到工作台）；
 * 2. 不得存在标题为"大纲管理"的 antd Drawer（旧挂载形态）；
 * 3. 不得重新引入旧版 Outline 单列表组件；
 * 4. 新版面板四 Tab + AI 细化入口 + outlines 数据源必须完整。
 *
 * 真实渲染证明见 e2e/outline-panel-regression.spec.ts（真实浏览器 DOM + 截图）。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const editorSrc = readFileSync(resolve(HERE, '../ChapterEditor.tsx'), 'utf-8');
const floatingSrc = readFileSync(resolve(HERE, '../components/FloatingOutlinePanel.tsx'), 'utf-8');
const panelSrc = readFileSync(resolve(HERE, '../OutlineManagementPanel.tsx'), 'utf-8');

describe('大纲管理挂载守卫（防旧版回挂回归）', () => {
  it('ChapterEditor 必须以悬浮浮层挂载新版 OutlineManagementPanel', () => {
    expect(editorSrc).toContain("from './OutlineManagementPanel'");
    expect(editorSrc).toContain('<OutlineManagementPanel');
    expect(floatingSrc).toContain('data-testid="outline-float-panel"');
    // 位置切换从「左/右」改成「浮层 ↔ 固定到工作台」：浮层传 onDock，
    // dock 态传 docked，两处挂载都必须还在。
    expect(floatingSrc).toContain('onDock={handleOutlineDock}');
    expect(editorSrc).toContain('docked');
    // 老的 onTogglePosition / isOnLeft 是一对没有调用方的死 props（面板里那段
    // UI 因 && onTogglePosition 永不渲染），已删除；重新出现说明有人补回了半截控件。
    expect(editorSrc).not.toContain('onTogglePosition');
    expect(panelSrc).not.toContain('onTogglePosition');
  });

  it('悬浮面板必须支持鼠标拖拽移动（拖柄 + 自由定位 + 回锚定）', () => {
    expect(panelSrc).toContain('data-drag-handle');
    expect(editorSrc).toContain('outlineFreePos');
    expect(editorSrc).toContain('handleOutlineDragStart');
    expect(editorSrc).toContain('outlinePanelRef');
  });

  it('不得存在标题为"大纲管理"的 antd Drawer（旧挂载形态已移除）', () => {
    expect(editorSrc).not.toMatch(/<Drawer[\s\S]{0,600}大纲管理/);
  });

  it('ChapterEditor 不得重新引入旧版 Outline 单列表组件', () => {
    expect(editorSrc).not.toContain("from './Outline'");
    expect(editorSrc).not.toMatch(/<OutlinePanel[\s/>]/);
  });

  it('新版面板必须保留核心 Tab + 大纲 AI 细化入口 + outlines 数据源', () => {
    for (const marker of ["key: 'outline'", "key: 'world'", "key: 'character'", "key: 'geography'", "key: 'timeline'", "key: 'factions'"]) {
      expect(panelSrc).toContain(marker);
    }
    expect(panelSrc).toContain('onRefine');
    expect(panelSrc).toContain('outlinesApi');
    expect(panelSrc).toContain('searchPlaceholder="搜索章节大纲与剧情线索..."');
    expect(panelSrc).toContain('onDock');
  });

  it('旧版 Outline.tsx 不得被编辑器域内任何文件重新引用', () => {
    // 递归扫描 views/editor 下所有 ts/tsx，禁止出现对旧版单列表组件的引用。
    // （components/incubation/OutlinePanel 是孵化阶段编辑器，另一领域组件，不在此列。）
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
});
