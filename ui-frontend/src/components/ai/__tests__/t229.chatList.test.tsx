// @vitest-environment jsdom
/**
 * T-229 —— ①点「新建对话」列表里要看得见 ②列表宽度可拖拽
 *
 * 用户原话：「我点击新对话后为什么对话列表记录面板中没有？」
 *          「给对话列表左侧增加左右拖拽调整对话列表的宽窄」
 *
 * 这一份钉两头：
 *  A. 占位行 —— 点新建 ⇒ 列表多一条；连点只一条；首条消息转正（标题来自首条消息）；
 *     刷新后未开始的占位不出现、已开始的会话一条不少。
 *  B. 拖拽数学 —— 双向、端点同步停、对话区宽度不变（用户 2026-10-26 拍板的口径）。
 *
 * 说明：jsdom 没有排版引擎，getBoundingClientRect 恒为 0，所以「逐帧文字不越界」
 * 这类几何断言放在真浏览器里做（docs/ 交付记录里有截图与逐帧数据）；
 * 这里钉的是可断言的部分：容器 containment 样式、过渡只作用在外层宽度、双向数学。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import React, { useRef, useState } from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import type { ChatSession, Message } from '../../GlobalAIAssistant.types';
import { saveSessions, loadSessions, SESSIONS_KEY } from '../../GlobalAIAssistant.types';
import { GlobalChatListColumn } from '../GlobalChatListColumn';
import { ChatListResizeHandle } from '../ChatListResizeHandle';
import {
  applyChatListDrag,
  chatListWidthFor,
  clampChatListWidth,
  computeEffectivePanelWidth,
  useGlobalAIAssistantStore,
  AI_CHAT_LIST_WIDTH,
  AI_PANEL_DEFAULT_WIDTH,
  CHAT_LIST_KEYBOARD_STEP,
  CHAT_LIST_MIN_WIDTH,
} from '@/stores/useGlobalAIAssistantStore';
import {
  nextNewChatDraft,
  newChatSessionId,
  isDraftPending,
  draftSessionTitle,
  type NewChatDraft,
} from '../newChatDraft';

const SRC = resolve(__dirname, '../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');

const mkMsg = (id: string, role: 'user' | 'assistant', content: string): Message => ({
  id, role, content, timestamp: new Date().toISOString(), status: 'done',
});

/** 用真实规则函数 + 真实列表组件搭一台最小面板：只做「点新建 / 发消息」这两件事 */
const Harness: React.FC<{ initialSessions?: ChatSession[] }> = ({ initialSessions = [] }) => {
  const [sessions, setSessions] = useState<ChatSession[]>(initialSessions);
  const [draft, setDraft] = useState<NewChatDraft | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(initialSessions[0]?.id ?? null);
  const draftRef = useRef<NewChatDraft | null>(null);
  let seq = 0;
  const now = () => new Date().toISOString();

  const onNewChat = () => {
    const next = nextNewChatDraft({
      current: draftRef.current,
      hasMessages: messages.length > 0,
      currentSessionId,
      now: now(),
      makeId: () => String((seq += 1)),
    });
    draftRef.current = next;
    setDraft(next);
    setMessages([]);
    setCurrentSessionId(null);
  };

  const send = (text: string) => {
    const msgs = [...messages, mkMsg('u1', 'user', text)];
    const sid = newChatSessionId(draftRef.current, currentSessionId, () => 'session-new');
    const session: ChatSession = {
      id: sid,
      title: draftSessionTitle(msgs),
      messages: msgs,
      createdAt: draftRef.current?.createdAt ?? now(),
      updatedAt: now(),
    };
    const next = [session, ...sessions.filter((s) => s.id !== sid)];
    saveSessions(next);
    setSessions(next);
    setMessages(msgs);
    setCurrentSessionId(sid);
  };

  return (
    <>
      <input data-testid="composer" aria-label="输入框" />
      <button data-testid="send" onClick={() => send('帮我写一个开场')}>send</button>
      <button data-testid="collapse" onClick={() => {}}>collapse</button>
      <GlobalChatListColumn
        draft={draft}
        draftPending={isDraftPending(draft, { hasMessages: messages.length > 0, currentSessionId })}
        sessions={sessions}
        currentSessionId={currentSessionId}
        hasMessages={messages.length > 0}
        searchText=""
        onSearchTextChange={() => {}}
        isDark={false}
        onNewChat={onNewChat}
        onSelect={() => {}}
        onDelete={() => {}}
      />
    </>
  );
};

beforeEach(() => {
  localStorage.clear();
  useGlobalAIAssistantStore.setState({
    chatListWidth: AI_CHAT_LIST_WIDTH,
    panelWidth: AI_PANEL_DEFAULT_WIDTH,
    sidebarCollapsed: false,
  });
});

describe('A. 新建对话要让用户看得见', () => {
  it('a. 点「新建对话」⇒ 列表立刻多一条占位（标题「新对话（还没开始）」+ 时间）', () => {
    render(<Harness />);
    expect(screen.queryByTestId('chat-session-draft')).toBeNull();
    const before = screen.queryAllByTestId('chat-session-row').length;
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    const draftRow = screen.getByTestId('chat-session-draft');
    expect(draftRow).toHaveTextContent('新对话（还没开始）');
    // 带时间：次行小字里必须有一个时刻（月日 时:分 形如 10/26 14:03 → 这里只断言非空且有数字）
    expect(draftRow.textContent).toMatch(/\d/);
    expect(screen.queryAllByTestId('chat-session-row').length).toBe(before);
  });

  it('b. 连点两次 ⇒ 占位仍只 1 条（不堆空会话）', () => {
    render(<Harness />);
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    expect(screen.getAllByTestId('chat-session-draft')).toHaveLength(1);
  });

  it('c. 发第一条消息 ⇒ 占位转正：标题来自首条消息，占位行消失', () => {
    render(<Harness />);
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    fireEvent.click(screen.getByTestId('send'));
    expect(screen.queryByTestId('chat-session-draft')).toBeNull();
    const rows = screen.getAllByTestId('chat-session-row');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('帮我写一个开场');
  });

  it('c2. 落库走统一线程表：scope 恒为 global（与孵化/创作面板同一套表）', () => {
    // 组件侧的实际接线（源码级断言，防止有人把 target 改成别的 scope）
    const src = readSrc('GlobalAIAssistant.tsx');
    expect(src).toMatch(/scope:\s*'global'/);
    expect(src).toMatch(/persistGlobalTurn\(/);
  });

  it('d. 刷新后：未开始的占位不出现；已开始的会话仍在', () => {
    render(<Harness />);
    fireEvent.click(screen.getByTestId('chat-new-btn'));
    // 占位只活在内存里：localStorage 里一条会话都没有
    expect(loadSessions()).toHaveLength(0);
    expect(localStorage.getItem(SESSIONS_KEY) ?? '').not.toContain('还没开始');

    fireEvent.click(screen.getByTestId('send'));
    const persisted = loadSessions();
    expect(persisted).toHaveLength(1);
    expect(persisted[0].title).toBe('帮我写一个开场');
  });

  it('d2. 首条消息用占位的 id 当会话 id（列表那一条原地转正，不会变两条）', () => {
    const draft = nextNewChatDraft({ current: null, hasMessages: false, currentSessionId: null, now: 'x', makeId: () => 'abc' });
    expect(draft.id).toBe('draft_abc');
    expect(newChatSessionId(draft, null, () => 'other')).toBe('draft_abc');
    // 一旦已经有会话 id，就不再拿占位的（否则新对话会写进旧会话）
    expect(newChatSessionId(draft, 'real', () => 'other')).toBe('real');
  });

  it('d3. 规则边界：有三条同时成立才复用占位，缺一条就换新的', () => {
    const base: NewChatDraft = { id: 'draft_1', createdAt: 't1' };
    const mk = () => 'new';
    expect(nextNewChatDraft({ current: base, hasMessages: false, currentSessionId: null, now: 't2', makeId: mk }).id).toBe('draft_1');
    expect(nextNewChatDraft({ current: base, hasMessages: true, currentSessionId: null, now: 't2', makeId: mk }).id).toBe('draft_new');
    expect(nextNewChatDraft({ current: base, hasMessages: false, currentSessionId: 's1', now: 't2', makeId: mk }).id).toBe('draft_new');
  });
});
describe('B. 拖拽数学（双向，对话区宽度不变）', () => {
  const CHAT0 = AI_PANEL_DEFAULT_WIDTH - AI_CHAT_LIST_WIDTH; // 默认对话区 540
  const chatOf = (s: { panelWidth: number; chatListWidth: number }) => s.panelWidth - s.chatListWidth;
  const start = { panelWidth: AI_PANEL_DEFAULT_WIDTH, chatListWidth: AI_CHAT_LIST_WIDTH };

  it('k1. 向左拖 60 ⇒ 列表 +60、面板 +60、对话区宽度不变（±1px）', () => {
    const next = applyChatListDrag(start, 60, 1920);
    expect(next.chatListWidth).toBe(AI_CHAT_LIST_WIDTH + 60);
    expect(next.panelWidth).toBe(AI_PANEL_DEFAULT_WIDTH + 60);
    expect(Math.abs(chatOf(next) - CHAT0)).toBeLessThanOrEqual(1);
  });

  it('k6. 向右拖 60 ⇒ 列表 −60、面板 −60、对话区宽度不变（±1px）', () => {
    const next = applyChatListDrag(start, -60, 1920);
    expect(next.chatListWidth).toBe(AI_CHAT_LIST_WIDTH - 60);
    expect(next.panelWidth).toBe(AI_PANEL_DEFAULT_WIDTH - 60);
    expect(Math.abs(chatOf(next) - CHAT0)).toBeLessThanOrEqual(1);
  });

  it('k2/k7. 右拖到下限 180 就停住，再拖 40 两个量都不动（同步停）', () => {
    const atMin = applyChatListDrag(start, -200, 1920);
    expect(atMin.chatListWidth).toBe(CHAT_LIST_MIN_WIDTH);
    expect(chatOf(atMin)).toBe(CHAT0);
    const again = applyChatListDrag(atMin, -40, 1920);
    expect(again.chatListWidth).toBe(CHAT_LIST_MIN_WIDTH);
    expect(again.panelWidth).toBe(atMin.panelWidth);
  });

  it('k8. 左拖到上限 min(420, 视口40%) 就停住，再拖也不动', () => {
    const atMax = applyChatListDrag(start, 400, 1920);
    expect(atMax.chatListWidth).toBe(420);
    expect(chatOf(atMax)).toBe(CHAT0);
    const again = applyChatListDrag(atMax, 80, 1920);
    expect(again.chatListWidth).toBe(420);
    expect(again.panelWidth).toBe(atMax.panelWidth);
  });

  it('k5. 键盘 ←/→ 各 16px，且各自满足对话区不变', () => {
    const wider = applyChatListDrag(start, CHAT_LIST_KEYBOARD_STEP, 1920);
    expect(wider.chatListWidth - start.chatListWidth).toBe(16);
    expect(Math.abs(chatOf(wider) - CHAT0)).toBeLessThanOrEqual(1);
    const narrower = applyChatListDrag(start, -CHAT_LIST_KEYBOARD_STEP, 1920);
    expect(start.chatListWidth - narrower.chatListWidth).toBe(16);
    expect(Math.abs(chatOf(narrower) - CHAT0)).toBeLessThanOrEqual(1);
  });

  it('k1b. 渲染侧同一口径：面板宽 = 对话区 + 列表宽，列表拖宽对话区不动', () => {
    const before = computeEffectivePanelWidth(AI_PANEL_DEFAULT_WIDTH, AI_CHAT_LIST_WIDTH, 1920);
    const after = computeEffectivePanelWidth(AI_PANEL_DEFAULT_WIDTH + 60, AI_CHAT_LIST_WIDTH + 60, 1920);
    expect(after - before).toBe(60);
    expect(before - AI_CHAT_LIST_WIDTH).toBe(after - (AI_CHAT_LIST_WIDTH + 60));
  });
});
describe('C. 把手：位置、双向拖动、键盘、复位、持久化', () => {
  const renderHandle = () => {
    const onChange = vi.fn();
    const onReset = vi.fn();
    const onCollapse = vi.fn();
    render(
      <>
        <input data-testid="composer" aria-label="输入框" />
        <div style={{ position: 'relative', width: 800, height: 400 }}>
          <ChatListResizeHandle
            listWidth={useGlobalAIAssistantStore.getState().chatListWidth}
            panelWidth={useGlobalAIAssistantStore.getState().panelWidth}
            viewportWidth={1920}
            onChange={onChange}
            onReset={onReset}
            onCollapse={onCollapse}
            isDark={false}
          />
        </div>
      </>,
    );
    return { onChange, onReset, onCollapse };
  };

  it('e. 把手存在、光标 ew-resize、左拖 60px ⇒ 列表与面板同 +60', () => {
    const { onChange } = renderHandle();
    const handle = screen.getByTestId('chat-list-resize-handle');
    expect(handle).toBeInTheDocument();
    expect(handle.style.cursor).toBe('ew-resize');
    expect(handle).toHaveAttribute('role', 'separator');
    expect(handle.getAttribute('aria-label')).toContain('拖动调整对话列表宽度');
    fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    fireEvent.mouseMove(window, { clientX: 240 }); // 向左 60
    fireEvent.mouseUp(window);
    const next = onChange.mock.calls[0][0] as { chatListWidth: number; panelWidth: number };
    expect(next.chatListWidth).toBe(320);
    expect(next.panelWidth).toBe(860);
  });

  it('k6b. 右拖 60px ⇒ 列表与面板同 −60（右拖变窄也生效）', () => {
    const { onChange } = renderHandle();
    const handle = screen.getByTestId('chat-list-resize-handle');
    fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    fireEvent.mouseMove(window, { clientX: 360 }); // 向右 60 = 变窄
    fireEvent.mouseUp(window);
    const next = onChange.mock.calls[0][0] as { chatListWidth: number; panelWidth: number };
    expect(next.chatListWidth).toBe(200);
    expect(next.panelWidth).toBe(740);
  });

  it('f. 端点：拖到极小停在 180、拖到极大停在 420', () => {
    const { onChange } = renderHandle();
    const handle = screen.getByTestId('chat-list-resize-handle');
    fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    fireEvent.mouseMove(window, { clientX: 900 });
    fireEvent.mouseUp(window);
    const min = onChange.mock.calls[onChange.mock.calls.length - 1][0] as { chatListWidth: number };
    expect(min.chatListWidth).toBe(CHAT_LIST_MIN_WIDTH);
    fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    fireEvent.mouseMove(window, { clientX: -500 });
    fireEvent.mouseUp(window);
    const max = onChange.mock.calls[onChange.mock.calls.length - 1][0] as { chatListWidth: number };
    expect(max.chatListWidth).toBe(420);
  });

  it('h. 键盘 ← 变宽 16px、→ 变窄 16px（与拖拽同一段数学）', () => {
    const { onChange } = renderHandle();
    const handle = screen.getByTestId('chat-list-resize-handle');
    handle.focus();
    expect(document.activeElement).toBe(handle);
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    let next = onChange.mock.calls[onChange.mock.calls.length - 1][0] as { chatListWidth: number; panelWidth: number };
    expect(next.chatListWidth).toBe(AI_CHAT_LIST_WIDTH + 16);
    expect(next.panelWidth).toBe(AI_PANEL_DEFAULT_WIDTH + 16);
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    next = onChange.mock.calls[onChange.mock.calls.length - 1][0] as { chatListWidth: number; panelWidth: number };
    expect(next.chatListWidth).toBe(AI_CHAT_LIST_WIDTH - 16);
    expect(next.panelWidth).toBe(AI_PANEL_DEFAULT_WIDTH - 16);
  });

  it('g. 双击把手 ⇒ 复位；宽度写进 localStorage，刷新后仍在', async () => {
    const { onReset } = renderHandle();
    fireEvent.doubleClick(screen.getByTestId('chat-list-resize-handle'));
    expect(onReset).toHaveBeenCalledTimes(1);
    act(() => { useGlobalAIAssistantStore.getState().setChatListAndPanelWidth(360, 900); });
    const raw = localStorage.getItem('ai-panel-storage') || '';
    expect(raw).toContain('chatListWidth');
    const persisted = JSON.parse(raw);
    expect(persisted.state.chatListWidth).toBe(360);
    // 模拟刷新：内存里的状态被清回默认，磁盘上仍是用户拖过的那个宽
    useGlobalAIAssistantStore.setState({ chatListWidth: AI_CHAT_LIST_WIDTH });
    localStorage.setItem('ai-panel-storage', JSON.stringify(persisted));
    await useGlobalAIAssistantStore.persist.rehydrate();
    expect(useGlobalAIAssistantStore.getState().chatListWidth).toBe(360);
  });

  it('i. 拖拽不抢焦点、不起选区（输入框里正在打字也照拖）', () => {
    renderHandle();
    const input = screen.getByTestId('composer') as HTMLInputElement;
    input.focus();
    input.value = '正在写的段落';
    expect(document.activeElement).toBe(input);
    const handle = screen.getByTestId('chat-list-resize-handle');
    const notPrevented = fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    // fireEvent 返回 false = preventDefault 被调用过，这正是「不抢焦点 / 不起选区」的前提
    expect(notPrevented).toBe(false);
    fireEvent.mouseMove(window, { clientX: 260 });
    fireEvent.mouseUp(window);
    expect(document.activeElement).toBe(input);
    expect(window.getSelection?.()?.toString() ?? '').toBe('');
  });

  it('i2. 拖拽期间复用 ds-resizing 抑制类，松手后清干净', () => {
    renderHandle();
    const handle = screen.getByTestId('chat-list-resize-handle');
    fireEvent.mouseDown(handle, { button: 0, clientX: 300 });
    expect(document.documentElement.classList.contains('ds-resizing')).toBe(true);
    expect(document.body.style.userSelect).toBe('none');
    fireEvent.mouseUp(window);
    expect(document.documentElement.classList.contains('ds-resizing')).toBe(false);
    expect(document.body.style.userSelect).toBe('');
  });
});

describe('D. 收起/展开不抖：containment 与过渡只在外层', () => {
  it('n. 列表列容器 overflow hidden + contain paint（内容画不出去）', () => {
    render(<Harness />);
    const wrap = screen.getByTestId('chat-list-column-wrap');
    expect(wrap.style.overflow).toBe('hidden');
    expect(wrap.style.contain).toBe('paint');
    const col = screen.getByTestId('chat-list-column');
    expect(col.style.overflow).toBe('hidden');
    expect(col.style.whiteSpace).toBe('nowrap');
  });

  it('n2. 列内元素不做 transition: all（只补间颜色）', () => {
    render(<Harness />);
    const btn = screen.getByTestId('chat-new-btn');
    expect(btn.style.transition).not.toContain('all');
    expect(btn.style.transition).toContain('border-color');
    const src = readSrc('ai/GlobalChatListColumn.tsx');
    expect(src).not.toMatch(/transition:\s*'all/);
  });

  it('m. 收起后列表宽 0（无 1px 残缝），展开回到用户设的宽度', () => {
    const st = useGlobalAIAssistantStore.getState();
    st.setChatListAndPanelWidth(360, 900);
    expect(chatListWidthFor(false, 1920)).toBe(360);
    expect(chatListWidthFor(true, 1920)).toBe(0);
    expect(chatListWidthFor(false, 1920)).toBe(360);
  });

  it('m2. 视口放不下时这一列整项消失（0），不返回半截宽度', () => {
    expect(chatListWidthFor(false, 1000)).toBe(0);
    expect(clampChatListWidth(500, 1000)).toBeLessThanOrEqual(400);
  });
});
