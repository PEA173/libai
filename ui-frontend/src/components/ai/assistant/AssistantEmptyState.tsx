import React from 'react';
import { getPageTitle } from '@/components/GlobalAIAssistant.types';
import ArisGuideCard from '@/views/settings/ArisGuideCard';

export interface AssistantEmptyStateProps {
  locationPathname: string;
  activeTabTitle?: string;
}

/**
 * 菜单合并：空态推荐卡下线，只留一句引导。
 * 续写走工具栏「AI续写」（门禁版）、改写走正文选区浮条、检查走审稿菜单，
 * 面板空态不再重复摆一套动作卡；其余需求直接自然语言说。
 */
export const AssistantEmptyState: React.FC<AssistantEmptyStateProps> = ({
  locationPathname,
  activeTabTitle,
}) => {
  const pageTitle = (activeTabTitle || '').trim() || getPageTitle(locationPathname);

  return (
    <div className="ai-panel-empty">
      <ArisGuideCard />
      <div className="ai-panel-empty-desc">
        {pageTitle && pageTitle !== '梨最好食'
          ? `我是 Aris，正在陪你看「${pageTitle}」。想做什么直接说就行——续写用工具栏「AI续写」，改写选中正文，检查走审稿菜单。`
          : '我是 Aris。想做什么直接说就行——续写用工具栏「AI续写」，改写选中正文，检查走审稿菜单。'}
      </div>
      <div className="ai-panel-empty-shortcuts">
        <span>快捷键：</span>
        <kbd>Ctrl</kbd>+<kbd>K</kbd>
        <span>打开/关闭</span>
        <span style={{ marginLeft: 8 }}>输入</span>
        <kbd>/</kbd>
        <span>查看命令</span>
        <span style={{ marginLeft: 8 }}>输入</span>
        <kbd>@</kbd>
        <span>添加标签页</span>
      </div>
    </div>
  );
};
