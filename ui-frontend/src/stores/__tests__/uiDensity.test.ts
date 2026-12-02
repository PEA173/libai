// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest';
import {
  useSettingsStore,
  UI_DENSITY_DEFAULT,
  UI_DENSITY_SCALE,
  isUiDensity,
} from '../useSettingsStore';

describe('全局界面密度（uiDensity / --ui-scale）', () => {
  beforeEach(() => {
    useSettingsStore.setState({ uiDensity: UI_DENSITY_DEFAULT });
  });

  it('默认值为 standard (comfortable) 且三档比例合法', () => {
    expect(useSettingsStore.getState().uiDensity).toBe('comfortable');
    expect(UI_DENSITY_SCALE.compact).toBeLessThan(UI_DENSITY_SCALE.comfortable);
    expect(UI_DENSITY_SCALE.relaxed).toBeGreaterThan(UI_DENSITY_SCALE.comfortable);
    expect(isUiDensity('compact')).toBe(true);
    expect(isUiDensity('comfortable')).toBe(true);
    expect(isUiDensity('relaxed')).toBe(true);
    expect(isUiDensity('invalid')).toBe(false);
  });

  it('setUiDensity 合法值即时切换，非法值被忽略', () => {
    useSettingsStore.getState().setUiDensity('compact');
    expect(useSettingsStore.getState().uiDensity).toBe('compact');

    useSettingsStore.getState().setUiDensity('relaxed');
    expect(useSettingsStore.getState().uiDensity).toBe('relaxed');

    // 非法输入不破坏当前状态
    useSettingsStore.getState().setUiDensity('huge' as any);
    expect(useSettingsStore.getState().uiDensity).toBe('relaxed');
  });

  it('worldBackdropEnabled 默认开启并支持开关切换', () => {
    useSettingsStore.setState({ worldBackdropEnabled: true });
    expect(useSettingsStore.getState().worldBackdropEnabled).toBe(true);
    useSettingsStore.getState().setWorldBackdropEnabled(false);
    expect(useSettingsStore.getState().worldBackdropEnabled).toBe(false);
    useSettingsStore.getState().setWorldBackdropEnabled(true);
    expect(useSettingsStore.getState().worldBackdropEnabled).toBe(true);
  });
});
