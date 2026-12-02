/**
 * 消息搜索 —— 三处 AI 面板共用。
 *
 * 从 GlobalAIAssistant 的内联实现搬出来，拆成三块：
 * - filterMessagesByQuery：纯函数，命中判定唯一口径；
 * - useMessageSearch：搜索状态机（开关 / 查询 / 结果 / 当前位置），只读调用方给的 messages，
 *   不碰 store、不发请求 —— 数据源完全由 props 决定；
 * - MessageSearchBar / MessageSearchTrigger：搜索条与头部触发按钮（纯展示）。
 *
 * 跨会话检索（后端 FTS5）不在这里：它需要会话列表与后端索引，属于调用方逻辑。
 */
import React, { useCallback, useMemo, useState } from 'react';
import { AssistantHeaderIconButton } from './MemoryCapsule';

export interface SearchableMessage {
  id?: string;
  content?: string;
}

/** 查询为空 → 空结果（而不是「全部命中」），避免打开搜索就高亮整屏 */
export function filterMessagesByQuery<T extends SearchableMessage>(
  messages: readonly T[] | null | undefined,
  query: string,
): T[] {
  const list = Array.isArray(messages) ? messages : [];
  const q = query.trim().toLowerCase();
  if (!q) return [];
  return list.filter((m) => (m.content ?? '').toLowerCase().includes(q));
}

export interface UseMessageSearchResult<T extends SearchableMessage> {
  open: boolean;
  query: string;
  matches: T[];
  matchIndex: number;
  current: T | undefined;
  openSearch: () => void;
  closeSearch: () => void;
  setQuery: (q: string) => void;
  next: () => void;
  prev: () => void;
}

export function useMessageSearch<T extends SearchableMessage>(
  messages: readonly T[] | null | undefined,
): UseMessageSearchResult<T> {
  const [open, setOpen] = useState(false);
  const [query, setQueryState] = useState('');
  const [rawIndex, setRawIndex] = useState(0);

  const matches = useMemo(() => filterMessagesByQuery(messages, query), [messages, query]);
  const count = matches.length;
  // 结果集变化后旧下标可能越界：读的时候夹一次，不做 setState 副作用
  const matchIndex = count === 0 ? 0 : Math.min(rawIndex, count - 1);

  const openSearch = useCallback(() => setOpen(true), []);
  const closeSearch = useCallback(() => {
    setOpen(false);
    setQueryState('');
    setRawIndex(0);
  }, []);
  const setQuery = useCallback((q: string) => {
    setQueryState(q);
    setRawIndex(0);
  }, []);
  const next = useCallback(() => {
    setRawIndex((i) => (count === 0 ? 0 : (Math.min(i, count - 1) + 1) % count));
  }, [count]);
  const prev = useCallback(() => {
    setRawIndex((i) => (count === 0 ? 0 : (Math.min(i, count - 1) - 1 + count) % count));
  }, [count]);

  return {
    open, query, matches, matchIndex, current: matches[matchIndex],
    openSearch, closeSearch, setQuery, next, prev,
  };
}

export interface MessageSearchTriggerProps {
  onClick: () => void;
  active?: boolean;
  disabled?: boolean;
  title?: string;
  testId?: string;
}

export const MessageSearchTrigger: React.FC<MessageSearchTriggerProps> = ({
  onClick,
  active = false,
  disabled = false,
  title = '搜索消息 (Ctrl+F)',
  testId = 'message-search-trigger',
}) => (
  <AssistantHeaderIconButton
    onClick={onClick}
    title={title}
    disabled={disabled}
    active={active}
    testId={testId}
  >
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="11" cy="11" r="8" />
      <line x1="21" y1="21" x2="16.65" y2="16.65" />
    </svg>
  </AssistantHeaderIconButton>
);

export interface MessageSearchBarProps {
  query: string;
  onQueryChange: (q: string) => void;
  /** 命中条数 */
  matchCount: number;
  /** 当前第几个（0 基） */
  matchIndex?: number;
  onNext?: () => void;
  onPrev?: () => void;
  onClose: () => void;
  placeholder?: string;
  /** 范围标签（本会话 / 跨会话）；不传则不显示范围切换 */
  scopeLabel?: string;
  /** 范围当前是否处于「跨会话」（决定范围按钮高亮） */
  scopeActive?: boolean;
  onToggleScope?: () => void;
  inputRef?: React.Ref<HTMLInputElement>;
  onKeyDown?: React.KeyboardEventHandler<HTMLInputElement>;
  testId?: string;
}

const navBtnStyle: React.CSSProperties = {
  width: 22,
  height: 22,
  borderRadius: 'var(--ds-radius-control)',
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-bg-surface)',
  color: 'var(--ds-text-secondary)',
  cursor: 'pointer',
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  fontSize: 12,
  lineHeight: 1,
};

export const MessageSearchBar: React.FC<MessageSearchBarProps> = ({
  query,
  onQueryChange,
  matchCount,
  matchIndex = 0,
  onNext,
  onPrev,
  onClose,
  placeholder = '搜索当前会话消息…',
  scopeLabel,
  scopeActive = false,
  onToggleScope,
  inputRef,
  onKeyDown,
  testId = 'message-search-bar',
}) => (
  <div
    data-testid={testId}
    role="search"
    style={{
      display: 'flex',
      alignItems: 'center',
      gap: 8,
      padding: '8px 16px',
      background: 'var(--ds-bg-canvas)',
      borderBottom: '1px solid var(--ds-border)',
      flexShrink: 0,
    }}
  >
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
      <circle cx="11" cy="11" r="8" />
      <line x1="21" y1="21" x2="16.65" y2="16.65" />
    </svg>
    <input
      ref={inputRef}
      data-testid="message-search-input"
      placeholder={placeholder}
      value={query}
      onChange={(e) => onQueryChange(e.target.value)}
      onKeyDown={onKeyDown}
      style={{
        flex: 1,
        minWidth: 0,
        border: '1px solid var(--ds-border)',
        borderRadius: 'var(--ds-radius-control)',
        padding: '4px 10px',
        fontSize: 13,
        background: 'var(--ds-bg-surface)',
        color: 'var(--ds-text-primary)',
        outline: 'none',
      }}
    />
    {onToggleScope && scopeLabel && (
      <button
        type="button"
        onClick={onToggleScope}
        title="切换搜索范围：当前会话 / 跨所有历史会话"
        style={{
          border: 'none',
          background: scopeActive ? 'var(--ds-accent)' : 'var(--ds-bg-surface-selected)',
          color: scopeActive ? 'var(--ds-text-on-brand)' : 'var(--ds-text-secondary)',
          borderRadius: 'var(--ds-radius-control)',
          padding: '2px 6px',
          fontSize: 10,
          fontWeight: 600,
          cursor: 'pointer',
          whiteSpace: 'nowrap',
          flexShrink: 0,
        }}
      >
        {scopeLabel}
      </button>
    )}
    <span
      data-testid="message-search-count"
      style={{ fontSize: 11, color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap', minWidth: 40, textAlign: 'center' }}
    >
      {!query.trim() ? '' : matchCount > 0 ? `${matchIndex + 1}/${matchCount}` : '无匹配'}
    </span>
    {onPrev && (
      <button type="button" onClick={onPrev} title="上一个 (Shift+Enter)" aria-label="上一个匹配" style={navBtnStyle}>↑</button>
    )}
    {onNext && (
      <button type="button" onClick={onNext} title="下一个 (Enter)" aria-label="下一个匹配" style={navBtnStyle}>↓</button>
    )}
    <button
      type="button"
      onClick={onClose}
      title="关闭搜索 (Esc)"
      aria-label="关闭搜索"
      style={{ ...navBtnStyle, border: 'none', background: 'transparent', color: 'var(--ds-text-tertiary)' }}
    >
      ✕
    </button>
  </div>
);

export default MessageSearchBar;
