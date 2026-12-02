// @vitest-environment jsdom
/**
 * P1-3：工具结果呈现层
 * - 原生工具名有中文标签（bash/read/write/grep/subagent/todo/goal/schedule/workflow/present/ask）；
 * - 结构化 view 进入时间线（退出码 / 截断 / 路径 / 耗时）；
 * - 大结果截断有可见胶囊，展开区显示耗时与完整路径。
 */
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { MessageTimelineItem } from '../../../api/ai';
import { appendTimelineEvent } from '../../../api/ai';
import { MessageTimelineBlock, getToolSemanticInfo } from '../chat-renderer';

describe('P1-3 原生工具中文标签', () => {
  it('常见 DSH 原生工具不再显示原始名', () => {
    for (const name of ['bash', 'read', 'write', 'edit', 'grep', 'glob', 'subagent', 'todo_write', 'create_goal', 'schedule_create', 'workflow', 'present', 'ask_user_question']) {
      expect(getToolSemanticInfo(name).label, name).not.toBe(name);
    }
    expect(getToolSemanticInfo('bash').label).toBe('执行命令');
    expect(getToolSemanticInfo('todo_write').label).toBe('更新任务清单');
    expect(getToolSemanticInfo('subagent').label).toBe('派生子代理');
  });
});

describe('P1-3 结构化视图进入时间线', () => {
  it('tool_result 的 view / 截断 / 耗时原样并入 call', () => {
    const out = appendTimelineEvent([], {
      type: 'tool_result',
      tool: 'read',
      tool_call_id: 'c1',
      status: 'done',
      result: 'x'.repeat(20000),
      duration_ms: 123,
      view: { kind: 'file_read', path: 'backend/app/api/ai.py', truncated: true, result_chars: 20000 },
      result_chars: 20000,
      truncated: true,
      exit_code: 0,
      error_kind: '',
    });
    expect(out).toHaveLength(1);
    const call = (out[0] as Extract<MessageTimelineItem, { kind: 'tool' }>).call;
    expect(call.view?.path).toBe('backend/app/api/ai.py');
    expect(call.truncated).toBe(true);
    expect(call.result_chars).toBe(20000);
    expect(call.duration_ms).toBe(123);
  });

  it('截断胶囊可见，展开区显示耗时与完整路径', () => {
    const timeline: MessageTimelineItem[] = [{
      kind: 'tool',
      call: {
        id: 'c1',
        name: 'read',
        status: 'success',
        result: '前 800 字……',
        duration_ms: 123,
        truncated: true,
        result_chars: 20000,
        view: { kind: 'file_read', path: 'backend/app/api/ai.py' },
      },
    }];
    render(<MessageTimelineBlock timeline={timeline} isDark={false} />);
    expect(screen.getByTestId('assistant-step-truncated')).toHaveTextContent('截断');
    fireEvent.click(screen.getByTestId('assistant-step-tool'));
    const meta = screen.getByTestId('assistant-step-detail-meta');
    expect(meta).toHaveTextContent('耗时 123ms');
    expect(meta).toHaveTextContent('结果已截断（原 20000 字符）');
    expect(meta).toHaveTextContent('文件：backend/app/api/ai.py');
  });
});
