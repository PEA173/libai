// @vitest-environment jsdom
/**
 * T-403 —— 会话列表分组 / 置顶 / 归档 / 排序
 *
 * 本文件钉「纯规则」那半边：分组口径（今天/昨天/最近 7 天/更早）、旧数据兼容、空分组不返回。
 * 组件行为那半边在 t403.sessionList.interactions.test.tsx。
 *
 * 分组用**假时钟**（只伪造 Date，不伪造定时器，免得 React 渲染被卡住）：
 * 分组边界取决于"今天几号"，用真时钟写断言就等于明天开始红。
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ChatSession, Message } from '../../GlobalAIAssistant.types';
import { saveSessions, loadSessions, SESSIONS_KEY } from '../../GlobalAIAssistant.types';
import {
  GlobalChatSessionList,
  calendarDaysAgo,
  groupSessions,
  sessionGroupKey,
  sessionGroupLabel,
  SESSION_COLLAPSED_STORAGE_KEY,
  SESSION_SORT_STORAGE_KEY,
} from '../GlobalChatSessionList';

/** 假时钟：2026-11-03 10:00 本地时间 */
const NOW = new Date('2026-11-03T10:00:00');

const msg = (content: string): Message => ({
  id: 'm-' + content, role: 'user', content, timestamp: '2026-11-03T09:00:00', status: 'done',
});

const mk = (id: string, over: Partial<ChatSession> = {}): ChatSession => ({
  id,
  title: '',
  messages: [msg(id)],
  createdAt: '2026-11-03T09:00:00',
  updatedAt: '2026-11-03T09:00:00',
  ...over,
});

/** 五条会话：今天 / 昨天 / 3 天前（最近 7 天）/ 8 天前 / 30 天前（更早） */
const FIVE: ChatSession[] = [
  mk('s-today', { messages: [msg('今天聊的事')], updatedAt: '2026-11-03T09:00:00' }),
  mk('s-yesterday', { messages: [msg('昨天聊的事')], updatedAt: '2026-11-02T21:00:00' }),
  mk('s-3d', { messages: [msg('三天前聊的事')], updatedAt: '2026-10-31T09:00:00' }),
  mk('s-8d', { messages: [msg('八天前聊的事')], updatedAt: '2026-10-26T09:00:00' }),
  mk('s-30d', { messages: [msg('三十天前聊的事')], updatedAt: '2026-10-04T09:00:00' }),
];

const idsOf = (sessions: ChatSession[]) => sessions.map((s) => s.id);

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a 分组口径：今天 / 昨天 / 最近 7 天 / 更早（本体同口径）', () => {
  it('日历日差：0=今天、1=昨天、2..7=最近 7 天、>7=更早', () => {
    expect(calendarDaysAgo(NOW, '2026-11-03T00:30:00')).toBe(0);
    expect(calendarDaysAgo(NOW, '2026-11-02T23:55:00')).toBe(1);
    expect(calendarDaysAgo(NOW, '2026-10-31T09:00:00')).toBe(3);
    expect(calendarDaysAgo(NOW, '2026-10-27T09:00:00')).toBe(7);
    expect(calendarDaysAgo(NOW, '2026-10-26T09:00:00')).toBe(8);
    // 缺失/非法时间不猜，交给「更早」
    expect(calendarDaysAgo(NOW, '')).toBeNull();
    expect(calendarDaysAgo(NOW, 'not-a-date')).toBeNull();
  });

  it('跨零点不跨组：23:59 的话第二天 00:01 才落到「昨天」，不是凭空多一组', () => {
    const late = mk('s-late', { updatedAt: '2026-11-02T23:59:00' });
    const nextDay = new Date('2026-11-03T00:01:00');
    expect(sessionGroupKey(late, nextDay)).toBe('yesterday');
    expect(sessionGroupKey(late, NOW)).toBe('yesterday');
    // 同一天的 00:01 与 23:59 都在「今天」
    expect(sessionGroupKey(mk('x', { updatedAt: '2026-11-03T00:01:00' }), NOW)).toBe('today');
  });

  it('五条会话落到四组：今天 / 昨天 / 最近 7 天 / 更早', () => {
    const groups = groupSessions(FIVE, NOW);
    expect(groups.map((g) => g.key)).toEqual(['today', 'yesterday', 'last7', 'earlier']);
    expect(groups.map((g) => g.label)).toEqual(['今天', '昨天', '最近 7 天', '更早']);
    expect(idsOf(groups[0].sessions)).toEqual(['s-today']);
    expect(idsOf(groups[1].sessions)).toEqual(['s-yesterday']);
    expect(idsOf(groups[2].sessions)).toEqual(['s-3d']);
    // 8 天前和 30 天前都在「更早」，组内按最近活动倒序
    expect(idsOf(groups[3].sessions)).toEqual(['s-8d', 's-30d']);
  });

  it('组标题文案与分组键一一对应', () => {
    expect(sessionGroupLabel('pinned')).toBe('置顶');
    expect(sessionGroupLabel('today')).toBe('今天');
    expect(sessionGroupLabel('yesterday')).toBe('昨天');
    expect(sessionGroupLabel('last7')).toBe('最近 7 天');
    expect(sessionGroupLabel('earlier')).toBe('更早');
    expect(sessionGroupLabel('archived')).toBe('已归档');
  });
});

describe('g 旧数据兼容：缺 pinnedAt / archivedAt 的会话照常进时间组', () => {
  it('没有新字段的会话既不进「置顶」也不进「已归档」', () => {
    const legacy = [
      mk('s-legacy-today', { updatedAt: '2026-11-03T08:00:00' }),
      mk('s-legacy-old', { updatedAt: '2026-09-01T08:00:00' }),
    ];
    expect(legacy.every((s) => s.pinnedAt === undefined && s.archivedAt === undefined)).toBe(true);
    const groups = groupSessions(legacy, NOW);
    expect(groups.map((g) => g.key)).toEqual(['today', 'earlier']);
  });

  it('localStorage 里的老结构（无新字段）能被 loadSessions 原样读回并正常分组', () => {
    // 直接把 T-349 之前的老结构写进存储：只有 id/title/messages/createdAt/updatedAt
    localStorage.setItem(SESSIONS_KEY, JSON.stringify([
      { id: 'old-1', title: '旧会话', messages: [msg('旧的第一条')], createdAt: '2026-11-03T07:00:00', updatedAt: '2026-11-03T07:30:00' },
      { id: 'old-2', title: '更旧的会话', messages: [msg('旧的第二条')], createdAt: '2026-10-01T07:00:00', updatedAt: '2026-10-01T07:30:00' },
    ]));
    const loaded = loadSessions();
    expect(loaded).toHaveLength(2);
    expect(loaded[0].pinnedAt).toBeUndefined();
    expect(loaded[0].archivedAt).toBeUndefined();
    const groups = groupSessions(loaded, NOW);
    expect(groups.map((g) => g.key)).toEqual(['today', 'earlier']);
    expect(idsOf(groups[1].sessions)).toEqual(['old-2']);
  });

  it('旧会话在界面上照常出现在自己的时间组里（不需要任何迁移动作）', () => {
    render(
      <GlobalChatSessionList
        draft={null}
        sessions={[mk('s-legacy', { messages: [msg('旧数据也要看得见')], updatedAt: '2026-10-20T09:00:00' })]}
        currentSessionId={null}
        hasMessages={false}
        isDark={false}
        onSelect={() => {}}
        onDelete={() => {}}
      />,
    );
    expect(screen.getAllByTestId('chat-session-row')).toHaveLength(1);
    expect(screen.getByTestId('chat-session-row').getAttribute('data-group')).toBe('earlier');
    expect(screen.getByTestId('chat-session-group-header')).toHaveTextContent('更早');
  });
});

describe('h 空分组不渲染（能用的才展示）', () => {
  it('只有今天有会话 ⇒ 只返回「今天」一组', () => {
    const groups = groupSessions([mk('only-today')], NOW);
    expect(groups.map((g) => g.key)).toEqual(['today']);
  });

  it('一条会话都没有 ⇒ 一组都不返回（交给空态，不画空标题）', () => {
    expect(groupSessions([], NOW)).toEqual([]);
  });

  it('界面上只画有内容的分组标题：没有「昨天」「已归档」这种空壳', () => {
    render(
      <GlobalChatSessionList
        draft={null}
        sessions={[mk('only-today', { messages: [msg('今天唯一的对话')] })]}
        currentSessionId={null}
        hasMessages={false}
        isDark={false}
        onSelect={() => {}}
        onDelete={() => {}}
      />,
    );
    const headers = screen.getAllByTestId('chat-session-group-header');
    expect(headers).toHaveLength(1);
    expect(headers[0]).toHaveTextContent('今天');
    expect(screen.queryByText('昨天')).toBeNull();
    expect(screen.queryByText('最近 7 天')).toBeNull();
    expect(screen.queryByText('已归档')).toBeNull();
  });
});

describe('偏好存储键：排序与折叠各自一个键，互不覆盖', () => {
  it('两个键名固定（改名等于让老用户的偏好悄悄失效）', () => {
    expect(SESSION_SORT_STORAGE_KEY).toBe('global_chat_session_sort');
    expect(SESSION_COLLAPSED_STORAGE_KEY).toBe('global_chat_session_collapsed_groups');
  });

  it('会话存储仍是 global_chat_sessions，新增的是会话上的字段而不是换表', () => {
    saveSessions([mk('s-pinned', { pinnedAt: '2026-11-03T09:30:00' })]);
    const raw = JSON.parse(localStorage.getItem(SESSIONS_KEY) as string);
    expect(raw[0].pinnedAt).toBe('2026-11-03T09:30:00');
    expect(localStorage.getItem('global_chat_sessions')).toBeTruthy();
  });
});
