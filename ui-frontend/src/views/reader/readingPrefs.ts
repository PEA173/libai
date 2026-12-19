/**
 * readingPrefs — 阅读字号与阅读主题的唯一真源（B57）。
 *
 * 此前字号三处各管各（阅读器 A-/A+、编辑器、设置-字体），阅读主题与全局
 * 主题是两套系统。现在：字号只有这一份（阅读器与编辑器阅读预览共用，
 * 改一处两处生效）；阅读主题默认「跟随全局」，可单独覆盖为深色/护眼/明亮，
 * 界面上明示当前是跟随还是覆盖。
 */
import { useCallback, useEffect, useState } from 'react';

export type ReadingThemeMode = 'follow' | 'dark' | 'eye' | 'light';
export type ReadingTheme = 'dark' | 'eye' | 'light';

export interface ReadingPrefs {
  fontSize: number;
  themeMode: ReadingThemeMode;
}

const STORAGE_KEY = 'libai_reading_prefs';
const EVENT = 'libai-reading-prefs-changed';
export const DEFAULT_READING_PREFS: ReadingPrefs = { fontSize: 18, themeMode: 'follow' };

export function loadReadingPrefs(): ReadingPrefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_READING_PREFS };
    const parsed = JSON.parse(raw) as Partial<ReadingPrefs>;
    return {
      fontSize: Math.min(28, Math.max(14, Number(parsed.fontSize) || DEFAULT_READING_PREFS.fontSize)),
      themeMode: ['follow', 'dark', 'eye', 'light'].includes(String(parsed.themeMode))
        ? (parsed.themeMode as ReadingThemeMode)
        : 'follow',
    };
  } catch {
    return { ...DEFAULT_READING_PREFS };
  }
}

export function saveReadingPrefs(prefs: ReadingPrefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    /* 存储不可用时仅本页生效 */
  }
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(EVENT, { detail: prefs }));
}

/** 跟随全局时按全局明暗解析；单独覆盖时用覆盖值。 */
export function resolveReadingTheme(mode: ReadingThemeMode, globalIsDark: boolean): ReadingTheme {
  if (mode !== 'follow') return mode;
  return globalIsDark ? 'dark' : 'light';
}

export function readingThemeColors(theme: ReadingTheme): { bg: string; color: string; border: string } {
  if (theme === 'dark') return { bg: 'var(--ds-neutral-900)', color: 'var(--ds-neutral-50)', border: 'var(--ds-border-inverse)' };
  if (theme === 'eye') return { bg: 'var(--ds-status-warning-bg)', color: 'var(--ds-neutral-900)', border: 'var(--ds-border-default)' };
  return { bg: 'var(--ds-neutral-0)', color: 'var(--ds-neutral-900)', border: 'var(--ds-border-default)' };
}

export function useReadingPrefs(): [ReadingPrefs, (patch: Partial<ReadingPrefs>) => void] {
  const [prefs, setPrefs] = useState<ReadingPrefs>(() => loadReadingPrefs());
  useEffect(() => {
    const onChange = (e: Event) => {
      const detail = (e as CustomEvent<ReadingPrefs>).detail;
      if (detail) setPrefs(detail);
    };
    window.addEventListener(EVENT, onChange);
    return () => window.removeEventListener(EVENT, onChange);
  }, []);
  const update = useCallback((patch: Partial<ReadingPrefs>) => {
    setPrefs((prev) => {
      const next = { ...prev, ...patch };
      saveReadingPrefs(next);
      return next;
    });
  }, []);
  return [prefs, update];
}
