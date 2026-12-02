/**
 * GlobalChatListColumn —— 全局面板的对话列表整列（搜索 + 新建 + 列表 + 宽度把手）
 *
 * T-229 从 GlobalAIAssistant.tsx 里整块搬出来（原来内联在 7000 行组件的 JSX 里）。
 * 搬出来有三个实打实的原因，不是为了好看：
 *  1. 「点新建对话，列表里到底多没多一条」得能被渲染测试直接看见；
 *  2. 拖拽把手的命中区域必须与面板级把手分得开，独立组件才好断言；
 *  3. 展开/收起时的几何约束（不溢到对话区、不 1px 缝隙）需要一个明确的盒子。
 *
 * 布局不变式（用户 2026-10-26 报「极短时间变形，列表文字闪现在 AI 面板中」）：
 *  - 整个列 overflow: hidden + contain: paint：内容在任何一帧都画不出这个盒子；
 *  - 过渡只发生在**外层宽度**上（.ai-panel-sidebar 的 width transition），
 *    列内元素一律不写 transition: all —— 那会把颜色/位移一起补间，正是抖动来源；
 *  - 文本一律 nowrap：换行会让高度在过渡中跳动。
 */
import React, { useState } from 'react';
import type { ChatSession } from '../GlobalAIAssistant.types';
import {
  GlobalChatSessionList,
  readSessionSortMode,
  writeSessionSortMode,
  type SessionSortMode,
} from './GlobalChatSessionList';
import type { NewChatDraft } from './newChatDraft';
import {
  CHAT_SESSION_SORT_ACTIVITY,
  CHAT_SESSION_SORT_CREATED,
  CHAT_SESSION_SORT_LABEL,
  NEW_CHAT_DRAFT_BUTTON_HINT,
} from '@/design-system/copy/plainCopy';

export interface GlobalChatListColumnProps {
  draft: NewChatDraft | null;
  draftPending: boolean;
  sessions: ChatSession[];
  currentSessionId: string | null;
  hasMessages: boolean;
  searchText: string;
  onSearchTextChange: (value: string) => void;
  isDark: boolean;
  onNewChat: () => void;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  /** T-349：手动重命名（手动标题优先于自动摘要标题） */
  onRename?: (id: string, title: string) => void;
  /** T-349：重新生成摘要标题（覆盖手动标题前由面板二次确认） */
  onRegenerateTitle?: (id: string) => void;
  /** T-403：置顶 / 取消置顶 */
  onPin?: (id: string, pinned: boolean) => void;
  /** T-403：归档 / 恢复 */
  onArchive?: (id: string, archived: boolean) => void;
  /** 拖到最窄时把列表内容整体上收，避免「收起」按钮压住最后一行 */
  minWidthReached?: boolean;
  /** 统一 AI 上下文筛选（当前作品 / 当前项目 vs 创作会话 / 孵化会话） */
  contextFilterLabel?: string;
  allFilterLabel?: string;
  sessionFilter?: 'context' | 'editor' | 'incubation' | 'global' | 'all';
  onSessionFilterChange?: (mode: 'context' | 'editor' | 'incubation' | 'global' | 'all') => void;
}

/** T-246：分隔线取色走令牌（浅/暗各一档；为什么成对而不走 [data-theme]，见 tokens/alias.css 的 T-246 段） */
const lineColor = (isDark: boolean) => (
  isDark ? 'var(--ds-chat-list-divider-dark)' : 'var(--ds-chat-list-divider)'
);

export const GlobalChatListColumn: React.FC<GlobalChatListColumnProps> = ({
  draft,
  draftPending,
  sessions,
  currentSessionId,
  hasMessages,
  searchText,
  onSearchTextChange,
  isDark,
  onNewChat,
  onSelect,
  onDelete,
  onRename,
  onRegenerateTitle,
  onPin,
  onArchive,
  minWidthReached = false,
  contextFilterLabel,
  sessionFilter = 'global',
  onSessionFilterChange,
}) => {
  /** T-403：排序选择记在 localStorage —— 初始化时读，切换时写 */
  const [sortBy, setSortBy] = useState<SessionSortMode>(() => readSessionSortMode());
  const chooseSort = (mode: SessionSortMode) => {
    setSortBy(mode);
    writeSessionSortMode(mode);
  };
  const textSecondary = 'var(--ds-text-secondary)';
  // T-246：搜索框底 / 「新建对话」虚线框 / 强调色，全部改成设计令牌
  const fieldBg = isDark ? 'var(--ds-chat-list-field-bg-dark)' : 'var(--ds-chat-list-field-bg)';
  const dashedBorder = isDark ? 'var(--ds-chat-list-dashed-border-dark)' : 'var(--ds-chat-list-dashed-border)';
  const accent = 'var(--ds-chat-list-accent)';
  return (
    <div
      data-testid="chat-list-column-wrap"
      style={{
        display: 'flex',
        flexDirection: 'row',
        flex: 1,
        minHeight: 0,
        height: '100%',
        // 任何一帧都不许把内容画到这个盒子外面（文字闪进对话区就是这么来的）
        overflow: 'hidden',
        contain: 'paint',
        isolation: 'isolate',
      }}
    >
      <div
        data-testid="chat-list-column"
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minWidth: 0,
          minHeight: 0,
          overflow: 'hidden',
          whiteSpace: 'nowrap',
        }}
      >
        <div style={{ padding: '12px 16px', borderBottom: '1px solid ' + lineColor(isDark), flexShrink: 0 }}>
          <input
            type="text"
            data-testid="chat-list-search"
            placeholder="搜索对话"
            value={searchText}
            onChange={(e) => onSearchTextChange(e.target.value)}
            style={{
              width: '100%',
              padding: '8px 12px',
              borderRadius: 6,
              border: '1px solid ' + lineColor(isDark),
              background: fieldBg,
              color: 'var(--ds-text-primary)',
              fontSize: 13,
              outline: 'none',
              boxSizing: 'border-box',
            }}
          />
        </div>
        <div style={{ padding: '8px 16px', borderBottom: '1px solid ' + lineColor(isDark), flexShrink: 0 }}>
          <button
            type="button"
            data-testid="chat-new-btn"
            onClick={onNewChat}
            title={draftPending ? NEW_CHAT_DRAFT_BUTTON_HINT : '开始一段新对话'}
            style={{
              width: '100%',
              padding: '8px 0',
              borderRadius: 8,
              border: '1px dashed ' + dashedBorder,
              background: 'transparent',
              color: textSecondary,
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 6,
              fontSize: 13,
              // 只补间颜色：all 会在宽度过渡期间把位移也一起补间，字就「飘」出去了
              transition: 'border-color 0.15s ease, color 0.15s ease',
            }}
            onMouseEnter={(e) => { e.currentTarget.style.borderColor = accent; e.currentTarget.style.color = accent; }}
            onMouseLeave={(e) => { e.currentTarget.style.borderColor = dashedBorder; e.currentTarget.style.color = textSecondary; }}
          >
            <span>+</span>
            <span>新建对话</span>
          </button>
        </div>
        {/* 统一 AI 对话分区切换：当前项目/作品 + 作品对话 + 孵化对话 + 通用对话 */}
        {onSessionFilterChange && (
          <div
            data-testid="chat-scope-filter"
            style={{
              display: 'grid',
              gridTemplateColumns: contextFilterLabel ? 'repeat(2, minmax(0, 1fr))' : 'repeat(3, minmax(0, 1fr))',
              gap: 4,
              padding: '8px 16px 6px',
              flexShrink: 0,
            }}
          >
            {(contextFilterLabel
              ? [
                  { key: 'context' as const, label: contextFilterLabel },
                  { key: 'editor' as const, label: '作品对话' },
                  { key: 'incubation' as const, label: '孵化对话' },
                  { key: 'global' as const, label: '通用对话' },
                ]
              : [
                  { key: 'global' as const, label: '通用对话' },
                  { key: 'editor' as const, label: '作品对话' },
                  { key: 'incubation' as const, label: '孵化对话' },
                ]
            ).map((tab) => {
              const active =
                sessionFilter === tab.key ||
                (!contextFilterLabel && sessionFilter === 'context' && tab.key === 'global');
              return (
                <button
                  key={tab.key}
                  type="button"
                  data-testid={'chat-scope-' + tab.key}
                  aria-pressed={active}
                  onClick={() => onSessionFilterChange(tab.key)}
                  style={{
                    padding: '4px 6px',
                    borderRadius: 6,
                    border: '1px solid ' + (active ? accent : lineColor(isDark)),
                    background: active ? 'var(--ds-accent-soft, transparent)' : 'transparent',
                    color: active ? accent : textSecondary,
                    fontSize: 11,
                    fontWeight: active ? 600 : 400,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    transition: 'color 0.15s ease, border-color 0.15s ease',
                  }}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        )}
        {/* T-403：组内排序切换（最近活动 / 创建时间）—— 它就贴在列表上沿，
            不在搜索框那一行挤，免得用户以为它筛的是搜索 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '0 16px 10px', flexShrink: 0 }}>
          <span style={{ fontSize: 11, color: textSecondary, flexShrink: 0 }}>{CHAT_SESSION_SORT_LABEL}</span>
          {([
            { mode: 'activity' as SessionSortMode, label: CHAT_SESSION_SORT_ACTIVITY },
            { mode: 'created' as SessionSortMode, label: CHAT_SESSION_SORT_CREATED },
          ]).map((option) => {
            const active = sortBy === option.mode;
            return (
              <button
                key={option.mode}
                type="button"
                data-testid={'chat-sort-' + option.mode}
                aria-pressed={active}
                onClick={() => chooseSort(option.mode)}
                style={{
                  padding: '3px 8px',
                  borderRadius: 4,
                  border: '1px solid ' + (active ? accent : lineColor(isDark)),
                  background: 'transparent',
                  color: active ? accent : textSecondary,
                  fontSize: 11,
                  cursor: 'pointer',
                  // 只补间颜色：宽度过渡期间补间位移会让字「飘」
                  transition: 'color 0.15s ease, border-color 0.15s ease',
                }}
              >
                {option.label}
              </button>
            );
          })}
        </div>
        <GlobalChatSessionList
          draft={draft}
          sessions={sessions}
          currentSessionId={currentSessionId}
          hasMessages={hasMessages}
          searchText={searchText}
          isDark={isDark}
          onSelect={onSelect}
          onDelete={onDelete}
          onRename={onRename}
          onRegenerateTitle={onRegenerateTitle}
          onPin={onPin}
          onArchive={onArchive}
          sortBy={sortBy}
          bottomInset={minWidthReached ? 30 : 0}
        />
      </div>
    </div>
  );
};

export default GlobalChatListColumn;
