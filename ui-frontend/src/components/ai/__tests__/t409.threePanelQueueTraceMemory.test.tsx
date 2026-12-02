// @vitest-environment jsdom
/**
 * T-409 —— 用户点名的三件「好像只有全局 AI 有」的能力，收尾钉死：**消息排队 / 轨迹 / 记忆胶囊**。
 *
 * 用户硬规则原话：「三个 AI 面板（全局/孵化/创作）共有功能必须三处同步；仅某面板独有的功能只改自己」。
 * 本文件就是这条规则的闸门，四段逐条真跑（不靠「源码看着像」）：
 *   a. 排队：三处各自构造「生成中再发」⇒ 入队可见、可取消（参数化 3 例）；
 *   b. 轨迹：三处同一个共享件 —— 源码只有一份实现 + 运行时同一个 testid（含 T-405 的时间线/表格切换）；
 *   c. 记忆胶囊：三处都渲染入口、点开读的是同一份全局记忆（同一个桩数据），抽屉里能删；
 *   d. panelCapabilities：排队/轨迹/记忆**没有任何豁免**；剩下每条豁免都必须写理由 + 卡号。
 *
 * 判定口径（详见 docs/T-409-三面板能力对照.md）：
 *   · 排队 —— 三处都有长对话，「生成中再发」是常态 ⇒ 同步；
 *   · 轨迹 —— 三处都是长对话，都要能看时间线与表格（T-405）⇒ 同步，且**不许各写一份**；
 *   · 记忆 —— 记忆在后端只有一份（/api/ai/memory/*），三处看到的必须是同一批 ⇒ 同步。
 * 与本清单里唯一「不同步且成立」的能力是附件（attach）：两个面板的发送通道都没有附件入参，
 * 按「能用的才展示」不放大按钮 —— 那一条留在 panelCapabilities 的 exempt 里，理由带卡号。
 */
import { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

/* ============ 桩：记忆后端（三处读的必须是同一份）+ 全局面板的流式通道 ============ */
const H = vi.hoisted(() => {
  const fixture = [
    { id: 'mem-1', content: '主角怕水，小时候落过河', role: 'user', tags: ['人物'], importance: 0.8 },
    { id: 'mem-2', content: '世界观：灵气复苏第三年', role: 'assistant', tags: ['设定'], importance: 0.7 },
  ];
  return {
    fixture,
    list: vi.fn(async () => ({ data: fixture })),
    search: vi.fn(async () => ({ data: fixture })),
    remove: vi.fn(async () => ({ data: { ok: true } })),
    clear: vi.fn(async () => ({ data: { ok: true } })),
    stats: vi.fn(async () => ({ data: { total_episodes: fixture.length } })),
    chatStream: vi.fn(() => new Promise(() => {})),
  };
});

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    default: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
    aiClient: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
    zhErr: (e: unknown) => String(e),
  };
});
vi.mock('@/api/ai', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    memoryApi: {
      list: H.list,
      search: H.search,
      remove: H.remove,
      clear: H.clear,
      stats: H.stats,
    },
    /* 全局面板发一条消息就走这里。永不 resolve ⇒ 面板停在「生成中」，
       这正是 a 段要构造的「生成中再发」。 */
    aiChatStream: H.chatStream,
  };
});
vi.mock('@/api/incubate', () => ({
  // 同上：孵化面板发出去的那一轮不回来，面板就一直是 busy
  runAssistantChat: vi.fn(() => new Promise(() => {})),
  // P1-7 修正（存量红，同 t375）：223ad3f 起孵化发送走流式通道，mock 一直缺这个导出
  runAssistantChatStream: vi.fn(() => new Promise(() => {})),
  runAssistant: vi.fn(async () => null),
}));
vi.mock('@/components/ContextBudgetBar', () => ({
  default: () => <div data-testid="budget-bar" />,
  formatDurationCn: (ms: number) => String(ms),
}));

import AIChatPanel from '@/views/editor/AIChatPanel';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import GlobalAIAssistant from '@/components/GlobalAIAssistant';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useTraceStore, type TraceEvent } from '@/stores/useTraceStore';
import {
  AI_PANEL_CAPABILITIES,
  capabilityExemption,
} from '@/components/ai/panelCapabilities';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GLOBAL_REL = 'components/GlobalAIAssistant.tsx';
const INCUBATION_REL = 'components/incubation/AICopilotPanel.tsx';
const CREATIVE_REL = 'views/editor/AIChatPanel.tsx';
const GLOBAL_SRC = readSrc(GLOBAL_REL);
const INCUBATION_SRC = readSrc(INCUBATION_REL);
const CREATIVE_SRC = readSrc(CREATIVE_REL);
const TRACE_ENTRY_SRC = readSrc('components/ai/TracePanel.tsx');
const TRACE_IMPL_SRC = readSrc('components/TracePanel.tsx');
const MEMORY_ENTRY_SRC = readSrc('components/ai/MemoryCapsuleEntry.tsx');

const project = () =>
  ({
    project_id: 'ip_t409',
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
  }) as unknown as IncubationProject;

const autoSave = () =>
  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as ReturnType<
    typeof useAutoSaveIncubation
  >;

const THEME = {
  bg: 'var(--ds-bg)',
  cardBg: 'var(--ds-surface)',
  border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  accent: 'var(--ds-accent)',
  accentHover: 'var(--ds-accent-hover)',
};

const creativeSend = vi.fn(async () => {});
/** 创作面板的输入是受控 props（父级 ChapterEditor 持有）；aiLoading 直接决定「生成中」 */
const CreativeHarness = ({ busy = false }: { busy?: boolean }) => {
  const [draft, setDraft] = useState('');
  return (
    <AIChatPanel
      theme={THEME as any}
      isDark={false}
      selectedModel="m1"
      setSelectedModel={() => {}}
      models={[{ id: 'm1', name: '测试模型', model: 'test-model', provider: 'local' } as any]}
      handleModelChange={() => {}}
      connectionStatus="success"
      connectionMessage="已连接"
      modelConfigOpen={false}
      setModelConfigOpen={() => {}}
      aiMessages={[]}
      setAiMessages={(() => {}) as any}
      aiInput={draft}
      setAiInput={setDraft as any}
      aiLoading={busy}
      handleSendMessage={creativeSend}
      onStopStreaming={() => {}}
      handleClearChatHistory={async () => {}}
      navigate={() => {}}
      referenceNovelIds={[]}
      setReferenceNovelIds={() => {}}
      webSearchMode="off"
      setWebSearchMode={() => {}}
      authorRulesMode="on"
      setAuthorRulesMode={() => {}}
    />
  );
};

const PANELS = [
  {
    id: 'global' as const,
    label: '全局面板',
    src: GLOBAL_SRC,
    rel: GLOBAL_REL,
    inputTestId: 'global-input',
    sendTestId: 'global-send',
    traceTabTestId: 'assistant-shell-tab-trace',
    /** 头部那颗记忆按钮：全局/创作走 MemoryCapsuleTrigger */
    memoryTrigger: '[data-testid="memory-capsule-trigger"]',
    mount: () => {
      useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
      useGlobalAIAssistantStore.getState().setOpen(true);
      return render(
        <MemoryRouter>
          <App>
            <GlobalAIAssistant />
          </App>
        </MemoryRouter>,
      );
    },
  },
  {
    id: 'incubation' as const,
    label: '孵化面板',
    src: INCUBATION_SRC,
    rel: INCUBATION_REL,
    inputTestId: 'incubation-input',
    sendTestId: 'incubation-send',
    traceTabTestId: 'assistant-shell-tab-trace',
    /* 孵化面板的头部图标行是共享目录（AssistantHeaderTools，T-216 就并进去了），
       记忆那颗按钮的身份标记是 data-tool="memory" + data-ai-capability="memory"，
       图标仍来自 MemoryCapsuleIcon；点开之后的抽屉/列表/数据与另两处同一份。 */
    memoryTrigger: '[data-tool="memory"]',
    mount: () => {
      useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
      return render(
        <MemoryRouter>
          <App>
            <AICopilotPanel project={project()} isDark autoSave={autoSave()} />
          </App>
        </MemoryRouter>,
      );
    },
  },
  {
    id: 'creative' as const,
    label: '创作面板',
    src: CREATIVE_SRC,
    rel: CREATIVE_REL,
    inputTestId: 'creation-input',
    sendTestId: 'creation-send',
    traceTabTestId: 'creation-view-tab-trace',
    memoryTrigger: '[data-testid="memory-capsule-trigger"]',
    mount: () =>
      render(
        <MemoryRouter>
          <App>
            <CreativeHarness busy />
          </App>
        </MemoryRouter>,
      ),
  },
] as const;

const inputEl = (id: string) => document.body.querySelector('[data-testid="' + id + '"]') as HTMLTextAreaElement | null;
const queuePanel = () => document.body.querySelector('[data-testid="message-queue-panel"]') as HTMLElement | null;
const queueText = (i = 0) =>
  document.body.querySelector('[data-testid="message-queue-text-' + i + '"]')?.textContent ?? '';

const makeEvent = (seq: number, overrides: Partial<TraceEvent> = {}): TraceEvent => {
  const started = 1000 + seq;
  return {
    trace_id: 'trace-t409',
    request_id: 'request-t409-123456',
    generation_id: 'gen-1',
    event_id: 'evt-' + seq,
    seq,
    timestamp: started,
    event_type: 'REQUEST_RECEIVED',
    stage: 'request',
    status: 'COMPLETED',
    summary: '请求已接收',
    metadata: { source: 'test' },
    started_at: started,
    completed_at: started + 0.2,
    duration_ms: 200,
    attempt: 1,
    ...overrides,
  } as TraceEvent;
};

const seedTrace = () => {
  useTraceStore.setState({
    traceFilter: '',
    activeTrace: {
      id: 'trace',
      request_id: 'request-t409-123456',
      generation_id: 'gen-1',
      trace_id: 'trace-t409',
      events: [makeEvent(1), makeEvent(2, { event_type: 'PLAN_GENERATED', stage: 'thinking', summary: '生成推演计划' })],
      createdAt: Date.now(),
      updatedAt: Date.now(),
      isActive: true,
    },
  } as any);
};

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  useTraceStore.setState({ activeTrace: null, traceFilter: '' } as any);
  // 全局面板发消息前的模型守卫：给一个「就绪」的本地模型，否则 sendMessage 直接早退
  useSettingsStore.setState({
    models: [{ id: 'm1', name: '测试模型', model: 'test-model', provider: 'local' } as any],
    currentModelId: 'm1',
  } as any);
  H.list.mockImplementation(async () => ({ data: H.fixture }));
  H.search.mockImplementation(async () => ({ data: H.fixture }));
  H.remove.mockImplementation(async () => ({ data: { ok: true } }));
  H.chatStream.mockImplementation(() => new Promise(() => {}));
});
afterEach(async () => {
  cleanup();
  localStorage.clear();
  document.body.innerHTML = '';
  await new Promise((r) => setTimeout(r, 0));
});

/** 把「生成中」造出来：全局与孵化靠一轮不回来的真实发送，创作靠 aiLoading（父级本来就这么传） */
async function startBusy(panel: (typeof PANELS)[number]) {
  if (panel.id === 'creative') return; // CreativeHarness 已 busy
  const input = inputEl(panel.inputTestId)!;
  fireEvent.change(input, { target: { value: '第一句：先发一条' } });
  fireEvent.click(document.body.querySelector('[data-testid="' + panel.sendTestId + '"]') as HTMLElement);
  if (panel.id === 'global') {
    await waitFor(() => expect(H.chatStream).toHaveBeenCalled());
  } else {
    const incubate: any = await import('@/api/incubate');
    // P1-7 修正：真实通道是流式（223ad3f 起），断言跟随它
    await waitFor(() => expect(incubate.runAssistantChatStream).toHaveBeenCalled());
  }
  // busy 已由真实发送落地：再等一拍让 React 提交这次 setState
  await waitFor(() => expect(inputEl(panel.inputTestId)!.value).toBe(''));
}

/* ============ a) 排队：三处都能「生成中再发」⇒ 入队可见、可取消 ============ */

describe('a) 排队（参数化 3 例）：生成中再发 ⇒ 入队可见，点删除即取消', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：入队一条 → 队列区出现这条 → 删除后队列区消失',
    async (_id, panel) => {
      panel.mount();
      await startBusy(panel);

      const input = inputEl(panel.inputTestId)!;
      fireEvent.change(input, { target: { value: '排队这一句' } });
      fireEvent.keyDown(input, { key: 'Enter' });

      await waitFor(() => expect(queuePanel()).not.toBeNull());
      expect(queueText()).toContain('排队这一句');
      // 入队后草稿被清空（不然用户以为没发出去）
      expect(inputEl(panel.inputTestId)!.value).toBe('');

      fireEvent.click(document.body.querySelector('[data-testid="message-queue-delete-0"]') as HTMLElement);
      await waitFor(() => expect(queuePanel()).toBeNull());
    },
  );

  it('共享件是唯一实现：排队 DOM 标记只画在 GlobalAIAssistant.queue 里，三处面板都不手写', () => {
    const queueImpl = stripComments(readSrc('components/GlobalAIAssistant.queue.tsx'));
    expect(queueImpl.split('data-ai-capability="queue"').length - 1).toBe(1);
    for (const src of [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      expect(code).not.toContain('data-ai-capability="queue"');
      expect(code).toContain('MessageQueuePanel');
      expect(code).toContain('onEnqueue');
    }
  });
});

/* ============ b) 轨迹：同一个组件（源码 + 运行时 testid） ============ */

describe('b) 轨迹：三处用同一份实现，运行时同一 testid（含 T-405 时间线/表格）', () => {
  it('源码：入口只有一份（components/ai/TracePanel 只是转出），面板里没有各自的轨迹实现', () => {
    // 共享入口本身不画 UI：只有 export 语句
    expect(TRACE_ENTRY_SRC).toContain('AssistantTrajectoryView as TracePanel');
    expect(TRACE_ENTRY_SRC).not.toContain('data-testid');
    // 轨迹 UI（含 T-405 的表格）只有 components/TracePanel.tsx 一份
    expect(TRACE_IMPL_SRC).toContain('data-testid="trace-table"');
    expect(TRACE_IMPL_SRC).toContain('data-testid={`trace-view-${mode}`}');
    for (const src of [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      expect(code).not.toContain('trace-table');
      expect(code).not.toContain('data-ai-capability="trace"');
    }
    // 三处都从共享入口取（全局面板走 AssistantTrajectory —— 它就是 TracePanel 的实现体）
    const specs = [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC].map((src) =>
      [...stripComments(src).matchAll(/from\s+['"]([^'"]*ai\/(?:TracePanel|AssistantTrajectory))['"]/g)].map((m) => m[1]),
    );
    for (const list of specs) expect(list.length).toBeGreaterThan(0);
  });

  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：点轨迹 → assistant-trajectory-view / data-ai-capability=trace 都在（默认是会记账本），详细日志里切表格能出 trace-table',
    async (_id, panel) => {
      seedTrace();
      panel.mount();

      const tab = document.body.querySelector('[data-testid="' + panel.traceTabTestId + '"]') as HTMLElement;
      expect(tab, panel.label + ' 没有轨迹入口').not.toBeNull();
      fireEvent.click(tab);

      await waitFor(() =>
        expect(document.body.querySelector('[data-testid="assistant-trajectory-view"]')).not.toBeNull(),
      );
      expect(document.body.querySelector('[data-ai-capability="trace"]')).not.toBeNull();
      // T-442：轨迹页签的默认视图是**会话账本**；业务审计台账在页头「详细日志」二级入口后面
      await waitFor(() =>
        expect(document.body.querySelector('[data-testid="assistant-ledger"]')).not.toBeNull(),
      );
      const detailToggle = document.body.querySelector(
        '[data-testid="assistant-ledger-detail-toggle"]',
      ) as HTMLElement;
      expect(detailToggle).not.toBeNull();
      fireEvent.click(detailToggle);
      await waitFor(() =>
        expect(document.body.querySelector('[data-testid="assistant-ledger-detail-pane"]')).not.toBeNull(),
      );
      // T-405 的两种视图切换也在（三处同一份组件，所以这一条对三处都成立）
      await waitFor(() =>
        expect(document.body.querySelector('[data-testid="trace-view-timeline"]')).not.toBeNull(),
      );
      const tableToggle = document.body.querySelector('[data-testid="trace-view-table"]') as HTMLElement;
      expect(tableToggle).not.toBeNull();

      fireEvent.click(tableToggle);
      await waitFor(() => expect(document.body.querySelector('[data-testid="trace-table"]')).not.toBeNull());
    },
  );
});

/* ============ c) 记忆胶囊：三处都渲染、都读同一份全局记忆、都能删 ============ */

describe('c) 记忆胶囊（参数化 3 例）：三处都渲染入口，点开是同一份记忆', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：点记忆胶囊 → 走 /ai/memory/list(30) → 桩数据里的两条都出现',
    async (_id, panel) => {
      panel.mount();

      const trigger = document.body.querySelector(panel.memoryTrigger) as HTMLElement;
      expect(trigger, panel.label + ' 头部没有记忆胶囊入口').not.toBeNull();
      expect(trigger.getAttribute('data-ai-capability')).toBe('memory');

      fireEvent.click(trigger);
      await waitFor(() => expect(H.list).toHaveBeenCalled());
      // 同一个端点、同一个条数 ⇒ 三处看到的是同一批
      expect(H.list).toHaveBeenCalledWith(30);

      await waitFor(() => {
        const text = document.body.textContent || '';
        expect(text).toContain(H.fixture[0].content);
        expect(text).toContain(H.fixture[1].content);
      });
    },
  );

  it.each(PANELS.slice(1).map((p) => [p.id, p] as const))(
    '%s：抽屉里能删——点删除走 memoryApi.remove，条目当场消失',
    async (_id, panel) => {
      panel.mount();
      fireEvent.click(document.body.querySelector(panel.memoryTrigger) as HTMLElement);
      await waitFor(() =>
        expect(document.body.querySelector('[data-testid="memory-item-0"]')).not.toBeNull(),
      );
      const rows = () => document.body.querySelectorAll('[data-testid^="memory-item-"]:not([data-testid^="memory-item-delete-"])');
      expect(rows().length).toBe(H.fixture.length);

      fireEvent.click(document.body.querySelector('[data-testid="memory-item-delete-0"]') as HTMLElement);
      await waitFor(() => expect(H.remove).toHaveBeenCalledWith(H.fixture[0].id));
      await waitFor(() => expect(rows().length).toBe(H.fixture.length - 1));
    },
  );

  it('源码：孵化与创作共用同一份「数据 + 列表」实现（不再各写一份 fetch）', () => {
    for (const src of [INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      expect(code).toContain('useMemoryCapsule');
      expect(code).toContain('<MemoryCapsuleBody');
      expect(code).not.toContain('memoryApi');
    }
    // 端点与条数只在共享件里写一次
    expect(MEMORY_ENTRY_SRC).toContain('memoryApi.list(MEMORY_CAPSULE_PAGE_SIZE)');
    expect(MEMORY_ENTRY_SRC).toContain('memoryApi.search(q, MEMORY_CAPSULE_PAGE_SIZE)');
    expect(MEMORY_ENTRY_SRC).toContain('MEMORY_CAPSULE_PAGE_SIZE = 30');
    // 孵化面板以前写死「没有记忆 / 尚未接入记忆库」——那句谎话必须消失
    expect(INCUBATION_SRC).not.toContain('尚未接入跨会话记忆库');
    expect(stripComments(INCUBATION_SRC)).not.toContain('count={0}');
    // 全局面板删除走同一个 API（它自带更丰富的弹层，断言口径是「同源」而不是「同一段 JSX」）
    expect(GLOBAL_SRC).toContain('memoryApi.remove');
    expect(GLOBAL_SRC).toContain('memoryApi.list(30)');
  });
});

/* ============ d) panelCapabilities：三条已无豁免；剩下的每条都要理由 + 卡号 ============ */

describe('d) panelCapabilities 的豁免清单', () => {
  it('排队 / 轨迹 / 记忆：三项三处都已同步 ⇒ 一条豁免都不许留', () => {
    for (const key of ['queue', 'trace', 'memory']) {
      const spec = AI_PANEL_CAPABILITIES.find((s) => s.key === key);
      expect(spec, key + ' 不在清单里').toBeTruthy();
      for (const panel of PANELS) {
        expect(capabilityExemption(spec!, panel.id), panel.label + ' 的「' + key + '」还挂着豁免').toBeNull();
      }
    }
  });

  it('剩下的每条豁免都写了理由 + 卡号（豁免不许变成永久不修）', () => {
    const seen: string[] = [];
    for (const spec of AI_PANEL_CAPABILITIES) {
      for (const panel of PANELS) {
        const why = capabilityExemption(spec, panel.id);
        if (why === null) continue;
        seen.push(spec.key + '/' + panel.id);
        expect(why.length, spec.key + ' 对 ' + panel.id + ' 的豁免没写原因').toBeGreaterThan(20);
        expect(/T-\d+/.test(why), spec.key + ' 对 ' + panel.id + ' 的豁免没有卡号：' + why).toBe(true);
      }
    }
    // 现状：只剩附件的两条（孵化 / 创作），别的能力都已同步
    expect(seen.sort()).toEqual(['attach/creative', 'attach/incubation']);
  });

  it('附件的「不同步」有事实依据：两个面板的输入卡里确实没有附件能力，而不是漏了', () => {
    for (const panel of PANELS.slice(1)) {
      panel.mount();
      const card = document.body.querySelector('[data-ai-capability="composer"]');
      expect(card).not.toBeNull();
      expect(
        card!.querySelector('[data-ai-capability="attach"]'),
        panel.label + ' 出现了附件按钮，但它的发送通道收不了附件',
      ).toBeNull();
      cleanup();
      document.body.innerHTML = '';
    }
  });
});
