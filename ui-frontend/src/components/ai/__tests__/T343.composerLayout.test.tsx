// @vitest-environment jsdom
/**
 * T-343 o/p/q/r：模型选择搬进输入框（顶栏不再有），附件/发送改成图标按钮。
 *
 * DOM 断言走真实的壳 + 真实零件（AssistantShell / AiPanelComposerRow / AiPanelModelBar /
 * AiPanelAttachButton / AiPanelSendButton）—— 与全局面板的接线顺序逐字相同；
 * 「全局面板确实这么接」由同文件的源码断言锁（该面板 7000+ 行，仓内既有测试都不整棵挂载）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}

// aiClient 也给桩（T-358 探针走 aiClient）：固定判「未检测」，让 p 段的档位表由
// 模型声明唯一决定，不依赖"桩崩了"这种偶然状态。
vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn().mockResolvedValue({
      data: {
        configuredModels: [
          { id: 'm-nv', config_id: 'm-nv', model_id: 'm-nv', provider: 'nvidia', reasoning_efforts: [] },
        ],
      },
    }),
  },
  aiClient: {
    get: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
    post: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import { AssistantShell } from '../AssistantShell';
import {
  AiPanelComposerRow,
  AiPanelModelBar,
  AiPanelAttachButton,
  AiPanelSendButton,
  AiPanelTitle,
} from '../AiPanelAnatomy';
import { shortModelLabel } from '../AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  AI_PANEL_ATTACH,
  AI_PANEL_ATTACH_HINT,
  AI_PANEL_SEND,
  AI_PANEL_SEND_HINT,
  AI_PANEL_STOP,
  AI_PANEL_STOP_HINT,
} from '@/design-system/copy/plainCopy';

/** 仓库前端根 src/（本文件在 src/components/ai/__tests__/） */
const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');

const MODEL = {
  id: 'm-nv',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  // T-358 §6：未检测时按模型声明渲染档位。p 段要选「高」，这个模型就得声明低/中/高
  // （未声明 + 未检测时只有一档「想」，见 AIModelControl.genericEffort.test.tsx）。
  reasoningEfforts: ['low', 'medium', 'high'],
};

function setModel(effort = 'auto') {
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm-nv',
    reasoningEffort: effort,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
}

/**
 * 与全局面板逐字相同的接法：顶栏只放标题，输入区底行**左＝附件**、
 * **右＝模型+强度 → 发送**（T-402 按 DSH 本体镜像后就是这个分组，
 * 见 docs/audit/t402-composer-parity.md；T-343 当时把模型放在左侧，已被 T-402 取代）。
 */
function renderPanel(width: number) {
  return render(
    <AssistantShell
      width={width}
      onClose={() => {}}
      title={<AiPanelTitle context="当前页面" />}
      composer={
        <AiPanelComposerRow
          testId="composer-row"
          left={
            <AiPanelAttachButton
              testId="composer-attach"
              label={AI_PANEL_ATTACH}
              hint={AI_PANEL_ATTACH_HINT}
              onClick={() => {}}
            />
          }
          right={
            <>
              <AiPanelModelBar isDark={false} modelId="m-nv" showStatus={false} composer />
              <AiPanelSendButton
                testId="composer-send"
                disabled
                onClick={() => {}}
                sendLabel={AI_PANEL_SEND}
                stopLabel={AI_PANEL_STOP}
                sendHint={AI_PANEL_SEND_HINT}
                stopHint={AI_PANEL_STOP_HINT}
              />
            </>
          }
        />
      }
    >
      <div />
    </AssistantShell>,
  );
}

beforeEach(() => {
  cleanup();
  setModel();
});

describe('T-343 o) 顶栏不含模型控件，输入区含 附件 / 模型+强度 / 发送', () => {
  it('header 里没有模型控件，composer 里三件齐全且顺序是 附件 → 模型 → 发送', () => {
    renderPanel(800);
    const header = screen.getByTestId('assistant-shell-header');
    expect(header.querySelector('[data-testid="ai-panel-model-bar"]')).toBeNull();
    expect(header.querySelector('[data-testid="model-select-trigger"]')).toBeNull();

    const composer = screen.getByTestId('assistant-shell-composer');
    const attach = screen.getByTestId('composer-attach');
    const modelBar = composer.querySelector('[data-testid="ai-panel-model-bar"]') as HTMLElement;
    const send = screen.getByTestId('composer-send');
    expect(modelBar).not.toBeNull();
    // 顺序：附件在模型左边（左组 → 右组），模型在发送左边（同属右组，T-402）
    const order = Array.from(composer.querySelectorAll('[data-testid="composer-attach"], [data-testid="ai-panel-model-bar"], [data-testid="composer-send"]'))
      .map((el) => el.getAttribute('data-testid'));
    expect(order).toEqual(['composer-attach', 'ai-panel-model-bar', 'composer-send']);
    expect(attach.compareDocumentPosition(send)).toBeTruthy();
  });

  it('全局面板源码：不再接 statusSlot，模型控件在输入区里（源码守卫）', () => {
    const src = readSrc('components/GlobalAIAssistant.tsx');
    expect(src).not.toContain('statusSlot=');
    /* T-375：输入卡本体改成三处共享的 ComposerBar，那一排（附件 / 模型+强度 / 发送）
       不再由本文件手拼 —— 「模型控件在输入区里」因此改为断言 modelId/onModelChange
       交给 ComposerBar（它渲染的就是同一颗 AiPanelModelBar）。 */
    const composerIdx = src.indexOf('<ComposerBar');
    expect(composerIdx).toBeGreaterThan(-1);
    const block = src.slice(composerIdx, src.indexOf('/>', composerIdx));
    expect(block).toMatch(/modelId=\{.*currentModelId.*\}/);
    expect(block).toMatch(/onModelChange=\{.*(?:setCurrentModel|handleChatModelChange).*\}/);
    expect(src).not.toContain('<AiPanelComposerRow');
    expect(src).toContain('composer');
  });
});

describe('T-343 p) 收起态「模型短名 · 强度」，点开能选模型与强度', () => {
  it('短名归一：去掉规格后缀，保留供应商前缀', () => {
    expect(shortModelLabel('nvidia/nemotron-3.5-lightning-30b-a3b')).toBe('nvidia/nemotron-3.5');
    expect(shortModelLabel('deepseek-v4-flash-0731')).toBe('deepseek-v4');
    expect(shortModelLabel('qwen2.5:7b')).toBe('qwen2.5:7b');
    expect(shortModelLabel('')).toBe('');
  });

  it('收起态显示 模型短名 · 自动；点开有模型段与强度段；选高强度后收起态更新', async () => {
    renderPanel(800);
    const trigger = screen.getByTestId('model-select-trigger');
    await waitFor(() => expect(trigger.textContent).toContain('· 自动'));
    expect(trigger.textContent).toContain('nvidia/nemotron-3.5');
    expect(trigger.textContent).not.toContain('lightning');

    fireEvent.click(trigger);
    const section = await screen.findByTestId('model-effort-section');
    expect(section).toBeInTheDocument();
    expect(document.querySelectorAll('[data-testid="model-select-row"]').length).toBeGreaterThan(0);

    const highChip = Array.from(section.querySelectorAll('[data-testid="effort-chip"]'))
      .find((el) => el.getAttribute('data-effort') === 'high') as HTMLElement;
    fireEvent.click(highChip);
    await waitFor(() => expect(screen.getByTestId('effort-current-label').getAttribute('data-effort')).toBe('high'));
    expect(screen.getByTestId('model-select-trigger').textContent).toContain('· 高');
  });
});

describe('T-343 q) 附件与发送是图标按钮（无文字，aria-label 齐全）', () => {
  it('两颗按钮都不渲染文字节点，且都有无障碍名与悬停提示', () => {
    renderPanel(800);
    const attach = screen.getByTestId('composer-attach');
    const send = screen.getByTestId('composer-send');
    for (const btn of [attach, send]) {
      expect(btn.textContent).toBe('');
      expect(btn.getAttribute('data-icon-button')).toBeTruthy();
      expect((btn.getAttribute('aria-label') || '').length).toBeGreaterThan(1);
      expect((btn.getAttribute('data-tooltip') || '').length).toBeGreaterThan(1);
    }
    expect(attach.getAttribute('aria-label')).toBe(AI_PANEL_ATTACH);
    expect(send.getAttribute('aria-label')).toBe(AI_PANEL_SEND);
    expect(send.getAttribute('data-tooltip')).toBe(AI_PANEL_SEND_HINT);
    // 圆形图标按钮：宽高相等且走胶囊圆角令牌
    expect(send.style.width).toBe(send.style.height);
    expect(attach.style.width).toBe(attach.style.height);
    expect(send.style.borderRadius).toBe('var(--ds-radius-pill)');
  });

  it('生成中变「停止生成」，仍然没有文字', () => {
    render(
      <AiPanelSendButton
        testId="stop-btn"
        streaming
        onClick={() => {}}
        sendLabel={AI_PANEL_SEND}
        stopLabel={AI_PANEL_STOP}
        sendHint={AI_PANEL_SEND_HINT}
        stopHint={AI_PANEL_STOP_HINT}
      />,
    );
    const btn = screen.getByTestId('stop-btn');
    expect(btn.textContent).toBe('');
    expect(btn.getAttribute('aria-label')).toBe(AI_PANEL_STOP);
    expect(btn.getAttribute('data-tooltip')).toBe(AI_PANEL_STOP_HINT);
  });
});

describe('T-343 r) 320px 窄面板不溢出：只显示强度，全名进 tooltip', () => {
  it('窄面板下模型控件压缩为只显示强度', async () => {
    renderPanel(320);
    const trigger = screen.getByTestId('model-select-trigger');
    await waitFor(() => expect(trigger.textContent).toContain('自动'));
    expect(trigger.getAttribute('data-dense')).toBe('1');
    // 模型名整段让位：不显示型号，也不再显示供应商
    expect(trigger.textContent).not.toContain('nemotron');
    expect(trigger.getAttribute('title')).toBe(MODEL.name);
    // 不换行、超了截断（jsdom 无布局，断言的是不溢出的样式约束）
    expect(trigger.style.whiteSpace).toBe('nowrap');
    expect(trigger.style.flexWrap).toBe('nowrap');
    expect(trigger.style.overflow).toBe('hidden');
  });

  it('输入区一行仍是 附件 / 模型 / 发送 三件，且都 flexShrink:0', () => {
    renderPanel(320);
    const row = screen.getByTestId('composer-row');
    expect(row.style.minWidth).toBe('0px');
    for (const id of ['composer-attach', 'composer-send']) {
      expect(screen.getByTestId(id).style.flexShrink).toBe('0');
    }
  });
});
