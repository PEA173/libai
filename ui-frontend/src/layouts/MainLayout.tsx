// HMR cache bust 20260719v5 (macOS visual layer)
import { memo, useState, useEffect, useRef, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Layout, Badge, Tooltip, Space, Typography, Alert } from 'antd';
import { useSettingsStore } from '../stores/useSettingsStore';
import ModelSwitcherPanel from '../components/ModelSwitcherPanel';
import { useConnectionStore } from '../stores/useConnectionStore';
import { useInspirationBoxStore } from '../stores/useInspirationBoxStore';
import GlobalAIAssistant from '../components/GlobalAIAssistant';
import AIVisualOperatorOverlay from '../components/ai/AIVisualOperatorOverlay';
import TokenUsagePanel from '../components/TokenUsagePanel';
import ModelStatusIndicator from '../components/ModelStatusIndicator';
import GlobalDownloadBar from '../components/GlobalDownloadBar';
import SkillSettingPanelHost from '../components/skill/SkillSettingPanelHost';
import SkillEntryGlobal from '../components/skill/SkillEntryGlobal';
import OllamaStatusPopover from '../components/OllamaStatusPopover';
import { LOCAL_MODEL_OFFLINE, LOCAL_MODEL_READY, LOCAL_MODEL_STARTING } from '../design-system/copy/plainCopy';
import BackendStatusPopover from '../components/BackendStatusPopover';
import DownloadManagerHeader from '../components/downloader/DownloadManagerHeader';
import MobileBottomNav from '../components/layout/MobileBottomNav';
import SideBar from '../components/layout/SideBar';
import { openCommandPalette } from '../components/layout/CommandPalette';
import { ExplorerHostProvider } from '../components/layout/ExplorerHost';
import { StatusBarHostOutlet, StatusBarHostProvider } from '../components/layout/StatusBarHost';
import {
  CommandCenter,
  EditorTabRow,
  PageBreadcrumb,
  ToolNavLinks,
  publishActionsHost,
  publishPageCrumbHost,
  usePageCrumbClaimed,
} from '../components/layout/WorkbenchToolbar';
import { useLayoutStore } from '../stores/useLayoutStore';
import { getPageTitle } from './pageTitle';
import { DraftPreviewPanel } from '../components/DraftPreviewPanel';
import { UnifiedSearchBar } from '../components/UnifiedSearchBar';
import { useAgentSync } from '../hooks/useAgentSync';
import { useKeyboardShortcuts } from '../hooks/useKeyboardShortcuts';
import { useViewportWidth } from '../hooks/useViewportWidth';
import { useGlobalAIAssistantStore, computeEffectivePanelWidth, chatListWidthFor } from '../stores/useGlobalAIAssistantStore';
import { useWorkbenchConsoleStore } from '../stores/useWorkbenchConsoleStore';
import { showsWorkspacePanelForPath } from '../workspace/activityRegistry';
import { WorkbenchConsole } from '../components/console/WorkbenchConsole';
import { Icon } from '../design-system/icons';
import { DS_Z } from '../design-system/tokens/layers';
import { APP_FULL_NAME } from '../config/appMeta';
import MandatoryUpdateGuard from '../components/layout/MandatoryUpdateGuard';

const { Header, Content, Footer } = Layout;
const { Text } = Typography;

/**
 * 状态栏右组的「当前上下文对象」标签（孵化项目：xxx / 作品：xxx）已于 2026-09-30
 * 按用户要求删除：当前对象在标签行/页头已经可见，状态栏重复一遍没有信息增量。
 * useObjectLabel 仍被 PageBreadcrumb / ToolNavLinks / NovelExplorerView 使用。
 */

/** 独立切换进度条组件：隔绝 240ms 显隐状态，杜绝每次切页触发整壳 3 次全量重渲染 */
const NavProgressBar = memo(function NavProgressBar({ pathname }: { pathname: string }) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    setVisible(true);
    const timer = window.setTimeout(() => setVisible(false), 180);
    return () => window.clearTimeout(timer);
  }, [pathname]);
  if (!visible) return null;
  return (
    <div
      role="progressbar"
      aria-label="页面切换进度"
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        height: 2,
        background: 'var(--ds-interactive-bg)',
        zIndex: DS_Z.topmost,
        pointerEvents: 'none',
      }}
    />
  );
});

const MainLayout: React.FC<{ children: ReactNode }> = ({ children }) => {
  // 细粒度 Zustand 订阅：避免无关配置/心跳字段变动触发整壳级联重渲染
  const currentTheme = useSettingsStore((s) => s.theme);
  const toggleTheme = useSettingsStore((s) => s.toggleTheme);
  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const models = useSettingsStore((s) => s.models);
  const isDark = currentTheme === 'dark';

  /**
   * 一键测试全部模型 + 模型切换弹层（OpenCode 风格）已收敛到 ModelSwitcherPanel（2026-10-22）：
   * - 弹层用 popupRender 自定义面板，点击面板内部不关闭（旧 Menu item 点「一键测试」会关闭弹层）；
   * - 行内状态直读 useSettingsStore，逐模型「测完一个亮一个」（旧实现 testingAll 期间整体遮蔽，
   *   必须全部测完才显示结果）；
   * - 顶栏模型芯片触发器仍带 data-status-id="status.model.current"（ShellWiring 测试锚点）。
   */
  const location = useLocation();
  const navigate = useNavigate();
  const mainContentRef = useRef<HTMLElement>(null);

  // 路由切换体验自愈：仅在非顶部时重置滚动位置，避免无效布局重排
  useEffect(() => {
    if (mainContentRef.current) {
      if (mainContentRef.current.scrollTop !== 0) mainContentRef.current.scrollTop = 0;
      if (mainContentRef.current.scrollLeft !== 0) mainContentRef.current.scrollLeft = 0;
    }
    if (window.scrollY !== 0 || window.scrollX !== 0) {
      window.scrollTo(0, 0);
    }
  }, [location.pathname]);

  const inspTotal = useInspirationBoxStore((s) => s.total);
  const loadInspirations = useInspirationBoxStore((s) => s.fetchList);

  /**
   * 布局开关：VS Code 实测把「切换主侧栏」长在标题栏右侧的「标题操作」工具区，
   * 不是侧栏头部、也不是编辑区标签行——折叠后活动栏常驻，靠这个开关切回来，
   * 所以侧栏折叠时不需要（也不该）留一条展开窄条。
   */
  const sideBarCollapsed = useLayoutStore((s) => s.sideBarCollapsed);
  const toggleSideBar = useLayoutStore((s) => s.toggleSideBar);
  const setSideBarCollapsed = useLayoutStore((s) => s.setSideBarCollapsed);

  const isOnline = useConnectionStore((s) => s.isOnline);
  const startHeartbeat = useConnectionStore((s) => s.startHeartbeat);
  const stopHeartbeat = useConnectionStore((s) => s.stopHeartbeat);
  const retryConnection = useConnectionStore((s) => s.retryConnection);
  const localStatus = useConnectionStore((s) => s.localStatus);
  const cloudStatus = useConnectionStore((s) => s.cloudStatus);

  const aiPanelOpen = useGlobalAIAssistantStore((s) => s.isOpen);
  const aiPanelNarrow = useGlobalAIAssistantStore((s) => s.sidebarCollapsed);
  const panelWidth = useGlobalAIAssistantStore((s) => s.panelWidth);
  const toggleAiPanel = useGlobalAIAssistantStore((s) => s.toggleOpen);
  // 窗口宽度必须走响应式 hook：直接读 window.innerWidth 的话，这一层的 marginRight
  // 只在重渲染时才算一次，用户拖窄窗口后让位量停在旧值（实测 1920 开面板拖到 1100，
  // 编辑器 main 被算成 0，正文整个消失）。
  const viewportWidth = useViewportWidth();
  const isMobileLayout = viewportWidth < 1024;
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);

  /**
   * 左侧工作区面板在这条地址上到底显不显示（唯一口径在 activityRegistry.showsWorkspacePanelForPath）。
   * 壳这里要用它做三件事，全都只有一个目的：不给用户一个「点不动的开关/打不开的抽屉」——
   * ① 标题栏「切换主侧栏」按钮；② 移动端抽屉与遮罩；③ 移动端顶栏的菜单按钮。
   * 判定只由 URL 派生，首帧即终态，不会先画出来再收起（那正是「跳一下」的来源）。
   */
  const workspacePanelVisible = showsWorkspacePanelForPath(location.pathname);

  // 移动端路由改变时自动收起抽屉，保证直达沉浸式工作区
  useEffect(() => {
    if (isMobileLayout) {
      setMobileDrawerOpen(false);
    }
  }, [location.pathname, isMobileLayout]);

  // 可视化 AI 自动操作：接收动态跨页导航指令，在 SPA 内平滑跳转
  useEffect(() => {
    const onOperatorNavigate = (e: Event) => {
      const path = (e as CustomEvent<{ path?: string }>).detail?.path;
      if (path && typeof path === 'string') {
        navigate(path);
      }
    };
    window.addEventListener('ai-operator:navigate', onOperatorNavigate);
    return () => window.removeEventListener('ai-operator:navigate', onOperatorNavigate);
  }, [navigate]);
  // 与面板实际宽度共用同一计算（含视口约束与「列表这一列占多少」），
  // 两处必须传同一个 chatListWidthFor 的结果：margin 与面板宽一旦不一致，
  // 面板就会遮盖内容区（列表展开时尤其容易错开——差的就是那 260px）。
  const aiPanelWidth = aiPanelOpen
    ? computeEffectivePanelWidth(panelWidth, chatListWidthFor(aiPanelNarrow, viewportWidth), viewportWidth)
    : 0;

  const prevPathRef = useRef('/');
  const [inspEntryPath, setInspEntryPath] = useState<string>('');
  useEffect(() => {
    if (location.pathname === '/inspirations') {
      setInspEntryPath(prevPathRef.current);
    } else {
      prevPathRef.current = location.pathname;
    }
  }, [location.pathname]);
  const inInspirationBox = location.pathname === '/inspirations';
  const backLabel = inspEntryPath ? getPageTitle(inspEntryPath) : '书架主页';

  const isConsoleOpen = useWorkbenchConsoleStore((s) => s.isOpen);
  const setIsConsoleOpen = useWorkbenchConsoleStore((s) => s.setIsOpen);
  const toggleConsole = useWorkbenchConsoleStore((s) => s.toggleOpen);
  const isConsoleRunning = useWorkbenchConsoleStore((s) => s.isRunning);
  const activeProcessCount = useWorkbenchConsoleStore((s) => s.activeProcesses.length);

  // 路由感知：进入章节编辑器路由时自动折叠控制台，保障小说创作者沉浸式写作心流
  useEffect(() => {
    if (location.pathname.startsWith('/chapters/') || location.pathname.includes('/chapters')) {
      if (isConsoleOpen) {
        setIsConsoleOpen(false);
      }
    }
  }, [location.pathname]);

  /* 全局快捷键（T-473）：Ctrl + ` (Backquote) 切换控制台展开/收起这条从内联监听搬进了
     hooks/useKeyboardShortcuts 的注册表（workbench.console.toggle），键位与行为不变。 */

  useEffect(() => {
    startHeartbeat();
    void loadInspirations();
    return () => { stopHeartbeat(); };
  }, []);

  useAgentSync();

  /**
   * 外壳接管的快捷键（T-473）：从三处内联 window 监听搬进唯一注册表
   * （hooks/useKeyboardShortcuts · SHORTCUT_REGISTRY），键位、动作、输入态守卫逐条对齐：
   *
   * - palette.open              Mod+Shift+P  命令面板      旧 MainLayout.tsx:117（无输入态守卫 → allowInInput: true）
   * - workbench.console.toggle  Mod+Backquote 控制台        旧 MainLayout.tsx:186（无输入态守卫 → allowInInput: true）
   * - layout.sidebar.toggle     Mod+B        主侧栏        旧 MainLayout.tsx:226（输入框让位 → allowInInput: false）
   * - settings.open             Mod+,        设置          新增，与本体对齐
   * - shortcuts.help            F1           快捷键清单    新增，清单页的唯一键盘入口
   *
   * 输入框里单键不触发这条规则现在由注册表统一执行（不再各自抄一份判断）；
   * Ctrl+K 仍归 GlobalAIAssistant，本处不碰。
   */
  useKeyboardShortcuts(
    {
      'palette.open': () => openCommandPalette(),
      // P1-9：动作返回 false = 让位；navigate/toggleConsole 的 Promise 不能漏出去当返回值
      'settings.open': () => { navigate('/settings'); },
      'shortcuts.help': () => { navigate('/settings?tab=shortcuts'); },
      'workbench.console.toggle': () => { toggleConsole(); },
      'layout.sidebar.toggle': () => { toggleSideBar(); },
      // 统一 AI 助手快捷键唤醒
      'assistant.toggle': () => {
        toggleAiPanel();
      },
    },
    location.pathname,
  );

  /* 两个宿主元素不再进 state：直接用 ref 发布到 WorkbenchToolbar 的宿主槽。
     页面侧可能在 <KeepAlive> 里（fiber 链在 AliveScope 处断掉），context 传不过去，
     所以宿主走模块级订阅——T-411 就是这么修的，别改回 Provider。 */
  /** 当前地址的页面是否已认领编辑区第二行左端（不认领就显示面包屑文字） */
  const crumbClaimed = usePageCrumbClaimed(location.pathname);

  const isElectronShell =
    typeof window !== 'undefined' &&
    (window as unknown as { __LIZUI_SHELL__?: { kind?: string } }).__LIZUI_SHELL__?.kind === 'electron';
  const isDevShell =
    typeof window !== 'undefined' &&
    Boolean((window as unknown as { __LIZUI_SHELL__?: { isDev?: boolean } }).__LIZUI_SHELL__?.isDev);

  useEffect(() => {
    if (!isElectronShell) return;
    document.documentElement.dataset.electronShell = 'true';
    const shell = (window as unknown as {
      __LIZUI_SHELL__?: { setTitleBarTheme?: (dark: boolean) => Promise<void> };
    }).__LIZUI_SHELL__;
    void shell?.setTitleBarTheme?.(isDark);
  }, [isElectronShell, isDark]);

  // 专属手机访问路由（/mobile）直接铺满屏幕，不套桌面端外壳框架
  if (location.pathname.startsWith('/mobile')) {
    return (
      <div
        className="ds-mobile-isolated-viewport"
        style={{
          width: '100vw',
          height: '100dvh',
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
          background: 'var(--ds-canvas)',
        }}
      >
        {children}
      </div>
    );
  }

  // 判定是否处于移动端同步模式（扫码直达后切换为完整工作区，提供快速返回胶囊）
  const isMobileAccess =
    typeof window !== 'undefined' &&
    (sessionStorage.getItem('lizuihaoshi_mobile_mode') === 'active' ||
      new URLSearchParams(location.search).get('from') === 'mobile' ||
      /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent));

  const isMobileDevice =
    typeof window !== 'undefined' &&
    (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || viewportWidth < 1024);
  const isEditingChapter = location.pathname.startsWith('/chapters/');

  const topHeader = (
    <Header
      className={isElectronShell ? 'ds-integrated-titlebar' : undefined}
      style={{
        height: 35,
        lineHeight: 'normal',
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        padding: isElectronShell ? '0 142px 0 10px' : '0 10px',
        borderBottom: '1px solid var(--ds-separator)',
        background: 'var(--ds-glass-bg)',
        flexShrink: 0,
      }}
    >
      <div className="ds-topbar-side">
        {isElectronShell && !isMobileLayout && (
          <div
            className="ds-titlebar-brand"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              paddingRight: 4,
              userSelect: 'none',
            }}
          >
            <img
              src="/logo.png"
              alt={APP_FULL_NAME}
              style={{ width: 18, height: 18, borderRadius: 4, display: 'block', flexShrink: 0 }}
            />
            <span
              style={{
                fontSize: 12,
                fontWeight: 600,
                color: 'var(--ds-text-primary)',
                letterSpacing: '0.01em',
                whiteSpace: 'nowrap',
              }}
            >
              {APP_FULL_NAME}
            </span>
            {isDevShell && (
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 600,
                  lineHeight: '16px',
                  padding: '0 5px',
                  borderRadius: 4,
                  background: 'var(--ds-accent-soft)',
                  color: 'var(--ds-accent)',
                  border: '1px solid var(--ds-border)',
                  whiteSpace: 'nowrap',
                }}
              >
                开发版
              </span>
            )}
          </div>
        )}
        {isMobileLayout && workspacePanelVisible && (
          <Tooltip title={mobileDrawerOpen ? '关闭菜单' : '打开功能菜单'}>
            <button
              type="button"
              className="ds-topbar-icon-btn ds-mobile-toggle-btn"
              onClick={() => {
                if (sideBarCollapsed) setSideBarCollapsed(false);
                setMobileDrawerOpen((prev) => !prev);
              }}
              aria-label="打开功能菜单"
              aria-expanded={mobileDrawerOpen}
            >
              <Icon name="panel-left" size={17} />
            </button>
          </Tooltip>
        )}
        {inInspirationBox && (
          <Tooltip title={`返回 ${backLabel}`}>
            <button
              type="button"
              className="ds-nav-back"
              onClick={() => navigate(inspEntryPath || '/')}
              aria-label="返回"
            >
              <Icon name="arrow-left" size={15} />
              返回
            </button>
          </Tooltip>
        )}
      </div>

      <div className="ds-topbar-center">
        <CommandCenter />
      </div>

      <div className="ds-topbar-side">
        <MandatoryUpdateGuard />

        <Tooltip title={isDark ? '切换亮色主题' : '切换深色主题'} placement="bottomRight" mouseEnterDelay={0.35}>
          <button
            type="button"
            className="ds-topbar-icon-btn"
            onClick={toggleTheme}
            aria-label={isDark ? '切换亮色主题' : '切换深色主题'}
          >
            <Icon name={isDark ? 'sun' : 'moon'} size={17} />
          </button>
        </Tooltip>

        <Tooltip title="灵感暂存箱" placement="bottomRight" mouseEnterDelay={0.35}>
          <Badge count={inspTotal} size="small" offset={[-3, 8]}>
            <button
              type="button"
              className="ds-topbar-icon-btn"
              onClick={() => navigate('/inspirations')}
              aria-label="灵感暂存箱"
            >
              <Icon name="lightbulb" size={17} />
            </button>
          </Badge>
        </Tooltip>

        <DownloadManagerHeader />

        <Tooltip title="AI 助手" placement="bottomRight" mouseEnterDelay={0.35}>
          <button
            type="button"
            className="ds-ai-avatar"
            onClick={() => toggleAiPanel()}
            aria-label="AI 助手"
          >
            <Icon name="bot" size={16} />
          </button>
        </Tooltip>
      </div>
    </Header>
  );

  return (
    <>
    <NavProgressBar pathname={location.pathname} />
    {/* 状态栏宿主：Footer 在 .ds-app-shell-body 外面，所以 provider 罩整壳而不是只罩 body */}
    <StatusBarHostProvider>
    {/* 高度不再自己写死 100vh：根（#root / .ant-app）才是 100vh 的那条列，壳吃剩余。
        写死时壳外任何整块级内容（模型配置失败 Alert 实测 112px）都会把 document 顶高，
        表现为整页上下滚 + 状态栏被顶出窗口下沿。 */}
    <Layout style={{ flex: 1, minHeight: 0, flexDirection: 'column' }}>
      {isElectronShell && topHeader}
      <Layout
        style={{
          flex: 1,
          minWidth: 0,
          minHeight: 0,
          marginRight: isMobileLayout ? 0 : aiPanelWidth,
        }}
      >
        {!isElectronShell && topHeader}

        {/* 离线提示 Banner */}
        {!isOnline && (
          <Alert
            type="warning"
            showIcon
            banner
            message={
              <Space>
                <span>当前处于离线模式，数据仅保存在本地</span>
                <button
                  type="button"
                  className="ds-banner-link"
                  onClick={retryConnection}
                >
                  重试连接
                </button>
              </Space>
            }
            style={{ borderRadius: 0 }}
          />
        )}

        {/* 两列行：侧边栏（面板行已并入列内，T-408）+ 工作区。容器复用 .ds-app-shell-body
            （display:flex; flex:1; min-height:0），不新造布局类。
            ExplorerHostProvider 必须同时罩住 SideBar 与 Content 的 children：
            章节树是「编辑器持有状态、侧栏提供宿主」的 portal，只罩一边桥不通。
            Provider 不产生 DOM，三列 flex 布局不受影响。 */}
        <div
          className={`ds-app-shell-body ${isMobileLayout && mobileDrawerOpen ? 'ds-mobile-drawer-active' : ''}`}
          data-mobile-drawer={isMobileLayout && mobileDrawerOpen ? 'open' : 'closed'}
        >
          <ExplorerHostProvider>
            {isMobileLayout && workspacePanelVisible && (
              <div
                className="ds-mobile-drawer-backdrop"
                onClick={() => setMobileDrawerOpen(false)}
                aria-hidden="true"
              />
            )}
            <SideBar />

            {/* 编辑区分组按实测是**两行**：
                第一行标签（32px，主文本色）+ 右端留给分组级动作；
                第二行面包屑（22px，次级色）+ 右端页面动作宿主。
                页面动作不放标题栏也不放标签行：前者让「新建作品」看起来像全局命令，
                后者占了「在其他位置打开 / ···」的位置（本轮不做分组动作，但先不占坑）。 */}
            <div className="ds-editor-part">
              {(!isMobileLayout || isEditingChapter) && <EditorTabRow />}

              <div className="ds-editor-breadcrumb">
                {/* 左组：面包屑 + 创作工具文字按钮并存（作品页与孵化项目页同规则，
                    按钮随上下文出现；用户 2026-09-30 核对通过）。
                    这条栏本身不动（高度/内边距/背景/边框都是原样），
                    被换的只是左端那段内容：页面提供 PageCrumbContent 时用它，否则用面包屑文字。 */}
                <div className="ds-editor-breadcrumb-left">
                  <div ref={publishPageCrumbHost} style={{ display: 'contents' }} />
                  {crumbClaimed ? null : <PageBreadcrumb />}
                  <ToolNavLinks />
                </div>
                <div className="ds-toolbar-host" ref={publishActionsHost} />
                {(location.pathname.startsWith('/market') || location.pathname.startsWith('/ranking')) && (
                  <UnifiedSearchBar />
                )}
                {/* 技能设置唯一入口：全局挂载，按路由反查本页技能组（T-014b） */}
                <SkillEntryGlobal />
              </div>

              {/* 主内容区 */}
              <Content
                ref={mainContentRef}
                style={{
                  // 全站统一零内边距：所有页面铺满内容区（用户要求，消除四边空白浪费）
                  padding: 0,
                  background: 'var(--ds-canvas)',
                  overflow: 'auto',
                  scrollbarGutter: 'stable',
                  flex: 1,
                  minWidth: 0,
                }}
              >
                {children}
              </Content>
            </div>
          </ExplorerHostProvider>
        </div>

        <WorkbenchConsole />

        {/* 底部状态栏 */}
        <Footer
          style={{
            height: 28,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 16px',
            borderTop: '1px solid var(--ds-separator)',
            background: 'var(--ds-surface)',
            fontSize: 12,
            position: 'relative',
            overflow: 'visible',
          }}
        >
          {/* 状态栏分左/右两组（实测语义：左 = 工作区级：连接、模型、显存、下载、版本；
              右 = 编辑器级：Token 用量、当前上下文）。
              每项带 data-status-id，供 Playwright / 读屏按稳定 id 定位，
              不靠文案匹配——文案会改，id 不该改。 */}
          <Space size={20} align="center" data-status-group="left">
            <OllamaStatusPopover isDark={isDark}>
              <span
                data-status-id="status.connection.local"
                role="button"
                tabIndex={0}
                className="status-item-interactive"
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
              >
                <Badge status={localStatus === 'online' ? 'success' : localStatus === 'loading' ? 'processing' : 'default'} />
                <Text
                  type={localStatus === 'online' ? undefined : 'secondary'}
                  style={{ fontSize: 12 }}
                >
                  {/* 只报「能不能用」，不报体积：状态栏那个数字是显卡显存占用（client.ts 读
                      /api/health/vram-status 的 used_vram_gb），摆在状态栏会被读成「我的 AI 只有 0.2GB」。
                      显存明细在点击后的气泡里。 */}
                  {localStatus === 'online' ? LOCAL_MODEL_READY : localStatus === 'loading' ? LOCAL_MODEL_STARTING : LOCAL_MODEL_OFFLINE}
                </Text>
              </span>
            </OllamaStatusPopover>
            <span style={{ color: 'var(--ds-text-disabled)' }}>|</span>
            <BackendStatusPopover isDark={isDark}>
              <span
                data-status-id="status.connection.backend"
                role="button"
                tabIndex={0}
                className="status-item-interactive"
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}
              >
                <Badge
                  status={
                    cloudStatus === 'connected' ? 'success'
                      : cloudStatus === 'testing' ? 'processing'
                        : cloudStatus === 'unresponsive' ? 'warning'
                          : 'error'
                  }
                />
                <Text type={cloudStatus === 'connected' ? undefined : 'secondary'} style={{ fontSize: 12 }}>
                  {isElectronShell && !isDevShell
                    ? (cloudStatus === 'connected' ? '运行状态: 正常'
                      : cloudStatus === 'testing' ? '运行状态: 启动中...'
                        : cloudStatus === 'unresponsive' ? '运行状态: 忙碌中'
                          : '运行状态: 异常')
                    : (cloudStatus === 'connected' ? '后端服务: 运行中'
                      : cloudStatus === 'testing' ? '后端服务: 检测中...'
                        : cloudStatus === 'unresponsive' ? '后端服务: 响应超时（可能正在忙）'
                          : '后端服务: 连接异常')}
                </Text>
              </span>
            </BackendStatusPopover>
            <span style={{ color: 'var(--ds-text-disabled)' }}>|</span>
            {currentModelId ? (
              (() => {
                const model = models.find((m) => m.id === currentModelId);
                const displayName = model?.name || model?.model || currentModelId;
                return (
                  <>
                  {/* 2026-10-22 OpenCode 风格模型切换面板（popupRender 自定义，弹层内点击不关闭）：
                      一键测试逐模型实时点亮 + 搜索过滤 + 批量测试进度；详情见 ModelSwitcherPanel.tsx */}
                  <ModelSwitcherPanel isDark={isDark}>
                    <span
                      data-status-id="status.model.current"
                      role="button"
                      tabIndex={0}
                      className="status-item-interactive"
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, cursor: 'pointer', padding: '2px 6px', borderRadius: 6, minWidth: 0 }}
                      title={`${displayName}${model?.provider ? `（${model.provider}）` : ''}\n点击切换已配置的模型`}
                    >
                      <Icon name="bot" size={13} tone="secondary" />
                      {/* 2026-10-22 用户反馈：长模型名（如 nvidia/nemotron-3.5-lightning-30b-a3b）
                          把状态栏撑得太宽 → 收敛为 180px 省略号，全名进悬浮提示 */}
                      <Text
                        style={{
                          fontWeight: 500,
                          fontFamily: 'var(--ds-font-mono)',
                          fontSize: 12,
                          maxWidth: 180,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          display: 'inline-block',
                          verticalAlign: 'bottom',
                          lineHeight: '17px',
                        }}
                      >
                        {displayName}
                      </Text>
                    </span>
                  </ModelSwitcherPanel>
                  {/* 测速灯独立于菜单：点击 = 重新测速（延迟/推理模式在悬浮提示里，不打开模型菜单）。
                      .ds-status-slot 是 display:contents 的中性壳：测速灯/显存/下载/Token
                      这四位组件的 props 接口是闭合的，要塞稳定 id 只能在外面包一层；
                      包成普通 span 会替它们多吃掉一个 antd Space 条目盒，
                      contents 才让布局与包之前逐像素一致。
                      2026-10-22 用户反馈状态栏被撑得太宽 → 测速灯改 compact（8px 状态点），
                      胶囊版的「已连接/延迟」文字收敛进悬浮提示。 */}
                  <span className="ds-status-slot" data-status-id="status.model.speed">
                    <ModelStatusIndicator modelId={currentModelId} isDark={isDark} compact />
                  </span>
                  </>
                );
              })()
            ) : (
              <ModelSwitcherPanel isDark={isDark}>
                <span
                  data-status-id="status.model.current"
                  role="button"
                  tabIndex={0}
                  className="status-item-interactive"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer', padding: '2px 6px', borderRadius: 6 }}
                >
                  <Badge status="default" />
                  <Text type="secondary" style={{ fontSize: 12 }}>AI 尚未就绪 (未设置默认模型)</Text>
                </span>
              </ModelSwitcherPanel>
            )}
            {/* T-117：显存/GPU 指示器已按用户要求整体删除（曾挂在 status.vram 槽位） */}
            <span className="ds-status-slot" data-status-id="status.download">
              <GlobalDownloadBar isDark={isDark} />
            </span>
            <span
              onClick={toggleConsole}
              style={{
                fontSize: 11,
                cursor: 'pointer',
                padding: '2px 7px',
                borderRadius: 4,
                backgroundColor: isConsoleOpen ? 'var(--ds-surface-secondary)' : 'transparent',
                color: isConsoleOpen ? 'var(--ds-primary)' : 'inherit',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                fontFamily: 'var(--ds-font-mono, monospace)',
                transition: 'all 0.15s ease',
              }}
              title="切换工作台底层控制台 (Ctrl+`)"
            >
              <span>{isConsoleRunning ? '⏳' : '>_'}</span>
              <span>控制台</span>
              {activeProcessCount > 0 && (
                <Badge count={activeProcessCount} size="small" style={{ backgroundColor: 'var(--ds-primary)' }} />
              )}
            </span>
            {/* 「v0.1.0」版本号已删除（2026-10-22 用户要求）：版本不属于工作区状态，
                ShellWiring 测试已同步钉死它不许回潮。 */}
          </Space>
          <Space size={12} align="center" data-status-group="right">
            {/* 编辑器级状态项（本章字数 / 总字数 / 最后修改）由页面 portal 进来：
                数据在 ChapterEditor 手里，这里只出位置。没打开章节时这个洞是空的。 */}
            <StatusBarHostOutlet />
            <span className="ds-status-slot" data-status-id="status.token.usage">
              <TokenUsagePanel />
            </span>
          </Space>
        </Footer>
      </Layout>
      <div data-ai-assistant-root="true">
        <GlobalAIAssistant />
      </div>
      <AIVisualOperatorOverlay />
      {/* 全局「技能设置」浮动入口：按当前路由匹配使用地图，命中才显示（2026-10-23） */}
      <SkillSettingPanelHost />
      <DraftPreviewPanel />
      {isMobileLayout && <MobileBottomNav />}

      {/* 仅在宽屏/桌面端且处于移动模拟访问时显示右上/右下返回胶囊，移动小屏已有 MobileBottomNav 杜绝重叠 */}
      {!isMobileDevice && isMobileAccess && (
        <div
          role="button"
          tabIndex={0}
          onClick={() => {
            sessionStorage.setItem('lizuihaoshi_mobile_mode', 'active');
            navigate('/mobile');
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              sessionStorage.setItem('lizuihaoshi_mobile_mode', 'active');
              navigate('/mobile');
            }
          }}
          style={{
            position: 'fixed',
            bottom: 44,
            right: 16,
            zIndex: DS_Z.fab,
            background: 'var(--ds-surface-card)',
            backdropFilter: 'blur(10px)',
            color: 'var(--ds-primary)',
            border: '1px solid var(--ds-primary-border)',
            borderRadius: 999,
            padding: '7px 15px',
            fontSize: 12,
            fontWeight: 600,
            boxShadow: 'var(--ds-shadow-dropdown)',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            userSelect: 'none',
          }}
          title="点击切换回手机专属同屏伴侣端"
        >
          <span style={{ fontSize: 14 }}>📱</span>
          <span>切换至专属同屏端</span>
        </div>
      )}

    </Layout>
    </StatusBarHostProvider>
    </>
  );
};

export default MainLayout;
