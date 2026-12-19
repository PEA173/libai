import { describe, expect, it } from 'vitest';
import {
  deconstructDisplayTitle,
  loadIdeationPrefs,
  parseBookIds,
  saveIdeationPrefs,
  shouldAutoCompleteSource,
  shouldAutoCompleteStage,
} from '../incubationAdaptive';

describe('批4C 自适应', () => {
  it('拆书 ID：链接/多行/空格/中文逗号自动提取去重', () => {
    expect(parseBookIds('https://fanqienovel.com/page/7123456789012345678')).toEqual(['7123456789012345678']);
    expect(parseBookIds('123456, 789012\n123456；345678 901234')).toEqual(['123456', '789012', '345678', '901234']);
    expect(parseBookIds('')).toEqual([]);
    expect(parseBookIds('没有数字')).toEqual([]);
  });

  it('单本拆书书名可空自动占位，不拦手填', () => {
    expect(deconstructDisplayTitle('', '123456')).toBe('书籍 123456');
    expect(deconstructDisplayTitle(' 某书 ', '123456')).toBe('某书');
  });

  it('下一步自动确认：有内容+无阻断+向前才自动，blocking 不回退', () => {
    const base = { hasContent: true, blockingCount: 0, alreadyCompleted: false, movingForward: true };
    expect(shouldAutoCompleteStage(base)).toBe(true);
    expect(shouldAutoCompleteStage({ ...base, blockingCount: 1 })).toBe(false);
    expect(shouldAutoCompleteStage({ ...base, hasContent: false })).toBe(false);
    expect(shouldAutoCompleteStage({ ...base, movingForward: false })).toBe(false);
    expect(shouldAutoCompleteStage({ ...base, alreadyCompleted: true })).toBe(false);
  });

  it('来源有产出自动已处理，无产出仍需手动确认跳过', () => {
    expect(shouldAutoCompleteSource(2, false)).toBe(true);
    expect(shouldAutoCompleteSource(0, false)).toBe(false);
    expect(shouldAutoCompleteSource(2, true)).toBe(false);
  });

  it('构思开关记住上次选择，坏数据回落默认', () => {
    const mem = new Map<string, string>();
    const storage = {
      getItem: (k: string) => mem.get(k) ?? null,
      setItem: (k: string, v: string) => void mem.set(k, v),
    };
    expect(loadIdeationPrefs(storage).count).toBe(3);
    saveIdeationPrefs(
      { count: 5, fuseMode: false, fuseStyle: 'suspense_long', readOpeningChapters: true, autoSelectOn: false, alsoSaveGlobal: true },
      storage,
    );
    expect(loadIdeationPrefs(storage)).toEqual({
      count: 5, fuseMode: false, fuseStyle: 'suspense_long', readOpeningChapters: true, autoSelectOn: false, alsoSaveGlobal: true,
    });
    mem.set('libai_ideation_prefs_v1', '{bad json');
    expect(loadIdeationPrefs(storage).fuseMode).toBe(true);
    mem.set('libai_ideation_prefs_v1', JSON.stringify({ count: 999, fuseStyle: 'nope' }));
    const clamped = loadIdeationPrefs(storage);
    expect(clamped.count).toBe(30);
    expect(clamped.fuseStyle).toBe('auto');
  });
});
