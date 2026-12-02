// @vitest-environment jsdom
/**
 * T-469 · 主题三档（审计 D1-1 / D1-2）
 *
 * a. 三档存在、默认 system，且 system 按系统偏好解析（参数化）
 * b. 显式 light/dark 不被系统切换覆盖（老用户的选择不会被重置）
 * 迁移：老持久化（只有两档 theme）要映射成显式选择；完全没有才落到 system
 *
 * 断言落在 store 的真实状态迁移上，不靠读源码猜行为。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import {
  THEME_MODE_DEFAULT,
  isThemeMode,
  resolveThemeMode,
  systemPrefersDark,
  type ThemeMode,
} from '../useSettingsStore';

const STORAGE_KEY = 'settings-storage-v9.3';

type FakeMql = {
  matches: boolean;
  listeners: Array<(e: { matches: boolean }) => void>;
  addEventListener: (t: string, fn: (e: { matches: boolean }) => void) => void;
  removeEventListener: () => void;
};

function stubMatchMedia(prefersDark: boolean): FakeMql {
  const fake: FakeMql = {
    matches: prefersDark,
    listeners: [],
    addEventListener: (_t, fn) => fake.listeners.push(fn),
    removeEventListener: () => undefined,
  };
  (window as unknown as { matchMedia: unknown }).matchMedia = () => fake;
  return fake;
}

/** 每个用例都重新 import store：模块级注册了 matchMedia 监听，必须按用例的偏好重来一次。 */
async function freshStore(seed?: string) {
  vi.resetModules();
  window.localStorage.clear();
  if (seed !== undefined) window.localStorage.setItem(STORAGE_KEY, seed);
  return import('../useSettingsStore');
}

describe('T-469 a. 主题三档，默认跟随系统', () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.resetModules();
  });

  it('默认值是 system，且三档都合法（light / dark / system）', async () => {
    stubMatchMedia(false);
    const mod = await freshStore();
    expect(THEME_MODE_DEFAULT).toBe('system');
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
    expect(['light', 'dark', 'system'].every(isThemeMode)).toBe(true);
    expect(isThemeMode('auto')).toBe(false);
    expect(isThemeMode(undefined)).toBe(false);
  });

  it.each([
    [true, 'dark'],
    [false, 'light'],
  ] as const)('系统偏好深色=%s ⇒ 解析为 %s', (prefersDark, expected) => {
    expect(resolveThemeMode('system', prefersDark)).toBe(expected);
    // 显式档位与系统偏好无关
    expect(resolveThemeMode('light', prefersDark)).toBe('light');
    expect(resolveThemeMode('dark', prefersDark)).toBe('dark');
  });

  it('setThemeMode(system) 立刻按当前系统偏好落地，并驱动 theme 结果', async () => {
    const mql = stubMatchMedia(true);
    const mod = await freshStore();
    mod.useSettingsStore.getState().setThemeMode('light');
    expect(mod.useSettingsStore.getState().theme).toBe('light');
    mod.useSettingsStore.getState().setThemeMode('system');
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
    expect(mod.useSettingsStore.getState().theme).toBe('dark');
    expect(mql.matches).toBe(true);
    // getState().theme 是渲染结果，两档：消费方 theme === 'dark' 继续可用
    expect(['light', 'dark']).toContain(mod.useSettingsStore.getState().theme);
  });

  it('非法值不写进 state（不把脏数据变成第三态）', async () => {
    stubMatchMedia(false);
    const mod = await freshStore();
    mod.useSettingsStore.getState().setThemeMode('auto' as unknown as ThemeMode);
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
  });
});

describe('T-469 b. 显式选择不被系统覆盖', () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.resetModules();
  });

  it('显式 dark 后系统切浅色 ⇒ 仍是 dark', async () => {
    stubMatchMedia(true);
    const mod = await freshStore();
    mod.useSettingsStore.getState().setThemeMode('dark');
    mod.useSettingsStore.getState().syncThemeWithSystem(false);
    expect(mod.useSettingsStore.getState().theme).toBe('dark');
    expect(mod.useSettingsStore.getState().themeMode).toBe('dark');
  });

  it('显式 light 后系统切深色 ⇒ 仍是 light', async () => {
    stubMatchMedia(false);
    const mod = await freshStore();
    mod.useSettingsStore.getState().setThemeMode('light');
    mod.useSettingsStore.getState().syncThemeWithSystem(true);
    expect(mod.useSettingsStore.getState().theme).toBe('light');
    expect(mod.useSettingsStore.getState().themeMode).toBe('light');
  });

  it('跟随系统时系统切深色 ⇒ 界面即时变 dark（不需要刷新）', async () => {
    stubMatchMedia(false);
    const mod = await freshStore();
    expect(mod.useSettingsStore.getState().theme).toBe('light');
    mod.useSettingsStore.getState().syncThemeWithSystem(true);
    expect(mod.useSettingsStore.getState().theme).toBe('dark');
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
  });

  it('模块加载时已把 matchMedia change 监听到 syncThemeWithSystem 上', async () => {
    const mql = stubMatchMedia(false);
    const mod = await freshStore();
    expect(mql.listeners.length).toBeGreaterThan(0);
    mql.listeners.forEach((fn) => fn({ matches: true }));
    expect(mod.useSettingsStore.getState().theme).toBe('dark');
    // 显式选择后同一条监听不再改它
    mod.useSettingsStore.getState().setThemeMode('light');
    mql.listeners.forEach((fn) => fn({ matches: true }));
    expect(mod.useSettingsStore.getState().theme).toBe('light');
  });
});

describe('T-469 迁移：老 localStorage 不被重置成 system', () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.resetModules();
  });

  it.each([
    ['dark', 'dark'],
    ['light', 'light'],
  ] as const)('老持久化只写了 theme=%s ⇒ 当成显式选择保住', async (persisted, expected) => {
    stubMatchMedia(true); // 系统偏好故意与老值相反，也不许覆盖
    const mod = await freshStore(JSON.stringify({ state: { theme: persisted }, version: 3 }));
    expect(mod.useSettingsStore.getState().themeMode).toBe(expected);
    expect(mod.useSettingsStore.getState().theme).toBe(expected);
  });

  it('存储里没有 theme 也没有 themeMode（新装 / 清过站点数据）⇒ system', async () => {
    stubMatchMedia(true);
    const mod = await freshStore(JSON.stringify({ state: { language: 'zh-CN' }, version: 3 }));
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
    expect(mod.useSettingsStore.getState().theme).toBe('dark');
  });

  it('新版本写过的 themeMode 优先于老的 theme', async () => {
    stubMatchMedia(false);
    const mod = await freshStore(
      JSON.stringify({ state: { theme: 'dark', themeMode: 'system' }, version: 3 }),
    );
    expect(mod.useSettingsStore.getState().themeMode).toBe('system');
    // 持久化的 theme 是上次的结果，跟随时必须按此刻的系统偏好重算
    expect(mod.useSettingsStore.getState().theme).toBe('light');
  });

  it('非浏览器环境下 systemPrefersDark 不读 undefined（不抛）', () => {
    const saved = window.matchMedia;
    (window as unknown as { matchMedia: unknown }).matchMedia = undefined;
    expect(systemPrefersDark()).toBe(false);
    (window as unknown as { matchMedia: unknown }).matchMedia = saved;
  });
});
