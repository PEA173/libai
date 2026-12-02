/**
 * T-313 / (1) 封面文字三层配色 —— 数据与判定（node 环境，无 DOM）
 *
 * 锁的是「界面背后那份状态」：
 *   f1. 题材下拉每个取值都能被 resolveGenreId 识别，且映射回同一个 id（界面不许塞裸中文）；
 *   f2. 每层推荐色来自题材方案：书名固定 4 个坑位（跨题材不变形）、作者名 ≤3、标签 ≤3；
 *   f3. 「红底白字」「黄底黑字」两套一键对可用，且自身够亮；
 *   f4. 推荐结果只写四个颜色字段（三层各自独立，不许共用一个色值）；
 *   f5. 提示条只在判定不通过时给：层级不通过给人话、题材不通过含「可能误判类型」、
 *       可读性缺什么给什么，且「一键补上」真的把那项打开；
 *   f6. 新增源码里没有裸 #RRGGBB 字面量、面板组件零中文（文案全在 plainCopy）。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import {
  COVER_TEXT_GENRES,
  colorLuminance,
  contrastRatio,
  hexColor,
  recommendTextPalette,
  resolveGenreId,
  type CoverTextGenreId,
} from '@/views/cover/coverTextStyleSpecs';
import {
  AUTHOR_SLOT_COUNT,
  DEFAULT_BACKGROUND_LUMINANCE,
  DEFAULT_COVER_TEXT_STYLE,
  LABEL_PRESETS,
  MAIN_TITLE_SLOT_COUNT,
  genreOptions,
  layerColorOptions,
  palettePatchFromRecommendation,
  safeGenreId,
  techniqueFix,
  textStyleHints,
  withPalette,
  type CoverTextStyleState,
} from '@/views/cover/coverTextStyleState';
import { COVER_TEXT_PLATFORMS, paletteGenreOf } from '@/views/cover/coverCategoryPalette';

const HEX6 = /^#[0-9A-F]{6}$/;
const GENRES: CoverTextGenreId[] = ['xuanhuan', 'dushi', 'xuanyi', 'kehuan', 'yanqing', 'xifang'];

const read = (rel: string): string => readFileSync(resolve(process.cwd(), rel), 'utf8');

const stateOf = (patch: Partial<CoverTextStyleState> = {}): CoverTextStyleState => ({
  ...DEFAULT_COVER_TEXT_STYLE,
  ...patch,
});

describe('f1 题材下拉取值必须能被 resolveGenreId 识别', () => {
  it('六个题材都在下拉里，value 是 id 且能被解析回它自己', () => {
    const options = genreOptions();
    expect(options.map((o) => o.value).sort()).toEqual([...GENRES].sort());
    for (const option of options) {
      expect(resolveGenreId(option.value)).toBe(option.value);
      expect(option.label.length).toBeGreaterThan(0);
      expect(option.hint.length).toBeGreaterThan(0);
    }
  });

  it('中文题材名与别名同样能解析（用户嘴上说的是「修仙」不是 xuanhuan）', () => {
    expect(resolveGenreId('东方玄幻/仙侠')).toBe('xuanhuan');
    expect(resolveGenreId('修仙')).toBe('xuanhuan');
    expect(resolveGenreId('都市')).toBe('dushi');
  });

  it('脏数据不炸面板：safeGenreId 回退到默认题材', () => {
    expect(safeGenreId('不存在的题材')).toBe(DEFAULT_COVER_TEXT_STYLE.genre);
    expect(safeGenreId('')).toBe(DEFAULT_COVER_TEXT_STYLE.genre);
  });
});

describe('f2 每层推荐色都来自题材方案', () => {
  it('书名层跨六个题材都恰好 4 个坑位、无重复、全是合法色值', () => {
    for (const genre of GENRES) {
      const options = layerColorOptions(genre);
      expect(options.mainTitle).toHaveLength(MAIN_TITLE_SLOT_COUNT);
      expect(new Set(options.mainTitle.map((c) => c.toUpperCase())).size).toBe(MAIN_TITLE_SLOT_COUNT);
      for (const color of options.mainTitle) expect(color).toMatch(HEX6);
    }
  });

  it('首选项来自该题材第一套方案（不是随便给的四个色）', () => {
    for (const genre of GENRES) {
      const first = COVER_TEXT_GENRES[genre].schemes[0].mainTitle[0];
      expect(layerColorOptions(genre).mainTitle[0]).toBe(first);
    }
  });

  it('作者名层与标签层取该题材色表，且不超过三个（320px 放得下）', () => {
    for (const genre of GENRES) {
      const options = layerColorOptions(genre);
      expect(options.authorName.length).toBeGreaterThan(0);
      expect(options.authorName.length).toBeLessThanOrEqual(3);
      expect(options.label.length).toBeGreaterThan(0);
      expect(options.label.length).toBeLessThanOrEqual(3);
      for (const pair of options.label) {
        expect(pair.bg).toMatch(HEX6);
        expect(pair.fg).toMatch(HEX6);
      }
    }
  });
});

describe('f3 红底白字 / 黄底黑字一键对', () => {
  it('两套预设的底色是红/黄、字色是白/黑', () => {
    const red = LABEL_PRESETS.find((p) => p.id === 'redWhite');
    const yellow = LABEL_PRESETS.find((p) => p.id === 'yellowBlack');
    expect(red?.bg).toBe(hexColor('8B1A1A'));
    expect(red?.fg).toBe(hexColor('FFFFFF'));
    expect(yellow?.bg).toBe(hexColor('FFD700'));
    expect(yellow?.fg).toBe(hexColor('1A1208'));
    expect(red?.label.length).toBeGreaterThan(0);
    expect(yellow?.label.length).toBeGreaterThan(0);
  });

  it('两套预设的底/字对比度都够（白字压在红上、黑字压在黄上都读得出来）', () => {
    for (const preset of LABEL_PRESETS) {
      expect(contrastRatio(preset.fg, preset.bg)).toBeGreaterThan(5);
    }
  });
});

describe('f4 推荐结果只写四个颜色字段', () => {
  it('深底玄幻：书名/作者名/标签底色/标签字色各自落地', () => {
    const rec = recommendTextPalette('xuanhuan', DEFAULT_BACKGROUND_LUMINANCE);
    const patch = palettePatchFromRecommendation(rec);
    expect(Object.keys(patch).sort()).toEqual(['authorColor', 'labelBgColor', 'labelFgColor', 'mainTitleColor']);
    expect(patch.mainTitleColor).toBe(rec.mainTitle);
    expect(patch.authorColor).toBe(rec.authorName);
    expect(patch.labelBgColor).toBe(rec.label.bg);
    expect(patch.labelFgColor).toBe(rec.label.fg);
  });

  it('三层独立：写进去的三个色值互不相同（共用一个色值就是这次要拆掉的东西）', () => {
    for (const genre of GENRES) {
      const rec = recommendTextPalette(genre, DEFAULT_BACKGROUND_LUMINANCE);
      const patch = palettePatchFromRecommendation(rec);
      const layers = [patch.mainTitleColor, patch.labelFgColor, patch.authorColor];
      expect(new Set(layers).size).toBeGreaterThan(1);
      // 书名必须比作者名亮（读者先看名字再决定翻不翻）
      expect(colorLuminance(patch.mainTitleColor)).toBeGreaterThan(colorLuminance(patch.authorColor));
    }
  });

  it('withPalette 只改颜色，不动描边/发光/压暗这些开关', () => {
    const before = stateOf({ stroke: false, glow: true, scrim: true });
    const rec = recommendTextPalette('xuanhuan', DEFAULT_BACKGROUND_LUMINANCE);
    const after = withPalette(before, palettePatchFromRecommendation(rec));
    expect(after.stroke).toBe(false);
    expect(after.glow).toBe(true);
    expect(after.scrim).toBe(true);
    expect(after.mainTitleColor).toBe(rec.mainTitle);
  });
});

describe('f5 提示条：不达标才出现，且是人话', () => {
  it('达标（默认深底白书名 + 中灰作者名）⇒ 层级与题材都不啰嗦', () => {
    const hints = textStyleHints(stateOf());
    expect(hints.hierarchy).toBeNull();
    expect(hints.genre).toBeNull();
  });

  it('作者名调到和书名一样白 ⇒ 层级提示出现，说的是「抢戏」而不是常量名', () => {
    const hints = textStyleHints(stateOf({ authorColor: hexColor('FFFFFF') }));
    expect(hints.hierarchy).not.toBeNull();
    const text = hints.hierarchy?.text ?? '';
    expect(text).toContain('抢戏');
    expect(text).not.toContain('MIN_HIERARCHY_RATIO');
    expect(text).not.toContain('checkTextHierarchy');
    expect(text).not.toContain('hierarchyRatio');
  });

  it('玄幻题名取粉调 ⇒ 题材提示出现且写明「可能误判类型」', () => {
    const hints = textStyleHints(stateOf({ genre: 'xuanhuan', mainTitleColor: hexColor('FF66CC') }));
    expect(hints.genre).not.toBeNull();
    expect(hints.genre?.text ?? '').toContain('可能误判类型');
    expect(hints.genre?.text ?? '').not.toContain('checkGenreSignal');
  });

  it('缺描边 ⇒ 第一条建议就是描边；一键补上之后这条消失', () => {
    const without = stateOf({ stroke: false });
    const hints = textStyleHints(without);
    const strokeHint = hints.readability.find((item) => item.technique === 'stroke');
    expect(strokeHint).toBeDefined();
    expect(strokeHint?.text).toContain('描边');

    const fixed = stateOf({ ...without, ...techniqueFix('stroke') });
    expect(fixed.stroke).toBe(true);
    expect(textStyleHints(fixed).readability.some((item) => item.technique === 'stroke')).toBe(false);
  });

  it('一键补上的映射：描边/发光/压暗各开各的，不顺手改别的', () => {
    expect(techniqueFix('stroke')).toEqual({ stroke: true });
    expect(techniqueFix('glow')).toEqual({ glow: true });
    expect(techniqueFix('darkScrim')).toEqual({ scrim: true });
    expect(techniqueFix('innerShadow')).toEqual({});
  });

  it('中明度背景无压暗 ⇒ 提示压暗背景（复杂背景光描边不够）', () => {
    const hints = textStyleHints(stateOf({ backgroundLuminance: 0.5, scrim: false }));
    expect(hints.readability.some((item) => item.technique === 'darkScrim')).toBe(true);
  });
});

describe('f6 源码纪律：无色值字面量、组件零中文', () => {
  const NEW_FILES = [
    'src/views/cover/coverTextStyleState.ts',
    'src/views/cover/blocks/CoverTextStyleBlock.tsx',
    'src/views/cover/coverTextBackgroundLuminance.ts',
    'src/views/cover/coverPlatformPaletteData.ts',
  ];

  it.each(NEW_FILES)('%s 没有裸 #RRGGBB 字面量（颜色一律走 hexColor / 设计令牌）', (file) => {
    const source = read(file);
    expect(source.match(/#[0-9a-fA-F]{6}\b/g) ?? []).toEqual([]);
  });

  it('面板组件零中文：一个字都不许硬写在组件里（全部走 plainCopy）', () => {
    const source = read('src/views/cover/blocks/CoverTextStyleBlock.tsx');
    expect(source.match(/[\u4e00-\u9fff]/g) ?? []).toEqual([]);
    expect(source).toContain("from '../../../design-system/copy/plainCopy'");
  });

  it('状态模块零中文（判定文案也从 plainCopy 取）', () => {
    const source = read('src/views/cover/coverTextStyleState.ts');
    expect(source.match(/[\u4e00-\u9fff]/g) ?? []).toEqual([]);
  });

  it('面板不自己重算对比度：判定全部委托 T-281 纯函数', () => {
    const source = read('src/views/cover/blocks/CoverTextStyleBlock.tsx');
    expect(source).not.toContain('contrastRatio');
    expect(source).not.toContain('colorLuminance');
    expect(source).toContain('textStyleHints');
  });
});

describe('f7 七猫接入与分平台实测书名/作者色板', () => {
  it('COVER_TEXT_PLATFORMS 包含七猫（qimao），且男女频分类均有有效题材映射', () => {
    const qimao = COVER_TEXT_PLATFORMS.find((p) => p.id === 'qimao');
    expect(qimao).toBeDefined();
    expect(qimao?.label).toBe('七猫');
    expect(qimao?.categories.male.length).toBeGreaterThan(0);
    expect(qimao?.categories.female.length).toBeGreaterThan(0);
    for (const cat of [...(qimao?.categories.male ?? []), ...(qimao?.categories.female ?? [])]) {
      expect(GENRES).toContain(paletteGenreOf(cat));
    }
  });

  it('7 个平台 × 6 个题材均返回 4 个不重复书名色 + 3 个不重复作者色且全为合法 #RRGGBB', () => {
    for (const plat of COVER_TEXT_PLATFORMS) {
      for (const genre of GENRES) {
        const sampleCat = plat.categories.female[0] ?? plat.categories.male[0];
        const options = layerColorOptions(genre, plat.id, sampleCat);
        expect(options.mainTitle).toHaveLength(MAIN_TITLE_SLOT_COUNT);
        expect(new Set(options.mainTitle.map((c) => c.toUpperCase())).size).toBe(MAIN_TITLE_SLOT_COUNT);
        expect(options.authorName).toHaveLength(AUTHOR_SLOT_COUNT);
        expect(new Set(options.authorName.map((c) => c.toUpperCase())).size).toBe(AUTHOR_SLOT_COUNT);
        for (const color of [...options.mainTitle, ...options.authorName]) {
          expect(color).toMatch(HEX6);
        }
      }
    }
  });
});
