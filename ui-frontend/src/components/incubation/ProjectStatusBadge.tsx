/**
 * ProjectStatusBadge - 孵化项目状态徽章
 *
 * 四态映射：
 *   not_started      未开始
 *   in_progress      进行中
 *   completed_pending 已完成·待创建作品
 *   completed_linked  已完成·已创建作品
 */
import React from 'react';
import { Tag } from 'antd';
import type { IncubationStatus } from '@/types/incubation';

const STATUS_CONFIG: Record<
  IncubationStatus,
  { color: string; text: string; dot: string }
> = {
  not_started: { color: 'default', text: '未开始', dot: 'var(--ds-neutral-400)' },
  in_progress: { color: 'processing', text: '进行中', dot: 'var(--ds-brand-500)' },
  completed_pending: { color: 'warning', text: '已完成·待创建', dot: 'var(--ds-warning-500)' },
  completed_linked: { color: 'success', text: '已完成·已创建', dot: 'var(--ds-success-500)' },
};

interface ProjectStatusBadgeProps {
  status: IncubationStatus;
  size?: 'small' | 'default';
}

export const ProjectStatusBadge: React.FC<ProjectStatusBadgeProps> = ({ status, size = 'small' }) => {
  const cfg = STATUS_CONFIG[status] || STATUS_CONFIG.not_started;
  return (
    <Tag
      color={cfg.color}
      style={{ margin: 0, fontSize: size === 'small' ? 11 : 12, lineHeight: '18px', padding: '0 8px' }}
    >
      <span style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: cfg.dot, marginRight: 5, verticalAlign: 'middle' }} />
      {cfg.text}
    </Tag>
  );
};

export default ProjectStatusBadge;