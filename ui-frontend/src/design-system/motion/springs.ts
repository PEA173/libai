/**
 * Design System V3 — 物理弹簧动效与缓动预设
 * 专为文学创作工作站定制：兼备极速反馈与温润自然的弹性物理质感。
 */

/** 5 组专业级物理弹簧配置（兼容 Framer Motion 与物理仿真） */
export const springPresets = {
  /** 紧凑脆弹：用于按钮点击、Tab切换、微交互、Tag状态变化 */
  snappy: { type: 'spring' as const, stiffness: 520, damping: 30, mass: 0.7 },
  /** 沉淀归位：用于抽屉收起、卡片拖拽后的就位归位 */
  settle: { type: 'spring' as const, stiffness: 420, damping: 26, mass: 0.9 },
  /** 丝滑平移：用于视口滚动、地图平移、画布拖拽 */
  glide: { type: 'spring' as const, stiffness: 300, damping: 36, mass: 1 },
  /** 浮空悬停：用于卡片hover悬浮抬升、拖拽镜像生成（高张力轻质量） */
  lift: { type: 'spring' as const, stiffness: 700, damping: 36, mass: 0.6 },
  /** 结构重排：用于布局伸缩、网格重排、分栏折叠 */
  reflow: { type: 'spring' as const, stiffness: 360, damping: 30, mass: 1 },
} as const;

/** 标志性贝塞尔缓动曲线 */
export const easingPresets = {
  /** 减速自然停止曲线：起步极快、尾段丝滑滑行 */
  signatureOut: [0.22, 1, 0.36, 1] as const,
  signatureOutCubic: 'cubic-bezier(0.22, 1, 0.36, 1)',
  /** 弹性回弹曲线：带轻微超调前冲弹性 */
  springOut: [0.34, 1.46, 0.5, 1] as const,
  springOutCubic: 'cubic-bezier(0.34, 1.46, 0.5, 1)',
} as const;

/** 动效时间档位（秒与毫秒两组） */
export const durationTokens = {
  fast: 0.15,
  base: 0.24,
  dissolve: 1.0,
  fastMs: 150,
  baseMs: 240,
  dissolveMs: 1000,
} as const;
