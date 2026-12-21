/* ========================================
 * settingsNav — 设置页分区清单（唯一真源）
 *
 * 2026-11-06（T-368）从 Settings.tsx 里抽出来：设置页的横向 tab 撤掉了，
 * 分区导航搬到左侧工作区（workspacePanel: 'show' + panelKind: 'settings-nav'）。
 * 于是「有哪几个分区」必须只有一份：左栏渲染的就是这份，主区按 key 取 children，
 * 两边各写一份清单迟早会出现「左栏有、主区没有」或反之。
 *
 * key 与 URL 的 ?tab= 一一对应（Settings.tsx 读它、路由重定向写它），
 * 改 key 等于改深链，旧书签会静默落到「通用」，所以 key 不要随手重命名。
 * ======================================== */
import type { IconName } from '@/design-system/icons';

export interface SettingsSection {
  /** URL ?tab= 的取值 */
  key: string;
  /** 左栏显示的分区名 */
  label: string;
  icon: IconName;
}

export const SETTINGS_SECTIONS: SettingsSection[] = [
  { key: 'general', label: '通用', icon: 'settings' },
  { key: 'download_export', label: '下载与导出', icon: 'download' },
  { key: 'mobile', label: '远程访问', icon: 'smartphone' },
  { key: 'agent_security', label: '助手与权限', icon: 'shield' },
  /* 批3 Aris 合并：原五条（人设与记忆/Aris 人设/故事状态账/记忆连接器/巩固与成长）
     + Obsidian 合并为一条「Aris 人设与记忆」单页内页签，旧 key 走下方映射重定向 */
  { key: 'aris', label: 'Aris 人设与记忆', icon: 'bot' },
  { key: 'mcp', label: 'MCP外部连接服务', icon: 'layers' },
  /* 插件只有一个入口 /plugins（左栏）；设置内不再重复挂载同一页，
     旧深链 ?tab=plugins 由 Settings 重定向到 /plugins */
  { key: 'health', label: '健康诊断', icon: 'stethoscope' },
  { key: 'about', label: '关于与更新', icon: 'info' },
];

/**
 * Aris 单页锚点（2026-12-19 瘦身）：六页签撤掉，日常只剩三节——
 * 性格 / 待确认 / 记忆；连接 Obsidian 与高级（故事账/成长）折在页尾。
 * 旧 ?aris= 六种深链不改值，靠 resolveArisSection 映射到新落点：
 * persona→性格，profile/capsules→记忆，connectors→连接 Obsidian 折，
 * ledger/growth→高级折。新增 pending/memory 两个锚点值。
 */
export const ARIS_ANCHORS = [
  { key: 'persona', label: '性格' },
  { key: 'pending', label: '最近学会的' },
  { key: 'memory', label: '记忆' },
] as const;
export type ArisAnchor = (typeof ARIS_ANCHORS)[number]['key'];

/** 旧六页签 key（深链兼容，不再渲染为页签） */
export const ARIS_LEGACY_SUB_TABS = [
  'persona', 'profile', 'capsules', 'ledger', 'connectors', 'growth',
] as const;
export type ArisSubTab = (typeof ARIS_LEGACY_SUB_TABS)[number];

export type ArisSection =
  | 'persona' | 'pending' | 'memory' | 'obsidian' | 'advanced-ledger' | 'advanced-growth';

export function resolveArisSection(key: string | null | undefined): ArisSection | null {
  switch (key) {
    case 'persona': return 'persona';
    case 'pending': return 'pending';
    case 'memory':
    case 'profile':
    case 'capsules': return 'memory';
    case 'connectors': return 'obsidian';
    case 'ledger': return 'advanced-ledger';
    case 'growth': return 'advanced-growth';
    default: return null;
  }
}

export function normalizeArisSubTab(key: string | null | undefined): ArisSubTab {
  return (ARIS_LEGACY_SUB_TABS as readonly string[]).includes(key ?? '')
    ? (key as ArisSubTab)
    : 'persona';
}

/** 旧分区 key → Aris 内页签（旧深链重定向对应页签，不 404、不落通用） */
export const LEGACY_ARIS_TAB_MAP: Record<string, ArisSubTab> = {
  memory_center: 'capsules',
  persona_hexagon: 'persona',
  story_ledger: 'ledger',
  connectors_center: 'connectors',
  growth_center: 'growth',
  obsidian: 'connectors',
};

/** ?tab= 的合法取值（顺序即左栏顺序） */
export const SETTINGS_TAB_KEYS: string[] = SETTINGS_SECTIONS.map((s) => s.key);

/** 落在不存在的分区上时夹回「通用」：antd 时代那是空白内容区，现在会渲染不出任何分区 */
/** 已合并分区旧深链 → 新落点（不 404、不落错页）：字体/快捷键并入通用，助手模式并入助手与权限 */
export const LEGACY_SETTINGS_TAB_MAP: Record<string, string> = {
  fonts: 'general',
  shortcuts: 'general',
  assistant_mode: 'agent_security',
  // 下载中心/命令面板旧深链 tab=download → 下载与导出分区（此前静默落通用页）
  download: 'download_export',
  // 浏览器工具栏扩展入口 tab=extensions → 通用页扩展区（展开+滚动，见 Settings.tsx）
  extensions: 'general',
};

export function normalizeSettingsTab(key: string | null | undefined): string {
  if (key && key in LEGACY_ARIS_TAB_MAP) return 'aris';
  if (key && key in LEGACY_SETTINGS_TAB_MAP) return LEGACY_SETTINGS_TAB_MAP[key];
  return key && SETTINGS_TAB_KEYS.includes(key) ? key : 'general';
}

/** 分区显示名（页头标题用；未知 key 回落「通用」） */
export function settingsSectionLabel(key: string): string {
  return SETTINGS_SECTIONS.find((s) => s.key === key)?.label ?? '通用';
}
