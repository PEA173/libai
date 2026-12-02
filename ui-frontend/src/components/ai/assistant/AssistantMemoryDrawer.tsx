import React from 'react';
import { MemoryCapsulePopover } from '../MemoryCapsule';
import PreferenceControlSection from '@/components/PreferenceControlSection';
import {
  MEMORY_CAPSULE,
  MEMORY_CAPSULE_SEARCH_PLACEHOLDER,
} from '@/design-system/copy/plainCopy';

export interface AssistantMemoryDrawerProps {
  open: boolean;
  anchor: HTMLElement | null;
  onClose: () => void;
  memoryTab: 'episodic' | 'group' | 'preference';
  setMemoryTab: (tab: 'episodic' | 'group' | 'preference') => void;
  episodicMemories: Array<{
    id: string;
    role?: string;
    importance?: number;
    content?: string;
    snippet?: string;
    tags?: string;
    timestamp?: number;
  }>;
  episodicSearch: string;
  onSearchEpisodic: (value: string) => void;
  onDeleteEpisodic: (id: string) => void;
  onClearAllEpisodic: () => void;
  memories: Array<{
    topic_group: string;
    consensus?: string[];
    controversies?: string[];
    todos?: string[];
    message_count?: number;
    updated_at?: string;
  }>;
  onDeleteMemory: (topic: string) => void;
  isDark: boolean;
  accent: string;
  textSecondary: string;
  textTertiary?: string;
}

export const AssistantMemoryDrawer: React.FC<AssistantMemoryDrawerProps> = ({
  open,
  anchor,
  onClose,
  memoryTab,
  setMemoryTab,
  episodicMemories,
  episodicSearch,
  onSearchEpisodic,
  onDeleteEpisodic,
  onClearAllEpisodic,
  memories,
  onDeleteMemory,
  isDark,
  accent,
  textSecondary,
  textTertiary,
}) => {
  if (!open) return null;

  return (
    <MemoryCapsulePopover
      open
      anchor={anchor}
      onClose={onClose}
      title={MEMORY_CAPSULE}
      width={320}
      bodyScroll={false}
      testId="memory-capsule-panel"
    >
      {/* 记忆类型选项卡（Item 9: 情节沉淀 vs 群聊共识） */}
      <div
        style={{
          display: 'flex',
          borderBottom: '1px solid var(--ds-border)',
          background: 'var(--ds-surface-hover)',
        }}
      >
        <button
          style={{
            flex: 1,
            padding: '8px 4px',
            border: 'none',
            cursor: 'pointer',
            fontSize: 12,
            fontWeight: memoryTab === 'episodic' ? 600 : 400,
            background: memoryTab === 'episodic' ? 'var(--ds-surface)' : 'transparent',
            color: memoryTab === 'episodic' ? accent : textSecondary,
            borderBottom: memoryTab === 'episodic' ? `2px solid ${accent}` : '2px solid transparent',
          }}
          onClick={() => setMemoryTab('episodic')}
        >
          💬 对话情节 ({episodicMemories.length})
        </button>
        <button
          style={{
            flex: 1,
            padding: '8px 4px',
            border: 'none',
            cursor: 'pointer',
            fontSize: 12,
            fontWeight: memoryTab === 'group' ? 600 : 400,
            background: memoryTab === 'group' ? 'var(--ds-surface)' : 'transparent',
            color: memoryTab === 'group' ? accent : textSecondary,
            borderBottom: memoryTab === 'group' ? `2px solid ${accent}` : '2px solid transparent',
          }}
          onClick={() => setMemoryTab('group')}
        >
          👥 讨论共识 ({memories.length})
        </button>
        {/* 偏好控制独立 tab */}
        <button
          style={{
            flex: 1,
            padding: '8px 4px',
            border: 'none',
            cursor: 'pointer',
            fontSize: 12,
            fontWeight: memoryTab === 'preference' ? 600 : 400,
            background: memoryTab === 'preference' ? 'var(--ds-surface)' : 'transparent',
            color: memoryTab === 'preference' ? accent : textSecondary,
            borderBottom: memoryTab === 'preference' ? `2px solid ${accent}` : '2px solid transparent',
          }}
          onClick={() => setMemoryTab('preference')}
        >
          🎯 偏好控制
        </button>
      </div>

      <div style={{ flex: 1, overflow: 'auto', padding: '8px 12px' }}>
        {memoryTab === 'episodic' ? (
          <>
            <div style={{ marginBottom: 10 }}>
              <input
                type="text"
                placeholder={MEMORY_CAPSULE_SEARCH_PLACEHOLDER}
                value={episodicSearch}
                onChange={(e) => onSearchEpisodic(e.target.value)}
                style={{
                  width: '100%',
                  boxSizing: 'border-box',
                  padding: '6px 10px',
                  fontSize: 12,
                  borderRadius: 6,
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-surface)',
                  color: 'var(--ds-text-primary)',
                }}
              />
            </div>
            {episodicMemories.length === 0 ? (
              <div
                style={{
                  textAlign: 'center',
                  padding: '30px 10px',
                  color: textSecondary,
                  fontSize: 12,
                }}
              >
                暂无跨会话情节记忆
                <br />
                <span style={{ fontSize: 10, color: textTertiary }}>
                  对话包含关键设定、结论或指示时自动持久化
                </span>
              </div>
            ) : (
              episodicMemories.map((ep) => (
                <div
                  key={ep.id}
                  style={{
                    padding: '9px 11px',
                    marginBottom: 8,
                    borderRadius: 8,
                    background: 'var(--ds-surface-hover)',
                    border: '1px solid var(--ds-border)',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: 4,
                    }}
                  >
                    <span
                      style={{
                        fontSize: 10,
                        padding: '1px 6px',
                        borderRadius: 4,
                        background: 'var(--ds-surface-selected)',
                        color: ep.role === 'user' ? 'var(--ds-info)' : 'var(--ds-success)',
                        fontWeight: 600,
                      }}
                    >
                      {ep.role === 'user' ? '作者' : 'AI助手'} · ⭐ {(ep.importance ?? 0.5).toFixed(1)}
                    </span>
                    <button
                      style={{
                        fontSize: 10,
                        background: 'none',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--ds-error)',
                      }}
                      onClick={() => onDeleteEpisodic(ep.id)}
                    >
                      删除
                    </button>
                  </div>
                  <div
                    style={{
                      fontSize: 12,
                      lineHeight: 1.5,
                      color: 'var(--ds-text-primary)',
                      wordBreak: 'break-word',
                    }}
                  >
                    {ep.content || ep.snippet}
                  </div>
                  <div
                    style={{
                      fontSize: 10,
                      color: textSecondary,
                      marginTop: 4,
                      display: 'flex',
                      justifyContent: 'space-between',
                    }}
                  >
                    <span>{ep.tags ? `🏷️ ${ep.tags}` : '历史对话'}</span>
                    <span>
                      {ep.timestamp ? new Date(ep.timestamp * 1000).toLocaleDateString('zh-CN') : ''}
                    </span>
                  </div>
                </div>
              ))
            )}
            {episodicMemories.length > 0 && (
              <div style={{ textAlign: 'center', marginTop: 12, marginBottom: 8 }}>
                <button
                  style={{
                    fontSize: 11,
                    padding: '4px 12px',
                    borderRadius: 4,
                    border: '1px solid var(--ds-border)',
                    background: 'transparent',
                    color: 'var(--ds-error)',
                    cursor: 'pointer',
                  }}
                  onClick={onClearAllEpisodic}
                >
                  🗑️ 清空所有情节记忆
                </button>
              </div>
            )}
          </>
        ) : memoryTab === 'preference' ? (
          <PreferenceControlSection isDark={isDark} textSecondary={textSecondary} />
        ) : (
          <>
            {memories.length === 0 ? (
              <div
                style={{
                  textAlign: 'center',
                  padding: 40,
                  color: textSecondary,
                  fontSize: 13,
                }}
              >
                暂无跨会话讨论共识
                <br />
                <span style={{ fontSize: 11 }}>群聊结束后会自动保存讨论记忆</span>
              </div>
            ) : (
              memories.map((mem, idx) => (
                <div
                  key={idx}
                  style={{
                    padding: '10px 12px',
                    marginBottom: 8,
                    borderRadius: 8,
                    background: 'var(--ds-surface-hover)',
                    border: '1px solid var(--ds-border)',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: 6,
                    }}
                  >
                    <span style={{ fontSize: 12, fontWeight: 600, color: accent }}>
                      {mem.topic_group}
                    </span>
                    <button
                      style={{
                        fontSize: 10,
                        background: 'none',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--ds-error)',
                      }}
                      onClick={() => onDeleteMemory(mem.topic_group)}
                    >
                      删除
                    </button>
                  </div>
                  {mem.consensus && mem.consensus.length > 0 && (
                    <div style={{ fontSize: 11, color: 'var(--ds-success)', marginBottom: 4 }}>
                      ✅ 共识：{mem.consensus.join('；')}
                    </div>
                  )}
                  {mem.controversies && mem.controversies.length > 0 && (
                    <div style={{ fontSize: 11, color: 'var(--ds-warning)', marginBottom: 4 }}>
                      ⚡ 争议：{mem.controversies.join('；')}
                    </div>
                  )}
                  {mem.todos && mem.todos.length > 0 && (
                    <div style={{ fontSize: 11, color: textSecondary }}>
                      ❓ 待解决：{mem.todos.join('；')}
                    </div>
                  )}
                  {mem.updated_at && (
                    <div style={{ fontSize: 10, color: textSecondary, marginTop: 4 }}>
                      {mem.message_count} 条消息 · {new Date(mem.updated_at).toLocaleString('zh-CN')}
                    </div>
                  )}
                </div>
              ))
            )}
          </>
        )}
      </div>
    </MemoryCapsulePopover>
  );
};
