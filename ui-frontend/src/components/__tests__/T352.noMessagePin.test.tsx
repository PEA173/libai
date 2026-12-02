// @vitest-environment jsdom
/**
 * T-352 —— 消息「固定」功能整体删除（用户消息与 AI 回复都不再有）。
 *
 * 用户原话：「把用户发送出去的消息和ai回复的消息的固定功能删掉」。
 * 「删掉」= 代码里不再有这个东西，不是 CSS 隐藏：
 *   工具条上的固定/取消固定按钮、顶部「已固定 N 条消息」区域、
 *   pinnedMsgIds / togglePinMsg 状态、ai-pinned-* 样式类，全部 0 命中。
 *
 * 做法沿用 t349：真渲染全局面板（createPortal 到 body），把 DOM 上每颗按钮的
 * title / aria-label / 可见文案全捞出来断言；源码侧再钉一遍，防「按钮删了但
 * 状态还活着」这种半截删除。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  const reply = { data: {} };
  const inst: any = {
    get: vi.fn(async () => reply),
    post: vi.fn(async () => reply),
    put: vi.fn(async () => reply),
    delete: vi.fn(async () => reply),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { ...actual, default: inst, aiClient: inst, clientV1: inst };
});

import GlobalAIAssistant from '../GlobalAIAssistant';
import { SESSIONS_KEY, CURRENT_SESSION_KEY } from '../GlobalAIAssistant.types';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');
/** 去掉注释：注释里允许留历史说明，界面文本与代码标识才受管 */
const stripComments = (src: string) =>
  src.replace(/\{\/\*[\s\S]*?\*\/\}/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const AT = '2026-11-02T09:15:00.000Z';

const seedSession = (extra: Record<string, unknown> = {}) => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1',
    title: '',
    summaryTitle: '固定功能回归用例',
    summaryUpdatedAt: AT,
    summaryMessageCount: 2,
    messages: [
      { id: 'm1', role: 'user', content: '帮我找一下这个模型', timestamp: AT, status: 'done', ...extra },
      { id: 'm2', role: 'assistant', content: '好的，我来查。', timestamp: AT, status: 'done', ...extra },
    ],
    createdAt: AT,
    updatedAt: AT,
  }]));
  localStorage.setItem(CURRENT_SESSION_KEY, 's1');
};

const mountPanel = () => {
  useGlobalAIAssistantStore.getState().setOpen(true);
  render(<App><MemoryRouter><GlobalAIAssistant /></MemoryRouter></App>);
};

const allButtonLabels = (): string[] =>
  [...document.querySelectorAll('button')].map((b) =>
    [b.getAttribute('title'), b.getAttribute('aria-label'), (b.textContent || '').trim()]
      .filter(Boolean).join(' | '));

const actionBars = (): HTMLElement[] =>
  [...document.querySelectorAll('.ai-message-actions')] as HTMLElement[];

const barButtons = () =>
  actionBars().map((bar) =>
    [...bar.querySelectorAll('button')].map((b) => b.getAttribute('title') || ''));

beforeEach(() => {
  cleanup();
  localStorage.clear();
  if (!navigator.clipboard) {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn(async () => undefined) },
    });
  }
});

afterEach(() => { cleanup(); });

/* ------------------------------------------------------------------ a */
describe('a 工具条上没有「固定」按钮（DOM 断言，用户消息与 AI 回复都查）', () => {
  it('面板里没有任何一颗按钮的 title / aria / 文案带「固定」', () => {
    seedSession();
    mountPanel();
    const labels = allButtonLabels();
    // 证明看到的是真工具条：其它消息操作还在
    expect(labels.some((l) => l.includes('引用此消息'))).toBe(true);
    expect(labels.some((l) => l === '复制')).toBe(true);
    expect(labels.some((l) => l === '删除')).toBe(true);
    expect(labels.some((l) => l.includes('重新生成'))).toBe(true);
    expect(labels.filter((l) => l.includes('固定'))).toEqual([]);
    // 两条消息（我 / AI）都要有工具条，且都不含固定
    expect(actionBars().length).toBeGreaterThanOrEqual(2);
    for (const titles of barButtons()) {
      expect(titles.some((t) => t.includes('固定'))).toBe(false);
    }
    expect(document.body.textContent || '').not.toContain('固定此消息');
    expect(document.body.textContent || '').not.toContain('取消固定');
  });
});

/* ------------------------------------------------------------------ b */
describe('b 源码里 pin 相关标识 0 保留（不是隐藏）', () => {
  const panel = () => stripComments(read('components/GlobalAIAssistant.tsx'));
  const css = () => read('components/GlobalAIAssistant.css.ts');

  it('面板源码没有 pinnedMsgIds / togglePinMsg / ai-pinned-*', () => {
    const src = panel();
    expect(src).not.toContain('pinnedMsgIds');
    expect(src).not.toContain('setPinnedMsgIds');
    expect(src).not.toContain('togglePinMsg');
    expect(src).not.toContain('ai-pinned');
    expect(src).not.toContain('固定此消息');
    expect(src).not.toContain('取消固定');
    expect(src).not.toContain('已固定');
  });

  it('样式表里 .ai-pinned-messages / .ai-pinned-msg / .ai-pinned-unpin 已整块删除', () => {
    const sheet = css();
    expect(sheet).not.toContain('ai-pinned');
    expect(sheet).not.toContain('固定消息');
  });

  it('同类面板（components/ai、components/incubation）没有第二份固定功能', () => {
    for (const rel of ['components/ai/chat-renderer.tsx', 'components/incubation/AICopilotPanel.tsx']) {
      const src = stripComments(read(rel));
      expect(src).not.toContain('pinnedMsgIds');
      expect(src).not.toContain('固定此消息');
    }
  });
});

/* ------------------------------------------------------------------ c */
describe('c 顶部「已固定 N 条消息」不再渲染；旧 localStorage 残留不报错', () => {
  it('正常会话里没有已固定区域', () => {
    seedSession();
    mountPanel();
    expect(document.querySelector('.ai-pinned-messages')).toBeNull();
    expect(document.body.textContent || '').not.toContain('已固定');
  });

  it('旧数据残留（旧的 pin 键 + 消息上的 pinned 字段）被静默忽略', () => {
    // 旧版本可能的落地点都塞一遍：现在没有任何代码读它们
    localStorage.setItem('global_chat_pinned_msgs', JSON.stringify(['m1', 'm2']));
    localStorage.setItem('ai-panel-pinned-messages', JSON.stringify({ s1: ['m2'] }));
    seedSession({ pinned: true, isPinned: true, pinnedAt: AT });
    expect(() => mountPanel()).not.toThrow();
    // 消息照常渲染（不是被残留数据弄崩或吞掉）
    expect(document.getElementById('msg-m1')).not.toBeNull();
    expect(document.getElementById('msg-m2')).not.toBeNull();
    // 残留数据不会把固定区域召唤回来
    expect(document.querySelector('.ai-pinned-messages')).toBeNull();
    expect(document.body.textContent || '').not.toContain('已固定');
    expect(allButtonLabels().filter((l) => l.includes('固定'))).toEqual([]);
  });
});

/* ------------------------------------------------------------------ d */
describe('d 其它消息操作仍可用（复制 / 引用 / 删除 / 重新生成）', () => {
  it('复制：把消息正文写进剪贴板并提示', async () => {
    seedSession();
    mountPanel();
    const bars = actionBars();
    const lastBar = bars[bars.length - 1];
    const copyBtn = [...lastBar.querySelectorAll('button')].find((b) => b.getAttribute('title') === '复制');
    expect(copyBtn).toBeTruthy();
    fireEvent.click(copyBtn!);
    await new Promise((r) => setTimeout(r, 50));
    // 最后一条是 AI 回复：复制的就是 AI 的正文
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('好的，我来查。');
  });

  it('引用：引用条带出消息片段', () => {
    seedSession();
    mountPanel();
    const quoteBtn = [...document.querySelectorAll('button')].find((b) => b.getAttribute('title') === '引用此消息');
    expect(quoteBtn).toBeTruthy();
    fireEvent.click(quoteBtn!);
    expect(document.body.textContent || '').toContain('帮我找一下这个模型');
  });

  it('删除：消息从 DOM 消失（且不会顺手报错）', () => {
    seedSession();
    mountPanel();
    expect(document.getElementById('msg-m2')).not.toBeNull();
    const delBtn = [...document.querySelectorAll('.ai-message-actions button[title="删除"]')];
    expect(delBtn.length).toBeGreaterThan(0);
    fireEvent.click(delBtn[delBtn.length - 1]);
    expect(document.getElementById('msg-m2')).toBeNull();
  });

  it('重新生成按钮仍在且可用', () => {
    seedSession();
    mountPanel();
    const regen = [...document.querySelectorAll('button')].find((b) => (b.getAttribute('title') || '').includes('重新生成'));
    expect(regen).toBeTruthy();
    expect((regen as HTMLButtonElement).disabled).toBe(false);
  });
});

/* ------------------------------------------------------------------ e */
describe('e 删掉 pin 后工具条没有空位 / 错位', () => {
  it('每一条工具条里的每个子节点都是带 title 的按钮（不留占位空格子）', () => {
    seedSession();
    mountPanel();
    const bars = actionBars();
    expect(bars.length).toBeGreaterThanOrEqual(2);
    for (const bar of bars) {
      const children = [...bar.children] as HTMLElement[];
      expect(children.length).toBeGreaterThan(0);
      for (const child of children) {
        expect(child.tagName).toBe('BUTTON');
        expect((child.getAttribute('title') || '').trim().length).toBeGreaterThan(0);
        // 没有空壳 / 隐藏占位
        expect(child.textContent || '').toBe('');
        expect(child.getAttribute('aria-hidden')).not.toBe('true');
      }
    }
  });

  it('按钮数量就是删掉 pin 后的实际数量（含 P0-10 分叉为 5 颗），间距规则未被改动', () => {
    seedSession();
    mountPanel();
    const bars = barButtons();
    // 用户消息：引用 / 分叉 / 复制 / 删除 / 编辑；AI 消息：引用 / 分叉 / 复制 / 删除 / 重新生成
    expect(bars[0].length).toBe(5);
    expect(bars[0][0]).toBe('引用此消息');
    expect(bars[0][1]).toContain('从这里分叉');
    expect(bars[0][2]).toBe('复制');
    expect(bars[0][3]).toBe('删除');
    expect(bars[bars.length - 1].length).toBe(5);
    expect(bars[bars.length - 1][0]).toBe('引用此消息');
    expect(bars[bars.length - 1][1]).toContain('从这里分叉');
    expect(bars[bars.length - 1][2]).toBe('复制');
    expect(bars[bars.length - 1][3]).toBe('删除');
    // 间距仍由 flex gap 统一给（没有为「少一颗按钮」加 margin / 空 div 补偿）
    const sheet = read('components/GlobalAIAssistant.css.ts');
    const actionsBlock = sheet.slice(sheet.indexOf('.ai-message-actions {'));
    const gapRule = actionsBlock.slice(0, actionsBlock.indexOf('}'));
    expect(gapRule).toContain('display: flex');
    expect(gapRule).toContain('gap: 2px');
    expect(actionsBlock.slice(0, 300)).not.toContain('nth-child');
  });
});
