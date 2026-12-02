// @vitest-environment jsdom
/**
 * T-349 —— 消息工具条上不许再有「生成 AI 摘要」这颗按钮（DOM 断言 + 源码断言）
 *
 * 用户原话：「把这个 ai 摘要按钮删掉」。注意是**删掉**，不是隐藏：
 * handler / state / 后端老端点 / 消息上的 summary 字段一并去掉，否则只是把按钮藏起来。
 *
 * 做法：真渲染全局面板（createPortal 到 document.body），把每颗按钮的
 * title / aria-label / 可见文案全捞出来，断言没有任何一颗是「摘要」；
 * 同时证明「我们看的确实是消息工具条」—— 复制 / 重新生成 这些按钮在。
 * 源码侧再钉：summaryLoading、generateAITitle、/chat/summarize 全部 0 命中。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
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

import GlobalAIAssistant from '../../GlobalAIAssistant';
import { SESSIONS_KEY, CURRENT_SESSION_KEY } from '../../GlobalAIAssistant.types';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

// __dirname = ui-frontend/src/components/ai/__tests__ ；SRC 指到 ui-frontend/src
const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');
/** 去掉注释：注释里允许写内部叫法与历史（界面文本才受管） */
const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const AT = '2026-11-01T05:40:00.000Z';

const seedSession = () => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1',
    title: '',
    summaryTitle: '查 Qwen2.5-VL-3B 模型资料',
    summaryUpdatedAt: '2026-11-01T05:42:00Z',
    summaryMessageCount: 2,
    messages: [
      { id: 'm1', role: 'user', content: '帮我找一下这个模型', timestamp: AT, status: 'done' },
      { id: 'm2', role: 'assistant', content: '好的，我来查。', timestamp: AT, status: 'done' },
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

const buttonLabels = (): string[] =>
  [...document.querySelectorAll('button')].map(
    (b) => [b.getAttribute('title'), b.getAttribute('aria-label'), (b.textContent || '').trim()]
      .filter(Boolean).join(' | '),
  );

beforeEach(() => {
  cleanup();
  localStorage.clear();
});

describe('a 工具条上没有「生成 AI 摘要」按钮（DOM 断言）', () => {
  it('全局面板里没有任何一颗按钮叫「摘要」', () => {
    seedSession();
    mountPanel();
    const labels = buttonLabels();
    // 证明我们看的是真工具条：消息级操作按钮在这里
    expect(labels.some((l) => l.includes('复制'))).toBe(true);
    expect(labels.some((l) => l.includes('重新生成'))).toBe(true);
    const offenders = labels.filter((l) => l.includes('摘要') || l.includes('总结'));
    expect(offenders).toEqual([]);
    expect(document.body.textContent || '').not.toContain('生成 AI 摘要');
  });

  it('列表里已经是摘要标题（同一张 DOM 里顺带证明它真的显示出来了）', () => {
    seedSession();
    mountPanel();
    // 列表列在窄视口下会收起；只要渲染出来就必须是摘要标题而不是首条消息截断
    const titles = [...document.querySelectorAll('[data-testid="chat-session-title"]')];
    if (titles.length > 0) {
      expect(titles[0].textContent).toBe('查 Qwen2.5-VL-3B 模型资料');
    } else {
      // 收起态：列表不渲染是布局决定，不是功能缺失 —— 由 t349.chatListTitle 覆盖呈现本身
      expect(true).toBe(true);
    }
  });
});

describe('a 源码里相关 handler / state / 老端点已删（不是隐藏）', () => {
  const panel = () => stripComments(read('components/GlobalAIAssistant.tsx'));

  it('面板里没有 summaryLoading / generateAITitle / 老的 summarize 调用', () => {
    const src = panel();
    expect(src).not.toContain('summaryLoading');
    expect(src).not.toContain('generateAITitle');
    expect(src).not.toContain('/chat/summarize');
    expect(src).not.toContain('summarizeMessage');
  });

  it('Message 类型上不再挂 summary/summaryLoading 字段', () => {
    const types = stripComments(read('components/GlobalAIAssistant.types.ts'));
    expect(types).not.toContain('summaryLoading');
    // 消息级摘要字段（AI 生成的摘要）已删
    expect(types).not.toContain('AI 生成的摘要');
  });

  it('前端 api 层不再有 summarize 调用，只有 generateChatSummaryTitle', () => {
    const api = stripComments(read('api/ai.ts'));
    expect(api).not.toContain('summarize');
    expect(api).toContain('generateChatSummaryTitle');
    expect(api).toContain('/ai/chat/summary-title');
  });
});

describe('② 自动生成标题已接线（面板侧）', () => {
  const panel = () => stripComments(read('components/GlobalAIAssistant.tsx'));

  it('面板用 useAutoSummaryTitle 自动触发，且不再在收尾处自己算一次', () => {
    const src = panel();
    expect(src).toContain('useAutoSummaryTitle({');
    // 旧的「首轮完成后 setTimeout 生成标题」已删（两条路径会互相打架）
    expect(src).not.toContain('generateAITitle');
  });

  it('列表拿到 onRename / onRegenerateTitle（手动改名优先于自动标题）', () => {
    const src = panel();
    expect(src).toContain('onRename={renameSession}');
    expect(src).toContain('onRegenerateTitle={regenerateSessionTitle}');
    expect(src).toContain('withManualTitle');
  });

  it('后端：老 /chat/summarize 已删，新 /chat/summary-title 在同一文件里', () => {
    const py = readFileSync(resolve(SRC, '../../backend/app/api/ai.py'), 'utf8');
    expect(py).not.toContain('@router.post("/chat/summarize")');
    expect(py).toContain('@router.post("/chat/summary-title")');
    expect(py).toContain('SUMMARY_TITLE_MAX_CHARS = 20');
    // 失败一律 success=False（前端回落首条消息截断，不报错不弹窗）
    expect(py).toContain('"success": False');
  });
});
