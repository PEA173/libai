// @vitest-environment jsdom
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { saveAtmosphereImage, readAtmosphereImage, deleteAtmosphereImage, restorePrevAtmosphereImage, hasPrevAtmosphereImage, validateAtmosphereImageFile } from '../atmosphereImage';
import { effectiveAtmosphereSource, readAtmosphereFrame, writeAtmosphereFrame } from '../atmospherePrefs';
describe('atmosphere custom image per-work (backend)', () => {
  beforeEach(() => {
    localStorage.clear();
    let n = 0;
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (String(url).startsWith('data:')) return { ok: true, blob: async () => new Blob(['x'], { type: 'image/jpeg' }) };
      n += 1;
      return { ok: true, json: async () => ({ code: 0, data: { imageUrl: `/api/uploads/atmosphere_${n}.jpg` } }) };
    }));
  });
  it('作品级隔离+删除恢复上一张', async () => {
    await saveAtmosphereImage('a', 'data:image/jpeg;base64,AAA');
    const first = readAtmosphereImage('a');
    await saveAtmosphereImage('a', 'data:image/jpeg;base64,BBB');
    expect(readAtmosphereImage('a')).not.toBe(first);
    expect(hasPrevAtmosphereImage('a')).toBe(true);
    await deleteAtmosphereImage('a'); expect(readAtmosphereImage('a')).toBeNull();
    expect(await restorePrevAtmosphereImage('a')).toBe(true);
    expect(readAtmosphereImage('a')).toBeTruthy();
  });
  it('校验与frame钳制', () => {
    expect(validateAtmosphereImageFile(new File(['x'], 'a.gif', { type: 'image/gif' }))).toContain('JPG');
    expect(effectiveAtmosphereSource('custom', true, false)).toBe('mist');
    writeAtmosphereFrame({ blur: 999, darken: 999, posX: -5, posY: 50, scale: 999 });
    expect(readAtmosphereFrame()).toEqual({ blur: 60, darken: 70, posX: 0, posY: 50, scale: 250 });
  });
});
