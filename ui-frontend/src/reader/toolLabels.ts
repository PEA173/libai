/**
 * 创作工具子页的中文名（唯一来源）
 *
 * 融合精简：按用户需求将多套孤立面板统合为「阅读分析」与「大纲设定总览」两大核心视界，
 * 六大维度（大纲、世界观百科、人物关系、地理空间、史诗时间线、势力冲突）全面合流沉淀至大纲设定总览。
 */
export const TOOL_LABELS = {
  analysis: '阅读分析',
  outline: '大纲设定总览',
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
