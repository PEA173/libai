// @vitest-environment jsdom
/**
 * T-398 · C-1：全局面板的**消息渲染**改用共享 MessageSteps（三处步骤卡同一份实现）。
 *
 * 为什么有这个文件：panelCapabilities 里 steps 一直挂着 exempt.global ——
 * 「全局面板的步骤是自绘的」。豁免是真话，但也是「三处步骤卡长得不一样」的机制性原因：
 * 孵化/创作走共享件，全局自己拼 ThinkingBlock + ExecutionProcessBlock / MessageTimelineBlock。
 * T-375 把「豁免必须有对应待办卡」写进纪律（卡号 C-1，docs/改造执行方案.md §27.41），
 * 本文件就是 C-1 的收口闸门。断言口径（每条都真跑）：
 *
 *   a. 全局面板渲染步骤卡用的就是 MessageSteps（源码 + 运行时：三面板同一 testid 结构）；
 *   b. 三面板步骤卡 DOM 结构一致：同一份数据 ⇒ 逐层骨架严格相等（含
 *      assistant-step / assistant-step-thinking / assistant-step-tool 的出现层级）；
 *   c. 全局既有能力逐条保住（每条一个断言）：思考默认折叠 / 失败默认展开 / 退出码胶囊 /
 *      实时三阶段秒数 / 轮级用时 / 本轮 N 步失败 / 步骤整体折叠；
 *   d. panelCapabilities 的 exempt.global 已删除，且 t375.threePanelParity 全绿。
 */
import { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    default: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
    aiClient: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
    zhErr: (e: unknown) => String(e),
  };
});
// 孵化面板的步骤卡只在「正在推演」时出现：让通道悬着不返回，占位块就一直在
vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(() => new Promise(() => {})),
  // P1-9 顺手修（存量红，同 t375/t409）：223ad3f 起孵化发送走流式通道，mock 缺这个导出
  // 会在发送路径抛 unhandled rejection 污染测试运行
  runAssistantChatStream: vi.fn(() => new Promise(() => {})),
  runAssistant: vi.fn(),
}));
vi.mock('@/components/ContextBudgetBar', () => ({
  default: () => <div data-testid="budget-bar" />,
  formatDurationCn: (ms: number) => String(ms),
}));

import AIChatPanel from '@/views/editor/AIChatPanel';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import GlobalAIAssistant from '@/components/GlobalAIAssistant';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import {
  SESSIONS_KEY,
  CURRENT_SESSION_KEY,
  type ChatSession,
  type Message,
} from '@/components/GlobalAIAssistant.types';
import { MessageSteps, MESSAGE_STEPS_TESTID } from '@/components/ai/MessageSteps';
import {
  AI_PANEL_CAPABILITIES,
  capabilityExemption,
  requiredCapabilities,
} from '@/components/ai/panelCapabilities';
import type { MessageTimelineItem } from '@/api/ai';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import {
  SKILL_PANEL_OPEN_EVENT,
  type SkillPanelOpenDetail,
} from '@/components/skill/skillPanelEvents';

if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
// 创作面板里的 antd 组件要 matchMedia（jsdom 没有）
if (typeof window !== 'undefined' && !(window as any).matchMedia) {
  (window as any).matchMedia = (q: string) => ({
    matches: false,
    media: q,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
}

/** 仓库前端根 src/（本文件在 src/components/ai/__tests__/） */
const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GLOBAL_REL = 'components/GlobalAIAssistant.tsx';
const GLOBAL_SRC = readSrc(GLOBAL_REL);
const INCUBATION_SRC = readSrc('components/incubation/AICopilotPanel.tsx');
const CREATIVE_SRC = readSrc('views/editor/AIChatPanel.tsx');

const NOW = '2026-11-03T10:00:00.000Z';

/* ============ 夹具：同一份步骤数据喂给三个面板 ============ */

/** 思考一步 + 工具一步 + 正文（全部成功） */
const okTimeline = (): MessageTimelineItem[] => [
  { kind: 'thinking', text: '先看结构，再决定改哪里。' },
  {
    kind: 'tool',
    call: {
      id: 'call-1',
      name: 'lzh_read',
      status: 'success',
      arguments: { path: 'src/a.ts' },
      result: 'export const a = 1;',
      duration_ms: 1200,
      kind: 'tool',
      summary: '读取 src/a.ts',
    },
  },
  { kind: 'text', text: '改好了。' },
];

/** 一步失败（退出码 2），用于「失败摆在面上」与轮级计数 */
const failedTimeline = (): MessageTimelineItem[] => [
  {
    kind: 'tool',
    call: {
      id: 'call-2',
      name: 'lzh_bash',
      status: 'error',
      arguments: { cmd: 'npm test' },
      error: 'Command failed: exit code 2',
      result: '未执行：写入服务暂时不可用，请稍后再试',
      duration_ms: 800,
      kind: 'tool',
    },
  },
  { kind: 'text', text: '这一步没跑通。' },
];

const assistantMsg = (over: Partial<Message>): Message =>
  ({ id: 'm1', role: 'assistant', content: '', timestamp: NOW, status: 'done', ...over }) as Message;

const userMsg = (content: string): Message =>
  ({ id: 'm0', role: 'user', content, timestamp: NOW, status: 'done' }) as Message;

/** 全局面板的会话来自 localStorage（loadSessions）—— 夹具就从这里进 */
const seedGlobalSession = (messages: Message[]) => {
  const session: ChatSession = {
    id: 't398-session',
    title: 'T-398',
    messages,
    createdAt: NOW,
    updatedAt: NOW,
  };
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([session]));
  localStorage.setItem(CURRENT_SESSION_KEY, session.id);
};

const autoSave = () =>
  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as ReturnType<
    typeof useAutoSaveIncubation
  >;

const project = () =>
  ({
    project_id: 'ip_t398',
    current_stage: 'world',
    blueprint: { channel: 'male', category: '都市高武', title: '测试项目' },
    stage_contents: { world: { fields: { cognition: '单一变量推演' } } },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    stage_progress: {},
    source_processing_status: {},
    selected_sources: [],
    created_at: NOW,
    updated_at: NOW,
  }) as unknown as IncubationProject;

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

const CreativeHarness = ({ messages }: { messages: any[] }) => {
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
      aiMessages={messages as any}
      setAiMessages={(() => {}) as any}
      aiInput={draft}
      setAiInput={setDraft as any}
      aiLoading={false}
      handleSendMessage={async () => {}}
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

/** 全局面板：真挂载（portal 到 body），会话从 localStorage 恢复 */
const mountGlobal = (messages: Message[]) => {
  seedGlobalSession(messages);
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
  useGlobalAIAssistantStore.getState().setOpen(true);
  return render(
    <MemoryRouter>
      <App>
        <GlobalAIAssistant />
      </App>
    </MemoryRouter>,
  );
};

const mountCreative = (messages: Message[]) =>
  render(
    <MemoryRouter>
      <App>
        <CreativeHarness messages={messages} />
      </App>
    </MemoryRouter>,
  );

/** 孵化面板：挂载后按回车把「正在推演」块叫出来（通道悬着不返回） */
const mountIncubationThinking = async () => {
  // 面板收起时整块不渲染；该用例只验证消息步骤，先明确展开，避免把入口状态误当成消息缺陷。
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
  const r = render(
    <MemoryRouter>
      <App>
        <AICopilotPanel project={project()} isDark autoSave={autoSave()} />
      </App>
    </MemoryRouter>,
  );
  const input = document.body.querySelector('[data-testid="incubation-input"]') as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '帮我推演这一阶段' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() =>
    expect(document.body.querySelector('[data-testid="' + MESSAGE_STEPS_TESTID + '"]')).not.toBeNull(),
  );
  return r;
};

/* ============ 骨架采集：只看共享件写出来的东西 ============ */

/** 参与比对的属性（都是**渲染结构**语义，不含用户数据） */
const SKELETON_ATTRS = [
  'data-ai-capability',
  'data-mode',
  'data-step-kind',
  'data-step-status',
  'data-stage',
  'data-failed-steps',
  'data-step-count',
];

/**
 * 骨架：'层级|标签|testid|属性'。
 * 层级只数**带 testid 的祖先**（共享件内部的无标记包装 div 不算一层）——
 * 否则「同一张卡外面多包一层 div」这种纯样式差异也会被当成结构不同。
 */
function skeleton(root: HTMLElement): string[] {
  const out: string[] = [];
  const walk = (el: HTMLElement, depth: number) => {
    const tid = el.getAttribute('data-testid');
    if (tid) {
      const attrs = SKELETON_ATTRS.map((a) => {
        const v = el.getAttribute(a);
        return v === null ? '' : a.slice('data-'.length) + '=' + v;
      })
        .filter(Boolean)
        .join(',');
      out.push(depth + '|' + el.tagName.toLowerCase() + '|' + tid + (attrs ? '|' + attrs : ''));
    }
    const next = tid ? depth + 1 : depth;
    Array.from(el.children).forEach((c) => walk(c as HTMLElement, next));
  };
  walk(root, 0);
  return out;
}

const normalizeText = (t: string | null) => (t || '').replace(/\s+/g, ' ').trim();

interface Captured {
  count: number;
  capability: string | null;
  mode: string | null;
  nested: number;
  skeleton: string[];
  text: string;
}

/** 把当前 DOM 里的步骤卡采样成纯数据（采样后就能 cleanup 去渲染参照物） */
function captureSteps(): Captured {
  const roots = Array.from(
    document.body.querySelectorAll<HTMLElement>('[data-testid="' + MESSAGE_STEPS_TESTID + '"]'),
  );
  const root = roots[0];
  if (!root) {
    return { count: 0, capability: null, mode: null, nested: 0, skeleton: [], text: '' };
  }
  return {
    count: roots.length,
    capability: root.getAttribute('data-ai-capability'),
    mode: root.getAttribute('data-mode'),
    nested: root.querySelectorAll('[data-testid="' + MESSAGE_STEPS_TESTID + '"]').length,
    skeleton: skeleton(root),
    text: normalizeText(root.textContent),
  };
}

const reset = () => {
  cleanup();
  document.body.innerHTML = '';
};

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});
afterEach(() => {
  reset();
  localStorage.clear();
});

/* ============ a) 全局面板的步骤卡 = 共享 MessageSteps（源码 + 运行时） ============ */

describe('a) 全局面板的步骤卡用共享 MessageSteps（源码断言）', () => {
  it('全局面板 import 并使用 MessageSteps，三份自绘渲染全部消失', () => {
    const g = stripComments(GLOBAL_SRC);
    expect(/from\s+'\.\/ai\/MessageSteps'/.test(g)).toBe(true);
    expect(g).toContain('<MessageSteps');
    for (const tag of ['<ThinkingBlock', '<ExecutionProcessBlock', '<MessageTimelineBlock']) {
      expect(g, tag + ' 仍留在全局面板里（步骤卡会再次分叉）').not.toContain(tag);
    }
    expect(g).not.toContain('data-testid="' + MESSAGE_STEPS_TESTID + '"');
    expect(g).toContain('renderMessageContent');
    expect(g).toContain('WebSearchResultsBlock');
  });

  it('孵化/创作照旧接共享件（三处同一入口，没有第二份实现）', () => {
    for (const src of [INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      expect(/from\s+'[^']*\/MessageSteps'/.test(code)).toBe(true);
      expect(code).toContain('<MessageSteps');
      expect(code).not.toContain('data-testid="' + MESSAGE_STEPS_TESTID + '"');
    }
    const stepsSrc = readSrc('components/ai/MessageSteps.tsx');
    expect(stepsSrc.split('data-testid={MESSAGE_STEPS_TESTID}').length - 1).toBe(2);
    expect(stepsSrc.split('data-testid="' + MESSAGE_STEPS_TESTID + '"').length - 1).toBe(0);
  });
});

describe('a2) 运行时：三面板（参数化 3 例）都只有一块共享步骤卡容器', () => {
  const CASES = [
    {
      id: 'global' as const,
      label: '全局面板',
      ready: async () => {
        mountGlobal([userMsg('改一下这一章'), assistantMsg({ id: 'm1', timeline: okTimeline() })]);
      },
    },
    {
      id: 'incubation' as const,
      label: '孵化面板',
      ready: async () => {
        await mountIncubationThinking();
      },
    },
    {
      id: 'creative' as const,
      label: '创作面板',
      ready: async () => {
        mountCreative([userMsg('改一下这一章'), assistantMsg({ id: 'm1', timeline: okTimeline() })]);
      },
    },
  ];

  it.each(CASES.map((c) => [c.id, c] as const))(
    '%s：步骤卡容器 = ai-message-steps，data-ai-capability = steps，没有嵌套容器',
    async (_id, c) => {
      await c.ready();
      const s = captureSteps();
      expect(s.count, c.label + ' 里步骤卡容器数量不是 1').toBe(1);
      expect(s.capability).toBe('steps');
      expect(['timeline', 'steps']).toContain(s.mode);
      expect(s.nested, c.label + ' 里出现了嵌套的步骤卡容器').toBe(0);
      expect(s.skeleton[0].startsWith('0|div|' + MESSAGE_STEPS_TESTID)).toBe(true);
    },
  );
});

/* ============ b) 三处 DOM 结构一致 ============ */

describe('b) 同一份数据 ⇒ 步骤卡骨架逐层相同（参照物 = 共享件自己）', () => {
  /** 共享件按同样的 props 渲染出来的参照骨架：「一致」以它为准，不以某一面板为准 */
  const reference = (props: Parameters<typeof MessageSteps>[0]) => {
    render(<MessageSteps {...props} />);
    const captured = captureSteps();
    reset();
    return captured;
  };

  it('timeline 模式：全局 === 创作 === 共享件参照（逐层 testid + data-* 属性）', () => {
    const fixture = assistantMsg({ id: 'm1', timeline: okTimeline() });

    mountGlobal([userMsg('改一下这一章'), fixture]);
    const global = captureSteps();
    reset();

    mountCreative([userMsg('改一下这一章'), fixture]);
    const creative = captureSteps();
    reset();

    const ref = reference({ isDark: false, timeline: okTimeline() });

    expect(global.mode).toBe('timeline');
    expect(creative.mode).toBe('timeline');
    expect(global.skeleton).toEqual(ref.skeleton);
    expect(creative.skeleton).toEqual(ref.skeleton);
    expect(creative.text).toBe(global.text);
  });

  it('steps 模式（旧消息无 timeline）：全局 === 创作 === 共享件参照', () => {
    const thinking = '先看结构，再决定改哪里。';
    const toolCalls = [
      {
        id: 'call-1',
        name: 'lzh_read',
        status: 'success' as const,
        arguments: { path: 'src/a.ts' },
        result: 'export const a = 1;',
        duration_ms: 1200,
      },
    ];
    const fixture = assistantMsg({ id: 'm1', thinking, toolCalls: toolCalls as any });

    mountGlobal([userMsg('改一下这一章'), fixture]);
    const global = captureSteps();
    reset();

    mountCreative([userMsg('改一下这一章'), fixture]);
    const creative = captureSteps();
    reset();

    const ref = reference({ isDark: false, thinking, toolCalls: toolCalls as any });

    expect(global.mode).toBe('steps');
    expect(creative.mode).toBe('steps');
    expect(global.skeleton).toEqual(ref.skeleton);
    expect(creative.skeleton).toEqual(ref.skeleton);
    expect(creative.text).toBe(global.text);
  });

  it.each([
    ['全局面板', 'global'],
    ['创作面板', 'creative'],
  ] as const)('%s：assistant-step 在第 2 层，思考/工具卡在第 3 层（层级与共享件一致）', (_label, id) => {
    const fixture = assistantMsg({ id: 'm1', timeline: okTimeline() });
    if (id === 'global') mountGlobal([userMsg('u'), fixture]);
    else mountCreative([userMsg('u'), fixture]);
    const s = captureSteps();
    const depthOf = (tid: string) => {
      const hit = s.skeleton.find((row) => row.split('|')[2] === tid);
      return hit ? Number(hit.split('|')[0]) : -1;
    };
    expect(depthOf('assistant-steps')).toBe(1);
    expect(depthOf('assistant-steps-toggle')).toBe(2);
    expect(depthOf('assistant-step')).toBe(2);
    expect(depthOf('assistant-step-thinking')).toBe(3);
    expect(depthOf('assistant-step-tool')).toBe(3);
  });
});

/* ============ c) 全局既有能力逐条保住（每条一个断言） ============ */

describe('c) 全局面板的能力核对表（每条一个断言，全部在真挂载的全局 DOM 上取）', () => {
  it('① 思考卡默认折叠，点开看全文', () => {
    mountGlobal([userMsg('u'), assistantMsg({ id: 'm1', timeline: okTimeline() })]);
    const head = document.body.querySelector('[data-testid="assistant-step-thinking"]') as HTMLElement;
    expect(head).not.toBeNull();
    expect(head.getAttribute('aria-expanded')).toBe('false');
    expect(document.body.querySelector('[data-testid="thinking-body"]')).toBeNull();
    fireEvent.click(head);
    expect(head.getAttribute('aria-expanded')).toBe('true');
    expect(document.body.querySelector('[data-testid="thinking-body"]')?.textContent).toContain('先看结构');
  });

  // T-442 ①：失败卡默认**收起**（本体 use-disclosure.ts:11-13），失败的可发现性靠
  // 折叠摘要里的错误首行 + 染色 + 退出码胶囊（下一条）。这里锁「不点也看得见失败」。
  it('② 失败卡默认收起，但折叠摘要里已经写着错误首行（不点也知道失败了）', () => {
    mountGlobal([userMsg('u'), assistantMsg({ id: 'm1', timeline: failedTimeline(), status: 'error' })]);
    const details = document.body.querySelector('[data-testid="assistant-step-details"]');
    expect(details).toBeNull();
    const summary = document.body.querySelector('[data-testid="assistant-step-summary"]');
    expect(summary!.getAttribute('data-step-status')).toBe('error');
    expect(normalizeText(summary!.textContent)).toContain('exit code 2');
  });

  it('③ 退出码胶囊（真实解析出来的 2，不是写死的）', () => {
    mountGlobal([userMsg('u'), assistantMsg({ id: 'm1', timeline: failedTimeline(), status: 'error' })]);
    const pill = document.body.querySelector('[data-testid="assistant-step-exit-code"]');
    expect(pill).not.toBeNull();
    expect(normalizeText(pill!.textContent)).toBe('退出码 2');
  });

  it('④ 运行中实时读数（T-442 收敛：只有「正在回复，已用时 N 秒」，没有阶段名）', () => {
    mountGlobal([
      userMsg('u'),
      assistantMsg({
        id: 'm1',
        status: 'streaming',
        timeline: [
          { kind: 'thinking', text: '先看结构' },
          {
            kind: 'tool',
            call: { id: 'c9', name: 'lzh_read', status: 'running', arguments: {}, kind: 'tool' },
          },
        ],
      }),
    ]);
    const live = document.body.querySelector('[data-testid="assistant-live-status"]') as HTMLElement;
    expect(live).not.toBeNull();
    // 阶段概念已删：DOM 上连 data-stage 都没有；文案只有已用时
    expect(live.getAttribute('data-stage')).toBeNull();
    expect(normalizeText(live.textContent)).toMatch(/^正在回复，已用时 \d+ 秒/);
    expect(normalizeText(live.textContent)).not.toMatch(/预计|还需/);
  });

  it('⑤ 轮级「用时 X 秒」（turnElapsedSecs 透传到共享件）', () => {
    mountGlobal([
      userMsg('u'),
      assistantMsg({ id: 'm1', timeline: okTimeline(), turnElapsedSecs: 12.4 }),
    ]);
    const elapsed = document.body.querySelector('[data-testid="ai-turn-elapsed"]');
    expect(elapsed).not.toBeNull();
    expect(normalizeText(elapsed!.textContent)).toBe('用时 12.4 秒');
  });

  it('⑥ 轮级「本轮 N 步失败」', () => {
    mountGlobal([userMsg('u'), assistantMsg({ id: 'm1', timeline: failedTimeline(), status: 'error' })]);
    const failed = document.body.querySelector('[data-testid="ai-turn-failed"]');
    expect(failed).not.toBeNull();
    expect(normalizeText(failed!.textContent)).toBe('本轮 1 步失败');
    expect(
      document.body.querySelector('[data-testid="ai-turn-meta"]')?.getAttribute('data-failed-steps'),
    ).toBe('1');
  });

  it('⑦ 步骤整体折叠（收起步骤 / 展开步骤）', () => {
    mountGlobal([userMsg('u'), assistantMsg({ id: 'm1', timeline: okTimeline() })]);
    const toggle = document.body.querySelector('[data-testid="assistant-steps-toggle"]') as HTMLElement;
    expect(toggle).not.toBeNull();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(document.body.querySelector('[data-testid="assistant-step"]')).not.toBeNull();
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(normalizeText(toggle.textContent)).toContain('展开步骤');
    expect(document.body.querySelector('[data-testid="assistant-step"]')).toBeNull();
    fireEvent.click(toggle);
    expect(document.body.querySelector('[data-testid="assistant-step"]')).not.toBeNull();
  });

  it('⑧ 技能调用入口打开技能面板，并带上本轮真实技能 ID', () => {
    mountGlobal([
      userMsg('u'),
      assistantMsg({
        id: 'm1',
        timeline: [
          ...okTimeline(),
          {
            kind: 'tool',
            call: {
              id: 'skill-1',
              name: 'skill_load',
              status: 'success',
              arguments: { skill_id: 'rhythm_pacing' },
            },
          },
          {
            kind: 'tool',
            call: { id: 'skill-list', name: 'skill_list', status: 'success', arguments: {} },
          },
        ],
        // 与 timeline 中同一 id 的调用重复，另加一次保存：都不能让计数变成 3。
        toolCalls: [
          {
            id: 'skill-1',
            name: 'skill_load',
            status: 'success',
            arguments: { skill_id: 'rhythm_pacing' },
          },
          { id: 'skill-save', name: 'skill_save', status: 'success', arguments: { skill_id: 'other' } },
        ],
      }),
    ]);
    const onOpenSkillPanel = vi.fn();
    window.addEventListener(SKILL_PANEL_OPEN_EVENT, onOpenSkillPanel);
    try {
      const chip = document.body.querySelector('[data-testid="ai-skill-reference-chip"]') as HTMLElement;
      expect(chip).not.toBeNull();
      expect(normalizeText(chip.textContent)).toContain('已调用 1 次技能');
      expect(normalizeText(chip.textContent)).not.toContain('3 次技能');
      fireEvent.click(chip);
      expect(onOpenSkillPanel).toHaveBeenCalledTimes(1);
      const detail = (onOpenSkillPanel.mock.calls[0][0] as CustomEvent<SkillPanelOpenDetail>).detail;
      expect(detail.skillIds).toEqual(['rhythm_pacing']);
      expect(detail.skillId).toBe('rhythm_pacing');
    } finally {
      window.removeEventListener(SKILL_PANEL_OPEN_EVENT, onOpenSkillPanel);
    }
  });
});

/* ============ d) 豁免删掉了，parity 清单真的在要求它 ============ */

describe('d) panelCapabilities：exempt.global 已删除，steps 对三面板都是硬要求', () => {
  it('steps 这一条没有任何豁免，三面板的 requiredCapabilities 都含 steps', () => {
    const spec = AI_PANEL_CAPABILITIES.find((s) => s.key === 'steps')!;
    expect(spec).toBeDefined();
    expect(spec.exempt).toBeUndefined();
    for (const panel of ['global', 'incubation', 'creative'] as const) {
      expect(capabilityExemption(spec, panel)).toBeNull();
      expect(requiredCapabilities(panel).map((s) => s.key)).toContain('steps');
    }
    expect(spec.owner).toBe('components/ai/MessageSteps.tsx');
    expect(spec.dom).toEqual({ kind: 'testid', value: MESSAGE_STEPS_TESTID });
  });

  it('清单里只剩 attach 一条业务豁免（新增豁免必须立卡）', () => {
    const capSrc = stripComments(readSrc('components/ai/panelCapabilities.ts'));
    const keys = [...capSrc.matchAll(/key:\s*'([^']+)'/g)].map((m) => m[1]);
    const withExempt: string[] = [];
    for (const key of keys) {
      const start = capSrc.indexOf('key: ' + "'" + key + "'");
      const next = capSrc.indexOf("key: '", start + 5);
      const block = capSrc.slice(start, next === -1 ? undefined : next);
      if (block.includes('exempt:')) withExempt.push(key);
    }
    expect(withExempt).toEqual(['attach']);
  });
});
