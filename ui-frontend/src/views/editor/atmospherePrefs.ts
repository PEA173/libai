/**
 * atmospherePrefs — 编辑器氛围背景来源与强度（外观 Aa 浮层 ↔ ChapterEditor 底层）
 *
 * 无封面不再灰开关死等：可选内置纯色渐变真生效；选了封面但作品无封面时
 * 自动以「雾蓝」渐变代替（effectiveAtmosphereSource），浮层明示。
 * 强度有对比守卫上限：封面柔焦不透明度封顶，纸面始终实底，正文可读性优先。
 */
import { useCallback, useEffect, useState } from 'react';

export type AtmosphereSource = 'cover' | 'custom' | 'mist' | 'dawn' | 'forest' | 'ink' | 'starry' | 'paper';

export interface AtmosphereOption {
  key: AtmosphereSource;
  label: string;
  /** 内置渐变（cover 为 null，走作品封面图） */
  gradient: string | null;
}

export const ATMOSPHERE_OPTIONS: AtmosphereOption[] = [
  { key: 'cover', label: '作品封面', gradient: null },
  { key: 'custom', label: '自定义图', gradient: null },
  { key: 'mist', label: '雾蓝', gradient: 'linear-gradient(135deg, rgba(96,140,200,0.55), rgba(150,180,220,0.25) 55%, rgba(210,225,245,0.12))' },
  { key: 'dawn', label: '晨光', gradient: 'linear-gradient(135deg, rgba(240,170,110,0.50), rgba(245,205,160,0.24) 55%, rgba(250,235,215,0.12))' },
  { key: 'forest', label: '林间', gradient: 'linear-gradient(135deg, rgba(90,150,110,0.50), rgba(150,190,160,0.24) 55%, rgba(220,240,225,0.12))' },
  { key: 'ink', label: '墨色', gradient: 'linear-gradient(135deg, rgba(70,80,110,0.55), rgba(110,120,150,0.26) 55%, rgba(190,200,220,0.12))' },
  { key: 'starry', label: '星夜', gradient: 'radial-gradient(circle at 20% 30%, rgba(255,255,255,0.5) 0 2px, transparent 3px), radial-gradient(circle at 70% 20%, rgba(255,255,255,0.4) 0 2px, transparent 3px), radial-gradient(circle at 85% 65%, rgba(255,255,255,0.35) 0 2px, transparent 3px), linear-gradient(160deg, rgba(30,40,90,0.65), rgba(60,70,140,0.35) 55%, rgba(120,130,200,0.15))' },
  { key: 'paper', label: '宣纸', gradient: 'radial-gradient(ellipse at 30% 20%, rgba(210,180,130,0.45), transparent 60%), linear-gradient(135deg, rgba(235,220,190,0.55), rgba(245,238,220,0.25) 55%, rgba(250,246,235,0.12))' },
];

export const ATMOSPHERE_SOURCE_DEFAULT: AtmosphereSource = 'cover';
export const ATMOSPHERE_INTENSITY_DEFAULT = 50;

const SOURCE_KEY = 'lzh_atmosphere_source';
const INTENSITY_KEY = 'lzh_atmosphere_intensity';
const CHANGE_EVENT = 'lzh-atmosphere-change';

export function isAtmosphereSource(v: unknown): v is AtmosphereSource {
  return ATMOSPHERE_OPTIONS.some((o) => o.key === v);
}

export function atmosphereOption(key: AtmosphereSource): AtmosphereOption {
  return ATMOSPHERE_OPTIONS.find((o) => o.key === key) ?? ATMOSPHERE_OPTIONS[0];
}

/** 选封面但无封面 → 雾蓝渐变代替，开关永远真生效、不灰死。 */
export function effectiveAtmosphereSource(source: AtmosphereSource, hasCover: boolean, hasCustom = false): AtmosphereSource {
  if (source === 'cover' && !hasCover) return 'mist';
  if (source === 'custom' && !hasCustom) return 'mist';
  return source;
}
/** 裁切/模糊偏好（全局呈现参数，图片本身作品级） */
export interface AtmosphereFrame { blur: number; darken: number; posX: number; posY: number; scale: number }
export const ATMOSPHERE_FRAME_DEFAULT: AtmosphereFrame = { blur: 18, darken: 0, posX: 50, posY: 50, scale: 100 };
const FRAME_KEY = 'lzh_atmosphere_frame';
export function readAtmosphereFrame(): AtmosphereFrame {
  try { const v = JSON.parse(localStorage.getItem(FRAME_KEY) || '{}');
    const n = (x: any, d: number, lo: number, hi: number) => Number.isFinite(Number(x)) ? Math.min(hi, Math.max(lo, Number(x))) : d;
    return { blur: n(v.blur, 18, 0, 60), darken: n(v.darken, 0, 0, 70), posX: n(v.posX, 50, 0, 100), posY: n(v.posY, 50, 0, 100), scale: n(v.scale, 100, 100, 250) };
  } catch { return { ...ATMOSPHERE_FRAME_DEFAULT }; }
}
export function writeAtmosphereFrame(f: AtmosphereFrame): void {
  try { localStorage.setItem(FRAME_KEY, JSON.stringify(f)); } catch { /* 本页生效 */ }
  emit();
}

/**
 * 强度 0–100 → 底层不透明度，带对比守卫封顶：
 * 封面柔焦浅色 ≤0.12 / 深色 ≤0.22；内置渐变本身是淡色，≤0.9。
 * 纸面为实底（.ds-editor-paper），氛围只透在纸面外边缘。
 */
export function atmosphereOpacity(source: AtmosphereSource, intensity: number, isDark: boolean): number {
  const t = Math.min(100, Math.max(0, intensity)) / 100;
  if (source === 'cover' || source === 'custom') return Math.min(isDark ? 0.22 : 0.12, isDark ? 0.05 + t * 0.17 : 0.03 + t * 0.09);
  return Math.min(0.9, 0.25 + t * 0.65);
}

export function readAtmosphereSource(): AtmosphereSource {
  try {
    const v = localStorage.getItem(SOURCE_KEY);
    return isAtmosphereSource(v) ? v : ATMOSPHERE_SOURCE_DEFAULT;
  } catch {
    return ATMOSPHERE_SOURCE_DEFAULT;
  }
}

export function readAtmosphereIntensity(): number {
  try {
    const raw = localStorage.getItem(INTENSITY_KEY);
    if (raw === null) return ATMOSPHERE_INTENSITY_DEFAULT;
    const n = Number(raw);
    return Number.isFinite(n) && n >= 0 && n <= 100 ? n : ATMOSPHERE_INTENSITY_DEFAULT;
  } catch {
    return ATMOSPHERE_INTENSITY_DEFAULT;
  }
}

function emit() {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(CHANGE_EVENT));
}

export function writeAtmosphereSource(source: AtmosphereSource): void {
  try { localStorage.setItem(SOURCE_KEY, source); } catch { /* 本页生效即可 */ }
  emit();
}

export function writeAtmosphereIntensity(intensity: number): void {
  try { localStorage.setItem(INTENSITY_KEY, String(Math.min(100, Math.max(0, intensity)))); } catch { /* 本页生效即可 */ }
  emit();
}

export function useAtmospherePrefs(): {
  source: AtmosphereSource;
  intensity: number;
  setSource: (s: AtmosphereSource) => void;
  setIntensity: (n: number) => void;
  frame: AtmosphereFrame;
  setFrame: (f: Partial<AtmosphereFrame>) => void;
} {
  const [source, setSourceState] = useState<AtmosphereSource>(() => readAtmosphereSource());
  const [intensity, setIntensityState] = useState<number>(() => readAtmosphereIntensity());
  const [frame, setFrameState] = useState<AtmosphereFrame>(() => readAtmosphereFrame());
  useEffect(() => {
    const sync = () => {
      setSourceState(readAtmosphereSource());
      setIntensityState(readAtmosphereIntensity());
      setFrameState(readAtmosphereFrame());
    };
    window.addEventListener(CHANGE_EVENT, sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener(CHANGE_EVENT, sync);
      window.removeEventListener('storage', sync);
    };
  }, []);
  const setSource = useCallback((s: AtmosphereSource) => { setSourceState(s); writeAtmosphereSource(s); }, []);
  const setIntensity = useCallback((n: number) => { setIntensityState(n); writeAtmosphereIntensity(n); }, []);
  const setFrame = useCallback((f: Partial<AtmosphereFrame>) => {
    setFrameState((prev) => { const next = { ...prev, ...f }; writeAtmosphereFrame(next); return next; });
  }, []);
  return { source, intensity, setSource, setIntensity, frame, setFrame };
}
