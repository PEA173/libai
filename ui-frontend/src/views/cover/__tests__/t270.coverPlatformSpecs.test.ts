/**
 * T-270 · 各平台封面尺寸数据表 + 纯函数
 *
 * 这里锁的是「按平台导出」的地基，全部是纯函数，node 环境直接跑（无 jsdom、无 React）。
 *   a. 六个平台数据完整性（尺寸 / 比例 / 上限 / 首选排第一）
 *   b. pickCanvasSize 取最高需求尺寸
 *   c. planExports 三种尺寸 + 裁切说明 + 缩放因子（±1px）
 *   d. 比例不一致时 cropFrom 给具体像素、说明裁哪条边
 *   e. checkCoverReadability 阈值上下 + 边界
 *   f. estimateFileSize 超限给质量档、不超限 ok
 *   g. 源码断言：本模块不 import React、不碰 DOM API
 *   h. 非法入参显式抛错（不静默给错数）
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import {
  COVER_PLATFORMS,
  FORBIDDEN_ELEMENTS,
  DPI_HINT,
  SOFT_SAFE_BYTES,
  THUMB_WIDTH,
  THUMB_HEIGHT,
  TITLE_MIN_PX_ON_THUMB,
  getPlatform,
  preferredSize,
  pickCanvasSize,
  planExports,
  checkCoverReadability,
  estimateFileSize,
  type CoverPlatformId,
} from '@/views/cover/coverPlatformSpecs';

const KB = 1024;
const MB = 1024 * 1024;

describe('a 七个平台数据完整性', () => {
  it('a1 恰好 7 个平台，id 齐全且无重复', () => {
    expect(COVER_PLATFORMS).toHaveLength(7);
    expect(COVER_PLATFORMS.map((p) => p.id)).toEqual([
      'qidian',
      'fanqie',
      'qimao',
      'jinjiang',
      '17k',
      'zongheng',
      'feilu',
    ]);
    const ids = new Set(COVER_PLATFORMS.map((p) => p.id));
    expect(ids.size).toBe(7);
  });

  it('a2 尺寸数组与文件上限逐个对上用户给的规格（首选排第一）', () => {
    const expected: Record<CoverPlatformId, { sizes: [number, number][]; maxBytes: number }> = {
      // 起点：600×800 首选；120×150 是后台旧尺寸，只能排后面
      qidian: { sizes: [[600, 800], [120, 150]], maxBytes: 5 * MB },
      // 番茄：600×800 首选（3:4，与榜单及后端一致），另有 1400×2100 / 1920×1080 / 180×240
      fanqie: {
        sizes: [[600, 800], [1400, 2100], [1920, 1080], [180, 240]],
        maxBytes: 5 * MB,
      },
      // 七猫：600×800 首选（3:4），≤5MB
      qimao: { sizes: [[600, 800]], maxBytes: 5 * MB },
      // 晋江：200×280 首选，≤500KB（最紧）
      jinjiang: { sizes: [[200, 280], [500, 700], [280, 200]], maxBytes: 500 * KB },
      '17k': { sizes: [[188, 270]], maxBytes: 40 * KB },
      zongheng: { sizes: [[210, 280]], maxBytes: 100 * KB },
      feilu: { sizes: [[500, 700], [167, 235]], maxBytes: 100 * KB },
    };

    for (const spec of COVER_PLATFORMS) {
      const want = expected[spec.id];
      expect(want, `缺平台 ${spec.id}`).toBeTruthy();
      expect(spec.sizes.map((s) => [s.width, s.height])).toEqual(want.sizes);
      expect(spec.maxBytes).toBe(want.maxBytes);
      expect(spec.name.length).toBeGreaterThan(0);
      expect(spec.notes.length).toBeGreaterThan(0);
    }
  });

  it('a3 每个平台的比例与它自己的首选尺寸一致，label 是「宽:高」写法', () => {
    for (const spec of COVER_PLATFORMS) {
      const [first] = spec.sizes;
      expect(first.width / first.height).toBeCloseTo(spec.aspect.ratio, 6);
      expect(spec.aspect.label).toMatch(/^\d+:\d+$/);
    }
    // 主流平台锁 3:4（起点/番茄/七猫/纵横），晋江与飞卢为 5:7
    expect(getPlatform('qidian').aspect.label).toBe('3:4');
    expect(getPlatform('fanqie').aspect.label).toBe('3:4');
    expect(getPlatform('qimao').aspect.label).toBe('3:4');
    expect(getPlatform('zongheng').aspect.label).toBe('3:4');
    expect(getPlatform('feilu').aspect.label).toBe('5:7');
    expect(getPlatform('jinjiang').aspect.label).toBe('5:7');
  });

  it('a4 preferredSize 就是 sizes[0]；getPlatform 认 id，getPlatform 拿名字', () => {
    expect(preferredSize('fanqie')).toEqual({ width: 600, height: 800 });
    expect(preferredSize('feilu')).toEqual({ width: 500, height: 700 });
    expect(preferredSize('jinjiang')).toEqual({ width: 200, height: 280 });
    expect(getPlatform('qidian').name).toBe('起点中文网');
  });

  it('a5 避坑清单三项齐全，dpi 提示写明 72', () => {
    expect(FORBIDDEN_ELEMENTS.map((e) => e.id)).toEqual([
      'qrcode',
      'watermark',
      'realPersonPhoto',
    ]);
    for (const item of FORBIDDEN_ELEMENTS) {
      expect(item.label.length).toBeGreaterThan(0);
      expect(item.reason.length).toBeGreaterThan(0);
    }
    expect(FORBIDDEN_ELEMENTS.map((e) => e.label)).toEqual(['二维码', '水印', '真人露脸照片']);
    expect(DPI_HINT).toContain('72');
    expect(DPI_HINT.toLowerCase()).toContain('dpi');
    expect(SOFT_SAFE_BYTES).toBe(2 * MB);
  });
});

describe('b pickCanvasSize 取目标里要求最高的尺寸', () => {
  it('b1 只投番茄 ⇒ 600×800', () => {
    const canvas = pickCanvasSize(['fanqie']);
    expect(canvas.width).toBe(600);
    expect(canvas.height).toBe(800);
    expect(canvas.platform).toBe('fanqie');
    expect(canvas.reason).toContain('番茄');
  });

  it('b2 只投起点 ⇒ 600×800（不是后台旧尺寸 120×150）', () => {
    const canvas = pickCanvasSize(['qidian']);
    expect(canvas.width).toBe(600);
    expect(canvas.height).toBe(800);
    expect(canvas.reason).toContain('起点中文网');
  });

  it('b3 番茄 + 晋江 ⇒ 仍是 600×800，且 reason 点名番茄', () => {
    const canvas = pickCanvasSize(['fanqie', 'jinjiang']);
    expect(canvas.width).toBe(600);
    expect(canvas.height).toBe(800);
    expect(canvas.platform).toBe('fanqie');
    expect(canvas.reason).toContain('番茄');
    // 人话：说清为什么，以及其它平台是往下缩
    expect(canvas.reason).toContain('600×800');
    expect(canvas.reason).toContain('晋江文学城');
  });

  it('b4 不含番茄时由面积最大的那个顶上（起点 600×800 > 纵横 210×280）', () => {
    const canvas = pickCanvasSize(['zongheng', 'qidian', 'feilu']);
    expect(canvas.width).toBe(600);
    expect(canvas.height).toBe(800);
    expect(canvas.reason).toContain('起点中文网');
    expect(canvas.reason).not.toContain('番茄');
  });

  it('b5 七个平台全投 ⇒ 600×800；重复 id 不影响结果', () => {
    const all = pickCanvasSize(COVER_PLATFORMS.map((p) => p.id));
    expect([all.width, all.height]).toEqual([600, 800]);
    const dup = pickCanvasSize(['fanqie', 'fanqie', 'qidian']);
    expect([dup.width, dup.height]).toEqual([600, 800]);
  });
});

describe('c planExports 每目标一份导出方案', () => {
  const canvas = { width: 1400, height: 2100 };
  const plans = planExports(canvas, ['qidian', 'jinjiang', '17k']);

  it('c1 三种目标尺寸与体积上限都对，顺序保持入参顺序', () => {
    expect(plans.map((p) => p.platform)).toEqual(['qidian', 'jinjiang', '17k']);
    expect(plans.map((p) => [p.width, p.height])).toEqual([
      [600, 800],
      [200, 280],
      [188, 270],
    ]);
    expect(plans.map((p) => p.maxBytes)).toEqual([5 * MB, 500 * KB, 40 * KB]);
  });

  it('c2 裁切说明给的是具体像素数，且写明裁哪条边', () => {
    // 1400×2100 比 3:4 更高 ⇒ 上下各裁 (2100 - 1400/0.75)/2 ≈ 116.7px
    expect(plans[0].cropFrom).toContain('上下各裁 117px');
    expect(plans[0].cropFrom).toContain('3:4');
    expect(plans[0].cropFrom).toContain('构图区 1400×1867');
    // 5:7 ⇒ 构图区 1400×1960，上下各裁 70px
    expect(plans[1].cropFrom).toContain('上下各裁 70px');
    expect(plans[1].cropFrom).toContain('5:7');
    expect(plans[1].cropFrom).toContain('构图区 1400×1960');
    // 188:270 ⇒ 构图区 1400×2010.6，上下各裁 44.7 → 45px
    expect(plans[2].cropFrom).toContain('上下各裁 45px');
    expect(plans[2].cropFrom).toContain('188:270');
  });

  it('c3 缩放因子 = 目标宽 / 构图区宽，且 构图区×缩放 = 目标尺寸（±1px）', () => {
    expect(plans[0].scaleFactor).toBeCloseTo(600 / 1400, 6);
    expect(plans[1].scaleFactor).toBeCloseTo(200 / 1400, 6);
    expect(plans[2].scaleFactor).toBeCloseTo(188 / 1400, 6);

    for (const plan of plans) {
      expect(plan.cropWidth * plan.scaleFactor).toBeCloseTo(plan.width, 0);
      expect(plan.cropHeight * plan.scaleFactor).toBeCloseTo(plan.height, 0);
      // 换算成像素误差必须 ≤1px
      expect(Math.abs(plan.cropWidth * plan.scaleFactor - plan.width)).toBeLessThanOrEqual(1);
      expect(Math.abs(plan.cropHeight * plan.scaleFactor - plan.height)).toBeLessThanOrEqual(1);
      // 都是从大往小缩
      expect(plan.scaleFactor).toBeLessThan(1);
      expect(plan.upscaled).toBe(false);
    }
  });

  it('c4 画布与目标比例一致时不下刀（起点画布 → 3:4 平台导出）', () => {
    const same = planExports({ width: 600, height: 800 }, ['qidian', 'zongheng', 'fanqie']);
    for (const plan of same) {
      expect(plan.cropFrom).toContain('无需裁切');
      expect(plan.cropWidth).toBe(600);
      expect(plan.cropHeight).toBe(800);
    }
    expect(same[0].scaleFactor).toBeCloseTo(1, 6);
    expect(same[1].scaleFactor).toBeCloseTo(210 / 600, 6);
  });

  it('c5 画布选小了会被标成 upscaled（不许假装清晰）', () => {
    const small = planExports({ width: 300, height: 400 }, ['fanqie']);
    expect(small[0].scaleFactor).toBeGreaterThan(1);
    expect(small[0].upscaled).toBe(true);
  });
});

describe('d 比例不一致：cropFrom 必须说清裁哪条边、裁多少', () => {
  it('d1 画布 2:3 导 5:7（晋江）⇒ 画布偏高，上下各裁 70px', () => {
    const [plan] = planExports({ width: 1400, height: 2100 }, ['jinjiang']);
    expect(plan.cropFrom).toContain('画布偏高');
    expect(plan.cropFrom).toContain('上下各裁 70px');
    expect(plan.cropFrom).toContain('构图区 1400×1960');
    // 数值与手算一致：1400/(5/7)=1960，2100-1960=140，两边各 70
    expect(plan.cropHeight).toBeCloseTo(1960, 6);
    expect(plan.cropWidth).toBe(1400);
  });

  it('d2 横画布 1920×1080 导 5:7 ⇒ 画布偏宽，左右各裁 574px', () => {
    const [plan] = planExports({ width: 1920, height: 1080 }, ['jinjiang']);
    expect(plan.cropFrom).toContain('画布偏宽');
    expect(plan.cropFrom).toContain('左右各裁 574px');
    expect(plan.cropFrom).toContain('构图区 771×1080');
    expect(plan.cropWidth).toBeCloseTo((1080 * 5) / 7, 6);
    expect(plan.cropHeight).toBe(1080);
    expect(plan.scaleFactor).toBeCloseTo(200 / ((1080 * 5) / 7), 6);
  });

  it('d3 同一张 2:3 画布导 3:4 与 16:9，裁切方向与该裁的边一致', () => {
    const [a] = planExports({ width: 1400, height: 2100 }, ['zongheng']); // 3:4 比画布宽 ⇒ 裁上下
    expect(a.cropFrom).toContain('上下各裁');
    expect(a.cropFrom).toContain('3:4');

    const [b] = planExports({ width: 1400, height: 2100 }, ['qidian']); // 3:4 同上
    expect(b.cropFrom).toContain('上下各裁 117px');
    expect(b.cropFrom).toContain('3:4');

    // 反过来：16:9 画布导番茄首选 3:4 ⇒ 画布偏宽，左右各裁 (1920-810)/2 = 555px
    const [c] = planExports({ width: 1920, height: 1080 }, ['fanqie']);
    expect(c.cropFrom).toContain('画布偏宽');
    expect(c.cropFrom).toContain('左右各裁 555px');
    expect(c.cropWidth).toBe((1080 * 3) / 4);
  });
});

describe('e checkCoverReadability 缩略图可读性', () => {
  it('e1 阈值常量就是 14px / 缩略图 200×280', () => {
    expect(TITLE_MIN_PX_ON_THUMB).toBe(14);
    expect(THUMB_WIDTH).toBe(200);
    expect(THUMB_HEIGHT).toBe(280);
  });

  it('e2 小字号 + 长书名 ⇒ ok:false 且有 hint（给出该用多大字号）', () => {
    const r = checkCoverReadability({ titleFontPx: 40, canvasWidth: 1400, titleLength: 4 });
    expect(r.ok).toBe(false);
    expect(r.thumbFontPx).toBeCloseTo((40 * 200) / 1400, 6);
    expect(r.thumbFontPx).toBeLessThan(14);
    expect(r.hint).toBeTruthy();
    expect(r.hint).toContain('14px');
    expect(r.minCanvasFontPx).toBeCloseTo(98, 6);
    expect(r.hint).toContain('98px');
  });

  it('e3 大字号 ⇒ ok:true 且不啰嗦（无 hint）', () => {
    const r = checkCoverReadability({ titleFontPx: 160, canvasWidth: 1400, titleLength: 5 });
    expect(r.ok).toBe(true);
    expect(r.hint).toBeUndefined();
    expect(r.lines).toBe(1);
    expect(r.thumbFontPx).toBeCloseTo((160 * 200) / 1400, 6);
    expect(r.thumbTitleWidthPx).toBeLessThanOrEqual(THUMB_WIDTH);
  });

  it('e4 边界：正好 98px（缩略图正好 14px）算过；97px 差一点点就不算', () => {
    const edge = checkCoverReadability({ titleFontPx: 98, canvasWidth: 1400, titleLength: 5 });
    expect(edge.thumbFontPx).toBeCloseTo(14, 9);
    expect(edge.ok).toBe(true);

    const justBelow = checkCoverReadability({ titleFontPx: 97, canvasWidth: 1400, titleLength: 5 });
    expect(justBelow.thumbFontPx).toBeLessThan(14);
    expect(justBelow.ok).toBe(false);
    expect(justBelow.hint).toBeTruthy();
  });

  it('e5 字号够但书名太长 ⇒ 仍 ok，但提示会折行（可量化行数）', () => {
    const r = checkCoverReadability({ titleFontPx: 160, canvasWidth: 1400, titleLength: 20 });
    expect(r.ok).toBe(true);
    expect(r.lines).toBeGreaterThanOrEqual(3);
    expect(r.hint).toContain('折');
  });

  it('e6 小画布口径也跟着变：600 宽画布上 42px ≈ 缩略图 14px', () => {
    expect(checkCoverReadability({ titleFontPx: 42, canvasWidth: 600, titleLength: 4 }).ok).toBe(true);
    expect(checkCoverReadability({ titleFontPx: 41, canvasWidth: 600, titleLength: 4 }).ok).toBe(
      false,
    );
  });
});

describe('f estimateFileSize 体积估判', () => {
  it('f1 超限 ⇒ ok:false + 建议质量档（轻度 82 / 中度 72 / 重度 60）', () => {
    const light = estimateFileSize(6 * MB, 'fanqie'); // 1.2 倍
    expect(light.ok).toBe(false);
    expect(light.maxBytes).toBe(5 * MB);
    expect(light.suggestedQuality).toBe(82);
    expect(light.hint).toContain('82');

    const medium = estimateFileSize(12 * MB, 'fanqie'); // 2.4 倍
    expect(medium.ok).toBe(false);
    expect(medium.suggestedQuality).toBe(72);

    const heavy = estimateFileSize(20 * MB, 'fanqie'); // 4 倍
    expect(heavy.ok).toBe(false);
    expect(heavy.suggestedQuality).toBe(60);
  });

  it('f2 不超限 ⇒ ok:true、无质量档；超 2MB 稳妥线给提醒但仍是 ok', () => {
    const slim = estimateFileSize(1.5 * MB, 'fanqie');
    expect(slim.ok).toBe(true);
    expect(slim.suggestedQuality).toBeNull();
    expect(slim.overSoftLimit).toBe(false);
    expect(slim.hint).toBeUndefined();

    const fat = estimateFileSize(3 * MB, 'fanqie');
    expect(fat.ok).toBe(true);
    expect(fat.overSoftLimit).toBe(true);
    expect(fat.suggestedQuality).toBeNull();
    expect(fat.hint).toContain('2.0MB');
  });

  it('f3 晋江 500KB / 17K 40KB 这种紧上限也照判', () => {
    const jjOk = estimateFileSize(480 * KB, 'jinjiang');
    expect(jjOk.ok).toBe(true);
    expect(jjOk.maxBytes).toBe(500 * KB);

    const jjOver = estimateFileSize(600 * KB, 'jinjiang');
    expect(jjOver.ok).toBe(false);
    expect(jjOver.suggestedQuality).toBe(82);

    const k17 = estimateFileSize(45 * KB, '17k');
    expect(k17.ok).toBe(false);
    expect(k17.maxBytes).toBe(40 * KB);
  });

  it('f4 也可以直接传上限字节数（不依赖平台表）', () => {
    const r = estimateFileSize(3 * MB, 100 * KB);
    expect(r.ok).toBe(false);
    expect(r.maxBytes).toBe(100 * KB);
    expect(r.suggestedQuality).toBe(60);
  });
});

describe('g 源码断言：纯模块，不含 React / DOM', () => {
  const src = readFileSync(
    resolve(process.cwd(), 'src/views/cover/coverPlatformSpecs.ts'),
    'utf8',
  );

  it('g1 不 import React（也不 import 任何组件/样式）', () => {
    expect(src).not.toMatch(/from\s+['"]react(-dom)?['"]/);
    expect(src).not.toMatch(/import\s+React\b/);
    expect(src).not.toMatch(/\.tsx?['"]/);
    expect(src).not.toMatch(/\.css['"]/);
  });

  it('g2 不碰 DOM / 浏览器 API', () => {
    expect(src).not.toMatch(/\bdocument\s*\./);
    expect(src).not.toMatch(/\bwindow\s*\./);
    expect(src).not.toMatch(/\bnavigator\s*\./);
    expect(src).not.toMatch(/localStorage|sessionStorage/);
    expect(src).not.toMatch(/getContext\s*\(|OffscreenCanvas|createElement\s*\(/);
    expect(src).not.toMatch(/\.addEventListener\s*\(/);
  });

  it('g3 不写日志、不读时间、不随机（保持可复现）', () => {
    expect(src).not.toMatch(/console\s*\./);
    expect(src).not.toMatch(/Date\.now|new Date\s*\(/);
    expect(src).not.toMatch(/Math\.random/);
  });

  it('g4 没引入任何新依赖（只出现本文件内的导出）', () => {
    const imports = src.match(/^import .*$/gm) ?? [];
    expect(imports).toEqual([]);
  });
});

describe('h 非法入参显式抛错，不静默给错数', () => {
  it('h1 空目标 / 未知平台 / 零尺寸都要炸', () => {
    expect(() => pickCanvasSize([])).toThrow(/至少需要 1 个目标平台/);
    expect(() => pickCanvasSize(['weibo' as CoverPlatformId])).toThrow(/未知的封面平台/);
    expect(() => getPlatform('weibo' as CoverPlatformId)).toThrow(/未知的封面平台/);
    expect(() => planExports({ width: 0, height: 800 }, ['qidian'])).toThrow(/正的像素尺寸/);
    expect(() =>
      checkCoverReadability({ titleFontPx: 40, canvasWidth: 0, titleLength: 4 }),
    ).toThrow(/正的画布宽度/);
    expect(() => estimateFileSize(-1, 'qidian')).toThrow(/非负字节数/);
    expect(() => estimateFileSize(1024, 0)).toThrow(/正的体积上限/);
  });
});
