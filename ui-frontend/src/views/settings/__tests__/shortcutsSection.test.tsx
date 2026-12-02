// @vitest-environment jsdom
/* ========================================
 * T-473 · 审计 D1-4：设置页「快捷键」分区 = 可搜索清单 + 改键 + 冲突拒绝
 *
 * 钉住四件事：
 * - 清单按分组展示、显示当前生效组合与来源（默认/自定义）、可按功能或按键搜；
 * - 改键走注册表（不是本地另存一份键位）：录制 -> 覆盖表 -> localStorage；
 * - 撞别人的组合时**拒绝保存**并给中性提示（不指认是谁占了、不落盘）；
 * - Esc 取消录制，恢复默认 = 删覆盖项。
 * ======================================== */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { ShortcutsSection } from '../ShortcutsSection';
import { useSettingsStore, SETTINGS_STORAGE_KEY } from '@/stores/useSettingsStore';
import {
  SHORTCUT_CONFLICT_HINT,
  SHORTCUTS_EMPTY,
  SHORTCUT_SOURCE_CUSTOM,
  SHORTCUT_SOURCE_DEFAULT,
} from '@/design-system/copy/plainCopy';

function readPersistedOverrides(): Record<string, string> {
  const raw = window.localStorage.getItem(SETTINGS_STORAGE_KEY);
  if (!raw) return {};
  try {
    return JSON.parse(raw)?.state?.shortcutOverrides ?? {};
  } catch {
    return {};
  }
}

beforeEach(() => {
  window.localStorage.clear();
  useSettingsStore.setState({ shortcutOverrides: {} });
});

describe('T-473 ⑦ 清单页：分组 / 来源 / 可搜索', () => {
  it('分组展示全部快捷键，每条都显示当前生效组合与「默认」来源', () => {
    render(<ShortcutsSection />);
    expect(screen.getByTestId('shortcut-group-导航')).toBeInTheDocument();
    expect(screen.getByTestId('shortcut-group-视图')).toBeInTheDocument();
    // 默认组合按平台格式化：注册表里存 Mod+Shift+P，非 mac 显示 Ctrl+Shift+P
    expect(screen.getByTestId('shortcut-combo-palette.open').textContent).toBe('Ctrl+Shift+P');
    expect(screen.getByTestId('shortcut-combo-settings.open').textContent).toBe('Ctrl+,');
    for (const id of ['palette.open', 'settings.open', 'shortcuts.help', 'workbench.console.toggle', 'layout.sidebar.toggle']) {
      expect(screen.getByTestId('shortcut-source-' + id).textContent).toBe(SHORTCUT_SOURCE_DEFAULT);
    }
  });

  it('搜索按功能名过滤，按键串也能搜到', () => {
    render(<ShortcutsSection />);
    fireEvent.change(screen.getByTestId('shortcut-search'), { target: { value: '控制台' } });
    expect(screen.getByTestId('shortcut-row-workbench.console.toggle')).toBeInTheDocument();
    expect(screen.queryByTestId('shortcut-row-palette.open')).toBeNull();
    // 搜按键串（格式化后的展示形态）
    fireEvent.change(screen.getByTestId('shortcut-search'), { target: { value: 'ctrl+b' } });
    expect(screen.getByTestId('shortcut-row-layout.sidebar.toggle')).toBeInTheDocument();
    expect(screen.queryByTestId('shortcut-row-settings.open')).toBeNull();
    // 搜不到给一句人话，不是空白
    fireEvent.change(screen.getByTestId('shortcut-search'), { target: { value: 'zzz' } });
    expect(screen.getByText(SHORTCUTS_EMPTY)).toBeInTheDocument();
  });
});

describe('T-473 ⑥ 改键：录制 -> 持久化 -> 刷新后仍是新组合', () => {
  it('录制 Ctrl+J 后落 localStorage，重新 hydrate 仍是 Ctrl+J，来源变「自定义」', async () => {
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-settings.open'));
    const recorder = screen.getByTestId('shortcut-recording-settings.open');
    fireEvent.keyDown(recorder, { key: 'j', ctrlKey: true });

    expect(screen.getByTestId('shortcut-combo-settings.open').textContent).toBe('Ctrl+J');
    expect(screen.getByTestId('shortcut-source-settings.open').textContent).toBe(SHORTCUT_SOURCE_CUSTOM);
    // 落盘：设置沿用现有持久化（settings-storage）
    expect(readPersistedOverrides()['settings.open']).toBe('Mod+J');

    // 模拟刷新（顺序要紧）：先抄下改键那一刻的存档，再清内存（清内存会顺手
    // 把空表写回 localStorage），把存档放回去，最后按它重新 hydrate。
    const snapshot = window.localStorage.getItem(SETTINGS_STORAGE_KEY)!;
    useSettingsStore.setState({ shortcutOverrides: {} });
    window.localStorage.setItem(SETTINGS_STORAGE_KEY, snapshot);
    await useSettingsStore.persist.rehydrate();
    expect(useSettingsStore.getState().shortcutOverrides['settings.open']).toBe('Mod+J');
  });

  it('先到的「只按下 Ctrl」不结束录制（真浏览器按 Ctrl+J 会先发一条 Control）', () => {
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-settings.open'));
    const recorder = screen.getByTestId('shortcut-recording-settings.open');
    fireEvent.keyDown(recorder, { key: 'Control', ctrlKey: true });
    // 仍在录制态，什么都没存
    expect(screen.getByTestId('shortcut-recording-settings.open')).toBeInTheDocument();
    expect(readPersistedOverrides()['settings.open']).toBeUndefined();
    // 接着才是真键位
    fireEvent.keyDown(recorder, { key: 'j', ctrlKey: true });
    expect(screen.getByTestId('shortcut-combo-settings.open').textContent).toBe('Ctrl+J');
  });

  it('Esc 取消录制：不落盘、不改组合', () => {
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-palette.open'));
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-palette.open'), { key: 'Escape' });
    expect(screen.queryByTestId('shortcut-recording-palette.open')).toBeNull();
    expect(screen.getByTestId('shortcut-combo-palette.open').textContent).toBe('Ctrl+Shift+P');
    expect(readPersistedOverrides()['palette.open']).toBeUndefined();
  });

  it('恢复默认 = 删覆盖项，来源回「默认」', () => {
    useSettingsStore.getState().setShortcutOverride('palette.open', 'Mod+K');
    render(<ShortcutsSection />);
    expect(screen.getByTestId('shortcut-source-palette.open').textContent).toBe(SHORTCUT_SOURCE_CUSTOM);
    fireEvent.click(screen.getByTestId('shortcut-reset-palette.open'));
    expect(screen.getByTestId('shortcut-source-palette.open').textContent).toBe(SHORTCUT_SOURCE_DEFAULT);
    expect(screen.getByTestId('shortcut-combo-palette.open').textContent).toBe('Ctrl+Shift+P');
    expect(readPersistedOverrides()['palette.open']).toBeUndefined();
  });
});

describe('T-473 ⑧ 冲突：同一组合不能给两条用', () => {
  it('把「打开设置」改成命令面板的 Ctrl+Shift+P => 拒绝保存 + 中性提示', () => {
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-settings.open'));
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-settings.open'), { key: 'P', ctrlKey: true, shiftKey: true });

    // 中性提示：不出现「命令面板」这类指认，也不回显内部 id
    const hint = screen.getByTestId('shortcut-hint');
    expect(hint.textContent).toBe(SHORTCUT_CONFLICT_HINT);
    expect(hint.textContent).not.toMatch(/palette|命令面板|settings\.open/);
    // 拒绝保存：仍在录制态，组合与存档都没变
    expect(screen.getByTestId('shortcut-recording-settings.open')).toBeInTheDocument();
    expect(readPersistedOverrides()['settings.open']).toBeUndefined();
    expect(useSettingsStore.getState().shortcutOverrides['settings.open']).toBeUndefined();
    // 取消后组合仍是默认值
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-settings.open'), { key: 'Escape' });
    expect(screen.getByTestId('shortcut-combo-settings.open').textContent).toBe('Ctrl+,');
  });

  it('撞的是别人改过之后的组合，也照样拒绝（按有效组合比，不是按默认比）', () => {
    useSettingsStore.getState().setShortcutOverride('palette.open', 'Mod+K');
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-settings.open'));
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-settings.open'), { key: 'k', ctrlKey: true });
    expect(screen.getByTestId('shortcut-hint').textContent).toBe(SHORTCUT_CONFLICT_HINT);
    expect(useSettingsStore.getState().shortcutOverrides['settings.open']).toBeUndefined();
  });

  it('裸字母不给存（会让打字就触发），提示换成「带上修饰键」', () => {
    render(<ShortcutsSection />);
    fireEvent.click(screen.getByTestId('shortcut-record-palette.open'));
    fireEvent.keyDown(screen.getByTestId('shortcut-recording-palette.open'), { key: 'a' });
    expect(screen.getByTestId('shortcut-hint').textContent).toMatch(/Ctrl|Alt|F1/);
    expect(readPersistedOverrides()['palette.open']).toBeUndefined();
    expect(within(screen.getByTestId('shortcut-row-palette.open')).getByTestId('shortcut-recording-palette.open')).toBeInTheDocument();
  });
});
