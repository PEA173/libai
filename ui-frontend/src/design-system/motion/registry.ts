/* ========================================
 * Design System V2 — Motion Glyph Registry（过程式 SVG 动画注册表）
 *
 * 实现说明：为避免数百 KB 的 Lottie JSON 与运行时开销（§81 性能红线），
 * 状态动画采用「过程式 SVG + 统一 CSS 关键帧」实现（glyph.css）。
 * 命名红线：非真实 Lottie（lottie-web）不得冠名 Lottie，故称 Glyph。
 * 全部动画仅使用 transform / opacity（GPU 友好）。
 * ======================================== */

export const glyphNames = [
  'loading',
  'success',
  'error',
  'warning',
  'thinking',
  'generating',
  'sync',
  'saved',
  'unsaved',
  'empty',
  'offline',
] as const;

export type GlyphName = (typeof glyphNames)[number];

export interface GlyphMeta {
  label: string;
  /** 建议单次时长 ms（循环动画为单周期） */
  duration: number;
  loopByDefault: boolean;
}

export const glyphRegistry: Record<GlyphName, GlyphMeta> = {
  loading: { label: '加载中', duration: 900, loopByDefault: true },
  success: { label: '成功', duration: 500, loopByDefault: false },
  error: { label: '失败', duration: 500, loopByDefault: false },
  warning: { label: '警告', duration: 600, loopByDefault: false },
  thinking: { label: '思考中', duration: 900, loopByDefault: true },
  generating: { label: '生成中', duration: 1200, loopByDefault: true },
  sync: { label: '同步中', duration: 1000, loopByDefault: true },
  saved: { label: '已保存', duration: 700, loopByDefault: false },
  unsaved: { label: '未保存', duration: 1000, loopByDefault: true },
  empty: { label: '空状态', duration: 1600, loopByDefault: true },
  offline: { label: '离线', duration: 1400, loopByDefault: true },
};