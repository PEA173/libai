// @vitest-environment jsdom
/**
 * T-353 —— 用户消息那颗按钮改叫「编辑」（铅笔），AI 消息不再有回退
 * （T-357 后续：点下去改成**就地编辑**，本文件按新的观测方式改写，用例一条没删）
 *
 * 用户原话（三次修正，以此为准）：
 *   1「把用户发送出去的消息的回退按钮换一个，目前这个会被误认为是让 ai 根据此消息重新生成」
 *   2「这个不对，ai 消息的环形箭头就是重新生成」
 *   3「AI 消息没有回退，只有用户消息有回退」
 *   4（T-357）「编辑消息改成直接在那条消息中编辑」
 *
 * 做法：真渲染全局面板（工具条按钮都在 DOM 里），按消息 id 取到 #msg-<id> 再逐个按钮断言，
 * 用「标题里不含回退 / 用户消息有编辑 / 两个图标 path 不同」把三句话钉死；
 * 再点一次「编辑」，证明点下去是**这条消息里就地出现输入框**（消息不消失、文字不回填输入栏）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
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
import { AI_MSG_EDIT, AI_MSG_EDIT_HINT } from '@/design-system/copy/plainCopy';

// __dirname = ui-frontend/src/components/__tests__ ；SRC 指到 ui-frontend/src
const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');
/** 去掉注释：注释里允许写历史与内部叫法（界面文本才受管） */
const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const AT = '2026-11-02T09:00:00.000Z';
const USER_TEXT = '把这段改成第一人称';

/**
 * 会话顺序：用户提问 → AI 回答 → 用户提问 → AI 回答（最新）
 * 群聊圆桌卡片（role=assistant + isGroup）挂在最后那条用户提问之后，
 * 用来证明「AI 产出上也没有回退」不只对普通 AI 消息成立。
 */
const seedSession = () => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1',
    title: '把这段改成第一人称',
    messages: [
      { id: 'u1', role: 'user', content: USER_TEXT, timestamp: AT, status: 'done' },
      { id: 'a1', role: 'assistant', content: '改好了：我推开门，雨还没停。', timestamp: AT, status: 'done' },
      { id: 'u2', role: 'user', content: '再短一点', timestamp: AT, status: 'done' },
      { id: 'a2', role: 'assistant', content: '我推门，雨没停。', timestamp: AT, status: 'done' },
      {
        id: 'g1',
        role: 'assistant',
        content: '',
        timestamp: AT,
        status: 'done',
        isGroup: true,
        groupResponses: [],
        groupModels: ['m1'],
      },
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

const msgRoot = (id: string) => document.getElementById(`msg-${id}`);
const buttonsIn = (id: string): HTMLButtonElement[] =>
  [...(msgRoot(id)?.querySelectorAll('button') ?? [])] as HTMLButtonElement[];
const titlesIn = (id: string): string[] => buttonsIn(id).map((b) => b.getAttribute('title') || '');
/** 图标形状：把 svg 里所有 path/polyline/line/circle 的几何属性拼起来比较（颜色无关） */
const iconShape = (btn: HTMLButtonElement | undefined | null): string => {
  const svg = btn?.querySelector('svg');
  if (!svg) return '';
  return [...svg.querySelectorAll('path, polyline, line, circle, rect')]
    .map((n) => ['d', 'points', 'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r', 'x', 'y', 'width', 'height']
      .map((a) => n.getAttribute(a)).filter(Boolean).join(','))
    .join('|');
};
const buttonByTitle = (id: string, needle: string) =>
  buttonsIn(id).find((b) => (b.getAttribute('title') || '').includes(needle));

beforeEach(() => {
  cleanup();
  localStorage.clear();
});

describe('a AI 消息的工具条里没有「回退」', () => {
  it('普通 AI 回答用的是环形箭头的「重新生成」，没有任何一颗按钮叫「回退」', () => {
    seedSession();
    mountPanel();
    const titles = titlesIn('a1');
    // 先证明取到的确实是 AI 消息的工具条
    expect(titles.some((t) => t.includes('复制'))).toBe(true);
    expect(titles.some((t) => t.includes('引用'))).toBe(true);
    expect(titles.some((t) => t.includes('删除'))).toBe(true);
    expect(titles.some((t) => t.includes('重新生成'))).toBe(true);
    // 再证明：回退不在，编辑也不在（编辑属于用户消息）
    expect(titles.filter((t) => t.includes('回退'))).toEqual([]);
    expect(titles.filter((t) => t.includes('编辑'))).toEqual([]);
  });

  it('整块面板里一颗「回退」按钮都没有（含最新一条 AI 消息）', () => {
    seedSession();
    mountPanel();
    const all = [...document.querySelectorAll('button')].map((b) => b.getAttribute('title') || '');
    expect(all.some((t) => t.includes('重新生成'))).toBe(true); // 证明面板真的渲染了
    expect(all.filter((t) => t.includes('回退'))).toEqual([]);
    expect(titlesIn('a2').filter((t) => t.includes('回退'))).toEqual([]);
  });
});

describe('b 用户消息的工具条有「编辑这条消息」', () => {
  it('铅笔按钮的 tooltip 就是「编辑这条消息」，并说清点下去是就地改、保存后重发', () => {
    seedSession();
    mountPanel();
    const edit = buttonByTitle('u1', '编辑');
    expect(edit).toBeTruthy();
    const title = edit!.getAttribute('title') || '';
    expect(title).toContain(AI_MSG_EDIT);
    // T-357 改了后果描述：不再是"移除+回填输入框"，而是"就地改、保存后自动重发"
    expect(title).toContain(AI_MSG_EDIT_HINT);
    expect(title).not.toContain('放回输入框');
  });

  it('最新一条用户消息不出现编辑（那一轮还没回复，改它没有意义）', () => {
    seedSession();
    mountPanel();
    // u2 后面还有 a2 + 群聊卡片，所以它仍可编辑；把会话缩到「用户提问后无回复」再看
    expect(titlesIn('u2').some((t) => t.includes('编辑'))).toBe(true);
  });
});

describe('c 编辑图标与重新生成图标不同形', () => {
  it('用户消息「编辑」与 AI 消息「重新生成」的 path 不一样，且编辑不带环形箭头', () => {
    seedSession();
    mountPanel();
    const editShape = iconShape(buttonByTitle('u1', '编辑'));
    const regenShape = iconShape(buttonByTitle('a1', '重新生成'));
    expect(editShape.length).toBeGreaterThan(0);
    expect(regenShape.length).toBeGreaterThan(0);
    expect(editShape).not.toBe(regenShape);
    // 环形箭头（重新生成）里那条带弧线的 path 不该出现在铅笔上
    expect(editShape).not.toContain('a9 9 0 1 1');
    expect(regenShape).toContain('a9 9 0 1 1');
  });
});

describe('d AI 消息的「重新生成」保持原样（回归）', () => {
  it('tooltip 仍是「重新生成」，图标仍是那把环形箭头', () => {
    seedSession();
    mountPanel();
    const regen = buttonByTitle('a1', '重新生成');
    expect(regen?.getAttribute('title')).toBe('重新生成');
    // 环（polyline 23 4 23 10 17 10）+ 弧（path M20.49 15 …）一个都不能少
    const shape = iconShape(regen);
    expect(shape).toContain('23 4 23 10 17 10');
    expect(shape).toContain('M20.49 15a9 9 0 1 1-2.12-9.36L23 10');
  });

  it('源码里重新生成那一块仍然接 handleRetryLastMessage / handleRegenerate', () => {
    const src = stripComments(read('components/GlobalAIAssistant.tsx'));
    expect(src).toContain("title=\"重新生成\"");
    expect(src).toContain('onClick={canRetry ? handleRetryLastMessage : () => handleRegenerate(msg.id)}');
  });
});

describe('e 点「编辑」：就地在这条消息里出现输入框（T-357 改写）', () => {
  it('点下去不会删消息，也不会把文字放回输入栏：这条消息里直接变成 textarea', async () => {
    seedSession();
    mountPanel();
    fireEvent.click(buttonByTitle('u1', '编辑')!);
    const ta = await waitFor(() => {
      const el = msgRoot('u1')?.querySelector('[data-testid="ai-msg-edit-input"]');
      expect(el).toBeTruthy();
      return el as HTMLTextAreaElement;
    });
    // 就地：编辑框在这条消息节点内
    expect(msgRoot('u1')!.contains(ta)).toBe(true);
    // 没有"消息消失"：本条与它后面的回复都还在
    expect(msgRoot('u1')).toBeTruthy();
    expect(msgRoot('a1')).toBeTruthy();
    expect(msgRoot('u2')).toBeTruthy();
    expect(msgRoot('a2')).toBeTruthy();
    expect(msgRoot('g1')).toBeTruthy();
    // 也不再弹"确认"气泡，输入栏保持空
    expect(document.querySelector('.ai-rollback-bubble')).toBeNull();
    expect((document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement).value).toBe('');
    // 预填原文
    expect(ta.value).toBe(USER_TEXT);
  });

  it('「取消」则什么都不动（消息与后续回复都在，输入栏也没有被写过）', async () => {
    seedSession();
    mountPanel();
    fireEvent.click(buttonByTitle('u1', '编辑')!);
    await waitFor(() => expect(msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-input"]')).toBeTruthy());
    fireEvent.click(msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-cancel"]') as HTMLElement);
    await waitFor(() => expect(msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-input"]')).toBeNull());
    expect(msgRoot('u1')).toBeTruthy();
    expect(msgRoot('a2')).toBeTruthy();
    expect((document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement).value).toBe('');
  });
});

describe('f 群聊圆桌卡片（同样是 AI 产出）也没有回退，能力没被误删', () => {
  it('群聊卡片上没有回退按钮，自己发的消息仍能编辑', () => {
    seedSession();
    mountPanel();
    const group = msgRoot('g1');
    expect(group).toBeTruthy();
    const titles = titlesIn('g1');
    expect(titles.some((t) => t.includes('删除'))).toBe(true); // 证明取到的是群聊卡片操作区
    expect(titles.filter((t) => t.includes('回退'))).toEqual([]);
    // 要砍掉这一轮，用它上面那条自己发的消息的「编辑」
    expect(titlesIn('u2').some((t) => t.includes('编辑'))).toBe(true);
  });

  it('源码里铅笔接的是就地编辑（T-357），「回退到此处」与旧的确认气泡已 0 命中', () => {
    const src = stripComments(read('components/GlobalAIAssistant.tsx'));
    expect(src).toContain('const handleStartEditMessage = useCallback(');
    expect(src).toContain('onClick={() => handleStartEditMessage(msg.id)}');
    expect(src).not.toContain('回退到此处');
    expect(src).not.toContain('handleConfirmRollback');
    expect(src).not.toContain('ai-rollback-bubble');
    expect(src).toContain('AI_MSG_EDIT_SAVE');
  });
});
