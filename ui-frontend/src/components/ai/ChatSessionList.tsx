/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
/**
 * ChatSessionList — 会话列表的共用呈现（孵化 AI / 创作 AI 两个面板用）
 *
 * 为什么抽出来：两个面板的会话存储位置完全不同（一个在项目 payload、一个在
 * IndexedDB 按作品分键），但「列表长什么样、点一条会发生什么、满了怎么说」是一样的。
 * 各写一份就会漂移（同一条对话在两个面板叫不同名字这类问题），
 * 所以标题/时间/排序规则在 chatSessionModel.ts，呈现只在这里。
 *
 * 刻意不自己发请求也不碰 store：数据与动作全部由调用方注入，
 * 这样它既能挂项目会话也能挂作品会话。
 */
import React, { useState } from 'react';
import { deriveChatTitle, formatSessionTime } from './chatSessionModel';

export interface ChatSessionRow {
  id: string;
  title: string;
  /** 用于「没有标题的旧会话」兜底显示 */
  messages?: Array<{ role?: string; content?: string; display?: string }>;
  count: number;
  updatedAt?: string | null;
}

interface ChatSessionListProps {
  sessions: ChatSessionRow[];
  activeId: string | null;
  isDark: boolean;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onRename: (id: string, title: string) => void;
  /** 会话条数上限；给了就会在满员时把「还能不能新建」写到脸上 */
  cap?: number;
}

/** 把 store 里的会话形态转成列表行（两个面板的字段名不同，转换放各自这一侧） */
export function toChatSessionRows(
  sessions: Array<{ id: string; title: string; messages: Array<{ role?: string; content?: string; display?: string }>; updated_at?: string; updatedAt?: string }>,
): ChatSessionRow[] {
  return sessions.map((s) => ({
    id: s.id,
    title: s.title || deriveChatTitle(s.messages ?? []),
    messages: s.messages,
    count: (s.messages ?? []).length,
    updatedAt: s.updated_at ?? s.updatedAt ?? null,
  }));
}

export const ChatSessionList: React.FC<ChatSessionListProps> = ({
  sessions,
  activeId,
  isDark: _isDark,
  onSelect,
  onDelete,
  onRename,
  cap,
}) => {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  const text = 'var(--ds-text-primary)';
  const muted = 'var(--ds-text-secondary)';
  const hoverBg = 'var(--ds-bg-hover)';
  const activeBg = 'var(--ds-primary-bg)';

  const full = typeof cap === 'number' && sessions.length >= cap;

  const commitRename = (id: string) => {
    const next = draft.trim();
    setEditingId(null);
    if (next) onRename(id, next);
  };

  return (
    <div style={{ width: 268, maxHeight: 340, overflowY: 'auto' }}>
      {full && (
        // 满员要说出来：不说的话用户点「新建」没反应，只会以为软件卡了
        <div style={{ padding: '8px 10px', fontSize: 11.5, color: 'var(--ds-warning-600)', background: 'var(--ds-warning-bg)' }}>
          已达 {cap} 条上限，新建前请先删除一条（删除不会动其它会话）
        </div>
      )}
      {sessions.length === 0 && (
        <div style={{ padding: '22px 12px', textAlign: 'center', color: muted, fontSize: 12.5 }}>
          还没有对话，点「新建对话」开始
        </div>
      )}
      {sessions.map((s) => {
        const isActive = s.id === activeId;
        const editing = editingId === s.id;
        return (
          <div
            key={s.id}
            onClick={() => { if (!editing && !isActive) onSelect(s.id); }}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              padding: '7px 8px',
              cursor: editing ? 'text' : isActive ? 'default' : 'pointer',
              borderLeft: `2px solid ${isActive ? 'var(--ds-accent)' : 'transparent'}`,
              background: isActive ? activeBg : 'transparent',
            }}
            onMouseEnter={(e) => { if (!isActive) e.currentTarget.style.background = hoverBg; }}
            onMouseLeave={(e) => { if (!isActive) e.currentTarget.style.background = isActive ? activeBg : 'transparent'; }}
          >
            <div style={{ flex: 1, minWidth: 0 }}>
              {editing ? (
                <input
                  autoFocus
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onClick={(e) => e.stopPropagation()}
                  onBlur={() => commitRename(s.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') commitRename(s.id);
                    if (e.key === 'Escape') setEditingId(null);
                  }}
                  aria-label="会话名称输入框"
                  style={{
                    width: '100%',
                    fontSize: 12.5,
                    color: text,
                    background: 'var(--ds-bg-container)',
                    border: '1px solid var(--ds-accent)',
                    borderRadius: 4,
                    padding: '2px 4px',
                  }}
                />
              ) : (
                <div
                  onDoubleClick={() => { setEditingId(s.id); setDraft(s.title); }}
                  title={`${s.title}（双击重命名）`}
                  style={{
                    fontSize: 12.5,
                    color: text,
                    fontWeight: isActive ? 600 : 400,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {s.title}
                </div>
              )}
              <div style={{ fontSize: 11, color: muted }}>
                {s.count} 条{formatSessionTime(s.updatedAt) ? ` · ${formatSessionTime(s.updatedAt)}` : ''}
              </div>
            </div>
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); onDelete(s.id); }}
              aria-label={`删除对话 ${s.title}`}
              title="删除这条对话"
              style={{
                flexShrink: 0,
                width: 22,
                height: 22,
                border: 'none',
                borderRadius: 4,
                background: 'transparent',
                color: muted,
                cursor: 'pointer',
                fontSize: 12,
                lineHeight: '22px',
              }}
            >
              ✕
            </button>
          </div>
        );
      })}
    </div>
  );
};

export default ChatSessionList;
