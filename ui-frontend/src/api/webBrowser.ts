/**
 * webBrowserApi.ts — 内置浏览器后端通道
 *
 * 为什么不是 iframe：目标站的 X-Frame-Options / CSP frame-ancestors 会让 iframe 空白，
 * 而这两条响应头前端改不了。所以浏览器内核放在后端（Playwright 真实 Chromium），
 * 这里是它的遥控器：REST 管地址栏动作，WebSocket 收帧 + 送输入。
 */

import client, { aiClient, zhErr } from '@/api/client';

export interface BrowserPageState {
  session_id: string;
  url: string;
  title: string;
  loading: boolean;
  can_go_back: boolean;
  can_go_forward: boolean;
  /** 页面真实看到的视口（后端 window.innerWidth），与容器不一致=自适应没生效 */
  viewport_w?: number;
  viewport_h?: number;
}

/** 把服务端的 snake_case 抬成前端习惯（axios 拦截器不处理嵌套对象字段名以外的差异） */
function toState(d: any): BrowserPageState {
  return {
    session_id: String(d?.session_id ?? ''),
    url: String(d?.url ?? ''),
    title: String(d?.title ?? ''),
    loading: Boolean(d?.loading),
    can_go_back: Boolean(d?.can_go_back),
    can_go_forward: Boolean(d?.can_go_forward),
    viewport_w: Number(d?.viewport_w) || 0,
    viewport_h: Number(d?.viewport_h) || 0,
  };
}

export const webBrowserApi = {
  /**
   * 建标签页（url 空 = 空白新标签页）。
   *
   * width/height 是前端容器尺寸：后端据此在**建页时**就把视口定好。不传的话首帧会按
   * 后端默认 1440×900 出图，前端把这张大图缩进窄容器，用户会看到内容先缩小、约 1s
   * 后 move_resize 生效才恢复。0 = 还没量到，后端退回默认视口。
   */
  create: (sessionId: string, url = '', width = 0, height = 0) =>
    client.post('/browser/sessions', {
      session_id: sessionId,
      url,
      width,
      height,
    }),

  /** 输网址 / 搜索词 */
  navigate: (sessionId: string, url: string) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/navigate`, { url }),

  back: (sessionId: string) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/back`),

  forward: (sessionId: string) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/forward`),

  reload: (sessionId: string, ignoreCache = false) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/reload`, {
      ignore_cache: ignoreCache,
    }),

  stop: (sessionId: string) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/stop`),

  close: (sessionId: string) =>
    client.delete(`/browser/sessions/${encodeURIComponent(sessionId)}`),

  getTextContent: (sessionId: string, maxChars = 15000) =>
    client.get<{ code: number; message: string; data: { title: string; url: string; headings: string[]; content: string; total_chars?: number } }>(
      `/browser/sessions/${encodeURIComponent(sessionId)}/text`,
      {
        params: { max_chars: maxChars },
      },
    ),

  getSelection: (sessionId: string) =>
    client.get<{ code: number; message: string; data: { text: string; url: string; title: string } }>(
      `/browser/sessions/${encodeURIComponent(sessionId)}/selection`,
    ),

  getNovelMeta: (sessionId: string) =>
    client.get<{
      code: number;
      message: string;
      data: {
        is_novel: boolean;
        platform: string;
        book_id: string;
        title: string;
        author: string;
        intro: string;
        sample_text: string;
        url: string;
      };
    }>(`/browser/sessions/${encodeURIComponent(sessionId)}/novel-meta`),

  openExternal: (url: string) =>
    client.post('/browser/open-external', { url }),

  /** 只判断「这是不是网址」，用于地址栏回车时的搜索/导航二选一 */
  probe: (url: string) => client.post('/browser/probe', { url }),

  /**
   * 上报屏幕像素密度（window.devicePixelRatio），后端据此把渲染密度定成 DPR 本身。
   *
   * 密度 = DPR 才是「位图与屏幕像素 1:1」：低于 DPR 会放大发虚，高于 DPR 要白渲染
   * 再降采样（又慢又糊）。密度只能在 Chromium 启动参数里定死，所以返回里可能带
   * pending —— 表示要等内核重启才生效。
   */
  reportScreen: (dpr: number) => client.post('/browser/screen', { dpr }),

  /**
   * 无损静帧（PNG）：输入停顿后取一张，顶掉屏幕流里的 JPEG 帧。
   *
   * 屏幕流的 JPEG 是滚动时 52fps 的代价，代价是文字锐边上的振铃 —— 分辨率已经
   * 1:1，读字却仍然发糊。阅读时画面基本静止，补这一张就能拿到像素级原图
   * （实测 1580×957 仅 72KB / 84ms，比 JPEG q90 还小）。
   *
   * `responseType: 'blob'` 走原样透传：拦截器只在 `data.success === false` 时出手，
   * Blob 没有这个字段，所以原样返回。这是**锦上添花**的一步，失败绝不能打扰用户
   * —— 调用方一律吞掉错误，这里再挂 X-Silent-Error 免得拦截器弹全局提示。
   */
  still: (sessionId: string) =>
    client.post(`/browser/sessions/${encodeURIComponent(sessionId)}/still`, null, {
      responseType: 'blob',
      timeout: 15000,
      headers: { 'X-Silent-Error': '1' },
    }),

  /** 批量翻译网页文本或划词片段（走 aiClient 300s 超时） */
  translate: (texts: string[], targetLang = 'zh-CN') =>
    aiClient.post<{ code: number; message: string; data: { translations: string[] } }>(
      '/browser/translate',
      { texts, target_lang: targetLang },
    ),

  /** Playwright 流式模式下的网页 DOM 提取与译文注入/还原 */
  domTranslate: (
    sessionId: string,
    payload: {
      action: 'collect' | 'apply' | 'restore';
      mode?: 'replace' | 'bilingual';
      max_nodes?: number;
      items?: Array<{ id: number; text: string; translated: string }>;
    },
  ) =>
    client.post<{
      code: number;
      message: string;
      data: { items?: Array<{ id: number; text: string }>; applied?: number; restored?: number };
    }>(`/browser/sessions/${encodeURIComponent(sessionId)}/dom-translate`, payload),
};

/**
 * 密度状态（后端 scale_status 的信封 data 段）。
 *
 * 画质设置已于 2026-10-07 从设置页删除，这里只剩只读状态，供调试/诊断查看。
 */
export interface RenderScaleStatus {
  /** 当前生效密度（小数，等于屏幕 DPR） */
  current: number;
  /** 后端记住的屏幕 DPR */
  dpr: number;
  /** 目标密度；与 current 不同 = 需要重启内核才生效 */
  pending: number | null;
  restart_required: boolean;
  /** 当前开着的标签页数（>0 时后端不擅自重启） */
  active_sessions: number;
}

/** `/browser/data` 信封里的 data 段（浏览数据 = 登录状态 / 缓存 / 本地存储） */
export interface BrowserDataStats {
  /** 几处存放点 */
  sessions: number;
  bytes: number;
  mb: number;
}

export interface BrowserDataState {
  stats: BrowserDataStats;
  /** 关闭软件时是否自动清除（默认关：保留登录状态） */
  clear_on_close: boolean;
  active_sessions: number;
}

/** `/browser/data/clear` 的回执：数字全是后端实测值，不是估算 */
export interface BrowserClearResult {
  ok: boolean;
  cleared: number;
  freed_bytes: number;
  freed_mb: number;
  failed: { name: string; mb: number }[];
  killed_browser: boolean;
}

/**
 * 浏览数据（登录状态）治理。
 *
 * 内置浏览器的登录状态存在软件目录里，所以设置页要能看占用、能一键清掉。
 * 「清除」会先停掉浏览器再删目录 —— 内核活着时文件被占用，删不掉。
 */
export const browserDataApi = {
  get: () => client.get('/browser/data'),
  clear: () => client.post('/browser/data/clear'),
  setClearOnClose: (enabled: boolean) =>
    client.put('/browser/data/clear-on-close', { enabled }),
};

export { toState as toBrowserPageState };

/** 屏幕流 WebSocket 地址（开发期走 vite 代理，ws 与 http 同源所以相对路径即可） */
export function browserStreamUrl(sessionId: string): string {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${location.host}/api/browser/sessions/${encodeURIComponent(sessionId)}/stream`;
}

/**
 * 搜索引擎回退。地址栏和 Chrome 一样「既能开网址也能搜关键词」，
 * 输入的不是网址时用必应搜。判「是不是网址」交给后端 `/browser/probe`
 * （与导航共用同一份 `normalize_input_url`，前端不重写第二套规则）。
 */
export const BING_SEARCH_ENDPOINT = 'https://www.bing.com/search';

export function bingSearchUrl(query: string): string {
  return `${BING_SEARCH_ENDPOINT}?q=${encodeURIComponent(query.trim())}`;
}

/** `/browser/probe` 信封里的 data 段 */
export interface BrowserProbeResult {
  is_url?: unknown;
  url?: unknown;
}

/**
 * 地址栏回车 → 实际导航目标（纯函数：把「网址/搜索二选一」这条规则钉在测试里）。
 *
 * - probe 判定是网址 → 用后端归一化后的 url（补 https:// 等），缺失则退回原文；
 * - probe 判定不是网址（中文、搜索词等）→ 必应搜索；
 * - probe 整个失败（null）→ 按原文当网址交给后端，由它给出明确错误，不在这里静默改成搜索。
 */
export function addressTargetFor(
  probe: BrowserProbeResult | null | undefined,
  raw: string,
): string {
  const text = raw.trim();
  if (!probe) return text;
  // 严格等于 true：后端给的是布尔，脏值（字符串/1/undefined）一律不当网址，
  // 否则一次误判就会把用户的搜索词拼成 https://天气 打到不存在的域名。
  if (probe.is_url === true) {
    return typeof probe.url === 'string' && probe.url ? probe.url : text;
  }
  return bingSearchUrl(text);
}

/**
 * 屏幕流下行消息（**文本通道**）。
 *
 * 注意：帧不走 JSON —— 它是**二进制**消息（8 字节头 + JPEG 原始字节，见
 * FRAME_HEADER_BYTES），由 BrowserEngine 直接按 ArrayBuffer 处理，不经过这里。
 * 这个类型只描述状态/错误这类文本消息。
 */
export type StreamMessage =
  | ({ t: 'state' } & BrowserPageState)
  | { t: 'error'; message: string };

/**
 * 二进制帧消息的头部长度：uint32 宽 + uint32 高（大端），其后是 JPEG 字节。
 *
 * 与后端 `api/web_browser.py` 的 `on_frame` 必须一致 —— 改一处就要改另一处。
 */
export const FRAME_HEADER_BYTES = 8;

/** 屏幕流上行事件（与后端 input_event 一一对应） */
export interface StreamInputEvent {
  type:
    | 'move'
    | 'down'
    | 'up'
    | 'click'
    | 'dblclick'
    | 'wheel'
    | 'key'
    | 'type'
    | 'move_resize'
    | 'contextmenu'
    | 'evaluate';
  x?: number;
  y?: number;
  dx?: number;
  dy?: number;
  key?: string;
  text?: string;
  script?: string;
  count?: number;
  width?: number;
  height?: number;
}

/** 统一错误文案（后端 detail 是中文，直接用） */
export function browserErrorText(e: unknown): string {
  const d = (e as any)?.response?.data;
  const raw = d?.detail || d?.msg || d?.message || zhErr(e);
  return String(raw);
}