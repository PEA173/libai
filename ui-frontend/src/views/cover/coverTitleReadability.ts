/**
 * coverTitleReadability —— 书名在缩略图上还看不看得清（T-278 界面侧接线）
 *
 * T-270 的 checkCoverReadability 是纯函数，它要三个数：画布宽度、字号（画布像素）、
 * 书名几个字。界面这边：
 *  - 画布宽度 = 目标平台画布（或手动分辨率）；
 *  - 字号 = 用户填的（留空则按画布宽 7% 自动，和下载时真正画上去的算法同一个常量）；
 *  - 书名几个字 = 去掉空白后的字符数（中文按一字宽估算，纯函数里已声明该口径）。
 *
 * 7% 是下载叠加层一直用的比例（w * 0.07）。抽成一个常量是为了「界面上说的字号」
 * 和「下载图里真正画出来的字号」永远一致 —— 两边各写一个数字早晚会漂。
 */
import { checkCoverReadability, type ReadabilityReport } from './coverPlatformSpecs';

/** 书名相对画布宽度的默认字号比例 */
export const TITLE_FONT_RATIO = 0.07;

/** 画布宽度对应的自动字号（画布像素，向上取整避免踩在阈值下沿） */
export function autoTitleFontPx(canvasWidth: number): number {
  if (!Number.isFinite(canvasWidth) || canvasWidth <= 0) return 0;
  return Math.round(canvasWidth * TITLE_FONT_RATIO);
}

/** 书名几个字：空白不计（书名几乎不会用空格撑宽） */
export function titleLengthOf(titleText: string): number {
  return Array.from(String(titleText || '').replace(/\s/g, '')).length;
}

export interface TitleReadabilityInput {
  readonly titleText: string;
  /** 出图画布宽度（px） */
  readonly canvasWidth: number;
  /** 实际字号（px，画布口径）；null 表示跟随画布自动 */
  readonly titleFontPx: number | null;
}

/** 界面要显示的可读性报告（字号为自动值时也返回实际用了多少 px） */
export interface TitleReadabilityResult extends ReadabilityReport {
  /** 本次判定实际使用的字号（画布像素） */
  readonly usedFontPx: number;
}

export function readTitleReadability(input: TitleReadabilityInput): TitleReadabilityResult {
  const usedFontPx =
    input.titleFontPx != null && Number.isFinite(input.titleFontPx) && input.titleFontPx > 0
      ? Math.round(input.titleFontPx)
      : autoTitleFontPx(input.canvasWidth);
  const report = checkCoverReadability({
    titleFontPx: usedFontPx,
    canvasWidth: input.canvasWidth,
    titleLength: titleLengthOf(input.titleText),
  });
  return { ...report, usedFontPx };
}
