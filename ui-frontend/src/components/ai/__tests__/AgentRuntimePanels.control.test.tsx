// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { AgentRuntimePanel, EMPTY_AGENT_RUNTIME } from '../AgentRuntimePanels';

const subagent = {
  runId: 'run-1',
  provider: 'spawn',
  childSessionId: 'session-child-1',
  local: false,
  status: 'running' as const,
  lastMessage: '正在读大纲',
};

describe('AgentRuntimePanel 控制动作（P1-1）', () => {
  it('中断 / 发消息 / 终止都交回对话，并带上真实 id', () => {
    const onControl = vi.fn();
    render(
      <AgentRuntimePanel
        state={{
          ...EMPTY_AGENT_RUNTIME,
          subagents: [subagent],
          jobs: [{ jobType: 'job', job: { id: 'job-1', label: '批量导出', status: 'running' } }],
        }}
        onControl={onControl}
      />,
    );

    fireEvent.click(screen.getByTestId('agent-subagent-interrupt'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('interrupt_agent'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('session-child-1'));

    fireEvent.click(screen.getByTestId('agent-subagent-message'));
    const input = screen.getByTestId('agent-subagent-message-input');
    fireEvent.change(input, { target: { value: '请汇报进度' } });
    fireEvent.click(screen.getByTestId('agent-subagent-message-send'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('send_message'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('请汇报进度'));

    fireEvent.click(screen.getByTestId('agent-job-kill'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('job_kill'));
    expect(onControl).toHaveBeenCalledWith(expect.stringContaining('job-1'));
  });

  it('没有 onControl 时不渲染控制按钮（只读面板不许伪造动作）', () => {
    render(
      <AgentRuntimePanel
        state={{
          ...EMPTY_AGENT_RUNTIME,
          subagents: [subagent],
          jobs: [{ jobType: 'job', job: { id: 'job-2', status: 'running' } }],
        }}
      />,
    );
    expect(screen.queryByTestId('agent-subagent-interrupt')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agent-job-kill')).not.toBeInTheDocument();
  });

  it('已结束的子代理不再显示控制按钮', () => {
    render(
      <AgentRuntimePanel
        state={{ ...EMPTY_AGENT_RUNTIME, subagents: [{ ...subagent, status: 'done' }] }}
        onControl={() => {}}
      />,
    );
    expect(screen.queryByTestId('agent-subagent-interrupt')).not.toBeInTheDocument();
  });
});
