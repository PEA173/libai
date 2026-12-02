/**
 * 梗库 V3 的一级区域表（唯一来源）
 *
 * MemeAppShell 用它渲染区域切换器，壳的面包屑/命令中心用 memeZoneTitle() 显示页面名。
 * 两处各抄一份就会漂移——同一个页面上面写着「梗分析台」下面写着别的名字。
 * 单独成叶模块（而不是从 MemeAppShell 导出）是为了不把整个组件拉进主包。
 */
export const ZONES = [
  { key: 'radar', label: '梗雷达', path: '/meme3' },
  { key: 'workshop', label: '梗分析台', path: '/meme3/workshop' },
  { key: 'space', label: '梗空间', path: '/meme3/space' },
  { key: 'apply', label: '作品应用', path: '/meme3/apply' },
  { key: 'incubation', label: '孵化记录', path: '/meme3/incubation' },
] as const;

/** 区域名；非梗库地址返回 null */
export function memeZoneTitle(pathname: string): string | null {
  const hit = ZONES.find((z) => z.path === pathname);
  if (hit) return hit.label;
  // /meme3/meme/:id 是详情层，不属于五个一级区域
  return /^\/meme3\/meme\/[^/]+$/.test(pathname) ? '梗详情' : null;
}
