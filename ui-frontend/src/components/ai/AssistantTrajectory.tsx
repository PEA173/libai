/**
 * 轨迹（Trace）能力 —— 三处 AI 面板（全局 / 孵化 / 创作）共用。
 *
 * T-442 起本文件只做一件事：把「轨迹」页签接到**会话账本**上
 * （{@link SessionLedgerView}，按轮列 输入/输出/思考/模型/工具调用与结果/耗时）。
 * 原来的业务审计台账没有删：它在账本页头的「详细日志」二级入口后面
 * （SessionLedgerView.tsx 里渲染 components/TracePanel），排障照样看得到。
 *
 * 数据源仍是 useTraceStore（全局单例，只由真实 SSE 事件写入）。没有事件时账本
 * 自己渲染空态 —— 本文件不造任何假事件，也不请求后端。
 */
import React from 'react';
import { SessionLedgerView } from './SessionLedgerView';
import { useTraceStore } from '@/stores/useTraceStore';

/** 轨迹事件条数：徽标唯一口径 */
export function useAssistantTraceEventCount(): number {
  return useTraceStore((s) => s.activeTrace?.events?.length ?? 0);
}

export interface TrajectoryTabLabelProps {
  /** 事件条数；0 时不渲染徽标 */
  count?: number;
  /** tab 当前是否选中（决定徽标配色） */
  active?: boolean;
  /** 是否正在执行（渲染呼吸圆点） */
  streaming?: boolean;
}

export const TrajectoryTabLabel: React.FC<TrajectoryTabLabelProps> = ({
  count = 0,
  active = false,
  streaming = false,
}) => (
  <>
    <span>轨迹</span>
    {count > 0 && (
      <span
        data-testid="assistant-trajectory-count"
        style={{
          minWidth: 16,
          height: 16,
          padding: '0 5px',
          borderRadius: 'var(--ds-radius-pill)',
          fontSize: 10,
          fontWeight: 700,
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: active ? 'var(--ds-accent-soft)' : 'var(--ds-bg-surface-selected)',
          color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
          fontVariantNumeric: 'tabular-nums',
        }}
      >
        {count}
      </span>
    )}
    {streaming && (
      <span
        data-testid="assistant-trajectory-running"
        title="正在执行"
        style={{
          width: 6,
          height: 6,
          borderRadius: 'var(--ds-radius-pill)',
          background: 'var(--ds-success)',
          boxShadow: '0 0 6px var(--ds-success)',
          display: 'inline-block',
        }}
      />
    )}
  </>
);

export interface AssistantTrajectoryViewProps {
  /** 切回对话视图 */
  onClose?: () => void;
  /** 当前选的模型（账本「模型」那行；面板给不出来就不显示） */
  model?: string;
  /** 这个会话里用户说过的话，按先后（账本「输入」那行，第 N 轮取第 N 条） */
  prompts?: string[];
  /** P1-8：会话账本归属键 —— 传了才显示「内核原样账」入口 */
  chatSessionId?: string;
}

export const AssistantTrajectoryView: React.FC<AssistantTrajectoryViewProps> = ({
  onClose,
  model,
  prompts,
  chatSessionId,
}) => (
  <div
    data-testid="assistant-trajectory-view"
    data-ai-capability="trace"
    style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
  >
    <SessionLedgerView onClose={onClose} model={model} prompts={prompts} chatSessionId={chatSessionId} />
  </div>
);

export default AssistantTrajectoryView;
