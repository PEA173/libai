import React, { useEffect, useState } from 'react';
import { memoryCenterApi, type MemoryCapsule } from '@/api/memoryCenter';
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
            maxHeight: 320,
            overflowY: 'auto',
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

/* ===== Aris 文字版承接（2026-12-18 面板优化 P0-4）=====
 * 现有 AI 助手面板定名 Aris，不做单独面板、不做角色/头像/换装/动作：
 * 头部身份+状态一行之外，这里只承接「记忆」——可点开的承接胶囊，计数来自
 * api/memoryCenter.ts 胶囊五段真实条目，点开五段记忆卡。无数据隐藏或如实
 * 显示「暂无承接记忆」，不编造；归属隔离沿用 scope_key，换项目/作品不串台。 */
export const ARIS_CARRY_SECTIONS = [
  { key: 'goal', label: '当前目标' },
  { key: 'decided', label: '已拍板' },
  { key: 'rejected', label: '否掉方案及原因' },
  { key: 'open', label: '未决问题' },
  { key: 'next', label: '下一步' },
] as const;

export interface ArisCarryData {
  /** loading=还没回来；ready=有胶囊（可能为空）；hidden=端点不可用/未启用，胶囊隐藏 */
  state: 'loading' | 'ready' | 'hidden';
  capsule: MemoryCapsule | null;
  /** 五段真实条目数；人工锁定版 sections 为空时 countsKnown=false，不显示假 0 */
  counts: Record<string, number>;
  countsKnown: boolean;
  total: number;
}

const EMPTY_COUNTS: Record<string, number> = { goal: 0, decided: 0, rejected: 0, open: 0, next: 0 };

export function summarizeCapsule(capsule: MemoryCapsule | null): Omit<ArisCarryData, 'state' | 'capsule'> {
  if (!capsule) return { counts: { ...EMPTY_COUNTS }, countsKnown: true, total: 0 };
  const sections = capsule.sections || {};
  const counts: Record<string, number> = { ...EMPTY_COUNTS };
  let total = 0;
  for (const { key } of ARIS_CARRY_SECTIONS) {
    const n = Array.isArray(sections[key]) ? sections[key].length : 0;
    counts[key] = n;
    total += n;
  }
  // 人工整份编辑锁定版：sections 可能为空但 content 有内容，计数不可知，不编 0
  const countsKnown = total > 0 || !capsule.locked || !(capsule.content || '').trim();
  return { counts, countsKnown, total };
}

/** 拉本归属胶囊。scopeKey/refreshKey 变化重拉；失败一律 hidden，不抛错不编造。 */
export function useArisCarry(scopeKey: string, refreshKey?: string): ArisCarryData {
  const [data, setData] = useState<ArisCarryData>({
    state: 'loading',
    capsule: null,
    counts: { ...EMPTY_COUNTS },
    countsKnown: true,
    total: 0,
  });
  useEffect(() => {
    let alive = true;
    setData((d) => ({ ...d, state: 'loading' }));
    memoryCenterApi
      .overview(scopeKey)
      .then((ov) => {
        if (!alive) return;
        if (!ov || ov.enabled === false || !Array.isArray(ov.capsules)) {
          setData({ state: 'hidden', capsule: null, counts: { ...EMPTY_COUNTS }, countsKnown: true, total: 0 });
          return;
        }
        const capsule = ov.capsules.find((c) => c.scope_key === scopeKey) || null;
        setData({ state: 'ready', capsule, ...summarizeCapsule(capsule) });
      })
      .catch(() => {
        if (alive) {
          setData({ state: 'hidden', capsule: null, counts: { ...EMPTY_COUNTS }, countsKnown: true, total: 0 });
        }
      });
    return () => {
      alive = false;
    };
  }, [scopeKey, refreshKey]);
  return data;
}

/** 承接胶囊文案：只用真实计数。书名/项目名只在上下文胶囊出现一次，
 * 这里不再重复（2026-12-21 用户截图：书名在头部出现三遍）。
 * 无记忆不摆「暂无承接记忆」占行，返回 null，入口收成小「记忆」按钮。 */
export function arisCarryLabel(carry: ArisCarryData, _scopeLabel?: string | null): string | null {
  if (carry.state !== 'ready') return null;
  if (carry.total > 0 && carry.countsKnown) {
    // 决定/未决都为 0 时别写「决定 0 · 未决 0」误导，改报总条数
    if (!carry.counts.decided && !carry.counts.open) {
      return `承接记忆 · 共 ${carry.total} 条`;
    }
    return `承接记忆 · 决定 ${carry.counts.decided} · 未决 ${carry.counts.open}`;
  }
  if (!carry.countsKnown) return '承接记忆 · 人工版';
  return null;
}

export interface ArisCarryBarProps {
  carry: ArisCarryData;
  /** 当前归属名（书名/项目名）；null = 通用对话 */
  scopeLabel: string | null;
  /** 窄面板：胶囊只留计数 */
  narrow?: boolean;
  /** 右侧附属控件（上下文绑定/恢复通用），与胶囊同一行 */
  trailing?: React.ReactNode;
}

export const ArisCarryBar: React.FC<ArisCarryBarProps> = ({ carry, scopeLabel, narrow = false, trailing }) => {
  const [open, setOpen] = useState(false);
  const label = arisCarryLabel(carry, scopeLabel);
  const hasMemory = carry.state === 'ready' && (carry.total > 0 || !carry.countsKnown);
  /* 无承接记忆时不摆一整行「暂无」，只留同行小入口，点开仍能看五段卡 */
  const displayLabel = label ?? (scopeLabel && carry.state === 'ready' ? '记忆' : null);

  /* C-15：默认折叠，只给一行胶囊摘要。原先切换归属/每次开面板自动展开 3 秒，
     整块原始目标文本铺满近半屏（组件随面板开合重挂，手动收起也记不住）——
     记忆可见靠胶囊计数 + 点开查看，不靠默认展开文本墙。 */

  if (!displayLabel && !trailing) return null;

  const toggle = () => setOpen((v) => !v);

  return (
    <div data-testid="aris-carry-bar" style={{ flexShrink: 0, padding: '6px var(--ai-panel-gutter, 12px) 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
        {displayLabel && (
          <button
            type="button"
            data-testid="aris-carry-capsule"
            aria-expanded={open}
            onClick={toggle}
            title={hasMemory ? '点开看承接的五段记忆' : '暂无承接记忆，点开看五段记忆卡'}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              minWidth: 0,
              maxWidth: '100%',
              padding: '3px 10px',
              borderRadius: 999,
              border: '1px solid var(--ds-border)',
              background: hasMemory ? 'var(--ds-accent-soft)' : 'transparent',
              color: hasMemory ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
              fontSize: 11.5,
              lineHeight: '18px',
              cursor: 'pointer',
              whiteSpace: 'nowrap',
            }}
          >
            <span
              aria-hidden="true"
              style={{
                width: 6,
                height: 6,
                borderRadius: '50%',
                flexShrink: 0,
                background: hasMemory ? 'var(--ds-success)' : 'var(--ds-text-tertiary)',
              }}
            />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
              {narrow && hasMemory && carry.countsKnown
                ? `决定 ${carry.counts.decided} · 未决 ${carry.counts.open}`
                : displayLabel}
            </span>
            <span aria-hidden="true" style={{ flexShrink: 0, fontSize: 10 }}>
              {open ? '收起 ▴' : label ? '查看 ›' : '›'}
            </span>
          </button>
        )}
        {trailing && (
          <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
            {trailing}
          </span>
        )}
      </div>
      {open && carry.state === 'ready' && (
        <div
          data-testid="aris-memory-card"
          style={{
            marginTop: 6,
            padding: '10px 12px',
            borderRadius: 'var(--ds-radius-card)',
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            maxHeight: 'min(46vh, 420px)',
            overflowY: 'auto',
          }}
        >
          {!carry.countsKnown && carry.capsule?.content ? (
            <>
              <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
                承接记忆（人工编辑版）
              </div>
              <div
                style={{
                  fontSize: 12.5,
                  lineHeight: 1.65,
                  color: 'var(--ds-text-secondary)',
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-word',
                }}
              >
                {carry.capsule.content}
              </div>
            </>
          ) : (
            ARIS_CARRY_SECTIONS.map(({ key, label: sectionLabel }) => {
              const items = carry.capsule?.sections?.[key] || [];
              return (
                <div key={key} style={{ marginBottom: 8 }}>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'baseline',
                      gap: 6,
                      fontSize: 12,
                      fontWeight: 600,
                      color: 'var(--ds-text-primary)',
                    }}
                  >
                    <span>{sectionLabel}</span>
                    <span style={{ fontSize: 11, fontWeight: 400, color: 'var(--ds-text-tertiary)' }}>
                      {items.length} 条
                    </span>
                  </div>
                  {items.length > 0 ? (
                    <ul style={{ margin: '3px 0 0', paddingLeft: 16 }}>
                      {items.map((item, i) => (
                        <li
                          key={i}
                          style={{ fontSize: 12.5, lineHeight: 1.6, color: 'var(--ds-text-secondary)' }}
                        >
                          {item}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>暂无记录</div>
                  )}
                </div>
              );
            })
          )}
          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
            编辑 / 删除在设置 · 记忆中心，这里只看本轮承接了什么。
          </div>
        </div>
      )}
    </div>
  );
};

export default ArisCarryBar;
