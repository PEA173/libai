/**
 * T-313 - background luminance for the cover text panel.
 *
 * The palette/hierarchy checks need to know how dark the picture under the text
 * is. We sample the preview canvas (generated cover or the first reference
 * image) into a small grid and average WCAG relative luminance, reusing the very
 * same formula as colorLuminance() so numbers stay comparable.
 *
 * Any failure - no canvas backend (jsdom), a cross-origin tainted image, or the
 * image simply not loaded yet - falls back to DEFAULT_BACKGROUND_LUMINANCE
 * instead of guessing.
 */
import { colorLuminance } from './coverTextStyleSpecs';
import { DEFAULT_BACKGROUND_LUMINANCE, clampNumber } from './coverTextStyleState';

const SAMPLE_EDGE = 24;

function channelHex(value: number): string {
  const v = Math.max(0, Math.min(255, Math.round(value)));
  return v.toString(16).padStart(2, '0');
}

function meanLuminance(data: Uint8ClampedArray): number {
  let sum = 0;
  let count = 0;
  for (let i = 0; i + 3 < data.length; i += 4) {
    if (data[i + 3] === 0) continue;
    sum += colorLuminance('#' + channelHex(data[i]) + channelHex(data[i + 1]) + channelHex(data[i + 2]));
    count += 1;
  }
  if (count === 0) return DEFAULT_BACKGROUND_LUMINANCE;
  return clampNumber(sum / count, 0, 1, DEFAULT_BACKGROUND_LUMINANCE);
}

/** Sync sample of an already-decoded image element. */
export function sampleLuminanceFromImage(img: HTMLImageElement | null | undefined): number {
  const width = img?.naturalWidth ?? 0;
  const height = img?.naturalHeight ?? 0;
  if (!img || width <= 0 || height <= 0) return DEFAULT_BACKGROUND_LUMINANCE;
  if (typeof document === 'undefined') return DEFAULT_BACKGROUND_LUMINANCE;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = SAMPLE_EDGE;
    canvas.height = SAMPLE_EDGE;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) return DEFAULT_BACKGROUND_LUMINANCE;
    ctx.drawImage(img, 0, 0, SAMPLE_EDGE, SAMPLE_EDGE);
    return meanLuminance(ctx.getImageData(0, 0, SAMPLE_EDGE, SAMPLE_EDGE).data);
  } catch {
    return DEFAULT_BACKGROUND_LUMINANCE;
  }
}

/** Async sample by URL; resolves the default when the image cannot be read. */
export function sampleImageBackgroundLuminance(src: string): Promise<number> {
  return new Promise<number>((resolve) => {
    if (!src || typeof Image === 'undefined') {
      resolve(DEFAULT_BACKGROUND_LUMINANCE);
      return;
    }
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(sampleLuminanceFromImage(img));
    img.onerror = () => resolve(DEFAULT_BACKGROUND_LUMINANCE);
    img.src = src;
  });
}
