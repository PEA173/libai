/**
 * T-281 · 封面文字配色规则（数据 + 纯函数）
 *
 * 这里锁的是「自动推荐配色」的地基，node 环境直接跑（无 jsdom、无 React）：
 *   a. 六题材数据完整（主书名/作者名/标签都有色值、note 非空、每题材 2–3 套方案）
 *   b. 修仙/仙侠 + 深背景 ⇒ 主书名亮色系，且 reason 说清题材与明暗依据
 *   c. 深浅背景推荐不同，且两边都满足对比度，也都能过自己的层级判定
 *   d. checkTextHierarchy：书名亮很多 ⇒ ok；接近 ⇒ false 且 hint 可执行
 *   e. suggestReadability：复杂背景无描边 ⇒ 建议补描边；已有描边 ⇒ 不重复啰嗦
 *   f. 所有返回色值都是合法 #RRGGBB
 *   g. 源码断言：不 import React、无 DOM API、无 console
 *   i. 权重顺序 书名 > 标签 > 作者名 > 特效字（逐对比较）
 *   j. checkGenreSignal：玄幻用金色 ok；玄幻用粉白 false 且提示「可能误判类型」
 *   k. checkTextHierarchy：书名够亮但标签强度低于作者名 ⇒ false
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import { resolve } from 'path';
import {
  COVER_TEXT_GENRES,
  READABILITY_TECHNIQUES,
  TEXT_ROLES,
  TEXT_ROLE_BY_ID,
  checkGenreSignal,
  checkTextHierarchy,
  colorHue,
  colorLuminance,
  contrastRatio,
  hexColor,
  recommendTextPalette,
  resolveGenreId,
  suggestReadability,
  type CoverTextGenreId,
} from '@/views/cover/coverTextStyleSpecs';

const HEX6 = /^#[0-9A-F]{6}$/;
const GENRES: CoverTextGenreId[] = ['xuanhuan', 'dushi', 'xuanyi', 'kehuan', 'yanqing', 'xifang'];
const DARK_BG = 0.06;
const LIGHT_BG = 0.9;

describe('a 六题材数据完整', () => {
  it('a1 六个题材齐全、note 与 signalHint 非空、每题材 2–3 套方案', () => {
    expect(Object.keys(COVER_TEXT_GENRES).sort()).toEqual([...GENRES].sort());
    for (const id of GENRES) {
      const spec = COVER_TEXT_GENRES[id];
      expect(spec.id).toBe(id);
      expect(spec.label.length).toBeGreaterThan(0);
      expect(spec.note.length).toBeGreaterThanOrEqual(12);
      expect(spec.signalHint.length).toBeGreaterThan(0);
      expect(spec.schemes.length).toBeGreaterThanOrEqual(2);
      expect(spec.schemes.length).toBeLessThanOrEqual(3);
      for (const scheme of spec.schemes) {
        expect(scheme.mainTitle.length).toBeGreaterThanOrEqual(2);
        expect(scheme.authorName.length).toBeGreaterThanOrEqual(1);
        expect(scheme.label.length).toBeGreaterThanOrEqual(1);
      }
    }
  });

  it('a2 摊平后主书名/作者名/标签都有值，且全是合法色值', () => {
    for (const id of GENRES) {
      const spec = COVER_TEXT_GENRES[id];
      expect(spec.mainTitle.length).toBeGreaterThanOrEqual(2);
      expect(spec.authorName.length).toBeGreaterThanOrEqual(1);
      expect(spec.label.length).toBeGreaterThanOrEqual(1);
      for (const color of [...spec.mainTitle, ...spec.authorName]) {
        expect(color).toMatch(HEX6);
      }
      for (const pair of spec.label) {
        expect(pair.bg).toMatch(HEX6);
        expect(pair.fg).toMatch(HEX6);
        expect(pair.bg).not.toBe(pair.fg);
      }
    }
  });

  it('a3 四种角色齐全，权重与权重表一致', () => {
    expect(TEXT_ROLES.map((r) => r.id)).toEqual(['mainTitle', 'label', 'authorName', 'fx']);
    for (const role of TEXT_ROLES) {
      expect(role.label.length).toBeGreaterThan(0);
      expect(role.hint.length).toBeGreaterThan(0);
      expect(TEXT_ROLE_BY_ID[role.id]).toBe(role);
    }
  });

  it('a4 四项可读性技术都有 id/中文名/适用场景/是否增清晰度', () => {
    expect(READABILITY_TECHNIQUES.map((t) => t.id).sort()).toEqual(
      ['darkScrim', 'glow', 'innerShadow', 'stroke'].sort(),
    );
    for (const t of READABILITY_TECHNIQUES) {
      expect(t.name.length).toBeGreaterThan(0);
      expect(t.appliesTo.length).toBeGreaterThan(0);
      expect(typeof t.improvesClarity).toBe('boolean');
    }
    // 只认「描边」和「压暗背景」是真正救可读性的
    expect(READABILITY_TECHNIQUES.find((t) => t.id === 'stroke')?.improvesClarity).toBe(true);
    expect(READABILITY_TECHNIQUES.find((t) => t.id === 'darkScrim')?.improvesClarity).toBe(true);
    expect(READABILITY_TECHNIQUES.find((t) => t.id === 'glow')?.improvesClarity).toBe(false);
  });
});

describe('b 修仙/仙侠 + 深背景', () => {
  it('b1 别名能归到东方玄幻/仙侠', () => {
    expect(resolveGenreId('修仙/仙侠')).toBe('xuanhuan');
    expect(resolveGenreId('仙侠')).toBe('xuanhuan');
    expect(resolveGenreId('悬疑/惊悚')).toBe('xuanyi');
    expect(resolveGenreId('西方奇幻/克苏鲁')).toBe('xifang');
  });

  it('b2 主书名落在亮色系，且 reason 讲清题材与明暗依据', () => {
    const palette = recommendTextPalette('修仙/仙侠', DARK_BG);
    expect(palette.genre).toBe('xuanhuan');
    expect(colorLuminance(palette.mainTitle)).toBeGreaterThan(0.5);
    expect(contrastRatio(palette.mainTitle, DARK_BG)).toBeGreaterThanOrEqual(5.5);
    expect(palette.suggestStroke).toBe(true);
    expect(palette.reason).toMatch(/仙侠/);
    expect(palette.reason).toMatch(/深底/);
    expect(palette.reason).toMatch(/书名决定/);
  });
});

describe('c 深浅背景推荐不同', () => {
  it('c1 六题材深浅两套都不同，且两边都够对比度', () => {
    for (const id of GENRES) {
      const dark = recommendTextPalette(id, DARK_BG);
      const light = recommendTextPalette(id, LIGHT_BG);

      expect(dark.backgroundKind).toBe('dark');
      expect(light.backgroundKind).toBe('light');
      expect(dark.mainTitle).not.toBe(light.mainTitle);
      expect(dark.authorName).not.toBe(light.authorName);
      // 标签色带允许两边相同：一块深底红带在浅底上同样是最强的一笔，
      // 真正被背景改写的必须是书名与作者名（下面就是这两条断言）。
      expect(dark.reason).not.toBe(light.reason);
      expect(dark.reason).toMatch(/深底/);
      expect(light.reason).toMatch(/浅底/);

      expect(contrastRatio(dark.mainTitle, DARK_BG)).toBeGreaterThanOrEqual(5.5);
      expect(contrastRatio(light.mainTitle, LIGHT_BG)).toBeGreaterThanOrEqual(5.5);
      expect(contrastRatio(dark.authorName, DARK_BG)).toBeGreaterThanOrEqual(3);
      expect(contrastRatio(light.authorName, LIGHT_BG)).toBeGreaterThanOrEqual(3);
      expect(colorLuminance(dark.mainTitle)).toBeGreaterThan(colorLuminance(light.mainTitle));
    }
  });

  it('c2 推荐出来的组合自己也得过层级判定', () => {
    for (const id of GENRES) {
      for (const bg of [DARK_BG, LIGHT_BG]) {
        const palette = recommendTextPalette(id, bg);
        const report = checkTextHierarchy({
          mainTitleColor: palette.mainTitle,
          authorNameColor: palette.authorName,
          label: palette.label,
          backgroundLuminance: bg,
        });
        expect(report.issues).toEqual([]);
        expect(report.ok).toBe(true);
      }
    }
  });
});

describe('d 主次分明阈值', () => {
  it('d1 书名比作者名亮很多 ⇒ ok', () => {
    const report = checkTextHierarchy({
      mainTitleColor: hexColor('FFFFFF'),
      authorNameColor: hexColor('666666'),
      backgroundLuminance: DARK_BG,
    });
    expect(report.ok).toBe(true);
    expect(report.hierarchyRatio).toBeGreaterThanOrEqual(1.5);
    expect(report.hint).toMatch(/层级合格/);
  });

  it('d2 两者接近 ⇒ ok:false 且 hint 可执行', () => {
    const report = checkTextHierarchy({
      mainTitleColor: hexColor('FFD700'),
      authorNameColor: hexColor('FFF3C4'),
      backgroundLuminance: DARK_BG,
    });
    expect(report.ok).toBe(false);
    expect(report.hint).toMatch(/作者名/);
    expect(report.hint).toMatch(/换|提/);
    expect(report.issues.length).toBeGreaterThan(0);
  });
});

describe('e 绝对清晰建议', () => {
  it('e1 复杂背景没描边 ⇒ 先补描边', () => {
    const report = suggestReadability({
      backgroundLuminance: 0.5,
      hasStroke: false,
      hasGlow: false,
      hasDarkScrim: false,
    });
    expect(report.ok).toBe(false);
    expect(report.backgroundComplexity).toBe('busy');
    expect(report.missing).toContain('stroke');
    expect(report.suggestions.join('')).toMatch(/描边/);
  });

  it('e2 已有描边 ⇒ 别再啰嗦描边', () => {
    const report = suggestReadability({
      backgroundLuminance: 0.5,
      hasStroke: true,
      hasGlow: false,
      hasDarkScrim: true,
    });
    expect(report.ok).toBe(true);
    expect(report.missing).not.toContain('stroke');
    expect(report.suggestions.join('')).not.toMatch(/描边/);
  });

  it('e3 复杂背景只有描边、没压暗 ⇒ 补压暗', () => {
    const report = suggestReadability({
      backgroundLuminance: 0.45,
      hasStroke: true,
      hasGlow: false,
      hasDarkScrim: false,
    });
    expect(report.ok).toBe(false);
    expect(report.missing).toEqual(['darkScrim']);
  });
});

describe('f 色值一律合法', () => {
  it('f1 所有推荐结果与数据表的色值都是 #RRGGBB', () => {
    for (const id of GENRES) {
      for (const bg of [DARK_BG, 0.3, 0.5, LIGHT_BG]) {
        const palette = recommendTextPalette(id, bg);
        expect(palette.mainTitle).toMatch(HEX6);
        expect(palette.authorName).toMatch(HEX6);
        expect(palette.label.bg).toMatch(HEX6);
        expect(palette.label.fg).toMatch(HEX6);
      }
    }
    expect(hexColor('ffd700')).toBe(hexColor('FFD700'));
    expect(() => hexColor('GGGGGG')).toThrowError();
    expect(() => hexColor('FFF')).toThrowError();
  });
});

describe('g 纯函数纪律（源码断言）', () => {
  const src = readFileSync(
    resolve(process.cwd(), 'src/views/cover/coverTextStyleSpecs.ts'),
    'utf8',
  );

  it('g1 不 import React、不碰 DOM、不写 console', () => {
    expect(src).not.toMatch(/from\s+['"]react['"]/);
    expect(src).not.toMatch(/\bdocument\./);
    expect(src).not.toMatch(/\bwindow\./);
    expect(src).not.toMatch(/querySelector|createElement\(|requestAnimationFrame/);
    expect(src).not.toMatch(/console\./);
  });

  it('g2 不写 Math.random / Date.now，保证同样入参同样输出', () => {
    expect(src).not.toMatch(/Math\.random/);
    expect(src).not.toMatch(/Date\.now|new Date\(/);
    const a = recommendTextPalette('悬疑/惊悚', 0.2);
    const b = recommendTextPalette('悬疑/惊悚', 0.2);
    expect(a).toEqual(b);
  });
});

describe('i 权重顺序', () => {
  it('i1 书名 > 标签 > 作者名 > 特效字（逐对比较）', () => {
    const pairs: [keyof typeof TEXT_ROLE_BY_ID, keyof typeof TEXT_ROLE_BY_ID][] = [
      ['mainTitle', 'label'],
      ['label', 'authorName'],
      ['authorName', 'fx'],
      ['mainTitle', 'authorName'],
      ['mainTitle', 'fx'],
    ];
    for (const [higher, lower] of pairs) {
      expect(TEXT_ROLE_BY_ID[higher].weight).toBeGreaterThan(TEXT_ROLE_BY_ID[lower].weight);
    }
  });
});

describe('j 题材信号', () => {
  it('j1 玄幻用金色 ⇒ ok', () => {
    const report = checkGenreSignal('修仙/仙侠', { mainTitleColor: hexColor('FFD700') });
    expect(report.ok).toBe(true);
    expect(report.matchedScheme).toBe('金阙玉册');
  });

  it('j2 玄幻用粉白 ⇒ 不契合，且提示可能误判类型', () => {
    const report = checkGenreSignal('修仙/仙侠', { mainTitleColor: hexColor('FFE4EC') });
    expect(report.ok).toBe(false);
    expect(report.hint).toMatch(/可能误判类型/);
    expect(report.hint).toMatch(/仙侠/);
  });

  it('j3 中性黑白灰任何题材都放行', () => {
    for (const id of GENRES) {
      expect(checkGenreSignal(id, { mainTitleColor: hexColor('FFFFFF') }).ok).toBe(true);
    }
  });

  it('j4 每个题材自己的推荐色都必须通过自己的题材判定（深浅背景都算）', () => {
    for (const id of GENRES) {
      for (const bg of [DARK_BG, LIGHT_BG]) {
        const palette = recommendTextPalette(id, bg);
        const report = checkGenreSignal(id, {
          mainTitleColor: palette.mainTitle,
          backgroundLuminance: bg,
        });
        expect(report.ok).toBe(true);
        expect(report.readable).toBe(true);
      }
    }
  });

  it('j5 色相工具：金 / 粉 / 中性', () => {
    expect(colorHue(hexColor('FFD700'))).toBeCloseTo(50.6, 1);
    expect(colorHue(hexColor('FFE4EC'))).toBeCloseTo(342.2, 1);
    expect(colorHue(hexColor('FFFFFF'))).toBeNull();
  });
});

describe('k 标签必须比作者名响', () => {
  it('k1 书名够亮，但标签做成灰扑扑 ⇒ ok:false', () => {
    const report = checkTextHierarchy({
      mainTitleColor: hexColor('FFFFFF'),
      authorNameColor: hexColor('C9CDD4'),
      label: { bg: hexColor('2A2A2A'), fg: hexColor('6E7480') },
      backgroundLuminance: DARK_BG,
    });
    expect(report.hierarchyRatio).toBeGreaterThanOrEqual(1.5);
    expect(report.ok).toBe(false);
    expect(report.hint).toMatch(/标签/);
    expect(report.hint).toMatch(/红底白字|黄底黑字/);
  });

  it('k2 标签用红底白字 ⇒ 通过', () => {
    const report = checkTextHierarchy({
      mainTitleColor: hexColor('FFFFFF'),
      authorNameColor: hexColor('6E7480'),
      label: { bg: hexColor('8B1A1A'), fg: hexColor('FFFFFF') },
      backgroundLuminance: DARK_BG,
    });
    expect(report.ok).toBe(true);
  });
});
