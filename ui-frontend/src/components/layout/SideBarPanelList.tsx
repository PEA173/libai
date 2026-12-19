/* ========================================
 * SideBarPanelList — 面板行（活动栏并入侧栏，T-408 · P1-2）
 *
 * 本体把面板列表放在**侧栏列内**（ui-sidebar/SidebarRoot.tsx:333-365）：glyph(16/18) +
 * 完整 label，选中行 aria-current="page" + hover 底（SidebarRoot.module.css:492-517），
 * 下面才是浏览区正文。我们原先另起一条 48px 竖条（ActivityBar），
 * 于是「多一列、少文字」——审计 §1 差异 1，也是 S-08（2 字微标认不出全名）的来源。
 *
 * 并入后的形态：一个侧栏内既有面板行也有正文；折叠态仍是 56px rail，
 * 那时**只剩图标**（SideBar 的 rail 分支），所以「两套图标列」不会出现。
 *
 * 点击语义按本体改（审计 P1-2 验收）：点已选中的面板**不再折叠侧栏**——
 * 折叠只走头部折叠钮（本体的面板行没有 toggle 语义）。原先借 VS Code 的
 * 「再点一次收起」是交互不同，不是缺陷补偿。
 * ======================================== */
import { memo, startTransition, useCallback, useMemo } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Icon } from '@/design-system/icons';
import { Tooltip } from '@/design-system/overlays';
import { ACTIVITY_ITEMS, matchActivityId, type ActivityItem } from '@/workspace/activityRegistry';
import { pageEntriesFor } from '@/workspace/panelSections';
import { contextSatisfies, deriveWorkspaceContext } from '@/workspace/context';
import { useLayoutStore } from '@/stores/useLayoutStore';
import { prefetchRoute } from '@/router/routePrefetch';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { useNovelStore } from '@/stores/useNovelStore';

/* P0-2 分组小标题：按现有菜单归类（文案/入口不变），模型与设置单独成「系统」组，
   与创作菜单分隔明确。未知 id 落入「工具」兜底，不丢入口。 */
const GROUP_OF: Record<string, string> = {
  novels: '创作', incubation: '创作', cover: '创作',
  market: '工具', drama: '工具', materials: '工具',
  system: '系统',
};

const REQUIRE_LABEL: Record<string, string> = {
  novel: '需先选择一部作品',
  project: '需先选择一个孵化项目',
};

function SideBarPanelList() {
  const location = useLocation();
  const navigate = useNavigate();
  const collapsed = useLayoutStore((s) => s.sideBarCollapsed);
  const setSideBarCollapsed = useLayoutStore((s) => s.setSideBarCollapsed);
  /* C-02：顶栏灵感灯泡已删，计数角标改挂左栏「素材与灵感/灵感暂存箱」行 */
  const inspTotal = useInspirationBoxStore((s) => s.total);

  const ctx = useMemo(() => deriveWorkspaceContext(location.pathname), [location.pathname]);
  /* 只按 pathname 判定：视图归属不看 query，否则同一页面换 query 会让当前行乱跳。
     无主地址（/404、拼错的 URL）返回 null：整列没有激活项，而不是替用户挑一个归属。 */
  /* C-2：孵化列表页是 /?tab=incubation（pathname 仍是 /），高亮归孵化项目而非作品 */
  const onIncubationList = location.pathname === '/' && new URLSearchParams(location.search).get('tab') === 'incubation';
  const activeId = useMemo(
    () => (onIncubationList ? 'incubation' : matchActivityId(location.pathname)),
    [location.pathname, onIncubationList],
  );
  const fullPath = `${location.pathname}${location.search}`;

  const handleClick = useCallback(
    (item: ActivityItem) => {
      // 折叠态本来就不渲染这份面板行（SideBar 的 collapsed 分支只画 rail），
      // 这里的兜底只防「state 刚翻转、这一帧还没重渲染」：先展开再导航，不会卡在半态。
      if (collapsed) setSideBarCollapsed(false);
      const target = item.defaultPath ?? item.resolvePath?.(ctx) ?? null;
      // 已在这一页时不重复导航：会把用户的 query 冲掉，且没有位移收益。
      // 比较带 query：孵化列表 /?tab=incubation 与书架 / 是两页（C-2）。
      if (target && target !== fullPath) {
        startTransition(() => {
          navigate(target);
        });
      }
    },
    [collapsed, ctx, fullPath, navigate, setSideBarCollapsed],
  );

  const handlePrefetch = useCallback(
    (item: ActivityItem) => {
      const target = item.defaultPath ?? item.resolvePath?.(ctx) ?? null;
      if (target && target !== fullPath) {
        prefetchRoute(target);
      }
    },
    [ctx, fullPath],
  );

  const renderRow = (item: ActivityItem) => {
    const disabled = !contextSatisfies(ctx, item.requires);
    /* C-03：子入口已展开且其中一行正是当前页时，父行不再同时高亮——
       两行同呈选中态看不出当前在哪一页；父行只保留展开语义。 */
    const subEntries = pageEntriesFor(item).filter((e) => e.path);
    const subActive =
      item.id === activeId &&
      subEntries.length > 1 &&
      subEntries.some((e) => e.path === location.pathname);
    const active = item.id === activeId && !subActive;
    const row = (
      <button
        key={item.id}
        type="button"
        className={`ds-side-panel-item${active ? ' ds-side-panel-item-active' : ''}`}
        data-activity-id={item.id}
        aria-label={item.title}
        aria-current={active ? 'page' : undefined}
        aria-disabled={disabled ? 'true' : undefined}
        disabled={disabled}
        onClick={() => handleClick(item)}
        onMouseEnter={() => handlePrefetch(item)}
        onFocus={() => handlePrefetch(item)}
      >
        <span className="ds-side-panel-badge" aria-hidden="true">
          <Icon name={item.icon} size={16} />
        </span>
        <span className="ds-side-panel-label">{item.title}</span>
        {item.id === 'materials' && item.id !== activeId && inspTotal > 0 && (
          <span className="ds-side-panel-count" aria-label={`灵感暂存箱共 ${inspTotal} 条`}>{inspTotal}</span>
        )}
      </button>
    );
    // Tooltip 挂在 span 上而不是按钮上：浏览器不给 disabled 控件发 mouseenter，
    // 直接包按钮会让「需先选择一部作品」这句解释永远弹不出来（配套 CSS 给
    // :disabled 加了 pointer-events:none，让 hover 落到这层 span）。
    return disabled || item.lockedHint ? (
      <Tooltip
        key={item.id}
        title={disabled ? (REQUIRE_LABEL[item.requires ?? ''] ?? item.title) : item.lockedHint}
        placement="right"
      >
        <span className={`ds-side-panel-tipwrap${disabled ? ' ds-side-panel-tipwrap-disabled' : ''}`}>{row}</span>
      </Tooltip>
    ) : row;
  };

  /* 批3 纯导航：当前组的子入口在主入口下展开（素材：灵感/梗库/熔书/学习；
     系统：模型/技能/插件/本地引擎/远程访问/历史/系统设置），入口不丢、
     不再靠上下文区。只有一个子入口且与主入口同址（封面/扫榜/漫剧）不重复画。 */
  const renderSubEntries = (item: ActivityItem) => {
    if (item.id !== activeId) return null;
    const entries = pageEntriesFor(item).filter((e) => e.path);
    if (entries.length <= 1) return null;
    return (
      <div className="ds-side-sub-list" aria-label={`${item.title}子入口`}>
        {entries.map((entry) => {
          const active = entry.path === location.pathname;
          return (
            <button
              key={entry.id}
              type="button"
              className={`ds-side-panel-item ds-side-sub-item${active ? ' ds-side-panel-item-active' : ''}`}
              data-nav-id={entry.id}
              aria-current={active ? 'page' : undefined}
              onClick={() => {
                if (entry.path && entry.path !== location.pathname) {
                  startTransition(() => navigate(entry.path!));
                }
              }}
              onMouseEnter={() => entry.path && prefetchRoute(entry.path)}
              onFocus={() => entry.path && prefetchRoute(entry.path)}
            >
              <span className="ds-side-panel-badge" aria-hidden="true">{entry.icon}</span>
              <span className="ds-side-panel-label">{entry.title}</span>
              {entry.id === 'inspiration' && inspTotal > 0 && (
                <span className="ds-side-panel-count" aria-label={`共 ${inspTotal} 条`}>{inspTotal}</span>
              )}
            </button>
          );
        })}
      </div>
    );
  };

  const groups = ['创作', '工具', '系统']
    .map((label) => ({
      label,
      items: ACTIVITY_ITEMS.filter((i) => (GROUP_OF[i.id] ?? '工具') === label),
    }))
    .filter((g) => g.items.length > 0);

  /* C-1：下半部空白放最近作品（按更新时间取 5 部，点进作品详情）；
     无作品时整区不渲染，不留空卡。分组标题（创作/工具/系统）与条目
     本身语义重复，删文字只留组间分隔；系统组沉底。 */
  const recentNovels = useNovelStore((s) => s.novels)
    .slice()
    .sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime())
    .slice(0, 5);

  return (
    <nav className="ds-side-panel-list" aria-label="活动项">
      {groups.map((g) => (
        <div
          key={g.label}
          role="group"
          aria-label={g.label}
          className={`ds-side-panel-group${g.label === '系统' ? ' ds-side-panel-group-bottom' : ''}`}
        >
          {g.items.map((item) => (
            <div key={item.id}>
              {renderRow(item)}
              {renderSubEntries(item)}
            </div>
          ))}
          {g.label === '创作' && recentNovels.length > 0 && (
            <div className="ds-side-recent" aria-label="最近作品">
              <div className="ds-side-recent-label" aria-hidden="true">最近作品</div>
              {recentNovels.map((n) => (
                <button
                  key={n.id}
                  type="button"
                  className="ds-side-panel-item ds-side-recent-item"
                  title={n.title}
                  onClick={() => startTransition(() => navigate(`/books/${n.id}/detail`))}
                  onMouseEnter={() => prefetchRoute(`/books/${n.id}/detail`)}
                >
                  <span className="ds-side-panel-badge" aria-hidden="true">
                    <Icon name="book" size={14} />
                  </span>
                  <span className="ds-side-panel-label">{n.title}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
    </nav>
  );
}

export default memo(SideBarPanelList);
