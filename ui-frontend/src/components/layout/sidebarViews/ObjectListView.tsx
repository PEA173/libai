/* ========================================
 * ObjectListView — 侧栏对象列表（作品 / 孵化项目 共用）
 *
 * 纯展示：不碰 store、不碰路由，业务侧只提供 rows 与 onSelect。
 * 搜索是本地过滤（列表量级 ≤ 数百），不接后端。
 * ======================================== */
import { searchMatch } from '@/utils/pinyinSearch';
import { useMemo, useState } from 'react';
import { App, Spin } from 'antd';
import { Icon } from '@/design-system/icons';
import { confirmDestructive, type DestructiveSpec } from '@/design-system/confirmDestructive';

export interface ListRow {
  id: string;
  title: string;
  /** 次级信息：章节数 / 阶段 / 状态 */
  meta?: string;
  /** 渲染为标题前缀的小标签，如「已转正式作品」 */
  badge?: string;
}

/**
 * 没给 deleteSpec 时的兜底确认：至少把"这一条是谁"说清（状态/次级信息/编号），
 * 同名多于一个时点名——只写「确定删除「X」吗？」的框，在六个同名条目面前等于没确认。
 */
function genericDeleteSpec(row: ListRow, sameName: number, onConfirm: () => void): DestructiveSpec {
  return {
    title: `删除「${row.title}」？`,
    identity: [
      ...(sameName > 1
        ? [`有 ${sameName} 个条目的名字都叫「${row.title}」——名字分不开它们，请按下面几行核对`]
        : []),
      ...(row.badge ? [`状态：${row.badge}`] : []),
      ...(row.meta ? [`内容：${row.meta}`] : []),
      `编号 …${row.id.slice(-6)}`,
    ],
    consequence: [],
    warning: '删除后不可恢复。',
    onConfirm,
  };
}

export interface ObjectListViewProps {
  rows: ListRow[];
  activeId: string | null;
  onSelect: (id: string) => void;
  searchPlaceholder: string;
  emptyText: string;
  action?: { label: string; onClick: () => void };
  loading?: boolean;
  /** 行删除入口（可选）：给了才渲染 hover 删除按钮；点它先弹确认，确认后才真删 */
  onDelete?: (id: string) => void;
  /**
   * 这一行的删除确认怎么写（业务侧提供，列表本身不懂对象）。
   * `remove` 是"执行删除"的那只手，由列表给——调用方只负责把它嵌进确认框的 onConfirm，
   * 于是"没确认就删不掉"这条由列表保证，不依赖每个调用方自觉。
   * 返回 null 用兜底 spec：有身份、有编号、同名会点名，但说不出"会清掉什么"。
   */
  deleteSpec?: (row: ListRow, remove: () => void) => DestructiveSpec | null;
  /** 分类筛选（可选）：书架频道 / 孵化状态等，chips 渲染在搜索框下方 */
  filters?: Array<{ label: string; value: string }>;
  activeFilter?: string;
  onFilterChange?: (value: string) => void;
  /** 全量条目数（未筛选前）：区分是真正空库还是筛选后暂无匹配 */
  totalCount?: number;
  /** 收起左侧工作区头部时，隐藏搜索与筛选，只留列表。 */
  compact?: boolean;
}

export default function ObjectListView({
  rows,
  activeId,
  onSelect,
  searchPlaceholder,
  emptyText,
  action,
  loading = false,
  onDelete,
  deleteSpec,
  filters,
  activeFilter,
  onFilterChange,
  totalCount,
  compact = false,
}: ObjectListViewProps) {
  const { modal } = App.useApp();
  const [query, setQuery] = useState('');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter(
      (r) => searchMatch([r.title, r.meta ?? ''], q),
    );
  }, [query, rows]);

  if (loading) {
    return (
      <div className="ds-side-empty" role="status">
        <Spin size="small" /> 加载中…
      </div>
    );
  }

  const hasFilterActive = Boolean(filters && filters.length > 1 && activeFilter !== undefined && activeFilter !== 'all');
  const isTrulyEmpty =
    totalCount !== undefined
      ? totalCount === 0
      : rows.length === 0 && !hasFilterActive;

  if (isTrulyEmpty) {
    return (
      <>
        <div className="ds-side-empty">{emptyText}</div>
        {action && (
          <button type="button" className="ds-side-action" onClick={() => action.onClick()}>
            <Icon name="plus" size={14} /> {action.label}
          </button>
        )}
      </>
    );
  }

  return (
    <>
      {!compact && (
        <>
          <label className="ds-side-search">
            <Icon name="search" size={13} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
            />
          </label>

          {filters && filters.length > 1 && activeFilter !== undefined && onFilterChange && (
            <div className="ds-side-filter-row" role="tablist" aria-label="分类筛选">
              {filters.map((f) => (
                <button
                  key={f.value}
                  type="button"
                  role="tab"
                  aria-selected={f.value === activeFilter}
                  className={`ds-side-filter-chip${f.value === activeFilter ? ' ds-side-filter-chip-active' : ''}`}
                  onClick={() => onFilterChange(f.value)}
                >
                  {f.label}
                </button>
              ))}
            </div>
          )}
        </>
      )}

      
      {filtered.length === 0 && <div className="ds-side-empty">没有匹配项</div>}

      <div className="ds-side-rows-container" style={{ padding: '0 var(--ds-space-2) var(--ds-space-2)' }}>
        {filtered.map((row) => {
          const active = row.id === activeId;
          const askDelete = () => {
            const remove = () => onDelete?.(row.id);
            // 同名数按**全量 rows** 算，不按筛过的 filtered：切个筛选条件就"没有同名"是假话
            const sameName = rows.filter((r) => r.title === row.title).length;
            confirmDestructive(
              modal.confirm,
              deleteSpec?.(row, remove) ?? genericDeleteSpec(row, sameName, remove),
            );
          };
          return (
            <div
              key={row.id}
              data-id={row.id}
              className={`ds-side-row-wrap${active ? ' ds-side-row-active' : ''}`}
              role="button"
              tabIndex={0}
              aria-current={active ? 'true' : undefined}
              onClick={() => onSelect(row.id)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') onSelect(row.id); }}
            >
              {/* P0-2 状态点：当前打开的条目实心强调点，其余弱点；选中态另有软底 */}
              <span
                className={`ds-side-row-dot${active ? ' ds-side-row-dot-active' : ''}`}
                aria-hidden="true"
              />
              <span className="ds-side-row-text">
                <span className="ds-side-row-title">
                  {row.badge ? `[${row.badge}] ` : ''}{row.title}
                </span>
                {row.meta && <span className="ds-side-row-meta">{row.meta}</span>}
              </span>
              {onDelete && (
                <button
                  type="button"
                  className="ds-side-row-delete"
                  aria-label={`删除 ${row.title}${row.meta ? `（${row.meta}）` : ''}`}
                  title="删除"
                  onClick={(e) => { e.stopPropagation(); askDelete(); }}
                >
                  <Icon name="close" size={12} />
                </button>
              )}
            </div>
          );
        })}
      </div>

      {action && (
        <button type="button" className="ds-side-action" onClick={() => action.onClick()}>
          <Icon name="plus" size={14} /> {action.label}
        </button>
      )}
    </>
  );
}
