/**
 * viewer.ts — 应用自己的 PDF 查看器（pdf.js 渲染 + 文本层）
 *
 * 为什么要有它：Electron 45 里没有 Chrome 的 PDFium 阅读器（T-328 实测：webview 打开
 * application/pdf，document.embeds === 0；对照组普通 BrowserWindow + plugins:true 也是 0），
 * 而用户要的是「和真浏览器一样」，所以 PDF 必须由应用自己画出来。
 *
 * 四条硬约束：
 *   1. pdf.js **不进首屏 bundle**：本文件是独立入口（ui-frontend/pdf-viewer.html）里的
 *      一块，且 pdfjs 走 dynamic import —— 只有真的遇到 PDF 才会去拉那两个 chunk。
 *   2. 离线可用：不引任何 CDN，cmaps / standard_fonts / wasm 由 vite 从 pdfjs-dist 里
 *      拷进构建产物（见 vite.config.ts 的 pdfjsAssets 插件）。
 *   3. 不许白屏：取字节失败、pdf.js 加载失败、PDF 解析失败，都落到「中性提示 + 下载」——
 *      文案是人话，不回显错误码/文件名/内部开关名（界面文案纪律）。
 *   4. 文本层是**增强**不是前提：每个页面画布之上叠一层 pdf.js 的 TextLayer（可选中/可复制/
 *      可页内查找）。文本层建不出来（扫描件、加密、字体异常）就静默退回纯画布，只在工具栏
 *      标一句「本页无文字层」，绝不因此崩掉或白屏。
 *
 * 性能取向：**只给当前这一步真正显示的页面建文本层**（一次一页），翻页/缩放时旧的整层丢掉重建，
 * 不会把整份 PDF 的文字都铺到 DOM 里。
 */
import {
  PDF_VIEWER_DOWNLOAD,
  PDF_VIEWER_FETCH_FAILED,
  PDF_VIEWER_FIND_NEXT,
  PDF_VIEWER_FIND_PLACEHOLDER,
  PDF_VIEWER_FIND_PREV,
  PDF_VIEWER_LOADING,
  PDF_VIEWER_MISSING,
  PDF_VIEWER_NAME_FALLBACK,
  PDF_VIEWER_NEXT_PAGE,
  PDF_VIEWER_NO_TEXT,
  PDF_VIEWER_PARSE_FAILED,
  PDF_VIEWER_PREV_PAGE,
  PDF_VIEWER_PRINT,
  PDF_VIEWER_READER_FAILED,
  PDF_VIEWER_RETRY,
  PDF_VIEWER_ZOOM_IN,
  PDF_VIEWER_ZOOM_OUT,
  pdfFindCounter,
} from '@/design-system/copy/plainCopy';

/** pdf.js 的静态资源（cmaps/standard_fonts/wasm）在构建产物里的位置 */
const PDFJS_ASSET_BASE = '/pdfjs-assets/';

export interface PdfViewerParams {
  /** 取字节的地址：桌面壳里是 lizui-pdf://（主进程代取，绕开 CORS），Web 里就是原地址 */
  src: string;
  /** 标题与下载文件名 */
  name: string;
}

/** 查看器页的查询串 → 参数（纯函数，单测钉住） */
export function readViewerParams(search: string): PdfViewerParams {
  const params = new URLSearchParams(search || '');
  const src = (params.get('src') || '').trim();
  const name = (params.get('name') || '').trim();
  return { src, name: name || PDF_VIEWER_NAME_FALLBACK };
}

/** 页码文案：「3 / 12」；总页数未知时只给页码 */
export function pageLabel(page: number, total: number): string {
  const p = Math.max(1, Math.floor(page || 1));
  const t = Math.max(0, Math.floor(total || 0));
  return t > 0 ? p + ' / ' + t : String(p);
}

export const MIN_ZOOM = 0.5;
export const MAX_ZOOM = 3;
export const ZOOM_STEP = 0.25;

/** 缩放钳制到 50%~300%，并消掉浮点误差（1.0000000000000002 这种） */
export function clampZoom(zoom: number): number {
  const value = Number.isFinite(zoom) ? zoom : 1;
  const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
  return Math.round(clamped * 100) / 100;
}

/** 页面上叠出来的文本层：可选中、可复制、可查找 */
export const TEXT_LAYER_CLASS = 'textLayer';
export const TEXT_LAYER_EXTRA_CLASS = 'pdfv-textlayer';
/** 查找命中 / 当前命中 的类名（样式在 pdf-viewer.html 里，色值走令牌变量） */
export const HIT_CLASS = 'pdfv-hit';
export const HIT_CURRENT_CLASS = 'pdfv-hit-current';

/** pdf.js 的最小结构类型：只声明本查看器真正用到的那几个成员，不跟着上游改版跑 */
export interface PdfViewportLike {
  width: number;
  height: number;
  /** pdf.js 的真实 viewport 一定有；桩件可以不写（写不出就按 1 处理） */
  scale?: number;
}
export interface PdfRenderTaskLike {
  promise: Promise<void>;
  cancel?: () => void;
}
export interface PdfTextContentLike {
  items: Array<Record<string, unknown>>;
}
export interface PdfTextLayerLike {
  render(): Promise<unknown>;
  cancel?: () => void;
}
export interface PdfTextLayerCtor {
  new (params: { textContentSource: unknown; container: HTMLElement; viewport: unknown }): PdfTextLayerLike;
}
export interface PdfPageLike {
  getViewport(params: { scale: number }): PdfViewportLike;
  render(params: Record<string, unknown>): PdfRenderTaskLike;
  getTextContent?(params?: Record<string, unknown>): Promise<PdfTextContentLike>;
}
export interface PdfDocumentLike {
  numPages: number;
  getPage(index: number): Promise<PdfPageLike>;
  /** pdf.js 6 的文档代理上没有 destroy，收摊要落在 loadingTask 上（见 PdfLoadingTaskLike） */
  destroy?(): Promise<void>;
}
/** getDocument 的返回值：解析结果在 promise，收摊在 destroy */
export interface PdfLoadingTaskLike {
  promise: Promise<PdfDocumentLike>;
  destroy?(): Promise<void>;
}
export interface PdfJsModuleLike {
  getDocument(params: Record<string, unknown>): PdfLoadingTaskLike;
  GlobalWorkerOptions: { workerSrc: string };
  /** pdf.js 6 才有的文本层；缺它就退化成纯画布（不报错） */
  TextLayer?: PdfTextLayerCtor;
}

export interface PdfViewerDeps {
  search?: string;
  /** 注入点：测试里替换掉动态 import，就能在不装 pdf.js 的环境里跑失败路径 */
  loadPdfJs?: () => Promise<PdfJsModuleLike>;
  /** 注入点：取 PDF 字节 */
  fetchBytes?: (url: string) => Promise<ArrayBuffer>;
}

/** 中性文案：只说不成功，不说内部原因（界面文案纪律）；字都在 plainCopy 里 */
export const VIEWER_COPY = {
  fetchFailed: PDF_VIEWER_FETCH_FAILED,
  readerFailed: PDF_VIEWER_READER_FAILED,
  parseFailed: PDF_VIEWER_PARSE_FAILED,
  missing: PDF_VIEWER_MISSING,
  loading: PDF_VIEWER_LOADING,
  retry: PDF_VIEWER_RETRY,
  download: PDF_VIEWER_DOWNLOAD,
};

export type ViewerErrorCode = 'fetch' | 'reader' | 'parse' | 'params';

/** 当前页文本层的三态：有文字 / 本页没有文字层 / 还没画出页面 */
export type TextLayerState = 'ready' | 'none';

/** 最近一次打开（或翻页/缩放）的耗时，单位毫秒；性能验收与冒烟读它 */
export interface ViewerTimings {
  /** 取字节 */
  fetch: number;
  /** pdf.js 解析文档 */
  parse: number;
  /** 画布渲染 */
  canvas: number;
  /** 文本层渲染（0 = 本页没有文本层） */
  text: number;
  /** 从开始打开到可读的总耗时 */
  total: number;
}

export interface ViewerState {
  status: 'loading' | 'ready' | 'error';
  pages: number;
  page: number;
  zoom: number;
  error: ViewerErrorCode | '';
  text: TextLayerState;
  timings: ViewerTimings;
}

function emptyTimings(): ViewerTimings {
  return { fetch: 0, parse: 0, canvas: 0, text: 0, total: 0 };
}

/** 把查看器状态挂到 window 上：冒烟测试据它断言「页数」「文本层」「耗时」，不用猜 DOM */
export function publishViewerState(state: ViewerState): void {
  const holder = (typeof window === 'undefined' ? null : window) as unknown as Record<
    string,
    unknown
  > | null;
  if (!holder) return;
  holder.__LIZUI_PDF_STATE__ = state;
}

function nowMs(): number {
  return typeof performance !== 'undefined' && typeof performance.now === 'function'
    ? performance.now()
    : Date.now();
}

/** 默认取字节实现：先把整个 PDF 读进内存，再交给 pdf.js（也顺手给「下载」攒好了字节） */
async function defaultFetchBytes(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url, { credentials: 'include' });
  if (!response.ok) throw new Error('pdf fetch failed: ' + response.status);
  return response.arrayBuffer();
}

/**
 * 默认的 pdf.js 加载器。
 * 全部走动态 import：这两个模块只在这个函数第一次被调用时才去下载，
 * 所以首屏（以及「没遇到 PDF 的会话」）里一个字节都不带。
 */
async function defaultLoadPdfJs(): Promise<PdfJsModuleLike> {
  const pdfjs = (await import('pdfjs-dist')) as unknown as PdfJsModuleLike;
  const worker = (await import('pdfjs-dist/build/pdf.worker.min.mjs?url')) as { default: string };
  pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
  return pdfjs;
}

function make<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class PdfViewer {
  private root: HTMLElement;
  private params: PdfViewerParams;
  private loadPdfJs: () => Promise<PdfJsModuleLike>;
  private fetchBytes: (url: string) => Promise<ArrayBuffer>;
  private pdfjs: PdfJsModuleLike | null = null;
  private pdf: PdfDocumentLike | null = null;
  private loadingTask: PdfLoadingTaskLike | null = null;
  private bytes: ArrayBuffer | null = null;
  private pages = 0;
  private page = 1;
  private zoom = 1;
  private destroyed = false;
  /** 每次重画自增：慢的文本层回来时如果页码/缩放已经变了，就丢掉这一层 */
  private renderSeq = 0;
  private stage: HTMLElement | null = null;
  private pageInfo: HTMLElement | null = null;
  private zoomInfo: HTMLElement | null = null;
  private failBox: HTMLElement | null = null;
  private failText: HTMLElement | null = null;
  private downloadBtn: HTMLButtonElement | null = null;
  private retryBtn: HTMLButtonElement | null = null;
  private findBox: HTMLElement | null = null;
  private findInput: HTMLInputElement | null = null;
  private findCount: HTMLElement | null = null;
  private noTextBox: HTMLElement | null = null;
  private textLayerEl: HTMLElement | null = null;
  private textLayerTask: PdfTextLayerLike | null = null;
  private hits: HTMLElement[] = [];
  private hitIndex = -1;
  private textState: TextLayerState = 'none';
  private timings: ViewerTimings = emptyTimings();

  constructor(root: HTMLElement, deps: PdfViewerDeps = {}) {
    this.root = root;
    this.params = readViewerParams(deps.search ?? (typeof window === 'undefined' ? '' : window.location.search));
    this.loadPdfJs = deps.loadPdfJs ?? defaultLoadPdfJs;
    this.fetchBytes = deps.fetchBytes ?? defaultFetchBytes;
  }

  /** 建界面骨架：工具栏 + 画布区 + 失败兜底块（失败块默认隐藏，绝不白屏） */
  private buildShell(): void {
    this.root.replaceChildren();
    const bar = make('header', 'pdfv-bar');
    const name = make('span', 'pdfv-name', this.params.name);
    name.setAttribute('data-role', 'name');
    const actions = make('div', 'pdfv-actions');

    const prev = make('button', 'pdfv-btn', PDF_VIEWER_PREV_PAGE);
    prev.setAttribute('data-act', 'prev');
    prev.setAttribute('type', 'button');
    const next = make('button', 'pdfv-btn', PDF_VIEWER_NEXT_PAGE);
    next.setAttribute('data-act', 'next');
    next.setAttribute('type', 'button');
    this.pageInfo = make('span', 'pdfv-pageinfo');
    this.pageInfo.setAttribute('data-role', 'pageinfo');
    this.pageInfo.textContent = pageLabel(1, 0);

    const zoomOut = make('button', 'pdfv-btn', PDF_VIEWER_ZOOM_OUT);
    zoomOut.setAttribute('data-act', 'zoom-out');
    zoomOut.setAttribute('type', 'button');
    const zoomIn = make('button', 'pdfv-btn', PDF_VIEWER_ZOOM_IN);
    zoomIn.setAttribute('data-act', 'zoom-in');
    zoomIn.setAttribute('type', 'button');
    this.zoomInfo = make('span', 'pdfv-zoominfo');
    this.zoomInfo.setAttribute('data-role', 'zoom');
    this.zoomInfo.textContent = '100%';

    // 页内查找：只在「本页真的有文字层」时出现（用不了的东西不渲染）
    this.findBox = make('div', 'pdfv-find');
    this.findBox.setAttribute('data-role', 'find');
    this.findBox.hidden = true;
    this.findInput = document.createElement('input');
    this.findInput.type = 'search';
    this.findInput.className = 'pdfv-input';
    this.findInput.setAttribute('data-role', 'find-input');
    this.findInput.setAttribute('placeholder', PDF_VIEWER_FIND_PLACEHOLDER);
    this.findInput.setAttribute('aria-label', PDF_VIEWER_FIND_PLACEHOLDER);
    this.findCount = make('span', 'pdfv-findcount');
    this.findCount.setAttribute('data-role', 'find-count');
    const findPrev = make('button', 'pdfv-btn pdfv-btn-icon', PDF_VIEWER_FIND_PREV);
    findPrev.setAttribute('data-act', 'find-prev');
    findPrev.setAttribute('type', 'button');
    const findNext = make('button', 'pdfv-btn pdfv-btn-icon', PDF_VIEWER_FIND_NEXT);
    findNext.setAttribute('data-act', 'find-next');
    findNext.setAttribute('type', 'button');
    this.findBox.append(this.findInput, this.findCount, findPrev, findNext);

    // 本页没有文字层：一句中性说明（不解释成因，也不放点了没反应的按钮）
    this.noTextBox = make('span', 'pdfv-notice', PDF_VIEWER_NO_TEXT);
    this.noTextBox.setAttribute('data-role', 'no-text');
    this.noTextBox.hidden = true;

    const printBtn = make('button', 'pdfv-btn', PDF_VIEWER_PRINT);
    printBtn.setAttribute('data-act', 'print');
    printBtn.setAttribute('type', 'button');

    this.downloadBtn = make('button', 'pdfv-btn pdfv-btn-primary', VIEWER_COPY.download);
    this.downloadBtn.setAttribute('data-act', 'download');
    this.downloadBtn.setAttribute('type', 'button');

    actions.append(
      prev,
      this.pageInfo,
      next,
      zoomOut,
      this.zoomInfo,
      zoomIn,
      this.noTextBox,
      this.findBox,
      printBtn,
      this.downloadBtn,
    );
    bar.append(name, actions);

    this.stage = make('div', 'pdfv-stage');
    this.stage.setAttribute('data-role', 'stage');

    this.failBox = make('div', 'pdfv-fail');
    this.failBox.setAttribute('data-role', 'fail');
    this.failBox.hidden = true;
    this.failText = make('div', 'pdfv-fail-text');
    this.failText.setAttribute('data-role', 'fail-text');
    this.retryBtn = make('button', 'pdfv-btn', VIEWER_COPY.retry);
    this.retryBtn.setAttribute('data-act', 'retry');
    this.retryBtn.setAttribute('type', 'button');
    this.retryBtn.hidden = true;
    const failActions = make('div', 'pdfv-fail-actions');
    const failDownload = make('button', 'pdfv-btn pdfv-btn-primary', VIEWER_COPY.download);
    failDownload.setAttribute('data-act', 'download');
    failDownload.setAttribute('type', 'button');
    failActions.append(this.retryBtn, failDownload);
    this.failBox.append(this.failText, failActions);

    this.root.append(bar, this.stage, this.failBox);

    bar.addEventListener('click', (event) => {
      const act = (event.target as HTMLElement | null)?.closest('[data-act]')?.getAttribute('data-act');
      if (act) void this.runAction(act);
    });
    this.failBox.addEventListener('click', (event) => {
      const act = (event.target as HTMLElement | null)?.closest('[data-act]')?.getAttribute('data-act');
      if (act) void this.runAction(act);
    });

    this.findInput.addEventListener('input', () => this.runFind(this.findInput?.value || ''));
    this.findInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        this.stepFind(event.shiftKey ? -1 : 1);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        if (this.findInput) this.findInput.value = '';
        this.runFind('');
      }
    });
  }

  private async runAction(act: string): Promise<void> {
    if (act === 'download') {
      this.download();
      return;
    }
    if (act === 'print') {
      this.print();
      return;
    }
    if (act === 'retry') {
      await this.open();
      return;
    }
    if (act === 'find-prev') {
      this.stepFind(-1);
      return;
    }
    if (act === 'find-next') {
      this.stepFind(1);
      return;
    }
    if (!this.pdf) return;
    if (act === 'prev') await this.goTo(this.page - 1);
    else if (act === 'next') await this.goTo(this.page + 1);
    else if (act === 'zoom-in') await this.setZoom(this.zoom + ZOOM_STEP);
    else if (act === 'zoom-out') await this.setZoom(this.zoom - ZOOM_STEP);
  }

  private updateBar(): void {
    if (this.pageInfo) this.pageInfo.textContent = pageLabel(this.page, this.pages);
    if (this.zoomInfo) this.zoomInfo.textContent = Math.round(this.zoom * 100) + '%';
  }

  /** 文本层有无：有就放查找条，没有就留一句中性说明 */
  private applyTextState(hasText: boolean): void {
    this.textState = hasText ? 'ready' : 'none';
    if (this.findBox) this.findBox.hidden = !hasText;
    if (this.noTextBox) this.noTextBox.hidden = hasText;
    if (!hasText) {
      if (this.findInput) this.findInput.value = '';
      this.clearHits();
      this.updateFindCount();
    }
  }

  /** 失败兜底：中性提示 + 「有字节就能下载」，绝不是白屏 */
  private failFast(code: ViewerErrorCode, message: string): void {
    if (this.stage) this.stage.hidden = true;
    if (this.failBox) this.failBox.hidden = false;
    if (this.failText) this.failText.textContent = message;
    if (this.retryBtn) this.retryBtn.hidden = code !== 'fetch';
    // 没有字节就没有下载：宁可只留一个「重试」，也不放一个点了没反应的按钮
    const failDownload = this.failBox?.querySelector('[data-act="download"]') as HTMLElement | null;
    if (failDownload) failDownload.hidden = !this.bytes;
    publishViewerState({
      status: 'error',
      pages: 0,
      page: 0,
      zoom: this.zoom,
      error: code,
      text: 'none',
      timings: this.timings,
    });
  }

  /** 取字节 → 载入 pdf.js → 打开文档 → 画第一页 */
  async open(): Promise<void> {
    if (this.destroyed) return;
    if (!this.params.src) {
      this.failFast('params', VIEWER_COPY.missing);
      return;
    }
    if (this.failBox) this.failBox.hidden = true;
    if (this.stage) this.stage.hidden = false;
    const started = nowMs();
    this.timings = emptyTimings();
    publishViewerState({
      status: 'loading',
      pages: 0,
      page: 0,
      zoom: this.zoom,
      error: '',
      text: 'none',
      timings: this.timings,
    });

    const fetchStart = nowMs();
    try {
      this.bytes = await this.fetchBytes(this.params.src);
    } catch (e) {
      this.bytes = null;
      this.failFast('fetch', VIEWER_COPY.fetchFailed);
      return;
    }
    this.timings.fetch = Math.round(nowMs() - fetchStart);

    let pdfjs: PdfJsModuleLike;
    try {
      pdfjs = await this.loadPdfJs();
    } catch (e) {
      // 显示组件本身没加载成功：字节已经在手上，直接给下载
      this.failFast('reader', VIEWER_COPY.readerFailed);
      return;
    }
    this.pdfjs = pdfjs;

    const parseStart = nowMs();
    try {
      const loading = pdfjs.getDocument({
        data: this.bytes,
        cMapUrl: PDFJS_ASSET_BASE + 'cmaps/',
        cMapPacked: true,
        standardFontDataUrl: PDFJS_ASSET_BASE + 'standard_fonts/',
        wasmUrl: PDFJS_ASSET_BASE + 'wasm/',
        useSystemFonts: true,
        isEvalSupported: false,
      });
      this.loadingTask = loading;
      this.pdf = await loading.promise;
      this.pages = this.pdf.numPages || 0;
    } catch (e) {
      this.failFast('parse', VIEWER_COPY.parseFailed);
      return;
    }
    this.timings.parse = Math.round(nowMs() - parseStart);

    this.page = 1;
    await this.renderPage(started);
  }

  async goTo(page: number): Promise<void> {
    const next = Math.min(Math.max(1, page), Math.max(1, this.pages));
    if (next === this.page) return;
    this.page = next;
    await this.renderPage(nowMs());
  }

  async setZoom(zoom: number): Promise<void> {
    const next = clampZoom(zoom);
    if (next === this.zoom) return;
    this.zoom = next;
    await this.renderPage(nowMs());
  }

  /**
   * 画当前页：画布先出来，文本层后叠上去。
   * 文本层只给**这一页**建（一次一页），翻页/缩放时旧层整块丢掉，不会一次铺满整份文档。
   */
  private async renderPage(totalStart: number): Promise<void> {
    if (!this.pdf || !this.stage || this.destroyed) return;
    const seq = ++this.renderSeq;
    this.releaseTextLayer();
    try {
      const page = await this.pdf.getPage(this.page);
      if (this.destroyed || seq !== this.renderSeq) return;
      const base = page.getViewport({ scale: 1 });
      const stageWidth = this.stage.clientWidth || this.root.clientWidth || 900;
      const fit = Math.min(1.6, Math.max(0.2, (stageWidth - 48) / Math.max(1, base.width)));
      const viewport = page.getViewport({ scale: fit * this.zoom });
      const ratio = Math.min(2, (typeof window !== 'undefined' && window.devicePixelRatio) || 1);
      const width = Math.max(1, Math.floor(viewport.width));
      const height = Math.max(1, Math.floor(viewport.height));

      // 画布与文本层共用同一块「页面壳」：壳的尺寸 = viewport，两者绝对对齐
      const shell = make('div', 'pdfv-page');
      shell.setAttribute('data-role', 'page');
      shell.style.width = width + 'px';
      shell.style.height = height + 'px';

      const canvas = document.createElement('canvas');
      canvas.setAttribute('data-role', 'page-canvas');
      canvas.width = Math.max(1, Math.floor(viewport.width * ratio));
      canvas.height = Math.max(1, Math.floor(viewport.height * ratio));
      canvas.style.width = width + 'px';
      canvas.style.height = height + 'px';
      const context = canvas.getContext('2d');
      if (!context) throw new Error('canvas 2d context unavailable');
      const canvasStart = nowMs();
      const task = page.render({
        canvasContext: context,
        viewport,
        transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0],
      });
      await task.promise;
      if (this.destroyed || seq !== this.renderSeq) {
        task.cancel?.();
        return;
      }
      this.timings.canvas = Math.round(nowMs() - canvasStart);
      this.timings.text = 0;
      shell.append(canvas);
      this.stage.replaceChildren(shell);
      this.updateBar();

      const textStart = nowMs();
      const hasText = await this.attachTextLayer(shell, page, viewport, seq);
      if (this.destroyed || seq !== this.renderSeq) return;
      this.timings.text = hasText ? Math.round(nowMs() - textStart) : 0;
      this.timings.total = Math.round(nowMs() - totalStart);
      this.applyTextState(hasText);
      publishViewerState({
        status: 'ready',
        pages: this.pages,
        page: this.page,
        zoom: this.zoom,
        error: '',
        text: this.textState,
        timings: this.timings,
      });
    } catch (e) {
      this.failFast('parse', VIEWER_COPY.parseFailed);
    }
  }

  /**
   * 在画布之上叠 pdf.js 的文本层。
   * 返回 false = 这页没有可用文字（扫描件 / 加密 / 没有文本层实现），调用方据此显示中性说明。
   * 任何一步出问题都只退化成纯画布：不让「读不到字」变成「看不了图」。
   */
  private async attachTextLayer(
    shell: HTMLElement,
    page: PdfPageLike,
    viewport: PdfViewportLike,
    seq: number,
  ): Promise<boolean> {
    const TextLayerCtor = this.pdfjs?.TextLayer;
    if (!TextLayerCtor || typeof page.getTextContent !== 'function') return false;
    let layer: HTMLElement | null = null;
    let task: PdfTextLayerLike | null = null;
    try {
      const textContent = await page.getTextContent();
      if (this.destroyed || seq !== this.renderSeq) return false;
      if (!textContent || !Array.isArray(textContent.items) || textContent.items.length === 0) return false;

      layer = make('div', TEXT_LAYER_CLASS + ' ' + TEXT_LAYER_EXTRA_CLASS);
      layer.setAttribute('data-role', 'text-layer');
      task = new TextLayerCtor({ textContentSource: textContent, container: layer, viewport });
      // pdf.js 用 --total-scale-factor 把字号从页面单位换成本次缩放的像素
      const rawScale = viewport.scale;
      const scale = typeof rawScale === 'number' && Number.isFinite(rawScale) && rawScale > 0 ? rawScale : 1;
      layer.style.setProperty('--total-scale-factor', String(scale));
      // 尺寸自己给死（= viewport），跟画布严格同框；这样不依赖 pdf.js 的 round()/CSS 变量链
      layer.style.width = Math.max(1, Math.floor(viewport.width)) + 'px';
      layer.style.height = Math.max(1, Math.floor(viewport.height)) + 'px';
      this.textLayerEl = layer;
      this.textLayerTask = task;
      shell.append(layer);
      await task.render();
      if (this.destroyed || seq !== this.renderSeq) {
        task.cancel?.();
        return false;
      }
      if (!layer.querySelector('span')) {
        // 有文本内容却一个 span 都没落下来：当没有文字层处理（宁可少一个功能，也不留半层）
        this.releaseTextLayer();
        return false;
      }
      return true;
    } catch (e) {
      // 加密 PDF、字体异常、被中断：静默退化，界面只留「本页无文字层」
      console.warn('[pdf-viewer] 文本层不可用，退回纯画布', e);
      task?.cancel?.();
      this.releaseTextLayer();
      if (layer && layer.parentNode) layer.remove();
      return false;
    }
  }

  private releaseTextLayer(): void {
    const task = this.textLayerTask;
    this.textLayerTask = null;
    if (task) {
      try {
        task.cancel?.();
      } catch (e) {
        console.warn('[pdf-viewer] 取消文本层失败', e);
      }
    }
    this.clearHits();
    const layer = this.textLayerEl;
    this.textLayerEl = null;
    if (layer && layer.parentNode) layer.remove();
  }

  /** 在本页文本层里找：命中单位是「一个文本 span」，逐段高亮 */
  private runFind(query: string): void {
    this.clearHits();
    const needle = (query || '').trim().toLowerCase();
    const layer = this.textLayerEl;
    if (!layer || !needle) {
      this.updateFindCount();
      return;
    }
    const spans = Array.from(layer.querySelectorAll('span'));
    for (const span of spans) {
      const text = (span.textContent || '').toLowerCase();
      if (text.indexOf(needle) < 0) continue;
      span.classList.add(HIT_CLASS);
      this.hits.push(span);
    }
    this.hitIndex = this.hits.length ? 0 : -1;
    this.focusHit();
    this.updateFindCount();
  }

  /** 上一个 / 下一个：在命中项之间循环 */
  private stepFind(delta: number): void {
    if (!this.hits.length) return;
    const count = this.hits.length;
    this.hitIndex = ((this.hitIndex + delta) % count + count) % count;
    this.focusHit();
    this.updateFindCount();
  }

  private focusHit(): void {
    this.hits.forEach((hit, index) => hit.classList.toggle(HIT_CURRENT_CLASS, index === this.hitIndex));
    const current = this.hits[this.hitIndex];
    if (current && typeof current.scrollIntoView === 'function') current.scrollIntoView({ block: 'center' });
  }

  private updateFindCount(): void {
    if (!this.findCount) return;
    const query = (this.findInput?.value || '').trim();
    // 还没输入就不报数（「共 0 项」只在真的找过之后出现）
    this.findCount.textContent = query ? pdfFindCounter(this.hitIndex + 1, this.hits.length) : '';
  }

  private clearHits(): void {
    for (const hit of this.hits) hit.classList.remove(HIT_CLASS, HIT_CURRENT_CLASS);
    this.hits = [];
    this.hitIndex = -1;
  }

  /** 从已取到的字节下载（文件名就是原始文件名，不需要再走一次网络） */
  download(): void {
    if (!this.bytes) return;
    const blob = new Blob([this.bytes], { type: 'application/pdf' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = this.params.name || PDF_VIEWER_NAME_FALLBACK;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  /** 打印当前页：画布是真像素，打印样式里把工具栏与透明文字层收起来（不会出白页） */
  print(): void {
    if (typeof window === 'undefined' || typeof window.print !== 'function') return;
    window.print();
  }

  async mount(): Promise<void> {
    this.buildShell();
    await this.open();
  }

  destroy(): void {
    this.destroyed = true;
    this.renderSeq += 1;
    this.releaseTextLayer();
    this.pdf = null;
    const task = this.loadingTask;
    this.loadingTask = null;
    if (task?.destroy) void task.destroy().catch(() => undefined);
  }
}
