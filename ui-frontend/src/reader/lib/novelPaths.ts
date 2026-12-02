/**
 * 生成创作软件内的小说子页面路径（全屏工作台融合模式）
 *
 * - 阅读页:   /chapters/{novelId}/tools/read
 * - 分析工具页: /chapters/{novelId}/tools/{tab}
 * - encyclopedia 与 bible 同义（小说百科）
 *
 * 路由参数 novelId 即 reader 库小说 id（创作桥接 为 bridge-{creativeId}）。
 */
export const TAB_ALIASES: Record<string, string> = {
  encyclopedia: "bible",
}

export function novelPath(novelId: string, tab: string, query?: string): string {
  const t = TAB_ALIASES[tab] ?? tab
  const base = `/chapters/${novelId}/tools/${t}`
  return query ? `${base}?${query}` : base
}