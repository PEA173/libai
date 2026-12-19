/**
 * 封面整批（2026-12-19 四批）纯函数验收：
 * 批2 布局单一真源 / 批4 提示词对齐、字体检测、zip 导出、规格文案口径。
 */
import { describe, it, expect, vi } from 'vitest';
import { layoutCoverOverlay, layoutPresetEffect } from '../coverOverlayLayout';
import {
  aspectLabelOf,
  coverPromptLayoutClause,
  negativeSpaceClause,
  stripConflictingNegativeSpace,
} from '../coverPromptLayout';
import { COVER_FONT_OPTIONS, detectInstalledFont } from '../coverFonts';
import {
  buildStoredZip,
  crc32,
  runMultiPlatformCoverExportZip,
  type CoverExportIo,
} from '../coverExportDownload';
import { COVER_PLATFORMS, DPI_HINT, maxBytesLabel, withinMaxBytes } from '../coverPlatformSpecs';
import { buildPromptRequest, buildReferenceRequest } from '../coverRequestBuilders';

// 确定性测宽：每字 = 字号宽
const measure = (text: string, fontPx: number) => Array.from(text).length * fontPx;

describe('批2-6 布局单一真源：长书名折行/多行不压字/等比缩放', () => {
  const title = '重生之我在废土捡垃圾合成神器逆天改命全记录'; // 22 字
  it('22 字长书名在 600 宽折多行，标签/小字/作者按块高定位不重叠', () => {
    const layout = layoutCoverOverlay({
      width: 600, height: 800, titleText: title, subtitleText: '废土合成',
      labelText: '热推', authorText: '甲作者', sealText: '精品',
      position: 'top', vertical: false, titleFontPx: null, measure,
    });
    expect(layout.titleLines.length).toBeGreaterThanOrEqual(2);
    expect(layout.titleLines.join('')).toBe(title);
    expect(layout.labelY!).toBeLessThan(layout.subtitleY!);
    expect(layout.subtitleY!).toBeLessThan(layout.firstLineY);
    const lastLineY = layout.firstLineY + (layout.titleLines.length - 1) * layout.lineHeight;
    expect(layout.authorY!).toBeGreaterThan(lastLineY);
    expect(layout.seal).not.toBeNull();
  });

  it('预览宽与导出宽等比：折行一致、字号成比例', () => {
    const small = layoutCoverOverlay({
      width: 300, height: 400, titleText: title, position: 'bottom',
      vertical: false, titleFontPx: null, measure,
    });
    const big = layoutCoverOverlay({
      width: 600, height: 800, titleText: title, position: 'bottom',
      vertical: false, titleFontPx: null, measure,
    });
    expect(small.titleLines).toEqual(big.titleLines);
    expect(big.titleSize).toBe(small.titleSize * 2);
    expect(big.titleCenterY).toBe(small.titleCenterY * 2);
  });

  it('竖排：右侧列与居中列，逐字排布', () => {
    const right = layoutCoverOverlay({
      width: 500, height: 700, titleText: '长夜行', position: 'top',
      vertical: true, verticalColumn: 'right', titleFontPx: null, measure,
    });
    expect(right.vertical?.colX).toBe(390);
    expect(right.vertical?.chars).toEqual(['长', '夜', '行']);
    const center = layoutCoverOverlay({
      width: 500, height: 700, titleText: '长夜行', position: 'center',
      vertical: true, verticalColumn: 'center', titleFontPx: null, measure,
    });
    expect(center.vertical?.colX).toBe(250);
  });

  it('版式预设映射到烘焙布局', () => {
    expect(layoutPresetEffect('bottom_center')?.position).toBe('bottom');
    expect(layoutPresetEffect('vertical_right')?.vertical).toBe(true);
    expect(layoutPresetEffect('center_bold')?.titleScale).toBeGreaterThan(1);
    expect(layoutPresetEffect('')).toBeNull();
  });
});

describe('批4-14 提示词与排版对齐', () => {
  it('底部标题负空间在底部，晋江 5:7 写 5:7', () => {
    const clause = coverPromptLayoutClause({
      position: 'bottom', width: 500, height: 700, platformName: '晋江文学城',
    });
    expect(clause).toContain('bottom 30%');
    expect(clause).toContain('vertical 5:7');
    expect(clause).not.toContain('top 30%');
  });
  it('竖排负空间在右，比例标签正确', () => {
    expect(negativeSpaceClause('top', true)).toContain('right 28%');
    expect(aspectLabelOf(600, 800)).toBe('3:4');
    expect(aspectLabelOf(188, 270)).toBe('188:270');
  });
  it('去掉冲突旧子句', () => {
    const cleaned = stripConflictingNegativeSpace(
      'a swordsman, clean darkened negative space at top 30% for book title, vertical 3:4 book cover composition, dramatic light',
    );
    expect(cleaned).not.toContain('top 30%');
    expect(cleaned).toContain('swordsman');
  });
  it('builder 带 title_position/目标平台', () => {
    const body = buildPromptRequest({
      prompt: 'x', negativePrompt: '', quality: 'high', width: 500, height: 700,
      stylePreset: '', styleStrength: 0.8, showTitle: true, titleText: 't',
      authorText: 'a', seed: 1, titlePosition: 'bottom', verticalTitle: false,
      targetPlatforms: ['jinjiang'],
    });
    expect(body.title_position).toBe('bottom');
    expect(body.target_platforms).toEqual(['jinjiang']);
    const ref = buildReferenceRequest({
      concept: {
        concept_id: 'c', concept_type: 'character', title: 't', visual_story: 's',
        subject: '', character: '', environment: '', action: '', composition: '',
        camera: '', focal_point: '', color_palette: [], lighting: '', mood: '',
        negative_constraints: '', key_elements: [], rationale: '',
      },
      style: null, composition: null, creationMode: 'style_and_comp',
      styleSlot: 'a', compSlot: '', referenceWeight: 0.8, quality: 'high',
      width: 600, height: 800, negativePrompt: '', stylePreset: '',
      styleStrength: 0.8, showTitle: true, titleText: 't', authorText: 'a',
      seed: 1, titlePosition: 'bottom', targetPlatforms: ['fanqie', 'qidian'],
    });
    expect(ref.title_position).toBe('bottom');
    expect(ref.target_platforms).toEqual(['fanqie', 'qidian']);
  });
});

describe('批4-15 字体清单与已装检测', () => {
  it('清单含站酷/思源/LXGW 且不带字体文件', () => {
    const names = COVER_FONT_OPTIONS.map((f) => f.name).join(' ');
    expect(names).toContain('站酷');
    expect(names).toContain('思源');
    expect(names).toContain('霞鹜');
  });
  it('测宽不同判已装，相同判未装', () => {
    const installed = detectInstalledFont('ZCOOL KuaiLe', (font) =>
      font.includes('ZCOOL') ? 500 : 400);
    expect(installed).toBe(true);
    const missing = detectInstalledFont('NoSuchFont', () => 400);
    expect(missing).toBe(false);
  });
});

describe('批4-16 导出收尾：zip + 失败如实报 + 规格文案', () => {
  it('zip 结构可解析（store + CRC）', () => {
    const zip = buildStoredZip([
      { name: 'a.txt', bytes: new TextEncoder().encode('hello') },
      { name: 'b.txt', bytes: new TextEncoder().encode('world!') },
    ]);
    const view = new DataView(zip.buffer, zip.byteOffset, zip.byteLength);
    expect(view.getUint32(0, true)).toBe(0x04034b50);
    // EOCD 在末尾 22 字节
    expect(view.getUint32(zip.length - 22, true)).toBe(0x06054b50);
    expect(view.getUint16(zip.length - 22 + 10, true)).toBe(2);
    expect(crc32(new TextEncoder().encode('hello'))).toBe(0x3610a686);
  });

  it('多平台打包一个 zip，单平台失败如实回报', async () => {
    const saveBytes = vi.fn();
    const save = vi.fn();
    let canvasCount = 0;
    const io: CoverExportIo = {
      load: async () => ({ width: 600, height: 800, element: {} as CanvasImageSource }),
      createCanvas: () => {
        canvasCount += 1;
        if (canvasCount === 2) throw new Error('canvas boom');
        return {
          ctx: { drawImage: vi.fn() } as unknown as CanvasRenderingContext2D,
          toDataUrl: () => 'data:image/png;base64,' + btoa('x'.repeat(64)),
        };
      },
      save,
      saveBytes,
    };
    const result = await runMultiPlatformCoverExportZip(
      { imageUrl: 'x', fileBaseName: 'cover', platforms: ['qidian', 'fanqie', 'qimao'] },
      io,
    );
    expect(result.items).toHaveLength(2);
    expect(result.failures).toHaveLength(1);
    expect(result.failures[0].platform).toBe('fanqie');
    expect(result.zipFileName).toContain('.zip');
    expect(saveBytes).toHaveBeenCalledTimes(1);
    expect(save).not.toHaveBeenCalled();
  });

  it('规格数值零改动，文案口径修正', () => {
    const byId = Object.fromEntries(COVER_PLATFORMS.map((p) => [p.id, p]));
    expect(byId.qidian.sizes[0]).toEqual({ width: 600, height: 800 });
    expect(byId.fanqie.sizes[0]).toEqual({ width: 600, height: 800 });
    expect(byId.qimao.sizes[0]).toEqual({ width: 600, height: 800 });
    expect(byId.jinjiang.sizes[0]).toEqual({ width: 200, height: 280 });
    expect(byId['17k'].sizes[0]).toEqual({ width: 188, height: 270 });
    expect(byId.zongheng.sizes[0]).toEqual({ width: 210, height: 280 });
    expect(byId.feilu.sizes[0]).toEqual({ width: 500, height: 700 });
    expect(maxBytesLabel(byId['17k'])).toBe('<40KB');
    expect(maxBytesLabel(byId.zongheng)).toBe('<100KB');
    expect(maxBytesLabel(byId.feilu)).toBe('<100KB');
    expect(maxBytesLabel(byId.qidian)).toBe('≤5.0MB');
    expect(withinMaxBytes(byId['17k'], 40 * 1024)).toBe(false);
    expect(withinMaxBytes(byId['17k'], 40 * 1024 - 1)).toBe(true);
    expect(byId.jinjiang.notes).toContain('七个平台');
    expect(DPI_HINT).not.toContain('1400×2100');
    expect(DPI_HINT).toContain('600×800');
  });
});
