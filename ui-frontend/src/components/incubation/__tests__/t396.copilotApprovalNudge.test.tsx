// @vitest-environment jsdom
/**
 * T-396（T-393 遗留）：孵化面板「发消息」这一刻就拉审批工单。
 *
 * 病史：T-393 的唤醒接线只覆盖了全局面板；孵化面板（AICopilotPanel）不在名单里，
 * 写权限卡只能等 4 秒稳态轮询。孵化对话是普通 POST（没有 SSE 工具进度回调），
 * 所以本面板唯一可靠的"有动静"信号就是用户按下发送：sendText 一开始就 nudge 一次。
 *
 * 断言：① 源码里 sendText 的早退之后紧接着调用 nudgeApprovalPull()；
 *       ② 真发一条消息 ⇒ 窗口上真的出现唤醒事件。
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, fireEvent, cleanup, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import { APPROVAL_NUDGE_EVENT } from '@/components/ai/AIWriteApprovalHost';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(async () => 'AI 回复'),
  runAssistant: vi.fn(),
  runAssistantChatStream: vi.fn(() => () => {}),
}));

vi.mock('@/components/ContextBudgetBar', () => ({
  default: () => <div data-testid="budget-bar" />,
  formatDurationCn: (ms: number) => String(ms),
}));

function projectWithChat(): IncubationProject {
  return {
    project_id: 'ip_t396',
    current_stage: 'world',
    blueprint: { channel: 'male', category: '都市高武', title: '测试项目' },
    stage_contents: { world: { fields: { cognition: '单一变量推演' } } },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    stage_progress: {},
    source_processing_status: {},
    selected_sources: [],
    created_at: '2026-09-30T00:00:00.000Z',
    updated_at: '2026-09-30T00:00:00.000Z',
  } as unknown as IncubationProject;
}

const autoSave = () =>
  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
    ReturnType<typeof useAutoSaveIncubation>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

beforeEach(() => {
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
});
afterEach(() => cleanup());

describe('T-396 孵化面板 nudge', () => {
  it('源码断言：sendText 早退之后立刻调 nudgeApprovalPull()', () => {
    const src = readFileSync(resolve(__dirname, '../AICopilotPanel.tsx'), 'utf-8');
    expect(src).toContain("from '@/components/ai/AIWriteApprovalHost'");
    const at = src.indexOf('const sendText = async');
    expect(at).toBeGreaterThan(-1);
    const body = src.slice(at, at + 600);
    expect(body).toContain('nudgeApprovalPull()');
    expect(body.indexOf('if (!opts?.interrupt && (sending || acting)) return;')).toBeLessThan(
      body.indexOf('nudgeApprovalPull()'),
    );
  });

  it('行为断言：发一条消息 ⇒ 窗口上真的出现唤醒事件', async () => {
    const nudges: string[] = [];
    const onNudge = (e: Event) => nudges.push(e.type);
    window.addEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    try {
      const { getByTestId } = render(
        <MemoryRouter>
          <App>
            <AICopilotPanel project={projectWithChat()} isDark autoSave={autoSave()} />
          </App>
        </MemoryRouter>,
      );
      expect(nudges.length, '还没发消息时不该乱叫醒').toBe(0);
      const input = getByTestId('incubation-input');
      fireEvent.change(input, { target: { value: '这个世界的力量体系怎么设计？' } });
      fireEvent.click(getByTestId('incubation-send'));
      await waitFor(() => expect(nudges).toContain(APPROVAL_NUDGE_EVENT));
    } finally {
      window.removeEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    }
  });
});
