// @vitest-environment jsdom
/**
 * P1-1：子代理 / 工作流 / 后台作业面板（只显示内核实事件，不补占位）。
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { AgentRuntimePanel, EMPTY_AGENT_RUNTIME } from '../AgentRuntimePanels';

describe('P1-1 AgentRuntimePanel', () => {
  it('没有事件时不渲染（不补占位）', () => {
    const { container } = render(<AgentRuntimePanel state={EMPTY_AGENT_RUNTIME} />);
    expect(container.firstChild).toBeNull();
  });

  it('子代理 / 工作流 / 作业都有对应行与状态', () => {
    render(<AgentRuntimePanel state={{
      subagents: [
        { runId: 'r1', provider: 'spawn', childSessionId: 'child-1', local: true, status: 'running' },
        { runId: 'r2', provider: 'spawn', childSessionId: 'child-2', local: true, status: 'done', stopReason: 'completed', lastMessage: '我是子代理' },
      ],
      workflow: {
        workflowId: 'wf-1', title: '三阶段审稿', phase: '第二阶段', status: 'running',
        logs: [{ seq: 1, message: '第一阶段完成' }, { seq: 2, message: '开始第二阶段' }],
        agents: [{ seq: 1, label: '审稿', outcome: 'completed' }],
      },
      jobs: [{ jobType: 'settled', job: { id: 'job-1', label: '后台作业', status: 'done' } }],
    }} />);

    expect(screen.getByTestId('agent-subagent-panel')).toHaveTextContent('运行中 1');
    expect(screen.getAllByTestId('agent-subagent-row')).toHaveLength(2);
    expect(screen.getByText('我是子代理', { exact: false })).toBeInTheDocument();

    expect(screen.getByTestId('agent-workflow-panel')).toHaveTextContent('三阶段审稿');
    expect(screen.getByTestId('agent-workflow-panel')).toHaveTextContent('第二阶段');
    expect(screen.getByTestId('agent-workflow-panel')).toHaveTextContent('开始第二阶段');

    expect(screen.getByTestId('agent-jobs-panel')).toHaveTextContent('settled');
    expect(screen.getByTestId('agent-jobs-panel')).toHaveTextContent('后台作业');
  });

  it('命名角色显示在状态行，无角色回退派生', () => {
    render(<AgentRuntimePanel state={{
      subagents: [
        { runId: 'r1', provider: 'spawn', role: '排查员', childSessionId: 'child-1', local: true, status: 'running' },
        { runId: 'r2', provider: 'spawn', childSessionId: 'child-2', local: true, status: 'running' },
      ],
      workflow: null,
      jobs: [],
    }} />);
    const roles = screen.getAllByTestId('agent-subagent-role').map((el) => el.textContent);
    expect(roles).toEqual(['排查员', '派生']);
  });
});
