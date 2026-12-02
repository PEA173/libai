/**
 * IncubationCard - 作品孵化项目卡片（确认版基线 · 书架卡片实时同步）
 *
 * 展示：书名 / 类型（频道·分类）/ 状态徽章 / 当前阶段 / 创作来源 / 简介摘要 / 最后修改。
 * 孵化中心的任何修改（书名/状态/阶段/来源/简介）自动反映到卡片。
 * 状态点击行为：
 *   - not_started        → 从第一个孵化步骤开始
 *   - in_progress        → 恢复 current_step 最后有效编辑位置
 *   - completed_pending  → 打开完整孵化结果（可继续修改 → 创建正式作品）
 *   - completed_linked   → 直接进入正式创作页面
 * 卡片视觉与正式作品区分（左侧渐变辨识条 + 状态徽章），归档项目灰化不可点击。
 */
import React from 'react';
import { Card, Checkbox, Tooltip, Typography } from 'antd';
import { RocketOutlined, FolderViewOutlined, FileTextOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { CREATION_SOURCE_MAP } from '@/constants/creationSources';
import { INCUBATION_STAGE_MAP } from '@/constants/incubationStages';
import { channelName } from '@/constants/creationLexicon';
import ProjectStatusBadge from './ProjectStatusBadge';
import ProjectActionMenu from './ProjectActionMenu';
import { projectDisplayName } from './projectDelete';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

/** 当前阶段文案（孵化步骤驱动；方案三十六：进行中显示「当前：模块名」） */
export function currentStageText(project: IncubationProject): string {
  switch (project.status) {
    case 'not_started':
      return '尚未开始';
    case 'completed_pending':
      return '孵化已完成，待创建正式作品';
    case 'completed_linked':
      return '已关联正式作品';
    case 'in_progress':
    default: {
      if (project.current_step === 'workspace' || project.current_step === 'incubation_complete') {
        const meta = INCUBATION_STAGE_MAP[project.current_stage];
        return meta ? meta.label : '作品孵化中心';
      }
      if (project.current_step === 'source_processing') {
        return '创作来源处理';
      }
      if (project.source_selection_status === 'confirmed') {
        return '创作来源处理';
      }
      return '第一步 · 选择创作来源';
    }
  }
}

/** 类型摘要：「男频 · 都市脑洞」，未选择时返回空串 */
export function genreSummaryText(project: IncubationProject): string {
  const bp = project.blueprint;
  const parts = [channelName(bp.channel), bp.category].filter(Boolean);
  if (parts.length === 0 && bp.genre) return bp.genre;
  return parts.join(' · ');
}

/** 来源摘要：「我的灵感 + 扫榜分析」，未选择时返回空串 */
export function sourcesSummary(project: IncubationProject): string {
  if (!project.selected_sources.length) return '';
  return project.selected_sources
    .map((k) => CREATION_SOURCE_MAP[k]?.title || k)
    .join(' + ');
}

/** 相对时间：「今天 14:32」/「昨天 09:10」/「08-03 20:15」 */
export function formatRelativeTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const today = new Date();
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dayDiff = Math.round((startOfDay(today) - startOfDay(d)) / 86400000);
  if (dayDiff === 0) return `今天 ${hhmm}`;
  if (dayDiff === 1) return `昨天 ${hhmm}`;
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hhmm}`;
}

interface IncubationCardProps {
  project: IncubationProject;
  isDark: boolean;
  /** 主点击（状态导航由父级决定） */
  onOpen: (project: IncubationProject) => void;
  onOpenNovel: (project: IncubationProject) => void;
  onRename: (project: IncubationProject) => void;
  onDuplicate: (project: IncubationProject) => void;
  onToggleArchive: (project: IncubationProject) => void;
  onDelete: (project: IncubationProject) => void;
  /** 批量模式：显示选择框，点击卡片切换选中而非打开 */
  batchMode?: boolean;
  selected?: boolean;
  onToggleSelect?: (projectId: string) => void;
}

export const IncubationCard: React.FC<IncubationCardProps> = ({
  project,
  isDark,
  onOpen,
  onOpenNovel,
  onRename,
  onDuplicate,
  onToggleArchive,
  onDelete,
  batchMode,
  selected,
  onToggleSelect,
}) => {
  const archived = project.archived;
  const sources = sourcesSummary(project);
  const stage = currentStageText(project);
  const genre = genreSummaryText(project);
  // 卡片标题：书名优先（同步孵化中心修改），未取名时用项目名。
  // 口径抽进 projectDelete.ts 的 projectDisplayName 后这里只是引用——
  // 侧栏行、卡片、删除确认框必须显示同一个名字，否则"确认删的是哪一条"永远对不上。
  const title = projectDisplayName(project);
  const introExcerpt = project.blueprint.intro.trim();

  return (
    <Card
      size="small"
      onClick={(e) => {
        if (batchMode) {
          // 批量模式：点到按钮/输入框等交互元素时不切换选中
          const el = e.target as HTMLElement;
          if (el.closest('button, a, input')) return;
          onToggleSelect?.(project.project_id);
        } else if (!archived) {
          onOpen(project);
        }
      }}
      style={{
        borderRadius: 12,
        cursor: archived ? 'not-allowed' : 'pointer',
        opacity: archived ? 0.55 : 1,
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-card)',
        overflow: 'hidden',
        transition: 'all 0.24s cubic-bezier(0.22, 1, 0.36, 1)',
        ...(batchMode && selected
          ? { border: '1px solid var(--ds-accent)', boxShadow: '0 0 0 1px var(--ds-accent)' }
          : {}),
      }}
      styles={{
        body: { padding: '14px 16px' },
      }}
      onMouseEnter={(e) => {
        if (!archived) {
          e.currentTarget.style.transform = 'translateY(-3px)';
          e.currentTarget.style.boxShadow = 'var(--ds-shadow-card)';
        }
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.transform = 'translateY(0)';
        e.currentTarget.style.boxShadow = 'var(--ds-shadow-card)';
      }}
    >
      {/* 批量模式选择框 */}
      {batchMode && (
        <div
          style={{ position: 'absolute', top: 8, right: 8, zIndex: DS_Z.control }}
          onClick={(e) => {
            e.stopPropagation();
            onToggleSelect?.(project.project_id);
          }}
        >
          <Checkbox checked={!!selected} />
        </div>
      )}

      {/* 左侧渐变辨识条（与正式作品卡片区分） */}
      <div
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: 4,
          background:
            project.status === 'completed_linked'
              ? 'linear-gradient(180deg, var(--ds-success-bright), var(--ds-success-500))'
              : 'linear-gradient(180deg, var(--ds-accent), var(--ds-brand-600))',
        }}
      />

      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Tooltip title={title}>
              <Text strong style={{ fontSize: 15, color: 'var(--ds-text-primary)', maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {project.blueprint.title.trim() ? `《${title}》` : title}
              </Text>
            </Tooltip>
            <ProjectStatusBadge status={project.status} />
            {archived && (
              <Text style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                <FolderViewOutlined /> 已归档
              </Text>
            )}
          </div>

          {/* 类型行（频道 · 分类，随分类与标签面板实时同步） */}
          {genre && (
            <div style={{ marginTop: 5, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              {genre}
            </div>
          )}

          <div style={{ marginTop: 6, fontSize: 13, color: 'var(--ds-text-secondary)', display: 'flex', alignItems: 'center', gap: 6 }}>
            <RocketOutlined style={{ color: 'var(--ds-accent)', fontSize: 12 }} />
            <span>当前阶段：{stage}</span>
          </div>

          {/* 简介摘要（实时同步孵化中心简介） */}
          {introExcerpt && (
            <div
              style={{
                marginTop: 6,
                fontSize: 12,
                lineHeight: 1.6,
                color: 'var(--ds-text-tertiary)',
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }}
            >
              <FileTextOutlined style={{ marginRight: 4, fontSize: 11 }} />
              {introExcerpt.length > 80 ? `${introExcerpt.slice(0, 80)}…` : introExcerpt}
            </div>
          )}

          <div style={{ marginTop: 6, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
            来源：{sources || '尚未选择'} · 最后修改：{formatRelativeTime(project.updated_at)}
          </div>
        </div>

        <ProjectActionMenu
          project={project}
          isDark={isDark}
          onResume={() => onOpen(project)}
          onOpenNovel={() => onOpenNovel(project)}
          onViewMaterial={() => onOpen(project)}
          onRename={() => onRename(project)}
          onDuplicate={() => onDuplicate(project)}
          onToggleArchive={() => onToggleArchive(project)}
          onDelete={() => onDelete(project)}
        />
      </div>
    </Card>
  );
};

export default IncubationCard;