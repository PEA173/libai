// @vitest-environment jsdom
/**
 * T-403 —— 会话列表分组 / 置顶 / 归档 / 排序（组件行为半边）
 *
 * 纯规则那一半在 t403.sessionGroups.test.tsx（假时钟钉分组口径）；
 * 这里钉用户真的会点的那四下：折叠、置顶、归档/恢复、排序切换、跨分组搜索。
 *
 * Harness 里的 onPin / onArchive 与 GlobalAIAssistant 的写入口径一模一样
 * （写 pinnedAt / archivedAt，取消时 delete 该键），所以这些断言不是"测试自己骗自己"。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, within, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import React, { useState } from 'react';
import type { ChatSession, Message } from '../../GlobalAIAssistant.types';
import { saveSessions, SESSIONS_KEY } from '../../GlobalAIAssistant.types';
import {
  GlobalChatSessionList,
  SESSION_COLLAPSED_STORAGE_KEY,
  SESSION_SORT_STORAGE_KEY,
} from '../GlobalChatSessionList';
import { GlobalChatListColumn } from '../GlobalChatListColumn';

const NOW = new Date('2026-11-03T10:00:00');

const msg = (content: string): Message => ({
  id: 'm-' + content, role: 'user', content, timestamp: '2026-11-03T09:00:00', status: 'done',
});

const mk = (id: string, name: string, over: Partial<ChatSession> = {}): ChatSession => ({
  id,
  title: '',
  summaryTitle: name,
  messages: [msg(id)],
  createdAt: '2026-11-03T09:00:00',
  updatedAt: '2026-11-03T09:00:00',
  ...over,
});

const TODAY = mk('s-today', '今天聊的事', { updatedAt: '2026-11-03T09:00:00' });
const YESTERDAY = mk('s-yesterday', '昨天聊的事', { updatedAt: '2026-11-02T21:00:00' });
const THREE_DAYS = mk('s-3d', '三天前聊的事', { updatedAt: '2026-10-31T09:00:00' });
const EIGHT_DAYS = mk('s-8d', '周记整理', { updatedAt: '2026-10-26T09:00:00' });
const THIRTY_DAYS = mk('s-30d', '三十天前聊的事', { updatedAt: '2026-10-04T09:00:00' });
const FIVE = [TODAY, YESTERDAY, THREE_DAYS, EIGHT_DAYS, THIRTY_DAYS];

/** 与面板同一套写入逻辑：置顶/归档只动一个字段，取消就删键 */
function applyPin(sessions: ChatSession[], id: string, pinned: boolean): ChatSession[] {
  const at = new Date().toISOString();
  return sessions.map((s) => {
    if (s.id !== id) return s;
    const next = { ...s };
    if (pinned) next.pinnedAt = at;
    else delete next.pinnedAt;
    return next;
  });
}
function applyArchive(sessions: ChatSession[], id: string, archived: boolean): ChatSession[] {
  const at = new Date().toISOString();
  return sessions.map((s) => {
    if (s.id !== id) return s;
    const next = { ...s };
    if (archived) next.archivedAt = at;
    else delete next.archivedAt;
    return next;
  });
}

const Harness: React.FC<{ initial: ChatSession[]; searchText?: string }> = ({ initial, searchText = '' }) => {
  const [sessions, setSessions] = useState<ChatSession[]>(initial);
  const commit = (next: ChatSession[]) => { saveSessions(next); setSessions(next); };
  return (
    <GlobalChatSessionList
      draft={null}
      sessions={sessions}
      currentSessionId={null}
      hasMessages={false}
      searchText={searchText}
      isDark={false}
      onSelect={() => {}}
      onDelete={() => {}}
      onRename={() => {}}
      onRegenerateTitle={() => {}}
      onPin={(id, pinned) => commit(applyPin(sessions, id, pinned))}
      onArchive={(id, archived) => commit(applyArchive(sessions, id, archived))}
    />
  );
};

const rows = () => screen.getAllByTestId('chat-session-row');
const rowTitles = () => rows().map((r) => within(r).getByTestId('chat-session-title').textContent);
const headers = () => screen.getAllByTestId('chat-session-group-header');
const headerLabels = () => headers().map((h) => h.textContent);
const rowOf = (title: string) => rows().find((r) => within(r).getByTestId('chat-session-title').textContent === title) as HTMLElement;
const openMenu = (title: string) => fireEvent.click(within(rowOf(title)).getByTestId('chat-session-more'));

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a 分组：五条会话按时间落到四组，且顺序固定', () => {
  it('组标题顺序是 今天 → 昨天 → 最近 7 天 → 更早', () => {
    render(<Harness initial={FIVE} />);
    expect(headerLabels().map((t) => (t as string).replace(/\d+$/, ''))).toEqual([
      '▾今天', '▾昨天', '▾最近 7 天', '▾更早',
    ]);
    expect(rows()).toHaveLength(5);
    expect(rowOf('今天聊的事').getAttribute('data-group')).toBe('today');
    expect(rowOf('昨天聊的事').getAttribute('data-group')).toBe('yesterday');
    expect(rowOf('三天前聊的事').getAttribute('data-group')).toBe('last7');
    expect(rowOf('周记整理').getAttribute('data-group')).toBe('earlier');
    expect(rowOf('三十天前聊的事').getAttribute('data-group')).toBe('earlier');
  });
});

describe('b 组标题折叠：点了就收起，刷新后还收着', () => {
  it('点「今天」⇒ 这一组的行消失、aria-expanded=false，其他组不受影响', () => {
    render(<Harness initial={FIVE} />);
    expect(rows()).toHaveLength(5);
    fireEvent.click(within(headers()[0]).getByText('今天'));
    expect(screen.queryByText('今天聊的事')).toBeNull();
    expect(rows()).toHaveLength(4);
    expect(headers()[0].getAttribute('aria-expanded')).toBe('false');
    expect(headers()[1].getAttribute('aria-expanded')).toBe('true');
    // 其他组照常
    expect(rowOf('昨天聊的事')).toBeTruthy();
  });

  it('折叠状态写进 localStorage，重新挂载（=刷新）后仍是折叠的', () => {
    render(<Harness initial={FIVE} />);
    fireEvent.click(within(headers()[2]).getByText('最近 7 天'));
    expect(JSON.parse(localStorage.getItem(SESSION_COLLAPSED_STORAGE_KEY) as string)).toEqual(['last7']);
    cleanup();
    render(<Harness initial={FIVE} />);
    expect(screen.queryByText('三天前聊的事')).toBeNull();
    expect(headers()[2].getAttribute('aria-expanded')).toBe('false');
  });

  it('搜索时忽略折叠：命中结果不会被一个折叠着的组吃掉', () => {
    localStorage.setItem(SESSION_COLLAPSED_STORAGE_KEY, JSON.stringify(['earlier']));
    render(<Harness initial={FIVE} searchText="周记" />);
    expect(rowOf('周记整理')).toBeTruthy();
  });
});

describe('c 置顶：进「置顶」组最上面，取消后回原组', () => {
  it('置顶 8 天前的会话 ⇒ 置顶组出现在最上面且只有它；取消置顶 ⇒ 回「更早」', () => {
    render(<Harness initial={FIVE} />);
    openMenu('周记整理');
    fireEvent.click(screen.getByTestId('chat-session-pin'));
    expect(headers()[0].getAttribute('data-group')).toBe('pinned');
    expect(headerLabels()[0]).toContain('置顶');
    expect(rows()[0].getAttribute('data-group')).toBe('pinned');
    expect(within(rows()[0]).getByTestId('chat-session-title')).toHaveTextContent('周记整理');
    // 主列表里不会重复出现第二条
    expect(rows().filter((r) => within(r).getByTestId('chat-session-title').textContent === '周记整理')).toHaveLength(1);
    // 落库：pinnedAt 写进会话
    expect(JSON.parse(localStorage.getItem(SESSIONS_KEY) as string).find((s: ChatSession) => s.id === 's-8d').pinnedAt).toBeTruthy();

    // 取消置顶（同一条会话，菜单里变成「取消置顶」）
    openMenu('周记整理');
    expect(screen.getByTestId('chat-session-pin')).toHaveTextContent('取消置顶');
    fireEvent.click(screen.getByTestId('chat-session-pin'));
    expect(headers().some((h) => h.getAttribute('data-group') === 'pinned')).toBe(false);
    expect(rowOf('周记整理').getAttribute('data-group')).toBe('earlier');
  });

  it('先后置顶两条 ⇒ 后置顶的排在上面（置顶时间倒序）', () => {
    render(<Harness initial={FIVE} />);
    openMenu('周记整理');
    fireEvent.click(screen.getByTestId('chat-session-pin'));
    vi.setSystemTime(new Date('2026-11-03T10:05:00'));
    openMenu('三十天前聊的事');
    fireEvent.click(screen.getByTestId('chat-session-pin'));
    expect(rows().slice(0, 2).map((r) => within(r).getByTestId('chat-session-title').textContent)).toEqual([
      '三十天前聊的事', '周记整理',
    ]);
  });
});

describe('d 归档：从主列表消失、进「已归档」、可恢复', () => {
  it('归档 今天那一条 ⇒ 主列表少一条、已归档组在最下面出现，恢复后回到「今天」', () => {
    render(<Harness initial={FIVE} />);
    openMenu('今天聊的事');
    fireEvent.click(screen.getByTestId('chat-session-archive'));
    expect(rowOf('今天聊的事').getAttribute('data-group')).toBe('archived');
    expect(headers().length).toBe(4); // 今天（空了）不渲染，新增已归档
    expect(headers().map((h) => h.getAttribute('data-group'))).toEqual(['yesterday', 'last7', 'earlier', 'archived']);
    expect(headerLabels()[3]).toContain('已归档');
    // 归档落库：archivedAt 写进会话，内容一条不少
    const stored = JSON.parse(localStorage.getItem(SESSIONS_KEY) as string).find((s: ChatSession) => s.id === 's-today');
    expect(stored.archivedAt).toBeTruthy();
    expect(stored.messages).toHaveLength(1);

    // 恢复
    openMenu('今天聊的事');
    expect(screen.getByTestId('chat-session-restore')).toHaveTextContent('恢复');
    fireEvent.click(screen.getByTestId('chat-session-restore'));
    expect(rowOf('今天聊的事').getAttribute('data-group')).toBe('today');
    expect(headers().some((h) => h.getAttribute('data-group') === 'archived')).toBe(false);
  });

  it('归档组里没有「置顶」入口（归档优先，点了也回不去，索性不给）', () => {
    render(<Harness initial={FIVE} />);
    openMenu('今天聊的事');
    fireEvent.click(screen.getByTestId('chat-session-archive'));
    openMenu('今天聊的事');
    expect(screen.queryByTestId('chat-session-pin')).toBeNull();
    expect(screen.getByTestId('chat-session-restore')).toBeInTheDocument();
  });
});

describe('e 排序切换：最近活动 / 创建时间都对，且记住选择', () => {
  const A = mk('s-a', 'A 会话', { createdAt: '2026-11-01T09:00:00', updatedAt: '2026-11-03T09:00:00' });
  const B = mk('s-b', 'B 会话', { createdAt: '2026-11-03T08:00:00', updatedAt: '2026-11-03T08:30:00' });

  const renderColumn = () => render(
    <GlobalChatListColumn
      draft={null}
      draftPending={false}
      sessions={[A, B]}
      currentSessionId={null}
      hasMessages={false}
      searchText=""
      onSearchTextChange={() => {}}
      isDark={false}
      onNewChat={() => {}}
      onSelect={() => {}}
      onDelete={() => {}}
    />,
  );

  it('默认「最近活动」倒序：A（更近）在 B 前；切「创建时间」后反过来', () => {
    renderColumn();
    expect(rowTitles()).toEqual(['A 会话', 'B 会话']);
    expect(screen.getByTestId('chat-sort-activity').getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByTestId('chat-sort-created'));
    expect(rowTitles()).toEqual(['B 会话', 'A 会话']);
    expect(screen.getByTestId('chat-sort-created').getAttribute('aria-pressed')).toBe('true');
    expect(localStorage.getItem(SESSION_SORT_STORAGE_KEY)).toBe('created');
  });

  it('刷新后仍是「创建时间」：重新挂载列组件顺序不变', () => {
    renderColumn();
    fireEvent.click(screen.getByTestId('chat-sort-created'));
    cleanup();
    renderColumn();
    expect(rowTitles()).toEqual(['B 会话', 'A 会话']);
    expect(screen.getByTestId('chat-sort-created').getAttribute('aria-pressed')).toBe('true');
  });
});

describe('f 搜索跨分组：命中谁就显示在谁的分组下，并把命中的字高亮', () => {
  it('搜「周记」⇒ 只剩更早组那条，且命中处有 mark', () => {
    render(<Harness initial={FIVE} searchText="周记" />);
    expect(rows()).toHaveLength(1);
    const row = rows()[0];
    expect(row.getAttribute('data-group')).toBe('earlier');
    expect(headers()).toHaveLength(1);
    expect(headers()[0].getAttribute('data-group')).toBe('earlier');
    const marks = within(row).getAllByTestId('chat-session-match');
    expect(marks).toHaveLength(1);
    expect(marks[0]).toHaveTextContent('周记');
    // 不命中的分组整块不渲染
    expect(screen.queryByText('今天聊的事')).toBeNull();
  });

  it('搜索不改变分组归属：同组多条命中仍在该组内，其他组不出现', () => {
    render(<Harness initial={FIVE} searchText="聊的事" />);
    expect(rows()).toHaveLength(4);
    expect(headers().map((h) => h.getAttribute('data-group'))).toEqual(['today', 'yesterday', 'last7', 'earlier']);
    expect(rowOf('今天聊的事').getAttribute('data-group')).toBe('today');
  });
});
