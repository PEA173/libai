// @vitest-environment jsdom
/** 正文字体可读性守卫：可变字体 weight 描述符 / 未知 family 拒绝 / active 无效自动清除 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  BEAUTY_FONT_CATALOG, applyEditorFontFamily, editorFontFamilyStack,
  isKnownBeautyFontFamily, loadBeautyFont, restoreActiveBeautyFont, getLastFontAbnormal, clearLastFontAbnormal,
} from '../beautyFont';

const noto = BEAUTY_FONT_CATALOG.find((f) => f.id === 'noto-serif-sc')!;

class FakeFontFace {
  status = 'unloaded';
  family: string;
  source: string;
  descriptors?: any;
  constructor(family: string, source: string, descriptors?: any) {
    this.family = family; this.source = source; this.descriptors = descriptors;
  }
  async load() { this.status = 'loaded'; return this; }
}

function mockFonts() {
  const faces: FakeFontFace[] = [];
  (window as any).FontFace = class extends FakeFontFace {
    constructor(family: string, source: string, descriptors?: any) {
      super(family, source, descriptors);
      faces.push(this);
    }
  };
  Object.defineProperty(document, 'fonts', {
    configurable: true,
    value: { add: vi.fn(), check: vi.fn(() => true) },
  });
  return faces;
}

beforeEach(() => {
  document.documentElement.style.removeProperty('--ds-editor-font-family');
  vi.restoreAllMocks();
});
afterEach(() => { vi.unstubAllGlobals(); });

describe('beautyFont 目录与安全栈', () => {
  it('思源宋体是可变字体，weight 描述符必须给区间（默认轴 200 ExtraLight）', () => {
    expect(noto.weight).toBe('200 900');
  });
  it('已知 family 拼安全回退栈，未知 family 只给安全栈', () => {
    expect(editorFontFamilyStack(noto.family)).toContain('Noto Serif SC');
    expect(editorFontFamilyStack(noto.family)).toContain('SimSun');
    expect(editorFontFamilyStack("'Unknown Outline', serif")).not.toContain('Unknown');
    expect(editorFontFamilyStack('')).toContain('Microsoft YaHei');
  });
  it('未知/路径串 family 不是已知字体', () => {
    expect(isKnownBeautyFontFamily(noto.family)).toBe(true);
    expect(isKnownBeautyFontFamily('思源宋体')).toBe(false);
    expect(isKnownBeautyFontFamily('C:\\Fonts\\Smiley.otf')).toBe(false);
  });
});

describe('applyEditorFontFamily', () => {
  it('已知字体写入变量且带安全回退', () => {
    expect(applyEditorFontFamily(noto.family)).toBe(true);
    const v = document.documentElement.style.getPropertyValue('--ds-editor-font-family');
    expect(v).toContain('Noto Serif SC');
    expect(v).toContain('serif');
  });
  it('未知 family 拒绝写入并清除残留变量（正文回退安全栈）', () => {
    applyEditorFontFamily(noto.family);
    expect(applyEditorFontFamily("'Some Outline Display', serif")).toBe(false);
    expect(document.documentElement.style.getPropertyValue('--ds-editor-font-family')).toBe('');
  });
  it('空串恢复默认', () => {
    applyEditorFontFamily(noto.family);
    expect(applyEditorFontFamily('')).toBe(true);
    expect(document.documentElement.style.getPropertyValue('--ds-editor-font-family')).toBe('');
  });
});

describe('loadBeautyFont', () => {
  it('注册 FontFace 时带 weight 描述符', async () => {
    const faces = mockFonts();
    expect(await loadBeautyFont('noto-serif-sc', noto.family)).toBe(true);
    expect(faces[0].descriptors.weight).toBe('200 900');
  });
  it('未知 id / family 对不上不加载', async () => {
    mockFonts();
    expect(await loadBeautyFont('nope', noto.family)).toBe(false);
    expect(await loadBeautyFont('lxgw-wenkai', noto.family)).toBe(false);
  });
});

describe('restoreActiveBeautyFont', () => {
  it('active 无效：自动清除变量 + 后端 reset，报 cleared-invalid', async () => {
    mockFonts();
    applyEditorFontFamily(noto.family);
    const fetchMock = vi.fn(async (_url: string) => ({
      ok: true,
      json: async () => ({ data: { id: 'noto-serif-sc', name: '思源宋体', family: noto.family, installed: false, invalid: true, reason: '字体文件缺失或已损坏' } }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    const r = await restoreActiveBeautyFont();
    expect(r.state).toBe('cleared-invalid');
    // Aa 浮层靠它在自动清除后仍醒目提示
    expect(getLastFontAbnormal()?.name).toBe('思源宋体');
    clearLastFontAbnormal();
    expect(document.documentElement.style.getPropertyValue('--ds-editor-font-family')).toBe('');
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/fonts/reset'))).toBe(true);
  });
  it('active 未知 id：同样清除', async () => {
    mockFonts();
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true, json: async () => ({ data: { id: 'gone-font', name: 'gone-font', family: '', installed: false, invalid: true } }),
    })));
    const r = await restoreActiveBeautyFont();
    expect(r.state).toBe('cleared-invalid');
  });
  it('无 active：none 且变量清除', async () => {
    mockFonts();
    applyEditorFontFamily(noto.family);
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ data: null }) })));
    expect((await restoreActiveBeautyFont()).state).toBe('none');
    expect(document.documentElement.style.getPropertyValue('--ds-editor-font-family')).toBe('');
  });
  it('后端不可达：unavailable，只回退默认不清后端', async () => {
    mockFonts();
    const fetchMock = vi.fn(async () => { throw new Error('down'); });
    vi.stubGlobal('fetch', fetchMock);
    expect((await restoreActiveBeautyFont()).state).toBe('unavailable');
    expect(fetchMock.mock.calls.some((c: any[]) => String(c[0]).includes('/fonts/reset'))).toBe(false);
  });
});
