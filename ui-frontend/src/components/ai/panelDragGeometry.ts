/**
 * 悬浮 AI 面板拖拽几何（2026-12-20 用户报「面板拖拽逻辑有错」）。
 *
 * 旧逻辑三处反直觉：
 *  1. 面板左锚定（拖过位置 / 球在左半屏）时，左缘把手调宽只改 width，
 *     左缘不动、面板向右长——把手不跟手，右缘还被推出视口，关闭钮出屏。
 *  2. 调宽从存储宽（可达 1200）起算，渲染宽被 880 / 视口夹住，
 *     先拖一段毫无反应（死区），之后才突然跟手。
 *  3. 头部拖移钳制允许 x = -width+120，面板大半拖出屏外找不回。
 *
 * 本模块只算几何：左缘调宽 = 右缘锚定，左缘跟光标；拖移 = 整面板留在视口内。
 */
export const PANEL_EDGE_MARGIN = 8;
export const PANEL_FLOAT_MAX_WIDTH = 880;
export const PANEL_FLOAT_MIN_WIDTH = 360;

export interface PanelPos { x: number; y: number }

/** 渲染宽上限：与 GlobalAIAssistant 的 floatWidth 同口径，调宽不得越过它（防死区） */
export function floatWidthCap(viewportWidth: number): number {
  // 窄窗（<384）下限让位视口：360 死下限会让面板宽于视口溢出屏外
  const minW = Math.min(PANEL_FLOAT_MIN_WIDTH, Math.max(280, viewportWidth - 16));
  return Math.min(PANEL_FLOAT_MAX_WIDTH, Math.max(minW, viewportWidth - 24));
}

/** 贴边吸附：松手时距任一边缘 ≤12px 吸到边距位（与球贴边同手感） */
export const PANEL_SNAP_DISTANCE = 12;
export function snapPanelPos(
  pos: PanelPos, floatWidth: number, floatHeight: number,
  viewportWidth: number, viewportHeight: number, bottomGap: number,
): PanelPos {
  const c = clampPanelPos(pos, floatWidth, floatHeight, viewportWidth, viewportHeight, bottomGap);
  const maxX = Math.max(PANEL_EDGE_MARGIN, viewportWidth - floatWidth - PANEL_EDGE_MARGIN);
  const maxY = Math.max(PANEL_EDGE_MARGIN, viewportHeight - bottomGap - floatHeight);
  return {
    x: c.x - PANEL_EDGE_MARGIN <= PANEL_SNAP_DISTANCE ? PANEL_EDGE_MARGIN
      : maxX - c.x <= PANEL_SNAP_DISTANCE ? maxX : c.x,
    y: c.y - PANEL_EDGE_MARGIN <= PANEL_SNAP_DISTANCE ? PANEL_EDGE_MARGIN
      : maxY - c.y <= PANEL_SNAP_DISTANCE ? maxY : c.y,
  };
}

/** 头部拖移 / 旧持久化位置钳制：整面板留在视口内（底边另让状态栏，由调用方给 bottomGap） */
export function clampPanelPos(
  pos: PanelPos,
  floatWidth: number,
  floatHeight: number,
  viewportWidth: number,
  viewportHeight: number,
  bottomGap: number,
): PanelPos {
  const maxX = Math.max(PANEL_EDGE_MARGIN, viewportWidth - floatWidth - PANEL_EDGE_MARGIN);
  const maxY = Math.max(PANEL_EDGE_MARGIN, viewportHeight - bottomGap - floatHeight);
  return {
    x: Math.max(PANEL_EDGE_MARGIN, Math.min(maxX, Math.round(pos.x))),
    y: Math.max(PANEL_EDGE_MARGIN, Math.min(maxY, Math.round(pos.y))),
  };
}

/**
 * 左缘把手调宽：右缘锚定不动，左缘跟光标。
 * 返回新的渲染宽与左缘 x；左缘顶到视口边距时宽度同步停住（不许右缘被推出去）。
 */
export function resizeFromLeftEdge(
  desiredWidth: number,
  rightEdge: number,
  viewportWidth: number,
): { width: number; x: number } {
  const cap = Math.min(floatWidthCap(viewportWidth), rightEdge - PANEL_EDGE_MARGIN);
  const width = Math.max(PANEL_FLOAT_MIN_WIDTH, Math.min(cap, Math.round(desiredWidth)));
  return { width, x: Math.round(rightEdge - width) };
}

/* ── 全框 resize（2026-12-20 用户：「面板的拖拽逻辑给我优化，改为全框都可以
   拖拽，还能放大缩小」）────────────────────────────────────────────
   窗口惯例：四边 + 四角拖 = 放大缩小（对边锚定、拖边跟光标），
   头部拖 = 移动。旧左缘竖胶囊把手由此退役，左缘帧条取代之。 */
export const PANEL_FLOAT_MIN_HEIGHT = 420;
/** 底边让状态栏：28px 状态栏 + 18px 间距（与 GlobalAIAssistant 同一口径） */
export const PANEL_BOTTOM_GAP = 28 + 18;

export type PanelFrameDir = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';

export interface PanelFrameRect { x: number; y: number; width: number; height: number }
export interface PanelViewport { width: number; height: number }

/**
 * 全框 resize 一步几何：对边锚定、拖边跟光标、整框钳制视口内。
 *
 * @param startRect 拖拽起点渲染矩形（视口坐标）
 * @param dir 拖的是哪条边/哪个角
 * @param dx/dy 光标自起点位移
 * @param viewport 视口宽高
 * @param bottomGap 底边让位（状态栏，默认 PANEL_BOTTOM_GAP）
 * @param maxWidth 可达渲染宽上限（调用方按存储口径换算，防渲染夹子死区）；
 *                 不传 = floatWidthCap(viewport.width)
 * @param minWidth 渲染宽下限（列表展开时 = 列表宽 + 聊天列下限，比 360 大）
 */
export function resizePanelFrame(
  startRect: PanelFrameRect,
  dir: PanelFrameDir,
  dx: number,
  dy: number,
  viewport: PanelViewport,
  bottomGap: number = PANEL_BOTTOM_GAP,
  maxWidth?: number,
  minWidth: number = PANEL_FLOAT_MIN_WIDTH,
): PanelFrameRect {
  const vw = viewport.width;
  const vh = viewport.height;
  const right = startRect.x + startRect.width;
  const bottom = startRect.y + startRect.height;
  const widthCap = Math.max(minWidth, Math.min(maxWidth ?? floatWidthCap(vw), floatWidthCap(vw)));
  let { x, y, width, height } = startRect;

  if (dir.includes('e')) {
    // 左缘锚定，右缘跟光标；右缘不越视口边距
    const cap = Math.min(widthCap, vw - PANEL_EDGE_MARGIN - startRect.x);
    width = Math.max(Math.min(minWidth, cap), Math.min(cap, Math.round(startRect.width + dx)));
    x = startRect.x;
  } else if (dir.includes('w')) {
    // 右缘锚定，左缘跟光标；左缘顶边距时宽度同步停住
    const cap = Math.min(widthCap, right - PANEL_EDGE_MARGIN);
    width = Math.max(Math.min(minWidth, cap), Math.min(cap, Math.round(startRect.width - dx)));
    x = Math.round(right - width);
  }

  if (dir.includes('s')) {
    // 顶缘锚定，底缘跟光标；底边不压状态栏
    const cap = vh - bottomGap - startRect.y;
    height = Math.max(Math.min(PANEL_FLOAT_MIN_HEIGHT, Math.max(300, cap)), Math.min(cap, Math.round(startRect.height + dy)));
    y = startRect.y;
  } else if (dir.includes('n')) {
    // 底缘锚定，顶缘跟光标；顶缘顶边距时高度同步停住
    const cap = bottom - PANEL_EDGE_MARGIN;
    height = Math.max(Math.min(PANEL_FLOAT_MIN_HEIGHT, Math.max(300, cap)), Math.min(cap, Math.round(startRect.height - dy)));
    y = Math.round(bottom - height);
  }

  return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) };
}

/** 高度渲染钳制：存量 panelHeight 优先，夹进 [420, 视口 - 底栏 gap - 边距] */
export function clampPanelHeight(height: number, viewportHeight: number, bottomGap: number = PANEL_BOTTOM_GAP): number {
  // 小高窗下限让位视口，防 420 死下限溢出屏外
  const minH = Math.min(PANEL_FLOAT_MIN_HEIGHT, Math.max(300, viewportHeight - bottomGap - PANEL_EDGE_MARGIN));
  const cap = Math.max(minH, viewportHeight - bottomGap - PANEL_EDGE_MARGIN);
  return Math.max(minH, Math.min(cap, Math.round(height)));
}
