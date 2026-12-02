/**
 * T-230 —— 封面参数面板宽度：边界数学的唯一一处
 *
 * 用户原话：「给封面参数面板也增加拖拽」（截图里右侧「封面参数」面板宽度是死的）。
 *
 * 为什么要独立成纯函数模块：拖拽、键盘 ←/→、双击复位、刷新读取这四条路径改的是
 * 同一个数，边界只写一处才不会出现「拖拽夹住了、键盘没夹住」这种一半对一半错
 * —— T-229（对话列表拖拽）已经踩过一次，这里直接复用同一套形状。
 *
 * 方向约定（与 T-229 一致）：**向左拖为正**。把手贴在参数面板左外沿，
 * 左外沿往左走 = 面板变宽 = dx > 0，所以「左拖变宽 / 右拖变窄」是同一段代码。
 */

/** 最窄：再窄「参考图权重（人物/背景/场景）」这种长标签就只剩省略号 */
export const COVER_PARAM_MIN_WIDTH = 280;
/** 最宽：参数面板比预览区还宽就主次颠倒 */
export const COVER_PARAM_MAX_WIDTH = 520;
/** 上限还要被视口压一道：宽面板在窄窗口里会把预览区挤没 */
export const COVER_PARAM_MAX_VIEWPORT_RATIO = 0.45;
/** 默认宽：落在 [280, 520] 中间，左右都还有可拖的余量 */
export const COVER_PARAM_DEFAULT_WIDTH = 360;
/** 键盘 ←/→ 每按一次调多少（与 T-229 同一个步长） */
export const COVER_PARAM_KEYBOARD_STEP = 16;
/** 把手命中区宽度（与 T-229 同一个尺寸：用户不该学两套手感） */
export const COVER_PARAM_HANDLE_WIDTH = 6;
/** 底部安全区：最后一屏内容不许贴死在面板底边（会撞上右下角悬浮球） */
export const COVER_PARAM_SAFE_BOTTOM = 24;
/** 持久化键名（固定，改名等于把老用户的宽度丢掉） */
export const COVER_PARAM_WIDTH_STORAGE_KEY = 'ds.cover.paramPanelWidth';

/** 视口允许的最大参数宽：min(520, 视口 45%)，但不低于最窄 */
export function coverParamMaxWidthFor(viewportWidth?: number): number {
  if (!viewportWidth || viewportWidth <= 0) return COVER_PARAM_MAX_WIDTH;
  const byViewport = Math.round(viewportWidth * COVER_PARAM_MAX_VIEWPORT_RATIO);
  return Math.max(COVER_PARAM_MIN_WIDTH, Math.min(COVER_PARAM_MAX_WIDTH, byViewport));
}

/** 把任意宽度夹进 [280, min(520, 视口 45%)]；非数字回落默认宽 */
export function clampCoverParamWidth(width: number, viewportWidth?: number): number {
  const n = Number.isFinite(width) ? Math.round(width) : COVER_PARAM_DEFAULT_WIDTH;
  return Math.max(COVER_PARAM_MIN_WIDTH, Math.min(coverParamMaxWidthFor(viewportWidth), n));
}

/**
 * 拖参数面板左外沿的一步数学。
 *
 * @param startWidth 按下鼠标那一刻的面板宽
 * @param dx 水平位移，**向左为正**（左外沿往左 = 面板变宽）；向右拖是负数
 * @returns 夹好边界的下一个宽度
 *
 * 端点处停住：到 280 或 min(520, 视口 45%) 之后继续拖不再变化（delta 被 room 截断）。
 */
export function applyCoverParamDrag(
  startWidth: number,
  dx: number,
  viewportWidth?: number,
): number {
  const from = clampCoverParamWidth(startWidth, viewportWidth);
  const step = Math.round(Number.isFinite(dx) ? dx : 0);
  const roomUp = coverParamMaxWidthFor(viewportWidth) - from;
  const roomDown = from - COVER_PARAM_MIN_WIDTH;
  const delta = Math.max(-Math.max(0, roomDown), Math.min(Math.max(0, roomUp), step));
  return from + delta;
}

/** localStorage 不可用（隐私模式 / SSR）时降级为「只在本页生效」，宽度不记忆 */
function defaultStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null;
  } catch (err) {
    console.warn('[cover] 本地存储不可用，参数面板宽度不记忆', err);
    return null;
  }
}

/** 读上次的宽度；没存过 / 存坏了 / 存储不可用 → 默认宽 */
export function readCoverParamWidth(storage: Storage | null = defaultStorage()): number {
  if (!storage) return COVER_PARAM_DEFAULT_WIDTH;
  try {
    const raw = storage.getItem(COVER_PARAM_WIDTH_STORAGE_KEY);
    if (raw === null || raw === '') return COVER_PARAM_DEFAULT_WIDTH;
    const parsed = Number.parseInt(raw, 10);
    if (!Number.isFinite(parsed)) return COVER_PARAM_DEFAULT_WIDTH;
    // 存储里可能是老视口下的合法值，先按静态上下限夹一道；视口那道在渲染时再夹
    return clampCoverParamWidth(parsed);
  } catch (err) {
    console.warn('[cover] 读取参数面板宽度失败，用默认宽', err);
    return COVER_PARAM_DEFAULT_WIDTH;
  }
}

/** 写宽度（先夹边界再落盘，返回真正落盘的值） */
export function saveCoverParamWidth(
  width: number,
  storage: Storage | null = defaultStorage(),
): number {
  const next = clampCoverParamWidth(width);
  if (!storage) return next;
  try {
    storage.setItem(COVER_PARAM_WIDTH_STORAGE_KEY, String(next));
  } catch (err) {
    console.warn('[cover] 保存参数面板宽度失败，本次会话仍生效', err);
  }
  return next;
}
