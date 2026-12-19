import React, { useMemo, useState } from 'react';
import { Button, Empty, Input, List, Modal, Progress, Space, Tag, Tooltip } from 'antd';
import type {
  ChatGoalState,
  ChatScheduleItem,
  ChatTodoCounts,
  ChatTodoItem,
} from '@/api/ai';

export interface AgentTodoState {
  todos: ChatTodoItem[];
  counts: ChatTodoCounts;
}

export interface AgentTaskStripProps {
  todo: AgentTodoState | null;
  goal: ChatGoalState | null;
  /** goal 为 null 且正在创建时，显示这一句作为临时文案 */
  goalPending: string;
  scheduleCount: number;
  onOpenSchedule: () => void;
  onGoalAction: (action: 'pause' | 'resume' | 'complete') => void;
  /** 定时提醒入口已移到面板顶栏时传 true，任务条不再重复显示 */
  hideSchedule?: boolean;
}

const GOAL_PHASE_LABEL: Record<string, string> = {
  active: '进行中',
  paused: '已暂停',
  blocked: '受阻',
  complete: '已完成',
};

const GOAL_PHASE_COLOR: Record<string, string> = {
  active: 'blue',
  paused: 'orange',
  blocked: 'red',
  complete: 'green',
};

/**
 * P0-7：任务条（Todo / Goal / Schedule 的唯一入口）。
 *
 * 只读状态 + 三个控制动作；不做任何执行判断 —— 点击「暂停/恢复/完成」是把一句
 * 明确的请求发回对话，由内核的 update_goal 真正执行（前端不伪造成功）。
 */
export const AgentTaskStrip: React.FC<AgentTaskStripProps> = ({
  todo,
  goal,
  goalPending,
  scheduleCount,
  onOpenSchedule,
  onGoalAction,
  hideSchedule,
}) => {
  const todoSummary = useMemo(() => {
    const items = todo?.todos || [];
    if (!items.length) return null;
    const done = todo?.counts?.completed ?? items.filter((x) => x.status === 'completed').length;
    const total = items.length;
    const current = items.find((x) => x.status === 'in_progress')
      || items.find((x) => x.status === 'pending');
    return {
      done,
      total,
      percent: total ? Math.round((done / total) * 100) : 0,
      current: current?.content || '全部完成',
      detail: items.map((x) => `${x.status === 'completed' ? '✓' : x.status === 'in_progress' ? '●' : '○'} ${x.content}`).join('\n'),
    };
  }, [todo]);

  if (!todoSummary && !goal && !goalPending && hideSchedule) return null;

  return (
    <div
      data-testid="global-agent-task-strip"
      style={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 10,
        padding: '6px 12px',
        borderTop: '1px solid var(--ds-border)',
        background: 'var(--lzh-bg-elevated, transparent)',
        fontSize: 12,
      }}
    >
      {todoSummary && (
        <Tooltip title={<pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontSize: 12 }}>{todoSummary.detail}</pre>}>
          <Space size={6} style={{ minWidth: 180, maxWidth: 360 }}>
            <span style={{ whiteSpace: 'nowrap' }}>任务 {todoSummary.done}/{todoSummary.total}</span>
            <Progress percent={todoSummary.percent} size="small" showInfo={false} style={{ width: 80, margin: 0 }} />
            <span
              style={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                color: 'var(--ds-text-secondary)',
                maxWidth: 160,
              }}
            >
              {todoSummary.current}
            </span>
          </Space>
        </Tooltip>
      )}

      {(goal || goalPending) && (
        <Space size={6} style={{ minWidth: 220, maxWidth: 460 }}>
          {goal ? (
            <Tag color={GOAL_PHASE_COLOR[goal.phase] || 'default'} style={{ marginInlineEnd: 0 }}>
              {GOAL_PHASE_LABEL[goal.phase] || goal.phase}
            </Tag>
          ) : (
            <Tag color="processing" style={{ marginInlineEnd: 0 }}>创建中</Tag>
          )}
          <Tooltip title={goal?.objective || goalPending}>
            <span
              style={{
                display: 'inline-block',
                maxWidth: 220,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                verticalAlign: 'middle',
              }}
            >
              {goal?.objective || goalPending}
            </span>
          </Tooltip>
          {goal && goal.phase !== 'complete' && (
            <Button size="small" type="text" onClick={() => onGoalAction('complete')}>完成</Button>
          )}
          {goal?.phase === 'active' && (
            <Button size="small" type="text" onClick={() => onGoalAction('pause')}>暂停</Button>
          )}
          {goal?.phase === 'paused' && (
            <Button size="small" type="text" onClick={() => onGoalAction('resume')}>恢复</Button>
          )}
        </Space>
      )}

      {!hideSchedule && (
        <Button size="small" type="text" onClick={onOpenSchedule} data-testid="global-open-schedule">
          定时提醒{scheduleCount > 0 ? ` ${scheduleCount}` : ''}
        </Button>
      )}
    </div>
  );
};

export interface AgentScheduleDrawerProps {
  open: boolean;
  items: ChatScheduleItem[];
  onClose: () => void;
  onDelete: (id: string) => void;
  onCreate: (title: string, prompt: string, when: string) => void;
  onRefresh: () => void;
}

/** P0-7：定时提醒抽屉（列表 / 新建 / 删除；动作一律回对话由内核工具执行）。 */
export const AgentScheduleDrawer: React.FC<AgentScheduleDrawerProps> = ({
  open,
  items,
  onClose,
  onDelete,
  onCreate,
  onRefresh,
}) => {
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');
  const [when, setWhen] = useState('');

  const submit = () => {
    if (!prompt.trim() || !when.trim()) return;
    onCreate(title.trim() || prompt.trim().slice(0, 24), prompt.trim(), when.trim());
    setTitle('');
    setPrompt('');
    setWhen('');
  };

  return (
    <Modal
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 28 }}>
          <span>定时提醒</span>
          <Button size="small" onClick={onRefresh}>刷新列表</Button>
        </div>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width={480}
    >
      <div data-testid="global-schedule-drawer">
      {items.length === 0 ? (
        <Empty description="还没有定时提醒。在下面新建一条，或直接对我说「每天 9 点提醒我复盘昨天的稿子」。" />
      ) : (
        <List
          size="small"
          dataSource={items}
          renderItem={(item) => (
            <List.Item
              actions={[
                <Button key="del" size="small" type="text" danger onClick={() => onDelete(item.id)}>
                  删除
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={item.title || item.prompt || item.id}
                description={[item.prompt, item.scheduledAt, item.state].filter(Boolean).join(' · ')}
              />
            </List.Item>
          )}
        />
      )}
      <div style={{ marginTop: 20, display: 'flex', flexDirection: 'column', gap: 8 }}>
        <Input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="标题（可留空，默认用提醒内容）"
          maxLength={80}
        />
        <Input.TextArea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="到点时要提醒你什么（会作为一条消息回到这个会话）"
          autoSize={{ minRows: 2, maxRows: 4 }}
        />
        <Input
          value={when}
          onChange={(e) => setWhen(e.target.value)}
          placeholder="时间：例如 30 分钟后 / 明天 9:00 / 每天 9:00 / 每周一 9:00"
        />
        <Button type="primary" onClick={submit} disabled={!prompt.trim() || !when.trim()}>
          新建提醒
        </Button>
      </div>
      </div>
    </Modal>
  );
};
