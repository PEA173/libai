import { describe, expect, it, vi } from 'vitest';

const store = new Map<string, string>();
vi.stubGlobal('localStorage', {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => { store.set(k, v); },
  clear: () => store.clear(),
});
import { loadReadingPrefs, resolveReadingTheme, saveReadingPrefs } from '../readingPrefs';
import { normalizeSettingsTab, SETTINGS_SECTIONS } from '../../settings/settingsNav';

describe('readingPrefs 唯一真源', () => {
  it('默认跟随全局、字号 18', () => {
    store.clear();
    expect(loadReadingPrefs()).toEqual({ fontSize: 18, themeMode: 'follow' });
    expect(resolveReadingTheme('follow', true)).toBe('dark');
    expect(resolveReadingTheme('follow', false)).toBe('light');
  });
  it('单独覆盖不随全局，字号夹在 14-28', () => {
    saveReadingPrefs({ fontSize: 99, themeMode: 'eye' });
    expect(loadReadingPrefs().themeMode).toBe('eye');
    expect(loadReadingPrefs().fontSize).toBe(28);
    expect(resolveReadingTheme('eye', true)).toBe('eye');
  });
});

describe('设置分区合并后旧深链', () => {
  it('分区收为 9 个，旧 key 重定向不落错页', () => {
    expect(SETTINGS_SECTIONS).toHaveLength(9);
    expect(normalizeSettingsTab('fonts')).toBe('general');
    expect(normalizeSettingsTab('shortcuts')).toBe('general');
    expect(normalizeSettingsTab('assistant_mode')).toBe('agent_security');
    expect(normalizeSettingsTab('obsidian')).toBe('aris');
  });
});
