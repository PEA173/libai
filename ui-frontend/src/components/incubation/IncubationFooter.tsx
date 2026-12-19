/**
 * IncubationStageActions - 孵化工作区的阶段操作组
 *
 * 渲染位置：壳编辑区第二行的**右侧工具槽**（<ToolbarActions> → .ds-toolbar-host），
 * 与左端的身份段（IncubationHeader：返回/书名/频道·分类/状态）分处两端。
 * 组内三簇：「← 上一步 | 下一步 →」│「保存 | 质量检查」│「最后保存：…」，
 * 尾部的 ⋮ 项目菜单由页面拼在同一工具槽里（工具槽自带 8px 间距）。
 * V26.8: 从底部操作栏重构而来。第一步（创作来源）无上一步，
 * 改为「返回选择创作来源页面」（用户要求）。
 */
import React, { useCallback } from 'react';
import { Button, Divider, Tag, Tooltip, Popover } from 'antd';
import { ArrowLeftOutlined, ArrowRightOutlined, SaveOutlined, CheckCircleFilled, SafetyCertificateOutlined } from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { nextStageKey, prevStageKey, stageState } from '@/constants/incubationStages';
import type { CompletenessIssue, IncubationCheckReport } from '@/utils/incubationCheck';
import AutoSaveIndicator from './AutoSaveIndicator';
import { QUALITY_CHECK, QUALITY_CHECK_HINT, QUALITY_CHECK_TITLE } from '@/design-system/copy/plainCopy';
import QualityCheckPanel from './QualityCheckPanel';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

export interface IncubationStageActionsProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  /** 切换阶段（页面负责保存 current_stage） */
  onNavigate: (stage: IncubationStageKey) => void;
  /** 标记孵化完成（仅「孵化完成」阶段显示） */
  onMarkComplete: () => void;
  /** 孵化检查是否通过（阻断时禁用「标记孵化完成」，完成判定规则 v1.0） */
  canComplete?: boolean;
  /** 机械质量报告 */
  report?: IncubationCheckReport | null;
  /** 取消孵化完成标记 */
  onCancelComplete?: () => void;
  /** 门禁阻断原因（逐项，禁用按钮时明示） */
  gateReasons?: CompletenessIssue[];
  /** 定位未齐：下一步锁定 */
  positioningLocked?: boolean;
  /** 第一步（创作来源）无上一步；来源增删在左侧来源面板直接操作 */
}

export const IncubationStageActions: React.FC<IncubationStageActionsProps> = ({
  project,
  isDark,
  autoSave,
  onNavigate,
  onMarkComplete,
  onCancelComplete,
  canComplete = true,
  report,
  gateReasons = [],
  positioningLocked = false,
}) => {
  const stage = project.current_stage;
  const prev = prevStageKey(stage, project);
  const next = nextStageKey(stage, project);
  const completeDone = stageState(project.stage_progress, 'complete') === 'completed';
  const blocking = report?.blocking ?? [];

  /**
   * T-221：补齐结果就地写回该阶段字段——面板点「让 AI 补齐这一阶段」时调用。
   * 走 autoSave.schedule(flush) 而不是自己 updateProject：保存状态灯、失败重试都还是同一条通道。
   */
  const fillStageFields = useCallback(
    (target: IncubationStageKey, fields: Record<string, string>) => {
      const stageContent = project.stage_contents[target] ?? {};
      autoSave.schedule(
        {
          stage_contents: {
            [target]: { ...stageContent, fields: { ...(stageContent.fields ?? {}), ...fields } },
          },
        },
        { flush: true }
      );
    },
    [autoSave, project]
  );

  return (
    // 三簇而不是五颗平铺按钮（用户 2026-10-01 要求规划分布）：
    //   推进（上一步/下一步）│ 落盘与质检（保存/质量报告）│ 状态（最后保存）
    // 簇内 4px、簇间 12px + 一条分隔线。原来整条 gap:6 一路排下来，
    // 语义边界（"我在推进阶段" vs "我在存盘"）在视觉上不存在。
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 12, flexShrink: 0 }}>
      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        {/* 第一步（创作来源）无上一步；来源增删直接在左侧来源面板操作（不再跳选择页） */}
        <Button
          type="text"
          size="small"
          icon={<ArrowLeftOutlined />}
          disabled={!prev}
          onClick={() => prev && onNavigate(prev)}
          style={{ borderRadius: 8, color: 'var(--ds-text-secondary)' }}
        >
          上一步
        </Button>
        {stage === 'complete' ? (
          <>
            {completeDone ? (
              <>
                <Tag color="green" icon={<CheckCircleFilled />} style={{ margin: 0, fontSize: 12, borderRadius: 8 }}>
                  孵化已完成
                </Tag>
                {onCancelComplete && (
                  <Button type="text" size="small" onClick={onCancelComplete} style={{ borderRadius: 8 }}>
                    取消完成
                  </Button>
                )}
              </>
            ) : (
              <Tooltip
                title={canComplete ? '' : `检查没过，不能标记完成：${gateReasons.map((r) => `${r.module}：${r.message}`).join('；')}`}
              >
                <span>
                  <Button
                    type="primary"
                    size="small"
                    disabled={!canComplete}
                    onClick={onMarkComplete}
                    style={{ borderRadius: 8, background: 'var(--ds-success)', borderColor: 'var(--ds-success)' }}
                  >
                    标记孵化完成{!canComplete && gateReasons.length ? `（${gateReasons.length} 项未过）` : ''}
                  </Button>
                </span>
              </Tooltip>
            )}
            {/* 「分支与定稿」按钮已移除（2026-09-30）：它跳 /incubate/:id/finalize，
                那页把 project_id 当 draft_id 传给 creation pipeline（production 库 30 张表全为 0 行、
                draft 与 project 无任何关联列），进去列表恒空、只会写孤儿行。
                请注意：**孵化 → 正式作品这条链路目前是断的**，需要一个真正产品化的
                「落定稿成书」入口来补，不能靠那个调试控制台。 */}
          </>
        ) : (
          <Button type="primary" size="small" icon={<ArrowRightOutlined />} disabled={!next || positioningLocked} title={positioningLocked ? '先补全定位再进入下一步' : undefined} onClick={() => next && onNavigate(next)} style={{ borderRadius: 8, background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}>
            {next === 'complete' ? (project.blueprint?.story_length === 'short' ? '下一步 · 完整短篇成稿' : '下一步 · 孵化完成') : '下一步'}
          </Button>
        )}
      </div>

      <Divider type="vertical" style={{ height: 18, margin: 0 }} />

      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        {(autoSave.status === 'saving' || autoSave.status === 'error') && (
          <Button
            type="text"
            size="small"
            icon={<SaveOutlined />}
            onClick={autoSave.flushNow}
            title="有未保存的改动，点这里立即保存"
            style={{ borderRadius: 8, color: 'var(--ds-text-secondary)' }}
          >
            立即保存
          </Button>
        )}
        <Popover
          content={
            <QualityCheckPanel
              project={project}
              isDark={isDark}
              onNavigate={onNavigate}
              onFieldsFilled={fillStageFields}
            />
          }
          title={QUALITY_CHECK_TITLE}
          trigger="click"
          placement="bottomRight"
        >
          <Button
            type="text"
            size="small"
            icon={<SafetyCertificateOutlined />}
            title={QUALITY_CHECK_HINT}
            style={{
              borderRadius: 8,
              color: 'var(--ds-text-secondary)',
            }}
          >
            {QUALITY_CHECK}{report && !report.passed ? `（${blocking.length} 项）` : ''}
          </Button>
        </Popover>
      </div>

      {/* 第三簇「保存状态」在窄于此行的宽度时整簇让位（含它前面那条分隔线）：
          它说的「有没有未保存改动」，保存按钮本身就在说——按钮可点=有改动、置灰=已存。
          但只在 idle / saved 这两种「无事发生」的状态下让位：
          保存中与保存失败是无价反馈（项目规则：保存失败不得静默丢失，必须给重试入口），
          绝不能在窄窗里被容器查询吃掉。 */}
      <span className={autoSave.status === 'idle' || autoSave.status === 'saved' ? 'ds-crumb-optional' : undefined}>
        <Divider type="vertical" style={{ height: 18, margin: 0 }} />

        <AutoSaveIndicator status={autoSave.status} isDark={isDark} lastSavedAt={project.last_saved_at} onRetry={autoSave.retry} />
      </span>
    </div>
  );
};

export default IncubationStageActions;
