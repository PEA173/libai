import { BrowserRouter, useLocation } from 'react-router-dom';
import { AliveScope } from 'react-activation';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ConfigProvider, App as AntdApp, theme, Alert, message, notification } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { useEffect, useState, useCallback, useMemo } from 'react';
import { Routes } from './router/index';
import { scheduleCoreRoutesWarmup } from './router/routePrefetch';
import MainLayout from './layouts/MainLayout';
import GlobalMessageListener from './components/GlobalMessageListener';
import GlobalAgentActionHost from './components/ai/GlobalAgentActionHost';
import PlatformAuthHost from './components/platform/PlatformAuthHost';
import { GlobalContextMenu, __setContextMenuActions } from './components/context-menu/GlobalContextMenu';
import { useContextMenuActions } from './components/context-menu/actions';
import BrowserScreenReporter from './components/browser/BrowserScreenReporter';
import { subscribeShellOpenInNewTabFallback } from './components/browser/shellBridge';
import { openExternalUrl } from './config/appMeta';
import './components/context-menu/context-menu.css';
import { useSettingsStore, UI_DENSITY_SCALE } from './stores/useSettingsStore';
import { dsJsTokens, dsJsTokensDark } from './design-system/tokens';
import { DS_Z } from './design-system/tokens/layers';
import { useReducedMotion } from './design-system/motion/useReducedMotion';
import { Button } from './design-system/primitives';
import SafeErrorBoundary from './components/SafeErrorBoundary';
import { restoreActiveBeautyFont } from './utils/beautyFont';
import { EmptyState } from './design-system/feedback';

/**
 * antd 静态方法（`Modal.confirm/warning`、`message`、`notification`）**不读**组件树里的
 * ConfigProvider，只读 `ConfigProvider.config({ theme })` 设下的全局主题
 * （antd 源码：`modal/confirm.js` 用 `globalConfig().getTheme()` 自己包一层 ConfigProvider）。
 * 不设它，静态弹窗会退回默认基准 1000，又被停靠的 AI 面板（fixed + 1001）盖住——
 * 与 2026-10-19 修的是同一个 bug，这里把同一条档位接上。
 */
ConfigProvider.config({ theme: { token: { zIndexPopupBase: DS_Z.antdPopupBase } } });
message.config({ top: 42, duration: 2.5, maxCount: 3 });
notification.config({ placement: 'topRight', top: 44 });

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
  },
});

function App() {
  // 细粒度订阅：避免模型列表/测速状态变动触发根部 ConfigProvider 重算全站 CSS-in-JS
  const currentTheme = useSettingsStore((s) => s.theme);
  const uiDensity = useSettingsStore((s) => s.uiDensity);
  const isDark = currentTheme === 'dark';
  const reducedMotion = useReducedMotion();

  const antdTheme = useMemo(() => ({
    algorithm: uiDensity === 'compact'
      ? [isDark ? theme.darkAlgorithm : theme.defaultAlgorithm, theme.compactAlgorithm]
      : (isDark ? theme.darkAlgorithm : theme.defaultAlgorithm),
    token: {
      ...(isDark ? dsJsTokensDark : dsJsTokens),
      ...(uiDensity === 'relaxed' ? { fontSize: 15, controlHeight: 38 } : {}),
      motion: !reducedMotion,
      /* 弹窗/遮罩必须整体高于停靠的浮动面板（≤1003），
         否则 AI 面板会盖住弹窗，弹窗看起来「不随主窗口自适应」（档位见 DS_Z） */
      zIndexPopupBase: DS_Z.antdPopupBase,
    },
    components: {
      Modal: { borderRadiusLG: 20 },
      Drawer: { borderRadiusLG: isDark ? 16 : 20, paddingLG: 24 },
      Card: { borderRadiusLG: 16 },
      Popover: { borderRadiusLG: isDark ? 16 : 18 },
      Tooltip: { borderRadius: 6 },
      Button: { borderRadius: isDark ? 8 : 10, controlHeight: 36 },
      Input: { borderRadius: isDark ? 8 : 10, controlHeight: 36 },
      Segmented: { borderRadius: 999, borderRadiusSM: 999, borderRadiusLG: 999, controlHeight: 30 },
      Tabs: { borderRadius: isDark ? 8 : 999 },
    },
  }), [isDark, uiDensity, reducedMotion]);

  // 唯一主题与密度开关：同步 data-theme / .dark 与 data-ui-density / --ui-scale
  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute('data-theme', currentTheme);
    root.classList.toggle('dark', isDark);
    root.setAttribute('data-ui-density', uiDensity);
    root.style.setProperty('--ui-scale', String(UI_DENSITY_SCALE[uiDensity] ?? 1));
  }, [currentTheme, isDark, uiDensity]);

  // 应用初始化时，全局唯一一次从后端拉取模型列表（Single Source of Truth）
  const [modelConfigError, setModelConfigError] = useState<string | null>(null);
  const [modelConfigRetrying, setModelConfigRetrying] = useState(false);

  const loadModelConfig = useCallback(async () => {
    setModelConfigError(null);
    setModelConfigRetrying(true);
    let attempts = 0;
    while (attempts < 3) {
      attempts++;
      try {
        // P0-B: 使用 fetchModels() 统一加载，确保 modelId→model 映射和 capabilities 保留
        await useSettingsStore.getState().fetchModels();
        // 全新安装的软件尚未配置任何 AI 模型时返回空列表属正常状态，不应弹出顶部报错横幅
        setModelConfigError(null);
        setModelConfigRetrying(false);
        return;
      } catch (e: any) {
        if (attempts >= 3) {
          const errMsg = e?.message || String(e);
          console.error('[App] 拉取模型配置失败:', errMsg);
          setModelConfigError(errMsg);
        }
      }
      if (attempts < 3) {
        await new Promise((r) => setTimeout(r, 1200));
      }
    }
    setModelConfigRetrying(false);
  }, []);

  useEffect(() => {
    // 手机同屏端首屏无需拉取桌面端 AI 模型清单，避免多余网络往返拖慢扫码打开速度
    if (typeof window !== 'undefined' && window.location.pathname.startsWith('/mobile')) {
      return;
    }
    loadModelConfig();
    // 正文字体恢复：后端 active 为真源，同步回 store 让 Aa 浮层显示实情；
    // active 无效已被自动清除回退默认，必须明示，不让正文悄悄变样/变细。
    void restoreActiveBeautyFont().then((r) => {
      const store = useSettingsStore.getState();
      if (r.state === 'applied') {
        if (store.editorFontFamily !== r.family) store.setEditorFontFamily(r.family);
      } else if (r.state === 'cleared-invalid') {
        store.setEditorFontFamily('');
        message.warning(`正文字体「${r.name}」${r.reason}，已自动恢复默认字体`);
      } else if (r.state === 'none') {
        if (store.editorFontFamily) store.setEditorFontFamily('');
      } else if (store.editorFontFamily) {
        message.warning('正文字体服务暂不可达，已先用默认字体显示');
      }
    });
    return scheduleCoreRoutesWarmup();
  }, [loadModelConfig]);

  /* 右键菜单动作表：写进模块级单例供菜单分发用（菜单组件本身不持有这些闭包）。
   **必须挂在 BrowserRouter 内部**：useContextMenuActions 用了 useNavigate，
   而 App() 自己渲染的就是 BrowserRouter——在 App() 里调 useNavigate 会抛
   "may be used only in the context of a <Router>"，整棵树白屏（2026-10-04 实测）。 */

  return (
    <BrowserRouter>
      <QueryClientProvider client={queryClient}>
        <ConfigProvider
          theme={antdTheme}
          locale={zhCN}
          renderEmpty={renderEmptyCopy}
        >
          <AntdApp
            message={{ top: 42, duration: 2.5, maxCount: 3 }}
            notification={{ placement: 'topRight', top: 44 }}
          >
            <AppContent
              modelConfigError={modelConfigError}
              modelConfigRetrying={modelConfigRetrying}
              onRetryModelConfig={loadModelConfig}
            />
          </AntdApp>
        </ConfigProvider>
      </QueryClientProvider>
    </BrowserRouter>
  );
}

/**
 * 路由感知的应用壳层：
 * 手机同屏端（/mobile*）跳过桌面端全局监听器、右键菜单、像素密度上报与 MainLayout，
 * 减少首屏网络往返与渲染开销，保证扫码秒开。
 */
function AppContent({
  modelConfigError,
  modelConfigRetrying,
  onRetryModelConfig,
}: {
  modelConfigError: string | null;
  modelConfigRetrying: boolean;
  onRetryModelConfig: () => void;
}) {
  const location = useLocation();

  /**
   * 新窗口兜底：桌面壳拦下 target=_blank / window.open 后只发一条 IPC。
   * 内置浏览器标签在页面上时由它承接；不在时（设置页、编辑器、书架…）如果没有承接方，
   * 链接就是「点了没反应」—— 这里统一交给系统默认浏览器，保证任何外链都点得动。
   */
  useEffect(
    () =>
      subscribeShellOpenInNewTabFallback((url) => {
        openExternalUrl(url);
      }),
    [],
  );

  if (location.pathname.startsWith('/mobile')) {
    return (
      <SafeErrorBoundary title="移动端视图渲染异常">
        <Routes />
      </SafeErrorBoundary>
    );
  }

  return (
    <>
      {/* 内置浏览器像素密度：启动时静默上报屏幕 DPR，后端把密度定成它本身（无开关） */}
      <BrowserScreenReporter />
      <AliveScope>
        <GlobalMessageListener />
        <GlobalAgentActionHost />
        {modelConfigError && (
          <Alert
            type="warning"
            description={`AI 模型配置加载失败：${modelConfigError}。AI 功能可能不可用。`}
            action={
              <Button variant="secondary" size="small" loading={modelConfigRetrying} onClick={onRetryModelConfig}>
                重试
              </Button>
            }
            closable
            style={{ margin: '0 16px 16px' }}
          />
        )}
        <MainLayout>
          <SafeErrorBoundary title="系统视图渲染异常">
            <Routes />
          </SafeErrorBoundary>
        </MainLayout>
        <ContextMenuHost />
        <PlatformAuthHost />
      </AliveScope>
    </>
  );
}

/**
 * 全局空态文案：antd 默认空态在缺 locale 的场景（静态弹窗、被单独包一层的组件树）
 * 会退回英文，这里统一接管成中文，一处改完全站生效。
 */
export const renderEmptyCopy = (componentName?: string) => {
  if (componentName === 'Table.filter') return null;
  /* 批3 空态统一（P1-3）：全局空态换共享 EmptyState（小图标+一句），
     不再用 AntD 默认灰色插画大面积复用；下拉类小空态同口径 compact。 */
  return <EmptyState icon="library" title="暂无数据" size="compact" />;
};

/**
 * 全局右键菜单宿主。
 *
 * 独立组件而不是写在 App() 里：动作表用 useNavigate，必须在 BrowserRouter 之内，
 * 而 App() 恰好是渲染 BrowserRouter 的那个组件（自己不在其上下文里）。
 */
function ContextMenuHost() {
  const actions = useContextMenuActions();
  useEffect(() => {
    __setContextMenuActions(actions);
    return () => __setContextMenuActions(null);
  }, [actions]);
  return <GlobalContextMenu actions={actions} />;
}

export default App;
