// HMR cache bust 20260719v5 (macOS visual layer)
import { memo, useState, useEffect, useRef, useCallback, lazy, Suspense, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Layout, Badge, Tooltip, Space, Typography, Alert, Popover } from 'antd';
import { useSettingsStore } from '../stores/useSettingsStore';
/* 帧率第二轮（2026-12-23）：壳层重面板改 lazy，解析移出 main 首块。
   触发器/占位先行，chunk 到达后无缝换上（底栏/顶栏不跳版）。 */
const ModelSwitcherPanel = lazy(() => import('../components/ModelSwitcherPanel'));
import { useConnectionStore } from '../stores/useConnectionStore';
import { useInspirationBoxStore } from '../stores/useInspirationBoxStore';
/* 冷启动分帧（2026-12-23）：AI 助手 8676 行此前静态进 main chunk，
   冷启动解析+首渲染是 590ms 级长任务大头。改按需 chunk + 空闲帧挂载
   （悬浮球晚一帧出现；用户已打开面板/有待发 prompt 时立即挂载）。 */
const GlobalAIAssistant = lazy(() => import('../components/GlobalAIAssistant'));
import { useDeferredMount } from '../utils/deferIdle';
const AIVisualOperatorOverlay = lazy(() => import('../components/ai/AIVisualOperatorOverlay'));
const TokenUsagePanel = lazy(() => import('../components/TokenUsagePanel'));
import ModelStatusIndicator from '../components/ModelStatusIndicator';
import GlobalDownloadBar from '../components/GlobalDownloadBar';
const SkillSettingPanelHost = lazy(() => import('../components/skill/SkillSettingPanelHost'));
import SkillEntryGlobal from '../components/skill/SkillEntryGlobal';
const OllamaStatusDetail = lazy(() => import('../components/OllamaStatusPopover').then((m) => ({ default: m.OllamaStatusDetail })));
import { LOCAL_MODEL_OFFLINE, LOCAL_MODEL_STARTING } from '../design-system/copy/plainCopy';
const BackendStatusDetail = lazy(() => import('../components/BackendStatusPopover').then((m) => ({ default: m.BackendStatusDetail })));
const DownloadManagerHeader = lazy(() => import('../components/downloader/DownloadManagerHeader'));
import MobileBottomNav from '../components/layout/MobileBottomNav';
import SideBar from '../components/layout/SideBar';
import { closeCommandPalette, openCommandPalette } from '../components/layout/CommandPalette';
const MicroPluginCommandHost = lazy(() => import('../components/plugins/MicroPluginCommandHost'));
import { ExplorerHostProvider } from '../components/layout/ExplorerHost';
import { StatusBarHostOutlet, StatusBarHostProvider } from '../components/layout/StatusBarHost';
import {
  CommandCenter,
  EditorTabRow,
  ToolNavLinks,
  publishActionsHost,
  publishPageCrumbHost,
  usePageCrumbClaimed,
} from '../components/layout/WorkbenchToolbar';
import { deriveWorkspaceContext } from '../workspace/context';
import { useLayoutStore } from '../stores/useLayoutStore';
import { lookupPageTitle } from './pageTitle';
const DraftPreviewPanel = lazy(() => import('../components/DraftPreviewPanel').then((m) => ({ default: m.DraftPreviewPanel })));
import { useAgentSync } from '../hooks/useAgentSync';
import { useKeyboardShortcuts, useRegisterShortcutHandler } from '../hooks/useKeyboardShortcuts';
import { useViewportWidth } from '../hooks/useViewportWidth';
import { useGlobalAIAssistantStore } from '../stores/useGlobalAIAssistantStore';
import { useWorkbenchConsoleStore } from '../stores/useWorkbenchConsoleStore';
import { showsWorkspacePanelForPath } from '../workspace/activityRegistry';
const WorkbenchConsole = lazy(() => import('../components/console/WorkbenchConsole'));
import { Icon } from '../design-system/icons';
import { DS_Z } from '../design-system/tokens/layers';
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
  const retrying = useConnectionStore((s) => s.retrying);
  const retryError = useConnectionStore((s) => s.retryError);
  const watchdogPhase = useConnectionStore((s) => s.watchdogPhase);
  const watchdogMessage = useConnectionStore((s) => s.watchdogMessage);
  const localStatus = useConnectionStore((s) => s.localStatus);
  const cloudStatus = useConnectionStore((s) => s.cloudStatus);

  const toggleAiPanel = useGlobalAIAssistantStore((s) => s.toggleOpen);
  const assistantIsOpen = useGlobalAIAssistantStore((s) => s.isOpen);
  const assistantEmbeddedOpen = useGlobalAIAssistantStore((s) => s.embeddedOpen);
  /* 助手 chunk 约 570KB，挂载解析本身是百毫秒级任务：推到冷启动 5 秒窗外
     的空闲帧（用户主动打开时 immediate 立即挂载，不等）。 */
  const assistantMounted = useDeferredMount(9000, assistantIsOpen || assistantEmbeddedOpen, 4500);
  // 窗口宽度必须走响应式 hook：直接读 window.innerWidth 的话，这一层的 marginRight
  // 只在重渲染时才算一次，用户拖窄窗口后让位量停在旧值（实测 1920 开面板拖到 1100，
  // 编辑器 main 被算成 0，正文整个消失）。
  const viewportWidth = useViewportWidth();
  /* C-5 800px 断点补齐：640–1023 是「窄桌面」档——左栏图标条常驻、
     标签行常驻可横滚、面板全宽，不切手机壳（抽屉+底部导航只留 <640）。
     桌面窗口拖窄到 800 不再换一套信息架构。 */
  const isPhoneLayout = viewportWidth < 640;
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
    if (isPhoneLayout) {
      setMobileDrawerOpen(false);
    }
  }, [location.pathname, isPhoneLayout]);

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
  /* 批3 悬浮化：全局 AI 是悬浮球+悬浮卡片面板（浮层，布局占宽 0），
     壳不再 marginRight 让位——内容区拿回原右栏 800px，全宽排版。 */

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
  /* 返回标签不许写品牌名：来源页查不到名字就回落书架主页（返回按钮的实际落点兜底） */
  const backLabel = (inspEntryPath && lookupPageTitle(inspEntryPath)) || '书架主页';

  const isConsoleOpen = useWorkbenchConsoleStore((s) => s.isOpen);
  const [consoleEverOpened, setConsoleEverOpened] = useState(false);
  useEffect(() => { if (isConsoleOpen) setConsoleEverOpened(true); }, [isConsoleOpen]);
  /* 冷启动分帧：全局宿主（技能设置/草稿预览/插件命令）空闲帧再挂载 */
  const shellHostsMounted = useDeferredMount(5000, false, 2000);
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
      /* 侧栏只在主页显示（2026-12-18）：非主页 Ctrl+B 无副作用，
         不翻折叠状态，免得回主页形态被暗改 */
      'layout.sidebar.toggle': () => { if (location.pathname === '/') toggleSideBar(); },
      // 统一 AI 助手快捷键唤醒
      'assistant.toggle': () => {
        /* C-23：开 AI 面板先收命令面板，两浮层不叠压 */
        closeCommandPalette();
        toggleAiPanel();
      },
    },
    location.pathname,
  );

  /* 两个宿主元素不再进 state：直接用 ref 发布到 WorkbenchToolbar 的宿主槽。
     页面侧可能在 <KeepAlive> 里（fiber 链在 AliveScope 处断掉），context 传不过去，
     所以宿主走模块级订阅——T-411 就是这么修的，别改回 Provider。
     面包屑认领判定随 P0-1 搬进 EditorTabRow（多级面包屑并入标签行右侧）。 */
  const [statusExpanded, setStatusExpanded] = useState(false);
  /* 状态详情单浮层内视图：status=总览，local=本地模型（同层切换，不叠第二层） */
  const [statusView, setStatusView] = useState<'status' | 'local'>('status');
  const closeStatusDetail = useCallback(() => {
    setStatusExpanded(false);
    setStatusView('status');
  }, []);
  /* Esc 全关状态详情（本地模型视图也一并关，不留残层）：
     走快捷键注册表 shell.status.esc，不再自己挂 keydown（注册表是唯一真源）；
     没开就让位，不吃编辑器/助手的 Esc。 */
  useRegisterShortcutHandler('shell.status.esc', () => {
    if (!statusExpanded) return false;
    closeStatusDetail();
    return true;
  });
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

  /* P0-1 补完：普通页面（无作品上下文、未认领页头、非移动端）把动作行
     并入标签行右侧，顶部导航只剩一行；作品页/认领页（孵化工作区、内置
     浏览器）/移动端保留第二行，宽内容不硬挤。宿主元素二选一渲染，
     portal 目标随之迁移，页面动作不丢（ref 发布新宿主后自动重挂）。 */
  const mergeActions =
    !isPhoneLayout &&
    !crumbClaimed &&
    deriveWorkspaceContext(location.pathname).kind !== 'novel';
  /* 扫榜面（/market + /ranking*，2026-12-19 用户红圈）：页面功能不堆顶栏，
     顶栏只留标签 + 全局图标（命令面板放大镜/主题/下载）。
     「搜榜单作品或作者」与「本页技能」已移回两页页内工具栏
     （MarketRadar 一级分类筛选行 / Ranking 工具行右组），壳不再替扫榜页
     在顶栏挂这两件；其余登记技能的页面暂维持 SkillEntryGlobal 全局挂载。 */
  const isRankingSurface =
    location.pathname === '/market' || location.pathname.startsWith('/ranking');
  /* 2026-12-20 菜单合并线A：章节编辑器页顶栏不常驻「本页技能」（写作时无帮助，
     与阅读分析同口径收起）；其余页面照常全局挂载，技能设置本身不下线。 */
  const isChapterEditorPage = /^\/chapters\/[^/]+$/.test(location.pathname);
  const actionCluster = (
    <div className="ds-tabrow-actions">
      <div className="ds-toolbar-host" ref={publishActionsHost} />
      {!isRankingSurface && !isChapterEditorPage && <SkillEntryGlobal />}
    </div>
  );


  /* 窗口级快捷动作（检查更新 / 主题 / 下载）：竞品式单层顶栏右端图标组。
     顶栏 AI 助手入口已移除（2026-12-18）：AI 入口只留悬浮球 + Ctrl+K + 命令面板。 */
  const shellQuickActions = (
    <>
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
      <Suspense fallback={<span style={{ display: 'inline-block', width: 32, height: 32 }} />}><DownloadManagerHeader /></Suspense>
    </>
  );

  const inspirationBack = inInspirationBox ? (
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
  ) : null;

  /* 竞品式单层顶栏（2026-12-18 用户截图定版，覆盖此前 C-5「保留 35px 标题栏」）：
     桌面壳标题栏与标签行合并为一层 44px——左端折叠钮 + 标签（主页固定 +
     作品/功能标签 +「+」，激活白底圆角卡片），右端搜索图标（命令面板，
     收起态只留图标）+ 检查更新/主题/下载；无应用名标题行（品牌只在主页
     标签的 logo 里出现一次）。桌面壳空白区 -webkit-app-region:drag 拖窗，
     标签/按钮 no-drag（components.css .ds-integrated-titlebar 规则），
     右端 142px 留白给原生窗口按钮。浏览器 dev 形态同样单层。
     手机档保留 35px 薄栏（菜单 + 命令入口 + 图标组），标签行只在编辑页出现。 */
  const topBar = !isPhoneLayout ? (
    <Header
      className={`ds-single-topbar${isElectronShell ? ' ds-integrated-titlebar' : ''}`}
      style={{
        height: 44,
        lineHeight: 'normal',
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        padding: isElectronShell ? '0 142px 0 8px' : '0 8px',
        borderBottom: '1px solid var(--ds-separator)',
        background: 'var(--ds-canvas-secondary)',
        flexShrink: 0,
      }}
    >
      {workspacePanelVisible && (
        <Tooltip title={sideBarCollapsed ? '展开侧栏 (Ctrl+B)' : '收起侧栏 (Ctrl+B)'} placement="bottomLeft" mouseEnterDelay={0.35}>
          <button
            type="button"
            className="ds-topbar-icon-btn"
            aria-label="切换主侧栏"
            aria-expanded={!sideBarCollapsed}
            onClick={toggleSideBar}
          >
            <Icon name="panel-left" size={17} />
          </button>
        </Tooltip>
      )}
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
            flexShrink: 0,
          }}
        >
          开发版
        </span>
      )}
      {inspirationBack}
      <EditorTabRow rightExtra={mergeActions ? actionCluster : undefined} />
      <div className="ds-topbar-side">{shellQuickActions}</div>
    </Header>
  ) : (
    <Header
      style={{
        height: 35,
        lineHeight: 'normal',
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        padding: '0 10px',
        borderBottom: '1px solid var(--ds-separator)',
        background: 'var(--ds-glass-bg)',
        flexShrink: 0,
      }}
    >
      <div className="ds-topbar-side">
        {workspacePanelVisible && (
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
        {inspirationBack}
      </div>
      <div className="ds-topbar-center">
        {!isEditingChapter ? <CommandCenter /> : null}
      </div>
      <div className="ds-topbar-side">{shellQuickActions}</div>
    </Header>
  );

  /* P0-5 底部状态栏收敛（2026-12-18）：常驻状态点+当前模型名+今日用量+展开入口（用量 2026-12-20 用户要求整件在底栏）；
     本地模型/后端/测速/控制台收进点击展开浮层，信息与功能不删。
     异常态仍常驻可见：后端非 connected、或当前模型是本地模型但未启动时，
     状态点变语义色并带一句小标签（原文案），不展开也看得见。 */
  const currentModel = models.find((m) => m.id === currentModelId);
  const currentModelIsLocal = currentModel?.provider === 'ollama' || currentModel?.provider === 'local';
  const backendAbnormal = Boolean(cloudStatus) && cloudStatus !== 'connected';
  const localAbnormal = currentModelIsLocal && localStatus !== 'online';
  const backendStatusText = isElectronShell && !isDevShell
    ? (cloudStatus === 'connected' ? '运行状态: 正常'
      : cloudStatus === 'testing' ? '运行状态: 启动中...'
        : cloudStatus === 'unresponsive' ? '运行状态: 忙碌中'
          : '运行状态: 异常')
    : (cloudStatus === 'connected' ? '后端服务: 运行中'
      : cloudStatus === 'testing' ? '后端服务: 检测中...'
        : cloudStatus === 'unresponsive' ? '后端服务: 响应超时（可能正在忙）'
          : '后端服务: 连接异常');
  /* 底栏常驻标签用短文案（全称在 title/状态详情里），窄宽不截断成半截字 */
  const backendShortText = cloudStatus === 'testing' ? '后端检测中'
    : cloudStatus === 'unresponsive' ? '后端响应超时' : '后端连接异常';
  const statusAlert = backendAbnormal
    ? { text: backendShortText, tone: cloudStatus === 'unresponsive' ? 'warning' : cloudStatus === 'testing' ? 'processing' : 'error' }
    : localAbnormal
      ? { text: localStatus === 'loading' ? LOCAL_MODEL_STARTING : LOCAL_MODEL_OFFLINE, tone: localStatus === 'loading' ? 'processing' : 'warning' }
      : null;
  const statusDot: 'error' | 'warning' | 'processing' | 'success' | 'default' = statusAlert?.tone === 'error' ? 'error'
    : statusAlert?.tone === 'warning' ? 'warning'
      : statusAlert ? 'processing'
        : cloudStatus === 'connected' ? 'success' : 'default';
  /* 状态详情单浮层（2026-12-19）：点本地模型在同层切视图，不叠第二层；
     只留运行状态/当前模型/本地模型真状态/磁盘/控制台，黑话折高级（用量在底栏）。 */
  const statusDetailContent = statusView === 'local' ? (
    <div className="ds-status-detail" data-status-detail="true" style={{ width: 340, maxWidth: '92vw' }}>
      <Suspense fallback={null}><OllamaStatusDetail onBack={() => setStatusView('status')} onClose={closeStatusDetail} /></Suspense>
    </div>
  ) : (
    <div className="ds-status-detail" data-status-detail="true" style={{ width: 340, maxWidth: '92vw' }}>
      <div className="ds-status-detail-row" style={{ justifyContent: 'space-between' }}>
        <Text type="secondary" style={{ fontSize: 12 }}>运行状态</Text>
        <span
          data-status-id="status.connection.backend"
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
            {backendStatusText}
          </Text>
        </span>
      </div>
      <div className="ds-status-detail-row" style={{ justifyContent: 'space-between' }}>
        <Text type="secondary" style={{ fontSize: 12 }}>当前模型</Text>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <Text style={{ fontSize: 12, maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {currentModel?.name || currentModel?.model || currentModelId || '未选定'}
          </Text>
          {currentModelId ? (
            <span className="ds-status-slot" data-status-id="status.model.speed">
              <ModelStatusIndicator modelId={currentModelId} isDark={isDark} />
            </span>
          ) : null}
        </span>
      </div>
      <Suspense fallback={null}><BackendStatusDetail
        onOpenLocal={() => setStatusView('local')}
        onOpenHealth={() => { closeStatusDetail(); navigate('/settings/health'); }}
      /></Suspense>
      {/* 用量整件常驻底部状态栏（2026-12-20 用户要求），状态详情里不再藏一份 */}
      <div className="ds-status-detail-row" style={{ justifyContent: 'space-between' }}>
        <Text type="secondary" style={{ fontSize: 12 }}>控制台</Text>
        <span
          role="button"
          tabIndex={0}
          onClick={() => { toggleConsole(); closeStatusDetail(); }}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleConsole(); closeStatusDetail(); } }}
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
          }}
          title="打开底层控制台，看运行日志与进程 (Ctrl+`)"
        >
          <span style={{ fontFamily: 'var(--ds-font-mono, monospace)' }}>{isConsoleRunning ? '⏳' : '>_'}</span>
          <span>{isConsoleOpen ? '关闭控制台' : '打开控制台（日志/进程）'}</span>
          {activeProcessCount > 0 && (
            <Badge count={activeProcessCount} size="small" style={{ backgroundColor: 'var(--ds-primary)' }} />
          )}
        </span>
      </div>
    </div>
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
      {topBar}
      <Layout
        style={{
          flex: 1,
          minWidth: 0,
          minHeight: 0,
          marginRight: 0,
        }}
      >
        {/* 离线提示 Banner（开发版看门狗自动重启状态也走这里明示，
            僵死超时不置离线标志时横幅也要出现，不能只靠 isOnline） */}
        {(!isOnline || watchdogMessage) && (
          <Alert
            type={watchdogPhase === 'recovered' ? 'success' : 'warning'}
            showIcon
            banner
            message={
              <Space>
                <span>{watchdogMessage || '当前处于离线模式，数据仅保存在本地'}</span>
                {watchdogPhase !== 'recovered' && (
                  <button
                    type="button"
                    className="ds-banner-link"
                    disabled={retrying || watchdogPhase === 'restarting'}
                    onClick={() => void retryConnection()}
                  >
                    {retrying
                      ? '正在重连…'
                      : watchdogPhase === 'restarting'
                        ? '正在自动重启…'
                        : '重试连接'}
                  </button>
                )}
                {retryError && !retrying && !watchdogMessage && (
                  <span>重试失败：{retryError}</span>
                )}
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
          className={`ds-app-shell-body ${isPhoneLayout && workspacePanelVisible && mobileDrawerOpen ? 'ds-mobile-drawer-active' : ''}`}
          data-mobile-drawer={isPhoneLayout && workspacePanelVisible && mobileDrawerOpen ? 'open' : 'closed'}
        >
          <ExplorerHostProvider>
            {isPhoneLayout && workspacePanelVisible && (
              <div
                className="ds-mobile-drawer-backdrop"
                onClick={() => setMobileDrawerOpen(false)}
                aria-hidden="true"
              />
            )}
            {/* 侧栏只在主页挂载（2026-12-18 用户定版）：非主页不渲染、
                内容全宽；折叠状态留在 store，回主页恢复 */}
            {workspacePanelVisible && <SideBar />}

            {/* 编辑区顶部：标签行常驻；普通页面动作并入标签行右侧（一行导航），
                作品页/认领页/移动端保留第二行（面包屑/页头 + 页面动作宿主）。 */}
            <div className="ds-editor-part">
              {/* 标签行已并入单层顶栏；手机档编辑页保留行内标签行 */}
              {isPhoneLayout && isEditingChapter && (
                <EditorTabRow rightExtra={undefined} />
              )}

              {!mergeActions && (
              <div className="ds-editor-breadcrumb">
                {/* 左组：面包屑 + 创作工具文字按钮并存（作品页与孵化项目页同规则，
                    按钮随上下文出现；用户 2026-09-30 核对通过）。
                    这条栏本身不动（高度/内边距/背景/边框都是原样），
                    被换的只是左端那段内容：页面提供 PageCrumbContent 时用它，否则用面包屑文字。 */}
                <div className="ds-editor-breadcrumb-left">
                  <div ref={publishPageCrumbHost} style={{ display: 'contents' }} />
                  <ToolNavLinks />
                </div>
                <div className="ds-toolbar-host" ref={publishActionsHost} />
                {/* 技能设置唯一入口：全局挂载，按路由反查本页技能组（T-014b）；
                    扫榜面已移页内工具栏（见 isRankingSurface），此处不重复挂 */}
                {!isRankingSurface && !isChapterEditorPage && <SkillEntryGlobal />}
              </div>
              )}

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

        {consoleEverOpened && (
          <Suspense fallback={null}>
            <WorkbenchConsole />
          </Suspense>
        )}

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
          <Space size={12} align="center" data-status-group="left">
            {/* 常驻元素 1：综合状态点（+异常时语义小标签） */}
            <span
              data-status-id="status.summary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
              title={statusAlert ? statusAlert.text : backendStatusText}
            >
              <Badge status={statusDot} />
              {statusAlert ? (
                <span className={`ds-status-alert ds-status-alert-${statusAlert.tone}`}>{statusAlert.text}</span>
              ) : null}
            </span>
            {/* 常驻元素 2：当前模型名（点击仍是原模型切换面板） */}
            {currentModelId ? (
              <Suspense fallback={<span data-status-id="status.model.current" style={{ fontSize: 12, padding: '2px 6px' }}>{currentModel?.name || currentModel?.model || '已配置模型'}</span>}>
              <ModelSwitcherPanel isDark={isDark}>
                <span
                  data-status-id="status.model.current"
                  role="button"
                  tabIndex={0}
                  className="status-item-interactive"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, cursor: 'pointer', padding: '2px 6px', borderRadius: 6, minWidth: 0, flexShrink: 1 }}
                  title={`${currentModel?.name || currentModel?.model || '已配置模型'}\n点击切换已配置的模型`}
                >
                  <Icon name="bot" size={13} tone="secondary" />
                  <Text
                    style={{
                      fontWeight: 500,
                      fontFamily: 'var(--ds-font-mono)',
                      fontSize: 12,
                      maxWidth: 'min(300px, 32vw)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      display: 'inline-block',
                      verticalAlign: 'bottom',
                      lineHeight: '17px',
                    }}
                  >
                    {/* C-4：底栏只留状态点+模型名，内部 id 不直出 */}
                    {currentModel?.name || currentModel?.model || '已配置模型'}
                  </Text>
                </span>
              </ModelSwitcherPanel>
              </Suspense>
            ) : (
              <Suspense fallback={<span data-status-id="status.model.current" style={{ fontSize: 12, padding: '2px 6px' }}>AI 尚未就绪</span>}>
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
              </Suspense>
            )}
            {/* 常驻元素 3：今日用量整件在底栏（2026-12-20 用户要求），点击看大盘明细 */}
            <span
              className="ds-status-slot"
              data-status-id="status.token.usage"
              style={{ display: 'inline-flex', flexShrink: 0 }}
            >
              <Suspense fallback={<span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>今日用量</span>}><TokenUsagePanel /></Suspense>
            </span>
            {/* 常驻元素 4：展开入口（本地/后端/测速/控制台都在浮层里） */}
            <Popover
              content={statusDetailContent}
              trigger="click"
              placement="topLeft"
              open={statusExpanded}
              onOpenChange={(open) => { if (open) setStatusExpanded(true); else closeStatusDetail(); }}
              getPopupContainer={() => document.body}
              zIndex={DS_Z.slashMenu}
            >
              <button
                type="button"
                className="ds-status-expand-btn"
                data-status-id="status.expand"
                aria-expanded={statusExpanded}
                aria-label="状态详情"
                title="状态详情"
              >
                状态详情
                <Icon name={statusExpanded ? 'chevron-down' : 'chevron-up'} size={12} />
              </button>
            </Popover>
            {/* 下载进行中才出现（无下载时组件返回 null），进度不藏进浮层 */}
            <span className="ds-status-slot" data-status-id="status.download">
              <GlobalDownloadBar isDark={isDark} />
            </span>
          </Space>
          <Space size={12} align="center" data-status-group="right">
            {/* 编辑器级状态项（本章字数 / 总字数 / 最后修改）由页面 portal 进来：
                数据在 ChapterEditor 手里，这里只出位置。没打开章节时这个洞是空的。 */}
            <StatusBarHostOutlet />
          </Space>
        </Footer>
      </Layout>
      <div data-ai-assistant-root="true">
        {assistantMounted && (
          <Suspense fallback={null}>
            <GlobalAIAssistant />
          </Suspense>
        )}
      </div>
      {shellHostsMounted && (
        <Suspense fallback={null}>
          <AIVisualOperatorOverlay />
        </Suspense>
      )}
      {/* 全局「技能设置」浮动入口：按当前路由匹配使用地图，命中才显示（2026-10-23） */}
      {shellHostsMounted && (
        <Suspense fallback={null}>
          <SkillSettingPanelHost />
          <DraftPreviewPanel />
          {/* 微插件命令槽位宿主：命令面板选中后在此弹窗运行 */}
          <MicroPluginCommandHost />
        </Suspense>
      )}
      {isPhoneLayout && <MobileBottomNav />}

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
