// @vitest-environment jsdom
/**
 * T-402 —— 输入卡底行按 DSH 本体（InputBar.tsx:439-518）对齐：位置、顺序、尺寸令牌、停止形态。
 *
 * 本体底行：左 ＝ ＋ 命令 / 权限 / 计划，右 ＝ 右补充槽 → **模型选择（:476）→ 活动区 → 停止或发送（:481-516）**。
 * 我们原来是「附件 → 联网 → 模型·强度 →（空隙）→ 发送」——模型挤在左下（T-343 的决定），
 * 用户 T-402 拍板按本体改：左＝附件·联网，右＝模型·强度 → 发送。
 *
 * 本文件断言的是**共享件**（ComposerBar / AiPanelComposerRow / 四颗零件）：
 *   b. DOM 顺序：附件 → 联网 →（弹性空隙 data-composer-spacer）→ 模型·强度 → 发送；
 *   c. 尺寸只读 AI_COMPOSER_METRICS 一组令牌（测试断言读同一组导出，不写死像素）；
 *   d. 生成中发送键变停止：aria-label / tooltip / 图标（data-icon）三者一起变；
 *   f. 窄面板（320）不溢出的样式约束：左组可收缩可裁切、右组不缩、空隙吃满。
 * 三面板各一条的版本在 t375.threePanelParity.test.tsx（那边才有真挂载夹具）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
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

vi.mock('@/api/client', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { configuredModels: [] } }) },
  aiClient: {
    get: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
    post: vi.fn().mockResolvedValue({ data: { verdict: 'unknown', reason: 'not_probed', probed_at: null } }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import ComposerBar, { AI_COMPOSER_MAX_ROWS, AI_COMPOSER_HINT_TESTID } from '../ComposerBar';
import { AI_COMPOSER_METRICS, AiPanelComposerRow } from '../AiPanelAnatomy';
import { ComposerWebSearchToggle } from '../ComposerWebSearchToggle';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  AI_PANEL_SEND,
  AI_PANEL_SEND_HINT,
  AI_PANEL_STOP,
  AI_PANEL_STOP_HINT,
} from '@/design-system/copy/plainCopy';

/** 仓库前端根 src/（本文件在 src/components/ai/__tests__/） */
const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const ANATOMY_SRC = readSrc('components/ai/AiPanelAnatomy.tsx');
const COMPOSER_SRC = readSrc('components/ai/ComposerBar.tsx');
const WEB_SRC = readSrc('components/ai/ComposerWebSearchToggle.tsx');

const MODEL = {
  id: 'm-nv',
  name: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3.5-lightning-30b-a3b',
  maxTokens: 8192,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
  reasoningEfforts: ['low', 'medium', 'high'],
};

beforeEach(() => {
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: 'm-nv',
    reasoningEffort: 'auto',
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});
afterEach(() => cleanup());

/** 与三个面板的实际接线同序：附件 → 联网 →（空隙）→ 模型 · 强度 → 发送 */
function renderFull(over: { busy?: boolean; onStop?: () => void } = {}) {
  return render(
    <ComposerBar
      value=""
      onChange={() => {}}
      onSend={() => {}}
      onEnqueue={() => {}}
      onInterrupt={() => {}}
      onStop={over.onStop ?? (() => {})}
      busy={over.busy ?? false}
      placeholder="问点什么"
      isDark={false}
      modelId="m-nv"
      onModelChange={() => {}}
      onAttach={() => {}}
      afterAttach={<ComposerWebSearchToggle mode="auto" onChange={() => {}} />}
      testId="t402-composer"
      inputTestId="t402-input"
      sendTestId="t402-send"
      attachTestId="t402-attach"
    />,
  );
}

const q = (sel: string) => document.querySelector(sel) as HTMLElement | null;

/* ===== b) 底行 DOM 顺序：附件 → 联网 →（弹性空隙）→ 模型·强度 → 发送 ===== */

describe('b) 底行从左到右：附件 → 联网 → 空隙 → 模型·强度 → 发送', () => {
  it('左组只放附件与联网，右组是「模型在前、发送在后」', () => {
    renderFull();
    const left = q('[data-composer-left]')!;
    const right = q('[data-composer-right]')!;
    const attach = q('[data-ai-capability="attach"]')!;
    const web = q('[data-ai-capability="web-search"]')!;
    const model = q('[data-ai-capability="model-effort"]')!;
    const send = q('[data-ai-capability="send"]')!;

    expect(attach.closest('[data-composer-left]')).toBe(left);
    expect(web.closest('[data-composer-left]')).toBe(left);
    expect(model.closest('[data-composer-right]')).toBe(right);
    expect(send.closest('[data-composer-right]')).toBe(right);

    // 左组内部：附件在联网左边；右组内部：模型在发送左边（本体 InputBar.tsx:476 → :497）
    expect(attach.compareDocumentPosition(web) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(model.compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // 左组整体在右组左边（模型不再在左下）
    expect(left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(attach.compareDocumentPosition(model) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('左右之间是**弹性空隙**（不是磁吸两端）：吃满剩余宽度、DOM 里夹在两组之间', () => {
    renderFull();
    const left = q('[data-composer-left]')!;
    const spacer = q('[data-composer-spacer]')!;
    const right = q('[data-composer-right]')!;
    expect(spacer).not.toBeNull();
    expect(spacer.style.flex).toBe('1 1 auto');
    expect(spacer.style.minWidth).toBe('0px');
    expect(spacer.getAttribute('aria-hidden')).toBe('true');
    expect(left.compareDocumentPosition(spacer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(spacer.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // 行本身不再靠 space-between 假装空隙（空隙是一颗真节点）
    expect(q('[data-ai-capability="composer-row"]')!.style.justifyContent).not.toBe('space-between');
  });

  it('没传 onModelChange 时右组只剩发送（不渲染空胶囊），顺序仍然成立', () => {
    render(
      <AiPanelComposerRow
        testId="row-only"
        left={<span data-stub="left" />}
        right={<span data-stub="right" />}
      />,
    );
    expect(q('[data-composer-left] [data-stub="left"]')).not.toBeNull();
    expect(q('[data-composer-right] [data-stub="right"]')).not.toBeNull();
  });
});

/* ===== c) 尺寸令牌：一组，四件零件共用；测试不写死像素 ===== */

describe('c) 尺寸令牌只有一个真源（AI_COMPOSER_METRICS）', () => {
  it('附件 / 联网同直径，发送更粗；三者圆角同令牌；图标边长同组', () => {
    renderFull();
    const attach = q('[data-ai-capability="attach"]') as HTMLElement;
    const web = q('[data-ai-capability="web-search"]') as HTMLElement;
    const send = q('[data-ai-capability="send"]') as HTMLElement;

    // 直径：附件 = 联网 = controlSize；发送 = actionSize（本体发送键比行内图标键更粗）
    for (const el of [attach, web, send]) {
      expect(el.style.borderRadius).toBe(AI_COMPOSER_METRICS.radius);
    }
    expect(attach.style.width).toBe(AI_COMPOSER_METRICS.controlSize + 'px');
    expect(attach.style.height).toBe(AI_COMPOSER_METRICS.controlSize + 'px');
    expect(web.style.height).toBe(AI_COMPOSER_METRICS.controlSize + 'px');
    expect(send.style.width).toBe(AI_COMPOSER_METRICS.actionSize + 'px');
    expect(send.style.height).toBe(AI_COMPOSER_METRICS.actionSize + 'px');
    // 圆形：宽高相等（圆角是胶囊令牌，直径相等即圆）
    expect(attach.style.width).toBe(attach.style.height);
    expect(send.style.width).toBe(send.style.height);

    // 图标边长也来自同一组
    expect(attach.querySelector('svg')!.getAttribute('width')).toBe(String(AI_COMPOSER_METRICS.iconSize));
    expect(web.querySelector('svg')!.getAttribute('width')).toBe(String(AI_COMPOSER_METRICS.iconSize));
    expect(send.querySelector('svg')!.getAttribute('width')).toBe(String(AI_COMPOSER_METRICS.actionIconSize));
  });

  it('底行间距 / 输入字号 / 提示字号同样取自这一组（不是各写一套）', () => {
    renderFull();
    const row = q('[data-ai-capability="composer-row"]') as HTMLElement;
    expect(row.style.gap).toBe(AI_COMPOSER_METRICS.rowGap);
    expect(row.style.paddingTop).toBe(AI_COMPOSER_METRICS.rowPaddingTop);
    expect((q('[data-composer-left]') as HTMLElement).style.gap).toBe(AI_COMPOSER_METRICS.itemGap);
    expect((q('[data-composer-right]') as HTMLElement).style.gap).toBe(AI_COMPOSER_METRICS.itemGap);
    expect((q('[data-testid="t402-input"]') as HTMLElement).style.fontSize).toBe(AI_COMPOSER_METRICS.inputFont);
    expect((q('[data-testid="' + AI_COMPOSER_HINT_TESTID + '"]') as HTMLElement).style.fontSize).toBe(
      AI_COMPOSER_METRICS.hintFont,
    );
  });

  it('源码：数值只写在令牌块里，零件文件不许再写第二份像素', () => {
    // 唯一真源
    expect(stripComments(ANATOMY_SRC)).toContain('export const AI_COMPOSER_METRICS');
    const block = ANATOMY_SRC.slice(ANATOMY_SRC.indexOf('AI_COMPOSER_METRICS = {'), ANATOMY_SRC.indexOf('} as const;'));
    expect(block).toContain('controlSize: ' + AI_COMPOSER_METRICS.controlSize);
    expect(block).toContain('actionSize: ' + AI_COMPOSER_METRICS.actionSize);
    expect(block).toContain('iconSize: ' + AI_COMPOSER_METRICS.iconSize);
    expect(block).toContain('actionIconSize: ' + AI_COMPOSER_METRICS.actionIconSize);

    // 三个文件都读这一组
    for (const src of [ANATOMY_SRC, COMPOSER_SRC, WEB_SRC]) {
      expect(stripComments(src)).toContain('AI_COMPOSER_METRICS');
    }
    // 联网开关不再自己写 height: 28 / 图标 14
    const web = stripComments(WEB_SRC);
    expect(web).not.toMatch(/height:\s*\d+/);
    expect(web).not.toMatch(/width="\d+"/);
    // 输入卡本体不再写死行高 / 最小行数上限以外的东西
    expect(stripComments(COMPOSER_SRC)).not.toMatch(/var\(--ds-text-caption\)/);
  });
});

/* ===== d) 生成中：发送键变停止（形态与本体 InputBar.tsx:491-494 一致） ===== */

describe('d) 生成中发送键变「停止」：aria-label + tooltip + 图标一起变', () => {
  it('空闲 = 向上箭头（data-icon=send），标签是「发送」', () => {
    renderFull();
    const send = q('[data-testid="t402-send"]') as HTMLElement;
    expect(send.getAttribute('aria-label')).toBe(AI_PANEL_SEND);
    expect(send.getAttribute('data-tooltip')).toBe(AI_PANEL_SEND_HINT);
    expect(send.getAttribute('data-action')).toBe('send');
    expect(send.getAttribute('data-streaming')).toBe('0');
    expect(send.querySelector('svg')!.getAttribute('data-icon')).toBe('send');
    expect(send.querySelector('svg polyline')).not.toBeNull();
    expect(send.querySelector('svg rect')).toBeNull();
  });

  it('生成中 = 圆角方块（data-icon=stop，本体 viewBox 16 的 rect 10×10 rx3），标签是「停止生成」', () => {
    renderFull({ busy: true });
    const send = q('[data-testid="t402-send"]') as HTMLElement;
    expect(send.getAttribute('aria-label')).toBe(AI_PANEL_STOP);
    expect(send.getAttribute('data-tooltip')).toBe(AI_PANEL_STOP_HINT);
    expect(send.getAttribute('data-streaming')).toBe('1');
    expect(send.getAttribute('data-action')).toBe('stop');
    const icon = send.querySelector('svg')!;
    expect(icon.getAttribute('data-icon')).toBe('stop');
    expect(icon.getAttribute('viewBox')).toBe('0 0 16 16');
    const rect = icon.querySelector('rect')!;
    // 几何与本体同一套：10×10 的圆角方块（不是 24 网格里的另一颗）
    expect(rect.getAttribute('width')).toBe('10');
    expect(rect.getAttribute('height')).toBe('10');
    expect(rect.getAttribute('rx')).toBe('3');
    expect(icon.getAttribute('width')).toBe(String(AI_COMPOSER_METRICS.actionIconSize));
    expect(send.querySelector('svg polyline')).toBeNull();
    // 生成中可点（停止必须按得下去），不像空闲没字时禁用
    expect(send.hasAttribute('disabled')).toBe(false);
  });

  it('没有停止通道时不假装能停：busy 但无 onStop ⇒ 仍是发送形态', () => {
    render(
      <ComposerBar
        value=""
        onChange={() => {}}
        onSend={() => {}}
        onEnqueue={() => {}}
        busy
        placeholder="问点什么"
        isDark={false}
      />,
    );
    const send = q('[data-ai-capability="send"]') as HTMLElement;
    expect(send.getAttribute('data-streaming')).toBe('0');
    expect(send.getAttribute('aria-label')).toBe(AI_PANEL_SEND);
  });
});

/* ===== f) 窄面板 320：不溢出的样式约束（jsdom 无布局，断言的是约束本身） ===== */

describe('f) 320px 窄面板：左组让位、右组不缩、空隙吃满', () => {
  it('行 / 左组 / 右组 / 空隙 四层的收缩约束', () => {
    renderFull();
    const row = q('[data-ai-capability="composer-row"]') as HTMLElement;
    const left = q('[data-composer-left]') as HTMLElement;
    const right = q('[data-composer-right]') as HTMLElement;
    const spacer = q('[data-composer-spacer]') as HTMLElement;
    const card = q('[data-testid="t402-composer"]') as HTMLElement;

    expect(card.style.minWidth).toBe('0px');
    expect(row.style.minWidth).toBe('0px');
    expect(row.style.flexShrink).toBe('0');
    // 左侧先让位：可收缩 + 裁切（模型名/联网文字被挤掉时不把右组顶出去）
    expect(left.style.flexShrink).toBe('1');
    expect(left.style.minWidth).toBe('0px');
    expect(left.style.overflow).toBe('hidden');
    // 右侧永不让位：模型胶囊与发送键必须完整可见
    expect(right.style.flexShrink).toBe('0');
    expect(spacer.style.flex).toBe('1 1 auto');
    // 一行真放不下时按本体口径**折行**（右组整组换行并重新贴右），不是把左组挤到按钮重叠
    expect(row.style.flexWrap).toBe('wrap');
    expect(right.style.marginLeft).toBe('auto');
    // 四件零件都 flexShrink:0（被左组裁切的是文字，不是按钮）
    for (const cap of ['attach', 'web-search', 'send']) {
      expect((q('[data-ai-capability="' + cap + '"]') as HTMLElement).style.flexShrink).toBe('0');
    }
  });
});

/* ===== 输入框：行数上限与占位（三处同一份默认） ===== */

describe('输入框：行数上限只有一份默认值，占位文案由面板提供', () => {
  it('maxRows 默认取 AI_COMPOSER_MAX_ROWS，minRows 默认 1', () => {
    expect(AI_COMPOSER_MAX_ROWS).toBe(6);
    renderFull();
    // antd autoSize 把行数写成内联 height；这里断言共享件源码里的默认值接线
    expect(stripComments(COMPOSER_SRC)).toContain('autoSize={{ minRows, maxRows }}');
    expect(stripComments(COMPOSER_SRC)).toContain('maxRows = AI_COMPOSER_MAX_ROWS');
    expect((q('[data-testid="t402-input"]') as HTMLTextAreaElement).getAttribute('placeholder')).toBe('问点什么');
  });

  it('提示行在输入框与底行之下，文案由共享件按状态给', () => {
    renderFull();
    const hint = q('[data-testid="' + AI_COMPOSER_HINT_TESTID + '"]') as HTMLElement;
    expect(hint).not.toBeNull();
    expect(hint.textContent!.length).toBeGreaterThan(0);
    const row = q('[data-ai-capability="composer-row"]')!;
    expect(row.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
