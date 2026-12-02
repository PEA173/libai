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
import { contextSatisfies, deriveWorkspaceContext } from '@/workspace/context';
import { useLayoutStore } from '@/stores/useLayoutStore';
import { prefetchRoute } from '@/router/routePrefetch';

const REQUIRE_LABEL: Record<string, string> = {
  novel: '需先选择一部作品',
  project: '需先选择一个孵化项目',
};

function SideBarPanelList() {
  const location = useLocation();
  const navigate = useNavigate();
  const collapsed = useLayoutStore((s) => s.sideBarCollapsed);
  const setSideBarCollapsed = useLayoutStore((s) => s.setSideBarCollapsed);

  const ctx = useMemo(() => deriveWorkspaceContext(location.pathname), [location.pathname]);
  /* 只按 pathname 判定：视图归属不看 query，否则同一页面换 query 会让当前行乱跳。
     无主地址（/404、拼错的 URL）返回 null：整列没有激活项，而不是替用户挑一个归属。 */
  const activeId = useMemo(() => matchActivityId(location.pathname), [location.pathname]);

  const handleClick = useCallback(
    (item: ActivityItem) => {
      // 折叠态本来就不渲染这份面板行（SideBar 的 collapsed 分支只画 rail），
      // 这里的兜底只防「state 刚翻转、这一帧还没重渲染」：先展开再导航，不会卡在半态。
      if (collapsed) setSideBarCollapsed(false);
      const target = item.defaultPath ?? item.resolvePath?.(ctx) ?? null;
      // 已在这一页时不重复导航：会把用户的 query 冲掉，且没有位移收益
      if (target && target !== location.pathname) {
        startTransition(() => {
          navigate(target);
        });
      }
    },
    [collapsed, ctx, location.pathname, navigate, setSideBarCollapsed],
  );

  const handlePrefetch = useCallback(
    (item: ActivityItem) => {
      const target = item.defaultPath ?? item.resolvePath?.(ctx) ?? null;
      if (target && target !== location.pathname) {
        prefetchRoute(target);
      }
    },
    [ctx, location.pathname],
  );

  const renderRow = (item: ActivityItem) => {
    const disabled = !contextSatisfies(ctx, item.requires);
    const active = item.id === activeId;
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
          <Icon name={item.filledIcon} size={15} />
        </span>
        <span className="ds-side-panel-label">{item.title}</span>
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

  const top = ACTIVITY_ITEMS.filter((i) => i.zone === 'top');
  const bottom = ACTIVITY_ITEMS.filter((i) => i.zone === 'bottom');

  return (
    <nav className="ds-side-panel-list" aria-label="活动项">
      <div className="ds-side-panel-group">{top.map(renderRow)}</div>
      {bottom.length > 0 && (
        <div className="ds-side-panel-group ds-side-panel-group-bottom">{bottom.map(renderRow)}</div>
      )}
    </nav>
  );
}

export default memo(SideBarPanelList);
