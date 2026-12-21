/**
 * AutoIncubationPanel - AI 全自动孵化（真自动）
 * 一次点击跑完：生成→质检→不合格自动重生成→自动写入各阶段。
 * 无手动继续/采纳；降级步明示原因；熔炼蓝图覆盖步标「熔炼蓝图」不重复生成。
 */
import React, { useState } from 'react';
import { Button, Tag, Alert, Spin, Tooltip, Modal, Input, message } from 'antd';
import {
  RobotOutlined, PlayCircleOutlined, PauseCircleOutlined,
  ReloadOutlined, CheckOutlined, LoadingOutlined, EditOutlined, WarningOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import {
  useAutoIncubation, AUTO_STEP_GROUPS, SHORT_AUTO_STEP_GROUPS, formatStageResult,
} from '@/hooks/useAutoIncubation';
import { adoptAiResult } from '@/utils/incubationAdopt';
import { stageLabel } from '@/constants/incubationStages';
import { useFusionStore } from '@/stores/useFusionStore';

interface Props {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

function stepLabel(stage: IncubationStageKey, isShort = false): string {
  if (stage === 'category') return '定位';
  if (stage === 'title') return isShort ? '标题' : '书名';
  if (stage === 'intro') return isShort ? '导语' : '简介';
  return stageLabel(stage);
}

export const AutoIncubationPanel: React.FC<Props> = ({ project, isDark, autoSave }) => {
  const isShort = project.blueprint?.story_length === 'short';
  const groups = isShort ? SHORT_AUTO_STEP_GROUPS : AUTO_STEP_GROUPS;
  const order = groups.flatMap((g) => g.stages);
  const { state, start, pause, resume, regenerate } = useAutoIncubation({ project, autoSave });
  const { status, currentIndex, results, stepInfo, error } = state;
  const running = status === 'running';
  const fusionBlueprint = useFusionStore((s) => s.blueprint);
  const [editingStage, setEditingStage] = useState<IncubationStageKey | null>(null);
  const [editDraft, setEditDraft] = useState('');

  const getText = (stage: IncubationStageKey): string => {
    const r = results[stage];
    if (r) return formatStageResult(stage, r);
    return String(project.ai_content?.[stage]?.accepted || project.ai_content?.[stage]?.generated || '').trim();
  };
  const degradedSteps = order.filter((st) => stepInfo[st]?.outcome === 'degraded');
  const doneCount = order.filter((st) => stepInfo[st] || getText(st)).length;

  const statusTag = status === 'done'
    ? (degradedSteps.length ? <Tag color="orange" style={{ margin: 0, fontSize: 11 }}>已跑完 · {degradedSteps.length} 步降级</Tag>
      : <Tag color="green" style={{ margin: 0, fontSize: 11 }}>已跑完并写入各阶段</Tag>)
    : status === 'running'
      ? <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>自动生成中 {doneCount}/{order.length}</Tag>
      : status === 'paused'
        ? <Tag color="orange" style={{ margin: 0, fontSize: 11 }}>已暂停（原因见下）</Tag>
        : <Tag style={{ margin: 0, fontSize: 11 }}>未开始</Tag>;

  return (
    <section
      style={{
        borderRadius: 12, border: '1px solid var(--ds-border)',
        background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-container)',
        padding: '14px 16px 16px',
      }}
      aria-label="AI 全自动孵化"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
        <RobotOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>AI 全自动孵化</span>
        {statusTag}
        {fusionBlueprint && (
          <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>熔炼蓝图已覆盖的步不重复生成</Tag>
        )}
        {running && <Spin size="small" />}
      </div>

      {/* 合并步骤组 */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
        {groups.map((g) => {
          const infos = g.stages.map((st) => stepInfo[st]);
          const isRunning = running && g.stages.includes(order[currentIndex]);
          const allDone = g.stages.every((st) => stepInfo[st] || getText(st));
          const hasDegraded = infos.some((i) => i?.outcome === 'degraded');
          const tip = g.stages.map((st) => {
            const i = stepInfo[st];
            if (!i) return `${stepLabel(st, isShort)}：未跑`;
            const base = i.outcome === 'fusion' ? '熔炼蓝图落盘'
              : i.outcome === 'skipped' ? '已有内容跳过'
              : i.outcome === 'degraded' ? `降级：${i.issues.join('；')}`
              : `质检通过${i.attempts > 1 ? `（第 ${i.attempts} 次）` : ''}`;
            return `${stepLabel(st, isShort)}：${base}`;
          }).join('\n');
          return (
            <Tooltip key={g.label} title={<span style={{ whiteSpace: 'pre-line' }}>{tip}</span>}>
              <div style={{
                display: 'flex', alignItems: 'center', gap: 4, padding: '3px 8px',
                borderRadius: 12, fontSize: 11.5,
                border: `1px solid ${isRunning ? 'var(--ds-primary)' : hasDegraded ? 'var(--ds-warning-border, #faad14)' : allDone ? 'var(--ds-success-border)' : 'var(--ds-border)'}`,
                background: isRunning ? 'var(--ds-primary-bg)' : allDone ? 'var(--ds-success-bg)' : 'transparent',
                color: isRunning ? 'var(--ds-primary)' : allDone ? 'var(--ds-success)' : 'var(--ds-text-secondary)',
              }}>
                {isRunning ? <LoadingOutlined /> : hasDegraded ? <WarningOutlined /> : allDone ? <CheckOutlined /> : null}
                {g.label}
              </div>
            </Tooltip>
          );
        })}
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        {status === 'idle' && (
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={start}>
            一键全自动孵化（生成→质检→自动写入）
          </Button>
        )}
        {status === 'done' && (
          <Button icon={<ReloadOutlined />} onClick={start}>全部重新生成</Button>
        )}
        {running && <Button icon={<PauseCircleOutlined />} onClick={pause}>暂停</Button>}
        {status === 'paused' && (
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={resume}>从这一步继续</Button>
        )}
        {error && <span style={{ fontSize: 12, color: 'var(--ds-error)' }}>{error}</span>}
      </div>

      {degradedSteps.length > 0 && (
        <Alert
          type="warning" showIcon style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5, marginBottom: 8 }}
          description={degradedSteps.map((st) =>
            `${stepLabel(st, isShort)}降级（重试 ${stepInfo[st]?.attempts} 次仍不合格，已写入）：${stepInfo[st]?.issues.join('；')}`,
          ).join('。')}
        />
      )}

      {/* 已写入步：查看/修改/单步重生成（无采纳按钮，结果已自动写入） */}
      {order.some((st) => getText(st)) && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
          {order.filter((st) => getText(st)).map((stage) => (
            <div key={stage} style={{
              display: 'flex', alignItems: 'center', gap: 6, padding: '5px 10px',
              borderRadius: 8, border: '1px solid var(--ds-border)',
              background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-layout)',
            }}>
              <Tooltip title={getText(stage).slice(0, 120)}>
                <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap' }}>
                  {stepLabel(stage, isShort)}
                  {stepInfo[stage]?.outcome === 'fusion' ? ' · 熔炼蓝图' : ''}
                  {stepInfo[stage]?.outcome === 'degraded' ? ' · 降级' : ''}
                </span>
              </Tooltip>
              <Button size="small" icon={<EditOutlined />} disabled={running} style={{ fontSize: 11 }}
                onClick={() => { setEditingStage(stage); setEditDraft(getText(stage)); }}>
                修改
              </Button>
              <Button size="small" icon={<ReloadOutlined />} disabled={running} style={{ fontSize: 11 }}
                onClick={() => regenerate(stage)}>
                重生成
              </Button>
            </div>
          ))}
        </div>
      )}

      <Alert
        type="info" showIcon
        description="点一次自动跑完：每步过合同质检，不合格自动重生成（最多 3 次），合格自动写入对应阶段；重试仍不合格会写入并标降级原因。熔炼蓝图已有的世界观/人设/大纲直接落盘，不重复生成。已有正式内容的步跳过不覆盖。"
        style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
      />

      <Modal
        title={editingStage ? `修改「${stepLabel(editingStage, isShort)}」` : '修改'}
        open={Boolean(editingStage)}
        onCancel={() => setEditingStage(null)}
        width={640}
        footer={[
          <Button key="cancel" onClick={() => setEditingStage(null)}>取消</Button>,
          <Button key="save" type="primary" onClick={() => {
            if (!editingStage) return;
            const r = results[editingStage];
            const { written } = adoptAiResult({
              project, stage: editingStage, content: editDraft,
              fields: r?.fields, source: 'adopt_ai', autoSave,
            });
            if (written.length) message.success(`已保存并写入「${stepLabel(editingStage, isShort)}」`);
            else message.warning('已保存草稿，未能解析出可写入字段');
            setEditingStage(null);
          }}>保存并写入该阶段</Button>,
        ]}
      >
        <Input.TextArea rows={12} value={editDraft} onChange={(e) => setEditDraft(e.target.value)} />
      </Modal>
    </section>
  );
};

export default AutoIncubationPanel;
