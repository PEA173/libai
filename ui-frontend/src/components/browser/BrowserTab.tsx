/**
 * BrowserTab.tsx — 内置浏览器标签页（路由 /browser/:tabId）
 *
 * 标签条「+」新开的标签落在这里。形态照 Chrome：
 *   地址栏（后退/前进/刷新/主页 + 网址框 + 收藏） + 页面标题 + 内容区
 *
 * 浏览器内核在后端（Playwright 真实 Chromium）——iframe 打不开带
 * X-Frame-Options 的站点，详见 services/web_browser_service.py 顶部说明。
 */

import { useCallback, useEffect, useMemo } from 'react';
import { useNavigate, useParams, useSearchParams, useLocation } from 'react-router-dom';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import BrowserEngine from './BrowserEngine';
import { subscribeShellOpenInNewTab } from './shellBridge';
import { subscribeBrowserShortcuts } from './browserShortcuts';
import { getSavedBrowserTabUrl, openBrowserTabInApp, peekPendingBrowserTabUrl } from './shellNewTab';

export default function BrowserTab() {
  const { tabId } = useParams<{ tabId: string }>();
  const [searchParams] = useSearchParams();
  const openTab = useEditorTabsStore((s) => s.openTab);
  const navigate = useNavigate();
  const location = useLocation();

  // 标签页是「文档」而不是路由页：仅在未登记时补登记，避免覆盖调用方传入的标题与 returnTo
  useEffect(() => {
    if (!tabId) return;
    const exists = useEditorTabsStore.getState().tabs.some((t) => t.key === tabId);
    if (!exists) {
      openTab({ key: tabId, kind: 'browser', id: tabId, path: `/browser/${tabId}`, title: '新标签页' });
    }
  }, [tabId, openTab]);

  // 标题跟着网页走（Chrome 同语义）。**只改 title/path，不换 key**——
  // 换 key 会让 store 认为是另一个标签，出现两条。
  //
  // 只更新**已登记**的标签：openTab 找不到 key 时是「新建」，而关标签与本组件卸载
  // 之间若插进一条标题推送，就会把刚被关掉的标签又加回来（看起来就是「关不掉」）。
  // 正常路径下两者同批提交不会留窗口，这里钉的是不变量，不是等一个时序 bug。
  const handleTitleChange = useCallback(
    (title: string) => {
      if (!tabId) return;
      const st = useEditorTabsStore.getState();
      if (!st.tabs.some((t) => t.key === tabId)) return;
      st.openTab({ key: tabId, kind: 'browser', id: tabId, path: `/browser/${tabId}`, title });
    },
    [tabId],
  );

  /**
   * 桌面壳把 target=_blank / window.open 拦下来后只发一个 url 回来，
   * 落点是**本应用的新内置标签**（复用标签条、地址栏、前进后退、同一个登录分区），
   * 不弹系统窗口 —— 用户要的「和真正的浏览器一样」就是这条。
   *
   * 保活（AliveScope）会让多个浏览器标签同时挂载、同时订阅同一条 IPC；
   * 只有「当前路由正是我」的那一个才承接，否则一次点击会开出好几条新标签。
   */
  useEffect(
    () =>
      subscribeShellOpenInNewTab((url) => {
        if (location.pathname !== `/browser/${tabId}`) return;
        navigate(openBrowserTabInApp(url));
      }),
    [navigate, location.pathname, tabId],
  );

  /**
   * 标签级快捷键（焦点在内嵌页面里也一样生效）：Ctrl+T 开新标签、Ctrl+W 关当前标签。
   * 与 Chrome 同语义：关掉当前标签后落到右邻，没有右邻落左邻，都没有回首页。
   *
   * 放在 BrowserTab 而不是 BrowserEngine：这两件事要用路由跳转与标签 store，
   * 而 BrowserEngine 必须能在没有 Router 的 jsdom 里单独渲染（既有单测就是这么钉的）。
   */
  useEffect(
    () =>
      subscribeBrowserShortcuts({
        'new-tab': () => navigate(openBrowserTabInApp()),
        'close-tab': () => {
          if (!tabId) return;
          const neighbor = useEditorTabsStore.getState().closeTab(tabId);
          navigate(neighbor ? neighbor.path : '/');
        },
      }),
    [navigate, tabId],
  );

  if (!tabId) return null;
  /**
   * 初始地址只在**换标签时**算一次（pending → ?url= → 已保存地址）。
   * 已保存地址会随浏览不断更新；若每次渲染都重算，initialUrl 就一直在变，
   * 下游会把 guest 藏起来再亮一次（页面闪一下），甚至在被 LRU 回收后
   * 用「刚刚那一页」当新标签的初始页去重开。
   */
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const initialUrl = useMemo(
    () => peekPendingBrowserTabUrl(tabId) || searchParams.get('url') || getSavedBrowserTabUrl(tabId) || '',
    [tabId],
  );
  return (
    <BrowserEngine
      sessionId={tabId}
      initialUrl={initialUrl}
      onTitleChange={handleTitleChange}
    />
  );
}