// @vitest-environment jsdom
/** 氛围背景：无封面内置渐变代替 + 强度对比封顶 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  atmosphereOpacity, effectiveAtmosphereSource,
  readAtmosphereIntensity, readAtmosphereSource, writeAtmosphereIntensity, writeAtmosphereSource,
} from '../atmospherePrefs';

describe('atmospherePrefs', () => {
  beforeEach(() => localStorage.clear());

  it('选封面但无封面 → 雾蓝渐变代替（开关真生效）', () => {
    expect(effectiveAtmosphereSource('cover', false)).toBe('mist');
    expect(effectiveAtmosphereSource('cover', true)).toBe('cover');
    expect(effectiveAtmosphereSource('dawn', false)).toBe('dawn');
    expect(effectiveAtmosphereSource('custom', false, false)).toBe('mist');
    expect(effectiveAtmosphereSource('custom', false, true)).toBe('custom');
    expect(readAtmosphereIntensity()).toBe(50);
  });

  it('强度封顶守对比：封面浅≤0.12 深≤0.22，渐变≤0.9', () => {
    expect(atmosphereOpacity('cover', 100, false)).toBeLessThanOrEqual(0.12);
    expect(atmosphereOpacity('cover', 100, true)).toBeLessThanOrEqual(0.22);
    expect(atmosphereOpacity('mist', 100, false)).toBeLessThanOrEqual(0.9);
    expect(atmosphereOpacity('cover', 0, false)).toBeGreaterThan(0);
    expect(atmosphereOpacity('cover', 999, false)).toBe(atmosphereOpacity('cover', 100, false));
  });

  it('来源/强度持久化与非法值回退', () => {
    writeAtmosphereSource('forest');
    writeAtmosphereIntensity(80);
    expect(readAtmosphereSource()).toBe('forest');
    expect(readAtmosphereIntensity()).toBe(80);
    localStorage.setItem('lzh_atmosphere_source', 'nope');
    localStorage.setItem('lzh_atmosphere_intensity', 'abc');
    expect(readAtmosphereSource()).toBe('cover');
    expect(readAtmosphereIntensity()).toBe(50);
  });
});
