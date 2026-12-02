/* ========================================
 * Design System V1 — 导航项图标映射（唯一来源）
 * navigationRegistry 的 id → Icon Registry 图标名
 * AppSidebar / ActivityBar / EntriesView / Playground 共用
 * ======================================== */
import type { IconName } from '../icons';

export const NAV_ICON_MAP: Record<string, IconName> = {
  bookshelf: 'book',
  market: 'trophy',
  cover: 'palette',
  skills: 'wrench',
  learning: 'brain',
  'trope-library': 'book',
  meme3: 'book',
  melt: 'book-marked',
  incubation: 'compass',
  models: 'settings',
  'local-engine': 'cpu',
  'mobile-sync': 'smartphone',
  history: 'clock',
  agent: 'zap',
  settings: 'settings',
  health: 'stethoscope',
  obsidian: 'book-marked',
  inspiration: 'lightbulb',
  fusion: 'boxes',
  'drama-workshop': 'clapperboard',
  'design-system': 'palette',
};

export function navIconName(id: string): IconName {
  return NAV_ICON_MAP[id] ?? 'circle';
}