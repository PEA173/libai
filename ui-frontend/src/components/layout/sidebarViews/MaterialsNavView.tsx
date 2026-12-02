/* ========================================
 * MaterialsNavView — 素材页的左栏正文（panelKind: 'materials-nav'）
 *
 * 结构与设置左栏**同一套折叠规则**（用户要求：不许一处常驻、一处折叠）：
 * - 「功能」= 静态分组标题，下面是素材族的页面清单，由 workspace/panelSections
 *   从 navigationRegistry 派生（不许手写短表——用户连报两次漏项）；
 * - 「灵感暂存箱」这一项同时是**父节点**：它的子项就是这一页真实的来源分类
 *   （我的灵感/阅读收藏/AI-Reader 分析…），点父项＝展开＋进 /inspirations，
 *   再点一次＝收起。来源维度只属于灵感暂存箱，别的页面（梗库/熔书库/学习引擎）
 *   当然不展开它（它们连的是各自页面，不是它的分区）。
 *
 * 计数只在「整份列表都在手上」时给：listInspirations 只取前 100 条，
 * 超过 100 时分出来的数字是少算的——宁可不出，也不出一个看起来像真的数字。
 * ======================================== */
import { startTransition } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { prefetchRoute } from '@/router/routePrefetch';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { SOURCE_FILTERS, SOURCE_PARAM } from '@/views/inspiration/inspirationSources';
import type { ActivityItem } from '@/workspace/activityRegistry';
import { pageEntriesFor } from '@/workspace/panelSections';
import { SideNavParent, SideNavRow } from './SideNavRow';
import { usePanelNodeOpen } from './usePanelNodeOpen';

const groupLabelStyle = {
  fontSize: 11,
  color: 'var(--ds-text-tertiary)',
  padding: '8px 8px 2px',
  letterSpacing: 0.4,
} as const;

/** 灵感暂存箱的地址：来源筛选维度只属于它 */
const INSPIRATION_PATH = '/inspirations';

export default function MaterialsNavView({ item }: { item: ActivityItem }) {
  const location = useLocation();
  const navigate = useNavigate();
  const items = useInspirationBoxStore((s) => s.items);
  const total = useInspirationBoxStore((s) => s.total);

  const onInspirationPage = location.pathname === INSPIRATION_PATH;
  const activeSource = onInspirationPage
    ? new URLSearchParams(location.search).get(SOURCE_PARAM) ?? ''
    : null;
  const pages = pageEntriesFor(item);
  const tree = usePanelNodeOpen('ds-left-nav:inspiration-sources', onInspirationPage);

  const countable = total > 0 && items.length >= total;
  const countOf = (value: string) =>
    countable ? items.filter((i) => (i.source_type ?? '') === value).length : 0;

  const selectSource = (value: string) => {
    const next = new URLSearchParams(location.search);
    if (value) next.set(SOURCE_PARAM, value);
    else next.delete(SOURCE_PARAM);
    const qs = next.toString();
    navigate(qs ? `${INSPIRATION_PATH}?${qs}` : INSPIRATION_PATH, { replace: true });
  };

  return (
    <div style={{ padding: 'var(--ds-space-2)' }}>
      {/* data-side-group-label：分组标题的稳定钩子（T-429 门禁要断言它仍是 400、且没有竖条） */}
      <div style={groupLabelStyle} data-side-group-label="功能">功能</div>
      <nav aria-label="素材功能">
        {pages.map((page) => {
          const isInspirationNode = page.path === INSPIRATION_PATH;
          if (!isInspirationNode) {
            return (
              <SideNavRow
                key={page.id}
                navId={page.id}
                title={page.title}
                icon={page.icon}
                active={page.path === location.pathname}
                disabled={!page.path}
                onClick={() => page.path && startTransition(() => navigate(page.path!))}
                onPrefetch={() => page.path && prefetchRoute(page.path)}
              />
            );
          }
          return (
            <SideNavParent
              key={page.id}
              navId={page.id}
              title={page.title}
              icon={page.icon}
              active={onInspirationPage}
              expanded={tree.open}
              childrenLabel="灵感来源分类"
              onToggle={() => {
                if (!tree.open && !onInspirationPage) navigate(INSPIRATION_PATH);
                tree.toggle();
              }}
            >
              {SOURCE_FILTERS.map((option) => {
                const count = countOf(option.value);
                return (
                  <SideNavRow
                    key={option.value || 'all'}
                    nested
                    source={option.value || 'all'}
                    title={option.label}
                    active={option.value === activeSource}
                    onClick={() => selectSource(option.value)}
                    meta={count > 0 ? <span className="ds-side-row-meta">{count}</span> : undefined}
                  />
                );
              })}
            </SideNavParent>
          );
        })}
      </nav>
    </div>
  );
}
