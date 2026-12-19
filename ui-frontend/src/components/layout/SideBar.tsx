/* ========================================
 * SideBar — 左栏纯导航（批3 布局改版，大改）
 *
 * 用户 2026-12-18 改口径：允许去活动栏、左栏纯导航、内容全宽；
 * 主业写小说不变、书架仍是首屏内容。
 *
 * 形态：一列 240–280px 纯导航 —— 品牌行 + 分组主入口（创作/工具/系统）
 * + 当前组子入口展开（SideBarPanelList）。不再有随页变形的上下文区：
 * - 作品列表/孵化项目列表 → 书架/孵化页本身就是列表，不在左栏重复；
 * - 章节树 → 迁入编辑器内左列（ChapterEditor 自带章节列）；
 * - 设置分区树 → 迁入设置页内左列（Settings 自带分区导航）；
 * - 灵感来源筛选 → 灵感页自带来源下拉（同一 ?source= 口径）；
 * - 素材/系统子入口 → 并入本列当前组展开，导航入口不丢。
 * 例外：内置浏览器保留其自有面板（常用网站/书签，默认收起成窄条），
 * 它是浏览器页自己的工具面，不是工作区上下文。
 *
 * 折叠态 = 56px 图标轨道（rail），每个主入口一个 glyph，点它只切换选中的面板并导航（保持折叠）；展开走「切换主侧栏」钮。
 * ======================================== */
import { memo, useCallback, useState, startTransition } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { prefetchRoute } from '@/router/routePrefetch';
import { SIDEBAR_RAIL_WIDTH, useLayoutStore } from '@/stores/useLayoutStore';
import { deriveWorkspaceContext } from '@/workspace/context';
import {
  ACTIVITY_ITEMS,
  activityItemForPath,
  type ActivityItem,
} from '@/workspace/activityRegistry';
import { Icon } from '@/design-system/icons';
import { Tooltip } from '@/design-system/overlays';
import { useAutoCollapseSideBar } from './useAutoCollapseSideBar';
import SideBarResizer from './SideBarResizer';
import SideBarHeader from './SideBarHeader';
import SideBarPanelList from './SideBarPanelList';
import {
  BrowserSideRail,
  BrowserSideToggleButton,
  readBrowserSidePanelOpen,
  writeBrowserSidePanelOpen,
} from '@/components/browser/browserSidePanel';
import { BrowserSideView } from './sidebarViews';

function SideBar() {
  const location = useLocation();
  const navigate = useNavigate();
  const collapsed = useLayoutStore((s) => s.sideBarCollapsed);
  const width = useLayoutStore((s) => s.sideBarWidth);
  /* 窄屏（<1024）自动折成 rail。手动展开不受影响。 */
  useAutoCollapseSideBar();

  const ctx = deriveWorkspaceContext(location.pathname);
  /* C-2：孵化列表 /?tab=incubation 高亮归孵化项目（与展开态同口径） */
  const onIncubationList = location.pathname === '/' && new URLSearchParams(location.search).get('tab') === 'incubation';
  const item = onIncubationList
    ? ACTIVITY_ITEMS.find((i) => i.id === 'incubation')
    : activityItemForPath(location.pathname);
  const fullPath = `${location.pathname}${location.search}`;
  const isBrowser = location.pathname.startsWith('/browser/');

  /* 浏览器面板默认收起（T-341 语义保留）：展开态记 localStorage。 */
  const [browserPanelOpen, setBrowserPanelOpen] = useState<boolean>(() =>
    readBrowserSidePanelOpen(),
  );
  const openBrowserPanel = useCallback(() => {
    writeBrowserSidePanelOpen(true);
    setBrowserPanelOpen(true);
  }, []);
  const closeBrowserPanel = useCallback(() => {
    writeBrowserSidePanelOpen(false);
    setBrowserPanelOpen(false);
  }, []);

  /* rail 上点图标：导航到该入口（保持折叠）；已在该页不重复导航。 */
  const handleRailClick = useCallback(
    (railItem: ActivityItem) => {
      const target = railItem.defaultPath ?? railItem.resolvePath?.(ctx) ?? null;
      if (target && target !== fullPath) {
        startTransition(() => {
          navigate(target);
        });
      }
    },
    [ctx, fullPath, navigate],
  );

  /* 显隐由壳层决定（MainLayout 只在主页挂载本组件，2026-12-18）；
     本体不自裁，免得两处口径漂移。 */

  if (collapsed) {
    return (
      <aside
        className="ds-side-rail"
        style={{ width: SIDEBAR_RAIL_WIDTH }}
        aria-label="侧边栏（已折叠）"
        data-collapsed="true"
      >
        {/* 折叠钮只在单层顶栏左端一颗，rail 不再重复放展开钮 */}
        <nav className="ds-side-rail-items" aria-label="活动项">
          {ACTIVITY_ITEMS.map((railItem) => {
            const active = railItem.id === item?.id;
            return (
              <Tooltip key={railItem.id} title={railItem.title} placement="right">
                <button
                  type="button"
                  className={`ds-side-rail-item${active ? ' ds-side-rail-item-active' : ''}`}
                  aria-label={railItem.title}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => handleRailClick(railItem)}
                  onMouseEnter={() => {
                    const target = railItem.defaultPath ?? railItem.resolvePath?.(ctx) ?? null;
                    if (target && target !== location.pathname) prefetchRoute(target);
                  }}
                  onFocus={() => {
                    const target = railItem.defaultPath ?? railItem.resolvePath?.(ctx) ?? null;
                    if (target && target !== location.pathname) prefetchRoute(target);
                  }}
                >
                  <Icon name={railItem.icon} size={17} tone={active ? 'accent' : 'default'} />
                </button>
              </Tooltip>
            );
          })}
        </nav>
      </aside>
    );
  }

  /* 浏览器：默认收起成窄条（宽度还给网页区）。点窄条上的按钮才展开。 */
  if (isBrowser && !browserPanelOpen) {
    return <BrowserSideRail onExpand={openBrowserPanel} />;
  }

  return (
    <>
      <aside className="ds-side-bar" style={{ width }} aria-label="侧边栏">
        {/* 竞品式单层顶栏（2026-12-18）：左栏头重复应用名行删除，折叠钮移顶栏左端；
            只有内置浏览器保留自己的面板头（标题 + 面板开关）。 */}
        {isBrowser && (
          <SideBarHeader
            title="内置浏览器"
            actions={<BrowserSideToggleButton open onToggle={closeBrowserPanel} />}
          />
        )}
        {isBrowser ? (
          <div className="ds-side-bar-body">
            <BrowserSideView />
          </div>
        ) : (
          /* 纯导航：主入口 + 当前组子入口展开，没有上下文正文区 */
          <div className="ds-side-bar-body">
            <SideBarPanelList />
          </div>
        )}
      </aside>
      <SideBarResizer />
    </>
  );
}

export default memo(SideBar);
