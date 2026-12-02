// @vitest-environment jsdom
/**
 * T-037 第二阶段：孵化面板补齐「轨迹 / 记忆胶囊 / 搜索 / 导出 / 上下文计量」五件套。
 *
 * T-216 修复：头部那一排图标早已改成**共享目录**（components/ai/AssistantHeaderTools.tsx），
 * 面板不再自己写图标数组，老的 `memory-capsule-trigger` / `message-search-trigger` /
 * `conversation-export-trigger` 三个 testid 已随组件删除。本文件改为按**目录 + 面板声明**
 * 断言：目录里有的工具才渲染、顺序由目录决定、点下去真的触发该面板接的 handler。
 * 断言一条没删：记忆空态、搜索命中计数、导出可用、上下文计量位置原样保留。
 *
 * 断言口径（与任务要求一致，宁可真话不好看）：
 * - 轨迹 tab 在，且数据来自真实 store —— T-442 起默认是**会话账本**，没有可记账的事件时
 *   给一句空态（不造事件），业务审计台账在页头「详细日志」二级入口后面；
 * - 记忆胶囊能开，且读的是**全局那份记忆**（T-409 契约变化：本面板以前没有记忆源，
 *   抽屉写死「没有记忆」+「孵化面板尚未接入跨会话记忆库」；现在与全局/创作面板同源同条数）；
 * - 搜索在，命中计数真实（拿种子消息算）；导出在有消息时可用，点下去真的产出文件；
 * - 上下文计量挂在壳的 footerMeta 上（data-testid=context-meter）。
 * ContextBudgetBar 打桩：它自己会请求 /context/budget，本测试不验证它。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import {
  ASSISTANT_HEADER_TOOL_ORDER,
  ASSISTANT_HEADER_TOOLS,
  type AssistantHeaderToolId,
} from '@/components/ai/AssistantHeaderTools';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { LEDGER_EMPTY } from '@/design-system/copy/plainCopy';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(async () => 'AI 回复'),
  runAssistant: vi.fn(),
}));

/* T-409：记忆是全局同一份（/api/ai/memory/list），本面板也读它 —— 桩两条，断言真的渲染出来 */
const MEMORY_FIXTURE = vi.hoisted(() => [
  { id: 'mem-1', content: '主角怕水，小时候落过河', role: 'user', tags: ['人物'] },
  { id: 'mem-2', content: '世界观：灵气复苏第三年', role: 'assistant', tags: ['设定'] },
]);
vi.mock('@/api/ai', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    memoryApi: {
      list: vi.fn(async () => ({ data: MEMORY_FIXTURE })),
      search: vi.fn(async () => ({ data: MEMORY_FIXTURE })),
      remove: vi.fn(async () => ({ data: { ok: true } })),
      clear: vi.fn(async () => ({ data: { ok: true } })),
      stats: vi.fn(async () => ({ data: { total_episodes: MEMORY_FIXTURE.length } })),
    },
  };
});

vi.mock('@/components/ContextBudgetBar', () => ({
  default: ({ activeTokenCount }: { activeTokenCount?: number }) => (
    <div data-testid="budget-bar" data-active={activeTokenCount} />
  ),
  formatDurationCn: (ms: number) => String(ms),
}));

function projectWithChat(): IncubationProject {
  return {
    project_id: 'ip_caps',
    current_stage: 'world',
    blueprint: { channel: 'male', category: '都市高武', title: '测试项目' },
    stage_contents: { world: { fields: { cognition: '单一变量推演' } } },
    ai_content: {
      world: {
        chat_sessions: [
          {
            id: 's1',
            title: '对话 1',
            created_at: '2026-09-30T00:00:00.000Z',
            updated_at: '2026-09-30T00:00:00.000Z',
            messages: [
              { role: 'user', content: '这个世界的力量体系怎么设计？', kind: 'chat' },
              { role: 'assistant', content: '建议先定一条硬约束：主角只能改一个变量。', kind: 'chat' },
            ],
          },
        ],
        chat_active: 's1',
      },
    },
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

const renderPanel = () => {
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
  return render(
    <MemoryRouter>
      <App>
        <AICopilotPanel project={projectWithChat()} isDark autoSave={autoSave()} />
      </App>
    </MemoryRouter>,
  );
};

/** 头部工具条 = 共享目录渲染出来的那一排（面板只声明要哪几个，图标/顺序/提示都归目录） */
const headerToolbar = () => screen.getByTestId('incubation-header-tools');
const renderedToolIds = () =>
  [...headerToolbar().querySelectorAll('[data-tool]')].map((el) => el.getAttribute('data-tool') as AssistantHeaderToolId);
const toolButton = (id: AssistantHeaderToolId) =>
  headerToolbar().querySelector(`[data-tool="${id}"]`) as HTMLButtonElement;

beforeEach(() => vi.clearAllMocks());
afterEach(async () => {
  cleanup();
  await new Promise((r) => setTimeout(r, 0));
});

describe('孵化面板五件套', () => {
  // T-442：轨迹页签的默认视图改成**会话账本**；没有可记账的事件时给一句空态，
  // 业务审计台账退到账本页头的「详细日志」二级入口后面（不新开一级导航）。
  it('对话 / 轨迹 两个 tab 都在；切到轨迹是会话账本（无事件时给空态，不造假）', async () => {
    renderPanel();
    expect(screen.getByTestId('assistant-shell-tab-chat')).toBeInTheDocument();
    const traceTab = screen.getByTestId('assistant-shell-tab-trace');
    expect(traceTab).toHaveTextContent('轨迹');
    fireEvent.click(traceTab);
    const empty = await screen.findByTestId('assistant-ledger-empty');
    expect(empty.textContent).toBe(LEDGER_EMPTY);
    expect(screen.getByTestId('assistant-ledger-detail-toggle')).toBeInTheDocument();
    // 切回对话
    fireEvent.click(screen.getByTestId('assistant-shell-tab-chat'));
    await waitFor(() => expect(screen.queryByTestId('assistant-ledger-empty')).toBeNull());
  });

  it('头部工具来自共享目录：顺序由目录决定，提示文案逐项来自目录', () => {
    renderPanel();
    const ids = renderedToolIds();
    // 渲染出来的就是「目录顺序 ∩ 本面板声明的工具」，面板无权插队或自造顺序
    expect(ids).toEqual(ASSISTANT_HEADER_TOOL_ORDER.filter((id) => ids.includes(id)));
    expect(ids.length).toBeGreaterThan(0);
    ids.forEach((id) => {
      expect(ASSISTANT_HEADER_TOOLS[id]).toBeTruthy();
      // 悬停提示是目录里的那一句，不是面板自己写的
      expect(toolButton(id).getAttribute('data-tooltip')).toBe(ASSISTANT_HEADER_TOOLS[id].tooltip);
    });
  });

  it('记忆胶囊可开：读的是全局那份记忆 ⇒ 条目真的渲染（T-409 契约变化）', async () => {
    renderPanel();
    // 触发按钮已并入共享目录（data-tool=memory），不再是老的 memory-capsule-trigger
    fireEvent.click(toolButton('memory'));
    const drawer = screen.getByTestId('memory-capsule-drawer');
    // 契约变化：以前这里断言「没有记忆 + 尚未接入跨会话记忆库」——那是在给「没接线」找借口。
    // T-409 起本面板与全局/创作面板读同一张表（/api/ai/memory/list，30 条），所以条目必须出现。
    await waitFor(() => expect(screen.getByTestId('memory-capsule-body')).toBeInTheDocument());
    expect(screen.getByTestId('memory-item-0')).toHaveTextContent(MEMORY_FIXTURE[0].content);
    expect(screen.getByTestId('memory-item-1')).toHaveTextContent(MEMORY_FIXTURE[1].content);
    expect(drawer).not.toHaveTextContent('尚未接入跨会话记忆库');
    expect(screen.queryByTestId('memory-capsule-empty')).toBeNull();
  });

  it('搜索：点目录里的搜索工具 → 输入关键词 → 命中计数真实（种子消息 1 条命中）', () => {
    renderPanel();
    fireEvent.click(toolButton('search'));
    const input = screen.getByTestId('message-search-input');
    fireEvent.change(input, { target: { value: '硬约束' } });
    expect(screen.getByTestId('message-search-count')).toHaveTextContent('1/1');
    // 只渲染命中消息
    expect(screen.getByText(/建议先定一条硬约束/)).toBeInTheDocument();
    expect(screen.queryByText(/这个世界的力量体系怎么设计/)).toBeNull();
  });

  it('导出：有消息时可用，点下去真的产出 markdown 文件（handler 被触发）', async () => {
    const created: Blob[] = [];
    const createObjectURL = vi.fn((blob: Blob) => {
      created.push(blob);
      return 'blob:t216';
    });
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    renderPanel();
    const btn = toolButton('export');
    expect(btn).toBeEnabled();
    fireEvent.click(btn);

    // 面板接的 handler 真的跑了：Blob + 下载链接 + 文件名
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(anchorClick).toHaveBeenCalledTimes(1);
    const anchor = anchorClick.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toMatch(/\.md$/);
    expect(await created[0].text()).toContain('硬约束');

    anchorClick.mockRestore();
  });

  it('上下文计量挂在 footerMeta 插槽上', () => {
    renderPanel();
    const footer = screen.getByTestId('assistant-shell-footer-meta');
    expect(footer).toContainElement(screen.getByTestId('context-meter'));
    expect(screen.getByTestId('budget-bar')).toBeInTheDocument();
  });
});
