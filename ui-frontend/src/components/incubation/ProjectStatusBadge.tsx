/**
 * ProjectStatusBadge - 孵化项目状态胶囊（卡上唯一状态胶囊）
 *
 * 四态映射：
 *   not_started      未开始
 *   in_progress      进行中
 *   completed_pending 已完成·待创建
 *   completed_linked  已完成·已创建
 * archived 时单胶囊直接显示「已归档」，不再另挂归档文字。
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
  completed_pending: { color: 'warning', text: '孵化完成·待建作品', dot: 'var(--ds-warning-500)' },
  completed_linked: { color: 'success', text: '孵化完成·已建作品', dot: 'var(--ds-success-500)' },
};

interface ProjectStatusBadgeProps {
  status: IncubationStatus;
  size?: 'small' | 'default';
  archived?: boolean;
  /** 「孵化完成」阶段是否仍为已确认完成；改过内容后它会回退，徽章不得再报已完成 */
  completeStageDone?: boolean;
}

export const ProjectStatusBadge: React.FC<ProjectStatusBadgeProps> = ({ status, size = 'small', archived, completeStageDone }) => {
  const staleComplete =
    (status === 'completed_pending' || status === 'completed_linked') && completeStageDone === false;
  const cfg = archived
    ? { color: 'default', text: '已归档', dot: 'var(--ds-neutral-400)' }
    : staleComplete
      ? { color: 'warning', text: status === 'completed_linked' ? '改过·待重新确认（已关联作品）' : '改过·待重新确认', dot: 'var(--ds-warning-500)' }
      : STATUS_CONFIG[status] || STATUS_CONFIG.not_started;
  return (
    <Tag
      color={cfg.color}
      style={{
        margin: 0,
        fontSize: size === 'small' ? 11 : 12,
        lineHeight: '18px',
        padding: '0 8px',
        borderRadius: 999,
        flexShrink: 0,
      }}
    >
      <span style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: cfg.dot, marginRight: 5, verticalAlign: 'middle' }} />
      {cfg.text}
    </Tag>
  );
};

export default ProjectStatusBadge;
