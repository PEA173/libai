/**
 * ElectronWebview.tsx — 桌面壳里的页面视图 = 真 Chromium（<webview>）的**槽位**
 *
 * 为什么不继续用 canvas：屏幕流只是「像素」，没有选中文字、没有浏览器右键菜单、
 * 没有视频解码、也没有输入法候选框的定位——用户的原话是「必须和真正的浏览器一样」，
 * 那唯一解就是把页面交给 Chromium 自己渲染。
 *
 * 为什么这个组件只画一个「槽位」而不自己挂 webview（T-331 改）：标签是路由，切走就卸载，
 * 原来把 <webview> 挂在组件里 ⇒ 切标签即销毁 ⇒ 切回来重新加载。现在 webview 常驻在
 * webviewPool 的固定覆盖层里（不随路由卸载），这里只负责：
 *   1. 把宿主 div 的矩形同步到本槽位（布局变了就跟着变）；
 *   2. 切走时 display:none（guest 照活），切回时再显示；
 *   3. 把 pool 给的控制柄交回 BrowserEngine（地址栏/前进后退/查找都靠它）。
 */
import { useEffect, useRef } from 'react';
import type { BrowserPageState } from '@/api/webBrowser';
import {
  WEBVIEW_PARTITION,
  getWebviewPool,
  type WebviewController,
  type WebviewFrame,
} from './webviewPool';

export { WEBVIEW_PARTITION };
export type { WebviewController };

/** 结构类型而不是 React.MutableRefObject：React 19 的 ref 类型名在变，这里不跟它绑 */
export interface WebviewControllerRef {
  current: WebviewController | null;
}

export interface ElectronWebviewProps {
  sessionId: string;
  initialUrl?: string;
  /** 页面状态变化（导航 / 标题 / 加载 / 前进后退可用性）→ 交给 BrowserEngine 同步 UI */
  onState: (state: BrowserPageState) => void;
  /** 加载失败（-3 = 用户自己中断，不报） */
  onLoadFail?: (message: string) => void;
  controller: WebviewControllerRef;
  /**
   * 槽位是否可见（T-341）。webview 常驻在一层固定覆盖层里，**画在 React 树之外**：
   * 起始页即使 z-index 再高也压不住它，只会被它整块盖住 —— 用户看到的就是
   * 「新标签是一片 about:blank」。所以起始页要显示时，必须把 guest 藏起来。
   */
  visible?: boolean;
}

/** 槽位矩形 → 常驻宿主 div 的位置（只取整数像素，避免亚像素抖动引起重排） */
function frameOf(el: HTMLElement): WebviewFrame | null {
  if (typeof el.getBoundingClientRect !== 'function') return null;
  const rect = el.getBoundingClientRect();
  if (!rect || rect.width < 1 || rect.height < 1) return null;
  return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
}

export default function ElectronWebview({
  sessionId,
  initialUrl = '',
  onState,
  onLoadFail,
  controller,
  visible = true,
}: ElectronWebviewProps) {
  const slotRef = useRef<HTMLDivElement | null>(null);
  const visibleRef = useRef(visible);
  visibleRef.current = visible;
  /**
   * 初始地址只记「本标签第一次拿到的那个」。
   * 它是 BrowserTab 每次渲染现算的（pending → ?url= → 已保存地址），浏览过程中会跟着变；
   * 若直接进 effect 依赖，每变一次就要把 guest 藏起来再亮一次（页面闪一下），
   * 而 acquire 只在 guest 不存在时才用这个值 —— 运行时更新它没有任何意义。
   */
  const initialUrlRef = useRef<{ sessionId: string; url: string }>({ sessionId, url: initialUrl });
  if (initialUrlRef.current.sessionId !== sessionId) {
    initialUrlRef.current = { sessionId, url: initialUrl };
  }
  const stateCb = useRef(onState);
  stateCb.current = onState;
  const failCb = useRef(onLoadFail);
  failCb.current = onLoadFail;

  useEffect(() => {
    const slot = slotRef.current;
    const pool = getWebviewPool();
    const acquired = pool.acquire(
      sessionId,
      {
        onState: (next) => stateCb.current(next),
        onLoadFail: (message) => failCb.current?.(message),
      },
      initialUrlRef.current.url,
    );
    controller.current = acquired;
    pool.setVisible(sessionId, visibleRef.current);

    let raf = 0;
    let retries = 0;
    const sync = () => {
      const frame = slot ? frameOf(slot) : null;
      if (!frame && slot && retries < 60) {
        // 首帧布局可能还没算完（标签页刚挂上）：下一帧继续量，最多约 1 秒
        retries += 1;
        raf = requestAnimationFrame(sync);
        return;
      }
      pool.setFrame(sessionId, frame);
    };
    sync();

    const host = slot?.parentElement ?? null;
    const resizeObserver =
      typeof ResizeObserver === 'function' && slot ? new ResizeObserver(() => sync()) : null;
    if (resizeObserver && slot) resizeObserver.observe(slot);
    if (host) resizeObserver?.observe(host);
    window.addEventListener('resize', sync);
    // 应用内部的滚动容器不算 window scroll，必须用捕获阶段才能收到
    document.addEventListener('scroll', sync, true);

    return () => {
      if (raf) cancelAnimationFrame(raf);
      resizeObserver?.disconnect();
      window.removeEventListener('resize', sync);
      document.removeEventListener('scroll', sync, true);
      controller.current = null;
      // 关键：**不销毁** webview，只是藏起来 —— 切回来时页面还在，状态没丢。
      // 真销毁只发生在「标签被关掉」这一条路上（webviewPool 订阅 useEditorTabsStore）；
      // 没有「超上限回收」，开多少标签都不重载。
      pool.setVisible(sessionId, false);
    };
  }, [controller, sessionId]);

  /* 可见性单独一条：起始页 ↔ 网页之间的切换不改槽位几何，只改 guest 的显隐 */
  useEffect(() => {
    if (!controller.current) return;
    getWebviewPool().setVisible(sessionId, visible);
  }, [controller, sessionId, visible]);

  return (
    <div
      ref={slotRef}
      data-lizui-webview-host="1"
      data-lizui-webview-visible={visible ? '1' : '0'}
      style={{ position: 'absolute', inset: 0, background: 'var(--ds-canvas)' }}
    />
  );
}
