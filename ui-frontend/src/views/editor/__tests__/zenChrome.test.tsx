// @vitest-environment jsdom
/**
 * 沉浸顶栏检查（2026-12-21）：胶囊七项逐个核。
 * 根因：沉浸层 z=topmost(2100) 压过抽屉(1010)/插件(1002)/外观浮层/message，
 * 沉浸里点细纲/时间线/插件/外观全开在沉浸层底下；胶囊贴右上压桌面窗口按钮；
 * 排版只有保格式一档；Esc 开着抽屉会连沉浸一起退。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { DS_Z } from '../../../design-system/tokens/layers';

const editorSrc = readFileSync(resolve(__dirname, '../ChapterEditor.tsx'), 'utf-8');
const cssSrc = readFileSync(
  resolve(__dirname, '../../../design-system/components.css'),
  'utf-8',
);

describe('沉浸顶栏', () => {
  it('沉浸层低于抽屉/插件/浮层，高于顶栏与悬浮球', () => {
    expect(editorSrc).toContain('zIndex: DS_Z.fab');
    expect(editorSrc).not.toMatch(/isZenMode[\s\S]{0,400}zIndex: DS_Z\.topmost/);
    expect(DS_Z.fab).toBeLessThan(DS_Z.modal); // 插件抽屉 1002
    expect(DS_Z.fab).toBeLessThan(DS_Z.antdPopupBase); // antd 抽屉/浮层 1010
    expect(DS_Z.fab).toBeGreaterThan(DS_Z.assistantBall);
    expect(DS_Z.fab).toBeGreaterThan(DS_Z.topbar);
  });

  it('桌面版胶囊避让窗口按钮，窄窗不裁字', () => {
    expect(cssSrc).toContain("[data-electron-shell='true'] .ds-zen-chrome");
    expect(cssSrc).toMatch(/\[data-electron-shell='true'\] \.ds-zen-chrome \{\s*top: 52px;/);
    expect(cssSrc).toContain('max-width: calc(100vw - 32px)');
    expect(cssSrc).toContain('.ds-zen-chrome .ant-btn { flex-shrink: 0;');
  });

  it('智能排版双档齐全（保格式/清格式可撤销）', () => {
    expect(editorSrc).toContain("label: '智能排版（保格式）'");
    expect(editorSrc).toContain("label: '智能排版（段落+标点，清加粗/标题/列表，可撤销）'");
    expect(editorSrc).toContain("handleFormatOneClick('full')");
  });

  it('Esc 先关抽屉再退沉浸', () => {
    const esc = editorSrc.slice(editorSrc.indexOf("useRegisterShortcutHandler('editor.esc'"));
    const drawerAt = esc.indexOf('threeTierDrawerOpen');
    const zenAt = esc.indexOf('if (isZenMode)');
    expect(drawerAt).toBeGreaterThan(-1);
    expect(zenAt).toBeGreaterThan(drawerAt);
    for (const name of ['worldTimelineDrawerOpen', 'pluginDrawerOpen']) {
      expect(esc.indexOf(name)).toBeLessThan(zenAt);
    }
  });

  it('保存按钮保存中禁用并明示', () => {
    expect(editorSrc).toContain("disabled={saveStatus === 'saving'}");
    expect(editorSrc).toContain("saveStatus === 'saving' ? '保存中…' : '保存'");
  });
});
