import React, { useEffect, useState } from 'react';
import type { ChatJobEvent, ChatSubagentInfo, ChatWorkflowState } from '@/api/ai';

const TERMINAL_JOB_STATUS = new Set(['done', 'failed', 'cancelled', 'completed', 'killed']);

const ctrlButtonStyle: React.CSSProperties = {
  border: '1px solid var(--ds-border)',
  background: 'transparent',
  color: 'var(--ds-text-secondary)',
  borderRadius: 4,
  padding: '1px 6px',
  fontSize: 11,
  cursor: 'pointer',
  flexShrink: 0,
};

export interface AgentRuntimeState {
  subagents: ChatSubagentInfo[];
  workflow: ChatWorkflowState | null;
  jobs: ChatJobEvent[];
}

export const EMPTY_AGENT_RUNTIME: AgentRuntimeState = {
  subagents: [],
  workflow: null,
  jobs: [],
};

const STATUS_LABEL: Record<string, string> = {
  running: '运行中',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

const STATUS_COLOR: Record<string, string> = {
  running: 'var(--ds-accent)',
  done: 'var(--ds-success)',
  failed: 'var(--ds-error)',
  cancelled: 'var(--ds-text-tertiary)',
};

function elapsedText(item: ChatSubagentInfo, now: number): string {
  if (!item.startedAt) return '';
  const end = item.finishedAt || now;
  const sec = Math.max(0, Math.round((end - item.startedAt) / 1000));
  return sec < 60 ? `${sec} 秒` : `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`;
}

function shortId(value: string): string {
  const text = (value || '').trim();
  if (!text) return '';
  return text.length <= 10 ? text : text.slice(0, 8);
}

function jobText(job: Record<string, unknown> | null): { id: string; label: string; status: string } {
  const data = job || {};
  return {
    id: String(data.id ?? data.jobId ?? '').slice(0, 12),
    label: String(data.label ?? data.title ?? data.kind ?? '').slice(0, 40),
    status: String(data.status ?? data.state ?? '').slice(0, 20),
  };
}

/**
 * P1-1：子代理 / 工作流 / 后台作业的只读面板 + 控制动作。
 *
 * 数据全部来自内核实事件（subagent/start|end、workflow/*、jobs.events），
 * 没有事件就不显示、不补占位。
 *
 * 控制动作走的仍是**对话**（与 P0-7 同一口径，不新开后端旁路）：
 * 点击「中断 / 发消息 / 终止」后把一句明确请求发给助手，由内核原生工具
 * `interrupt_agent` / `send_message` / `job_kill` 真正执行；成没成由工具结果说话。
 */
export const AgentRuntimePanel: React.FC<{
  state: AgentRuntimeState;
  onControl?: (prompt: string) => void;
}> = ({ state, onControl }) => {
  const subagents = state.subagents || [];
  const workflow = state.workflow;
  const jobs = (state.jobs || []).slice(-5).reverse();
  const [messagingId, setMessagingId] = useState('');
  const [draft, setDraft] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const anyRunning = subagents.some((x) => x.status === 'running');
  useEffect(() => {
    if (!anyRunning) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [anyRunning]);
  if (subagents.length === 0 && !workflow && jobs.length === 0) return null;

  const canControl = typeof onControl === 'function';

  const sendSubagentMessage = (childSessionId: string) => {
    const text = draft.trim();
    if (!text || !canControl) return;
    onControl(`请调用 send_message 给子代理 ${childSessionId} 发一条消息：${text}。发送后告诉我对方的回应或状态。`);
    setMessagingId('');
    setDraft('');
  };

  return (
    <div
      data-testid="agent-runtime-panel"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '6px 12px',
        borderTop: '1px solid var(--ds-border)',
        background: 'var(--lzh-bg-elevated, transparent)',
        fontSize: 12,
      }}
    >
      {subagents.length > 0 && (
        <div data-testid="agent-subagent-panel" style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
          <div style={{ color: 'var(--ds-text-tertiary)' }}>
            子代理 · {subagents.length} 个（运行中 {subagents.filter((x) => x.status === 'running').length}）
          </div>
          {subagents.map((item) => (
            <React.Fragment key={item.runId || item.childSessionId}>
            <div
              data-testid="agent-subagent-row"
              data-status={item.status}
              style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: STATUS_COLOR[item.status] || 'var(--ds-text-tertiary)', flexShrink: 0 }} />
              <span data-testid="agent-subagent-role" style={{ flexShrink: 0 }}>{item.role || (item.provider === 'spawn' ? '派生' : (item.provider || '子代理'))}</span>
              <span style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>{shortId(item.childSessionId)}</span>
              <span style={{ color: STATUS_COLOR[item.status] || 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                {STATUS_LABEL[item.status] || item.status}
              </span>
              {elapsedText(item, now) && (
                <span data-testid="agent-subagent-elapsed" style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                  {elapsedText(item, now)}
                </span>
              )}
              {item.status === 'running' && (
                <span style={{ color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
                  · 正在执行子任务，结果回来会显示在这里
                </span>
              )}
              {item.status !== 'running' && item.lastMessage && (
                <span
                  title={item.lastMessage}
                  style={{ color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}
                >
                  · {item.lastMessage.slice(0, 80)}
                </span>
              )}
              {item.status === 'failed' && item.stopReason && (
                <span style={{ color: 'var(--ds-error)', flexShrink: 0 }}>· {item.stopReason}</span>
              )}
              {canControl && item.status === 'running' && item.childSessionId && (
                <>
                  <button
                    type="button"
                    data-testid="agent-subagent-interrupt"
                    title={`中断子代理 ${item.childSessionId}`}
                    style={ctrlButtonStyle}
                    onClick={() => onControl(`请调用 interrupt_agent 中断子代理 ${item.childSessionId}，然后告诉我结果。`)}
                  >
                    中断
                  </button>
                  <button
                    type="button"
                    data-testid="agent-subagent-message"
                    title={`给子代理 ${item.childSessionId} 发消息`}
                    style={ctrlButtonStyle}
                    onClick={() => {
                      setMessagingId(messagingId === item.childSessionId ? '' : item.childSessionId);
                      setDraft('');
                    }}
                  >
                    发消息
                  </button>
                </>
              )}
            </div>
            {messagingId === item.childSessionId && (
              <div style={{ display: 'flex', gap: 6, paddingLeft: 12, marginTop: 2 }}>
                <input
                  data-testid="agent-subagent-message-input"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') sendSubagentMessage(item.childSessionId); }}
                  placeholder="给子代理的消息"
                  style={{
                    flex: 1,
                    minWidth: 0,
                    fontSize: 12,
                    padding: '2px 6px',
                    borderRadius: 4,
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)',
                    color: 'var(--ds-text-primary)',
                  }}
                />
                <button
                  type="button"
                  data-testid="agent-subagent-message-send"
                  style={ctrlButtonStyle}
                  disabled={!draft.trim()}
                  onClick={() => sendSubagentMessage(item.childSessionId)}
                >
                  发送
                </button>
              </div>
            )}
            {item.status !== 'running' && item.lastMessage && item.lastMessage.length > 80 && (
              <details data-testid="agent-subagent-result" style={{ paddingLeft: 12, minWidth: 0 }}>
                <summary style={{ cursor: 'pointer', color: 'var(--ds-text-tertiary)', fontSize: 11 }}>查看子代理结果</summary>
                <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', color: 'var(--ds-text-secondary)', maxHeight: 160, overflowY: 'auto', padding: '4px 0' }}>
                  {item.lastMessage}
                </div>
              </details>
            )}
            </React.Fragment>
          ))}
        </div>
      )}

      {workflow && (
        <div data-testid="agent-workflow-panel" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <span style={{ color: 'var(--ds-text-tertiary)' }}>工作流</span>
            <span>{workflow.title || workflow.workflowId || '进行中'}</span>
            <span style={{ color: STATUS_COLOR[workflow.status] || 'var(--ds-text-tertiary)' }}>
              {STATUS_LABEL[workflow.status] || workflow.status}
            </span>
            {workflow.phase && <span style={{ color: 'var(--ds-text-tertiary)' }}>· {workflow.phase}</span>}
            {workflow.agents.length > 0 && (
              <span style={{ color: 'var(--ds-text-tertiary)' }}>· 成员 {workflow.agents.length}</span>
            )}
          </div>
          {workflow.logs.slice(-4).map((line, idx) => (
            <div
              key={`${line.seq}-${idx}`}
              style={{ color: 'var(--ds-text-tertiary)', paddingLeft: 10, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
            >
              {line.message}
            </div>
          ))}
          {workflow.result && (
            <div style={{ color: workflow.result.stopReason === 'completed' ? 'var(--ds-success)' : 'var(--ds-error)' }}>
              结果：{workflow.result.stopReason || '未知'}
              {workflow.result.error ? ` · ${workflow.result.error}` : ''}
            </div>
          )}
        </div>
      )}

      {jobs.length > 0 && (
        <div data-testid="agent-jobs-panel" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <div style={{ color: 'var(--ds-text-tertiary)' }}>后台作业 · {jobs.length} 条</div>
          {jobs.map((item, idx) => {
            const info = jobText(item.job);
            return (
              <div key={`${info.id}-${idx}`} style={{ display: 'flex', gap: 6, minWidth: 0, alignItems: 'center' }}>
                <span style={{ flexShrink: 0 }}>{item.jobType || 'job'}</span>
                {info.id && <span style={{ color: 'var(--ds-text-tertiary)' }}>{info.id}</span>}
                {info.label && <span style={{ color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{info.label}</span>}
                {info.status && <span style={{ color: 'var(--ds-text-tertiary)' }}>{info.status}</span>}
                {canControl && info.id && !TERMINAL_JOB_STATUS.has(info.status) && (
                  <button
                    type="button"
                    data-testid="agent-job-kill"
                    title={`终止作业 ${info.id}`}
                    style={ctrlButtonStyle}
                    onClick={() => onControl(`请调用 job_kill 终止后台作业 ${info.id}，然后告诉我结果。`)}
                  >
                    终止
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

export default AgentRuntimePanel;
