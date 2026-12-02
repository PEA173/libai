/**
 * MemoryCapsuleEntry —— 三处 AI 面板**共用的记忆胶囊入口**（T-363）。
 *
 * 图标、无障碍名、抽屉形状全部来自 components/ai/MemoryCapsule（T-348 定的：
 * 图标只有一份 MemoryCapsuleIcon，标题就是面板名）。本文件把入口与抽屉收成一对，
 * 面板只管什么时候开、开的时候读什么数据 —— 不许再各写一个「翻开的书」按钮
 * 配一个 antd Modal。
 *
 * T-409：记忆是**全局同一份**（后端同一张表 /api/ai/memory/*），三个面板都该看到同一批
 * 条目。所以「读哪一份、怎么搜、怎么删」也从这里出：useMemoryCapsule（数据）+ 
 * MemoryCapsuleBody（列表 UI）是全局面板之外两个面板的唯一实现。以前创作面板在自己的
 * 文件里写了一遍 fetch + 列表，孵化面板干脆写死「没有记忆」——同一件事两份实现，
 * 再加一处「假装没有」，正是 T-363 要消灭的东西。
 */
import React from 'react';
import { message } from 'antd';
import { memoryApi } from '@/api/ai';
import {
  MEMORY_CAPSULE_ALL,
  MEMORY_CAPSULE_DELETE,
  MEMORY_CAPSULE_DELETE_FAILED,
  MEMORY_CAPSULE_LOAD_FAILED,
  MEMORY_CAPSULE_LOADING,
  MEMORY_CAPSULE_SEARCH,
  MEMORY_CAPSULE_SEARCH_PLACEHOLDER,
  memoryCapsuleCount,
} from '@/design-system/copy/plainCopy';

export {
  MemoryCapsuleTrigger as MemoryCapsuleEntry,
  MemoryCapsuleDrawer,
  MemoryCapsuleIcon,
  AssistantHeaderIconButton,
} from './MemoryCapsule';
export type { MemoryCapsuleTriggerProps, MemoryCapsuleDrawerProps } from './MemoryCapsule';

/* ==================== 1. 数据（唯一口径） ==================== */

/** 一页取多少条：与全局面板的 30 条同一口径，三处看到的是同一批 */
export const MEMORY_CAPSULE_PAGE_SIZE = 30;

export interface MemoryCapsuleItem {
  id?: string | number;
  content?: string;
  role?: string;
  tags?: string | string[];
  importance?: number;
}

export interface MemoryCapsuleState {
  /** 抽屉是否打开（头部那颗按钮的高亮也跟着它） */
  open: boolean;
  loading: boolean;
  /** 搜索框里的词（受控，输入即改；按「搜索」才发请求） */
  query: string;
  items: MemoryCapsuleItem[];
  setQuery: (query: string) => void;
  /** 头部按钮：开 → 拉一次列表；再点 → 关 */
  toggle: () => void;
  close: () => void;
  /** 拉一次列表；传词就走搜索，不传就是全部 */
  reload: (query?: string) => Promise<void>;
  remove: (id: string) => Promise<void>;
}

/**
 * 记忆胶囊的数据源。**只有一个实现**，两个面板各调一次 —— 于是「同一份列表」不是
 * 靠约定，而是同一段代码 + 同一个端点 + 同一个条数。
 */
export function useMemoryCapsule(): MemoryCapsuleState {
  const [open, setOpen] = React.useState(false);
  const [loading, setLoading] = React.useState(false);
  const [query, setQuery] = React.useState('');
  const [items, setItems] = React.useState<MemoryCapsuleItem[]>([]);
  const aliveRef = React.useRef(true);
  React.useEffect(() => () => {
    aliveRef.current = false;
  }, []);

  const reload = React.useCallback(async (nextQuery?: string) => {
    const q = String(nextQuery ?? '').trim();
    setLoading(true);
    try {
      const res = q
        ? await memoryApi.search(q, MEMORY_CAPSULE_PAGE_SIZE)
        : await memoryApi.list(MEMORY_CAPSULE_PAGE_SIZE);
      const list = (res as any)?.data;
      if (!aliveRef.current) return;
      setItems(Array.isArray(list) ? list : []);
    } catch {
      if (!aliveRef.current) return;
      setItems([]);
      message.warning(MEMORY_CAPSULE_LOAD_FAILED);
    } finally {
      if (aliveRef.current) setLoading(false);
    }
  }, []);

  const toggle = React.useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      if (next) setQuery('');
      return next;
    });
  }, []);

  /* 打开时拉一次：不拉就展示上一条会话留下的旧列表，等于给用户看过期数据 */
  const wasOpenRef = React.useRef(false);
  React.useEffect(() => {
    if (open && !wasOpenRef.current) void reload('');
    wasOpenRef.current = open;
  }, [open, reload]);

  const close = React.useCallback(() => setOpen(false), []);

  const remove = React.useCallback(async (id: string) => {
    try {
      await memoryApi.remove(id);
      setItems((prev) => prev.filter((it) => String(it?.id ?? '') !== String(id)));
    } catch {
      message.warning(MEMORY_CAPSULE_DELETE_FAILED);
    }
  }, []);

  return { open, loading, query, items, setQuery, toggle, close, reload, remove };
}

/* ==================== 2. 列表 UI（唯一实现） ==================== */

const rowStyle: React.CSSProperties = {
  padding: 'var(--ds-space-2) var(--ds-space-3)',
  borderRadius: 'var(--ds-radius-card)',
  border: '1px solid var(--ds-border-subtle)',
  background: 'var(--ds-bg-surface-hover)',
  fontSize: 12,
  lineHeight: 1.6,
  color: 'var(--ds-text-primary)',
};
const fieldStyle: React.CSSProperties = {
  flex: 1,
  minWidth: 0,
  padding: '4px 8px',
  borderRadius: 'var(--ds-radius-control)',
  border: '1px solid var(--ds-border-subtle)',
  background: 'var(--ds-bg-surface)',
  color: 'var(--ds-text-primary)',
  fontSize: 12,
  fontFamily: 'inherit',
};
const smallButtonStyle: React.CSSProperties = {
  flexShrink: 0,
  padding: '3px 9px',
  borderRadius: 'var(--ds-radius-control)',
  border: '1px solid var(--ds-border-subtle)',
  background: 'transparent',
  color: 'var(--ds-text-secondary)',
  fontSize: 11.5,
  lineHeight: 1.6,
  cursor: 'pointer',
  fontFamily: 'inherit',
};

/** 每条记忆的标签串：后端有数组也有逗号串，两种都认 */
function tagsText(tags: MemoryCapsuleItem['tags']): string {
  if (Array.isArray(tags)) return tags.filter(Boolean).join('、');
  return String(tags ?? '');
}

/**
 * 抽屉内容：条数 + 搜索 + 条目（可删）。两个面板共用这一份，
 * 面板只负责把 useMemoryCapsule() 交进来。
 */
export const MemoryCapsuleBody: React.FC<{ capsule: MemoryCapsuleState }> = ({ capsule }) => (
  <div
    data-testid="memory-capsule-body"
    data-memory-count={capsule.items.length}
    style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ds-space-2)' }}
  >
    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--ds-space-2)' }}>
      <span
        data-testid="memory-capsule-count"
        style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}
      >
        {memoryCapsuleCount(capsule.items.length)}
      </span>
      <input
        type="text"
        data-testid="memory-search-input"
        aria-label={MEMORY_CAPSULE_SEARCH_PLACEHOLDER}
        placeholder={MEMORY_CAPSULE_SEARCH_PLACEHOLDER}
        value={capsule.query}
        onChange={(e) => capsule.setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            void capsule.reload(capsule.query);
          }
        }}
        style={fieldStyle}
      />
      <button
        type="button"
        data-testid="memory-search-submit"
        onClick={() => void capsule.reload(capsule.query)}
        style={smallButtonStyle}
      >
        {MEMORY_CAPSULE_SEARCH}
      </button>
      <button
        type="button"
        data-testid="memory-list-all"
        onClick={() => {
          capsule.setQuery('');
          void capsule.reload('');
        }}
        style={smallButtonStyle}
      >
        {MEMORY_CAPSULE_ALL}
      </button>
    </div>

    {capsule.loading && (
      <div data-testid="memory-loading" style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
        {MEMORY_CAPSULE_LOADING}
      </div>
    )}

    {capsule.items.map((item, index) => (
      <div key={String(item?.id ?? index)} data-testid={'memory-item-' + index} style={rowStyle}>
        <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
          {String(item?.content ?? '')}
        </div>
        <div
          style={{
            marginTop: 4,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 'var(--ds-space-2)',
          }}
        >
          <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
            {tagsText(item?.tags) || '历史对话'}
          </span>
          <button
            type="button"
            data-testid={'memory-item-delete-' + index}
            aria-label={MEMORY_CAPSULE_DELETE}
            title={MEMORY_CAPSULE_DELETE}
            onClick={() => void capsule.remove(String(item?.id ?? ''))}
            style={{
              ...smallButtonStyle,
              border: 'none',
              padding: '0 4px',
              color: 'var(--ds-status-error-fg)',
            }}
          >
            {MEMORY_CAPSULE_DELETE}
          </button>
        </div>
      </div>
    ))}
  </div>
);

export default MemoryCapsuleBody;
