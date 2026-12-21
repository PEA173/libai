/**
 * 创作工具子页的中文名（唯一来源）
 *
 * 2026-12-20 菜单合并线B：大纲独立页下线（大纲只住编辑器右栏），
 * 工具页只剩「阅读分析」；旧大纲/维度链接改指编辑器（见 ToolsLayout）。
 */
export const TOOL_LABELS = {
  analysis: '阅读分析',
} as const;

export type ToolKey = keyof typeof TOOL_LABELS;

/** 兼容旧版各子维度标签字典，防止历史外链解析时名称丢失 */
export const LEGACY_TOOL_LABELS: Record<string, string> = {
  graph: '人物关系',
  map: '世界地图',
  timeline: '时间线',
  bible: '小说百科',
  factions: '势力',
  conflicts: '冲突',
  analysis: '阅读分析',
  outline: '大纲设定总览',
};

/** 未知 key 返回 null，由调用方决定兜底文案（优先 TOOL_LABELS，其次容错 LEGACY） */
export function toolLabelOf(key: string | undefined | null): string | null {
  if (!key) return null;
  return (TOOL_LABELS as Record<string, string>)[key] ?? LEGACY_TOOL_LABELS[key] ?? null;
}
