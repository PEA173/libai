// @vitest-environment jsdom
/**
 * 阶段特异任务（双流派融合：预置任务一键注入对话流）。
 *
 * T-329 改写（改写，不是删除）：工具条从 OverflowChips 的「两行常驻 chip」改成
 * 「主操作不超过 3 个 + 更多折叠」（AiPanelToolGroup，与全局面板同一个零件）。
 * 旧断言的观测方式钉的是旧布局（`[data-chip] button` 的包装层、所有 chip 一开始就摊在
 * DOM 里），布局一变必然红 —— 但这条用例守的东西一条没少，只是换了观测方式：
 * - chip 集合来自 constants/incubationStageTasks.ts 的 STAGE_TASKS（阶段特异任务唯一真源）；
 * - 条数取工具条自报的 data-total，不数按钮；
 * - 阶段特异任务按 STAGE_TASKS 顺序排在最前且只出现一次；换阶段只换前缀，
 *   「更多」里的通用动作一字不变；
 * - 点击特异 chip → 发送该任务完整 prompt，气泡只显示「【阶段任务】短文案」。
 * runAssistantChat mock 掉：不真调模型。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { runAssistantChatStream } from '@/api/incubate';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import { STAGE_TASKS } from '@/constants/incubationStageTasks';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(async () => 'AI 回复'),
  runAssistantChatStream: vi.fn((_stage, _message, _history, _anchors, _contextText, _novelId, _opts, callbacks) => {
    const controller = new AbortController();
    setTimeout(() => {
      callbacks?.onChunk?.('AI 回复');
      callbacks?.onDone?.('AI 回复');
    }, 0);
    return controller;
  }),
  runAssistant: vi.fn(),
}));

function minimalProject(stage: string): IncubationProject {
  return {
    project_id: 'ip_tasks',
    current_stage: stage,
    blueprint: { channel: 'male', category: '都市高武' },
    stage_contents: {
      world: { fields: { cognition: '单一变量推演' } },
    },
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

const renderPanel = (stage: string) => {
  // 面板收起态（embeddedOpen=false）不渲染：先展开再挂载
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
  return render(
    <MemoryRouter>
      <App>
        <AICopilotPanel project={minimalProject(stage)} isDark autoSave={autoSave()} />
      </App>
    </MemoryRouter>,
  );
};

const getToolbar = () =>
  document.querySelector('[role="toolbar"][aria-label="快捷指令"]') as HTMLElement;
/** 常驻的主操作（= 阶段特异任务）。data-chip 现在挂在按钮自身，不再有包装层 */
const chipLabels = () =>
  [...getToolbar().querySelectorAll('[data-chip]')].map((b) => (b.textContent || '').trim());
/** 条数取工具条自报的 data-total（主操作 + 更多里的次要操作），不数 DOM 按钮 */
const chipTotal = () => Number(getToolbar().getAttribute('data-total'));
/** 次要操作默认收起：点一次「更多」才进 DOM（就地展开，不是浮层，所以仍在工具条里） */
const expandMore = () => {
  fireEvent.click(getToolbar().querySelector('[data-testid="ai-panel-more"]') as HTMLElement);
};
/** 「更多」里的次要操作文案（展开后按 DOM 顺序取主操作之后的部分） */
const moreLabelsAfterExpand = () => {
  const primaryCount = chipLabels().length;
  expandMore();
  return chipLabels().slice(primaryCount);
};

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(async () => {
  cleanup();
  await new Promise((r) => setTimeout(r, 0));
});

describe('阶段特异任务工具条（T-329：主操作 + 更多）', () => {
  it('world 阶段：特异任务就是主操作，按 STAGE_TASKS 顺序排在最前', () => {
    renderPanel('world');
    const stageShorts = STAGE_TASKS.world.map((t) => t.short);
    const labels = chipLabels();
    // 主操作 = 阶段特异任务，顺序就是 STAGE_TASKS 的顺序
    expect(labels).toEqual(stageShorts);
    // 「主操作不超过 3 个」是排版硬规则（T-329 规范 ②）
    expect(labels.length).toBeLessThanOrEqual(3);
    // 每个特异任务恰好出现一次（不许重复注入）
    stageShorts.forEach((s) => expect(labels.filter((l) => l === s)).toHaveLength(1));
    // 条数 = 主操作 + 收进「更多」的通用动作，且后面确实还有通用动作
    expect(chipTotal()).toBeGreaterThan(labels.length);
  });

  it('「更多」展开后等于 data-total，且通用动作不会挤进主操作', () => {
    renderPanel('world');
    const stageShorts = STAGE_TASKS.world.map((t) => t.short);
    const more = moreLabelsAfterExpand();
    expect(more.length).toBeGreaterThan(0);
    expect(chipLabels().length).toBe(chipTotal());
    // 通用动作不会挤进特异前缀
    more.forEach((l) => expect(stageShorts).not.toContain(l));
  });

  it('outline 阶段：只换特异前缀，通用动作段一字不变（阶段特异性）', () => {
    renderPanel('world');
    const worldLabels = chipLabels();
    const worldMore = moreLabelsAfterExpand();
    cleanup();

    renderPanel('outline');
    const outlineLabels = chipLabels();
    const outlineMore = moreLabelsAfterExpand();
    const outlineShorts = STAGE_TASKS.outline.map((t) => t.short);
    expect(outlineLabels).toEqual(outlineShorts);
    // 两个阶段的特异段确实不同（否则这条断言没意义）
    expect(outlineShorts).not.toEqual(STAGE_TASKS.world.map((t) => t.short));
    expect(worldLabels).not.toEqual(outlineLabels);
    // 通用段（「更多」里的部分）逐项相同
    expect(outlineMore).toEqual(worldMore);
  });

  it('点击特异 chip：完整 prompt 发给模型，气泡显示短文案', async () => {
    renderPanel('world');
    const task = STAGE_TASKS.world[0];
    const chip = [...getToolbar().querySelectorAll('[data-chip]')]
      .find((b) => (b.textContent || '').trim() === task.short)!;
    expect(chip).toBeTruthy();
    fireEvent.click(chip);

    await waitFor(() => expect(runAssistantChatStream).toHaveBeenCalledTimes(1));
    // 完整 prompt 发给模型（第二参数）——内容取自真源，不在用例里抄一份
    const sent = (runAssistantChatStream as ReturnType<typeof vi.fn>).mock.calls[0][1] as string;
    expect(sent).toBe(task.prompt);
    // 气泡显示短文案而非完整 prompt
    expect(screen.getByText(`【阶段任务】${task.short}`)).toBeInTheDocument();
    expect(screen.queryByText(task.prompt)).not.toBeInTheDocument();
    // AI 回复进对话流
    await screen.findByText('AI 回复');
  });
});
