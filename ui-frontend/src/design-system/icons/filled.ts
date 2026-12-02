/* ========================================
 * Design System V1 — 一级入口的实心图标几何（T-429）
 *
 * 为什么单开一份几何数据而不是新引图标库：
 * lucide 全是线框（fill:none + stroke），本仓库「不许引新图标库」，所以这 7 个
 * 实心版由现有的同一个 24×24 路径数据**改填充方式**得到：路径用同一色 fill + stroke
 * 整体涂实，再叠一层 mask 把该留白的结构挖掉（挖出来的就是「孔洞」）。
 *
 * 判据（T-428 实测定的口径，见 scripts/t429-visual-hierarchy-check.mjs）：
 * 16px@dpr1 光栅后，挖孔必须还剩得下 —— 负空间保留率 ≥ 55% 且孔洞数不掉一半。
 * 因此下面每个 cutout 的尺寸都是 16px 下的**可分辨单位**，不是 24px 的审美尺寸：
 * 16px 时 1 单位 = 0.67px，任何窄于 2 单位的挖孔都会被抗锯齿抹平。
 *
 * 本文件是纯数据、零 import（脚本 scripts/t429-visual-hierarchy-check.mjs 直接用
 * node 原生的类型擦除 import 它，这样「门禁量的就是生产用的那份几何」不是拷贝）。
 * ======================================== */

/** 一块墨：路径或圆，统一按 fill + stroke 画（描边宽度由 strokeWidth 决定） */
export type FilledShape =
  | { readonly kind: 'path'; readonly d: string }
  | { readonly kind: 'circle'; readonly cx: number; readonly cy: number; readonly r: number };

/**
 * 一块挖孔（遮罩里的黑）。
 * - 圆：实心圆（fill），直径就是负空间的宽度；
 * - 路径：给 width 时按描边画（stroke，无填充），不给时按填充画。
 */
export interface FilledCutout {
  readonly shape: FilledShape;
  /** 路径挖孔的描边宽度；不写 = 填充式挖孔 */
  readonly width?: number;
  /**
   * 路径挖孔的端帽（默认 round）。round 会把刀口沿走向多伸出半个刀宽——
   * 刀口一旦伸出被挖的那块墨，孔洞就与外部连通、不再算「孔洞」。
   * 场记板的斜纹正好两端顶在斜盖的边上，所以必须用 butt 才留得住孔。
   */
  readonly cap?: 'round' | 'butt';
}

export interface FilledIconDef {
  /** 涂实的部分（同一色 fill + stroke，描边宽度决定 16px 下的肉量） */
  readonly ink: readonly FilledShape[];
  /** 涂实部分的描边宽度（24 单位制） */
  readonly strokeWidth: number;
  /** 挖孔：负空间从哪来 */
  readonly cutouts: readonly FilledCutout[];
}

const GEOMETRY = {
  /** 作品：书脊留一条 1.8 宽的缝，其余涂实 */
  book: {
    ink: [
      { kind: 'path', d: 'M12 7v14' },
      {
        kind: 'path',
        d: 'M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z',
      },
    ],
    strokeWidth: 1.3,
    cutouts: [{ shape: { kind: 'path', d: 'M12 7v14' }, width: 1.8 }],
  },
  /** 孵化项目：罗盘指针整块挖空（16px 下的那个洞就是「指针」） */
  compass: {
    ink: [
      {
        kind: 'path',
        d: 'm16.24 7.76-1.804 5.411a2 2 0 0 1-1.265 1.265L7.76 16.24l1.804-5.411a2 2 0 0 1 1.265-1.265z',
      },
      { kind: 'circle', cx: 12, cy: 12, r: 10 },
    ],
    strokeWidth: 1.3,
    cutouts: [
      { shape: { kind: 'path', d: 'm16.24 7.76-1.804 5.411a2 2 0 0 1-1.265 1.265L7.76 16.24l1.804-5.411a2 2 0 0 1 1.265-1.265z' } },
    ],
  },
  /**
   * 封面创作：4 个色点 = 4 个挖孔。
   * T-428 实测 r=1.3 时 16px 下只剩 2 个孔（4 点并成 2 团）⇒ T-429 提到 1.8：
   * 直径 3.6 单位 = 16px 下 2.4px，4 个点全部留得住（实测 4/4）。
   */
  palette: {
    ink: [
      {
        kind: 'path',
        d: 'M12 22a1 1 0 0 1 0-20 10 9 0 0 1 10 9 5 5 0 0 1-5 5h-2.25a1.75 1.75 0 0 0-1.4 2.8l.3.4a1.75 1.75 0 0 1-1.4 2.8z',
      },
    ],
    strokeWidth: 1.3,
    cutouts: [
      { shape: { kind: 'circle', cx: 13.5, cy: 6.5, r: 1.8 } },
      { shape: { kind: 'circle', cx: 17.5, cy: 10.5, r: 1.8 } },
      { shape: { kind: 'circle', cx: 6.5, cy: 12.5, r: 1.8 } },
      { shape: { kind: 'circle', cx: 8.5, cy: 7.5, r: 1.8 } },
    ],
  },
  /**
   * AI 扫榜/排行榜：T-428 判「临界」—— 把手被杯体吃掉（负空间 90% 但无缝）。
   *
   * T-429 试过三种「把手与杯体之间加负空间」的做法，全部实测**不如原样**，故按原样发：
   * · 竖缝 1.6 / 2.2 / 2.6 单位（x=5.7 与 6.3 各一档）：96px 参考变成 3 个孔，
   *   16px 只剩 1 个 ⇒ 门禁按「孔洞掉一半」判糊（红），比原样更差；
   * · 把手外移 1.8 / 2.4 单位：孔洞 1/1 过线，但负空间保留率由 0.91 掉到 0.83/0.84
   *   （＝整体更糊），且 16px 下那道缝仍不到 1px；
   * · 根因：手柄那圈墨只有 1.5 单位宽（16px 下 1px），中间再挖就把它挖没了。
   * 结论：奖杯维持「临界但可辨」（孔洞 1/1、负空间保留 0.91），不为了更像奖杯而变糊。
   */
  trophy: {
    ink: [
      { kind: 'path', d: 'M10 14.66v1.626a2 2 0 0 1-.976 1.696A5 5 0 0 0 7 21.978' },
      { kind: 'path', d: 'M14 14.66v1.626a2 2 0 0 0 .976 1.696A5 5 0 0 1 17 21.978' },
      { kind: 'path', d: 'M18 9h1.5a1 1 0 0 0 0-5H18' },
      { kind: 'path', d: 'M4 22h16' },
      { kind: 'path', d: 'M6 9a6 6 0 0 0 12 0V3a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1z' },
      { kind: 'path', d: 'M6 9H4.5a1 1 0 0 1 0-5H6' },
    ],
    strokeWidth: 2.6,
    cutouts: [],
  },
  /**
   * 漫剧工坊：T-428 实测斜纹 stroke 2 时 16px 下**完全填实**（孔洞 0/2，只剩方盒）。
   *
   * T-429 的第一版只是把刀宽 2 → 2.6，结果**更糟**：round 端帽让刀口沿走向多伸出
   * 1.3 单位，正好捅穿斜盖的上/下边，孔洞与外部连通 ⇒ 16px 与 96px 都是 0 个孔。
   * 所以这里同时改两处：刀宽 2.6（16px 下 1.73px 的缺口留得住）+ cap=butt
   * （刀口止于端点，不捅穿）。实测恢复 2/2 个孔、负空间保留 0.76。
   */
  clapperboard: {
    ink: [
      {
        kind: 'path',
        d: 'M20.2 6 3 11l-.9-2.4c-.3-1.1.3-2.2 1.3-2.5l13.5-4c1.1-.3 2.2.3 2.5 1.3Z',
      },
      { kind: 'path', d: 'm6.2 5.3 3.1 3.9' },
      { kind: 'path', d: 'm12.4 3.4 3.1 4' },
      { kind: 'path', d: 'M3 11h18v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z' },
    ],
    strokeWidth: 1.3,
    cutouts: [
      { shape: { kind: 'path', d: 'm6.2 5.3 3.1 3.9' }, width: 2.6, cap: 'butt' },
      { shape: { kind: 'path', d: 'm12.4 3.4 3.1 4' }, width: 2.6, cap: 'butt' },
    ],
  },
  /** 素材与灵感：灯管涂实，颈部的矩形留墨，16px 下轮廓与灯丝都还在 */
  lightbulb: {
    ink: [
      {
        kind: 'path',
        d: 'M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5',
      },
      { kind: 'path', d: 'M9.6 13.4h4.8v2.6a1 1 0 0 1-1 1h-2.8a1 1 0 0 1-1-1z' },
      { kind: 'path', d: 'M9 18h6' },
      { kind: 'path', d: 'M10 22h4' },
    ],
    strokeWidth: 2.8,
    cutouts: [],
  },
  /** 模型与设置：齿轮涂实，中心轴挖空（r=3.4，含 0.4 的负空间留白） */
  settings: {
    ink: [
      {
        kind: 'path',
        d: 'M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915',
      },
      { kind: 'circle', cx: 12, cy: 12, r: 3 },
    ],
    strokeWidth: 1.3,
    cutouts: [{ shape: { kind: 'circle', cx: 12, cy: 12, r: 3.4 } }],
  },
} satisfies Record<string, FilledIconDef>;

/** 实心图标名 → 几何（唯一来源） */
export const FILLED_ICON_GEOMETRY = GEOMETRY;

/** 实心图标键（'book' | 'compass' | …） */
export type FilledIconKey = keyof typeof FILLED_ICON_GEOMETRY;

/** <Icon name> 里的实心图标名（'filled-book' | 'filled-compass' | …） */
export type FilledIconName = `filled-${FilledIconKey}`;
