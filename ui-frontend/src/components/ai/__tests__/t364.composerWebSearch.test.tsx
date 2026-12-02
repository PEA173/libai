// @vitest-environment jsdom
/**
 * T-364 —— 三处 AI 面板的「联网」开关统一到**输入卡底行**（用户已拍板）。
 *
 * 用户原话：「孵化和创作，没有联网功能吗？」核实结果：三处都有，但位置各不相同
 * （全局在顶部工具区、孵化在工具区、创作在底行）。T-364 起三处共用一颗控件，
 * 位置固定为：📎 → 联网 → 模型 · 强度 → 发送。
 *
 * 状态数照后端抄，不自创：backend/app/api/ai.py:1889 web_flag（None=自判 / True=强制 / False=关闭），
 * 分支 ai.py:2199-2214、3978-3993、4293。故控件三态：自判 / 强制 / 关。
 *
 * 断言口径（a–h 逐条真跑，不靠"源码看着像"）：
 *   a. 三个面板底行**都有**这颗控件（各自真挂载，DOM 断言 testid + 位置在 data-composer-row 里）；
 *   b. 三处来自**同一个**共享件（源码断言：三份面板都 import 并渲染 ComposerWebSearchToggle）；
 *   c. 旧位置（全局顶部工具区 / 孵化工具区）**0 命中**，且每面板只有一颗（不许复制成两颗）；
 *   d. 请求体 web_search 三态映射正确（true / false / 不传）；
 *   e. 状态持久化**共用一个存储键**（三面板读同一个 store，切换即刻同步）；
 *   f. 文案与图标一致（同一个 plainCopy 常量 + 同一个 SVG path）；
 *   g. 窄屏 320px 底行不溢出（结构契约：可折行 + 定宽上限 + nowrap；像素级另见报告截图）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, act } from '@testing-library/react';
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
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import {
  COMPOSER_WEB_TESTID,
  WEB_SEARCH_STORAGE_KEY,
  __resetWebSearchModeForTest,
  nextWebSearchMode,
  readWebSearchMode,
  useWebSearchMode,
  webSearchPayload,
  writeWebSearchMode,
} from '@/components/ai/ComposerWebSearchToggle';
import {
  AI_PANEL_CAPABILITIES,
  capabilityExemption,
  requiredCapabilities,
} from '@/components/ai/panelCapabilities';
import { COMPOSER_WEB, COMPOSER_WEB_STATE_AUTO, COMPOSER_WEB_STATE_FORCE, COMPOSER_WEB_STATE_OFF } from '@/design-system/copy/plainCopy';

const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
/** 只看会执行的代码：注释里允许写旧位置/取名由 */
const stripComments = (src: string) => src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GLOBAL_SRC = readSrc('components/GlobalAIAssistant.tsx');
const INCUBATION_SRC = readSrc('components/incubation/AICopilotPanel.tsx');
const CREATIVE_SRC = readSrc('views/editor/AIChatPanel.tsx');
const SHARED_SRC = readSrc('components/ai/ComposerWebSearchToggle.tsx');

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

const theme = {
  bg: 'var(--ds-bg)',
  cardBg: 'var(--ds-surface)',
  border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  accent: 'var(--ds-accent)',
  accentHover: 'var(--ds-accent-hover)',
};

const project = () =>
  ({
    project_id: 'ip_t364',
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

/** 三个面板各自真挂载（全局/孵化是 portal 到 body，故一律在 document.body 上查） */
const PANELS = [
  {
    id: 'global',
    label: '全局面板',
    // T-375：全局输入区改成共享的 ComposerBar，整块输入卡的 testid 落在 ComposerBar 上
    composer: 'global-composer',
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
    id: 'incubation',
    label: '孵化面板',
    composer: 'incubation-composer',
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
    id: 'creative',
    label: '创作面板',
    composer: 'creation-composer',
    mount: () =>
      render(
        <AIChatPanel
          theme={theme as any}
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
          aiInput=""
          setAiInput={() => {}}
          aiLoading={false}
          handleSendMessage={async () => {}}
          handleClearChatHistory={async () => {}}
          navigate={() => {}}
          referenceNovelIds={[]}
          setReferenceNovelIds={() => {}}
          webSearchMode="off"
          setWebSearchMode={() => {}}
          authorRulesMode="on"
          setAuthorRulesMode={() => {}}
        />,
      ),
  },
] as const;

const webToggles = () => [...document.body.querySelectorAll('[data-ai-capability="web-search"]')] as HTMLElement[];

beforeEach(() => {
  localStorage.clear();
  __resetWebSearchModeForTest();
  vi.clearAllMocks();
});
afterEach(async () => {
  cleanup();
  localStorage.clear();
  __resetWebSearchModeForTest();
  await new Promise((r) => setTimeout(r, 0));
});

describe('T-364 a) 三个面板的输入卡底行都有联网控件（参数化 3 例）', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))('%s：底行出现 ai-composer-web-search，且位于 data-composer-row 里', (_id, panel) => {
    panel.mount();

    const toggle = (document.body.querySelector('[data-testid="' + COMPOSER_WEB_TESTID + '"]') ||
      null) as HTMLElement | null;
    expect(toggle).not.toBeNull();
    // 位置：就是输入卡那一行的子节点（不是工具区、不是会话区）
    const row = toggle!.closest('[data-composer-row="1"]');
    expect(row).not.toBeNull();
    // 且确实在本面板的输入卡里
    expect(toggle!.closest('[data-testid="' + panel.composer + '"]')).not.toBeNull();
    // 无障碍名带「联网」，不是纯图标
    expect(toggle!.getAttribute('aria-label') || '').toContain(COMPOSER_WEB);
    expect(toggle!.getAttribute('data-web-search-mode')).toBeTruthy();
  });
});

describe('T-364 b) 三处控件来自同一个共享件（源码断言）', () => {
  it('三份面板都 import 并渲染 ComposerWebSearchToggle，且没有第二份实现', () => {
    for (const src of [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      // 三处路径写法不同（同级 / 别名 / 上两级），但模块只有一个
      const fromShared =
        code.includes("from '@/components/ai/ComposerWebSearchToggle'") ||
        code.includes("from './ai/ComposerWebSearchToggle'") ||
        code.includes("from '../../components/ai/ComposerWebSearchToggle'");
      expect(fromShared).toBe(true);
      expect(code).toContain('<ComposerWebSearchToggle');
    }
    // 共享件是唯一实现：联网图标只画在共享件里，面板不得自己再画一颗联网按钮
    const paths = 'M12 2a15.3 15.3 0 0 1 4 10';
    expect(SHARED_SRC.split(paths).length - 1).toBe(1);
    for (const src of [GLOBAL_SRC, INCUBATION_SRC, CREATIVE_SRC]) {
      const code = stripComments(src);
      // 面板不许手写 DOM 标记（标记由共享件自己写，漏接共享件就查不到）
      expect(code).not.toContain('data-ai-capability="web-search"');
      // 面板不许再写第二颗联网按钮（旧的 aria-label / testid 一律 0 命中）
      expect(code).not.toContain('aria-label="联网搜索"');
      expect(code).not.toContain('data-testid="incubation-web-search"');
      // 每个面板只渲染一次共享件
      expect(code.split('<ComposerWebSearchToggle').length - 1).toBe(1);
    }
  });
});

describe('T-364 c) 旧位置 0 命中，且每个面板只有一颗', () => {
  it.each(PANELS.map((p) => [p.id, p] as const))('%s：联网控件全屏只有 1 颗，且不在工具区/会话区', (_id, panel) => {
    panel.mount();
    const all = webToggles();
    // 「挪走」不是「复制」：整屏只允许一颗
    expect(all.length).toBe(1);
    const only = all[0];
    // 旧位置断言：不许出现在工具区（data-ai-region="tools"）或头部
    expect(only.closest('[data-ai-region="tools"]')).toBeNull();
    expect(only.closest('[data-ai-region="header"]')).toBeNull();
    // 孵化那颗旧的 testid 已随工具区开关一起删除
    expect(document.body.querySelector('[data-testid="incubation-web-search"]')).toBeNull();
  });

  it('全局面板的工具区不再有 web 那一项（源码 0 命中）', () => {
    const code = stripComments(GLOBAL_SRC);
    expect(code).not.toContain("key: 'web',");
    expect(code).not.toContain('webSearchMode: s.webSearchMode');
  });

  it('孵化工具区不再有联网按钮（源码 0 命中）', () => {
    const code = stripComments(INCUBATION_SRC);
    expect(code).not.toContain('incubation-web-search');
    expect(code).not.toContain('handleToggleWebSearch');
  });
});

describe('T-364 d) 请求体 web_search 三态（开 / 关 / 自判）', () => {
  it('强制→true、关→false、自判→不传', () => {
    expect(webSearchPayload('on')).toBe(true);
    expect(webSearchPayload('off')).toBe(false);
    expect(webSearchPayload('auto')).toBeUndefined();
  });

  it('点击一次换到下一档：自判 → 强制 → 关 → 自判', () => {
    expect(nextWebSearchMode('auto')).toBe('on');
    expect(nextWebSearchMode('on')).toBe('off');
    expect(nextWebSearchMode('off')).toBe('auto');
  });

  it('三处调用点都把三态映射进请求体（源码断言，防"D 档硬编码 true"）', () => {
    // 创作：ChapterEditor → aiApi（webSearch）
    expect(stripComments(readSrc('views/editor/ChapterEditor.tsx'))).toContain('webSearch: webSearchPayload(webSearchMode)');
    // 孵化：AICopilotPanel → runAssistantChat
    expect(stripComments(INCUBATION_SRC)).toContain('webSearch: webSearchPayload(webSearchMode)');
    // 全局：入口 3 处
    const g = stripComments(GLOBAL_SRC);
    const hits = (g.match(/webSearch: webSearchPayload\(webSearchMode\)/g) || []).length;
    expect(hits).toBe(3);
  });
});

describe('T-364 e) 状态持久化共用一个存储键', () => {
  it('写入的是同一个键 ai_panel_web_search，读回同值', () => {
    writeWebSearchMode('on');
    expect(localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('on');
    expect(readWebSearchMode()).toBe('on');
    writeWebSearchMode('off');
    expect(localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('off');
    expect(readWebSearchMode()).toBe('off');
  });

  it('两个读同一 store 的组件任何一处切换，另一处立刻同值（不是各存一份）', () => {
    const seen: string[] = [];
    const ProbeA = () => {
      const [mode] = useWebSearchMode();
      seen.push('A:' + mode);
      return <span data-testid="probe-a">{mode}</span>;
    };
    const ProbeB = () => {
      const [mode] = useWebSearchMode();
      seen.push('B:' + mode);
      return <span data-testid="probe-b">{mode}</span>;
    };
    const Harness = () => {
      const [mode, setMode] = useWebSearchMode();
      return (
        <>
          <button type="button" data-testid="probe-set" onClick={() => setMode(nextWebSearchMode(mode))}>
            set
          </button>
          <ProbeA />
          <ProbeB />
        </>
      );
    };
    render(<Harness />);
    expect(screen.getByTestId('probe-a').textContent).toBe('auto');
    expect(screen.getByTestId('probe-b').textContent).toBe('auto');
    act(() => {
      fireEvent.click(screen.getByTestId('probe-set'));
    });
    expect(screen.getByTestId('probe-a').textContent).toBe('on');
    expect(screen.getByTestId('probe-b').textContent).toBe('on');
    expect(localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('on');
  });

  it('三份面板源码里没有各自的私有键（旧的 incubate_copilot_web_search 已消失）', () => {
    expect(stripComments(INCUBATION_SRC)).not.toContain('incubate_copilot_web_search');
    expect(stripComments(INCUBATION_SRC)).toContain('useWebSearchMode');
    expect(stripComments(readSrc('views/editor/ChapterEditor.tsx'))).toContain('useWebSearchMode');
    expect(stripComments(GLOBAL_SRC)).toContain('useWebSearchMode');
  });
});

describe('T-364 f) 文案与图标一致', () => {
  it('三个面板底行那颗的文案/提示逐字来自 plainCopy，同一句', () => {
    for (const panel of PANELS) {
      panel.mount();
      const toggle = document.body.querySelector('[data-testid="' + COMPOSER_WEB_TESTID + '"]') as HTMLElement;
      const label = toggle.getAttribute('aria-label') || '';
      expect(label.startsWith(COMPOSER_WEB + ' · ')).toBe(true);
      const state = toggle.getAttribute('data-web-search-mode');
      const expected = state === 'on' ? COMPOSER_WEB_STATE_FORCE : state === 'off' ? COMPOSER_WEB_STATE_OFF : COMPOSER_WEB_STATE_AUTO;
      expect(label).toBe(COMPOSER_WEB + ' · ' + expected);
      // tooltip 同源：data-tooltip 里也带「联网」
      expect(toggle.getAttribute('data-tooltip') || '').toContain(COMPOSER_WEB);
      // 图标同一份：控件里只有一个 svg，且与共享件的 path 一致
      const svgs = toggle.querySelectorAll('svg');
      expect(svgs.length).toBe(1);
      expect(svgs[0].querySelector('path')?.getAttribute('d')).toBe('M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z');
      cleanup();
      document.body.innerHTML = '';
    }
  });
});

describe('T-364 g) 窄屏 320px 底行不溢出（结构契约）', () => {
  it('控件定宽上限 + nowrap，行容器 minWidth:0 且允许换行', () => {
    // 像素级只能靠真浏览器量（见交付报告的三张截图）；这里锁住"不溢出"的成因：
    const creative = stripComments(CREATIVE_SRC);
    expect(creative).toContain('afterAttach={');
    // 控件自身：不换行、宽度有上限、不参与压缩
    expect(SHARED_SRC).toContain('whiteSpace:');
    expect(SHARED_SRC).toContain('maxWidth: 148');
    expect(SHARED_SRC).toContain('flexShrink: 0');
    // 行：左右两组都用 minWidth: 0（flex 项能缩，才不会把 320px 顶破）
    const anatomy = readSrc('components/ai/AiPanelAnatomy.tsx');
    expect(anatomy).toContain('minWidth: 0');
    expect(anatomy).toContain('data-composer-row');

    // 真挂载一例，量一下文本长度上限：底行那颗的字面量必须短（最长 6 个字符 + 分隔符）
    PANELS[2].mount();
    const toggle = document.body.querySelector('[data-testid="' + COMPOSER_WEB_TESTID + '"]') as HTMLElement;
    const text = (toggle.textContent || '').trim();
    expect(text.length).toBeLessThanOrEqual(8);
    const style = toggle.getAttribute('style') || '';
    expect(style).toContain('nowrap');
  });
});

describe('T-364 共享能力清单登记', () => {
  it('webSearch 登记为 shared：owner 是共享件，三面板都必需（无豁免）', () => {
    const spec = AI_PANEL_CAPABILITIES.find((c) => c.key === 'web-search');
    expect(spec).toBeTruthy();
    expect(spec!.owner).toBe('components/ai/ComposerWebSearchToggle.tsx');
    expect(spec!.dom).toEqual({ kind: 'capability', value: 'web-search' });
    for (const panel of ['global', 'incubation', 'creative'] as const) {
      expect(capabilityExemption(spec!, panel)).toBeNull();
      expect(requiredCapabilities(panel).some((c) => c.key === 'web-search')).toBe(true);
    }
  });
});
