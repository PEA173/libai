/**
 * BrowserEngine.tsx — 内置浏览器标签页（Playwright 屏幕流客户端）
 *
 * 现代化对标 Google Chrome & Microsoft Edge：
 * 1. 统一多功能地址栏 (Omnibox)：智能联想、搜索建议、SSL 连接安全锁标、一键复制、清空
 * 2. 完整导航工具栏：后退、前进、刷新/停止加载动态切换、强制刷新 (Ctrl+F5)、主页
 * 3. 增强功能矩阵：
 *    - 网页内查找 (Ctrl+F Floating Find Bar)
 *    - 沉浸式阅读器 (Edge Immersive Reader 风格，羊皮纸/白/夜间三色主题与字体调节)
 *    - 网页捕获 (Edge Web Capture 风格无损截屏，支持直接复制到剪贴板与保存图片)
 *    - 历史记录管理 (Ctrl+H，支持模糊搜索、分类查看与一键清空)
 *    - 书签收藏夹 (实时同步、快速打开与删除)
 *    - 页面缩放与智能自适应 (自适应宽度 / 50%~200% 多档无损缩放)
 *    - 更多操作菜单 (...)：系统外部浏览器打开、强制刷新、调试诊断
 * 4. 极致渲染与性能体验：
 *    - Chrome 经典青蓝渐变加载进度条
 *    - rAF 垂直同步位图流与双向背压控制
 *    - 停顿后 1:1 无损静帧顶掉 JPEG 振铃伪影
 *    - 原生平滑滚轮与鼠标轨迹聚合
 *    - 完整 Edge/Chrome 键盘快捷键映射
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useInRouterContext } from 'react-router-dom';
import { DS_Z } from '@/design-system/tokens/layers';
import { Button, Dropdown, Input, Popover, Spin, Tooltip, message, type MenuProps } from 'antd';
import {
  ArrowLeftOutlined,
  ArrowRightOutlined,
  ReloadOutlined,
  CloseOutlined,
  HomeOutlined,
  StarFilled,
  StarOutlined,
  LockOutlined,
  GlobalOutlined,
  BookOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  ZoomInOutlined,
  SearchOutlined,
  CameraOutlined,
  HistoryOutlined,
  EllipsisOutlined,
  CopyOutlined,
  ExportOutlined,
  ExclamationCircleOutlined,
  RadarChartOutlined,
  KeyOutlined,
  TranslationOutlined,
} from '@ant-design/icons';
import {
  webBrowserApi,
  browserStreamUrl,
  browserErrorText,
  toBrowserPageState,
  FRAME_HEADER_BYTES,
  type BrowserPageState,
  type BrowserProbeResult,
  type StreamInputEvent,
} from '@/api/webBrowser';
import {
  BROWSER_BOOKMARKS_CHANGED_EVENT,
  BROWSER_ENGINE_RESTARTED_EVENT,
  BROWSER_NAVIGATE_EVENT,
  dispatchBookmarksChanged,
  readBookmarks,
  writeBookmarks,
  recordHistory,
  updateActiveBrowserPage,
  type BrowserBookmarkItem,
  type BrowserNavigateDetail,
} from './browserEvents';
import NewTabInstant from './NewTabInstant';
import { clearSavedBrowserTabUrl, saveBrowserTabUrl } from './shellNewTab';
import FindInPageBar from './FindInPageBar';
import ReaderModeView from './ReaderModeView';
import WebCaptureModal from './WebCaptureModal';
import SelectionLorebookBar from './SelectionLorebookBar';
import NovelDeconstructModal from './NovelDeconstructModal';
import SecurityInfoPopover from './SecurityInfoPopover';
import HistoryPopover from './HistoryPopover';
import AccountVaultPopover from './AccountVaultPopover';
import {
  autofillPageLoginForm,
  consumePendingPageCredential,
  detectPageLoginForm,
  extractOrigin,
  installPageCredentialWatcher,
  listVaultCredentials,
  saveVaultCredential,
} from './credentialAutofill';
import OmniboxSuggestions from './OmniboxSuggestions';
import { ExtensionToolbarButtons } from './extensions/ExtensionToolbarButtons';
import { openUrlInSystemBrowser } from './openInSystemBrowser';
import ElectronWebview, { type WebviewController } from './ElectronWebview';
import { PageCrumbBar } from '@/components/layout/WorkbenchToolbar';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { isElectronShell } from './shellBridge';
import { progressPercent, useLoadingProgress } from './loadingProgress';
import { readDefaultEngineId, readSearchEngines, resolveNavigationInput } from './searchEngines';
import {
  BROWSER_TIP_ADDRESS,
  BROWSER_TIP_BACK,
  BROWSER_TIP_BOOKMARK,
  BROWSER_TIP_BOOKMARK_LIST,
  BROWSER_TIP_CAPTURE,
  BROWSER_TIP_DECONSTRUCT,
  BROWSER_TIP_CLEAR_ADDRESS,
  BROWSER_TIP_COPY_URL,
  BROWSER_TIP_DELETE_BOOKMARK,
  BROWSER_TIP_EXIT_FULLSCREEN,
  BROWSER_TIP_FIND,
  BROWSER_TIP_FORWARD,
  BROWSER_TIP_FULLSCREEN,
  BROWSER_TIP_GO,
  BROWSER_TIP_HISTORY,
  BROWSER_TIP_HOME,
  BROWSER_TIP_MORE,
  BROWSER_TIP_OPEN_EXTERNAL,
  BROWSER_TIP_READER,
  BROWSER_TIP_RELOAD,
  BROWSER_TIP_RESPONSIVE,
  BROWSER_TIP_STOP,
  BROWSER_TIP_TRANSLATE,
  BROWSER_TIP_TRANSLATE_BILINGUAL,
  BROWSER_TIP_TRANSLATE_REPLACE,
  BROWSER_TIP_TRANSLATE_RESTORE,
  BROWSER_TIP_UNBOOKMARK,
  BROWSER_TOOLBAR_NAME,
  browserTip,
  browserZoomTip,
} from '@/design-system/copy/plainCopy';
import { subscribeBrowserShortcuts } from './browserShortcuts';
import {
  buildApplyTranslationsScript,
  buildCollectTranslatableNodesScript,
  buildRestoreTranslationsScript,
  type PageTranslateMode,
  type TranslatableDomItem,
  type TranslatedDomItem,
} from './pageTranslator';

/** 把点击坐标从显示尺寸换算成浏览器视口尺寸（截图可能是缩放过的） */
function scalePoint(
  clientX: number,
  clientY: number,
  rect: DOMRect,
  vp: { w: number; h: number },
): { x: number; y: number } {
  const scaleX = rect.width > 0 ? vp.w / rect.width : 1;
  const scaleY = rect.height > 0 ? vp.h / rect.height : 1;
  return {
    x: Math.round((clientX - rect.left) * scaleX),
    y: Math.round((clientY - rect.top) * scaleY),
  };
}

/** 常见桌面网页排版安全基准宽度（例如 B站、知乎、各大 PC 站的最小响应式网格断点） */
/**
 * 页面标题归一（T-341）：Chromium 对空白页给的 getTitle() 是字符串 "about:blank"，
 * 原样当标题用，标签条上就真写着 about:blank —— 用户看到的是「新标签没有起始页」。
 * 空白页 / 标题恰好等于网址 一律视为「没有标题」，交给上层回落到「新标签页」。
 */
function meaningfulTitle(title: string, url: string): string {
  const t = (title || '').trim();
  if (!t) return '';
  if (t === 'about:blank' || t.startsWith('about:')) return '';
  const u = (url || '').trim().replace(/\/+$/, '');
  if (u && t.replace(/\/+$/, '') === u) return '';
  return t;
}

const DESKTOP_SAFE_WIDTH = 1080;

function calcTargetViewport(
  clientWidth: number,
  clientHeight: number,
  mode: 'auto' | number,
): { w: number; h: number } | null {
  if (clientWidth < 10 || clientHeight < 10) return null;
  if (mode === 'auto') {
    if (clientWidth < DESKTOP_SAFE_WIDTH) {
      const scale = clientWidth / DESKTOP_SAFE_WIDTH;
      const targetW = DESKTOP_SAFE_WIDTH;
      const targetH = Math.max(240, Math.round(clientHeight / scale));
      return { w: targetW, h: targetH };
    }
    return { w: clientWidth, h: clientHeight };
  }
  const scale = typeof mode === 'number' && mode > 0 ? mode : 1.0;
  const targetW = Math.max(320, Math.round(clientWidth / scale));
  const targetH = Math.max(240, Math.round(clientHeight / scale));
  return { w: targetW, h: targetH };
}

export interface BrowserEngineProps {
  /** 标签页 id（与 EditorTab.key 同值） */
  sessionId: string;
  /** 初始网址（可空） */
  initialUrl?: string;
  /** 页面标题变化回调（标签行用，Chrome 语义：标签名跟着网页标题走） */
  onTitleChange?: (title: string) => void;
}

export default function BrowserEngine({ sessionId, initialUrl = '', onTitleChange }: BrowserEngineProps) {
  /**
   * 两套渲染内核，二选一：
   *   - 桌面壳（Electron）→ <webview>，页面由 Chromium 自己画（真浏览器语义）
   *   - 系统浏览器里打开 → 原来的后端 canvas 屏幕流，行为一字未改（降级不删）
   * 壳标记是 preload 在页面脚本之前注入的常量，不会在生命周期里变，所以用普通常量。
   */
  const shellMode = isElectronShell();
  // 独立浏览器测试/悬浮预览可能不挂 Router；此时不能渲染依赖 useLocation 的面包屑宿主。
  const inRouter = useInRouterContext();
  const webviewCtl = useRef<WebviewController | null>(null);

  const [state, setState] = useState<BrowserPageState | null>(null);
  const [address, setAddress] = useState(initialUrl);
  /* C-06：空白新标签先只显示起始页，不急着连后端浏览器引擎——
     原先一开「+」就 create 会话，引擎起不来时起始页被「无法启动」错误页盖掉，
     用户以为新标签内容还是书架/坏了。第一次真正导航时才启动引擎。 */
  const [engineStarted, setEngineStarted] = useState(
    Boolean(initialUrl && !initialUrl.startsWith('about:')),
  );
  const pendingUrlRef = useRef('');
  const [connecting, setConnecting] = useState(
    Boolean(initialUrl && !initialUrl.startsWith('about:')),
  );
  const [fatal, setFatal] = useState<string | null>(null);
  const [bookmarked, setBookmarked] = useState(false);
  const [viewport, setViewport] = useState({ w: 0, h: 0 });
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isNavigating, setIsNavigating] = useState(false);
  /**
   * 第几次导航（T-448）。进度条与它绑定：同一个 tab 连续导航时 seq 一变，
   * 进度立刻归零 —— 否则新一次加载会接着上一次的残值，看起来「从一半开始」。
   */
  const [navSeq, setNavSeq] = useState(0);

  /** 页面缩放/自适应模式：'auto' 表示智能自适应窗口宽度，或具体数值比例 */
  const [zoomMode, setZoomMode] = useState<'auto' | number>('auto');
  const zoomModeRef = useRef(zoomMode);
  zoomModeRef.current = zoomMode;

  /** 记录用户是否主动回到了主页 */
  const [hasNavigatedHome, setHasNavigatedHome] = useState(false);
  /**
   * 本标签是否**真的打开过网页**（拿到过非空白地址）。
   *
   * 起始页只在「新标签还没访问过任何页面」和「用户点了主页」两种情况下出现。
   * 之前只看 state 是否空白，而 webview 在 dom-ready 前、崩溃/中止时读不到 URL，
   * 会推一次空状态 —— 正在看的网页就被起始页盖回去，这正是「经常自动返回初始页」。
   */
  const hasRealUrlRef = useRef(Boolean(initialUrl && !initialUrl.startsWith('about:')));
  /** 手动「重试」的计数器 */
  const [reconnectNonce, setReconnectNonce] = useState(0);

  // 辅助功能状态（查找栏、沉浸式阅读器、截屏捕获、联想下拉）
  const [findOpen, setFindOpen] = useState(false);
  // 浏览器画布右键菜单：与 AI 消息菜单、编辑器菜单分离，不再把网页 contextmenu 当唯一行为。
  const [pageMenu, setPageMenu] = useState<{ x: number; y: number } | null>(null);
  const [readerOpen, setReaderOpen] = useState(false);
  const [captureOpen, setCaptureOpen] = useState(false);
  const [saveCredPrompt, setSaveCredPrompt] = useState<{
    origin: string;
    siteName: string;
    username: string;
    password: string;
  } | null>(null);
  const dismissedCredKeyRef = useRef<string>('');
  const autoFilledOriginRef = useRef<string>('');

  // 桌面端内置浏览器：页面加载完成后自动挂载登录表单监听、匹配已保存账号自动填充、或提示保存新密码
  useEffect(() => {
    if (!shellMode) return;
    const currentUrl = state?.url || '';
    const origin = extractOrigin(currentUrl);
    if (!origin || state?.loading) return;
    let cancelled = false;
    const runCheck = async () => {
      const ctrl = webviewCtl.current;
      if (!ctrl || cancelled) return;
      await installPageCredentialWatcher(ctrl);

      // 1. 优先消费用户刚输入/提交的新账号密码（兼容 SPA 弹窗与登录后跳转）
      const pending = await consumePendingPageCredential(ctrl);
      if (!cancelled && pending && pending.username && pending.password) {
        const targetOrigin = extractOrigin(pending.origin) || origin;
        const savedForTarget = await listVaultCredentials(targetOrigin);
        const alreadySaved = savedForTarget.find(
          (s) => s.username === pending.username && s.password === pending.password,
        );
        const promptKey = `${targetOrigin}|${pending.username}|${pending.password.length}`;
        if (!alreadySaved && dismissedCredKeyRef.current !== promptKey) {
          setSaveCredPrompt({
            origin: targetOrigin,
            siteName: pending.siteName || state?.title || targetOrigin,
            username: pending.username,
            password: pending.password,
          });
        }
        return;
      }

      // 2. 检测页面内登录框：若有已保存账号且密码框为空，直接自动填充
      const detected = await detectPageLoginForm(ctrl);
      if (cancelled || !detected) return;
      const saved = await listVaultCredentials(origin);

      if (
        detected.hasPasswordField &&
        saved.length > 0 &&
        !detected.password &&
        autoFilledOriginRef.current !== `${origin}|${currentUrl}`
      ) {
        autoFilledOriginRef.current = `${origin}|${currentUrl}`;
        const primary = saved[0];
        const res = await autofillPageLoginForm(ctrl, primary.username, primary.password);
        if (res.ok && !cancelled) {
          message.success(`已自动填充账号：${primary.username}`);
        }
      }
    };

    const timer = window.setTimeout(() => {
      void runCheck();
    }, 550);
    const poll = window.setInterval(() => {
      if (!document.hidden) {
        void runCheck();
      }
    }, 1500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      window.clearInterval(poll);
    };
  }, [shellMode, state?.url, state?.loading, state?.title]);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [deconstructModalOpen, setDeconstructModalOpen] = useState(false);
  const [pageTranslateState, setPageTranslateState] = useState<'idle' | 'loading' | 'translated'>('idle');
  const [pageTranslateMode, setPageTranslateMode] = useState<PageTranslateMode>('replace');
  const pageTranslationsCacheRef = useRef<TranslatedDomItem[]>([]);
  const [selectionBar, setSelectionBar] = useState<{
    open: boolean;
    text: string;
    position: { x: number; y: number };
  }>({
    open: false,
    text: '',
    position: { x: 0, y: 0 },
  });

  const isNovelSite = React.useMemo(() => {
    const u = (state?.url || address || '').toLowerCase();
    return (
      u.includes('fanqie.com') ||
      u.includes('fqnovel.com') ||
      u.includes('qidian.com') ||
      u.includes('faloo.com') ||
      u.includes('zongheng.com') ||
      u.includes('jjwxc.net')
    );
  }, [state?.url, address]);

  const addressInputRef = useRef<any>(null);
  /** 地址栏容器：联想下拉传送到 body 后靠它的矩形定位（见 OmniboxSuggestions） */
  const addressWrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const vpRef = useRef(viewport);
  vpRef.current = viewport;
  const isComposingRef = useRef(false);
  const fatalRef = useRef(false);
  const kickIdleRef = useRef<() => void>(() => undefined);
  const isNavigatingRef = useRef(false);
  /** 记一次「新导航开始」：进度条由此归零，Web 模式与桌面壳同一口径 */
  const bumpNav = useCallback(() => setNavSeq((n) => n + 1), []);
  const canvasRectRef = useRef<DOMRect | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  /* ---------- 书签管理 ---------- */
  const toggleBookmark = useCallback(() => {
    const url = state?.url;
    if (!url) return;
    const list = readBookmarks();
    const i = list.findIndex((b) => b.url === url);
    if (i >= 0) {
      list.splice(i, 1);
    } else {
      list.push({ url, title: state?.title || '', createdAt: Date.now() });
    }
    if (!writeBookmarks(list)) {
      message.warning('书签保存失败（本地存储写入失败）');
    }
    setBookmarked(i < 0);
    dispatchBookmarksChanged();
    message.success(i < 0 ? '已收藏此网址' : '已取消收藏');
  }, [state?.url, state?.title]);

  useEffect(() => {
    if (state?.url) {
      setBookmarked(readBookmarks().some((b) => b.url === state.url));
    }
    if (state?.url || state?.title) {
      updateActiveBrowserPage({
        sessionId,
        url: state?.url || '',
        title: state?.title || '',
      });
    }
  }, [sessionId, state?.url, state?.title]);

  const [bookmarkList, setBookmarkList] = useState<BrowserBookmarkItem[]>(() => readBookmarks());
  const [bookmarksOpen, setBookmarksOpen] = useState(false);

  useEffect(() => {
    const refresh = () => setBookmarkList(readBookmarks());
    window.addEventListener(BROWSER_BOOKMARKS_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.removeEventListener(BROWSER_BOOKMARKS_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  /**
   * <webview> 的状态 → 地址栏 / 标题 / 前进后退可用状态。
   * Chrome 语义：标签名跟着网页标题走（onTitleChange），地址栏跟着导航走，
   * 用户正在地址栏打字时不抢（否则打字打到一半被网址覆盖）。
   */
  const handleWebviewState = useCallback(
    (next: BrowserPageState) => {
      // state 里的标题也要归一：起始页的显示条件读的就是 state.title，
      // 把 "about:blank" 原样存进去，起始页会被判成「有标题」而不渲染
      setState({ ...next, title: meaningfulTitle(next.title, next.url) });
      setConnecting(false);
      if (!next.loading) {
        isNavigatingRef.current = false;
        setIsNavigating(false);
      }
      const blank = !next.url || next.url === 'about:blank' || next.url.startsWith('about:');
      if (!blank) {
        hasRealUrlRef.current = true;
        saveBrowserTabUrl(sessionId, next.url);
        if (!next.loading) recordHistory(next.url, next.title);
      }
      setAddress((cur) =>
        document.activeElement === addressInputRef.current?.input ? cur : blank ? '' : next.url,
      );
      // 空白页没有标题可用：Chromium 的 getTitle() 会回 "about:blank"，不能当标签名
      const label = blank
        ? '新标签页'
        : meaningfulTitle(next.title, next.url) || next.url || '新标签页';
      if (onTitleChange) onTitleChange(label);
    },
    [onTitleChange, sessionId],
  );

  const navigateTo = useCallback(
    async (url: string) => {
      saveBrowserTabUrl(sessionId, url);
      bumpNav();
      isNavigatingRef.current = true;
      setIsNavigating(true);
      setHasNavigatedHome(false);
      setAddress(url);
      setSuggestionsOpen(false);
      if (shellMode) {
        webviewCtl.current?.loadURL(url);
        return;
      }
      if (!engineStarted) {
        /* 首次导航：把目标地址交给连接 effect 的 create，引擎起来即达 */
        pendingUrlRef.current = url;
        setEngineStarted(true);
        setConnecting(true);
        return;
      }
      try {
        const res: any = await webBrowserApi.navigate(sessionId, url);
        setState(toBrowserPageState(res?.data ?? res));
      } catch (e) {
        message.error(browserErrorText(e));
      } finally {
        isNavigatingRef.current = false;
        setIsNavigating(false);
      }
    },
    [bumpNav, sessionId, shellMode, engineStarted],
  );

  const removeBookmark = useCallback((url: string) => {
    const next = readBookmarks().filter((u) => u.url !== url);
    if (writeBookmarks(next)) {
      setBookmarkList(next);
      dispatchBookmarksChanged();
    }
  }, []);

  /* ---------- 屏幕流连接（仅 web 模式；桌面壳里由 Chromium 自己渲染） ---------- */
  useEffect(() => {
    if (shellMode || !engineStarted) return;
    let disposed = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let ws: WebSocket | null = null;

    let frameBusy = false;
    let pendingBlob: Blob | null = null;
    let pendingW = 0;
    let pendingH = 0;
    let renderRaf = 0;
    let nextBmpToRender: { bmp: ImageBitmap; w: number; h: number } | null = null;

    const commitRender = () => {
      renderRaf = 0;
      if (!nextBmpToRender) return;
      const { bmp, w, h } = nextBmpToRender;
      nextBmpToRender = null;
      const canvas = canvasRef.current;
      if (canvas) {
        if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
          canvas.width = bmp.width;
          canvas.height = bmp.height;
        }
        const ctx = canvas.getContext('2d', { alpha: false });
        if (ctx) ctx.drawImage(bmp, 0, 0);
        if (canvas.dataset.frame !== `${bmp.width}x${bmp.height}`) {
          canvas.dataset.frame = `${bmp.width}x${bmp.height}`;
        }
        if (canvas.dataset.vp !== `${w || 0}x${h || 0}`) {
          canvas.dataset.vp = `${w || 0}x${h || 0}`;
        }
      }
      bmp.close();
    };

    const drawFrame = (blob: Blob, w: number, h: number) => {
      frameBusy = true;
      const release = () => {
        frameBusy = false;
        if (pendingBlob) {
          const b = pendingBlob;
          const pw = pendingW;
          const ph = pendingH;
          pendingBlob = null;
          drawFrame(b, pw, ph);
        }
      };
      createImageBitmap(blob)
        .then((bmp) => {
          if (nextBmpToRender) {
            nextBmpToRender.bmp.close();
          }
          nextBmpToRender = { bmp, w, h };
          if (!renderRaf) {
            renderRaf = requestAnimationFrame(commitRender);
          }
          release();
        })
        .catch(release);
    };

    let stillTimer: ReturnType<typeof setTimeout> | null = null;
    let frameEpoch = 0;
    let stillInFlight = false;
    const STILL_IDLE_MS = 1500;

    const fetchStill = async () => {
      if (stillInFlight || stateRef.current?.loading || isNavigatingRef.current) return;
      stillInFlight = true;
      const epoch = frameEpoch;
      try {
        const res: any = await webBrowserApi.still(sessionId);
        if (!disposed && epoch === frameEpoch && res instanceof Blob && res.size > 0) {
          drawFrame(res, vpRef.current.w, vpRef.current.h);
        }
      } catch {
        /* 静帧失败保留 JPEG 流即可 */
      } finally {
        stillInFlight = false;
      }
    };

    const kickIdle = () => {
      if (stillTimer) clearTimeout(stillTimer);
      stillTimer = setTimeout(fetchStill, STILL_IDLE_MS);
    };
    kickIdleRef.current = kickIdle;

    fatalRef.current = false;
    setFatal(null);
    setConnecting(true);

    const connect = async () => {
      setConnecting(true);
      try {
        const el0 = containerRef.current;
        const w0 = el0 ? Math.round(el0.clientWidth) : 0;
        const h0 = el0 ? Math.round(el0.clientHeight) : 0;
        const vp0 = calcTargetViewport(w0, h0, zoomModeRef.current);
        await webBrowserApi.create(sessionId, pendingUrlRef.current || initialUrl, vp0?.w ?? w0, vp0?.h ?? h0);
        if (disposed) return;

        ws = new WebSocket(browserStreamUrl(sessionId));
        ws.binaryType = 'arraybuffer';
        wsRef.current = ws;

        ws.onmessage = (ev) => {
          if (ev.data instanceof ArrayBuffer) {
            const buf = ev.data;
            if (buf.byteLength <= FRAME_HEADER_BYTES) return;
            const dv = new DataView(buf);
            const w = dv.getUint32(0);
            const h = dv.getUint32(4);
            if (w && h) {
              setViewport((cur) => (cur.w === w && cur.h === h ? cur : { w, h }));
            }
            const blob = new Blob([new Uint8Array(buf, FRAME_HEADER_BYTES)], {
              type: 'image/jpeg',
            });
            if (frameBusy) {
              pendingBlob = blob;
              pendingW = w;
              pendingH = h;
            } else {
              drawFrame(blob, w, h);
            }
            frameEpoch++;
            kickIdle();
            return;
          }
          let msg: any;
          try {
            msg = JSON.parse(ev.data);
          } catch (e) {
            console.error('[WebBrowser] 解析 WS 文本消息失败:', e);
            return;
          }
          if (msg.t === 'state') {
            const next = toBrowserPageState(msg);
            setState(next);
            if (!next.loading && next.url && next.url !== 'about:blank' && !next.url.startsWith('about:')) {
              hasRealUrlRef.current = true;
              isNavigatingRef.current = false;
              setIsNavigating(false);
              recordHistory(next.url, next.title);
            }
            const isBlank = !next.url || next.url === 'about:blank';
            setAddress((cur) =>
              document.activeElement === addressInputRef.current?.input
                ? cur
                : isBlank
                ? (isNavigatingRef.current ? cur : '')
                : next.url,
            );
            setConnecting(false);
            const label = isBlank
              ? '新标签页'
              : meaningfulTitle(next.title, next.url) || next.url || '新标签页';
            if (onTitleChange) onTitleChange(label);
          } else if (msg.t === 'error') {
            fatalRef.current = true;
            setFatal(msg.message);
            setConnecting(false);
          }
        };

        ws.onopen = () => {
          setConnecting(true);
          const el = containerRef.current;
          const w = el ? Math.round(el.clientWidth) : 0;
          const h = el ? Math.round(el.clientHeight) : 0;
          const vp = calcTargetViewport(w, h, zoomModeRef.current);
          if (ws && ws.readyState === WebSocket.OPEN && vp) {
            ws.send(JSON.stringify({ type: 'move_resize', width: vp.w, height: vp.h }));
          }
        };

        ws.onerror = () => {};

        ws.onclose = () => {
          setConnecting(false);
          if (disposed || fatalRef.current) return;
          retryTimer = setTimeout(connect, 1500);
        };
      } catch (e) {
        if (!disposed) {
          fatalRef.current = true;
          setFatal(browserErrorText(e));
          setConnecting(false);
        }
      }
    };

    void connect();

    return () => {
      disposed = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (stillTimer) clearTimeout(stillTimer);
      if (renderRaf) cancelAnimationFrame(renderRaf);
      if (nextBmpToRender) {
        nextBmpToRender.bmp.close();
        nextBmpToRender = null;
      }
      kickIdleRef.current = () => undefined;
      try {
        ws?.close();
      } catch {
        /* 忽略 */
      }
      wsRef.current = null;
      // 仅当用户在标签条真正关闭该标签页时才释放后端浏览器会话；若仅临时切标签查看正文则保留会话
      const isTabStillOpen = useEditorTabsStore.getState().tabs.some((t) => t.id === sessionId || t.key === sessionId);
      if (!isTabStillOpen) {
        void webBrowserApi.close(sessionId).catch(() => undefined);
      }
    };
  }, [sessionId, initialUrl, onTitleChange, reconnectNonce, shellMode, engineStarted]);

  useEffect(() => {
    const onRestarted = () => setReconnectNonce((n) => n + 1);
    window.addEventListener(BROWSER_ENGINE_RESTARTED_EVENT, onRestarted);
    return () => window.removeEventListener(BROWSER_ENGINE_RESTARTED_EVENT, onRestarted);
  }, []);

  /* ---------- 输入回传 ---------- */
  const send = useCallback((ev: StreamInputEvent) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(ev));
      kickIdleRef.current();
    }
  }, []);

  useEffect(() => {
    const onNavigate = (e: Event) => {
      const detail = (e as CustomEvent<BrowserNavigateDetail>).detail;
      if (!detail || detail.sessionId !== sessionId || !detail.url) return;
      void navigateTo(detail.url);
    };
    window.addEventListener(BROWSER_NAVIGATE_EVENT, onNavigate);
    return () => window.removeEventListener(BROWSER_NAVIGATE_EVENT, onNavigate);
  }, [sessionId, navigateTo]);

  const toBrowserPoint = useCallback((clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    const vp = vpRef.current;
    if (!canvas || !vp.w || !vp.h) return null;
    let rect = canvasRectRef.current;
    if (!rect) {
      rect = canvas.getBoundingClientRect();
      canvasRectRef.current = rect;
    }
    return scalePoint(clientX, clientY, rect, vp);
  }, []);

  const handleMouseEnter = useCallback(() => {
    if (canvasRef.current) {
      canvasRectRef.current = canvasRef.current.getBoundingClientRect();
    }
  }, []);

  const moveRaf = useRef(0);
  const lastMove = useRef<{ x: number; y: number } | null>(null);
  const wheelRaf = useRef(0);
  const wheelAcc = useRef({ dx: 0, dy: 0 });
  const wheelPoint = useRef<{ x: number; y: number } | null>(null);

  const flushMove = useCallback(
    (p: { x: number; y: number }) => {
      if (moveRaf.current) {
        cancelAnimationFrame(moveRaf.current);
        moveRaf.current = 0;
      }
      lastMove.current = null;
      send({ type: 'move', x: p.x, y: p.y });
    },
    [send],
  );

  const lastMoveTimeRef = useRef(0);
  const handleMouseMove = useCallback(
    (e: React.MouseEvent<HTMLCanvasElement>) => {
      // rAF 已是每帧最多一次，无需额外时间节流（25ms 导致每隔一帧才发 move，感觉迟钝）
      lastMoveTimeRef.current = performance.now();
      const p = toBrowserPoint(e.clientX, e.clientY);
      if (!p) return;
      lastMove.current = p;
      if (moveRaf.current) return;
      moveRaf.current = requestAnimationFrame(() => {
        moveRaf.current = 0;
        const q = lastMove.current;
        if (q) send({ type: 'move', x: q.x, y: q.y });
      });
    },
    [send, toBrowserPoint]
  );

  const handleMouseDown = useCallback(
    (e: React.MouseEvent<HTMLCanvasElement>) => {
      if (e.button !== 0) return;
      const p = toBrowserPoint(e.clientX, e.clientY);
      if (!p) return;
      e.preventDefault();
      flushMove(p);
      send({ type: 'down' });
    },
    [flushMove, send, toBrowserPoint]
  );

  const handleMouseUp = useCallback(
    (e: React.MouseEvent<HTMLCanvasElement>) => {
      if (e.button !== 0) return;
      const p = toBrowserPoint(e.clientX, e.clientY);
      if (p) flushMove(p);
      send({ type: 'up' });
      const clientX = e.clientX;
      const clientY = e.clientY;
      setTimeout(async () => {
        try {
          const res: any = await webBrowserApi.getSelection(sessionId);
          const selText = res?.data?.data?.text ?? res?.data?.text ?? res?.text;
          if (selText && selText.trim().length >= 2) {
            setSelectionBar({
              open: true,
              text: selText.trim(),
              position: { x: clientX, y: clientY },
            });
          }
        } catch {
          // ignore
        }
      }, 120);
    },
    [flushMove, send, sessionId, toBrowserPoint]
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const onNativeWheel = (e: WheelEvent) => {
      e.preventDefault();
      e.stopPropagation();

      // 支持 Ctrl + 鼠标滚轮平滑缩放
      if (e.ctrlKey || e.metaKey) {
        if (e.deltaY === 0) return;
        setZoomMode((cur) => {
          let currentVal = typeof cur === 'number' ? cur : 1.0;
          if (cur === 'auto') {
            const el = containerRef.current;
            if (el && el.clientWidth < DESKTOP_SAFE_WIDTH) {
              currentVal = Math.round((el.clientWidth / DESKTOP_SAFE_WIDTH) * 10) / 10;
            } else {
              currentVal = 1.0;
            }
          }
          const step = e.deltaY < 0 ? 0.1 : -0.1;
          const nextVal = Math.min(2.5, Math.max(0.4, Math.round((currentVal + step) * 10) / 10));
          return nextVal;
        });
        return;
      }

      let dx = e.deltaX;
      let dy = e.deltaY;
      if (e.shiftKey && !dx && dy) {
        dx = dy;
        dy = 0;
      }
      if (e.deltaMode === 1) {
        dx *= 33;
        dy *= 33;
      } else if (e.deltaMode === 2) {
        dx *= 400;
        dy *= 400;
      }
      wheelAcc.current.dx += dx;
      wheelAcc.current.dy += dy;
      const p = toBrowserPoint(e.clientX, e.clientY);
      if (p) wheelPoint.current = p;
      if (wheelRaf.current) return;
      wheelRaf.current = requestAnimationFrame(() => {
        wheelRaf.current = 0;
        const { dx: adx, dy: ady } = wheelAcc.current;
        wheelAcc.current = { dx: 0, dy: 0 };
        if (!adx && !ady) return;
        const pt = wheelPoint.current;
        send({ type: 'wheel', dx: adx, dy: ady, x: pt?.x, y: pt?.y });
      });
    };

    canvas.addEventListener('wheel', onNativeWheel, { passive: false });
    return () => {
      canvas.removeEventListener('wheel', onNativeWheel);
    };
  }, [send, toBrowserPoint]);

  useEffect(
    () => () => {
      if (moveRaf.current) cancelAnimationFrame(moveRaf.current);
      if (wheelRaf.current) cancelAnimationFrame(wheelRaf.current);
    },
    [],
  );

  /* 键盘输入 */
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;

      if (e.ctrlKey || e.metaKey) {
        const k = e.key;
        if (k === '=' || k === '+') {
          e.preventDefault();
          setZoomMode((cur) => {
            const num = cur === 'auto' ? 1.0 : cur;
            return Math.min(2, Math.round((num + 0.1) * 10) / 10);
          });
          return;
        }
        if (k === '-') {
          e.preventDefault();
          setZoomMode((cur) => {
            const num = cur === 'auto' ? 1.0 : cur;
            return Math.max(0.5, Math.round((num - 0.1) * 10) / 10);
          });
          return;
        }
        if (k === '0') {
          e.preventDefault();
          setZoomMode('auto');
          return;
        }

        const lk = k.toLowerCase();
        if (['c', 'v', 'a', 'x', 'z', 'y'].includes(lk)) {
          if (lk === 'v' && navigator.clipboard && navigator.clipboard.readText) {
            navigator.clipboard
              .readText()
              .then((text) => {
                if (text) {
                  send({ type: 'type', text });
                } else {
                  send({ type: 'key', key: 'Control+v' });
                }
              })
              .catch(() => {
                send({ type: 'key', key: 'Control+v' });
              });
            e.preventDefault();
            return;
          }
          send({ type: 'key', key: `Control+${lk}` });
          return;
        }
        return;
      }

      const KEYMAP: Record<string, string> = {
        Enter: 'Enter',
        Backspace: 'Backspace',
        Tab: 'Tab',
        Escape: 'Escape',
        ArrowUp: 'ArrowUp',
        ArrowDown: 'ArrowDown',
        ArrowLeft: 'ArrowLeft',
        ArrowRight: 'ArrowRight',
        Home: 'Home',
        End: 'End',
        PageUp: 'PageUp',
        PageDown: 'PageDown',
        Delete: 'Delete',
      };
      const key = KEYMAP[e.key];
      if (key) {
        e.preventDefault();
        send({ type: 'key', key });
      }
    },
    [send],
  );

  const handleKeyPress = useCallback(
    (e: React.KeyboardEvent) => {
      if (isComposingRef.current) return;
      if (e.key.length === 1) {
        send({ type: 'type', text: e.key });
      }
    },
    [send],
  );

  const handleCompositionStart = useCallback(() => {
    isComposingRef.current = true;
  }, []);

  const handleCompositionEnd = useCallback(
    (e: React.CompositionEvent) => {
      isComposingRef.current = false;
      if (e.data) {
        send({ type: 'type', text: e.data });
      }
    },
    [send],
  );

  const handleContextMenu = useCallback(
    (e: React.MouseEvent<HTMLCanvasElement>) => {
      e.preventDefault();
      const p = toBrowserPoint(e.clientX, e.clientY);
      if (p) flushMove(p);
      setPageMenu({
        x: Math.min(e.clientX, window.innerWidth - 220),
        y: Math.min(e.clientY, window.innerHeight - 260),
      });
    },
    [flushMove, toBrowserPoint],
  );

  const sendPageContextMenu = useCallback(() => {
    if (!pageMenu) return;
    const p = toBrowserPoint(pageMenu.x, pageMenu.y);
    if (p) send({ type: 'contextmenu', x: p.x, y: p.y });
    setPageMenu(null);
  }, [pageMenu, send, toBrowserPoint]);

  /* 视口自适应 */
  useEffect(() => {
    let raf = 0;
    const push = () => {
      canvasRectRef.current = null;
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const el = containerRef.current;
        if (!el) return;
        const w = Math.round(el.clientWidth);
        const h = Math.round(el.clientHeight);
        const vp = calcTargetViewport(w, h, zoomModeRef.current);
        if (!vp) return;
        send({ type: 'move_resize', width: vp.w, height: vp.h });
      });
    };

    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(push) : null;
    if (observer && containerRef.current) observer.observe(containerRef.current);
    window.addEventListener('resize', push);
    const timer = setTimeout(push, 300);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      observer?.disconnect();
      window.removeEventListener('resize', push);
      clearTimeout(timer);
    };
  }, [send]);

  useEffect(() => {
    if (shellMode) {
      // 桌面壳：缩放直接作用在 Chromium 视图上（'auto' 就是 100%，缩放不需要改视口）
      webviewCtl.current?.setZoom(zoomMode === 'auto' ? 1 : zoomMode);
      return;
    }
    const el = containerRef.current;
    if (!el) return;
    const w = Math.round(el.clientWidth);
    const h = Math.round(el.clientHeight);
    const vp = calcTargetViewport(w, h, zoomMode);
    if (!vp) return;
    send({ type: 'move_resize', width: vp.w, height: vp.h });
  }, [zoomMode, send, shellMode]);

  /* ---------- 地址栏动作与导航 ---------- */
  const navigateInput = useCallback(
    async (raw: string) => {
      const text = raw.trim();
      if (!text) return;

      /**
       * 地址栏和起始页搜索框共用**同一个解析函数**（searchEngines.ts）：
       * 像网址 → 直接开；不像 → 用当前默认引擎的 URL 模板搜。
       *
       * T-448 之前这里把「是不是网址」整段交给后端 probe，probe 失败就原样当网址
       * 打出去，于是中文搜索词变成一个不存在的域名 —— 用户看到的就是「搜不了」。
       * 现在搜索分支完全本地决策，任何引擎（包括用户自己加的）都走同一条路。
       */
      const resolved = resolveNavigationInput(text, readSearchEngines(), readDefaultEngineId());
      if (resolved.kind === 'none') return;

      bumpNav();
      isNavigatingRef.current = true;
      setIsNavigating(true);
      setHasNavigatedHome(false);
      setAddress(text);
      setSuggestionsOpen(false);

      if (shellMode) {
        const ctl = webviewCtl.current;
        if (!ctl) return;
        // 同一个网址再交一次：webview 不会重新加载，也不发事件，「正在加载」就会一直挂着。
        // 真浏览器里再按一次地址栏回车是「重新加载」，这里照做。
        if (ctl.getURL() === resolved.target) ctl.reload();
        else ctl.loadURL(resolved.target);
        return;
      }

      let target = resolved.target;
      if (resolved.kind === 'url') {
        // 网址分支仍问一句后端：它能补 https:// 之类的归一化；探不到就用本地拼好的
        let probe: BrowserProbeResult | null = null;
        try {
          const res: any = await webBrowserApi.probe(text);
          probe = (res?.data ?? res) ?? null;
        } catch {
          probe = null;
        }
        if (probe && probe.is_url === true && typeof probe.url === 'string' && probe.url) {
          target = probe.url;
        }
      }
      try {
        const res: any = await webBrowserApi.navigate(sessionId, target);
        setState(toBrowserPageState(res?.data ?? res));
      } catch (e) {
        message.error(browserErrorText(e));
      } finally {
        isNavigatingRef.current = false;
        setIsNavigating(false);
      }
    },
    [bumpNav, sessionId, shellMode],
  );

  const go = useCallback(() => {
    void navigateInput(address);
  }, [address, navigateInput]);

  const retry = useCallback(() => {
    fatalRef.current = false;
    setFatal(null);
    setReconnectNonce((n) => n + 1);
  }, []);

  const back = useCallback(async () => {
    bumpNav();
    if (shellMode) {
      webviewCtl.current?.goBack();
      return;
    }
    try {
      const res: any = await webBrowserApi.back(sessionId);
      setState(toBrowserPageState(res?.data ?? res));
    } catch (e) {
      message.error(browserErrorText(e));
    }
  }, [bumpNav, sessionId, shellMode]);

  const forward = useCallback(async () => {
    bumpNav();
    if (shellMode) {
      webviewCtl.current?.goForward();
      return;
    }
    try {
      const res: any = await webBrowserApi.forward(sessionId);
      setState(toBrowserPageState(res?.data ?? res));
    } catch (e) {
      message.error(browserErrorText(e));
    }
  }, [bumpNav, sessionId, shellMode]);

  const reload = useCallback(
    async (ignoreCache = false) => {
      bumpNav();
      if (shellMode) {
        webviewCtl.current?.reload(ignoreCache);
        return;
      }
      try {
        const res: any = await webBrowserApi.reload(sessionId, ignoreCache);
        setState(toBrowserPageState(res?.data ?? res));
      } catch (e) {
        message.error(browserErrorText(e));
      }
    },
    [bumpNav, sessionId, shellMode],
  );

  const stop = useCallback(async () => {
    isNavigatingRef.current = false;
    setIsNavigating(false);
    if (shellMode) {
      webviewCtl.current?.stop();
      return;
    }
    try {
      const res: any = await webBrowserApi.stop(sessionId);
      setState(toBrowserPageState(res?.data ?? res));
      message.info('已停止页面加载');
    } catch (e) {
      message.error(browserErrorText(e));
    }
  }, [sessionId, shellMode]);

  const goHome = useCallback(() => {
    clearSavedBrowserTabUrl(sessionId);
    isNavigatingRef.current = false;
    setIsNavigating(false);
    setHasNavigatedHome(true);
    setAddress('');
    setSuggestionsOpen(false);
    if (shellMode) {
      // about:blank 由 <webview> 自己加载，随后 page 事件把 state 推成空白页
      webviewCtl.current?.loadURL('about:blank');
      return;
    }
    void webBrowserApi
      .navigate(sessionId, 'about:blank')
      .then((res: any) => setState(toBrowserPageState(res?.data ?? res)))
      .catch((e) => message.error(browserErrorText(e)));
  }, [sessionId, shellMode]);

  const handleFind = useCallback(
    (query: string, backwards = false) => {
      if (!query.trim()) return;
      if (shellMode) {
        // 桌面壳：用 Chromium 自己的查找（会高亮、会滚动到命中处）
        webviewCtl.current?.findInPage(query.trim(), backwards);
        return;
      }
      const script = `window.find(${JSON.stringify(query.trim())}, false, ${backwards ? 'true' : 'false'}, true, false, true, false);`;
      send({ type: 'evaluate', script });
    },
    [send, shellMode],
  );

  const copyCurrentUrl = useCallback(() => {
    const cur = state?.url || address;
    if (!cur) return;
    navigator.clipboard
      .writeText(cur)
      .then(() => message.success('已复制网址'))
      .catch(() => message.error('复制网址失败'));
  }, [state?.url, address]);

  const [openingExternal, setOpeningExternal] = useState(false);
  const openInSystemBrowser = useCallback(async () => {
    const cur = state?.url || address;
    if (!cur || cur === 'about:blank' || cur.startsWith('about:')) {
      message.warning('先打开一个网页，才能用系统浏览器打开当前页');
      return;
    }
    if (openingExternal) return;
    setOpeningExternal(true);
    try {
      const result = await openUrlInSystemBrowser(cur);
      if (result.ok) message.success('已用系统默认浏览器打开当前页');
      else message.error(result.error);
    } finally {
      setOpeningExternal(false);
    }
  }, [state?.url, address, openingExternal]);

  /* 全局快捷键监听（对标 Chrome / Edge 核心按键） */
  useEffect(() => {
    const onGlobalKeyDown = (e: KeyboardEvent) => {
      const activeTag = (document.activeElement as HTMLElement)?.tagName;
      const isInputFocused = activeTag === 'INPUT' || activeTag === 'TEXTAREA';

      // Ctrl+L 或 Alt+D：聚焦地址栏并全选
      if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'l' || (e.altKey && e.key.toLowerCase() === 'd'))) {
        e.preventDefault();
        addressInputRef.current?.focus();
        addressInputRef.current?.select();
        return;
      }

      // Ctrl+F：打开网页内查找栏
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setFindOpen((v) => !v);
        return;
      }

      // Ctrl+Shift+S：网页捕获 (Web Capture) —— 走的是后端页面截图，桌面壳里没有这条通道
      if (!shellMode && (e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 's') {
        e.preventDefault();
        setCaptureOpen(true);
        return;
      }

      // Ctrl+D：收藏当前页面
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd' && !isInputFocused) {
        e.preventDefault();
        toggleBookmark();
        return;
      }

      // F5 刷新；Ctrl+F5 / Ctrl+Shift+R 强制刷新
      if (e.key === 'F5' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'r')) {
        e.preventDefault();
        const ignoreCache = e.shiftKey || (e.ctrlKey && e.key === 'F5');
        void reload(ignoreCache);
        return;
      }

      // Esc 键：优先退出查找栏或阅读模式，若加载中则停止加载
      if (e.key === 'Escape') {
        if (findOpen) {
          setFindOpen(false);
          return;
        }
        if (readerOpen) {
          setReaderOpen(false);
          return;
        }
        if (state?.loading) {
          void stop();
          return;
        }
      }
    };

    window.addEventListener('keydown', onGlobalKeyDown, true);
    return () => window.removeEventListener('keydown', onGlobalKeyDown, true);
  }, [findOpen, readerOpen, state?.loading, reload, stop, toggleBookmark, shellMode]);

  /**
   * 焦点在内嵌页面里时的快捷键（主进程截 → IPC → 这里）。
   *
   * 上面那个 window keydown 监听只在焦点于应用界面时有效：焦点进了 <webview>，
   * 键盘事件就归 guest 的 webContents，渲染层一个字都收不到。所以两条路都要有，
   * 而不是二选一 —— 这也是「和真浏览器一样」的最后一块。
   *
   * 只接 UI 类动作：导航类（F5 / Ctrl+R / Alt+←→）主进程直接在 guest 上做完了。
   */
  useEffect(
    () =>
      subscribeBrowserShortcuts({
        'focus-address': () => {
          addressInputRef.current?.focus();
          addressInputRef.current?.select();
        },
        find: () => setFindOpen(true),
      }),
    [],
  );

  const isBlank = !state?.url || state.url === 'about:blank' || state.url.startsWith('about:');
  const locked = /^https:/.test(state?.url || '');

  // 更多菜单项。阅读器 / 网页捕获都建立在后端那份页面副本上（取正文、截图），
  // 桌面壳里页面就在本地 Chromium 里，这两条没有通道 —— 按「能用的才展示」整块不渲染。
  const moreMenuItems: MenuProps['items'] = ([
    {
      key: 'find',
      icon: <SearchOutlined />,
      label: '在网页中查找 (Ctrl+F)',
      onClick: () => setFindOpen(true),
    },
    {
      key: 'reader',
      icon: <BookOutlined />,
      label: '沉浸式阅读器',
      disabled: isBlank,
      onClick: () => setReaderOpen(true),
    },
    {
      key: 'capture',
      icon: <CameraOutlined />,
      label: '网页捕获截图 (Ctrl+Shift+S)',
      disabled: isBlank,
      onClick: () => setCaptureOpen(true),
    },
    {
      type: 'divider',
    },
    {
      key: 'hard-reload',
      icon: <ReloadOutlined />,
      label: '强制重新加载 (Ctrl+F5)',
      onClick: () => reload(true),
    },
    {
      key: 'copy-url',
      icon: <CopyOutlined />,
      label: '复制网页链接',
      disabled: isBlank,
      onClick: copyCurrentUrl,
    },
  ] as NonNullable<MenuProps['items']>).filter((item) => {
    if (!shellMode) return true;
    const key = (item as { key?: string } | null)?.key;
    return key !== 'reader' && key !== 'capture';
  });

  const reloadContextMenuItems: MenuProps['items'] = [
    {
      key: 'normal-reload',
      label: '重新加载 (F5)',
      onClick: () => reload(false),
    },
    {
      key: 'hard-reload',
      label: '强制重新加载 (清除缓存 Ctrl+F5)',
      onClick: () => reload(true),
    },
  ];

  const isStateBlank = !state?.url || state.url === 'about:blank' || state.url.startsWith('about:');
  const isTitleBlank =
    !state?.title || state.title === '新标签页' || state.title === 'about:blank';
  const hasNoInitialUrl = !initialUrl || initialUrl === 'about:blank' || initialUrl.startsWith('about:');

  // 页面发生跳转或刷新时重置翻译状态
  useEffect(() => {
    setPageTranslateState('idle');
    pageTranslationsCacheRef.current = [];
  }, [navSeq, state?.url]);

  const applyTranslationsToDom = useCallback(
    async (items: TranslatedDomItem[], mode: PageTranslateMode) => {
      if (shellMode) {
        const ctrl = webviewCtl.current;
        if (!ctrl?.executeJavaScript) return 0;
        const count = await ctrl.executeJavaScript<number>(buildApplyTranslationsScript(items, mode));
        return Number(count) || 0;
      }
      const res: any = await webBrowserApi.domTranslate(sessionId, {
        action: 'apply',
        mode,
        items,
      });
      return Number(res?.data?.data?.applied ?? res?.data?.applied ?? 0);
    },
    [sessionId, shellMode],
  );

  const handleRestoreOriginalPage = useCallback(async () => {
    try {
      if (shellMode) {
        await webviewCtl.current?.executeJavaScript?.(buildRestoreTranslationsScript());
      } else {
        await webBrowserApi.domTranslate(sessionId, { action: 'restore' });
      }
      setPageTranslateState('idle');
      message.info('已恢复网页原文');
    } catch (err) {
      console.warn('restore page translation failed:', err);
      message.error('恢复原文失败，请稍后再试');
    }
  }, [sessionId, shellMode]);

  const handleTranslatePage = useCallback(
    async (targetMode?: PageTranslateMode) => {
      const activeMode = targetMode || pageTranslateMode;
      // 若当前页面已有缓存译文，直接按指定模式重绘 DOM，无需重复请求
      if (pageTranslationsCacheRef.current.length > 0) {
        try {
          await applyTranslationsToDom(pageTranslationsCacheRef.current, activeMode);
          setPageTranslateState('translated');
          return;
        } catch (err) {
          console.warn('apply cached translation failed:', err);
        }
      }

      setPageTranslateState('loading');
      try {
        let collected: TranslatableDomItem[] = [];
        if (shellMode) {
          const ctrl = webviewCtl.current;
          if (ctrl?.executeJavaScript) {
            const res = await ctrl.executeJavaScript<TranslatableDomItem[]>(
              buildCollectTranslatableNodesScript(60),
            );
            if (Array.isArray(res)) collected = res;
          }
        } else {
          const res: any = await webBrowserApi.domTranslate(sessionId, {
            action: 'collect',
            max_nodes: 60,
          });
          const list = res?.data?.data?.items ?? res?.data?.items;
          if (Array.isArray(list)) collected = list;
        }

        if (collected.length === 0) {
          setPageTranslateState('idle');
          message.info('当前页面未检测到需要翻译的外文内容');
          return;
        }

        const txRes: any = await webBrowserApi.translate(collected.map((it) => it.text));
        const translations: string[] =
          txRes?.data?.data?.translations ?? txRes?.data?.translations ?? [];

        const merged: TranslatedDomItem[] = collected.map((it, idx) => ({
          id: it.id,
          text: it.text,
          translated: (translations[idx] || it.text).trim(),
        }));

        pageTranslationsCacheRef.current = merged;
        await applyTranslationsToDom(merged, activeMode);
        setPageTranslateState('translated');
        message.success(
          activeMode === 'bilingual' ? '已完成网页双语对照翻译' : '已完成网页原地翻译',
        );
      } catch (err: any) {
        console.warn('page translation failed:', err);
        setPageTranslateState('idle');
        if (!err?.response?.data?.detail) {
          message.error('网页翻译失败，请稍后再试');
        }
      }
    },
    [applyTranslationsToDom, pageTranslateMode, sessionId, shellMode],
  );

  const handleTogglePageTranslate = useCallback(() => {
    if (pageTranslateState === 'loading') return;
    if (pageTranslateState === 'translated') {
      void handleRestoreOriginalPage();
    } else {
      void handleTranslatePage(pageTranslateMode);
    }
  }, [handleRestoreOriginalPage, handleTranslatePage, pageTranslateMode, pageTranslateState]);

  const handleSwitchTranslateMode = useCallback(async () => {
    const nextMode: PageTranslateMode = pageTranslateMode === 'replace' ? 'bilingual' : 'replace';
    setPageTranslateMode(nextMode);
    if (pageTranslateState === 'translated' && pageTranslationsCacheRef.current.length > 0) {
      try {
        await applyTranslationsToDom(pageTranslationsCacheRef.current, nextMode);
        message.success(nextMode === 'bilingual' ? '已切换为双语对照' : '已切换为原地替换');
      } catch (err) {
        console.warn('switch translate mode failed:', err);
      }
    }
  }, [applyTranslationsToDom, pageTranslateMode, pageTranslateState]);

  // 新标签页展示判定：
  //   ① 用户主动点了主页（hasNavigatedHome）→ 一定显示；
  //   ② 本标签还没打开过任何网页（hasNoInitialUrl && !hasRealUrlRef）→ 显示；
  //   ③ 打开过网页之后再遇到一次「空状态」，**不显示** —— webview 未就绪/中止时读不到
  //      URL 只代表「这一瞬间读不到」，不代表页面没了；拿它当空白页就会把网页盖成起始页。
  const showInstantNewTab =
    (hasNavigatedHome || (hasNoInitialUrl && !hasRealUrlRef.current)) &&
    isStateBlank &&
    isTitleBlank &&
    !state?.loading &&
    !isNavigating &&
    !fatal;

  // Desktop 模式 (<webview> 为独立 guest 进程，mouseup 不会冒泡到外层 React DOM)：
  // 通过轻量选区探针捕获划词并弹出 SelectionLorebookBar
  const lastWebviewSelRef = useRef('');
  const resolveSelectionPosition = useCallback(
    (
      selRect:
        | { left: number; top: number; right: number; bottom: number; width: number; height: number }
        | null
        | undefined,
      fallback?: { x: number; y: number },
    ): { x: number; y: number } | null => {
      const containerRect = containerRef.current?.getBoundingClientRect();
      const scale = zoomMode === 'auto' ? 1 : zoomMode;
      if (containerRect && selRect) {
        if (selRect.bottom * scale < 0 || selRect.top * scale > containerRect.height) {
          return null;
        }
        const selTop = containerRect.top + selRect.top * scale;
        const selBottom = containerRect.top + selRect.bottom * scale;
        const x = containerRect.left + (selRect.left + selRect.width / 2) * scale;
        const y = selTop - 48 >= containerRect.top + 6 ? selTop : selBottom + 56;
        return { x, y };
      }
      if (fallback) return fallback;
      return containerRect
        ? { x: containerRect.left + Math.min(360, containerRect.width * 0.45), y: containerRect.top + 56 }
        : { x: 360, y: 140 };
    },
    [zoomMode],
  );

  useEffect(() => {
    if (!shellMode || showInstantNewTab) return;
    const timer = setInterval(async () => {
      try {
        const ctl = webviewCtl.current;
        if (!ctl?.getSelectedText) return;
        const sel = await ctl.getSelectedText();
        const text = (sel?.text || '').trim();
        if (text.length >= 2 && text !== lastWebviewSelRef.current) {
          const position = resolveSelectionPosition(sel?.rect);
          if (!position) return;
          lastWebviewSelRef.current = text;
          setSelectionBar({
            open: true,
            text,
            position,
          });
        } else if (!text) {
          lastWebviewSelRef.current = '';
          setSelectionBar((prev) => (prev.open ? { ...prev, open: false } : prev));
        }
      } catch (err) {
        console.warn('webview selection probe skipped:', err);
      }
    }, 600);
    return () => clearInterval(timer);
  }, [shellMode, showInstantNewTab, resolveSelectionPosition]);

  /**
   * 顶部加载进度（T-448）。用户原话「跳转页面时加载条从一半开始」：
   * 原来那条内层宽度写死 45%，引用的 @keyframes 全工程根本不存在 —— 它一出现
   * 就是「一半」，而且永远停在那里。现在进度由 useLoadingProgress 给值，
   * 每次导航（navSeq 变）先归零再往上爬，导航结束直接收起。
   */
  const progressActive = Boolean(state?.loading || isNavigating);
  const navProgress = useLoadingProgress(navSeq, progressActive);
  const navProgressPercent = progressPercent(navProgress);

  /* ---------- 错误页渲染 ---------- */
  if (fatal) {
    return (
      <div
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 12,
          padding: 24,
          color: 'var(--ds-text-secondary)',
        }}
      >
        <GlobalOutlined style={{ fontSize: 44, opacity: 0.35 }} />
        <div style={{ fontSize: 15, fontWeight: 600 }}>内置浏览器无法启动</div>
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', maxWidth: 520, textAlign: 'center', lineHeight: 1.6 }}>
          {fatal}
        </div>
        <Button type="primary" onClick={retry}>重新尝试连接</Button>
      </div>
    );
  }

  return (
    <div
      style={{
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        position: 'relative',
        ...(isFullscreen
          ? {
              position: 'fixed',
              inset: 0,
              zIndex: DS_Z.drawer,
              background: 'var(--ds-canvas)',
            }
          : {}),
      }}
    >
      {/* 现代 Chrome / Edge 风格地址与控制栏：非全屏时直接融合到上方编辑区面包屑行，省去冗余空白行 */}
      {(() => {
        const toolbarEl = (
          <div
            data-testid="browser-toolbar"
            role="toolbar"
            aria-label={BROWSER_TOOLBAR_NAME}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              width: '100%',
              flex: 1,
              minWidth: 0,
              padding: isFullscreen ? '6px 10px' : '0',
              borderBottom: isFullscreen ? '1px solid var(--ds-separator)' : 'none',
              flexShrink: 0,
              background: isFullscreen ? 'var(--ds-surface)' : 'transparent',
            }}
          >
        {/* 后退 */}
        <Tooltip title={browserTip(BROWSER_TIP_BACK, 'Alt+←')}>
          <Button
            type="text"
            size="small"
            aria-label={BROWSER_TIP_BACK}
            data-testid="browser-btn-back"
            title={browserTip(BROWSER_TIP_BACK, 'Alt+←')}
            icon={<ArrowLeftOutlined />}
            disabled={!state?.can_go_back}
            onClick={back}
          />
        </Tooltip>

        {/* 前进 */}
        <Tooltip title={browserTip(BROWSER_TIP_FORWARD, 'Alt+→')}>
          <Button
            type="text"
            size="small"
            aria-label={BROWSER_TIP_FORWARD}
            data-testid="browser-btn-forward"
            title={browserTip(BROWSER_TIP_FORWARD, 'Alt+→')}
            icon={<ArrowRightOutlined />}
            disabled={!state?.can_go_forward}
            onClick={forward}
          />
        </Tooltip>

        {/* 刷新 / 停止加载 动态切换 */}
        {state?.loading ? (
          <Tooltip title={browserTip(BROWSER_TIP_STOP, 'Esc')}>
            <Button
              type="text"
              size="small"
              aria-label={BROWSER_TIP_STOP}
              data-testid="browser-btn-stop"
              title={browserTip(BROWSER_TIP_STOP, 'Esc')}
              icon={<CloseOutlined style={{ color: 'var(--ds-text-primary)' }} />}
              onClick={stop}
            />
          </Tooltip>
        ) : (
          <Dropdown menu={{ items: reloadContextMenuItems }} trigger={['contextMenu']}>
            <Tooltip title={browserTip(BROWSER_TIP_RELOAD, 'F5')}>
              <Button
                type="text"
                size="small"
                aria-label={BROWSER_TIP_RELOAD}
                data-testid="browser-btn-reload"
                title={browserTip(BROWSER_TIP_RELOAD, 'F5')}
                icon={<ReloadOutlined />}
                onClick={() => reload(false)}
              />
            </Tooltip>
          </Dropdown>
        )}

        {/* 主页 */}
        <Tooltip title={BROWSER_TIP_HOME}>
          <Button
            type="text"
            size="small"
            aria-label={BROWSER_TIP_HOME}
            data-testid="browser-btn-home"
            title={BROWSER_TIP_HOME}
            icon={<HomeOutlined />}
            onClick={goHome}
          />
        </Tooltip>

        {/* 现代胶囊 Omnibox 地址栏容器 */}
        <div ref={addressWrapRef} style={{ flex: 1, minWidth: 0, position: 'relative' }}>
          <Input
            ref={addressInputRef}
            size="small"
            value={address}
            onChange={(e) => {
              setAddress(e.target.value);
              setSuggestionsOpen(true);
            }}
            onFocus={() => setSuggestionsOpen(true)}
            onBlur={() => setSuggestionsOpen(false)}
            onCompositionStart={() => {
              isComposingRef.current = true;
            }}
            onCompositionEnd={() => {
              isComposingRef.current = false;
            }}
            onPressEnter={() => {
              if (isComposingRef.current) return;
              go();
            }}
            placeholder={BROWSER_TIP_ADDRESS}
            aria-label={BROWSER_TIP_ADDRESS}
            data-testid="browser-address"
            prefix={
              <SecurityInfoPopover url={state?.url || address}>
                <span style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', padding: '0 2px' }}>
                  {isBlank ? (
                    <GlobalOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }} />
                  ) : locked ? (
                    <LockOutlined style={{ fontSize: 12, color: 'var(--ds-success)' }} />
                  ) : (
                    <ExclamationCircleOutlined style={{ fontSize: 12, color: 'var(--ds-warning)' }} />
                  )}
                </span>
              </SecurityInfoPopover>
            }
            suffix={
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                {address && address.trim() && (
                  <Tooltip title={browserTip(BROWSER_TIP_GO, 'Enter')}>
                    <Button
                      type="text"
                      size="small"
                      aria-label={BROWSER_TIP_GO}
                      data-testid="browser-btn-go"
                      title={browserTip(BROWSER_TIP_GO, 'Enter')}
                      icon={<ArrowRightOutlined style={{ fontSize: 12, color: 'var(--ds-primary)' }} />}
                      onClick={go}
                      style={{ width: 20, height: 20, padding: 0 }}
                    />
                  </Tooltip>
                )}
                {address && (
                  <Tooltip title={BROWSER_TIP_CLEAR_ADDRESS}>
                    <Button
                      type="text"
                      size="small"
                      aria-label={BROWSER_TIP_CLEAR_ADDRESS}
                      data-testid="browser-btn-clear-address"
                      title={BROWSER_TIP_CLEAR_ADDRESS}
                      icon={<CloseOutlined style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }} />}
                      onClick={() => {
                        setAddress('');
                        addressInputRef.current?.focus();
                      }}
                      style={{ width: 18, height: 18, padding: 0 }}
                    />
                  </Tooltip>
                )}
                {isNovelSite && (
                  <Tooltip title={BROWSER_TIP_DECONSTRUCT}>
                    <Button
                      type="primary"
                      size="small"
                      aria-label={BROWSER_TIP_DECONSTRUCT}
                      data-testid="browser-btn-radar"
                      icon={<RadarChartOutlined style={{ fontSize: 11 }} />}
                      onClick={() => setDeconstructModalOpen(true)}
                      style={{
                        height: 20,
                        padding: '0 6px',
                        fontSize: 11,
                        borderRadius: 10,
                        display: 'flex',
                        alignItems: 'center',
                        gap: 2,
                        background: 'linear-gradient(135deg, var(--ds-primary), var(--ds-success))',
                        border: 'none',
                        color: 'var(--ds-surface)',
                      }}
                    >
                      拆书
                    </Button>
                  </Tooltip>
                )}
                {!isBlank && (
                  <>
                    <Tooltip
                      title={
                        pageTranslateState === 'translated'
                          ? BROWSER_TIP_TRANSLATE_RESTORE
                          : BROWSER_TIP_TRANSLATE
                      }
                    >
                      <Button
                        type={pageTranslateState === 'translated' ? 'primary' : 'text'}
                        size="small"
                        loading={pageTranslateState === 'loading'}
                        aria-label={
                          pageTranslateState === 'translated'
                            ? BROWSER_TIP_TRANSLATE_RESTORE
                            : BROWSER_TIP_TRANSLATE
                        }
                        data-testid="browser-btn-translate"
                        title={
                          pageTranslateState === 'translated'
                            ? BROWSER_TIP_TRANSLATE_RESTORE
                            : BROWSER_TIP_TRANSLATE
                        }
                        icon={<TranslationOutlined style={{ fontSize: 11 }} />}
                        onClick={handleTogglePageTranslate}
                        style={{
                          height: 20,
                          padding: '0 7px',
                          fontSize: 11,
                          borderRadius: 10,
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 3,
                        }}
                      >
                        {pageTranslateState === 'loading'
                          ? '翻译中'
                          : pageTranslateState === 'translated'
                            ? '显示原文'
                            : '翻译此页'}
                      </Button>
                    </Tooltip>
                    {pageTranslateState === 'translated' && (
                      <Tooltip
                        title={
                          pageTranslateMode === 'replace'
                            ? BROWSER_TIP_TRANSLATE_BILINGUAL
                            : BROWSER_TIP_TRANSLATE_REPLACE
                        }
                      >
                        <Button
                          type="text"
                          size="small"
                          aria-label={
                            pageTranslateMode === 'replace'
                              ? BROWSER_TIP_TRANSLATE_BILINGUAL
                              : BROWSER_TIP_TRANSLATE_REPLACE
                          }
                          data-testid="browser-btn-translate-mode"
                          title={
                            pageTranslateMode === 'replace'
                              ? BROWSER_TIP_TRANSLATE_BILINGUAL
                              : BROWSER_TIP_TRANSLATE_REPLACE
                          }
                          onClick={handleSwitchTranslateMode}
                          style={{
                            height: 20,
                            padding: '0 6px',
                            fontSize: 11,
                            borderRadius: 10,
                            background: 'var(--ds-canvas-secondary)',
                            border: '1px solid var(--ds-border)',
                            color: 'var(--ds-text-secondary)',
                          }}
                        >
                          {pageTranslateMode === 'replace' ? '双语对照' : '原地替换'}
                        </Button>
                      </Tooltip>
                    )}
                  </>
                )}
                {!isBlank && (
                  <Tooltip title={BROWSER_TIP_COPY_URL}>
                    <Button
                      type="text"
                      size="small"
                      aria-label={BROWSER_TIP_COPY_URL}
                      data-testid="browser-btn-copy-url"
                      title={BROWSER_TIP_COPY_URL}
                      icon={<CopyOutlined style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }} />}
                      onClick={copyCurrentUrl}
                      style={{ width: 20, height: 20, padding: 0 }}
                    />
                  </Tooltip>
                )}
                {!isBlank && !shellMode && (
                  <Tooltip title={BROWSER_TIP_READER}>
                    <Button
                      type="text"
                      size="small"
                      aria-label={BROWSER_TIP_READER}
                      data-testid="browser-btn-reader-inline"
                      title={BROWSER_TIP_READER}
                      icon={<BookOutlined style={{ fontSize: 12, color: readerOpen ? 'var(--ds-primary)' : 'var(--ds-text-tertiary)' }} />}
                      onClick={() => setReaderOpen((v) => !v)}
                      style={{ width: 20, height: 20, padding: 0 }}
                    />
                  </Tooltip>
                )}
                <Tooltip
                  title={browserTip(
                    bookmarked ? BROWSER_TIP_UNBOOKMARK : BROWSER_TIP_BOOKMARK,
                    'Ctrl+D',
                  )}
                >
                  <Button
                    type="text"
                    size="small"
                    aria-label={bookmarked ? BROWSER_TIP_UNBOOKMARK : BROWSER_TIP_BOOKMARK}
                    data-testid="browser-btn-bookmark"
                    title={browserTip(
                      bookmarked ? BROWSER_TIP_UNBOOKMARK : BROWSER_TIP_BOOKMARK,
                      'Ctrl+D',
                    )}
                    icon={bookmarked ? <StarFilled style={{ color: 'var(--ds-warning)' }} /> : <StarOutlined />}
                    onClick={toggleBookmark}
                    disabled={!state?.url}
                    style={{ width: 20, height: 20, padding: 0 }}
                  />
                </Tooltip>
              </div>
            }
            style={{
              width: '100%',
              borderRadius: 20,
              padding: '3px 12px',
              background: 'var(--ds-surface)',
              boxShadow: 'var(--ds-shadow-card)',
            }}
          />

          {/* 智能联想下拉 */}
          <OmniboxSuggestions
            open={suggestionsOpen}
            query={address}
            anchorRef={addressWrapRef}
            onSelect={(target) => {
              void navigateTo(target);
            }}
            onClose={() => setSuggestionsOpen(false)}
          />
        </div>

        {/* 浏览器扩展：已启用且有弹窗的图标排地址栏右边 + 管理入口（网页版明示只在桌面版可用） */}
        <ExtensionToolbarButtons />

        {/* 用系统浏览器打开当前页：可见按钮（唯一入口，不再藏更多菜单）；扩展/登录在那边更全时的逃生口 */}
        <Tooltip title={isBlank ? '先打开一个网页，才能用系统浏览器打开当前页' : BROWSER_TIP_OPEN_EXTERNAL}>
          <Button
            type="text"
            size="small"
            aria-label={BROWSER_TIP_OPEN_EXTERNAL}
            title={BROWSER_TIP_OPEN_EXTERNAL}
            data-testid="browser-btn-open-external"
            icon={<ExportOutlined />}
            loading={openingExternal}
            disabled={isBlank}
            onClick={() => void openInSystemBrowser()}
          />
        </Tooltip>

        {/* 网页内查找按钮 */}
        <Tooltip title={browserTip(BROWSER_TIP_FIND, 'Ctrl+F')}>
          <Button
            type={findOpen ? 'primary' : 'text'}
            size="small"
            aria-label={BROWSER_TIP_FIND}
            data-testid="browser-btn-find"
            title={browserTip(BROWSER_TIP_FIND, 'Ctrl+F')}
            icon={<SearchOutlined />}
            onClick={() => setFindOpen((v) => !v)}
          />
        </Tooltip>

        {/* 沉浸式阅读器 / 网页捕获：都要后端那份页面副本，桌面壳里不渲染（见 moreMenuItems 处的说明） */}
        {!shellMode && (
          <Tooltip title={BROWSER_TIP_READER}>
            <Button
              type={readerOpen ? 'primary' : 'text'}
              size="small"
              aria-label={BROWSER_TIP_READER}
              data-testid="browser-btn-reader"
              title={BROWSER_TIP_READER}
              icon={<BookOutlined />}
              disabled={isBlank}
              onClick={() => setReaderOpen((v) => !v)}
            />
          </Tooltip>
        )}

        {!shellMode && (
          <Tooltip title={browserTip(BROWSER_TIP_CAPTURE, 'Ctrl+Shift+S')}>
            <Button
              type="text"
              size="small"
              aria-label={BROWSER_TIP_CAPTURE}
              data-testid="browser-btn-capture"
              title={browserTip(BROWSER_TIP_CAPTURE, 'Ctrl+Shift+S')}
              icon={<CameraOutlined />}
              disabled={isBlank}
              onClick={() => setCaptureOpen(true)}
            />
          </Tooltip>
        )}

        {/* 账号密码与登录状态（桌面端系统级加密密码库 + 自动填充 + 实时 Cookie 登录态） */}
        {shellMode && (
          <AccountVaultPopover
            currentUrl={state?.url || address}
            currentTitle={state?.title || ''}
            getController={() => webviewCtl.current}
            onNavigate={navigateTo}
            onReload={() => webviewCtl.current?.reload()}
          />
        )}

        {/* 浏览历史记录 (Ctrl+H) */}
        <HistoryPopover onOpenUrl={navigateTo}>
          <Tooltip title={browserTip(BROWSER_TIP_HISTORY, 'Ctrl+H')}>
            <Button
              type="text"
              size="small"
              aria-label={BROWSER_TIP_HISTORY}
              data-testid="browser-btn-history"
              title={browserTip(BROWSER_TIP_HISTORY, 'Ctrl+H')}
              icon={<HistoryOutlined />}
            />
          </Tooltip>
        </HistoryPopover>

        {/* 收藏夹书签列表 */}
        <Popover
          open={bookmarksOpen}
          onOpenChange={setBookmarksOpen}
          trigger="click"
          placement="bottomRight"
          content={
            <div style={{ width: 280, maxHeight: 320, overflow: 'auto' }}>
              <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8, padding: '2px 8px' }}>
                收藏夹 ({bookmarkList.length})
              </div>
              {bookmarkList.length === 0 ? (
                <div style={{ padding: '16px 8px', fontSize: 12, color: 'var(--ds-text-tertiary)', textAlign: 'center' }}>
                  暂无书签，点击地址栏右侧星标收藏网页
                </div>
              ) : (
                bookmarkList.map((bm) => (
                  <div
                    key={bm.url}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                      padding: '6px 8px',
                      borderRadius: 6,
                      cursor: 'pointer',
                      borderBottom: '1px solid var(--ds-border-light)',
                      transition: 'background 0.15s',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.background = 'var(--ds-hover-bg, var(--ds-fill-quaternary))';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.background = 'transparent';
                    }}
                  >
                    <div
                      onClick={() => {
                        setBookmarksOpen(false);
                        void navigateTo(bm.url);
                      }}
                      style={{
                        flex: 1,
                        minWidth: 0,
                        overflow: 'hidden',
                      }}
                    >
                      <div
                        style={{
                          fontSize: 12,
                          fontWeight: 500,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          color: 'var(--ds-text-primary, inherit)',
                        }}
                        title={bm.title || bm.url}
                      >
                        {bm.title || bm.url.replace(/^https?:\/\//, '')}
                      </div>
                      {bm.title ? (
                        <div
                          style={{
                            fontSize: 10,
                            color: 'var(--ds-text-tertiary)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {bm.url.replace(/^https?:\/\//, '')}
                        </div>
                      ) : null}
                    </div>
                    <Tooltip title={BROWSER_TIP_DELETE_BOOKMARK}>
                      <Button
                        type="text"
                        aria-label={BROWSER_TIP_DELETE_BOOKMARK}
                        data-testid="browser-btn-bookmark-delete"
                        title={BROWSER_TIP_DELETE_BOOKMARK}
                        size="small"
                        icon={<CloseOutlined style={{ fontSize: 10 }} />}
                        onClick={(e) => {
                          e.stopPropagation();
                          removeBookmark(bm.url);
                        }}
                        style={{ flex: 'none', width: 22, height: 22, padding: 0 }}
                      />
                    </Tooltip>
                  </div>
                ))
              )}
            </div>
          }
        >
          <Tooltip title={BROWSER_TIP_BOOKMARK_LIST}>
            <Button
              type="text"
              size="small"
              aria-label={BROWSER_TIP_BOOKMARK_LIST}
              data-testid="browser-btn-bookmarks"
              title={BROWSER_TIP_BOOKMARK_LIST}
              icon={<StarOutlined />}
            />
          </Tooltip>
        </Popover>

        {/* 缩放与自适应模式 */}
        <Popover
          trigger="click"
          placement="bottomRight"
          content={
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, width: 140 }}>
              {[
                { label: '自适应宽度 (推荐)', val: 'auto' as const },
                { label: '100% (原始尺寸)', val: 1.0 },
                { label: '80%', val: 0.8 },
                { label: '75%', val: 0.75 },
                { label: '50%', val: 0.5 },
                { label: '125%', val: 1.25 },
                { label: '150%', val: 1.5 },
                { label: '200%', val: 2.0 },
              ].map((opt) => (
                <Button
                  key={String(opt.val)}
                  type={zoomMode === opt.val ? 'primary' : 'text'}
                  size="small"
                  onClick={() => setZoomMode(opt.val)}
                  style={{ textAlign: 'left', justifyContent: 'flex-start', fontSize: 12 }}
                >
                  {opt.label}
                </Button>
              ))}
            </div>
          }
        >
          <Tooltip
            title={zoomMode === 'auto' ? BROWSER_TIP_RESPONSIVE : browserZoomTip(zoomMode as number)}
          >
            <Button
              type="text"
              size="small"
              aria-label={
                zoomMode === 'auto' ? BROWSER_TIP_RESPONSIVE : browserZoomTip(zoomMode as number)
              }
              data-testid="browser-btn-zoom"
              title={
                zoomMode === 'auto' ? BROWSER_TIP_RESPONSIVE : browserZoomTip(zoomMode as number)
              }
              icon={<ZoomInOutlined />}
              style={{ fontSize: 11 }}
            >
              {zoomMode === 'auto' ? '自适应' : `${Math.round((zoomMode as number) * 100)}%`}
            </Button>
          </Tooltip>
        </Popover>

        {/* 更多操作菜单 (...) */}
        <Dropdown menu={{ items: moreMenuItems }} trigger={['click']} placement="bottomRight">
          <Tooltip title={BROWSER_TIP_MORE}>
            <Button
              type="text"
              size="small"
              aria-label={BROWSER_TIP_MORE}
              data-testid="browser-btn-more"
              title={BROWSER_TIP_MORE}
              icon={<EllipsisOutlined />}
            />
          </Tooltip>
        </Dropdown>

        {/* 沉浸全屏 */}
        <Tooltip
          title={
            isFullscreen ? BROWSER_TIP_EXIT_FULLSCREEN : browserTip(BROWSER_TIP_FULLSCREEN, 'F11')
          }
        >
          <Button
            type="text"
            size="small"
            aria-label={isFullscreen ? BROWSER_TIP_EXIT_FULLSCREEN : BROWSER_TIP_FULLSCREEN}
            data-testid="browser-btn-fullscreen"
            title={
              isFullscreen ? BROWSER_TIP_EXIT_FULLSCREEN : browserTip(BROWSER_TIP_FULLSCREEN, 'F11')
            }
            icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
            onClick={() => setIsFullscreen((v) => !v)}
          />
        </Tooltip>
          </div>
        );
        return isFullscreen || !inRouter ? toolbarEl : <PageCrumbBar>{toolbarEl}</PageCrumbBar>;
      })()}

      {/* Chrome 风格顶部动态进度条：从 0 起，宽度跟着真实进度走 */}
      {progressActive ? (
        <div
          data-testid="browser-progress-track"
          style={{
            height: 2.5,
            width: '100%',
            background: 'var(--ds-primary-bg, var(--ds-fill-quaternary))',
            overflow: 'hidden',
            position: 'relative',
            flexShrink: 0,
            zIndex: DS_Z.control,
          }}
        >
          <div
            data-testid="browser-progress-bar"
            data-progress={String(navProgressPercent)}
            data-nav-seq={String(navSeq)}
            style={{
              height: '100%',
              width: `${navProgressPercent}%`,
              background: 'linear-gradient(90deg, var(--ds-primary), var(--ds-success))',
              borderRadius: 2,
              transition: 'width 180ms linear',
            }}
          />
        </div>
      ) : null}

      {/* 页面内容区：canvas 画后端推来的实时帧 */}
      <div
        ref={containerRef}
        data-testid="browser-page"
        style={{
          flex: 1,
          position: 'relative',
          // 侧栏收起后这一块会变宽，但**永远不许出现横向滚动**：
          // 网页自己按视口排版，容器只负责裁掉溢出的部分（竖向由起始页自己滚）
          overflow: 'hidden',
          background: 'var(--ds-canvas)',
          minHeight: 0,
          minWidth: 0,
        }}
        onClick={() => {
          if (suggestionsOpen) setSuggestionsOpen(false);
        }}
        onMouseUp={async (e) => {
          if (shellMode && webviewCtl.current?.getSelectedText) {
            const clientX = e.clientX;
            const clientY = e.clientY;
            setTimeout(async () => {
              try {
                const sel = await webviewCtl.current?.getSelectedText?.();
                const text = sel?.text?.trim() || '';
                if (text.length >= 2) {
                  const position = resolveSelectionPosition(sel?.rect, { x: clientX, y: clientY });
                  if (position) {
                    lastWebviewSelRef.current = text;
                    setSelectionBar({
                      open: true,
                      text,
                      position,
                    });
                  }
                }
              } catch {
                // ignore
              }
            }, 100);
          }
        }}
      >
        {/* 网页内查找浮动栏 */}
        <FindInPageBar
          open={findOpen}
          onClose={() => setFindOpen(false)}
          onFind={handleFind}
        />

        {/* 划词即入设定库浮动操作条 */}
        <SelectionLorebookBar
          open={selectionBar.open}
          text={selectionBar.text}
          position={selectionBar.position}
          pageUrl={state?.url || address}
          pageTitle={state?.title || ''}
          onClose={() => setSelectionBar((prev) => ({ ...prev, open: false }))}
        />

        {/* 拆书雷达弹窗 */}
        <NovelDeconstructModal
          open={deconstructModalOpen}
          onClose={() => setDeconstructModalOpen(false)}
          currentUrl={state?.url || address}
          sessionId={sessionId}
          pageTitle={state?.title || ''}
          webviewController={shellMode ? webviewCtl.current : null}
        />

        {/* 沉浸式阅读器覆盖层 */}
        {readerOpen && (
          <ReaderModeView
            sessionId={sessionId}
            url={state?.url || address}
            title={state?.title || ''}
            onClose={() => setReaderOpen(false)}
          />
        )}

        {/* 网页捕获截屏弹窗 */}
        <WebCaptureModal
          open={captureOpen}
          sessionId={sessionId}
          pageTitle={state?.title || '网页截图'}
          onClose={() => setCaptureOpen(false)}
        />

        {/* 起始页（T-341）：新标签不再给 about:blank，这里就是它该显示的那一页。
            桌面壳里同时把常驻 webview 藏起来（visible={!showInstantNewTab}），
            否则那层固定的 guest 会把起始页整块盖住。 */}
        {showInstantNewTab && (
          <NewTabInstant onSearch={navigateInput} onOpen={navigateTo} />
        )}

        {/* 网页访问与跳转中的加载指示层：彻底消灭白屏死寂感。
            桌面壳里不盖 —— Chromium 自己就是渐进绘制的，罩一层反而比真浏览器更慢更糊 */}
        {!shellMode && (isNavigating || state?.loading) && (
          <div
            style={{
              position: 'absolute',
              inset: 0,
              zIndex: DS_Z.control,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              background: 'var(--ds-mask, var(--ds-surface))',
              backdropFilter: 'blur(3px)',
              gap: 14,
              pointerEvents: 'none',
            }}
          >
            <Spin size="large" />
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                正在加载 {address ? address.replace(/^https?:\/\//, '').split('/')[0] : '目标网页'}...
              </div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>
                正在建立连接并实时流式传输页面
              </div>
            </div>
          </div>
        )}

        {/* 启动中加载指示器 */}
        {!shellMode && connecting && !state?.url && !showInstantNewTab && (
          <div
            style={{
              position: 'absolute',
              inset: 0,
              zIndex: DS_Z.base,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <Spin size="large" />
            <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>正在启动高性能渲染内核…</span>
          </div>
        )}

        {/* 页面本体：桌面壳里是真 Chromium（<webview>，由页面自己渲染），
            系统浏览器里仍是后端推来的实时帧（canvas 屏幕流，降级分支不删） */}
        {shellMode && saveCredPrompt && (() => {
          const dismissPrompt = () => {
            dismissedCredKeyRef.current = `${saveCredPrompt.origin}|${saveCredPrompt.username}|${saveCredPrompt.password.length}`;
            setSaveCredPrompt(null);
          };
          const handleSave = async () => {
            const res = await saveVaultCredential(saveCredPrompt);
            if (res.ok) {
              message.success('账号密码已加密保存，下次打开将自动填充');
            } else {
              message.error(res.error || '保存失败');
            }
            setSaveCredPrompt(null);
          };
          return (
            <div
              role="dialog"
              aria-label="保存登录密码"
              style={{
                position: 'absolute',
                top: 12,
                right: 16,
                zIndex: DS_Z.modal,
                width: 340,
                maxWidth: 'calc(100% - 32px)',
                padding: 14,
                borderRadius: 12,
                background: 'var(--ds-surface-elevated)',
                border: '1.5px solid var(--ds-brand-pear)',
                boxShadow: 'var(--ds-shadow-modal)',
                color: 'var(--ds-text-primary)',
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                <div
                  style={{
                    width: 36,
                    height: 36,
                    borderRadius: 10,
                    flexShrink: 0,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    background: 'var(--ds-brand-pear-soft)',
                    color: 'var(--ds-brand-pear)',
                  }}
                >
                  <KeyOutlined style={{ fontSize: 18 }} />
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div
                    style={{
                      fontSize: 14,
                      fontWeight: 600,
                      lineHeight: 1.35,
                      color: 'var(--ds-text-primary)',
                    }}
                  >
                    保存登录密码？
                  </div>
                  <div
                    style={{
                      fontSize: 12,
                      color: 'var(--ds-text-secondary)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {saveCredPrompt.siteName || saveCredPrompt.origin}
                  </div>
                </div>
                <Button
                  type="text"
                  size="small"
                  icon={<CloseOutlined />}
                  aria-label="关闭"
                  onClick={dismissPrompt}
                />
              </div>

              <div
                style={{
                  background: 'var(--ds-canvas-secondary)',
                  border: '1px solid var(--ds-border-hover)',
                  borderRadius: 8,
                  padding: '8px 10px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 2,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                  }}
                >
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>账号</span>
                  <span style={{ fontSize: 11, color: 'var(--ds-brand-pear)', fontWeight: 500 }}>
                    本地加密存储
                  </span>
                </div>
                <div
                  style={{
                    fontSize: 13,
                    fontWeight: 600,
                    color: 'var(--ds-text-primary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {saveCredPrompt.username}
                </div>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <Button size="middle" onClick={dismissPrompt}>
                  暂不
                </Button>
                <Button size="middle" type="primary" onClick={handleSave}>
                  保存密码
                </Button>
              </div>
            </div>
          );
        })()}
        {shellMode ? (
          <ElectronWebview
            sessionId={sessionId}
            initialUrl={initialUrl}
            onState={handleWebviewState}
            onLoadFail={(msg) => message.error(msg)}
            controller={webviewCtl}
            /* 联想下拉打开时**不能**藏 guest：藏了整页变空白（用户原话「再点击地址栏
               时页面会显示空白」）。下拉已传送到 body、层级高于 webview 保活层，
               浮在页面上方即可，和 Chrome 一样页面照常可见。 */
            visible={!showInstantNewTab && !deconstructModalOpen && !captureOpen}
          />
        ) : (
        <canvas
          ref={canvasRef}
          tabIndex={0}
          onMouseEnter={handleMouseEnter}
          onMouseMove={handleMouseMove}
          onMouseDown={handleMouseDown}
          onMouseUp={handleMouseUp}
          onContextMenu={handleContextMenu}
          onKeyDown={handleKeyDown}
          onKeyPress={handleKeyPress}
          onCompositionStart={handleCompositionStart}
          onCompositionEnd={handleCompositionEnd}
          style={{
            position: 'absolute',
            inset: 0,
            width: '100%',
            height: '100%',
            display: 'block',
            cursor: 'default',
            outline: 'none',
            imageRendering: 'auto',
          }}
        />
        )}

        {pageMenu && (
          <>
            <div
              style={{ position: 'fixed', inset: 0, zIndex: DS_Z.modal }}
              onMouseDown={() => setPageMenu(null)}
              onContextMenu={(e) => { e.preventDefault(); setPageMenu(null); }}
            />
            <div
              role="menu"
              style={{
                position: 'fixed', left: pageMenu.x, top: pageMenu.y, zIndex: DS_Z.panel,
                width: 208, padding: 5, borderRadius: 10,
                background: 'var(--ds-surface)',
                border: '1px solid var(--ds-border)',
                boxShadow: 'var(--ds-shadow-panel)',
                fontSize: 12,
              }}
              onMouseDown={(e) => e.stopPropagation()}
            >
              {[
                { label: '后退', hint: 'Alt+←', disabled: !state?.can_go_back, run: () => void back() },
                { label: '前进', hint: 'Alt+→', disabled: !state?.can_go_forward, run: () => void forward() },
                { label: '重新加载', hint: 'F5', disabled: false, run: () => void reload() },
                { label: '在网页中查找', hint: 'Ctrl+F', disabled: false, run: () => setFindOpen(true) },
                { label: '复制页面地址', hint: '', disabled: !(state?.url || address), run: () => { void navigator.clipboard?.writeText(state?.url || address); } },
                { label: '网页原右键菜单', hint: '', disabled: false, run: sendPageContextMenu },
              ].map((item) => (
                <button
                  key={item.label}
                  type="button"
                  disabled={item.disabled}
                  onClick={() => { item.run(); setPageMenu(null); }}
                  style={{
                    width: '100%', display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                    gap: 8, padding: '7px 9px', border: 0, borderRadius: 6,
                    background: 'transparent', cursor: item.disabled ? 'not-allowed' : 'pointer',
                    color: item.disabled ? 'var(--ds-text-tertiary)' : 'var(--ds-text-primary)',
                    fontSize: 12, textAlign: 'left',
                  }}
                  onMouseEnter={(e) => { if (!item.disabled) (e.currentTarget as HTMLButtonElement).style.background = 'var(--ds-hover-bg, var(--ds-canvas-secondary))'; }}
                  onMouseLeave={(e) => { (e.currentTarget as HTMLButtonElement).style.background = 'transparent'; }}
                >
                  <span>{item.label}</span>
                  {item.hint && <span style={{ fontSize: 10, opacity: 0.55 }}>{item.hint}</span>}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}