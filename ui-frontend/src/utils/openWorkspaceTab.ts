import type { NavigateFunction } from 'react-router-dom';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 以独立工作区标签页（Tab）形态打开指定路由并切换过去。
 * 用于承载重度多栏工作台（AI 解读 / 融合工作台 / 跨书 AI 检索 / 下载小说详情），
 * 避免超大抽屉遮挡主界面与顶部标题栏，并支持后台运行与多标签切换对照。
 */
export function openWorkspaceTab(
  navigate: NavigateFunction,
  path: string,
  title: string,
  customKey?: string,
): void {
  const basePath = path.split('?')[0] || path;
  const key = customKey || `page:${basePath}`;
  let returnTo: string | undefined;
  if (typeof window !== 'undefined') {
    const cur = `${window.location.pathname || ''}${window.location.search || ''}`;
    if (cur && cur.split('?')[0] !== basePath) {
      returnTo = cur;
    }
  }
  useEditorTabsStore.getState().openTab({
    key,
    kind: 'page',
    id: basePath,
    path,
    title,
    returnTo,
  });
  navigate(path);
}
