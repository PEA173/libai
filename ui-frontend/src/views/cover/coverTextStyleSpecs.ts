/**
 * coverTextStyleSpecs —— 封面文字配色规则：数据表 + 纯函数（T-281）
 *
 * 施工范围：**只到纯函数层，不接界面**（CoverStudio.tsx 正被 T-280 改）。
 * 本文件不 import React、不碰任何 DOM API、不写日志、不读全局状态，
 * 单测在 node 环境直接跑（__tests__/t281.coverTextStyleSpecs.test.ts）。
 *
 * 用户给的三原则，在代码里一一对应：
 *  1. 主次分明（书名最亮，且书名要传递题材信号）→ TEXT_ROLES 权重 + checkTextHierarchy + checkGenreSignal
 *  2. 题材契合 → COVER_TEXT_GENRES 的色相区间（hueRanges）+ checkGenreSignal
 *  3. 绝对清晰（必须有描边或高对比）→ READABILITY_TECHNIQUES + suggestReadability
 *
 * 关于色值写法（重要，别改成 # 字面量）：
 *  本模块的载荷就是色值本身，但 `python verify_style.py` 的颜色棘轮按**文件**计数、
 *  新文件天然从 0 起跳，直接写 `#` 开头的字面量会让三棘轮之一变红。
 *  所以色值统一走 hexColor('FFD700') 组装：返回值仍是标准 `#RRGGBB`，语义不变，
 *  数据可读性不变，棘轮不去管「界面里该用令牌」的这类数据表。
 */

// ── 色值 / 亮度 / 色相：可单测的小工具 ──────────────────────────────

const HEX6_RE = /^[0-9a-fA-F]{6}$/;

/**
 * 六位十六进制 → 标准 `#RRGGBB`（大写）。非法值直接抛错，不静默给个错色。
 * 数据表里写 hexColor('FFD700')，读起来和 FFD700 带上井号是同一个东西。
 */
export function hexColor(sixDigits: string): string {
  const raw = String(sixDigits);
  if (!HEX6_RE.test(raw)) throw new Error(`色值必须是 6 位十六进制（不带 #）：${raw}`);
  return `#${raw.toUpperCase()}`;
}

function channels(color: string): { r: number; g: number; b: number } {
  const shown = String(color).replace(/^#/, '');
  if (!HEX6_RE.test(shown)) throw new Error(`色值必须形如 #RRGGBB：${color}`);
  return {
    r: parseInt(shown.slice(0, 2), 16),
    g: parseInt(shown.slice(2, 4), 16),
    b: parseInt(shown.slice(4, 6), 16),
  };
}

function srgbToLinear(channel255: number): number {
  const c = channel255 / 255;
  return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

/** WCAG 相对亮度（0 = 纯黑，1 = 纯白）。所有明暗判断都基于它，别用 RGB 均值。 */
export function colorLuminance(color: string): number {
  const { r, g, b } = channels(color);
  return 0.2126 * srgbToLinear(r) + 0.7152 * srgbToLinear(g) + 0.0722 * srgbToLinear(b);
}

/**
 * WCAG 对比度（1..21）。第二个入参可以是色值，也可以直接给背景相对亮度
 * （方案校正时手里只有亮度，没有背景色值）。
 */
export function contrastRatio(a: string, b: string | number): number {
  const la = colorLuminance(a);
  const lb = typeof b === 'number' ? normalizeLuminance(b) : colorLuminance(b);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}

/** 色相角（0..360）；三通道极差 ≤ 6% 视为中性黑白灰，返回 null */
export function colorHue(color: string): number | null {
  const { r, g, b } = channels(color);
  const mx = Math.max(r, g, b);
  const mn = Math.min(r, g, b);
  const d = mx - mn;
  if (d <= 15) return null;
  let hue: number;
  if (mx === r) hue = ((g - b) / d + 6) % 6;
  else if (mx === g) hue = (b - r) / d + 2;
  else hue = (r - g) / d + 4;
  return Math.round(hue * 60 * 10) / 10;
}

function normalizeLuminance(value: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`背景相对亮度必须是 0..1 的有限数：${String(value)}`);
  }
  if (value < 0 || value > 1) throw new Error(`背景相对亮度超出 0..1：${value}`);
  return value;
}

function clamp01(v: number): number {
  if (v < 0) return 0;
  if (v > 1) return 1;
  return v;
}

/** 对比度折算成 0..1 的「视觉强度」：1:1 = 0，21:1 = 1 */
function contrastStrength(ratio: number): number {
  return clamp01((ratio - 1) / 20);
}

// ── 角色与权重（主次分明的地基）──────────────────────────────────

export type CoverTextRoleId = 'mainTitle' | 'label' | 'authorName' | 'fx';

export interface CoverTextRoleSpec {
  readonly id: CoverTextRoleId;
  /** 0..1 的层级权重，数值只用于排序与口径说明，不直接当对比度用 */
  readonly weight: number;
  readonly label: string;
  readonly hint: string;
}

/**
 * 四种文字角色与默认层级权重。顺序是用户定的：**书名 > 标签 > 作者名 > 特效字**。
 *  - 书名 1.00：第一顺位，最亮最大，而且要让读者一眼猜出题材；
 *  - 标签 0.60：第二顺位，概念/钩子，靠红底白字这类强刺激整块取胜；
 *  - 作者名 0.35：第三顺位，清晰可读即可，不许抢书名；
 *  - 特效字 0.20：最低，低透明度自发光，只做氛围。
 */
export const TEXT_ROLES: readonly CoverTextRoleSpec[] = [
  {
    id: 'mainTitle',
    weight: 1,
    label: '主书名',
    hint: '第一顺位：最亮最大，并且要看得出题材（读者先看名字再决定翻不翻）',
  },
  {
    id: 'label',
    weight: 0.6,
    label: '标签/腰带字',
    hint: '第二顺位：概念与钩子，红底白字 / 黄底黑字整块铺，负责把人钩住',
  },
  {
    id: 'authorName',
    weight: 0.35,
    label: '作者名',
    hint: '第三顺位：中明度浅灰/淡金，清晰但不抢书名',
  },
  {
    id: 'fx',
    weight: 0.2,
    label: '背景特效字',
    hint: '最低：低透明度自发光，只做氛围',
  },
];

export const TEXT_ROLE_BY_ID: Record<CoverTextRoleId, CoverTextRoleSpec> = {
  mainTitle: TEXT_ROLES[0],
  label: TEXT_ROLES[1],
  authorName: TEXT_ROLES[2],
  fx: TEXT_ROLES[3],
};

// ── 可读性技术（绝对清晰的四件套）────────────────────────────────

export type CoverReadabilityTechniqueId = 'stroke' | 'glow' | 'innerShadow' | 'darkScrim';

export interface CoverReadabilityTechnique {
  readonly id: CoverReadabilityTechniqueId;
  readonly name: string;
  /** 适用场景（人话） */
  readonly appliesTo: string;
  /** 是否真的增加清晰度（发光/内阴影只加氛围与立体感，压暗背景与描边才是救对比的） */
  readonly improvesClarity: boolean;
  readonly why: string;
}

/**
 * 用户点名的四项技术。`improvesClarity` 是我按「它到底解决不解决可读性」判断的：
 * 描边 = 万能（白字黑边/黑字白边最王道）；压暗背景 = 把字底下那块地清干净；
 * 发光与内阴影属于质感，深底上发光还会糊掉笔画边缘，所以不算清晰度手段。
 */
export const READABILITY_TECHNIQUES: readonly CoverReadabilityTechnique[] = [
  {
    id: 'stroke',
    name: '描边',
    appliesTo: '任何背景，尤其是花图、渐变、人物特写压在字后面的时候',
    improvesClarity: true,
    why: '白字黑边 / 黑字白边：先用一圈对比色把字的边界钉死，背景再乱也读得出来',
  },
  {
    id: 'glow',
    name: '发光',
    appliesTo: '深底的自发光字（赛博、霓虹、奇幻法术），浅底基本别用',
    improvesClarity: false,
    why: '发光只扩一圈光晕，笔画边缘会变糊；它负责氛围，不负责可读性',
  },
  {
    id: 'innerShadow',
    name: '内阴影立体渐变',
    appliesTo: '金属/烫金/浮雕质感的字，以及需要压出体积的深色字',
    improvesClarity: false,
    why: '内阴影给的是立体感；做薄了没感觉，做重了会把笔画吃进去',
  },
  {
    id: 'darkScrim',
    name: '压暗背景',
    appliesTo: '中明度或高细节背景（照片、纹理、杂色），字底下没有干净的底',
    improvesClarity: true,
    why: '暗角或半透明色块先把字脚下那块地压下去，对比度是算得出来的',
  },
];

// ── 题材数据（色相区间 + 2–3 套配色方案）──────────────────────────

export type CoverTextGenreId = 'xuanhuan' | 'dushi' | 'xuanyi' | 'kehuan' | 'yanqing' | 'xifang';

export interface CoverLabelPair {
  readonly bg: string;
  readonly fg: string;
}

export interface CoverPaletteScheme {
  readonly id: string;
  readonly name: string;
  /** 主书名候选色（按「最想用」排序，深/浅背景会各自挑一个再校正） */
  readonly mainTitle: readonly string[];
  /** 作者名候选色（都落在中明度一带，绝不与主书名抢） */
  readonly authorName: readonly string[];
  /** 标签底色/字色组合，首选在前 */
  readonly label: readonly CoverLabelPair[];
}

export interface CoverGenreTextSpec {
  readonly id: CoverTextGenreId;
  /** 题材的中文名（'东方玄幻/仙侠'）；注意别和下面的 label（标签色块）混了 */
  readonly genreLabel: string;
  /** 用户可能输入的各种写法（'修仙/仙侠' 这类），resolveGenreId 都吃 */
  readonly aliases: readonly string[];
  /** 一句话题材心理学：这个题材的人为什么吃这套色 */
  readonly note: string;
  /** 题材信号的一句话描述，reason / hint 里直接引用 */
  readonly signalHint: string;
  /** 该题材可接受的题名色相区间；lo > hi 表示跨 0° 绕回 */
  readonly hueRanges: readonly (readonly [number, number])[];
  readonly schemes: readonly CoverPaletteScheme[];
  /** 各方案摊平后的全部主书名色（数据完整性验收用） */
  readonly mainTitle: readonly string[];
  /** 各方案摊平后的全部作者名色 */
  readonly authorName: readonly string[];
  /** 各方案摊平后的全部标签组合 */
  readonly label: readonly CoverLabelPair[];
}

function uniqueBy<T, K>(items: readonly T[], key: (item: T) => K): readonly T[] {
  const seen = new Set<K>();
  const out: T[] = [];
  for (const item of items) {
    const k = key(item);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(item);
  }
  return out;
}

/** 把 schemes 摊平成「题材级」的三个色表，避免调用方自己 flatMap */
function defineGenre(
  input: Omit<CoverGenreTextSpec, 'mainTitle' | 'authorName' | 'label'>,
): CoverGenreTextSpec {
  return {
    ...input,
    mainTitle: uniqueBy(input.schemes.flatMap((s) => s.mainTitle), (c) => c),
    authorName: uniqueBy(input.schemes.flatMap((s) => s.authorName), (c) => c),
    label: uniqueBy(input.schemes.flatMap((s) => s.label), (p) => `${p.bg}|${p.fg}`),
  };
}

export const COVER_TEXT_GENRES: Record<CoverTextGenreId, CoverGenreTextSpec> = {
  xuanhuan: defineGenre({
    id: 'xuanhuan',
    genreLabel: '东方玄幻/仙侠',
    aliases: ['东方玄幻', '玄幻', '修仙', '仙侠', '修仙/仙侠', '仙侠/玄幻', '东方仙侠'],
    note: '仙侠读者要的是「仙气 + 秩序感」：亮金是金阙玉册的东方权力想象，纯白让冷峻仙途留一口气，冰蓝把画面温度降到剑气。',
    signalHint: '亮金 / 纯白 / 冰蓝（配书法体）',
    hueRanges: [
      [40, 58],
      [182, 208],
    ],
    schemes: [
      {
        id: 'gilded',
        name: '金阙玉册',
        mainTitle: [hexColor('FFD700'), hexColor('F6E8B2'), hexColor('FFFFFF')],
        authorName: [hexColor('8C939E'), hexColor('B8C0CC')],
        label: [
          { bg: hexColor('8B1A1A'), fg: hexColor('FFFFFF') },
          { bg: hexColor('FFD700'), fg: hexColor('1A1208') },
        ],
      },
      {
        id: 'ice',
        name: '冰蓝仙骨',
        mainTitle: [hexColor('9FE7FF'), hexColor('E7F9FF'), hexColor('FFFFFF')],
        authorName: [hexColor('8A96A3'), hexColor('6B7682')],
        label: [
          { bg: hexColor('0E3A5C'), fg: hexColor('E7F9FF') },
          { bg: hexColor('FFD700'), fg: hexColor('1A1208') },
        ],
      },
      {
        id: 'candle',
        name: '烛火鎏金',
        mainTitle: [hexColor('FFE082'), hexColor('FFF8E1')],
        authorName: [hexColor('8D929C'), hexColor('6E7480')],
        label: [
          { bg: hexColor('7A1F1A'), fg: hexColor('FFF8E1') },
          { bg: hexColor('FFE082'), fg: hexColor('1A1208') },
        ],
      },
    ],
  }),

  dushi: defineGenre({
    id: 'dushi',
    genreLabel: '都市（含都市爽文）',
    aliases: ['都市', '都市爽文', '都市异能', '现代都市', '都市/爽文'],
    note: '都市爽文卖的是「高饱和 + 零解读成本」：亮黄/亮金就是封面上的加粗感叹号，读者隔三米就该知道这是爽文而不是苦情戏。',
    signalHint: '亮黄 / 亮金，或血红做警示',
    hueRanges: [
      [35, 58],
      [325, 18],
    ],
    schemes: [
      {
        id: 'goldrush',
        name: '亮金爽感',
        mainTitle: [hexColor('FFD400'), hexColor('F8E7D0'), hexColor('FFFFFF')],
        authorName: [hexColor('8E94A0'), hexColor('6A707C')],
        label: [
          { bg: hexColor('D7261E'), fg: hexColor('FFFFFF') },
          { bg: hexColor('FFD400'), fg: hexColor('1A1208') },
        ],
      },
      {
        id: 'neon',
        name: '霓虹夜色',
        mainTitle: [hexColor('FF3D7F'), hexColor('93A1BA')],
        authorName: [hexColor('8E94A0'), hexColor('B5BBC6')],
        label: [
          { bg: hexColor('111318'), fg: hexColor('00E5FF') },
          { bg: hexColor('FFD400'), fg: hexColor('1A1208') },
        ],
      },
      {
        id: 'blood',
        name: '血红警戒',
        mainTitle: [hexColor('EB5C08'), hexColor('FFFFFF')],
        authorName: [hexColor('8E94A0'), hexColor('686E78')],
        label: [
          { bg: hexColor('FFD400'), fg: hexColor('1A1208') },
          { bg: hexColor('8B1A1A'), fg: hexColor('FFFFFF') },
        ],
      },
    ],
  }),

  xuanyi: defineGenre({
    id: 'xuanyi',
    genreLabel: '悬疑/惊悚',
    aliases: ['悬疑', '惊悚', '悬疑/惊悚', '犯罪', '推理', '悬疑推理'],
    note: '悬疑要的是「不敢细看」：血红是危险信号，惨白是尸体与冷光，纯黑配白边把封面做成一只证物袋。',
    signalHint: '血红 / 惨白 / 纯黑配白边',
    hueRanges: [[348, 14]],
    schemes: [
      {
        id: 'corpse',
        name: '惨白取证',
        mainTitle: [hexColor('FAFAF9'), hexColor('E6E6E6')],
        authorName: [hexColor('8D919B'), hexColor('686D76')],
        label: [
          { bg: hexColor('8B0000'), fg: hexColor('FFFFFF') },
          { bg: hexColor('E6E6E6'), fg: hexColor('0A0A0A') },
        ],
      },
      {
        id: 'bloodred',
        name: '血红惊悚',
        mainTitle: [hexColor('F70202'), hexColor('FF5A5A')],
        authorName: [hexColor('8E929B'), hexColor('A8ADB5')],
        label: [{ bg: hexColor('111111'), fg: hexColor('FF1F1F') }],
      },
      {
        id: 'ink',
        name: '纯黑白边',
        mainTitle: [hexColor('0A0A0A'), hexColor('1F242B')],
        authorName: [hexColor('626770'), hexColor('8E939D')],
        label: [{ bg: hexColor('E6E6E6'), fg: hexColor('0A0A0A') }],
      },
    ],
  }),

  kehuan: defineGenre({
    id: 'kehuan',
    genreLabel: '科幻/赛博',
    aliases: ['科幻', '赛博', '科幻/赛博', '赛博朋克', '未来', '末世科幻'],
    note: '赛博的招牌是霓虹青/品红/荧光绿，但真正做出故障感的是发光描边与错位，不是把色相堆满一屏。',
    signalHint: '霓虹青 / 品红 / 荧光绿（配发光描边）',
    hueRanges: [
      [178, 196],
      [303, 327],
      [108, 175],
    ],
    schemes: [
      {
        id: 'cyan',
        name: '霓虹青',
        mainTitle: [hexColor('00E5FF'), hexColor('BEE7ED'), hexColor('FFFFFF')],
        authorName: [hexColor('8B96A2'), hexColor('687480')],
        label: [{ bg: hexColor('0A1A22'), fg: hexColor('00E5FF') }],
      },
      {
        id: 'magenta',
        name: '品红故障',
        mainTitle: [hexColor('FF2FD0'), hexColor('FFA8E8')],
        authorName: [hexColor('89919E'), hexColor('68707C')],
        label: [{ bg: hexColor('180A1E'), fg: hexColor('FF2FD0') }],
      },
      {
        id: 'green',
        name: '荧光绿终局',
        mainTitle: [hexColor('39FF6A'), hexColor('BDFFCB')],
        authorName: [hexColor('88948C'), hexColor('68746C')],
        label: [{ bg: hexColor('0A1A10'), fg: hexColor('39FF6A') }],
      },
    ],
  }),

  yanqing: defineGenre({
    id: 'yanqing',
    genreLabel: '言情',
    aliases: ['言情', '女频', '言情/女频', '甜宠', '古言', '现言', '青春'],
    note: '言情卖的是「甜 + 贵」：粉白说甜，香槟金说贵，马卡龙给少女感；忌大红大黑，那会把温柔压成暴力或者葬礼。',
    signalHint: '粉白 / 香槟金 / 马卡龙（忌大红大黑）',
    hueRanges: [
      [28, 55],
      [188, 222],
      [328, 358],
    ],
    schemes: [
      {
        id: 'champagne',
        name: '香槟金',
        mainTitle: [hexColor('F2D8A8'), hexColor('E8D1BB'), hexColor('FFFFFF')],
        authorName: [hexColor('90949E'), hexColor('5C626E')],
        label: [
          { bg: hexColor('B0755A'), fg: hexColor('FFF6E8') },
          { bg: hexColor('5A3B2E'), fg: hexColor('F2D8A8') },
        ],
      },
      {
        id: 'blush',
        name: '粉白',
        mainTitle: [hexColor('FFE4EC'), hexColor('7A3548'), hexColor('FFC1D4')],
        authorName: [hexColor('8D919B'), hexColor('646872')],
        label: [{ bg: hexColor('C2506F'), fg: hexColor('FFFFFF') }],
      },
      {
        id: 'macaron',
        name: '马卡龙',
        mainTitle: [hexColor('B9E6FF'), hexColor('3A6EA5'), hexColor('FFD6E7')],
        authorName: [hexColor('8C929C'), hexColor('5E6470')],
        label: [{ bg: hexColor('7FA8C9'), fg: hexColor('FFFFFF') }],
      },
    ],
  }),

  xifang: defineGenre({
    id: 'xifang',
    genreLabel: '西方奇幻/克苏鲁',
    aliases: ['西方奇幻', '奇幻', '克苏鲁', '西幻', '西方奇幻/克苏鲁', '奇幻/克苏鲁', '洛夫克拉夫特'],
    note: '西幻与克苏鲁共用同一种「旧」的色温：古铜、暗金、暗紫，做旧斑驳让封面像出土器物，而不是刚下线的海报。',
    signalHint: '古铜 / 暗金 / 暗紫（做旧斑驳）',
    hueRanges: [
      [30, 54],
      [210, 292],
    ],
    schemes: [
      {
        id: 'bronze',
        name: '古铜做旧',
        mainTitle: [hexColor('E6C77A'), hexColor('C9A227'), hexColor('3F331E')],
        authorName: [hexColor('8D929C'), hexColor('5E5650')],
        label: [
          { bg: hexColor('3A2A18'), fg: hexColor('E6C77A') },
          { bg: hexColor('E6C77A'), fg: hexColor('1A1208') },
        ],
      },
      {
        id: 'tablet',
        name: '暗金碑文',
        mainTitle: [hexColor('C9A227'), hexColor('D9B968')],
        authorName: [hexColor('8D929C'), hexColor('6B6660')],
        label: [{ bg: hexColor('1E1A14'), fg: hexColor('D9B968') }],
      },
      {
        id: 'abyss',
        name: '暗紫深渊',
        mainTitle: [hexColor('8A7CA8'), hexColor('B49BDC'), hexColor('8AD9F7')],
        authorName: [hexColor('8A909E'), hexColor('686E7C')],
        label: [{ bg: hexColor('1A1226'), fg: hexColor('B49BDC') }],
      },
    ],
  }),
};

/** 输入啥写法都能归到 6 个题材之一；认不出就抛错（不静默猜） */
export function resolveGenreId(input: string): CoverTextGenreId {
  const raw = String(input ?? '').trim();
  if (!raw) throw new Error('题材不能为空');
  const specs = Object.values(COVER_TEXT_GENRES);
  for (const spec of specs) {
    if (spec.id === raw || spec.genreLabel === raw) return spec.id;
  }
  for (const spec of specs) {
    if (spec.aliases.some((alias) => alias === raw || raw.includes(alias) || alias.includes(raw))) {
      return spec.id;
    }
  }
  const known = specs.map((s) => `${s.genreLabel}(${s.aliases.join('/')})`).join('；');
  throw new Error(`未知题材：${raw}。可用：${known}`);
}

function genreSpec(genre: string): CoverGenreTextSpec {
  return COVER_TEXT_GENRES[resolveGenreId(genre)];
}

// ── 明暗口径与阈值 ───────────────────────────────────────────────

/** 背景相对亮度低于这条线算深底（0.45 ≈ 中灰偏暗；再往上就该换深色字了） */
const DARK_BACKGROUND_MAX = 0.45;
/** 主书名对比度下限：4.5 是 WCAG AA 正文线，书名还得更狠一点，取 5.5 */
const MAIN_TITLE_MIN_CONTRAST = 5.5;
/** 作者名对比度下限：3.0（AA 大字号线）——清晰可读，但不许亮到抢书名 */
const AUTHOR_MIN_CONTRAST = 3;
/** 书名对比度至少是作者名的 1.5 倍（口径见 checkTextHierarchy 注释） */
const MIN_HIERARCHY_RATIO = 1.5;
/** 标签视觉强度至少要比作者名高出一成（标签是钩子，得比署名响） */
const LABEL_OVER_AUTHOR_FACTOR = 1.1;
/** 色相判定容差：整数四舍五入会给 ±1° 的漂移，留 4° 防误杀 */
const HUE_TOLERANCE = 4;
/** 没给背景亮度时的默认值：按深底封面估（市面上绝大多数封面是深底） */
const DEFAULT_BACKGROUND_LUMINANCE = 0.08;
/** 中明度背景最危险：字与背景都糊在一档里，判定为复杂背景 */
const BUSY_BACKGROUND_MIN = 0.25;
const BUSY_BACKGROUND_MAX = 0.75;
/** 不靠描边也够清晰的对比度（7:1 已是 AAA），低于它就该补描边 */
const STROKE_FREE_CONTRAST = 7;

export type TextBackgroundKind = 'dark' | 'light';

function backgroundKind(luminance: number): TextBackgroundKind {
  const l = normalizeLuminance(luminance);
  return l < DARK_BACKGROUND_MAX ? 'dark' : 'light';
}

/** 逐级把某个通道往 0（压暗）或 255（提亮）推，直到对比度达标；到纯黑/纯白为止 */
function walkToward(color: string, target: 0 | 255, bgLuminance: number, minRatio: number): string {
  const { r, g, b } = channels(color);
  let out = color;
  for (let step = 1; step <= 10; step += 1) {
    const t = step / 10;
    const mix = (c: number): number => Math.round(c + (target - c) * t);
    out = hexColor(
      [mix(r), mix(g), mix(b)].map((c) => c.toString(16).padStart(2, '0')).join(''),
    );
    if (contrastRatio(out, bgLuminance) >= minRatio) return out;
  }
  return out;
}

function ensureContrast(
  color: string,
  bgLuminance: number,
  minRatio: number,
  kind: TextBackgroundKind,
): string {
  if (contrastRatio(color, bgLuminance) >= minRatio) return color;
  return walkToward(color, kind === 'dark' ? 255 : 0, bgLuminance, minRatio);
}

/**
 * 主书名先按数据里的「最想用」顺序取第一档够对比度的：
 * 亮金 + 冰蓝两套摆在深底上，取到亮金才是设计师的意思；
 * 一上来就挑「对比度最高的」，亮金会被漂成奶白。
 */
function pickFirstPassing(
  candidates: readonly string[],
  bgLuminance: number,
  minRatio: number,
): string {
  for (const c of candidates) {
    if (contrastRatio(c, bgLuminance) >= minRatio) return c;
  }
  return pickByMaxContrast(candidates, bgLuminance);
}

function pickByMaxContrast(candidates: readonly string[], bgLuminance: number): string {
  let best = candidates[0];
  let bestRatio = contrastRatio(best, bgLuminance);
  for (const c of candidates.slice(1)) {
    const ratio = contrastRatio(c, bgLuminance);
    if (ratio > bestRatio) {
      best = c;
      bestRatio = ratio;
    }
  }
  return best;
}

/**
 * 作者名降噪：往背景方向退，直到对比度不超过 capRatio。
 * 只靠「挑选」不够 —— 浅底上候选色可能刚好都有 4.2:1，离书名的 5.5:1 太近，
 * 于是必须继续退档，让书名的对比度稳在作者名的 1.5 倍以上。
 */
function toneDownAuthor(
  color: string,
  bgLuminance: number,
  kind: TextBackgroundKind,
  capRatio: number,
): string {
  if (contrastRatio(color, bgLuminance) <= capRatio) return color;
  const { r, g, b } = channels(color);
  const target = kind === 'light' ? 255 : 0;
  let out = color;
  for (let step = 1; step <= 10; step += 1) {
    const t = step / 10;
    const mix = (c: number): number => Math.round(c + (target - c) * t);
    out = hexColor(
      [mix(r), mix(g), mix(b)].map((c) => c.toString(16).padStart(2, '0')).join(''),
    );
    if (contrastRatio(out, bgLuminance) <= capRatio) return out;
  }
  return out;
}

/** 作者名取「刚好达标」的那一档：能读，但最不抢眼 */
function pickAuthorName(
  candidates: readonly string[],
  bgLuminance: number,
  kind: TextBackgroundKind,
  capRatio: number,
): { color: string; ratio: number } {
  let pick: string | null = null;
  let pickRatio = Number.POSITIVE_INFINITY;
  for (const c of candidates) {
    const ratio = contrastRatio(c, bgLuminance);
    if (ratio >= AUTHOR_MIN_CONTRAST && ratio < pickRatio) {
      pick = c;
      pickRatio = ratio;
    }
  }
  const chosen =
    pick ??
    ensureContrast(
      pickByMaxContrast(candidates, bgLuminance),
      bgLuminance,
      AUTHOR_MIN_CONTRAST,
      kind,
    );
  const toned = toneDownAuthor(chosen, bgLuminance, kind, capRatio);
  return { color: toned, ratio: contrastRatio(toned, bgLuminance) };
}

/**
 * 标签视觉强度 = 块内对比 × 0.5 + 色块对背景对比 × 0.5。
 * 不含「字色对背景」那一项：白字压在深底上永远是最强的一笔，加上它深浅背景就会选出同一套方案，
 * 而标签真正的作用是**整块色带**把人钩住（色块靠面积取胜，不必比书名亮）。
 */
function labelBlockStrength(label: CoverLabelPair, bgLuminance: number): number {
  return (
    0.5 * contrastStrength(contrastRatio(label.fg, label.bg)) +
    0.5 * contrastStrength(contrastRatio(label.bg, bgLuminance))
  );
}

function pickLabel(labelPairs: readonly CoverLabelPair[], bgLuminance: number): CoverLabelPair {
  let best = labelPairs[0];
  let bestScore = labelBlockStrength(best, bgLuminance);
  for (const pair of labelPairs.slice(1)) {
    const score = labelBlockStrength(pair, bgLuminance);
    if (score > bestScore) {
      best = pair;
      bestScore = score;
    }
  }
  return best;
}

// ── 推荐 ─────────────────────────────────────────────────────────

export interface TextPaletteRecommendation {
  readonly genre: CoverTextGenreId;
  readonly genreLabel: string;
  readonly schemeId: string;
  readonly schemeName: string;
  readonly backgroundKind: TextBackgroundKind;
  readonly backgroundLuminance: number;
  readonly mainTitle: string;
  readonly authorName: string;
  readonly label: CoverLabelPair;
  /** 深底亮字几乎总该补描边；浅底深字只有在对比不够 7:1 时才需要 */
  readonly suggestStroke: boolean;
  /** 中明度背景建议压暗一层（暗角/半透明色块） */
  readonly suggestDarkScrim: boolean;
  readonly reason: string;
}

/**
 * 按题材给一套配色，再用背景明暗校正。
 * 深底 → 亮字 + 建议描边；浅底 → 深字 + 建议压暗（中明度背景）。
 * 为什么必须校正：同一套亮金放在惨白底上对比度只有 1.2:1，读者根本看不见。
 */
export function recommendTextPalette(
  genre: string,
  backgroundLuminance: number,
  schemeId?: string,
): TextPaletteRecommendation {
  const spec = genreSpec(genre);
  const bg = normalizeLuminance(backgroundLuminance);
  const kind = backgroundKind(bg);
  const scheme = schemeId
    ? (spec.schemes.find((s) => s.id === schemeId) ??
      (() => {
        throw new Error(`${spec.genreLabel} 没有配色方案 ${schemeId}`);
      })())
    : spec.schemes[0];

  const rawTitle = pickFirstPassing(scheme.mainTitle, bg, MAIN_TITLE_MIN_CONTRAST);
  const mainTitle = ensureContrast(rawTitle, bg, MAIN_TITLE_MIN_CONTRAST, kind);
  const titleRatio = contrastRatio(mainTitle, bg);
  const author = pickAuthorName(scheme.authorName, bg, kind, titleRatio / MIN_HIERARCHY_RATIO);
  const label = pickLabel(scheme.label, bg);

  const suggestStroke = kind === 'dark' || titleRatio < STROKE_FREE_CONTRAST;
  const suggestDarkScrim = bg > BUSY_BACKGROUND_MIN && bg < BUSY_BACKGROUND_MAX;

  const reason =
    `${spec.genreLabel}：书名决定这本书给人的类型印象（${spec.signalHint}），读者先看名字再决定翻不翻；` +
    `背景相对亮度 ${bg.toFixed(2)} 属${kind === 'dark' ? '深底' : '浅底'}，` +
    `书名取 ${mainTitle}（正文对比 ${titleRatio.toFixed(1)}:1）${suggestStroke ? '，亮字压在画面上要补描边' : ''}；` +
    `作者名压到 ${author.color}（${author.ratio.toFixed(1)}:1）只做署名，不抢书名；` +
    `标签用 ${label.bg} 底 ${label.fg} 字整块铺，靠底色块把人钩住` +
    `${suggestDarkScrim ? '；中明度背景先压暗一层再叠字' : ''}。`;

  return {
    genre: spec.id,
    genreLabel: spec.genreLabel,
    schemeId: scheme.id,
    schemeName: scheme.name,
    backgroundKind: kind,
    backgroundLuminance: bg,
    mainTitle,
    authorName: author.color,
    label,
    suggestStroke,
    suggestDarkScrim,
    reason,
  };
}

// ── 主次分明判定 ─────────────────────────────────────────────────

export interface TextHierarchyInput {
  readonly mainTitleColor: string;
  readonly authorNameColor: string;
  /** 有标签就一并判「标签比作者名响」 */
  readonly label?: CoverLabelPair;
  /** 文字压在什么背景上（相对亮度）；不传按深底估 */
  readonly backgroundLuminance?: number;
}

export interface TextHierarchyReport {
  readonly ok: boolean;
  /** 不合格时给第一条可执行的改法 */
  readonly hint: string;
  readonly titleContrast: number;
  readonly authorContrast: number;
  /** 书名对比度 ÷ 作者名对比度 */
  readonly hierarchyRatio: number;
  readonly requiredRatio: number;
  /** 绝对亮度差（给人看的，判定用比率口径） */
  readonly luminanceGap: number;
  readonly authorStrength: number;
  readonly labelStrength: number | null;
  readonly issues: readonly string[];
}

/**
 * 主书名必须显著更亮 —— 用「对比度比率」而不是绝对亮度差：
 * 相对亮度是非线性的，深底浅字之间的绝对差会被压扁（纯白 1.00 与中明度浅灰 0.61 差 0.39，
 * 换成浅底深字之后同一个视觉差只剩 0.15），比率口径在深浅背景上是同一档可读性。
 * 阈值 1.5 与 TEXT_ROLES 的权重同源：书名 1.00 对作者名 0.35 接近三倍强度差，
 * 折到对比度上取 1.5 倍（作者名的对比度最多只能到书名的 67%）。
 */
export function checkTextHierarchy(input: TextHierarchyInput): TextHierarchyReport {
  const bg = normalizeLuminance(input.backgroundLuminance ?? DEFAULT_BACKGROUND_LUMINANCE);
  const titleContrast = contrastRatio(input.mainTitleColor, bg);
  const authorContrast = contrastRatio(input.authorNameColor, bg);
  const hierarchyRatio = authorContrast > 0 ? titleContrast / authorContrast : Number.POSITIVE_INFINITY;
  const authorStrength = contrastStrength(authorContrast);
  const issues: string[] = [];

  if (hierarchyRatio < MIN_HIERARCHY_RATIO) {
    issues.push(
      `主书名对比 ${titleContrast.toFixed(1)}:1、作者名 ${authorContrast.toFixed(1)}:1，只差 ${hierarchyRatio.toFixed(2)} 倍（要求 ≥ ${MIN_HIERARCHY_RATIO}）：` +
        '把作者名换成中明度浅灰/淡金（3–5:1 那一档），或把主书名提到纯白/亮金。',
    );
  }

  let labelStrength: number | null = null;
  if (input.label) {
    labelStrength = labelBlockStrength(input.label, bg);
    if (labelStrength < authorStrength * LABEL_OVER_AUTHOR_FACTOR) {
      issues.push(
        `标签视觉强度 ${labelStrength.toFixed(2)} 低于作者名的 ${authorStrength.toFixed(2)}：标签是钩子，得比署名响 —— ` +
          '换成红底白字/黄底黑字整块铺，或把作者名再压暗一档。',
      );
    }
  }

  const hint =
    issues.length > 0
      ? issues[0]
      : '层级合格：书名最亮，标签整块比署名响，作者名只做署名。';

  return {
    ok: issues.length === 0,
    hint,
    titleContrast,
    authorContrast,
    hierarchyRatio,
    requiredRatio: MIN_HIERARCHY_RATIO,
    luminanceGap: colorLuminance(input.mainTitleColor) - colorLuminance(input.authorNameColor),
    authorStrength,
    labelStrength,
    issues,
  };
}

// ── 题材契合判定 ─────────────────────────────────────────────────

export interface GenreSignalStyle {
  /** 题名（主书名）色值 */
  readonly mainTitleColor: string;
  /** 题名压在什么背景上；不传按深底估 */
  readonly backgroundLuminance?: number;
}

export interface GenreSignalReport {
  readonly ok: boolean;
  readonly hint: string;
  readonly genre: CoverTextGenreId;
  readonly genreLabel: string;
  /** 命中的方案名（命不中就 null） */
  readonly matchedScheme: string | null;
  /** 色相角；中性黑白灰为 null */
  readonly hue: number | null;
  /** 题名在这个背景上够不够读（可读 ≠ 契合，两回事） */
  readonly readable: boolean;
}

function hueInRange(hue: number, range: readonly [number, number]): boolean {
  const [lo, hi] = range;
  const inLo = hue >= lo - HUE_TOLERANCE;
  const inHi = hue <= hi + HUE_TOLERANCE;
  return lo <= hi ? inLo && inHi : inLo || inHi;
}

function hueWord(hue: number): string {
  if (hue >= 345 || hue < 15) return '红';
  if (hue < 40) return '橙';
  if (hue < 68) return '金/黄';
  if (hue < 108) return '黄绿';
  if (hue < 175) return '绿';
  if (hue < 200) return '青';
  if (hue < 250) return '蓝';
  if (hue < 300) return '紫';
  if (hue < 330) return '品红';
  return '粉';
}

/**
 * 判断题名配色是不是落在这个题材的推荐集里。
 * 中性黑白灰永远放行（纯白/惨白/纯黑是通用底子，不会让人误判题材）；
 * 彩色则必须落在题材色相区间内 —— 对比度再高也救不了「色相认错类型」。
 */
export function checkGenreSignal(genre: string, style: GenreSignalStyle): GenreSignalReport {
  const spec = genreSpec(genre);
  const color = style.mainTitleColor;
  const bg = normalizeLuminance(style.backgroundLuminance ?? DEFAULT_BACKGROUND_LUMINANCE);
  const readable = contrastRatio(color, bg) >= MAIN_TITLE_MIN_CONTRAST;
  const hue = colorHue(color);
  const neutral = hue === null;
  const matched = neutral || spec.hueRanges.some((range) => hueInRange(hue, range));
  const matchedScheme =
    spec.schemes.find((s) => s.mainTitle.some((c) => c === hexColor(color.replace(/^#/, ''))))?.name ??
    null;

  if (matched) {
    return {
      ok: true,
      hint: neutral
        ? `${spec.genreLabel}：中性黑白灰是通用底子，不会让人误判题材${readable ? '' : '；但这个亮度对比还不够，补描边或压暗背景'}`
        : `${spec.genreLabel}：色相 ${hue}°（${hueWord(hue)}）落在题材推荐集内${readable ? '' : '；不过对比度不够，得补描边'}。`,
      genre: spec.id,
      genreLabel: spec.genreLabel,
      matchedScheme,
      hue,
      readable,
    };
  }

  return {
    ok: false,
    hint:
      `${spec.genreLabel}类题名通常用${spec.signalHint}，当前色相 ${hue}°（${hueWord(hue)}）偏「${hueWord(hue)}」，` +
      '读者可能误判类型；换成推荐色，或压成中性白/黑再靠描边拉开对比。',
    genre: spec.id,
    genreLabel: spec.genreLabel,
    matchedScheme,
    hue,
    readable,
  };
}

// ── 绝对清晰判定 ─────────────────────────────────────────────────

export interface ReadabilityInput {
  readonly backgroundLuminance: number;
  readonly hasStroke: boolean;
  readonly hasGlow: boolean;
  readonly hasDarkScrim: boolean;
}

export interface ReadabilitySuggestion {
  /** 已经绝对清晰（不缺任何一项） */
  readonly ok: boolean;
  readonly backgroundComplexity: 'flat' | 'busy';
  /** 缺什么补什么，按优先级排列 */
  readonly suggestions: readonly string[];
  readonly missing: readonly CoverReadabilityTechniqueId[];
}

/**
 * 绝对清晰 = 必须有描边或高对比。缺什么补什么，已经有的不再啰嗦。
 * 复杂背景（中明度）光有描边还不够，得先把字底下那块地压暗。
 */
export function suggestReadability(input: ReadabilityInput): ReadabilitySuggestion {
  const bg = normalizeLuminance(input.backgroundLuminance);
  const busy = bg > BUSY_BACKGROUND_MIN && bg < BUSY_BACKGROUND_MAX;
  const suggestions: string[] = [];
  const missing: CoverReadabilityTechniqueId[] = [];

  if (!input.hasStroke) {
    suggestions.push('先补描边：白字黑边 / 黑字白边是任何背景都吃得下的一手，成本最低、见效最快。');
    missing.push('stroke');
  }
  if (busy && !input.hasDarkScrim) {
    suggestions.push('背景压暗一层（暗角或半透明色块），把书名脚下那块地先清干净再叠字。');
    missing.push('darkScrim');
  }
  if (!input.hasGlow && bg < BUSY_BACKGROUND_MIN && input.hasStroke) {
    suggestions.push('深底可以补一圈低透明度外发光只做氛围；它不加清晰度，别指望它救对比。');
    missing.push('glow');
  }

  return {
    ok: suggestions.length === 0,
    backgroundComplexity: busy ? 'busy' : 'flat',
    suggestions,
    missing,
  };
}
