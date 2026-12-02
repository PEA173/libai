/* ========================================
 * 浮层定位工具（T-210 缺陷④）
 *
 * 问题：悬浮菜单/提示一律 position:absolute + left:0，锚点贴着窗口右缘时整块溢出视口，
 * 文字被窗口边缘切掉（实测权限菜单 width:178 贴右时右侧溢出 40~120px）。
 *
 * 这里只做一件事：给「锚点矩形 + 浮层尺寸 + 视口尺寸」算一个**必然落在视口内**的坐标。
 * 纯函数、无 DOM 依赖，便于断言；组件只负责把算出来的坐标填进 style。
 *
 * 规则优先级（与主流浮层库一致）：
 *   1. 优先按调用方期望的方向展开（默认向右）；
 *   2. 会溢出视口右边 → 翻转到左侧（贴边向左展开）；
 *   3. 翻转后仍溢出（锚点比浮层还窄、或视口本身太窄）→ 夹到 margin 内，宽度收窄到装得下；
 *   4. 纵向同理：优先向上（bottom-anchored），装不下翻到下方，再不够就夹紧。
 * ======================================== */

/** 锚点矩形：只用视口坐标（getBoundingClientRect 的四个值） */
export interface AnchorRect {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/** 视口尺寸：window.innerWidth / innerHeight */
export interface ViewportSize {
  width: number;
  height: number;
}

export interface PlaceOptions {
  /** 浮层与锚点的间距（px），默认 6 */
  gap?: number;
  /** 浮层与视口边缘的最小留白（px），默认 8 */
  margin?: number;
  /** 期望展开方向：right = 浮层左边缘对齐锚点左缘（向右长）；left = 右边缘对齐锚点右缘 */
  preferredSide?: 'right' | 'left';
}

export interface HorizontalPlacement {
  /** 浮层左边缘的视口坐标 */
  left: number;
  /** 浮层右边缘的视口坐标（= left + width） */
  right: number;
  /** 可用宽度：视口比面板还窄时收窄，保证不溢出 */
  width: number;
  /** 实际展开方向 */
  side: 'right' | 'left';
}

export interface VerticalPlacement {
  /** 浮层上边缘的视口坐标 */
  top: number;
  bottom: number;
  side: 'above' | 'below';
}

const clamp = (value: number, min: number, max: number): number =>
  Math.min(Math.max(value, min), Math.max(min, max));

/**
 * 水平定位：保证 left >= margin 且 right <= viewport.width - margin（panelWidth 装得下时）。
 * 装不下时宽度收窄到 viewport.width - 2 * margin，仍然不溢出。
 */
export function placeHorizontally(
  anchor: AnchorRect,
  panelWidth: number,
  viewport: ViewportSize,
  options: PlaceOptions = {},
): HorizontalPlacement {
  const margin = options.margin ?? 8;
  const preferred = options.preferredSide ?? 'right';
  const maxWidth = Math.max(0, viewport.width - margin * 2);
  const width = Math.min(Math.max(0, panelWidth), maxWidth);

  const rightAligned = { left: anchor.right - width, side: 'left' as const };
  const leftAligned = { left: anchor.left, side: 'right' as const };

  const fits = (left: number) => left >= margin && left + width <= viewport.width - margin;

  const first = preferred === 'right' ? leftAligned : rightAligned;
  const second = preferred === 'right' ? rightAligned : leftAligned;

  const chosen = fits(first.left) ? first : fits(second.left) ? second : first;
  const left = clamp(chosen.left, margin, viewport.width - margin - width);

  return { left, right: left + width, width, side: chosen.side };
}

/**
 * 垂直定位：优先在锚点上方（聊天输入区这类底部锚点向上弹），装不下翻到下方，
 * 两边都装不下就取空间更大的一侧并夹紧到视口内。
 */
export function placeVertically(
  anchor: AnchorRect,
  panelHeight: number,
  viewport: ViewportSize,
  options: PlaceOptions = {},
): VerticalPlacement {
  const gap = options.gap ?? 6;
  const margin = options.margin ?? 8;
  const maxHeight = Math.max(0, viewport.height - margin * 2);
  const height = Math.min(Math.max(0, panelHeight), maxHeight);

  const aboveTop = anchor.top - gap - height;
  const belowTop = anchor.bottom + gap;

  const fitsAbove = aboveTop >= margin;
  const fitsBelow = belowTop + height <= viewport.height - margin;

  if (fitsAbove && !fitsBelow) {
    const top = clamp(aboveTop, margin, viewport.height - margin - height);
    return { top, bottom: top + height, side: 'above' };
  }
  if (fitsBelow && !fitsAbove) {
    const top = clamp(belowTop, margin, viewport.height - margin - height);
    return { top, bottom: top + height, side: 'below' };
  }
  if (fitsAbove && fitsBelow) {
    const top = clamp(aboveTop, margin, viewport.height - margin - height);
    return { top, bottom: top + height, side: 'above' };
  }
  // 两边都装不下：选空间更大的一侧，再夹进视口
  const roomAbove = anchor.top - gap - margin;
  const roomBelow = viewport.height - margin - (anchor.bottom + gap);
  const side: 'above' | 'below' = roomAbove >= roomBelow ? 'above' : 'below';
  const raw = side === 'above' ? aboveTop : belowTop;
  const top = clamp(raw, margin, viewport.height - margin - height);
  return { top, bottom: top + height, side };
}
