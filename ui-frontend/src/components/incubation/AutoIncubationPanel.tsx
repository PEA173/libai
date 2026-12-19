/**
 * AutoIncubationPanel - AI 全自动孵化启动台（Phase 1）
 *
 * 挂在「创作来源」阶段：一键跑完 分类与标签 → 书名与简介（书名→简介）→
 * 世界观 → 金手指 → 核心人设 → 主线大纲 的生成流水线。
 * - 每步结果写入 ai_content[stage].generated（AI 版本），不覆盖用户内容；
 * - 支持 暂停 / 继续 / 单步重新生成；失败步骤可单独重试；
 * - 「采纳」按钮把该步结果写入对应阶段内容（fields/蓝图），并记录 user_versions。
 */
import React, { useState } from 'react';
import { Button, Tag, Alert, Spin, Tooltip, Modal, Input, message } from 'antd';
import {
  RobotOutlined,
  PlayCircleOutlined,
  PauseCircleOutlined,
  ReloadOutlined,
  CheckOutlined,
  LoadingOutlined,
  EditOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { useAutoIncubation, AUTO_STEP_ORDER, SHORT_AUTO_STEP_ORDER, formatStageResult } from '@/hooks/useAutoIncubation';
import { adoptAiResult } from '@/utils/incubationAdopt';
import { stageLabel } from '@/constants/incubationStages';
import { useFusionStore } from '@/stores/useFusionStore';

interface AutoIncubationPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

/**
 * 步骤显示名：书名与简介是合并 UI 阶段（数据层分 title/intro 两个 key），
 * 不能直接读 INCUBATION_STAGE_MAP['intro']（不存在，会崩）；统一走 stageLabel 兜底，
 * 并给两步加子标签区分。
 */
function stepLabel(stage: IncubationStageKey, isShort = false): string {
  if (isShort) {
    if (stage === 'title') return '标题与导语 · 标题';
    if (stage === 'intro') return '标题与导语 · 开篇导语';
    if (stage === 'characters') return '核心人设与冲突';
    if (stage === 'outline') return '节拍与反转大纲';
  }
  if (stage === 'title') return '书名与简介 · 书名';
  if (stage === 'intro') return '书名与简介 · 简介';
  return stageLabel(stage);
}

export const AutoIncubationPanel: React.FC<AutoIncubationPanelProps> = ({ project, isDark, autoSave }) => {
  const isShort = project.blueprint?.story_length === 'short';
  const activeStepOrder = isShort ? SHORT_AUTO_STEP_ORDER : AUTO_STEP_ORDER;
  const { state, start, pause, resume, regenerate } = useAutoIncubation({ project, autoSave });
  const { status, currentIndex, results, error } = state;
  const running = status === 'running';
  const fusionSession = useFusionStore((s) => s.session);
  const fusionBlueprint = useFusionStore((s) => s.blueprint);
  const [editingStage, setEditingStage] = useState<IncubationStageKey | null>(null);
  const [editDraft, setEditDraft] = useState('');

  /** 获取某步的最新可采纳结果（优先本次会话内存结果，回退项目持久化的 AI 版本 / generated） */
  const getStepResult = (stage: IncubationStageKey) => {
    const r = results[stage];
    if (r) return r;
    const generated = project.ai_content?.[stage]?.generated;
    const versions = project.ai_versions?.[stage];
    const latestVer = Array.isArray(versions) && versions.length > 0 ? versions[versions.length - 1] : null;
    const text = (generated || latestVer?.content || '').trim();
    if (!text) return null;
    // 刷新后带回结构化字段，采纳才能真写进 fields（旧数据无字段时
    // adoptAiResult 从格式化文本解析，解析不出会明说未写入）
    return { stage, text, fields: project.ai_content?.[stage]?.generated_fields, degraded: false };
  };

  /** 某步是否已生成（hook 结果或项目 AI 版本历史） */
  const stepDone = (stage: IncubationStageKey): boolean =>
    Boolean(getStepResult(stage));
  const stepRunning = (i: number): boolean => running && currentIndex === i;

  /** 采纳某步结果 → 写入对应阶段（用户确认，AI 不覆盖用户内容） */
  const handleAdopt = (stage: IncubationStageKey) => {
    const r = getStepResult(stage);
    if (!r) return;
    const content = formatStageResult(stage, r);
    const { written } = adoptAiResult({ project, stage, content, fields: r.fields, source: 'adopt_ai', autoSave });
    if (written.length > 0) {
      message.success(`已采纳到「${stepLabel(stage, isShort)}」（写入 ${written.length} 个字段）`);
    } else {
      message.warning(`「${stepLabel(stage, isShort)}」未能解析出可写入字段，原文已留草稿，请到该阶段手动填写`);
    }
  };

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-container)',
        padding: '14px 16px 16px',
      }}
      aria-label="AI 全自动孵化"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
        <RobotOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
          AI 全自动孵化
        </span>
        <Tag
          color={status === 'done' ? 'green' : status === 'running' ? 'blue' : status === 'paused' ? 'orange' : 'default'}
          style={{ margin: 0, fontSize: 11 }}
        >
          {status === 'done' ? '已完成' : status === 'running' ? '生成中' : status === 'paused' ? '已暂停' : '未开始'}
        </Tag>
        {(fusionBlueprint || fusionSession) && (
          <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>
            已关联百书熔炉{fusionBlueprint ? '蓝图' : '原料'}
          </Tag>
        )}
        {running && <Spin size="small" />}
      </div>

      {/* 步骤进度条 */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {activeStepOrder.map((stage, i) => {
          const done = stepDone(stage);
          const isRunning = stepRunning(i);
          return (
            <Tooltip key={stage} title={stepLabel(stage, isShort)}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '3px 8px',
                  borderRadius: 12,
                  fontSize: 11.5,
                  border: `1px solid ${
                    isRunning
                      ? 'var(--ds-primary)'
                      : done
                        ? 'var(--ds-success-border)'
                        : 'var(--ds-border)'
                  }`,
                  background: isRunning
                    ? 'var(--ds-primary-bg)'
                    : done
                      ? 'var(--ds-success-bg)'
                      : 'transparent',
                  color: isRunning ? 'var(--ds-primary)' : done ? 'var(--ds-success)' : isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
                }}
              >
                {isRunning ? <LoadingOutlined /> : done ? <CheckOutlined /> : <span>{i + 1}</span>}
                {stepLabel(stage)}
              </div>
            </Tooltip>
          );
        })}
      </div>

      {/* 操作区 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        {status === 'idle' || status === 'done' ? (
          <Button
            type="primary"
            icon={<PlayCircleOutlined />}
            onClick={start}
          >
            {status === 'done' ? '全部已生成 · 重新开始' : '开始全自动孵化'}
          </Button>
        ) : running ? (
          <Button icon={<PauseCircleOutlined />} onClick={pause}>
            暂停
          </Button>
        ) : (
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={resume}>
            继续生成
          </Button>
        )}
        {activeStepOrder.some(stepDone) && !running && (
          <Button
            onClick={() => {
              let count = 0;
              const unwritten: string[] = [];
              for (const st of activeStepOrder) {
                const r = getStepResult(st);
                if (!r) continue;
                const content = formatStageResult(st, r);
                const { written } = adoptAiResult({ project, stage: st, content, fields: r.fields, source: 'adopt_ai', autoSave });
                if (written.length > 0) count += 1;
                else unwritten.push(stepLabel(st, isShort));
              }
              if (count > 0) message.success(`已将 ${count} 个阶段结果写入对应字段，可随时切到各阶段继续修改`);
              if (unwritten.length > 0) {
                message.warning(`${unwritten.join('、')} 未能解析出可写入字段，原文已留草稿，请到对应阶段手动填写`);
              }
            }}
          >
            一键全部采纳到各阶段
          </Button>
        )}
        {error && (
          <span style={{ fontSize: 12, color: 'var(--ds-error)' }}>{error}</span>
        )}
      </div>

      {/* 单步操作：查看/修改 / 采纳 / 重新生成 */}
      {activeStepOrder.some(stepDone) && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
          {activeStepOrder.filter(stepDone).map((stage) => {
            const r = getStepResult(stage);
            const preview = r ? formatStageResult(stage, r).slice(0, 60) : '';
            return (
              <div
                key={stage}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  padding: '5px 10px',
                  borderRadius: 8,
                  border: '1px solid var(--ds-border)',
                  background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-layout)',
                }}
              >
                <Tooltip title={preview || stepLabel(stage)}>
                  <span style={{ fontSize: 11.5, color: isDark ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)', whiteSpace: 'nowrap' }}>
                    {stepLabel(stage)}
                  </span>
                </Tooltip>
                {r && (
                  <>
                    <Button
                      size="small"
                      icon={<EditOutlined />}
                      disabled={running}
                      onClick={() => {
                        setEditingStage(stage);
                        setEditDraft(formatStageResult(stage, r));
                      }}
                      style={{ fontSize: 11 }}
                    >
                      修改
                    </Button>
                    <Button size="small" type="primary" ghost icon={<CheckOutlined />} disabled={running} onClick={() => handleAdopt(stage)} style={{ fontSize: 11 }}>
                      采纳
                    </Button>
                  </>
                )}
                <Button size="small" icon={<ReloadOutlined />} disabled={running} onClick={() => regenerate(stage)} style={{ fontSize: 11 }}>
                  重生成
                </Button>
              </div>
            );
          })}
        </div>
      )}

      <Alert
        type="info"
        showIcon
        description="全自动孵化会自动读取百书熔炉原料与蓝图。生成结果保存在「AI 版本」中，可点「修改」手动微调后再「采纳」写入各阶段，也可随时切到对应阶段继续编辑。"
        style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
      />

      <Modal
        title={editingStage ? `修改「${stepLabel(editingStage)}」生成内容` : '修改生成内容'}
        open={Boolean(editingStage)}
        onCancel={() => setEditingStage(null)}
        width={640}
        footer={[
          <Button key="cancel" onClick={() => setEditingStage(null)}>取消</Button>,
          <Button
            key="save"
            onClick={() => {
              if (!editingStage) return;
              autoSave.schedule({
                ai_content: {
                  ...project.ai_content,
                  [editingStage]: {
                    ...project.ai_content?.[editingStage],
                    generated: editDraft,
                  },
                },
              });
              message.success('已保存修改');
              setEditingStage(null);
            }}
          >
            仅保存修改
          </Button>,
          <Button
            key="adopt"
            type="primary"
            onClick={() => {
              if (!editingStage) return;
              const r = getStepResult(editingStage);
              autoSave.schedule({
                ai_content: {
                  ...project.ai_content,
                  [editingStage]: {
                    ...project.ai_content?.[editingStage],
                    generated: editDraft,
                  },
                },
              });
              const { written } = adoptAiResult({
                project,
                stage: editingStage,
                content: editDraft,
                fields: r?.fields,
                source: 'adopt_ai',
                autoSave,
              });
              if (written.length > 0) {
                message.success(`已保存修改并采纳到「${stepLabel(editingStage)}」`);
              } else {
                message.warning('已保存修改，但未能解析出可写入字段，原文已留草稿');
              }
              setEditingStage(null);
            }}
          >
            保存并采纳到该阶段
          </Button>,
        ]}
      >
        <Input.TextArea
          rows={12}
          value={editDraft}
          onChange={(e) => setEditDraft(e.target.value)}
          placeholder="在此手动修改 AI 生成的内容..."
        />
      </Modal>
    </section>
  );
};

export default AutoIncubationPanel;
