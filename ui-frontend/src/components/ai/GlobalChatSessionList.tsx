/**
 * GlobalChatSessionList —— 全局面板的对话列表（T-229 抽出来）
 *
 * 为什么从 GlobalAIAssistant.tsx 里搬出来：那份 JSX 原来内联在 7000 行的组件里，
 * 「点新建有没有多一条」这件事只能靠人眼看。搬成独立组件后，占位行、进行中行、
 * 历史行三种状态都能拿一条假数据直接渲染验证（见 __tests__/t229.*）。
 *
 * 三种行各管一件事，不许合并：
 *  - 占位行（draft）：点了「新建对话」但还没有消息 —— 只活在前端内存，不落库；
 *  - 进行中行：有消息但还没有会话 id（老逻辑的兜底，保留）；
 *  - 历史行：真的落库过（localStorage/线程表）的会话。
 *
 * T-349：历史行的主行显示**对话摘要标题**（手动重命名 > AI 摘要 > 首条消息截断，
 * 规则在 sessionTitle.ts），次行仍是「N 条 · 时间」。标题过长单行省略，全文放 title 属性
 * ——一行装不下时还能悬停看全。
 *
 * T-403：历史行不再平铺，而是**分组树**（口径与本体一致）：
 *   置顶 → 今天 → 昨天 → 最近 7 天 → 更早 → 已归档
 *   · 分组边界按**本地日历日**算（今天/昨天/最近 7 天），不按「往前推 N×24h」，
 *     否则 23:50 说的话到次日 00:10 就跨组，用户会觉得分组在乱跳；
 *   · 空分组整块不渲染（能用的才展示）；
 *   · 组标题可折叠，折叠状态记在 localStorage（刷新后还在）；
 *   · 置顶 / 归档写在会话自身（pinnedAt / archivedAt），缺字段 = 未置顶 / 未归档，
 *     所以老数据不用迁移；归档只打标记不删数据，恢复就是去掉标记；
 *   · 组内排序默认「最近活动」倒序，可切成「创建时间」倒序，选择记在 localStorage；
 *   · 搜索跨分组：命中谁就把谁显示在它自己的分组下，并把命中的字高亮。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import React, { useState } from 'react';
import type { ChatSession } from '../GlobalAIAssistant.types';
import { formatSessionTime } from './chatSessionModel';
import { sessionDisplayTitle } from './sessionTitle';
import { isDraftPending, type NewChatDraft } from './newChatDraft';
import {
  CHAT_SESSION_ARCHIVE_LABEL,
  CHAT_SESSION_GROUP_ARCHIVED,
  CHAT_SESSION_GROUP_EARLIER,
  CHAT_SESSION_GROUP_LAST7,
  CHAT_SESSION_GROUP_PINNED,
  CHAT_SESSION_GROUP_TODAY,
  CHAT_SESSION_GROUP_YESTERDAY,
  CHAT_SESSION_MORE_LABEL,
  CHAT_SESSION_PIN_LABEL,
  CHAT_SESSION_REGENERATE_LABEL,
  CHAT_SESSION_RENAME_LABEL,
  CHAT_SESSION_RESTORE_LABEL,
  CHAT_SESSION_TITLE_INPUT_HINT,
  CHAT_SESSION_UNPIN_LABEL,
  NEW_CHAT_DRAFT_NOTE,
  NEW_CHAT_DRAFT_TITLE,
  chatSessionGroupToggleHint,
} from '@/design-system/copy/plainCopy';

/* ==================== 分组 / 排序的纯规则（单测直接吃这几个函数） ==================== */

/** 组内排序口径：最近活动（updatedAt）或创建时间（createdAt），都由新到旧 */
export type SessionSortMode = 'activity' | 'created';

/** 分组键：前五个是时间口径，最后两个是用户动作 */
export type SessionGroupKey = 'pinned' | 'today' | 'yesterday' | 'last7' | 'earlier' | 'archived';

export interface SessionGroup {
  key: SessionGroupKey;
  label: string;
  sessions: ChatSession[];
}

/** 排序选择（'activity' | 'created'）的存储键 */
export const SESSION_SORT_STORAGE_KEY = 'global_chat_session_sort';
/** 折叠了哪些分组：JSON 数组，只存组键 */
export const SESSION_COLLAPSED_STORAGE_KEY = 'global_chat_session_collapsed_groups';

const DAY_MS = 86400000;
const GROUP_LABELS: Record<SessionGroupKey, string> = {
  pinned: CHAT_SESSION_GROUP_PINNED,
  today: CHAT_SESSION_GROUP_TODAY,
  yesterday: CHAT_SESSION_GROUP_YESTERDAY,
  last7: CHAT_SESSION_GROUP_LAST7,
  earlier: CHAT_SESSION_GROUP_EARLIER,
  archived: CHAT_SESSION_GROUP_ARCHIVED,
};
/** 渲染顺序就是这一条：置顶永远最上面，已归档永远最下面 */
const GROUP_ORDER: SessionGroupKey[] = ['pinned', 'today', 'yesterday', 'last7', 'earlier', 'archived'];

export function sessionGroupLabel(key: SessionGroupKey): string {
  return GROUP_LABELS[key];
}

/** 本地日历日的零点时间戳（分组边界只认日历日，不认 24h 窗口） */
function startOfLocalDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/**
 * 会话的 updatedAt 距今差几个**日历日**：0=今天，1=昨天，2..7=最近 7 天，>7=更早。
 * 时间缺失/非法 => null（调用方落到「更早」，总比悄悄丢掉一条会话好）；
 * 时钟偏差导致的"未来时间"按今天算。
 */
export function calendarDaysAgo(now: Date, iso?: string | null): number | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return Math.round((startOfLocalDay(now) - startOfLocalDay(new Date(t))) / DAY_MS);
}

function activityTime(session: ChatSession): number {
  return Date.parse(session.updatedAt || session.createdAt || '') || 0;
}
function createdTime(session: ChatSession): number {
  return Date.parse(session.createdAt || session.updatedAt || '') || 0;
}
function pinnedTime(session: ChatSession): number {
  return Date.parse(session.pinnedAt || '') || 0;
}
function archivedTime(session: ChatSession): number {
  return Date.parse(session.archivedAt || '') || 0;
}

/**
 * 一条会话属于哪个分组。
 * 已归档优先于置顶：归档后它就在「已归档」里等恢复，置顶标记留着，
 * 恢复后自动回到置顶组（不替用户偷偷丢掉他做过的选择）。
 */
export function sessionGroupKey(session: ChatSession, now: Date): SessionGroupKey {
  if (session.archivedAt) return 'archived';
  if (session.pinnedAt) return 'pinned';
  const days = calendarDaysAgo(now, session.updatedAt || session.createdAt);
  if (days === null) return 'earlier';
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days <= 7) return 'last7';
  return 'earlier';
}

function sortWithinGroup(key: SessionGroupKey, sessions: ChatSession[], sortBy: SessionSortMode): ChatSession[] {
  if (key === 'pinned') {
    // 置顶组按"手什么时候点的置顶"倒序：刚置顶的那条一定在最上面
    return [...sessions].sort((a, b) => pinnedTime(b) - pinnedTime(a) || activityTime(b) - activityTime(a));
  }
  if (key === 'archived') {
    return [...sessions].sort((a, b) => archivedTime(b) - archivedTime(a) || activityTime(b) - activityTime(a));
  }
  return sortBy === 'created'
    ? [...sessions].sort((a, b) => createdTime(b) - createdTime(a))
    : [...sessions].sort((a, b) => activityTime(b) - activityTime(a));
}

/**
 * 把会话切成有序分组。**空分组不返回**（调用方也就不可能画出空标题）。
 * now 显式传入：分组边界由"今天几号"决定，测试里拿假时钟钉死。
 */
export function groupSessions(
  sessions: ChatSession[],
  now: Date,
  sortBy: SessionSortMode = 'activity',
): SessionGroup[] {
  const buckets = new Map<SessionGroupKey, ChatSession[]>();
  for (const session of sessions) {
    const key = sessionGroupKey(session, now);
    const list = buckets.get(key);
    if (list) list.push(session);
    else buckets.set(key, [session]);
  }
  return GROUP_ORDER.filter((key) => buckets.has(key)).map((key) => ({
    key,
    label: GROUP_LABELS[key],
    sessions: sortWithinGroup(key, buckets.get(key) as ChatSession[], sortBy),
  }));
}

/* ==================== 这两个偏好记在 localStorage ==================== */

export function readSessionSortMode(): SessionSortMode {
  try {
    return localStorage.getItem(SESSION_SORT_STORAGE_KEY) === 'created' ? 'created' : 'activity';
  } catch (e: any) {
    console.warn('[SessionList] 排序偏好读取失败，按最近活动显示:', e?.message);
    return 'activity';
  }
}

export function writeSessionSortMode(mode: SessionSortMode): void {
  try {
    localStorage.setItem(SESSION_SORT_STORAGE_KEY, mode);
  } catch (e: any) {
    console.warn('[SessionList] 排序偏好保存失败（本次会话内仍然生效）:', e?.message);
  }
}

export function readCollapsedGroups(): SessionGroupKey[] {
  try {
    const raw = localStorage.getItem(SESSION_COLLAPSED_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((k): k is SessionGroupKey => GROUP_ORDER.includes(k as SessionGroupKey));
  } catch (e: any) {
    console.warn('[SessionList] 分组折叠状态读取失败，全部展开:', e?.message);
    return [];
  }
}

export function writeCollapsedGroups(keys: SessionGroupKey[]): void {
  try {
    localStorage.setItem(SESSION_COLLAPSED_STORAGE_KEY, JSON.stringify(keys));
  } catch (e: any) {
    console.warn('[SessionList] 分组折叠状态保存失败（本次会话内仍然生效）:', e?.message);
  }
}

/* ==================== 视图 ==================== */

export interface GlobalChatSessionListProps {
  draft: NewChatDraft | null;
  sessions: ChatSession[];
  currentSessionId: string | null;
  /** 窗口里此刻有没有消息（决定"进行中"那一行要不要画） */
  hasMessages: boolean;
  searchText?: string;
  isDark: boolean;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  /** 手动重命名：写入手动标题，此后自动摘要标题不再覆盖它（T-349） */
  onRename?: (id: string, title: string) => void;
  /** 重新生成标题：是否二次确认由调用方决定（T-349） */
  onRegenerateTitle?: (id: string) => void;
  /** T-403：置顶 / 取消置顶（pinned=true 表示置顶） */
  onPin?: (id: string, pinned: boolean) => void;
  /** T-403：归档 / 恢复（archived=true 表示归档） */
  onArchive?: (id: string, archived: boolean) => void;
  /** T-403：组内排序口径，默认最近活动 */
  sortBy?: SessionSortMode;
  /** 底部内缩：最窄时手把那里会浮出一颗"收起"，列表不许被它压住最后一行 */
  bottomInset?: number;
}

/** 标题输入框共用样式（就地改名，不弹窗打断对话） */
const titleInputStyle: React.CSSProperties = {
  width: '100%',
  boxSizing: 'border-box',
  fontSize: 13,
  padding: '2px 6px',
  borderRadius: 4,
  border: '1px solid var(--ds-chat-list-accent)',
  background: 'transparent',
  color: 'var(--ds-text-primary)',
  outline: 'none',
};

const menuItemStyle: React.CSSProperties = {
  width: '100%',
  textAlign: 'left',
  padding: '6px 10px',
  border: 'none',
  borderRadius: 4,
  background: 'transparent',
  color: 'var(--ds-text-primary)',
  fontSize: 12,
  cursor: 'pointer',
};

/** 搜索命中处高亮：只加下划线+加粗，不改字号行高（否则整行高度会在输入时抖动） */
function highlightMatch(text: string, keyword: string): React.ReactNode {
  if (!keyword) return text;
  const lower = text.toLowerCase();
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let seq = 0;
  for (;;) {
    const at = lower.indexOf(keyword, cursor);
    if (at < 0) break;
    if (at > cursor) parts.push(text.slice(cursor, at));
    parts.push(
      <mark
        key={'hit-' + seq}
        data-testid="chat-session-match"
        style={{ background: 'transparent', color: 'inherit', fontWeight: 600, textDecoration: 'underline' }}
      >
        {text.slice(at, at + keyword.length)}
      </mark>,
    );
    cursor = at + keyword.length;
    seq += 1;
  }
  if (cursor === 0) return text;
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

export const GlobalChatSessionList: React.FC<GlobalChatSessionListProps> = ({
  draft,
  sessions,
  currentSessionId,
  hasMessages,
  searchText = '',
  isDark,
  onSelect,
  onDelete,
  onRename,
  onRegenerateTitle,
  onPin,
  onArchive,
  sortBy = 'activity',
  bottomInset = 0,
}) => {
  const textSecondary = 'var(--ds-text-secondary)';
  // T-246：取色一律走设计令牌，不再写字面量。成对存在（-dark）是因为本组件按 isDark
  // 形参取色，调用方不在本次边界内；命名与理由见 tokens/alias.css 的 T-246 段。
  const rowSelectedBg = isDark ? 'var(--ds-chat-list-selected-bg-dark)' : 'var(--ds-chat-list-selected-bg)';
  const rowHoverBg = isDark ? 'var(--ds-chat-list-row-hover-bg-dark)' : 'var(--ds-chat-list-row-hover-bg)';
  const accent = 'var(--ds-chat-list-accent)';
  const dangerFg = 'var(--ds-chat-list-danger-fg)';
  const fieldBg = isDark ? 'var(--ds-chat-list-field-bg-dark)' : 'var(--ds-chat-list-field-bg)';
  const divider = isDark ? 'var(--ds-chat-list-divider-dark)' : 'var(--ds-chat-list-divider)';
  const draftPending = isDraftPending(draft, { hasMessages, currentSessionId });
  const keyword = searchText.trim().toLowerCase();
  const inProgress = hasMessages && !currentSessionId;

  /* T-349：就地改名 / 更多菜单（同一时刻只允许一个菜单、一个输入框） */
  const [editingId, setEditingId] = useState<string | null>(null);
  const [titleDraft, setTitleDraft] = useState('');
  const [menuId, setMenuId] = useState<string | null>(null);
  /* T-403：折叠状态以 localStorage 为初始值 —— 刷新后保持折叠 */
  const [collapsedGroups, setCollapsedGroups] = useState<SessionGroupKey[]>(() => readCollapsedGroups());

  const commitRename = (id: string) => {
    const next = titleDraft.trim();
    setEditingId(null);
    setTitleDraft('');
    if (next) onRename?.(id, next);
  };
  const cancelRename = () => {
    setEditingId(null);
    setTitleDraft('');
  };

  const toggleGroup = (key: SessionGroupKey) => {
    const next = collapsedGroups.includes(key)
      ? collapsedGroups.filter((k) => k !== key)
      : [...collapsedGroups, key];
    setCollapsedGroups(next);
    writeCollapsedGroups(next);
  };

  // 搜索按「用户看见的那个名字」匹配：按摘要标题搜得到，按首条消息也该搜得到
  const displayOf = (session: ChatSession) => sessionDisplayTitle(session);
  const visible = sessions.filter(
    (s) => !keyword || searchMatch(displayOf(s), keyword),
  );
  // 搜索态忽略折叠：命中结果被一个折叠着的组吃掉，等于搜索坏了
  const groupCollapsed = (key: SessionGroupKey) => !keyword && collapsedGroups.includes(key);
  const groups = groupSessions(visible, new Date(), sortBy);
  const groupOf = new Map<string, SessionGroupKey>();
  for (const group of groups) for (const s of group.sessions) groupOf.set(s.id, group.key);

  const renderRow = (session: ChatSession) => {
    const isActive = session.id === currentSessionId;
    const displayTitle = displayOf(session) || '新对话';
    const menuOpen = menuId === session.id;
    const isArchived = groupOf.get(session.id) === 'archived';
    const hasMenu = Boolean(onRename || onRegenerateTitle || onPin || onArchive);
    return (
      <div
        key={session.id}
        data-testid="chat-session-row"
        data-group={groupOf.get(session.id)}
        onClick={() => { if (!isActive) onSelect(session.id); }}
        style={{
          padding: '10px 16px',
          cursor: isActive ? 'default' : 'pointer',
          background: isActive ? rowSelectedBg : 'transparent',
          borderLeft: isActive ? '3px solid ' + accent : '3px solid transparent',
          transition: 'background 0.15s',
        }}
        onMouseEnter={(e) => { if (!isActive) e.currentTarget.style.background = rowHoverBg; }}
        onMouseLeave={(e) => { if (!isActive) e.currentTarget.style.background = 'transparent'; }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            {editingId === session.id ? (
              <input
                data-testid="chat-session-title-input"
                aria-label={CHAT_SESSION_RENAME_LABEL}
                title={CHAT_SESSION_TITLE_INPUT_HINT}
                autoFocus
                value={titleDraft}
                style={titleInputStyle}
                onClick={(e) => e.stopPropagation()}
                onChange={(e) => setTitleDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') { e.preventDefault(); commitRename(session.id); }
                  if (e.key === 'Escape') { e.preventDefault(); cancelRename(); }
                }}
                onBlur={() => commitRename(session.id)}
              />
            ) : (
              <div
                data-testid="chat-session-title"
                title={displayTitle}
                style={{
                  fontSize: 13,
                  fontWeight: isActive ? 600 : 400,
                  color: 'var(--ds-text-primary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {highlightMatch(displayTitle, keyword)}
              </div>
            )}
            <div style={{ fontSize: 11, color: textSecondary }}>
              {session.parentId && (
                <span
                  data-testid="chat-session-fork-badge"
                  title={`分支自：${session.parentTitle || '另一条会话'}${session.forkTurn ? `（第 ${session.forkTurn} 轮）` : ''}`}
                  style={{
                    display: 'inline-block',
                    marginRight: 5,
                    padding: '0 4px',
                    borderRadius: 3,
                    background: 'var(--ds-bg-elevated)',
                    color: 'var(--ds-accent)',
                    fontSize: 10,
                    lineHeight: '14px',
                    verticalAlign: 'middle',
                  }}
                >
                  分支
                </span>
              )}
              {session.messages.length} 条
              {formatSessionTime(session.updatedAt) ? ' · ' + formatSessionTime(session.updatedAt) : ''}
            </div>
          </div>
          {hasMenu && (
            <button
              type="button"
              data-testid="chat-session-more"
              aria-label={CHAT_SESSION_MORE_LABEL}
              aria-expanded={menuOpen}
              title={CHAT_SESSION_MORE_LABEL}
              onClick={(e) => {
                e.stopPropagation();
                setMenuId(menuOpen ? null : session.id);
              }}
              style={{
                flexShrink: 0,
                width: 24,
                height: 24,
                borderRadius: 4,
                border: 'none',
                background: 'transparent',
                color: textSecondary,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: 12,
                opacity: menuOpen ? 1 : 0.5,
                transition: 'opacity 0.2s',
              }}
              onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; }}
              onMouseLeave={(e) => { if (!menuOpen) e.currentTarget.style.opacity = '0.5'; }}
            >
              ⋯
            </button>
          )}
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onDelete(session.id); }}
            aria-label={'删除对话 ' + displayTitle}
            title="删除这条对话"
            style={{
              flexShrink: 0,
              width: 24,
              height: 24,
              borderRadius: 4,
              border: 'none',
              background: 'transparent',
              color: textSecondary,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 12,
              opacity: 0.5,
              transition: 'opacity 0.2s',
            }}
            onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; e.currentTarget.style.color = dangerFg; }}
            onMouseLeave={(e) => { e.currentTarget.style.opacity = '0.5'; e.currentTarget.style.color = textSecondary; }}
          >
            ✕
          </button>
        </div>
        {menuOpen && (
          <div
            data-testid="chat-session-menu"
            onClick={(e) => e.stopPropagation()}
            style={{
              marginTop: 6,
              padding: 4,
              borderRadius: 6,
              border: '1px solid ' + divider,
              background: fieldBg,
              display: 'flex',
              flexDirection: 'column',
              gap: 2,
            }}
          >
            {onRename && (
              <button
                type="button"
                data-testid="chat-session-rename"
                style={menuItemStyle}
                onClick={() => {
                  setMenuId(null);
                  setEditingId(session.id);
                  setTitleDraft(displayTitle);
                }}
              >
                {CHAT_SESSION_RENAME_LABEL}
              </button>
            )}
            {onRegenerateTitle && (
              <button
                type="button"
                data-testid="chat-session-regenerate"
                style={menuItemStyle}
                onClick={() => {
                  setMenuId(null);
                  onRegenerateTitle(session.id);
                }}
              >
                {CHAT_SESSION_REGENERATE_LABEL}
              </button>
            )}
            {/* 归档组里的行不给「置顶」：归档优先，置顶了也回不到置顶组，
                能看见的每个入口都必须真的有用 */}
            {onPin && !isArchived && (
              <button
                type="button"
                data-testid="chat-session-pin"
                style={menuItemStyle}
                onClick={() => {
                  setMenuId(null);
                  onPin(session.id, !session.pinnedAt);
                }}
              >
                {session.pinnedAt ? CHAT_SESSION_UNPIN_LABEL : CHAT_SESSION_PIN_LABEL}
              </button>
            )}
            {onArchive && (
              <button
                type="button"
                data-testid={isArchived ? 'chat-session-restore' : 'chat-session-archive'}
                style={menuItemStyle}
                onClick={() => {
                  setMenuId(null);
                  onArchive(session.id, !isArchived);
                }}
              >
                {isArchived ? CHAT_SESSION_RESTORE_LABEL : CHAT_SESSION_ARCHIVE_LABEL}
              </button>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div
      data-testid="chat-session-list"
      style={{ flex: 1, overflowY: 'auto', padding: '4px 0', paddingBottom: 4 + bottomInset }}
    >
      {draftPending && (
        <div
          data-testid="chat-session-draft"
          aria-current="true"
          style={{
            padding: '10px 16px',
            background: rowSelectedBg,
            borderLeft: '3px solid ' + accent,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 16 }}>💬</span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div
                style={{
                  fontSize: 13,
                  fontWeight: 600,
                  color: 'var(--ds-text-primary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {NEW_CHAT_DRAFT_TITLE}
              </div>
              <div style={{ fontSize: 11, color: textSecondary }}>
                {formatSessionTime(draft!.createdAt)
                  ? NEW_CHAT_DRAFT_NOTE + ' · ' + formatSessionTime(draft!.createdAt)
                  : NEW_CHAT_DRAFT_NOTE}
              </div>
            </div>
          </div>
        </div>
      )}

      {inProgress && (
        <div
          data-testid="chat-session-in-progress"
          style={{
            padding: '10px 16px',
            background: rowSelectedBg,
            borderLeft: '3px solid ' + accent,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 16 }}>💬</span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div
                style={{
                  fontSize: 13,
                  fontWeight: 500,
                  color: 'var(--ds-text-primary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {(sessions[0]?.title || '新对话').slice(0, 20)}
              </div>
              <div style={{ fontSize: 11, color: textSecondary }}>进行中</div>
            </div>
          </div>
        </div>
      )}

      {groups.map((group) => {
        const collapsed = groupCollapsed(group.key);
        return (
          <div key={group.key} data-testid="chat-session-group" data-group={group.key}>
            <button
              type="button"
              data-testid="chat-session-group-header"
              data-group={group.key}
              aria-expanded={!collapsed}
              aria-label={chatSessionGroupToggleHint(group.label, collapsed)}
              title={chatSessionGroupToggleHint(group.label, collapsed)}
              onClick={() => toggleGroup(group.key)}
              style={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '6px 16px',
                border: 'none',
                background: 'transparent',
                color: textSecondary,
                fontSize: 11,
                fontWeight: 600,
                letterSpacing: 0.4,
                cursor: 'pointer',
                textAlign: 'left',
                transition: 'color 0.15s',
              }}
              onMouseEnter={(e) => { e.currentTarget.style.color = 'var(--ds-text-primary)'; }}
              onMouseLeave={(e) => { e.currentTarget.style.color = textSecondary; }}
            >
              <span style={{ width: 10, flexShrink: 0 }}>{collapsed ? '▸' : '▾'}</span>
              <span style={{ flexShrink: 0 }}>{group.label}</span>
              <span style={{ opacity: 0.7 }}>{group.sessions.length}</span>
            </button>
            {!collapsed && group.sessions.map(renderRow)}
          </div>
        );
      })}

      {!draftPending && !inProgress && visible.length === 0 && (
        <div
          data-testid="chat-session-empty"
          style={{ padding: '40px 16px', textAlign: 'center', color: textSecondary, fontSize: 13 }}
        >
          <div style={{ fontSize: 32, marginBottom: 8 }}>💬</div>
          <div>暂无历史对话</div>
          <div style={{ fontSize: 12, marginTop: 4 }}>点击"新建对话"开始</div>
        </div>
      )}
    </div>
  );
};

export default GlobalChatSessionList;
