/**
 * IncubationCard - 作品孵化项目卡片
 *
 * 展示：阶段进度轨（与工作区同口径：长篇 6 步 / 短篇 4 步，读 projectStageFlow
 * 唯一真源，不再自维护熔炼五节点）/ 书名 / 状态单胶囊 /
 * 第二行「频道 · 分类 · 来源」/ 简介两行省略 / 相对时间 + 下一步主按钮。
 * 阶段轨按 current_stage 映射（阶段注册表 INCUBATION_STAGE_MAP，
 * constants/incubationStages.tsx：source/world/gold_finger/characters/outline/complete，
 * 旧 key category/title/intro 已合并进 source）。
 * 下一步按钮文案随状态变，去向与现有状态点击导航一致（父级 onOpen/onOpenNovel）：
 *   completed_linked → 查看作品（正式创作页）；其余 → 孵化工作区。
 * 归档项目灰化不可点击。无左侧渐变条，靠进度轨+状态胶囊与作品卡区分。
 */
import React from 'react';
import { Card, Checkbox, Tooltip, Typography } from 'antd';
import type { IncubationProject } from '@/types/incubation';
import { CREATION_SOURCE_MAP } from '@/constants/creationSources';
import { stageLabel } from '@/constants/incubationStages';
import { projectStageFlow } from '@/utils/stageFlow';
import { channelName } from '@/constants/creationLexicon';
import ProjectStatusBadge from './ProjectStatusBadge';
import ProjectActionMenu from './ProjectActionMenu';
import { projectDisplayName } from './projectDelete';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

/** 当前阶段文案（孵化步骤驱动） */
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
        return stageLabel(project.current_stage) || '作品孵化中心';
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
    // inspiration_ideation 是两条路径共用的工作台容器（①自由发散 ②百书熔炼），
    // 建项目时默认就带它；卡片直接写「百书熔炉」会把没选熔炼的项目也说成熔炼。
    .map((k) => (k === 'inspiration_ideation' ? '自由发散 / 百书熔炼' : CREATION_SOURCE_MAP[k]?.title || k))
    .join(' + ');
}

/** 相对时间：「刚刚」/「3 小时前」/「昨天 09:10」/「3 天前」/「08-03 20:15」 */
export function formatRelativeTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const diff = Date.now() - d.getTime();
  const minute = 60_000;
  const hour = 60 * minute;
  if (diff >= 0 && diff < minute) return '刚刚';
  if (diff >= 0 && diff < hour) return `${Math.floor(diff / minute)} 分钟前`;
  if (diff >= 0 && diff < 24 * hour) return `${Math.floor(diff / hour)} 小时前`;
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const dayDiff = Math.round((startOfDay(new Date()) - startOfDay(d)) / 86400000);
  if (dayDiff === 1) return `昨天 ${hhmm}`;
  if (dayDiff > 1 && dayDiff < 30) return `${dayDiff} 天前`;
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hhmm}`;
}

/** 身份行：长篇/短篇 · 第几步阶段 · 建于时间——同名「新建孵化项目」靠这行分清 */
export function identityLineText(project: IncubationProject): string {
  const kind = project.blueprint?.story_length === 'short' ? '短篇' : '长篇';
  const items = railItemsForProject(project);
  const idx = railIndexForProject(project);
  const stage = items[idx]?.label || currentStageText(project);
  const created = formatRelativeTime(project.created_at);
  const parts = [kind, `${idx + 1}/${items.length} ${stage}`];
  if (created) {
    // 同小时建的同名卡相对时间一模一样，补时刻才分得清（复测D）
    const d = new Date(project.created_at);
    const clock = Number.isNaN(d.getTime()) ? '' : ` ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    parts.push(`建于${created}${/分钟前|小时前|刚刚/.test(created) ? clock : ''}`);
  }
  return parts.join(' · ');
}

/**
 * 进度轨节点 = 工作区实际步骤（projectStageFlow 唯一真源）：
 * 长篇 来源与书名→世界观→金手指→核心人设→主线大纲→孵化完成；短篇 4 步。
 * 卡上看到的阶段与进工作区看到的步骤逐字一致，不再有第二套词。
 */
export function railItemsForProject(project: IncubationProject) {
  return projectStageFlow(project);
}

/** 当前步下标：以 current_stage 为准；旧 key（category/title/intro）归第 1 步 */
export function railIndexForProject(project: IncubationProject): number {
  const items = railItemsForProject(project);
  if (project.status === 'completed_pending' || project.status === 'completed_linked') {
    return items.length - 1;
  }
  const idx = items.findIndex((i) => i.isCurrent);
  return idx >= 0 ? idx : 0;
}

/** 下一步主按钮文案（随状态/阶段变，去向与现有状态导航一致） */
export function nextActionText(project: IncubationProject): string {
  if (project.archived) return '已归档';
  if (project.blueprint?.story_length === 'short') {
    if (project.status === 'not_started') return '开始孵化';
    if (project.current_stage === 'complete' || project.status === 'completed_pending') return '写完整短篇';
    return '继续孵化';
  }
  switch (project.status) {
    case 'not_started':
      return '开始孵化';
    case 'completed_pending':
      return '立项开写';
    case 'completed_linked':
      return '查看作品';
    case 'in_progress':
    default:
      if (project.current_stage === 'complete') return '立项开写';
      if (project.current_stage === 'outline') return '看大纲';
      return '继续孵化';
  }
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
  const genre = genreSummaryText(project);
  // 卡片标题口径与侧栏行、删除确认框共用 projectDisplayName，保证同一个名字。
  const title = projectDisplayName(project);
  const introExcerpt = project.blueprint.intro.trim();
  const railItems = railItemsForProject(project);
  const railIndex = railIndexForProject(project);
  const railDone = project.status === 'completed_linked';
  // 部分未选也明说：只选了来源时不能只剩「百书熔炉」让人猜频道（复测D）
  const secondLine = [genre || '未选频道分类', sources || '未选创作来源'].join(' · ');
  const nextText = nextActionText(project);

  const handleNext = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (archived) return;
    if (batchMode) {
      onToggleSelect?.(project.project_id);
    } else if (project.status === 'completed_linked' && project.linked_novel_id) {
      onOpenNovel(project);
    } else {
      onOpen(project);
    }
  };

  return (
    <Card
      size="small"
      onClick={(e) => {
        if (batchMode) {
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
        background: batchMode && selected ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
        border: batchMode && selected
          ? '1px solid var(--ds-accent)'
          : '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-card)',
        overflow: 'hidden',
        height: '100%',
        transition: 'all 0.24s cubic-bezier(0.22, 1, 0.36, 1)',
      }}
      styles={{
        body: {
          padding: '14px 16px',
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          boxSizing: 'border-box',
        },
      }}
      onMouseEnter={(e) => {
        if (!archived) e.currentTarget.style.transform = 'translateY(-3px)';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.transform = 'translateY(0)';
      }}
    >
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

      {/* 卡顶阶段进度轨：与工作区步骤逐字一致 */}
      <div
        role="img"
        aria-label={`孵化进度：第 ${railIndex + 1} / ${railItems.length} 步 ${railItems[railIndex]?.label ?? ''}（${currentStageText(project)}）`}
        style={{ marginBottom: 12 }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          {railItems.map((item, i) => {
            const filled = railDone || item.hasContent;
            const current = !railDone && i === railIndex;
            return (
              <React.Fragment key={item.key}>
                {i > 0 && (
                  <span
                    style={{
                      flex: 1, height: 3, borderRadius: 2,
                      background: filled || current ? 'var(--ds-accent)' : 'var(--ds-border)',
                      opacity: current ? 0.45 : 1,
                    }}
                  />
                )}
                <span
                  style={{
                    width: current ? 11 : 8, height: current ? 11 : 8,
                    borderRadius: '50%', flexShrink: 0,
                    background: filled || current ? 'var(--ds-accent)' : 'var(--ds-surface)',
                    border: filled || current
                      ? '2px solid var(--ds-accent)'
                      : '2px solid var(--ds-border-hover)',
                    boxShadow: current ? '0 0 0 3px var(--ds-accent-soft)' : 'none',
                    boxSizing: 'border-box',
                  }}
                />
              </React.Fragment>
            );
          })}
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: `repeat(${railItems.length}, minmax(0, 1fr))`, marginTop: 5 }}>
          {railItems.map((item, i) => (
            <span
              key={item.key}
              style={{
                textAlign: i === 0 ? 'left' : i === railItems.length - 1 ? 'right' : 'center',
                fontSize: 10,
                fontWeight: i === railIndex ? 600 : 400,
                color: i === railIndex
                  ? 'var(--ds-accent)'
                  : item.hasContent || railDone
                    ? 'var(--ds-text-secondary)'
                    : 'var(--ds-text-tertiary)',
                lineHeight: 1.25,
                minWidth: 0,
                padding: '0 1px',
                // 标签整词不拆，避免「核心人设与/冲突」孤字换行（复测D）
                wordBreak: 'keep-all',
                overflowWrap: 'normal',
              }}
              title={item.label}
            >
              {item.label}
            </span>
          ))}
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <Tooltip title={title}>
              <Text
                strong
                style={{
                  fontSize: 15, color: 'var(--ds-text-primary)',
                  overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                }}
              >
                {project.blueprint.title.trim() ? `《${title}》` : title}
              </Text>
            </Tooltip>
            <ProjectStatusBadge status={project.status} archived={archived} completeStageDone={project.stage_progress?.complete === 'completed'} />
          </div>

          {/* 身份行常驻：类型 · 阶段 · 建于（同名卡靠它区分） */}
          <div
            data-testid="incubation-card-identity"
            style={{
              marginTop: 5, fontSize: 12, color: 'var(--ds-text-secondary)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}
          >
            {identityLineText(project)}
          </div>
          {/* 第二行：频道 · 分类 · 来源；都没选时明说未选，不留空白让人猜 */}
          <div
            style={{
              marginTop: 2, fontSize: 12, color: 'var(--ds-text-tertiary)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}
          >
            {secondLine}
          </div>

          {/* 简介两行省略 */}
          {introExcerpt && (
            <div
              style={{
                marginTop: 6, fontSize: 12, lineHeight: 1.6,
                color: 'var(--ds-text-tertiary)',
                display: '-webkit-box', WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical', overflow: 'hidden',
              }}
            >
              {introExcerpt}
            </div>
          )}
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

      {/* 底部：相对时间 + 下一步主按钮（卡高统一，按钮吸底对齐） */}
      <div
        style={{
          marginTop: 'auto', paddingTop: 12,
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10,
        }}
      >
        <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap' }}>
          {formatRelativeTime(project.updated_at) ? `更新 ${formatRelativeTime(project.updated_at)}` : ''}
        </span>
        <button
          type="button"
          disabled={archived}
          onClick={handleNext}
          style={{
            height: 32, padding: '0 16px', borderRadius: 8, border: 'none',
            background: archived ? 'var(--ds-surface-secondary)' : 'var(--ds-accent)',
            color: archived ? 'var(--ds-text-tertiary)' : 'var(--ds-text-on-accent)',
            fontSize: 13, fontWeight: 600,
            cursor: archived ? 'not-allowed' : 'pointer',
            flexShrink: 0,
          }}
        >
          {nextText}
        </button>
      </div>
    </Card>
  );
};

export default IncubationCard;
