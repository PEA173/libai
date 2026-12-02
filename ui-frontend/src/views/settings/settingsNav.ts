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
  { key: 'assistant_mode', label: '助手模式', icon: 'sparkles' },
  { key: 'mobile', label: '远程访问', icon: 'smartphone' },
  { key: 'agent_security', label: '智能体安全与权限', icon: 'shield' },
  { key: 'mcp', label: 'MCP外部连接服务', icon: 'layers' },
  { key: 'plugins', label: '插件', icon: 'package' },
  { key: 'fonts', label: '字体', icon: 'settings' },
  { key: 'shortcuts', label: '快捷键', icon: 'keyboard' },
  { key: 'health', label: '健康诊断', icon: 'stethoscope' },
  { key: 'obsidian', label: 'Obsidian', icon: 'book-marked' },
  { key: 'about', label: '关于与更新', icon: 'sparkles' },
];

/** ?tab= 的合法取值（顺序即左栏顺序） */
export const SETTINGS_TAB_KEYS: string[] = SETTINGS_SECTIONS.map((s) => s.key);

/** 落在不存在的分区上时夹回「通用」：antd 时代那是空白内容区，现在会渲染不出任何分区 */
export function normalizeSettingsTab(key: string | null | undefined): string {
  return key && SETTINGS_TAB_KEYS.includes(key) ? key : 'general';
}
