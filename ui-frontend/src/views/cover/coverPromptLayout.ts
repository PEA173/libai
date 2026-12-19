/**
 * coverPromptLayout —— 提示词与排版对齐（封面整批 批4-14）
 *
 * 标题位置 / 画幅比例 / 目标平台进 prompt 组装：底部标题就留底部负空间，
 * 5:7 就写 5:7，不再写死 top 30% + 3:4 与步3排版互相拆台。
 * 纯函数，director 拼接、请求 builder、后端同口径（backend cover.py 有镜像实现）。
 */
import type { CoverTitlePosition } from './coverOverlayLayout';

export function negativeSpaceClause(
  position: CoverTitlePosition,
  vertical = false,
): string {
  if (vertical) {
    return 'clean darkened negative space on the right 28% for vertical book title';
  }
  if (position === 'bottom') {
    return 'clean darkened negative space at bottom 30% for book title';
  }
  if (position === 'center') {
    return 'clean darkened negative space in the center band for book title, subject above and below the title band';
  }
  return 'clean darkened negative space at top 30% for book title';
}

/** 宽高 → 比例标签（与平台规格同口径：600×800=3:4、500×700=5:7、188×270≈17K 窄高） */
export function aspectLabelOf(width: number, height: number): string {
  if (!width || !height) return '3:4';
  const ratio = width / height;
  const known: Array<[number, string]> = [
    [3 / 4, '3:4'],
    [5 / 7, '5:7'],
    [2 / 3, '2:3'],
    [1, '1:1'],
    [4 / 3, '4:3'],
    [9 / 16, '9:16'],
    [16 / 9, '16:9'],
    [188 / 270, '188:270'],
  ];
  for (const [value, label] of known) {
    if (Math.abs(ratio - value) / value < 0.01) return label;
  }
  const gcd = (a: number, b: number): number => (b === 0 ? a : gcd(b, a % b));
  const d = gcd(Math.round(width), Math.round(height)) || 1;
  return `${Math.round(width / d)}:${Math.round(height / d)}`;
}

export interface CoverPromptLayoutInput {
  position: CoverTitlePosition;
  vertical?: boolean;
  width: number;
  height: number;
  /** 目标平台短名（如 晋江 / 番茄），可空 */
  platformName?: string;
}

/** 拼进 prompt 的版式子句：负空间位置 + 画幅 + 平台 + 无文字 */
export function coverPromptLayoutClause(input: CoverPromptLayoutInput): string {
  const aspect = aspectLabelOf(input.width, input.height);
  const platform = input.platformName ? ` for ${input.platformName} platform cover` : '';
  return [
    `vertical ${aspect} book cover composition${platform}`,
    negativeSpaceClause(input.position, input.vertical),
    'no text, no watermark',
  ].join(', ');
}

/** 去掉 prompt 里与当前排版冲突的旧负空间子句（top/bottom/center/right 写死句） */
export function stripConflictingNegativeSpace(prompt: string): string {
  return String(prompt || '')
    .replace(/,?\s*clean (?:darkened |light )?negative space (?:at top \d+%|at bottom \d+%|in the center band|on the right \d+%|in top-third|in bottom-third)[^,]*/gi, '')
    .replace(/,?\s*vertical \d+:\d+ book cover composition/gi, '')
    .replace(/\s*,\s*,/g, ', ')
    .replace(/^\s*,\s*/, '')
    .trim();
}
