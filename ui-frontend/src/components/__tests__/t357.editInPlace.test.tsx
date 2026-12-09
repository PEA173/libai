// @vitest-environment jsdom
/**
 * T-357 —— 用户消息的「编辑」= 就地编辑（不再"删掉消息 + 文字塞回输入框"）
 *
 * 用户原话：「编辑消息改成直接在那条消息中编辑」。
 *
 * 这一份把交付里说的每一条都真跑一遍（a–h），不靠源码"看着像"：
 *   a. 点铅笔 ⇒ 该条消息气泡内出现 textarea（在消息节点内），**没有**"消息消失"；
 *   b. 原文字预填、光标落在末尾；
 *   c. Enter 保存并重发：消息内容更新为新文字、其后的回复被移除、发送被调用一次且带新文字；
 *   d. Shift+Enter 换行不提交；
 *   e. Esc /「取消」⇒ 一切不变（消息内容、后续消息数量、滚动位置）；
 *   f. 流式中不出现编辑按钮（点了也无效）；
 *   g. 320px 窄面板下编辑框结构上不溢出（宽度百分比 + min-width:0 + box-sizing）；
 *   h. 编辑态下该条其它操作按钮隐藏。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

/** 发出的对话请求（每个元素是一次 aiChatStream 的 messages 内容数组），以及"卡住不返回"开关 */
const h = vi.hoisted(() => ({ sends: [] as string[][], options: [] as any[], hang: false }));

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

// 只替换真正打网络的那一个流式入口：记录本次发出的对话，然后立刻收尾
vi.mock('@/api/ai', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    aiChatStream: vi.fn((messages: Array<{ role: string; content: string }>, options: any, cb: any) => {
      h.sends.push(messages.map((m) => String(m?.content ?? '')));
      h.options.push(options);
      if (h.hang) return new AbortController();
      cb.onChunk?.('好的，已经按你说的改好了。');
      // 带工具决策的收尾：跳过 Critic 重写回路，测试不碰第二路网络
      cb.onDone?.(null, { toolDecision: { mode: 'PROJECT_SEARCH' } });
      return new AbortController();
    }),
  };
});

import GlobalAIAssistant from '../GlobalAIAssistant';
import { getCSS } from '../GlobalAIAssistant.css';
import {
  SESSIONS_KEY,
  CURRENT_SESSION_KEY,
  setAssistantMethodBlockLoader,
} from '../GlobalAIAssistant.types';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  AI_MSG_EDIT,
  AI_MSG_EDIT_SAVE,
  AI_MSG_EDIT_CANCEL,
} from '@/design-system/copy/plainCopy';

const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');

const AT = '2026-11-07T09:00:00.000Z';
const USER_TEXT = '把这段改成第一人称';
const NEW_TEXT = '换个说法：把雨停的时间挪到天亮';

const MODEL = {
  id: 'm-t357',
  name: '测试模型',
  provider: 'nvidia',
  model: 'test-model',
  maxTokens: 4096,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
};

/** 用户提问 → AI 回答 → 用户提问 → AI 回答（最新） */
const seedSession = () => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1',
    title: USER_TEXT,
    messages: [
      { id: 'u1', role: 'user', content: USER_TEXT, timestamp: AT, status: 'done' },
      { id: 'a1', role: 'assistant', content: '改好了：我推开门，雨还没停。', timestamp: AT, status: 'done' },
      { id: 'u2', role: 'user', content: '再短一点', timestamp: AT, status: 'done' },
      { id: 'a2', role: 'assistant', content: '我推门，雨没停。', timestamp: AT, status: 'done' },
    ],
    createdAt: AT,
    updatedAt: AT,
  }]));
  localStorage.setItem(CURRENT_SESSION_KEY, 's1');
};

const mountPanel = () => {
  useGlobalAIAssistantStore.getState().setOpen(true);
  return render(<App><MemoryRouter><GlobalAIAssistant /></MemoryRouter></App>);
};

const msgRoot = (id: string) => document.getElementById(`msg-${id}`);
const buttonsIn = (id: string): HTMLButtonElement[] =>
  [...(msgRoot(id)?.querySelectorAll('button') ?? [])] as HTMLButtonElement[];
const titlesIn = (id: string): string[] => buttonsIn(id).map((b) => b.getAttribute('title') || '');
const buttonByTitle = (id: string, needle: string) =>
  buttonsIn(id).find((b) => (b.getAttribute('title') || '').includes(needle));
const editBox = (id: string) => msgRoot(id)?.querySelector('[data-testid="ai-msg-edit"]') as HTMLElement | null;
const editTextarea = (id: string) =>
  msgRoot(id)?.querySelector('[data-testid="ai-msg-edit-input"]') as HTMLTextAreaElement | null;
const msgContentText = (id: string) => msgRoot(id)?.querySelector('.ai-message-content')?.textContent ?? '';
const userMsgCount = () => document.querySelectorAll('.ai-message-user').length;

/** 点铅笔进入编辑态 */
const startEdit = async (id = 'u1') => {
  const pencil = buttonByTitle(id, AI_MSG_EDIT);
  expect(pencil).toBeTruthy();
  fireEvent.click(pencil!);
  await waitFor(() => expect(editTextarea(id)).toBeTruthy());
  return editTextarea(id)!;
};

beforeEach(() => {
  cleanup();
  localStorage.clear();
  h.sends = [];
  h.options = [];
  h.hang = false;
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: MODEL.id,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

afterEach(() => {
  cleanup();
  // 避免本文件注入的可控 loader 污染后续测试；挂载后的真实组件会重新注册。
  setAssistantMethodBlockLoader(async () => {});
});

/* ==================== a. 点铅笔 ⇒ 就地出现编辑框 ==================== */

describe('a 就地编辑：点铅笔在这条消息里出现输入框，消息没有消失', () => {
  it('编辑框长在 #msg-u1 内部，消息节点与原文都还在，且不再有确认气泡', async () => {
    seedSession();
    mountPanel();
    await startEdit('u1');

    const box = editBox('u1');
    expect(box).toBeTruthy();
    // 关键：编辑框在**这条消息节点内**，而不是别处（更不是输入栏）
    expect(msgRoot('u1')!.contains(box!)).toBe(true);
    expect(box!.closest('.ai-message-body')).toBeTruthy();
    // 消息本身没有消失，后续回复也还在（点了铅笔不等于删消息）
    expect(msgRoot('u1')).toBeTruthy();
    expect(msgRoot('a1')).toBeTruthy();
    expect(msgRoot('u2')).toBeTruthy();
    // 旧的"确认后删除并回填输入框"那套气泡已经不存在
    expect(document.querySelector('.ai-rollback-bubble')).toBeNull();
    // 输入栏没有被塞进任何东西（文字没有放回输入框）
    expect((document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement).value).toBe('');
  });

  it('同一时刻只有这一条进入编辑态', async () => {
    seedSession();
    mountPanel();
    await startEdit('u1');
    expect(editBox('u1')).toBeTruthy();
    expect(editBox('u2')).toBeNull();
    expect(document.querySelectorAll('[data-testid="ai-msg-edit-input"]').length).toBe(1);
  });
});

/* ==================== b. 预填 + 光标在末尾 ==================== */

describe('b 原文字预填、光标在末尾', () => {
  it('textarea 的值就是原消息正文，且 selectionStart = selectionEnd = 长度', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    expect(ta.value).toBe(USER_TEXT);
    expect(ta.selectionStart).toBe(USER_TEXT.length);
    expect(ta.selectionEnd).toBe(USER_TEXT.length);
    expect(document.activeElement).toBe(ta);
  });
});

/* ==================== c. Enter 保存并重发 ==================== */

describe('c Enter 保存：换成新文字、移除其后回复、自动重发一次', () => {
  it('保存后本条内容更新为新文字，其后的回复全部移除，发送只发生一次且参数是新文字', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    fireEvent.change(ta, { target: { value: NEW_TEXT } });
    fireEvent.keyDown(ta, { key: 'Enter' });

    await waitFor(() => expect(h.sends.length).toBe(1));
    // 发送参数：最后一个 user 轮次就是新文字
    const sent = h.sends[0];
    const lastUser = [...sent].reverse()[0];
    expect(lastUser).toContain(NEW_TEXT);

    // 本条消息还是同一个节点（同一个气泡），内容已是新文字，编辑框收起
    await waitFor(() => expect(editTextarea('u1')).toBeNull());
    expect(msgRoot('u1')).toBeTruthy();
    expect(msgContentText('u1')).toContain(NEW_TEXT);
    expect(msgContentText('u1')).not.toContain(USER_TEXT);

    // 它之后的所有回复都不再存在（旧上下文的产物作废）
    expect(msgRoot('a1')).toBeNull();
    expect(msgRoot('u2')).toBeNull();
    expect(msgRoot('a2')).toBeNull();
    expect(userMsgCount()).toBe(1);
    expect(h.sends.length).toBe(1);
  });

  it('「保存并重新发送」按钮与 Enter 等价（按钮文案来自 plainCopy）', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    fireEvent.change(ta, { target: { value: NEW_TEXT } });
    const save = msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-save"]') as HTMLElement;
    expect(save.textContent).toBe(AI_MSG_EDIT_SAVE);
    fireEvent.click(save);
    await waitFor(() => expect(h.sends.length).toBe(1));
    await waitFor(() => expect(editTextarea('u1')).toBeNull());
    expect(msgContentText('u1')).toContain(NEW_TEXT);
  });

  it('文字没改就保存 ⇒ 不删回复也不重发（不触发）', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    fireEvent.keyDown(ta, { key: 'Enter' });
    await waitFor(() => expect(editTextarea('u1')).toBeNull());
    expect(h.sends.length).toBe(0);
    expect(msgRoot('a1')).toBeTruthy();
    expect(msgContentText('u1')).toContain(USER_TEXT);
  });

  it('清空后保存 ⇒ 不提交（消息保持原样，仍在编辑态）', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    fireEvent.change(ta, { target: { value: '   ' } });
    fireEvent.keyDown(ta, { key: 'Enter' });
    await new Promise((r) => setTimeout(r, 0));
    expect(h.sends.length).toBe(0);
    expect(editTextarea('u1')).toBeTruthy();
    expect(msgRoot('a1')).toBeTruthy();
  });
});

/* ==================== d. Shift+Enter 换行不提交 ==================== */

describe('d Shift+Enter 换行不提交', () => {
  it('按 Shift+Enter 既不发送也不退出编辑态，草稿还在', async () => {
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');
    fireEvent.change(ta, { target: { value: '第一行' } });
    fireEvent.keyDown(ta, { key: 'Enter', shiftKey: true });
    await new Promise((r) => setTimeout(r, 0));
    expect(h.sends.length).toBe(0);
    expect(editTextarea('u1')).toBeTruthy();
    expect(editTextarea('u1')!.value).toBe('第一行');
    expect(msgRoot('a1')).toBeTruthy();
  });
});

/* ==================== e. 取消 ⇒ 一切不变 ==================== */

describe('e Esc / 取消：消息、后续回复、滚动位置全部不动', () => {
  it('Esc 退出编辑，正文没变、后续消息数量没变、滚动位置没变', async () => {
    seedSession();
    mountPanel();
    const scroller = document.querySelector('.ai-panel-messages') as HTMLElement;
    scroller.scrollTop = 120;
    const ta = await startEdit('u1');
    fireEvent.change(ta, { target: { value: NEW_TEXT } });
    fireEvent.keyDown(ta, { key: 'Escape' });

    await waitFor(() => expect(editTextarea('u1')).toBeNull());
    expect(msgContentText('u1')).toContain(USER_TEXT);
    expect(msgContentText('u1')).not.toContain(NEW_TEXT);
    expect(msgRoot('a1')).toBeTruthy();
    expect(msgRoot('a2')).toBeTruthy();
    expect(userMsgCount()).toBe(2);
    expect(scroller.scrollTop).toBe(120);
    expect(h.sends.length).toBe(0);
  });

  it('「取消」按钮与 Esc 等价（按钮文案来自 plainCopy）', async () => {
    seedSession();
    mountPanel();
    await startEdit('u1');
    const cancel = msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-cancel"]') as HTMLElement;
    expect(cancel.textContent).toBe(AI_MSG_EDIT_CANCEL);
    fireEvent.click(cancel);
    await waitFor(() => expect(editTextarea('u1')).toBeNull());
    expect(msgContentText('u1')).toContain(USER_TEXT);
    expect(msgRoot('a2')).toBeTruthy();
    expect(h.sends.length).toBe(0);
  });
});

/* ==================== f. 流式中不许编辑 ==================== */

describe('f 流式中没有编辑入口', () => {
  it('生成中：用户消息的工具条照常渲染，但「编辑这条消息」不出现', async () => {
    seedSession();
    mountPanel();
    h.hang = true; // 这一轮停不下来，isStreaming 一直是 true
    const input = document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '再来一段' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(h.sends.length).toBe(1));

    // 工具条确实渲染了（复制还在），编辑按钮被拿掉
    expect(titlesIn('u1').some((t) => t.includes('复制'))).toBe(true);
    expect(titlesIn('u1').some((t) => t.includes(AI_MSG_EDIT))).toBe(false);
    expect(titlesIn('u2').some((t) => t.includes(AI_MSG_EDIT))).toBe(false);
    expect(document.querySelectorAll('[data-testid="ai-msg-edit-input"]').length).toBe(0);
  });
});

/* ==================== g. 320px 窄面板不溢出 ==================== */

describe('g 320px 窄面板：编辑框结构上不外溢', () => {
  it('宽度全用百分比 + min-width:0 + box-sizing，编辑框挂在气泡内', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 320 });
    seedSession();
    mountPanel();
    const ta = await startEdit('u1');

    // 结构：编辑框在气泡（.ai-message-body）里，气泡在消息节点里
    const body = ta.closest('.ai-message-body') as HTMLElement;
    expect(body).toBeTruthy();
    expect(msgRoot('u1')!.contains(body)).toBe(true);
    expect(msgRoot('u1')!.classList.contains('ai-message-editing')).toBe(true);
    // 没有内联宽度把它顶死（宽度只由 CSS 决定）
    expect(ta.getAttribute('style')).toBeNull();

    const css = getCSS(false);
    const rule = (sel: string) => {
      const start = css.indexOf(sel);
      expect(start).toBeGreaterThan(-1);
      return css.slice(start, css.indexOf('}', start) + 1);
    };
    const input = rule('.ai-msg-edit-input {');
    expect(input).toContain('width: 100%');
    expect(input).toContain('max-width: 100%');
    expect(input).toContain('min-width: 0');
    expect(input).toContain('box-sizing: border-box');
    const box = rule('.ai-msg-edit {');
    expect(box).toContain('width: 100%');
    expect(box).toContain('max-width: 100%');
    expect(box).toContain('min-width: 0');
    expect(box).toContain('box-sizing: border-box');
    // 编辑态的气泡宽度也是百分比，不是固定 px（否则 320px 下必然溢出）
    const bubble = rule('.ai-message-user.ai-message-editing .ai-message-body {');
    expect(bubble).toContain('max-width: 92%');
    expect(bubble).toContain('min-width: 0');
    expect(/width:s*d+px/.test(box)).toBe(false);
  });
});

/* ==================== h. 编辑态其它操作按钮隐藏 ==================== */

describe('h 编辑态下该条其它操作按钮隐藏', () => {
  it('只剩「取消 / 保存并重新发送」，引用/复制/删除/编辑都不在', async () => {
    seedSession();
    mountPanel();
    expect(titlesIn('u1').some((t) => t.includes('删除'))).toBe(true); // 先证明工具条原本在
    await startEdit('u1');
    const titles = titlesIn('u1');
    expect(titles.filter((t) => t.includes('引用'))).toEqual([]);
    expect(titles.filter((t) => t.includes('复制'))).toEqual([]);
    expect(titles.filter((t) => t.includes('删除'))).toEqual([]);
    expect(titles.filter((t) => t.includes(AI_MSG_EDIT))).toEqual([]);
    expect(msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-save"]')).toBeTruthy();
    expect(msgRoot('u1')!.querySelector('[data-testid="ai-msg-edit-cancel"]')).toBeTruthy();
  });

  it('AI 消息的「重新生成」不受影响（回归）', async () => {
    seedSession();
    mountPanel();
    await startEdit('u1');
    expect(titlesIn('a1')).toContain('重新生成');
    expect(msgRoot('a1')!.querySelector('[data-testid="ai-msg-edit-input"]')).toBeNull();
  });
});

describe('h 首轮会话键与停止窗口', () => {
  it('新会话首条请求携带与本地会话一致的 sessionId', async () => {
    localStorage.clear();
    mountPanel();
    const input = document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '第一条消息' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(h.options).toHaveLength(1));
    const requestSid = h.options[0].sessionId;
    expect(typeof requestSid).toBe('string');
    expect(requestSid.length).toBeGreaterThan(0);
    expect(localStorage.getItem(CURRENT_SESSION_KEY)).toBe(requestSid);
  });

  it('方法卡加载期间点停止，loader 完成后不再发请求', async () => {
    const loaderControl: { release: (() => void) | null } = { release: null };
    setAssistantMethodBlockLoader(() => new Promise<void>((resolve) => {
      loaderControl.release = resolve;
    }));
    localStorage.clear();
    mountPanel();
    const input = document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '等待方法卡时停止' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    const stop = document.querySelector('button[data-action="stop"], button[aria-label="停止生成"]') as HTMLElement | null;
    expect(stop).toBeTruthy();
    fireEvent.click(stop!);
    loaderControl.release?.();

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(h.sends).toHaveLength(0);
  });
});

/* ==================== 源码：旧链路已清 ==================== */

describe('i 死代码已清：确认气泡那条链路整条不在了', () => {
  it('handleConfirmRollback / pendingRollback / ai-rollback-bubble 全部 0 命中', () => {
    const src = read('components/GlobalAIAssistant.tsx')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '');
    expect(src).not.toContain('handleConfirmRollback');
    expect(src).not.toContain('handleCancelRollback');
    expect(src).not.toContain('pendingRollback');
    expect(src).not.toContain('ai-rollback-bubble');
    // 新链路在：全局只传回调，铅笔按钮由 AssistantMessageItem 渲染。
    expect(src).toContain('const handleStartEditMessage = useCallback(');
    expect(src).toContain('onStartEditMessage={(msgId) => handleStartEditMessage(msgId)}');
    const itemSrc = read('components/ai/assistant/AssistantMessageItem.tsx');
    expect(itemSrc).toContain('onStartEditMessage(msg.id)');
    // 输入栏回填（把文字塞回输入框）这条路也没了
    expect(src).not.toContain('inputText: target.content');
  });
});
