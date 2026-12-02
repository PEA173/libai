import React, { useState, useEffect } from 'react';
import { Button, Tag, Progress, Space, Tooltip, Input, Spin, message as antdMessage } from 'antd';
import {
  PlayCircleOutlined,
  CheckCircleFilled,
  SyncOutlined,
  ClockCircleOutlined,
  CloseCircleFilled,
  ThunderboltFilled,
  RedoOutlined,
  CommentOutlined,
  UnorderedListOutlined,
  FileTextOutlined,
  EditOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';

export interface PlanStepItem {
  id: string;
  stepNumber: number;
  title: string;
  description: string;
  targetDomain: 'novel' | 'chapter' | 'character' | 'world' | 'guard' | 'causality' | 'generic';
  status: 'pending' | 'running' | 'completed' | 'failed' | 'pending_approval';
  resultSummary?: string;
  toolCallName?: string;
  task_id?: string;
  plan_id?: string;
  plan_version?: string;
  snapshot_hash?: string;
  approvalTicket?: {
    ticket_id: string;
    step_id: string;
    tool_name: string;
    arguments: Record<string, any>;
    arguments_hash: string;
    task_id?: string;
    plan_version?: string;
  };
}

export interface AgentPlanModePanelProps {
  goal: string;
  steps: PlanStepItem[];
  taskId?: string;
  isDark?: boolean;
  isExecuting?: boolean;
  isGenerating?: boolean;
  onExecuteStep: (stepId: string, approvalTicketId?: string) => Promise<void>;
  onApproveStep?: (stepId: string, approvalTicketId?: string) => Promise<void>;
  onRejectStep?: (stepId: string, approvalTicketId?: string) => Promise<void>;
  onExecuteAll: () => Promise<void>;
  onRegeneratePlan: (newGoal?: string) => void;
  onRefreshStatus?: () => Promise<void>;
  onExitPlanMode?: () => void;
  onClose?: () => void;
  onOpenArtifact?: (title: string, content: string) => void;
}

const DOMAIN_TAGS: Record<string, { label: string; color: string }> = {
  novel: { label: '作品库', color: 'blue' },
  chapter: { label: '正文章节', color: 'green' },
  character: { label: '角色人设', color: 'orange' },
  world: { label: '世界观', color: 'purple' },
  guard: { label: '质量质检', color: 'magenta' },
  causality: { label: '伏笔因果', color: 'cyan' },
  generic: { label: '系统规划', color: 'default' },
};

/**
 * 现代 Agent 任务规划与拆解执行面板 (Plan / Spec Mode)
 * 对标 Trae Solo Plan Mode / ZCode Coding Plan / Antigravity 规划流：
 * 结构化里程碑、可单步/自动连续执行、步骤状态流转与成果物关联。
 */
export const AgentPlanModePanel: React.FC<AgentPlanModePanelProps> = ({
  goal,
  steps,
  taskId,
  isDark: _isDark = false,
  isExecuting = false,
  isGenerating = false,
  onExecuteStep,
  onApproveStep,
  onRejectStep,
  onExecuteAll,
  onRegeneratePlan,
  onRefreshStatus,
  onExitPlanMode,
  onClose,
  onOpenArtifact,
}) => {
  const handleExit = onClose || onExitPlanMode || (() => {});
  const [runningStepId, setRunningStepId] = useState<string | null>(null);
  const [isEditingGoal, setIsEditingGoal] = useState(false);
  const [customGoal, setCustomGoal] = useState(goal);

  useEffect(() => {
    setCustomGoal(goal);
  }, [goal]);

  const completedCount = steps.filter((s) => s.status === 'completed').length;
  const progressPercent = steps.length > 0 ? Math.round((completedCount / steps.length) * 100) : 0;

  const handleStepClick = async (step: PlanStepItem) => {
    if (isExecuting || runningStepId || step.status === 'completed') return;
    setRunningStepId(step.id);
    try {
      await onExecuteStep(step.id);
    } catch (err: any) {
      antdMessage.error(`步骤 ${step.stepNumber} 执行失败: ${err?.message || '未知错误'}`);
    } finally {
      setRunningStepId(null);
    }
  };

  const handleApproveClick = async (step: PlanStepItem) => {
    if (isExecuting || runningStepId || step.status === 'completed') return;
    setRunningStepId(step.id);
    try {
      if (onApproveStep) {
        await onApproveStep(step.id, step.approvalTicket?.ticket_id);
      } else {
        await onExecuteStep(step.id, step.approvalTicket?.ticket_id);
      }
      antdMessage.success(`步骤 ${step.stepNumber}：已获得批准并成功写入系统持久层！`);
    } catch (err: any) {
      antdMessage.error(`审批写入失败: ${err?.message || '未知错误'}`);
    } finally {
      setRunningStepId(null);
    }
  };

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        background: 'var(--ds-bg-canvas)',
        color: 'var(--ds-text-primary)',
        borderRadius: 8,
        overflow: 'hidden',
      }}
    >
      {/* 顶部目标与控制栏 */}
      <div
        style={{
          padding: '12px 16px',
          background: 'var(--ds-bg-surface)',
          borderBottom: '1px solid var(--ds-border-default)',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 24,
                height: 24,
                borderRadius: 6,
                background: 'var(--ds-interactive-bg-soft)',
                color: 'var(--ds-interactive-text)',
                fontSize: 13,
              }}
            >
              <UnorderedListOutlined />
            </span>
            <span style={{ fontWeight: 600, fontSize: 13, letterSpacing: '0.2px' }}>
              Agent 任务规划模式 (Plan Mode)
            </span>
            <Tag color="purple" style={{ fontSize: 10, padding: '0 6px', borderRadius: 4, margin: 0 }}>
              对标 Trae / Antigravity 规划流
            </Tag>
            {taskId && (
              <Tag color="blue" style={{ fontSize: 10, padding: '0 6px', borderRadius: 4, margin: 0 }}>
                {taskId.length > 14 ? taskId.slice(0, 14) + '...' : taskId}
              </Tag>
            )}
          </div>
          <Button
            size="small"
            type="text"
            icon={<CommentOutlined />}
            onClick={handleExit}
            style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}
          >
            切回对话
          </Button>
        </div>

        {/* 目标概述与自由编辑栏 */}
        {isEditingGoal ? (
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <Input
              size="small"
              value={customGoal}
              onChange={(e) => setCustomGoal(e.target.value)}
              placeholder="输入任务目标，如：编写微信群聊记录MCP / 重构第一卷大纲 / 角色人设档案构建"
              onPressEnter={() => {
                setIsEditingGoal(false);
                onRegeneratePlan(customGoal);
              }}
              style={{ fontSize: 12, borderRadius: 6 }}
              autoFocus
            />
            <Button
              size="small"
              type="primary"
              data-testid="plan-submit-goal-btn"
              onClick={() => {
                setIsEditingGoal(false);
                onRegeneratePlan(customGoal);
              }}
              style={{ background: 'var(--ds-interactive-bg)', fontSize: 12, borderRadius: 6 }}
            >
              规划
            </Button>
            <Button
              size="small"
              onClick={() => {
                setCustomGoal(goal);
                setIsEditingGoal(false);
              }}
              style={{ fontSize: 12, borderRadius: 6 }}
            >
              取消
            </Button>
          </div>
        ) : (
          <div
            onClick={() => setIsEditingGoal(true)}
            style={{
              fontSize: 12,
              lineHeight: 1.5,
              color: 'var(--ds-text-primary)',
              background: 'var(--ds-bg-canvas-secondary)',
              padding: '8px 10px',
              borderRadius: 6,
              borderLeft: '3px solid var(--ds-interactive-bg)',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
            title="点击修改目标并重新拆解规划"
          >
            <div>
              <strong style={{ color: 'var(--ds-interactive-text)' }}>目标：</strong> {goal || '制定小说全流程创作与重构行动方案'}
            </div>
            <span style={{ fontSize: 11, color: 'var(--ds-interactive-text)', marginLeft: 8, flexShrink: 0 }}>
              <EditOutlined style={{ marginRight: 2 }} /> 修改目标
            </span>
          </div>
        )}

        {/* 进度条与统计 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <div style={{ flex: 1 }}>
            <Progress
              percent={progressPercent}
              size="small"
              strokeColor={{ '0%': 'var(--ds-interactive-bg)', '100%': 'var(--ds-status-success-fg)' }}
              showInfo={false}
            />
          </div>
          <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap' }}>
            已完成 <strong>{completedCount}</strong> / {steps.length} 步 ({progressPercent}%)
          </span>
        </div>
      </div>

      {/* 步骤列表 */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '12px 16px',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        {isGenerating ? (
          <div style={{ padding: '36px 0', textAlign: 'center', color: 'var(--ds-interactive-text)' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, fontSize: 13, color: 'var(--ds-text-secondary)' }}>
              Agent 规划架构师正在深度拆解执行里程碑与依赖拓扑…
            </div>
          </div>
        ) : steps.length === 0 ? (
          <div style={{ padding: '36px 0', textAlign: 'center', color: 'var(--ds-text-secondary)' }}>
            <div style={{ fontSize: 13, marginBottom: 8 }}>暂无执行计划</div>
            <Button size="small" type="primary" onClick={() => onRegeneratePlan(goal)} style={{ background: 'var(--ds-interactive-bg)' }}>
              点击生成规划蓝图
            </Button>
          </div>
        ) : (
          steps.map((step) => {
            const isStepRunning = runningStepId === step.id || (isExecuting && step.status === 'running');
            const isCompleted = step.status === 'completed';
          const isFailed = step.status === 'failed';
          const domainInfo = DOMAIN_TAGS[step.targetDomain] || DOMAIN_TAGS.generic;

          return (
            <div
              key={step.id}
              className="plan-step-card"
              data-testid={`plan-step-card-${step.id}`}
              style={{
                borderRadius: 8,
                border: `1px solid ${
                  isStepRunning
                    ? 'var(--ds-interactive-bg)'
                    : isCompleted
                    ? 'var(--ds-status-success-border)'
                    : 'var(--ds-border-default)'
                }`,
                background: isStepRunning
                  ? 'var(--ds-interactive-bg-soft)'
                  : isCompleted
                  ? 'var(--ds-status-success-bg)'
                  : 'var(--ds-bg-surface)',
                padding: '10px 12px',
                transition: 'all 0.2s ease',
                boxShadow: isStepRunning ? '0 0 12px var(--ds-brand-ring)' : 'none',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, flex: 1, minWidth: 0 }}>
                  <div style={{ marginTop: 2 }}>
                    {isCompleted ? (
                      <CheckCircleFilled style={{ color: 'var(--ds-status-success-fg)', fontSize: 16 }} />
                    ) : step.status === 'pending_approval' ? (
                      <Tooltip title="方案已就绪，等待作者审查并批准写操作">
                        <SafetyCertificateOutlined style={{ color: 'var(--ds-status-warning-fg)', fontSize: 16 }} />
                      </Tooltip>
                    ) : isStepRunning ? (
                      <SyncOutlined spin style={{ color: 'var(--ds-interactive-text)', fontSize: 16 }} />
                    ) : isFailed ? (
                      <CloseCircleFilled style={{ color: 'var(--ds-status-error-fg)', fontSize: 16 }} />
                    ) : (
                      <ClockCircleOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 16 }} />
                    )}
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--ds-interactive-text)' }}>
                        Step {step.stepNumber}
                      </span>
                      <span
                        style={{
                          fontSize: 13,
                          fontWeight: 600,
                          color: 'var(--ds-text-primary)',
                        }}
                      >
                        {step.title}
                      </span>
                      <Tag color={domainInfo.color} style={{ fontSize: 10, padding: '0 4px', margin: 0 }}>
                        {domainInfo.label}
                      </Tag>
                    </div>
                    <div
                      style={{
                        fontSize: 12,
                        color: 'var(--ds-text-secondary)',
                        marginTop: 4,
                        lineHeight: 1.5,
                      }}
                    >
                      {step.description}
                    </div>

                    {/* 工具调用提示 */}
                    {step.toolCallName && (
                      <div
                        style={{
                          fontSize: 11,
                          fontFamily: 'monospace',
                          color: 'var(--ds-interactive-text)',
                          marginTop: 4,
                          display: 'flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        <ThunderboltFilled style={{ fontSize: 10 }} />
                        <span>调用工具: {step.toolCallName}</span>
                      </div>
                    )}

                    {/* 执行产物摘要 */}
                    {step.resultSummary && (
                      <div
                        style={{
                          marginTop: 6,
                          padding: '6px 8px',
                          background: 'var(--ds-bg-canvas-secondary)',
                          borderRadius: 4,
                          fontSize: 11,
                          color: 'var(--ds-text-primary)',
                          borderLeft: '2px solid var(--ds-status-success-fg)',
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <span>{step.resultSummary}</span>
                        {onOpenArtifact && (
                          <Button
                            type="link"
                            size="small"
                            icon={<FileTextOutlined />}
                            onClick={() => onOpenArtifact(step.title, step.resultSummary || '')}
                            style={{ padding: '0 4px', height: 'auto', fontSize: 11 }}
                          >
                            查看成果物
                          </Button>
                        )}
                      </div>
                    )}
                    {/* 审批门禁参数详情展示区 */}
                    {step.status === 'pending_approval' && step.approvalTicket && (
                      <div
                        style={{
                          marginTop: 8,
                          padding: '8px 10px',
                          background: 'var(--ds-status-warning-bg)',
                          borderRadius: 6,
                          border: '1px solid var(--ds-status-warning-border)',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                          <span style={{ fontSize: 11, fontWeight: 600, color: 'var(--ds-status-warning-fg)', display: 'flex', alignItems: 'center', gap: 4 }}>
                            <SafetyCertificateOutlined /> 待审批写操作参数（安全隔离，未写入持久层）
                          </span>
                          <span style={{ fontSize: 10, color: 'var(--ds-status-warning-fg)', fontFamily: 'monospace' }}>
                            Ticket: {step.approvalTicket.ticket_id.slice(0, 10)}...
                          </span>
                        </div>
                        <pre
                          style={{
                            margin: 0,
                            padding: '6px 8px',
                            background: 'var(--ds-bg-canvas-tertiary)',
                            borderRadius: 4,
                            fontSize: 11,
                            fontFamily: 'monospace',
                            color: 'var(--ds-text-primary)',
                            maxHeight: 130,
                            overflowY: 'auto',
                            whiteSpace: 'pre-wrap',
                            wordBreak: 'break-all',
                          }}
                        >
                          {JSON.stringify(step.approvalTicket.arguments, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>
                </div>

                {/* 审批与单步执行按键 */}
                {!isCompleted && (
                  step.status === 'pending_approval' ? (
                    <Space size={6} style={{ flexShrink: 0 }}>
                      <Button
                        size="small"
                        type="primary"
                        loading={isStepRunning}
                        disabled={isExecuting || (!!runningStepId && !isStepRunning)}
                        icon={<SafetyCertificateOutlined />}
                        onClick={() => handleApproveClick(step)}
                        data-testid="plan-approve-btn"
                        style={{
                          borderRadius: 4,
                          fontSize: 11,
                          background: 'var(--ds-status-warning-fg)',
                          borderColor: 'var(--ds-status-warning-border)',
                        }}
                      >
                        {isStepRunning ? '写入中' : '批准写入'}
                      </Button>
                      {onRejectStep && (
                        <Button
                          size="small"
                          danger
                          disabled={isExecuting || !!runningStepId}
                          onClick={() => onRejectStep(step.id, step.approvalTicket?.ticket_id)}
                          data-testid="plan-reject-btn"
                          style={{ borderRadius: 4, fontSize: 11 }}
                        >
                          拒绝
                        </Button>
                      )}
                    </Space>
                  ) : (
                    <Button
                      size="small"
                      type={isStepRunning ? 'default' : 'primary'}
                      loading={isStepRunning}
                      disabled={isExecuting || !!runningStepId}
                      icon={!isStepRunning ? <PlayCircleOutlined /> : undefined}
                      onClick={() => handleStepClick(step)}
                      style={{
                        borderRadius: 4,
                        fontSize: 11,
                        background: isStepRunning ? undefined : 'var(--ds-interactive-bg)',
                        flexShrink: 0,
                      }}
                    >
                      {isStepRunning ? '执行中' : '执行此步'}
                    </Button>
                  )
                )}
              </div>
            </div>
          );
        }))}
      </div>

      {/* 底部全自动执行动作条 */}
      <div
        style={{
          padding: '12px 16px',
          background: 'var(--ds-bg-surface)',
          borderTop: '1px solid var(--ds-border-default)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <Space>
          <Tooltip title="基于最新需求重新拆解生成规划蓝图">
            <Button
              size="middle"
              icon={<RedoOutlined />}
              onClick={() => onRegeneratePlan()}
              disabled={isExecuting || !!runningStepId}
              style={{ fontSize: 12, borderRadius: 6 }}
            >
              重新规划
            </Button>
          </Tooltip>
          {onRefreshStatus && (
            <Tooltip title="同步后端最新任务执行进度与持久化状态">
              <Button
                size="middle"
                icon={<SyncOutlined />}
                onClick={() => onRefreshStatus()}
                disabled={isExecuting || !!runningStepId}
                style={{ fontSize: 12, borderRadius: 6 }}
              >
                刷新进度
              </Button>
            </Tooltip>
          )}
        </Space>

        <Space>
          <Button
            type="primary"
            size="middle"
            loading={isExecuting}
            disabled={completedCount === steps.length || !!runningStepId}
            icon={<ThunderboltFilled />}
            onClick={onExecuteAll}
            style={{
              background: completedCount === steps.length ? 'var(--ds-status-success-fg)' : 'var(--ds-interactive-bg)',
              borderRadius: 6,
              fontSize: 12,
              fontWeight: 500,
              boxShadow: '0 2px 8px var(--ds-brand-ring)',
            }}
          >
            {completedCount === steps.length
              ? '所有步骤已全部达成'
              : isExecuting
              ? 'Agent 连续自运行中…'
              : '⚡ 自动连续执行所有步骤'}
          </Button>
        </Space>
      </div>
    </div>
  );
};
