/**
 * lineWidthPrefs — 编辑器正文行宽档位（P0-6）
 *
 * 背景：1600 屏正文列曾宽达 1290px、16px 字约 81 字/行，远超舒适区 35–45 字。
 * 现在正文落在居中「纸面」上，纸面宽度按档位限宽；纸面内边距 40px×2，
 * 所以默认档 760px 纸面 → 正文列 680px → 16px 字约 42 字/行。
 *
 * 偏好存 localStorage（与氛围 atmospherePrefs、上下文开关同一口径），
 * 工具栏改档位后经自定义事件同步给 ChapterEditor 的纸面容器，不走 props 线程。
 */
import { useCallback, useEffect, useState } from 'react';

export type EditorLineWidthKey = 'narrow' | 'standard' | 'wide' | 'full';

export interface EditorLineWidthOption {
  key: EditorLineWidthKey;
  label: string;
  /** 纸面最大宽度 px；null = 不限宽（旧行为） */
  paperMaxWidth: number | null;
  /** 16px 字号下约每行字数（纸面宽 − 80px 内边距）/ 16 */
  approxCharsPerLine: number | null;
}

export const EDITOR_PAPER_PADDING_X = 40;

export const EDITOR_LINE_WIDTH_OPTIONS: EditorLineWidthOption[] = [
  { key: 'narrow', label: '窄 · 约36字/行', paperMaxWidth: 660, approxCharsPerLine: 36 },
  { key: 'standard', label: '标准 · 约42字/行', paperMaxWidth: 760, approxCharsPerLine: 42 },
  { key: 'wide', label: '宽 · 约51字/行', paperMaxWidth: 900, approxCharsPerLine: 51 },
  { key: 'full', label: '不限宽', paperMaxWidth: null, approxCharsPerLine: null },
];

export const EDITOR_LINE_WIDTH_DEFAULT: EditorLineWidthKey = 'standard';

const STORAGE_KEY = 'lzh_editor_line_width';
const CHANGE_EVENT = 'lzh-editor-line-width-change';

export function isEditorLineWidthKey(v: unknown): v is EditorLineWidthKey {
  return EDITOR_LINE_WIDTH_OPTIONS.some((o) => o.key === v);
}

export function readEditorLineWidth(): EditorLineWidthKey {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return isEditorLineWidthKey(v) ? v : EDITOR_LINE_WIDTH_DEFAULT;
  } catch {
    return EDITOR_LINE_WIDTH_DEFAULT;
  }
}

export function editorLineWidthOption(key: EditorLineWidthKey): EditorLineWidthOption {
  return (
    EDITOR_LINE_WIDTH_OPTIONS.find((o) => o.key === key) ??
    EDITOR_LINE_WIDTH_OPTIONS.find((o) => o.key === EDITOR_LINE_WIDTH_DEFAULT)!
  );
}

/** 写偏好并通知同页其它订阅者（工具栏 / 纸面容器） */
export function writeEditorLineWidth(key: EditorLineWidthKey): void {
  try {
    localStorage.setItem(STORAGE_KEY, key);
  } catch {
    // 隐私模式等写不进去时至少本页生效
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(CHANGE_EVENT, { detail: key }));
  }
}

export function useEditorLineWidth(): [EditorLineWidthKey, (key: EditorLineWidthKey) => void] {
  const [key, setKey] = useState<EditorLineWidthKey>(() => readEditorLineWidth());
  useEffect(() => {
    const onChange = (e: Event) => {
      const next = (e as CustomEvent).detail;
      if (isEditorLineWidthKey(next)) setKey(next);
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_KEY && isEditorLineWidthKey(e.newValue)) setKey(e.newValue);
    };
    window.addEventListener(CHANGE_EVENT, onChange);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(CHANGE_EVENT, onChange);
      window.removeEventListener('storage', onStorage);
    };
  }, []);
  const update = useCallback((next: EditorLineWidthKey) => {
    setKey(next);
    writeEditorLineWidth(next);
  }, []);
  return [key, update];
}
