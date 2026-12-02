/**
 * scroll.ts — 全局页面级滚动容器工具
 *
 * MainLayout 中 <Content> 是唯一页面级滚动容器（overflow:auto），
 * 排行榜顶部吸顶、浏览位置记忆、扫榜回顶均基于它。
 * 仅在「梨最好食」主布局下列表类页面使用（编辑器 /chapters 走独立布局）。
 */

export function getScrollContainer(): HTMLElement | null {
  return document.querySelector('.ant-layout-content') as HTMLElement | null;
}

export function scrollPageTo(top: number): void {
  const sc = getScrollContainer();
  if (sc) sc.scrollTop = top;
}

export function scrollPageToTop(): void {
  scrollPageTo(0);
}