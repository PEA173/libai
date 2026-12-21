/**
 * EmptyIncubationState - 孵化区空态
 *
 * spec 八：不能留空白。展示「从一个想法开始你的作品」+ 新建作品入口。
 * 走共享 EmptyState 一行式（图标+一句话+一个主按钮）；流程只用一句话说明，
 * 不再摆不可点的 01/02/03 流程卡，创建入口全站只此一处（+有项目时列表头）。
 */
import React from 'react';
import CreateProjectButton from './CreateProjectButton';
import { EmptyState } from '../../design-system/feedback';
import type { IncubationProject } from '@/types/incubation';

interface EmptyIncubationStateProps {
  isDark: boolean;
  /** 过滤后无项目（区别于从未创建过项目） */
  filtered: boolean;
  onCreate: (project: IncubationProject) => void;
}

export const EmptyIncubationState: React.FC<EmptyIncubationStateProps> = ({ isDark, filtered, onCreate }) =>
  filtered ? (
    <EmptyState className="ds-empty-state-fill" icon="lightbulb" title="当前筛选下没有孵化项目" size="compact" />
  ) : (
    <EmptyState
      className="ds-empty-state-fill"
      size="compact"
      icon="lightbulb"
      title="从一个想法开始你的作品"
      description="长篇：选参考书定方向，打磨世界观、人设与大纲，定稿后立项开写。短篇：定标题导语后直接生成完整成稿。"
      action={<CreateProjectButton isDark={isDark} onCreated={onCreate} />}
    />
  );

export default EmptyIncubationState;
