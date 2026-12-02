// @vitest-environment jsdom
/**
 * T-396（T-393 遗留）：创作面板的工具进度一有动静就拉审批工单。
 *
 * 病史：T-393 只把「发消息 + 工具动静 → nudgeApprovalPull()」接进了全局面板；
 * 创作面板（AIChatPanel）不在名单里，于是这里的写权限审批卡只能等 4 秒一轮的稳态轮询，
 * 首卡最坏要 4s+。本文件钉住两件事：
 *   ① 源码断言：文件真的从 AIWriteApprovalHost 导出里取了这个函数，且在"工具条目变化"
 *      的那条 effect 里调用它（不是写在注释里、不是只 import 不用）；
 *   ② 行为断言：给面板一条带工具调用的消息，窗口上真的出现唤醒事件。
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeAll, afterEach } from 'vitest';
import { render, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(async () => ({ data: {} })),
    post: vi.fn(async () => ({ data: {} })),
  },
  zhErr: (e: unknown) => String(e),
}));

import AIChatPanel from '../AIChatPanel';
import { APPROVAL_NUDGE_EVENT } from '@/components/ai/AIWriteApprovalHost';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

afterEach(() => cleanup());

const theme = {
  bg: 'var(--ds-bg)', cardBg: 'var(--ds-surface)', border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)', textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)', accent: 'var(--ds-accent)', accentHover: 'var(--ds-accent-hover)',
};

const baseProps = {
  theme: theme as any,
  isDark: false,
  selectedModel: 'm1',
  setSelectedModel: () => {},
  models: [{ id: 'm1', name: '测试模型', model: 'test-model', provider: 'local' }],
  handleModelChange: () => {},
  connectionStatus: 'success' as const,
  connectionMessage: '已连接',
  modelConfigOpen: false,
  setModelConfigOpen: () => {},
  setAiMessages: (() => {}) as any,
  aiInput: '',
  setAiInput: () => {},
  aiLoading: false,
  handleSendMessage: async () => {},
  handleClearChatHistory: async () => {},
  navigate: () => {},
  referenceNovelIds: [],
  setReferenceNovelIds: () => {},
  webSearchMode: 'off' as const,
  setWebSearchMode: () => {},
};

const msg = (id: string, toolCount: number) => ({
  id,
  role: 'assistant' as const,
  content: '正在查你的作品列表',
  timestamp: '2026-10-26T00:00:00.000Z',
  isStreaming: true,
  toolCalls: Array.from({ length: toolCount }, (_, i) => ({
    id: 'call-' + i,
    name: 'novel_list',
    status: 'done',
    arguments: {},
  })) as any,
});

describe('T-396 创作面板 nudge', () => {
  it('源码断言：工具动静处调了 nudgeApprovalPull（不是只 import）', () => {
    const src = readFileSync(resolve(__dirname, '../AIChatPanel.tsx'), 'utf-8');
    expect(src).toContain("from '../../components/ai/AIWriteApprovalHost'");
    expect(src).toContain('nudgeApprovalPull');
    // 调用必须发生在 aiMessages 的 effect 里、且与工具条目数量绑定
    expect(src).toMatch(/toolCalls\?\.length/);
    const effectBlock = src.slice(src.indexOf('toolActivityRef'));
    expect(effectBlock.slice(0, 600)).toContain('nudgeApprovalPull()');
  });

  it('行为断言：工具条目变多 ⇒ 窗口上真的出现唤醒事件', async () => {
    const nudges: string[] = [];
    const onNudge = (e: Event) => nudges.push(e.type);
    window.addEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    try {
      const { rerender } = render(
        <AIChatPanel {...(baseProps as any)} aiMessages={[msg('a1', 0)] as any} />,
      );
      expect(nudges.length, '没有工具动静时不该乱叫醒').toBe(0);

      act(() => {
        rerender(<AIChatPanel {...(baseProps as any)} aiMessages={[msg('a1', 1)] as any} />);
      });
      expect(nudges, '工具一有动静必须叫醒审批宿主').toEqual([APPROVAL_NUDGE_EVENT]);
    } finally {
      window.removeEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    }
  });
});
