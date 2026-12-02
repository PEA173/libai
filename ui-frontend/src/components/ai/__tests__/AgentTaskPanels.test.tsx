// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { AgentTaskStrip } from '../AgentTaskPanels';

const todo = {
  todos: [
    { content: '读大纲', status: 'completed' as const },
    { content: '写第一章', status: 'in_progress' as const },
  ],
  counts: { pending: 0, inProgress: 1, completed: 1 },
};

describe('AgentTaskStrip（P0-7）', () => {
  it('展示 todo 进度与 goal 状态，并把控制动作交回调用方', () => {
    const onGoalAction = vi.fn();
    const onOpenSchedule = vi.fn();
    render(
      <AgentTaskStrip
        todo={todo}
        goal={{ id: 'g-1', revision: 1, objective: '完成第一章', phase: 'active' }}
        goalPending=""
        scheduleCount={2}
        onOpenSchedule={onOpenSchedule}
        onGoalAction={onGoalAction}
      />,
    );
    expect(screen.getByText('任务 1/2')).toBeInTheDocument();
    expect(screen.getByText('进行中')).toBeInTheDocument();
    expect(screen.getByText('完成第一章')).toBeInTheDocument();
    expect(screen.getByText('定时提醒 2')).toBeInTheDocument();

    fireEvent.click(screen.getByText('暂停'));
    expect(onGoalAction).toHaveBeenCalledWith('pause');

    fireEvent.click(screen.getByText('定时提醒 2'));
    expect(onOpenSchedule).toHaveBeenCalled();
  });

  it('没有 todo/goal 时仍保留「定时提醒」入口', () => {
    render(
      <AgentTaskStrip
        todo={null}
        goal={null}
        goalPending=""
        scheduleCount={0}
        onOpenSchedule={() => {}}
        onGoalAction={() => {}}
      />,
    );
    expect(screen.getByText('定时提醒')).toBeInTheDocument();
  });

  it('目标创建中显示临时文案，不显示控制按钮', () => {
    const onGoalAction = vi.fn();
    render(
      <AgentTaskStrip
        todo={null}
        goal={null}
        goalPending="正在创建目标"
        scheduleCount={0}
        onOpenSchedule={() => {}}
        onGoalAction={onGoalAction}
      />,
    );
    expect(screen.getByText('创建中')).toBeInTheDocument();
    expect(screen.getByText('正在创建目标')).toBeInTheDocument();
    expect(screen.queryByText('暂停')).not.toBeInTheDocument();
    expect(screen.queryByText('完成')).not.toBeInTheDocument();
  });
});
