// @vitest-environment jsdom
/**
 * T-375 —— 三处 AI 面板（全局 / 孵化 / 创作）的**输入卡是同一张**，键位语义只有一份真源。
 *
 * 为什么有这个文件：docs/audit/ai-panel-parity.md（T-373）查到 ——
 *   1. ComposerBar 只被孵化与创作用，全局面板自拼了第三套输入区（含自己的锚点区/附件网格/审批卡）；
 *   2. 「生成中 Enter」三处语义不同（全局直接再发、另两处入队）；
 *   3. ComposerBar 没有 IME 守卫（只有全局面板自己写了一段）；
 *   4. 最要命的：panelCapabilities.ts 声称有 t363.threePanelParity 测试逐条断言 —— 全仓没有那个文件。
 *      「三处会漂」的机制性原因不是谁写错了一个按钮，而是**没有人拦**。
 *
 * 这个文件就是那道闸门。断言口径（每条都真跑，不靠"源码看着像"）：
 *   a. 三个面板真挂载后 [data-ai-capability="composer"] 都在，且整块输入卡的 testid 落在 ComposerBar 上；
 *      源码断言：三处都 import 并渲染共享件，全局面板里不再有第二份输入卡（<textarea> / AiPanelComposerRow）；
 *   b. 接入后全局面板**没丢功能**：锚点区 / 附件网格 / 审批卡栈 / 排队区 / 拖拽落点 / 右键菜单 / 原生粘贴（粘贴一律保持文本）；
 *   c. 生成中 Enter 三处同语义：都取 DEFAULT_BUSY_ENTER_ACTION = 'enqueue'，没有面板偷偷 override；
 *   d. 输入法合成中回车，三处都不发送（守卫只存在于共享件里，面板已经没有自己的 Enter 提交路径）；
 *   e. panelCapabilities 的 shared 清单**逐条**在三个面板存在（遍历声明，缺一条就红并点名缺哪条）。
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
vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(async () => 'AI 回复'),
  // P1-7 修正（存量红）：223ad3f 起孵化面板 Enter 走流式通道 runAssistantChatStream，
  // mock 一直没定义这个导出 ⇒ 发送路径抛 unhandled、对照组断言必红。补齐并让断言跟随真实通道。
  runAssistantChatStream: vi.fn(() => new AbortController()),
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
  ComposerBar,
  DEFAULT_BUSY_ENTER_ACTION,
  resolveBusyEnterAction,
  resolveComposerKey,
} from '@/components/ai/ComposerBar';
import {
  AI_PANEL_CAPABILITIES,
  capabilityExemption,
  requiredCapabilities,
} from '@/components/ai/panelCapabilities';
import { runAssistantChat, runAssistantChatStream } from '@/api/incubate';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

/** 仓库前端根 src/（本文件在 src/components/ai/__tests__/） */
const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
/** 去掉注释再断言：避免「注释里写了、代码里没有」也算通过 */
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GLOBAL_REL = 'components/GlobalAIAssistant.tsx';
const GLOBAL_SRC = readSrc(GLOBAL_REL);
const INCUBATION_SRC = readSrc('components/incubation/AICopilotPanel.tsx');
const CREATIVE_SRC = readSrc('views/editor/AIChatPanel.tsx');
const COMPOSER_SRC = readSrc('components/ai/ComposerBar.tsx');

const project = () =>
  ({
    project_id: 'ip_t375',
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

/** 创作面板的输入是受控 props（父级 ChapterEditor 持有），挂载夹具里用真 useState 才有草稿 */
const creativeSend = vi.fn(async () => {});
const CreativeHarness = () => {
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
      aiLoading={false}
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

/** 三个面板各自真挂载（全局/孵化是 portal 到 body，故一律在 document.body 上查） */
const PANELS = [
  {
    id: 'global' as const,
    label: '全局面板',
    src: GLOBAL_SRC,
    rel: GLOBAL_REL,
    composerTestId: 'global-composer',
    inputTestId: 'global-input',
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
    /** 本面板「点了发送」会走到的通道；null = 该通道在夹具里不可观测（见 d 段的说明） */
    sendChannel: null as null | (() => unknown),
  },
  {
    id: 'incubation' as const,
    label: '孵化面板',
    src: INCUBATION_SRC,
    rel: 'components/incubation/AICopilotPanel.tsx',
    composerTestId: 'incubation-composer',
    inputTestId: 'incubation-input',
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
    sendChannel: runAssistantChat as unknown as () => unknown,
  },
  {
    id: 'creative' as const,
    label: '创作面板',
    src: CREATIVE_SRC,
    rel: 'views/editor/AIChatPanel.tsx',
    composerTestId: 'creation-composer',
    inputTestId: 'creation-input',
    mount: () =>
      render(
        <MemoryRouter>
          <App>
            <CreativeHarness />
          </App>
        </MemoryRouter>,
      ),
    sendChannel: creativeSend as unknown as () => unknown,
  },
] as const;

const composerEl = () =>
  document.body.querySelector('[data-ai-capability="composer"]') as HTMLElement | null;
const inputEl = () =>
  document.body.querySelector('[data-testid="' + currentPanel.inputTestId + '"]') as HTMLTextAreaElement | null;
let currentPanel: (typeof PANELS)[number] = PANELS[0];

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});
afterEach(async () => {
  cleanup();
  localStorage.clear();
  document.body.innerHTML = '';
  await new Promise((r) => setTimeout(r, 0));
});

/** 中文输入法合成中按 Enter：三个来源各造一次（真 KeyboardEvent + 打补丁） */
const keyDownComposing = (el: HTMLElement) => {
  const evt = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  Object.defineProperty(evt, 'isComposing', { value: true });
  fireEvent(el, evt);
};
const keyDownIme229 = (el: HTMLElement) => {
  const evt = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  Object.defineProperty(evt, 'keyCode', { value: 229 });
  fireEvent(el, evt);
};

/* ============ a) 三面板的输入卡都是 ComposerBar（运行时分发 + 源码来源） ============ */

describe('a) 三面板都渲染同一个 ComposerBar（参数化 3 例）', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：整屏只有一张输入卡，testid 落在 ComposerBar 上，输入框在它里面',
    (_id, panel) => {
      currentPanel = panel;
      panel.mount();

      const cards = document.body.querySelectorAll('[data-ai-capability="composer"]');
      expect(cards.length).toBe(1);
      const card = composerEl()!;
      expect(card.getAttribute('data-testid')).toBe(panel.composerTestId);

      const input = inputEl();
      expect(input).not.toBeNull();
      expect(input!.closest('[data-ai-capability="composer"]')).toBe(card);

      // 输入卡该有的零件全在这一块里（都是从共享件来的）
      for (const cap of ['composer-row', 'model-effort', 'web-search', 'send']) {
        expect(card.querySelector('[data-ai-capability="' + cap + '"]')).not.toBeNull();
      }
      // 输入卡的提示行也在（键盘语义由共享件打印）
      expect(card.querySelector('[data-testid="ai-composer-hint"]')).not.toBeNull();
      expect(card.getAttribute('data-enter-mode')).toBe('send');
    },
  );

  it('源码：三处都 import 并渲染 ComposerBar，全局面板不再自拼输入卡', () => {
    for (const src of [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      expect(/from\s+'[^']*\/ComposerBar'/.test(code) || /from\s+'\.\/ai\/ComposerBar'/.test(code)).toBe(true);
      expect(code).toContain('<ComposerBar');
      // 面板不许自己写输入卡的 DOM 标记（标记由共享件自己写）
      expect(code).not.toContain('data-ai-capability="composer"');
    }
    const g = stripComments(GLOBAL_SRC);
    // 自拼那套零件：输入框本体 / 自己那一排按钮 / 自己的键盘提交，全部 0 命中
    // （文件里别处还有两处 <textarea>，属于命令编辑框与记忆弹层，与输入卡无关）
    expect(g).not.toContain('<AiPanelComposerRow');
    expect(g).not.toContain('onKeyDown={handleKeyDown}');
    expect(g).not.toContain('className="ai-input"');
    expect(g).not.toContain('className={`ai-input-card');
    // 只剩「本面板私有按键」（/ # @ 弹层）走拦截口
    expect(g).toContain('onKeyDownIntercept={handleComposerKeyDown}');
  });

  it('ComposerBar 是唯一实现：输入卡 DOM 标记只画在共享件里', () => {
    expect(COMPOSER_SRC.split('data-ai-capability="composer"').length - 1).toBe(1);
    // IME 守卫只有一份，写在共享件里（全局面板里剩下的那处 isComposing 属于消息搜索框，不是输入卡）
    expect(COMPOSER_SRC).toContain('export function isImeComposing');
    expect(COMPOSER_SRC).toContain('if (isImeComposing(e)) return');
  });
});

/* ============ b) 接入后全局面板没丢功能（回归） ============ */

describe('b) 全局面板接入 ComposerBar 后，独有能力逐项还在', () => {
  it('运行时不丢：拖拽落点 / 附件 / 联网 / 模型强度 / 发送 / 字数 / 提示行都在同一块输入区', () => {
    currentPanel = PANELS[0];
    PANELS[0].mount();
    expect(document.body.querySelector('[data-testid="global-composer-dropzone"]')).not.toBeNull();
    const card = composerEl()!;
    expect(card.querySelector('[data-ai-capability="attach"]')).not.toBeNull();
    expect(card.querySelector('[data-testid="global-attach"]')).not.toBeNull();
    expect(card.querySelector('[data-ai-capability="web-search"]')).not.toBeNull();
    expect(card.querySelector('[data-ai-capability="model-effort"]')).not.toBeNull();
    expect(card.querySelector('[data-testid="global-send"]')).not.toBeNull();
  });

  it('源码不丢：锚点区 / 附件网格 / 审批卡栈 / 排队区都在 composer 槽里，且排在输入卡之前', () => {
    const g = stripComments(GLOBAL_SRC);
    const composerAt = g.indexOf('composer={');
    const anchorsAt = g.indexOf('ai-context-anchors');
    const attachGridAt = g.indexOf('ai-attachments-grid');
    const dockAt = g.indexOf('data-testid="agent-action-dock-stack"');
    const queueAt = g.indexOf('<MessageQueuePanel');
    const cardAt = g.indexOf('testId="global-composer"');
    expect(composerAt).toBeGreaterThan(-1);
    for (const [name, at] of [
      ['上下文锚点区', anchorsAt],
      ['附件网格', attachGridAt],
      ['审批卡栈', dockAt],
      ['排队区', queueAt],
      ['输入卡', cardAt],
    ] as const) {
      expect(at, name + ' 不见了').toBeGreaterThan(composerAt);
    }
    // 层级顺序：锚点 → 附件 → 审批 → 排队 → 输入卡（都是布局流兄弟，谁也不压谁）
    expect(anchorsAt).toBeLessThan(attachGridAt);
    expect(attachGridAt).toBeLessThan(dockAt);
    expect(dockAt).toBeLessThan(queueAt);
    expect(queueAt).toBeLessThan(cardAt);
  });

  it('全局独有的交互没丢：右键菜单 / 原生粘贴 / 群聊入口仍接在本面板', () => {
    const g = stripComments(GLOBAL_SRC);
    expect(g).toContain('onInputContextMenu={handleInputContextMenu}');
    expect(g).toContain('onInputElement={handleComposerInputElement}');
    // T-383：粘贴不再转附件，输入卡也没有粘贴拦截口 —— 三处一律走浏览器原生行为，
    // 粘贴永远落成文本（多久都发得出去）。「没有拦截口」也是被断言的，不是没人管。
    expect(g).not.toContain('onPaste=');
    expect(g).not.toContain('PASTE_THRESHOLD');
    expect(stripComments(COMPOSER_SRC)).not.toContain('onPaste');
    expect(stripComments(INCUBATION_SRC)).not.toContain('onPaste=');
    expect(stripComments(CREATIVE_SRC)).not.toContain('onPaste=');
    // 群聊入口仍在本面板的工具区（共享壳的 toolsSlot）
    expect(g).toContain("key: 'group'");
    expect(g).toContain('sendGroupMessage');
  });

  it('Ctrl/Cmd+Enter 插话、生成中停止：都接到共享件对应通道上', () => {
    const g = stripComments(GLOBAL_SRC);
    /* T-385：插话手势不再直接接 interruptAndSend —— 那条路是单模型（sendMessage），
       群聊里会发到错的会话。接的是 group-aware 包装，分流口径见 runComposerInterrupt。 */
    expect(g).toContain('onInterrupt={interruptFromComposer}');
    expect(g).toContain('runComposerInterrupt(');
    expect(g).toContain('isGroupMode: stateRef.current.isGroupMode');
    expect(g).toContain('onStop={handleStopClick}');
    expect(g).toContain('onEnqueue={enqueueFromComposer}');
    expect(g).toContain('onSend={sendFromComposer}');
  });
});

/* ============ c) 生成中 Enter 三处语义一致 ============ */

describe('c) 生成中 Enter = 入队，三处同一份配置（参数化 3 例）', () => {
  it('默认值只有一个真源：DEFAULT_BUSY_ENTER_ACTION = enqueue', () => {
    expect(DEFAULT_BUSY_ENTER_ACTION).toBe('enqueue');
    expect(resolveBusyEnterAction()).toBe('enqueue');
    expect(resolveBusyEnterAction(undefined)).toBe('enqueue');
    // 纯函数：生成中 Enter = 入队；空闲 = 直接发
    expect(resolveComposerKey({ key: 'Enter' }, true)).toBe('enqueue');
    expect(resolveComposerKey({ key: 'Enter' }, false)).toBe('send');
  });

  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：没有 override「生成中直接再发」，解析出来就是入队',
    (_id, panel) => {
      const code = stripComments(panel.src);
      // 面板不许把 Enter 的生成中语义改成别的值
      expect(/busyEnterAction=\{?['"]/.test(code)).toBe(false);
      // 面板确实把「入队」接到共享件上（不是自己 if 一下 sendMessage）
      expect(code).toContain('onEnqueue');
      expect(resolveBusyEnterAction(undefined)).toBe('enqueue');
      // 运行时：这一块输入卡的 Enter 语义属性由共享件算出（busy 时 enqueue）
      currentPanel = panel;
      panel.mount();
      const card = composerEl()!;
      expect(card.getAttribute('data-enter-mode')).toBe('send'); // 空闲
      expect(card.getAttribute('data-interrupt')).toBe('ctrl-enter');
      expect(card.getAttribute('data-stop')).toBe('1');
    },
  );

  it('共享件的真实行为：生成中 Enter 走 onEnqueue，不走 onSend（真挂载一次）', () => {
    const onSend = vi.fn();
    const onEnqueue = vi.fn();
    const { getByTestId } = render(
      <ComposerBar
        value="排队这一句"
        onChange={() => {}}
        onSend={onSend}
        onEnqueue={onEnqueue}
        busy
        placeholder="问点什么"
        isDark={false}
      />,
    );
    fireEvent.keyDown(getByTestId('ai-composer-input'), { key: 'Enter' });
    expect(onEnqueue).toHaveBeenCalledWith('排队这一句');
    expect(onSend).not.toHaveBeenCalled();
  });
});

/* ============ d) IME composing + Enter 三处都不发送 ============ */

describe('d) 输入法合成中回车不发送（参数化 3 例 + 共享件行为）', () => {
  it('共享件：composing / keyCode 229 都不提交，普通 Enter 才提交', () => {
    const onSend = vi.fn();
    const onEnqueue = vi.fn();
    const { getByTestId } = render(
      <ComposerBar
        value="nihao"
        onChange={() => {}}
        onSend={onSend}
        onEnqueue={onEnqueue}
        placeholder="问点什么"
        isDark={false}
      />,
    );
    const input = getByTestId('ai-composer-input');
    keyDownComposing(input);
    keyDownIme229(input);
    expect(onSend).not.toHaveBeenCalled();
    expect(onEnqueue).not.toHaveBeenCalled();
    // 对照组：同一个输入框、同一段文字，普通 Enter 必须真的发出去
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith('nihao');
  });

  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：合成中回车不触发本面板的发送通道，草稿也不被清掉',
    async (_id, panel) => {
      currentPanel = panel;
      panel.mount();
      const input = inputEl()!;
      expect(input).not.toBeNull();
      fireEvent.change(input, { target: { value: '我是输入法里的拼音' } });

      keyDownComposing(input);
      keyDownIme229(input);

      // 草稿还在（真的发送会把它清空，见各面板 sendText / sendMessage 的清空分支）
      expect(inputEl()!.value).toBe('我是输入法里的拼音');
      if (panel.sendChannel) {
        await new Promise((r) => setTimeout(r, 30));
        expect(panel.sendChannel).not.toHaveBeenCalled();
      }
    },
  );

  it('孵化面板对照组：同一段文字用普通 Enter 必须真的发出去（证明上面不是"什么都没测"）', async () => {
    currentPanel = PANELS[1];
    PANELS[1].mount();
    const input = inputEl()!;
    fireEvent.change(input, { target: { value: '正常回车这一句' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    // P1-7 修正：真实通道是流式（223ad3f 起），对照组断言跟随它而不是旧的非流式入口
    await waitFor(() => expect(runAssistantChatStream).toHaveBeenCalled());
  });

  it('创作面板对照组：普通 Enter 走到本面板的发送通道', async () => {
    currentPanel = PANELS[2];
    PANELS[2].mount();
    const input = inputEl()!;
    fireEvent.change(input, { target: { value: '正常回车这一句' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(creativeSend).toHaveBeenCalled());
  });
});

/* ============ e) panelCapabilities 逐条遍历 ============ */

/**
 * 空闲面板（没消息、没工单）里那枚标记就一定在 DOM 里的能力键。
 * 其余键必须有数据才出现 —— 下面 ON_DEMAND 里逐条写明理由，meta 测试保证「新增一条能力
 * 时必须想清楚它空闲时可见不可见」，不会悄悄漏掉。
 */
const IDLE_CAPABILITIES = new Set(['composer', 'model-effort', 'attach', 'send', 'web-search', 'memory']);
const ON_DEMAND: Record<string, string> = {
  steps: '有消息才有步骤卡（MessageSteps 渲染在消息气泡里）',
  queue: '队列为空时 MessageQueuePanel 直接返回 null（不留空白条）',
  trace: '切到轨迹 tab 才渲染轨迹视图',
  approval: '只在真有工单时出现，清单里 dom 就是 null（只做源码断言）',
};

/** 面板源码里 import 的模块说明符 */
const importSpecs = (src: string) =>
  [...stripComments(src).matchAll(/from\s+['"]([^'"]+)['"]/g)].map((m) => m[1]);
const sourceMatches = (src: string, allowed: readonly string[]) => {
  const specs = importSpecs(src);
  return allowed.some((a) => {
    const base = a.replace(/^.*\//, '').replace(/\.(tsx|ts)$/, '');
    return specs.some((s) => s === base || s.endsWith('/' + base));
  });
};

describe('e) panelCapabilities 声明的 shared 能力，三处逐条都在（遍历断言）', () => {
  it('清单完整性：每条能力都归类过（空闲可见 / 有数据才出 / 无 DOM 标记）', () => {
    const undecided = AI_PANEL_CAPABILITIES.filter(
      (spec) => !IDLE_CAPABILITIES.has(spec.key) && spec.dom !== null && !ON_DEMAND[spec.key],
    ).map((spec) => spec.key);
    expect(undecided, '新加的能力没说清楚空闲时可见不可见：' + undecided.join('、')).toEqual([]);
  });

  it('源码接线：清单里每一条（去掉豁免）都能在三个面板源码里找到共享件', () => {
    const missing: string[] = [];
    for (const spec of AI_PANEL_CAPABILITIES) {
      for (const panel of PANELS) {
        if (capabilityExemption(spec, panel.id)) continue;
        if (!sourceMatches(panel.src, spec.importFrom)) {
          missing.push(panel.label + ' 缺「' + spec.name + '」（应 import ' + spec.importFrom.join(' | ') + '）');
        }
      }
    }
    expect(missing, '这些能力在面板源码里没接共享件：\n' + missing.join('\n')).toEqual([]);
  });

  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：空闲可见的能力，DOM 里逐条都在',
    (_id, panel) => {
      currentPanel = panel;
      panel.mount();
      const missing: string[] = [];
      for (const spec of requiredCapabilities(panel.id)) {
        if (!spec.dom) continue; // 无 DOM 标记（审批卡栈）：源码断言已覆盖
        if (!IDLE_CAPABILITIES.has(spec.key)) continue; // 有数据才出，见 ON_DEMAND
        const sel =
          spec.dom.kind === 'capability'
            ? '[data-ai-capability="' + spec.dom.value + '"]'
            : '[data-testid="' + spec.dom.value + '"]';
        if (!document.body.querySelector(sel)) {
          missing.push(spec.name + '（' + sel + '）');
        }
      }
      expect(missing, panel.label + ' 空闲态缺：' + missing.join('、')).toEqual([]);
    },
  );

  it('豁免必须有理由：清单里每条豁免都写了「为什么这个面板没有」', () => {
    for (const spec of AI_PANEL_CAPABILITIES) {
      for (const panel of PANELS) {
        const why = capabilityExemption(spec, panel.id);
        if (why !== null) {
          expect(why.length, spec.key + ' 对 ' + panel.id + ' 的豁免没写原因').toBeGreaterThan(10);
        }
      }
    }
  });
});
/* ============ f) T-402：底行顺序（本体镜像）+ 窄面板不溢出（各 3 例） ============ */

/**
 * T-402 时用户拍板按 DSH 本体对齐输入卡布局（InputBar.tsx:471-518）：
 *   左 ＝ 附件 → 联网 →（弹性空隙）→ 右 ＝ 模型 · 强度 → 发送。
 *
 * 三个面板的**共有能力**在同一张卡里，因此顺序也必须一致；各面板缺的那件（孵化 / 创作
 * 没有附件通道）就少一颗按钮，但**不改变**其余零件的相对位置 —— 所以断言写成
 * 「去掉本面板豁免项之后，序列等于 ABILITIES_BOTTOM_ROW」。
 */
const ABILITIES_BOTTOM_ROW = ['attach', 'web-search', 'model-effort', 'send'] as const;
/** 本面板确实没有的能力（与 panelCapabilities 的豁免口径一致） */
const MISSING: Record<string, string[]> = {
  global: [],
  incubation: ['attach'],
  creative: ['attach'],
};

const bottomRowAbilities = () => {
  const row = docRow()!;
  return [...row.querySelectorAll('[data-ai-capability]')]
    .map((el) => el.getAttribute('data-ai-capability') || '')
    .filter((cap) => (ABILITIES_BOTTOM_ROW as readonly string[]).includes(cap));
};
const docRow = () => document.body.querySelector('[data-ai-capability="composer-row"]') as HTMLElement | null;
const docLeft = () => document.body.querySelector('[data-composer-left]') as HTMLElement | null;
const docRight = () => document.body.querySelector('[data-composer-right]') as HTMLElement | null;
const docSpacer = () => document.body.querySelector('[data-composer-spacer]') as HTMLElement | null;

describe('f) 底行从左到右 = 附件 → 联网 →（空隙）→ 模型·强度 → 发送（参数化 3 例）', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：底行能力顺序与本体一致，模型在右侧且贴发送',
    (id, panel) => {
      currentPanel = panel;
      panel.mount();

      const expected = ABILITIES_BOTTOM_ROW.filter((cap) => !MISSING[id].includes(cap));
      expect(bottomRowAbilities()).toEqual([...expected]);

      const left = docLeft()!;
      const right = docRight()!;
      // 左组装「输入辅助」，右组装「模型 + 主动作」
      for (const cap of ['attach', 'web-search']) {
        const el = document.body.querySelector('[data-ai-capability="' + cap + '"]');
        if (!el) continue;
        expect(el.closest('[data-composer-left]'), panel.label + ' 的 ' + cap + ' 应在左侧组').toBe(left);
      }
      for (const cap of ['model-effort', 'send']) {
        const el = document.body.querySelector('[data-ai-capability="' + cap + '"]')!;
        expect(el.closest('[data-composer-right]'), panel.label + ' 的 ' + cap + ' 应在右侧组').toBe(right);
      }
      // 模型在发送之前（本体 InputBar.tsx:476 在 :497 之前）
      const model = document.body.querySelector('[data-ai-capability="model-effort"]')!;
      const send = document.body.querySelector('[data-ai-capability="send"]')!;
      expect(model.compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      // 空隙是带 testid 的真节点，不是 space-between
      expect(docSpacer()!.style.flex).toBe('1 1 auto');
      expect(docRow()!.style.justifyContent).not.toBe('space-between');
    },
  );

  it.each(PANELS.map((p) => [p.id, p] as const))(
    '%s：320px 窄面板不溢出的约束——左组让位、右组不缩',
    (_id, panel) => {
      currentPanel = panel;
      panel.mount();
      const card = composerEl()!;
      const row = docRow()!;
      const left = docLeft()!;
      const right = docRight()!;

      // 容器与行都不许把内容顶出去
      expect(card.style.minWidth).toBe('0px');
      expect(row.style.minWidth).toBe('0px');
      // 左组先让位（可收缩 + 裁切），右组（模型 + 发送）永不让位
      expect(left.style.flexShrink).toBe('1');
      expect(left.style.overflow).toBe('hidden');
      expect(left.style.minWidth).toBe('0px');
      expect(right.style.flexShrink).toBe('0');
      // 没有一处写死像素宽：宽度全由容器与令牌决定（320 时不横溢）
      expect(row.style.width).toBe('');
      expect((document.body.querySelector('[data-ai-capability="send"]') as HTMLElement).style.flexShrink).toBe('0');
      expect((document.body.querySelector('[data-ai-capability="model-effort"]') as HTMLElement).style.maxWidth)
        .toMatch(/^(150|260)px$/);
    },
  );
});
