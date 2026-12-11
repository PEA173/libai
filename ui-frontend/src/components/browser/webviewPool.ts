/**
 * webviewPool.ts — 内置浏览器标签的「常驻层 + 全量保活」
 *
 * 为什么要有这一层（T-328 实测缺口）：标签原来是路由，切走就卸载 BrowserEngine，
 * <webview> 跟着被销毁，切回来是重新加载——滚动位置、表单内容、正在播的视频、
 * 页面里的 JS 状态全部丢。真浏览器不会这样，所以必须让 webview 活在一个**不随路由
 * 卸载的容器**里。
 *
 * 为什么不用「把 webview 挪进挪出」：Electron 的 <webview> 一旦离开文档或被重新
 * appendChild，guest 进程就重来一次（等同刷新）。所以这里反着来——
 *   · 每个标签的宿主 div 从创建起就常驻在 body 下的一层固定覆盖层（#lizui-webview-layer）；
 *   · 标签页只提供一个「槽位」，把宿主 div 的矩形同步到槽位矩形上；
 *   · 切走 = 保持 display:block，通过 visibility:hidden + opacity:0 + pointer-events:none + 移出视口隐藏（guest 合成层不断层），切回 = 恢复可见（状态原样）。
 *   · 只有标签被关掉（useEditorTabsStore 里没了这个 key）才真的销毁。
 *
 * 不设存活上限（2026-12-12 用户要求「无论开多少标签都不重载」）：
 * 以前超过 6 个就按「最久未用且不可见」销毁一个，用户切回那个标签等于重新加载 ——
 * 滚动位置、填了一半的表单、正在播的视频、页面里的 JS 状态全丢，这跟真浏览器不一样，
 * 也不符合「标签还开着，页面就该还在」。现在**没有任何回收路径**：
 *   · 存活数只增不减，直到对应标签被关掉（store 里没了这个 key）才真销毁；
 *   · 代价是内存（每个 webview 一个 Chromium guest），由用户自己关标签来收；
 *   · 超过 WEBVIEW_MEMORY_WARN_AT 只在控制台提示一次，不拦、不卸、不重载。
 */
import type { BrowserPageState } from '@/api/webBrowser';
import { DS_Z } from '@/design-system/tokens/layers';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import {
  isPdfContentType,
  isPdfUrl,
  isPdfViewerUrl,
  pdfViewerPageUrl,
  resolveAppOrigin,
} from './pdfDetect';

/** 固定分区：cookie / localStorage 跟着它持久化，「关掉标签再开仍登录」靠这条 */
export const WEBVIEW_PARTITION = 'persist:lizui-browser';
/**
 * 只在控制台提示的软阈值：存活 webview 超过这个数，说明内存压力不小。
 * **不触发任何回收**——用户要求「开多少标签都不重载」，这里仅做诊断可见性。
 */
export const WEBVIEW_MEMORY_WARN_AT = 16;
/** 常驻层 id：调试与冒烟可据此确认 webview 不在路由树里 */
export const WEBVIEW_LAYER_ID = 'lizui-webview-layer';

export interface SelectedTextRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export interface SelectedTextResult {
  text: string;
  url?: string;
  title?: string;
  rect?: SelectedTextRect | null;
}

export interface WebviewController {
  loadURL(url: string): void;
  goBack(): void;
  goForward(): void;
  reload(ignoreCache?: boolean): void;
  stop(): void;
  getURL(): string;
  getTitle(): string;
  canGoBack(): boolean;
  canGoForward(): boolean;
  findInPage(query: string, backwards?: boolean): void;
  stopFindInPage(): void;
  setZoom(factor: number): void;
  focus(): void;
  setAudioMuted?(muted: boolean): void;
  isAudioMuted?(): boolean;
  executeJavaScript?<T = unknown>(code: string): Promise<T>;
  /** 真实 Chromium 输入事件（Enter/Tab 等默认行为不能靠合成 KeyboardEvent 替代） */
  sendInputEvent?(event: Record<string, unknown>): Promise<void> | void;
  getSelectedText?(): Promise<SelectedTextResult>;
}

export interface WebviewFrame {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface PoolCallbacks {
  onState: (state: BrowserPageState) => void;
  onLoadFail?: (message: string) => void;
}

type WebviewElement = HTMLElement & Record<string, unknown>;

interface PoolEntry {
  sessionId: string;
  host: HTMLDivElement;
  webview: WebviewElement | null;
  controller: WebviewController | null;
  detach: (() => void) | null;
  callbacks: PoolCallbacks;
  lastUsedAt: number;
  visible: boolean;
  /** 最近一次真实 URL（只在常驻层异常重建时用来恢复，正常切换标签不会用到） */
  lastUrl: string;
  /** 从查看器页反查出来的原始 PDF 地址：地址栏显示它，而不是查看器页地址 */
  pdfSource: string;
  /** 防止「嗅探到 PDF → 跳查看器 → 再嗅探」打转 */
  sniffToken: number;
}

/** 调试/测试用的池内条目快照（不含 DOM 引用，避免被外部持有） */
export interface WebviewPoolEntrySnapshot {
  sessionId: string;
  lastUsedAt: number;
  visible: boolean;
  /** 当前是否真的挂着一个 webview */
  live: boolean;
}

/**
 * 调 webview 的方法。jsdom 里 <webview> 只是 HTMLUnknownElement（没有这些方法），
 * 单测要能跑，所以每次调用都先看它是不是函数 —— 这也是真机上「dom-ready 之前调
 * loadURL 会抛」的同一道防线。
 */
function callOn(el: WebviewElement, name: string, args: unknown[] = []): unknown {
  const fn = el[name];
  if (typeof fn !== 'function') return undefined;
  try {
    return (fn as (...a: unknown[]) => unknown).apply(el, args);
  } catch (e) {
    console.error(`[webview] ${name} 调用失败:`, e);
    return undefined;
  }
}

export class BrowserWebviewPool {
  private entries = new Map<string, PoolEntry>();
  private seenTabs = new Set<string>();
  private layer: HTMLDivElement | null = null;
  private tabUnsub: (() => void) | null = null;
  /** 是否已经提示过内存压力（只提示一次，之后开更多标签也不再刷控制台） */
  private warnedMemory = false;

  /** 常驻层：body 直属的固定覆盖层，切路由不会动它 */
  private ensureLayer(doc: Document): HTMLDivElement {
    if (this.layer && this.layer.isConnected) return this.layer;
    const existing = doc.getElementById(WEBVIEW_LAYER_ID) as HTMLDivElement | null;
    if (existing) {
      this.layer = existing;
      return existing;
    }
    const layer = doc.createElement('div');
    layer.id = WEBVIEW_LAYER_ID;
    // 覆盖层本身不吃鼠标事件，只有里面的宿主 div 吃 —— 否则整个应用点不动
    layer.style.cssText = [
      'position:fixed',
      'inset:0',
      'pointer-events:none',
      `z-index:${DS_Z.fab}`,
    ].join(';');
    doc.body.appendChild(layer);
    this.layer = layer;
    return layer;
  }

  /** 标签被关掉 → 真销毁；标签仍在只是切走 → 一律不动 */
  private watchTabs(): void {
    if (this.tabUnsub) return;
    try {
      this.tabUnsub = useEditorTabsStore.subscribe((state) => {
        const keys = new Set(state.tabs.map((t) => t.key));
        for (const key of keys) this.seenTabs.add(key);
        for (const id of Array.from(this.entries.keys())) {
          if (this.seenTabs.has(id) && !keys.has(id)) this.release(id);
        }
        // 响应标签页静音状态
        for (const tab of state.tabs) {
          const entry = this.entries.get(tab.key);
          if (entry && entry.webview) {
            const muted = Boolean(tab.muted);
            callOn(entry.webview, 'setAudioMuted', [muted]);
            const code = `document.querySelectorAll('audio,video').forEach(function(el){el.muted=${muted};});`;
            callOn(entry.webview, 'executeJavaScript', [code]);
          }
        }
      });
    } catch (e) {
      console.error('[webviewPool] 订阅标签 store 失败:', e);
    }
  }

  private ensureEntry(sessionId: string, doc: Document, callbacks: PoolCallbacks): PoolEntry {
    const found = this.entries.get(sessionId);
    if (found) {
      found.callbacks = callbacks;
      return found;
    }
    const layer = this.ensureLayer(doc);
    const host = doc.createElement('div');
    host.setAttribute('data-lizui-webview-slot', sessionId);
    // Electron <webview> 不可用 display:none 隐藏（会销毁/丢失 Chromium guest 合成表面导致切回白屏）；
    // 始终保持 display:block，隐藏时通过 visibility + opacity + pointerEvents + 移出视口实现保活。
    host.style.cssText = 'position:absolute;display:block;visibility:hidden;opacity:0;pointer-events:none;transform:translate3d(-200vw,0,0);';
    layer.appendChild(host);
    const entry: PoolEntry = {
      sessionId,
      host,
      webview: null,
      controller: null,
      detach: null,
      callbacks,
      lastUsedAt: Date.now(),
      visible: false,
      lastUrl: '',
      pdfSource: '',
      sniffToken: 0,
    };
    this.entries.set(sessionId, entry);
    if (useEditorTabsStore.getState().tabs.some((t) => t.key === sessionId)) {
      this.seenTabs.add(sessionId);
    }
    this.watchTabs();
    return entry;
  }

  private snapshot(): WebviewPoolEntrySnapshot[] {
    return Array.from(this.entries.values()).map((e) => ({
      sessionId: e.sessionId,
      lastUsedAt: e.lastUsedAt,
      visible: e.visible,
      live: Boolean(e.webview),
    }));
  }

  private destroyWebview(entry: PoolEntry): void {
    entry.sniffToken += 1;
    if (entry.detach) {
      entry.detach();
      entry.detach = null;
    }
    entry.webview = null;
    entry.controller = null;
  }

  /** 目标 URL → 真的要加载的 URL（PDF 换成本应用自己的查看器页） */
  private resolveTarget(entry: PoolEntry, url: string): string {
    if (!isPdfUrl(url)) return url;
    const origin = resolveAppOrigin(entry.host.ownerDocument?.defaultView?.location);
    const viewer = pdfViewerPageUrl(url, { origin, proxy: true });
    if (!viewer) return url;
    entry.pdfSource = url;
    return viewer;
  }

  private createWebview(entry: PoolEntry, url: string): void {
    const doc = entry.host.ownerDocument;
    const el = doc.createElement('webview') as WebviewElement;
    /**
     * allowpopups 必须**写**（属性存在即开启），这不是「让 webview 自己弹窗」：
     * Electron 45 实测（desktop/_smoke.log）—— 不写这个属性时 target=_blank / window.open
     * 会被 webview 在内部直接掐掉，主进程的 setWindowOpenHandler 根本收不到请求，
     * 表现就是「点链接没反应」；写了之后请求会交到主进程，而主进程一律 deny + 转成
     * 应用内新标签（desktop/main.mjs 的 applyContentsPolicy），系统窗口仍然不会出现。
     */
    el.setAttribute('allowpopups', '');
    el.setAttribute('partition', WEBVIEW_PARTITION);
    el.setAttribute('src', url || 'about:blank');
    el.style.cssText =
      'position:absolute;inset:0;width:100%;height:100%;display:inline-flex;background:var(--ds-canvas);';

    const readUrl = () => String(callOn(el, 'getURL') ?? '');
    const readTitle = () => String(callOn(el, 'getTitle') ?? '');
    /**
     * 静默读 URL：dom-ready 之前 Electron 的 getURL() 会抛
     * 「The WebView must be attached to the DOM and the dom-ready event emitted」。
     * 上层判定「空白页」用的就是这个值，所以这里不能抛、也不能瞎猜，只如实返回 ''。
     */
    const readUrlQuiet = () => {
      const fn = el['getURL'];
      if (typeof fn !== 'function') return '';
      try {
        const u = (fn as () => unknown).call(el);
        return typeof u === 'string' ? u : '';
      } catch {
        return '';
      }
    };

    let loading = false;
    let domReady = false;
    /** 最近一次真实地址（entry.lastUrl 的本地别名，便于 emit 内部兜底） */
    const emit = () => {
      const rawUrl = readUrlQuiet();
      // 还没 dom-ready 就读不到地址（日志里那串 getURL 调用失败就是它）。
      // 此时**不许**推「空页面」：上层会把正在看的网页判成空白页，把起始页盖回来。
      if (!domReady && !rawUrl) return;
      // 极端情况（崩溃/中止）读不到地址：沿用上一次真实地址，不把画面打回空白
      const effectiveUrl = rawUrl || entry.lastUrl;
      entry.lastUrl = effectiveUrl || entry.lastUrl;
      const showingViewer = isPdfViewerUrl(effectiveUrl);
      const displayUrl = showingViewer && entry.pdfSource ? entry.pdfSource : effectiveUrl;
      const title = readTitle();
      entry.callbacks.onState({
        session_id: entry.sessionId,
        url: displayUrl,
        title: title || (showingViewer ? entry.pdfSource.split('/').pop() || '' : ''),
        loading,
        can_go_back: Boolean(callOn(el, 'canGoBack')),
        can_go_forward: Boolean(callOn(el, 'canGoForward')),
        viewport_w: 0,
        viewport_h: 0,
      });
    };

    /**
     * 第二条 PDF 判定路：后缀不叫 .pdf 但文档就是 application/pdf（重定向、下载口、
     * 带查询串的站内 PDF）。Chromium 在壳里没有 PDFium 插件，这类页面会是一片空白，
     * 所以导航完立刻问一句 document.contentType，是 PDF 就换成查看器页。
     */
    const sniffPdf = () => {
      const current = readUrl();
      if (!current || isPdfViewerUrl(current)) return;
      const token = ++entry.sniffToken;
      const pending = callOn(el, 'executeJavaScript', ['document.contentType']) as
        | Promise<unknown>
        | undefined;
      if (!pending || typeof pending.then !== 'function') return;
      pending
        .then((contentType) => {
          if (token !== entry.sniffToken || entry.webview !== el) return;
          if (!isPdfContentType(String(contentType ?? ''))) return;
          entry.pdfSource = current;
          const origin = resolveAppOrigin(entry.host.ownerDocument?.defaultView?.location);
          const viewer = pdfViewerPageUrl(current, { origin, proxy: true });
          if (viewer) callOn(el, 'loadURL', [viewer]);
        })
        .catch(() => undefined);
    };

    // Electron 把这些字段直接挂在事件对象上（ev.title / ev.errorCode…）；
    // 测试桩照同一形状造事件，所以这里读的都是「事件的直接字段」。
    const onStartLoading = () => {
      loading = true;
      emit();
    };
    const onStopLoading = () => {
      loading = false;
      emit();
    };
    const onDomReady = () => {
      domReady = true;
      emit();
      sniffPdf();
    };
    const onNavigate = () => {
      emit();
      sniffPdf();
    };
    const onTitleUpdated = (ev: Event) => {
      const title = (ev as unknown as { title?: string }).title;
      if (typeof title === 'string' && title) emit();
    };
    const onFailLoad = (ev: Event) => {
      loading = false;
      emit();
      const detail = ev as unknown as { errorCode?: number; errorDescription?: string };
      if (detail.errorCode === -3) return; // ERR_ABORTED：用户自己中断，不是错误
      const desc = typeof detail.errorDescription === 'string' ? detail.errorDescription : '';
      entry.callbacks.onLoadFail?.(desc || '页面打开失败，请稍后再试');
    };

    const listeners: Array<[string, EventListener]> = [
      ['dom-ready', onDomReady as EventListener],
      ['did-start-loading', onStartLoading as EventListener],
      ['did-stop-loading', onStopLoading as EventListener],
      ['did-navigate', onNavigate as EventListener],
      ['did-navigate-in-page', onNavigate as EventListener],
      ['page-title-updated', onTitleUpdated as EventListener],
      ['did-fail-load', onFailLoad as EventListener],
    ];
    for (const [name, fn] of listeners) el.addEventListener(name, fn);

    entry.host.appendChild(el);
    entry.webview = el;
    entry.detach = () => {
      for (const [name, fn] of listeners) el.removeEventListener(name, fn);
      el.remove();
    };
    entry.controller = {
      loadURL: (next) => {
        if (!next) return;
        const target = this.resolveTarget(entry, next);
        if (readUrl() === target) return;
        if (callOn(el, 'loadURL', [target]) === undefined) el.setAttribute('src', target);
      },
      goBack: () => void callOn(el, 'goBack'),
      goForward: () => void callOn(el, 'goForward'),
      reload: (ignoreCache = false) =>
        void callOn(el, ignoreCache ? 'reloadIgnoringCache' : 'reload'),
      stop: () => void callOn(el, 'stop'),
      getURL: readUrl,
      getTitle: readTitle,
      canGoBack: () => Boolean(callOn(el, 'canGoBack')),
      canGoForward: () => Boolean(callOn(el, 'canGoForward')),
      findInPage: (query, backwards = false) =>
        void callOn(el, 'findInPage', [query, { forward: !backwards }]),
      stopFindInPage: () => void callOn(el, 'stopFindInPage', ['clearSelection']),
      setZoom: (factor) => void callOn(el, 'setZoomFactor', [factor]),
      focus: () => void callOn(el, 'focus'),
      setAudioMuted: (muted) => void callOn(el, 'setAudioMuted', [muted]),
      isAudioMuted: () => Boolean(callOn(el, 'isAudioMuted')),
      executeJavaScript: async <T = unknown>(code: string): Promise<T> => {
        try {
          const res = await (callOn(el, 'executeJavaScript', [code]) as Promise<T> | undefined);
          return res as T;
        } catch {
          return null as unknown as T;
        }
      },
      sendInputEvent: async (event: Record<string, unknown>) => {
        await callOn(el, 'sendInputEvent', [event]);
      },
      getSelectedText: async (): Promise<SelectedTextResult> => {
        try {
          const res = await (callOn(el, 'executeJavaScript', [
            `(() => {
              const s = window.getSelection ? window.getSelection() : null;
              const text = s ? s.toString().trim() : '';
              let rect = null;
              if (s && s.rangeCount > 0 && text) {
                const r = s.getRangeAt(0).getBoundingClientRect();
                if (r && (r.width > 0 || r.height > 0)) {
                  rect = {
                    left: r.left,
                    top: r.top,
                    right: r.right,
                    bottom: r.bottom,
                    width: r.width,
                    height: r.height,
                  };
                }
              }
              return {
                text,
                url: window.location.href,
                title: document.title || '',
                rect,
              };
            })()`,
          ]) as Promise<SelectedTextResult> | undefined);
          return res || { text: '' };
        } catch {
          return { text: '' };
        }
      },
    };
    emit();
  }

  /**
   * 取一个标签的 webview（没有就建）。第一次给 initialUrl；后续再取一律不动页面 ——
   * 「切回来还是原来那一页」就是靠这条，而不是靠 store 里存网址再重新加载。
   *
   * 2026-12-12：这里**不再销毁任何别的标签**。以前到 6 个就按 LRU 卸一个，
   * 用户切回来等于重新加载（滚动位置、表单、播放进度全丢）。现在开到第 N 个也只是
   * 再建一个 guest，已有的一个都不动；只有标签被关掉才走 release() 真销毁。
   */
  acquire(sessionId: string, callbacks: PoolCallbacks, initialUrl = ''): WebviewController | null {
    const doc = typeof document === 'undefined' ? null : document;
    if (!doc || !doc.body) return null;
    const entry = this.ensureEntry(sessionId, doc, callbacks);
    const layer = this.ensureLayer(doc);
    /**
     * 自愈：常驻层被重建过（HMR / 渲染层重载 / 有人清了 body 子节点）时，老宿主是游离节点，
     * 挂在它上面的 <webview> 等于脱了文档 —— getURL 一直抛、画面也回不来，
     * 用户看到的就是「标签切回来变成一片空白/起始页」，而且永远不会自恢复。
     * 这里把宿主挂回当前层，并把 guest 重建到**最近一次真实地址**（不是最初的地址）。
     *
     * 注意：这条重建只针对「宿主已经不在文档里」这一种异常，且用的是最近地址；
     * 正常切换标签不会走到这里（宿主一直挂在常驻层上）。
     */
    if (entry.host.parentElement !== layer) {
      layer.appendChild(entry.host);
      console.info(
        '[webviewPool] 常驻层重建，宿主已挂回，按最近地址重建 guest:',
        sessionId,
        entry.lastUrl || initialUrl || 'about:blank',
      );
      if (entry.webview) this.destroyWebview(entry);
    }
    if (!entry.webview) {
      this.createWebview(entry, entry.lastUrl || initialUrl || 'about:blank');
      this.noticeMemoryIfCrowded();
    }
    entry.lastUsedAt = Date.now();
    return entry.controller;
  }

  /**
   * 标签开很多时的诊断提示：只说事实，不做任何卸载。
   * 整个池生命周期只提示一次，之后开更多标签也不再刷控制台。
   */
  private noticeMemoryIfCrowded(): void {
    const live = this.liveCount();
    if (live < WEBVIEW_MEMORY_WARN_AT || this.warnedMemory) return;
    this.warnedMemory = true;
    console.info(
      `[webviewPool] 当前有 ${live} 个内置浏览器标签同时存活（不会自动重载，也不回收）；` +
        '内存占用会随标签数上升，关掉不用的标签即可释放。',
    );
  }

  /** 统一更新宿主可见性（严禁对 Electron <webview> 使用 display:none，避免切换标签后白屏） */
  private applyHostVisibility(entry: PoolEntry, show: boolean): void {
    entry.host.style.display = 'block';
    entry.host.style.visibility = show ? 'visible' : 'hidden';
    entry.host.style.opacity = show ? '1' : '0';
    entry.host.style.pointerEvents = show ? 'auto' : 'none';
    entry.host.style.transform = show ? 'none' : 'translate3d(-200vw,0,0)';
  }

  /** 显示/隐藏：保持 display:block + visibility 切换，webview guest 合成层不断层不白屏 */
  setVisible(sessionId: string, visible: boolean): void {
    const entry = this.entries.get(sessionId);
    if (!entry) return;
    entry.visible = visible;
    if (visible) entry.lastUsedAt = Date.now();
    this.applyHostVisibility(entry, visible);
  }

  /** 把常驻宿主 div 摆到标签页槽位的矩形上（槽位随布局变，这里跟着同步） */
  setFrame(sessionId: string, frame: WebviewFrame | null): void {
    const entry = this.entries.get(sessionId);
    if (!entry) return;
    if (!frame || frame.width < 1 || frame.height < 1) {
      this.applyHostVisibility(entry, false);
      return;
    }
    entry.host.style.left = `${Math.round(frame.left)}px`;
    entry.host.style.top = `${Math.round(frame.top)}px`;
    entry.host.style.width = `${Math.round(frame.width)}px`;
    entry.host.style.height = `${Math.round(frame.height)}px`;
    if (entry.visible) this.applyHostVisibility(entry, true);
  }

  /** 真销毁：只有标签被关掉（或退出、Reset）才会走到这里，没有「超限回收」这条路 */
  release(sessionId: string): void {
    const entry = this.entries.get(sessionId);
    if (!entry) return;
    this.destroyWebview(entry);
    entry.host.remove();
    this.entries.delete(sessionId);
    this.seenTabs.delete(sessionId);
  }

  has(sessionId: string): boolean {
    return this.entries.has(sessionId);
  }

  /** 当前存活的 webview 数量（报告里的保活数字就用它） */
  liveCount(): number {
    return Array.from(this.entries.values()).filter((e) => e.webview).length;
  }

  /** 只给测试/调试看的快照 */
  inspect(): WebviewPoolEntrySnapshot[] {
    return this.snapshot();
  }

  reset(): void {
    for (const id of Array.from(this.entries.keys())) this.release(id);
    this.warnedMemory = false;
    if (this.tabUnsub) {
      this.tabUnsub();
      this.tabUnsub = null;
    }
    this.seenTabs.clear();
    if (this.layer) {
      this.layer.remove();
      this.layer = null;
    }
  }
}

let pool: BrowserWebviewPool | null = null;

export function getWebviewPool(): BrowserWebviewPool {
  if (!pool) pool = new BrowserWebviewPool();
  return pool;
}

/** 单测之间必须清干净：池是模块级单例，用例隔离靠它 */
export function resetWebviewPool(): void {
  if (pool) pool.reset();
  pool = null;
}
