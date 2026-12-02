/* ========================================
 * SideBar — 侧栏容器：面板行（并入的活动栏）+ 视图正文
 *
 * T-408（P1-2 / P1-1）之后这一列里**既有面板也有正文**，与本体同构
 * （deepseek-harness ui-sidebar/SidebarRoot.tsx：logoRow → panelList → regionArea）：
 *
 *   aside.ds-side-bar
 *     ├─ SideBarHeader        两行：第一行 标题 + 视图动作 + 折叠钮，
 *     │                              第二行 视图切换（作品 ↔ 孵化，可收起，T-418）
 *     ├─ SideBarPanelList     7 个面板行（glyph + 完整名，aria-current="page"）
 *     └─ .ds-side-bar-body    本视图正文（作品树 / 导航列表 / 设置分组 …）
 *
 * 于是原先那条 48px 活动栏（ActivityBar）整条消失：全仓只有一个图标列，
 * 折叠态它是 56px rail（只有图标），展开态它就是这一列里的面板行。
 *
 * 正文分派：默认看 URL 派生的活动项；「作品 / 孵化项目」两个视图支持**侧栏内
 * 互相切换**（头部 Segmented），切换只改侧栏显示，不动路由。
 * 这两个视图的组件**始终同时挂载**（display:none 切换）：NovelExplorerView 里有
 * 章节树的 portal 宿主洞，卸载它会让目录退回「原地渲染浮层」盖住正文
 * （2026-09-30 用户实测，与段折叠同一条铁律）。
 *
 * 地址不属于任何活动项（/404、拼错的 URL）时侧栏**留空**：头部给「工作区」，
 * 正文给一句出路说明——空白会被读成「侧栏坏了」。
 *
 * 折叠态（T-378）：折叠**不卸载**，而是渲染 56px 图标轨道（rail），
 * 每个活动项一个 glyph，aria-label 用完整名，点它即展开并进入该面板。
 *
 * P2-2（T-408）：原先的第三种正文「tree 档」已删。它挂在一个**显式空**的
 * useWorkspaceTree provider 上（全仓没有任何活动组声明 tree），所以那棵树恒为空，
 * 只会走空态引导 ——「能用的才展示」红线下的假绿入口。整块（分支 +
 * WorkspaceTreeHost + useWorkspaceTree）一并删除，需要树时按导航区重新接线。
 * ======================================== */
import { memo, useCallback, useEffect, useMemo, useState, startTransition } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { prefetchRoute } from '@/router/routePrefetch';
import { Segmented } from 'antd';
import { SIDEBAR_RAIL_WIDTH, isSectionCollapsed, useLayoutStore } from '@/stores/useLayoutStore';
import { deriveWorkspaceContext } from '@/workspace/context';
import {
  ACTIVITY_ITEMS,
  activityItemForPath,
  showsWorkspacePanelForPath,
  panelKindForPath,
  panelTitleForPath,
  type ActivityItem,
} from '@/workspace/activityRegistry';
import { Icon } from '@/design-system/icons';
import { Tooltip } from '@/design-system/overlays';
import { useAutoCollapseSideBar } from './useAutoCollapseSideBar';
import SideBarResizer from './SideBarResizer';
import SideBarHeader, { SIDE_SWITCH_ROW_ID } from './SideBarHeader';
import SideBarPanelList from './SideBarPanelList';
import {
  BrowserSideRail,
  BrowserSideToggleButton,
  readBrowserSidePanelOpen,
  writeBrowserSidePanelOpen,
} from '@/components/browser/browserSidePanel';
import {
  NovelExplorerView,
  ProjectListView,
  EntriesView,
  BrowserSideView,
  SettingsNavView,
  MaterialsNavView,
} from './sidebarViews';
import { ExplorerHostOutlet } from './ExplorerHost';

type SwapView = 'novels' | 'projects';

const SWAP_OPTIONS: Array<{ label: string; value: SwapView }> = [
  { label: '作品', value: 'novels' },
  { label: '孵化', value: 'projects' },
];

/** 「作品 / 孵化项目」这一族的头部标题：两组共用一个列，标题是「工作区」而不是某一组的名字 */
const WORKSPACE_TITLE = '工作区';

/** 「作品 / 孵化」切换行的折叠状态（T-418）。键名一旦改动，用户已有的收起状态就失效。
 *  复用 useLayoutStore.collapsedSections —— 段折叠本来就是这张表，不另起一份存储。 */
const VIEW_SWITCH_SECTION = 'workspace-switch';

function SideBar() {
  const location = useLocation();
  const navigate = useNavigate();
  const collapsed = useLayoutStore((s) => s.sideBarCollapsed);
  const setSideBarCollapsed = useLayoutStore((s) => s.setSideBarCollapsed);
  const width = useLayoutStore((s) => s.sideBarWidth);
  /* 窄屏（<1024）自动折成 rail：本体 columns.ts:23 的断点。手动展开不受影响。 */
  useAutoCollapseSideBar();

  const ctx = useMemo(() => deriveWorkspaceContext(location.pathname), [location.pathname]);
  const item = useMemo(() => activityItemForPath(location.pathname), [location.pathname]);
  /**
   * 内置浏览器没有活动项归属，也**不需要工作区上下文**——给它自己的面板
   * （常用网站 + 书签）。不加这一支的话，它会掉进下面「这个地址不属于任何视图」
   * 的兜底，那句提示对浏览器是误导：不是没归属，是它本来就不需要归属。
   */
  const isBrowser = location.pathname.startsWith('/browser/');

  /**
   * 浏览器这一页的侧栏默认**收起**（T-341）：常用网站 / 收藏 / 历史常驻会把网页挤窄。
   * 展开态记在 localStorage，用户手动展开后下次进浏览器仍然是展开的。
   * 状态故意不进 useLayoutStore —— 那是整个壳的布局偏好，改它会连带别的视图。
   */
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

  /* 侧栏内「作品 ↔ 孵化项目」切换：只在活动项本身就是这两个视图时生效。
     活动项变化（导航到别的功能）即清除——侧栏回归跟随活动项。 */
  const swappable = item?.sideView === 'novels' || item?.sideView === 'projects';
  const [viewOverride, setViewOverride] = useState<SwapView | null>(null);
  /* T-418：这条 useEffect 是 T-408 重建头部时**连带丢掉**的一条（老 SideBar.tsx:106-108）。
     没有它，一次「切到孵化」之后 override 就永久黏住：之后从素材页点回「作品」，
     活动项已经是 novels，侧栏却还画着孵化项目列表——同一个地址两种正文。 */
  useEffect(() => {
    setViewOverride(null);
  }, [item?.id]);
  const effectiveSideView: string | undefined =
    swappable && viewOverride ? viewOverride : item?.sideView;

  /* 「作品 / 孵化」切换行可收起（T-418 恢复 T-408 之前的老入口，不是新造）：
     收起时头部第二行整条不渲染，并且把 compact 传给作品视图——
     老行为就是「隐藏作品名与作品列表，章节目录保留」。状态存 collapsedSections，
     刷新后仍然记得。 */
  const switchCollapsed = useLayoutStore((s) =>
    isSectionCollapsed(s.collapsedSections, VIEW_SWITCH_SECTION),
  );
  const toggleSection = useLayoutStore((s) => s.toggleSection);

  /* rail 上点一个图标：只切换选中的面板（导航到那一项自己的入口页），**保持折叠**。
     展开是另一件事，有它自己的控件：rail 顶部那颗「切换主侧栏」（aria-label，
     Tooltip「展开侧栏 (Ctrl+B)」）——用户点它才展开。
     已经在这一页时不重复导航（避免把用户的 query 冲掉）。 */
  const handleRailClick = useCallback(
    (railItem: ActivityItem) => {
      const target = railItem.defaultPath ?? railItem.resolvePath?.(ctx) ?? null;
      if (target && target !== location.pathname) {
        startTransition(() => {
          navigate(target);
        });
      }
    },
    [ctx, location.pathname, navigate],
  );

  const body = useMemo(() => {
    if (isBrowser) return <BrowserSideView />;
    // 无主地址给一句解释而不是留一个黑洞：正文空白会被读成「侧栏坏了」，
    // 而这里真正的问题是这条地址没有视图归属，出路在面板行。
    if (!item) return <div className="ds-side-empty">这个地址不属于任何视图，从左侧面板选一个入口</div>;
    /* 导航型正文（T-368）：设置页画分组、素材页画来源分类。它们**不是**活动项 itemIds
       那一列子入口——活动项的 itemIds 会把「模型配置/技能管理」也列进来，
       而设置页左栏要回答的是「设置里有哪些分区」。 */
    const kind = panelKindForPath(location.pathname);
    if (kind === 'settings-nav') return <SettingsNavView item={item} />;
    if (kind === 'materials-nav') return <MaterialsNavView item={item} />;
    // 可互换的两个视图：双挂载（display:none 切换），保住章节树 portal 宿主
    if (item.sideView === 'novels' || item.sideView === 'projects') {
      const novelsActive = effectiveSideView === 'novels';
      return (
        <>
          <div style={{ display: novelsActive ? 'flex' : 'none', flexDirection: 'column', height: '100%', minHeight: 0 }}>
            <NovelExplorerView activeId={ctx.kind === 'novel' ? ctx.id : null} compact={switchCollapsed} />
          </div>
          <div style={{ display: novelsActive ? 'none' : 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
            <ProjectListView activeId={ctx.kind === 'project' ? ctx.id : null} />
          </div>
        </>
      );
    }
    switch (effectiveSideView) {
      case 'entries':
        return <EntriesView itemIds={item.itemIds ?? []} />;
      default:
        return null;
    }
  }, [ctx, item, effectiveSideView, location.pathname, isBrowser, switchCollapsed]);

  /* 面板显隐由活动项自己声明（workspacePanel，默认 show；W0 的 sideView:'none' 同结论）。
     隐藏时整条 aside 与宽度把手一起不渲染：留一个空列或一条分隔线，用户量到的还是 260px 空白，
     而内容区靠 .ds-editor-part{flex:1} 自己占满。判定在渲染期同步算出，
     首帧就是终态，不会「先显示再收起」地跳一下。
     放在 collapsed 之前：收起态那条 aside 是为了给章节树保留 portal 宿主，
     而隐藏面板的页面根本没有章节树。 */
  if (!showsWorkspacePanelForPath(location.pathname)) {
    return null;
  }

  /* 折叠态 = 56px 图标轨道（T-378）。宿主洞仍然保留（display:none）：
     章节树是 portal 进壳侧栏的（ExplorerSlot），把宿主卸载会让页面侧退回
     「原地渲染」兜底——目录以浮层形式盖住正文（2026-09-30 用户实测）。
     并入活动栏后这里就是「只剩图标」的那一态：图标数 == 面板行数，一套，不是两套。 */
  if (collapsed) {
    return (
      <aside
        className="ds-side-rail"
        style={{ width: SIDEBAR_RAIL_WIDTH }}
        aria-label="侧边栏（已折叠）"
        data-collapsed="true"
      >
        <div className="ds-side-rail-head">
          <Tooltip title="展开侧栏 (Ctrl+B)" placement="right">
            <button
              type="button"
              className="ds-side-rail-toggle"
              aria-label="切换主侧栏"
              aria-expanded={false}
              onClick={() => setSideBarCollapsed(false)}
            >
              <Icon name="panel-left" size={18} />
            </button>
          </Tooltip>
        </div>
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
                  <Icon name={railItem.filledIcon} size={18} tone={active ? 'accent' : 'default'} />
                </button>
              </Tooltip>
            );
          })}
        </nav>
        <div style={{ display: 'none' }}>
          <ExplorerHostOutlet />
        </div>
      </aside>
    );
  }

  /* 浏览器：默认收起成窄条（宽度还给网页区）。点窄条上的按钮才展开。 */
  if (isBrowser && !browserPanelOpen) {
    return <BrowserSideRail onExpand={openBrowserPanel} />;
  }

  /* 头部标题：可互换视图给「工作区」（它的两档是切换器，见下方 children）；
     其余用 panelTitleForPath —— 导航型正文有自己的名字（「设置」而不是「模型与设置」）。 */
  const headerTitle = swappable
    ? WORKSPACE_TITLE
    : isBrowser
      ? '内置浏览器'
      : panelTitleForPath(location.pathname);

  return (
    <>
      <aside className="ds-side-bar" style={{ width }} aria-label="侧边栏">
        <SideBarHeader
          title={headerTitle}
          onCollapse={() => setSideBarCollapsed(true)}
          actions={
            <>
              {/* T-418：切换行的收起/展开。老实现是「收起 ▴ / ▾ 展开作品 / 孵化」两段裸文字，
                  这里按现头部形状做成一颗 28×28 图标钮（同一机制、同一状态、同一行为）。 */}
              {swappable && (
                <Tooltip
                  title={switchCollapsed ? '展开作品/孵化切换' : '收起作品/孵化切换'}
                  placement="bottom"
                >
                  <button
                    type="button"
                    className="ds-side-bar-switch-toggle"
                    aria-label={switchCollapsed ? '展开作品/孵化切换' : '收起作品/孵化切换'}
                    aria-expanded={!switchCollapsed}
                    aria-controls={switchCollapsed ? undefined : SIDE_SWITCH_ROW_ID}
                    onClick={() => toggleSection(VIEW_SWITCH_SECTION)}
                  >
                    <Icon name={switchCollapsed ? 'chevron-down' : 'chevron-up'} size={14} />
                  </button>
                </Tooltip>
              )}
              {isBrowser && <BrowserSideToggleButton open onToggle={closeBrowserPanel} />}
            </>
          }
        >
          {swappable && !switchCollapsed && (
            <Segmented
              block
              size="small"
              options={SWAP_OPTIONS}
              value={effectiveSideView as SwapView}
              onChange={(v) => {
                const nextView = v as SwapView;
                setViewOverride(nextView);
                if (location.pathname === '/' && nextView === 'projects') {
                  navigate('/incubate');
                } else if (location.pathname === '/incubate' && nextView === 'novels') {
                  navigate('/');
                }
              }}
            />
          )}
        </SideBarHeader>
        {/* T-408：面板行住在侧栏列内（本体 panelList 的位置），不再有第二列图标 */}
        <SideBarPanelList />
        {/* 收起只隐藏作品名/搜索/列表，章节目录必须继续显示；
        宿主也不能卸载（portal 会回落到正文）。 */}
        <div className="ds-side-bar-body">{body}</div>
      </aside>
      <SideBarResizer />
    </>
  );
}

export default memo(SideBar);
