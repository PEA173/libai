/**
 * coverOverlayLayout —— 叠字排版单一真源（封面整批 批2-6）
 *
 * DOM 预览、Canvas 烘焙、小图压测共用同一份布局结果：给定画布宽高与文字，
 * 纯函数算出折行、字号与每一层（角标 / 分层小字 / 书名 / 副标题 / 作者 /
 * 印章）的中心 Y。预览按显示宽调用、烘焙按导出宽调用，比例一致 ⇒ 所见即成品。
 * 测宽通过回调注入：浏览器里用 Canvas measureText，测试里用确定性桩。
 */
import { autoTitleFontPx } from './coverTitleReadability';

export type CoverTitlePosition = 'top' | 'center' | 'bottom';

export interface CoverOverlayInput {
  width: number;
  height: number;
  titleText: string;
  /** 分层标题小字行（书名上方一行小字，可空） */
  subtitleText?: string;
  labelText?: string;
  authorText?: string;
  /** 印章小字（右下角竖排小方章，可空） */
  sealText?: string;
  position: CoverTitlePosition;
  vertical: boolean;
  /** 书名字号（与 width 同口径的像素）；null = 按画布宽自动 */
  titleFontPx: number | null;
  /** 版式放大系数（视觉中心大字等），默认 1 */
  titleScale?: number;
  /** 竖排列位置：right=右侧 78% 列，center=居中列 */
  verticalColumn?: 'right' | 'center';
  measure: (text: string, fontPx: number, bold: boolean) => number;
}

export interface CoverOverlayLayout {
  titleSize: number;
  subtitleSize: number;
  labelSize: number;
  authorSize: number;
  sealSize: number;
  /** 横排折行结果（竖排时为空） */
  titleLines: string[];
  lineHeight: number;
  /** 书名块中心 Y（横排多行时为块中心） */
  titleCenterY: number;
  firstLineY: number;
  labelY: number | null;
  subtitleY: number | null;
  authorY: number | null;
  /** 印章中心点与边长（无印章为 null） */
  seal: { x: number; y: number; box: number } | null;
  vertical: {
    chars: string[];
    size: number;
    colX: number;
    startY: number;
    stepY: number;
  } | null;
}

/** 标题锚点：顶部 12% / 居中 50% / 底部 88%（与历史烘焙口径一致） */
export function titleAnchorY(position: CoverTitlePosition, height: number): number {
  if (position === 'top') return height * 0.12;
  if (position === 'bottom') return height * 0.88;
  return height * 0.5;
}

export function layoutCoverOverlay(input: CoverOverlayInput): CoverOverlayLayout {
  const w = Math.max(1, input.width);
  const h = Math.max(1, input.height);
  const title = (input.titleText || '').trim();
  const subtitle = (input.subtitleText || '').trim();
  const label = (input.labelText || '').trim();
  const author = (input.authorText || '').trim();
  const sealText = (input.sealText || '').trim();

  const baseSize =
    input.titleFontPx != null && Number.isFinite(input.titleFontPx) && input.titleFontPx > 0
      ? input.titleFontPx
      : autoTitleFontPx(w);
  const titleSize0 = Math.max(1, Math.round(baseSize * (input.titleScale || 1)));
  const subtitleSize = Math.max(1, Math.round(titleSize0 * 0.42));
  const labelSize = Math.max(1, Math.round(titleSize0 * 0.32));
  // 作者名收小：标题字号 38%（旧口径 50% 偏大，见审查 §五）
  const authorSize = Math.max(1, Math.round(titleSize0 * 0.38));
  const sealSize = Math.max(1, Math.round(titleSize0 * 0.34));

  const anchorY = titleAnchorY(input.position, h);

  let vertical: CoverOverlayLayout['vertical'] = null;
  let titleLines: string[] = [];
  let titleSize = titleSize0;
  let lineHeight = titleSize * 1.26;

  if (input.vertical && title) {
    const chars = Array.from(title);
    const maxColH = h * 0.68;
    let vSize = titleSize0;
    const minSize = Math.max(8, Math.round(titleSize0 * 0.4));
    while (vSize > minSize && chars.length * vSize * 1.15 > maxColH) vSize -= 1;
    const stepY = vSize * 1.12;
    const startY = Math.max(h * 0.14, (h - chars.length * stepY) / 2 + vSize * 0.5);
    vertical = {
      chars,
      size: vSize,
      colX: input.verticalColumn === 'center' ? w * 0.5 : w * 0.78,
      startY,
      stepY,
    };
    titleSize = vSize;
    lineHeight = stepY;
  } else if (title) {
    const maxLineWidth = w * 0.84;
    let drawSize = titleSize0;
    const minShrink = Math.max(8, Math.round(titleSize0 * 0.62));
    while (drawSize > minShrink && input.measure(title, drawSize, true) > maxLineWidth * 1.9) {
      drawSize -= 1;
    }
    titleSize = drawSize;
    lineHeight = drawSize * 1.26;
    let cur = '';
    for (const ch of Array.from(title)) {
      const test = cur + ch;
      if (cur && input.measure(test, drawSize, true) > maxLineWidth) {
        titleLines.push(cur);
        cur = ch;
      } else {
        cur = test;
      }
    }
    if (cur) titleLines.push(cur);
  }

  const titleBlockH = vertical
    ? vertical.chars.length * vertical.stepY
    : Math.max(1, titleLines.length) * lineHeight;
  // 横排：锚点是书名块中心；竖排：锚点仍给标签/作者定位用（列中心）
  const titleCenterY = vertical
    ? vertical.startY + ((vertical.chars.length - 1) * vertical.stepY) / 2
    : anchorY;
  const firstLineY = titleCenterY - ((Math.max(1, titleLines.length) - 1) * lineHeight) / 2;

  // 分层：角标在最上，其次小字行，再书名块；作者在书名块下方。
  // 全部按书名块真实高度推，不再按单行假定位（多行不压字）。
  const blockTop = titleCenterY - titleBlockH / 2;
  const blockBottom = titleCenterY + titleBlockH / 2;
  let cursorTop = blockTop;
  let subtitleY: number | null = null;
  if (subtitle) {
    subtitleY = cursorTop - subtitleSize * 0.85;
    cursorTop = subtitleY - subtitleSize * 0.6;
  }
  let labelY: number | null = null;
  if (label) {
    labelY = cursorTop - labelSize * 1.05;
  }
  const authorY = author ? (title ? blockBottom + authorSize * 1.15 : anchorY) : null;

  const seal = sealText
    ? {
        x: w * 0.88,
        y: h * 0.9,
        box: Math.max(sealSize * 1.7, Math.min(w, h) * 0.11),
      }
    : null;

  return {
    titleSize,
    subtitleSize,
    labelSize,
    authorSize,
    sealSize,
    titleLines,
    lineHeight,
    titleCenterY,
    firstLineY,
    labelY,
    subtitleY,
    authorY,
    seal,
    vertical,
  };
}

/** 版式预设 → 叠字布局参数（批3-11：版式选择映射到烘焙布局，与步3位置同一套） */
export interface CoverLayoutPresetEffect {
  position: CoverTitlePosition;
  vertical: boolean;
  verticalColumn: 'right' | 'center';
  titleScale: number;
}

export function layoutPresetEffect(layoutId: string): CoverLayoutPresetEffect | null {
  switch (layoutId) {
    case 'top_center':
    case 'feilu_multiline_top':
    case 'diagonal_badge':
      return { position: 'top', vertical: false, verticalColumn: 'right', titleScale: 1 };
    case 'bottom_center':
      return { position: 'bottom', vertical: false, verticalColumn: 'right', titleScale: 1 };
    case 'center_bold':
      return { position: 'center', vertical: false, verticalColumn: 'right', titleScale: 1.25 };
    case 'editorial_split':
      return { position: 'center', vertical: false, verticalColumn: 'right', titleScale: 0.92 };
    case 'vertical_right':
      return { position: 'top', vertical: true, verticalColumn: 'right', titleScale: 1 };
    case 'vertical_center':
      return { position: 'center', vertical: true, verticalColumn: 'center', titleScale: 1 };
    default:
      return null;
  }
}
