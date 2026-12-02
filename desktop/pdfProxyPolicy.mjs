/**
 * pdfProxyPolicy.mjs — PDF 取字节的自定义协议（纯决策层）
 *
 * 为什么需要它：Electron 45 不自带 Chrome 的 PDF 查看器（T-328 实测：webview 打开
 * application/pdf 后 document.embeds === 0，对照组普通 BrowserWindow + plugins:true
 * 也是 0）。所以 PDF 只能由应用自己的查看器（pdf.js）渲染。
 *
 * 但查看器页跑在应用自己的 origin 上，直接 fetch 站点上的 PDF 会被 CORS 挡死
 * （绝大多数站点不给 Access-Control-Allow-Origin）。真浏览器没这个问题，是因为它
 * 自己就是浏览器。这里补上等价能力：主进程用 lizui-pdf:// 把请求转给「webview 那个
 * 持久分区」的 ses.fetch（带 cookie、不受 CORS 约束），再把响应回给页面。
 *
 * 这个文件只放纯函数（URL 编解码、请求头与响应头的挑选），main.mjs 负责注册协议与
 * 执行副作用 —— 与 windowOpenPolicy.mjs 同一套切法，便于单测。
 */

export const PDF_PROXY_SCHEME = 'lizui-pdf';
/** standard 协议必须有 host，固定用它，真正的目标 URL 放在 path 里 */
export const PDF_PROXY_HOST = 'fetch';

/**
 * 必须在 app ready 之前注册的 scheme 权限：
 * standard（能按 URL 语义解析）、supportFetchAPI（页面里能 fetch）、
 * corsEnabled（响应可带 CORS 头）、stream（边下边给，别把 PDF 全攒在内存里等）。
 */
export const PDF_PROXY_PRIVILEGES = {
  standard: true,
  secure: true,
  supportFetchAPI: true,
  corsEnabled: true,
  stream: true,
  bypassCSP: false,
};

const HTTP_URL_RE = /^https?:\/\//i;

/**
 * 目标 URL → 协议 URL。
 * 渲染层 ui-frontend/src/components/browser/pdfDetect.ts 里有一份等价实现（渲染层不能
 * import 本文件：它在 vite root 之外），两边一致性由单测交叉断言。
 */
export function buildPdfProxyUrl(target) {
  const url = typeof target === 'string' ? target.trim() : '';
  if (!HTTP_URL_RE.test(url)) return '';
  return PDF_PROXY_SCHEME + '://' + PDF_PROXY_HOST + '/' + encodeURIComponent(url);
}

/** 协议 URL → 目标 URL；不合法（协议/主机不对、解不出 http(s)）一律返回空串 */
export function parsePdfProxyUrl(raw) {
  if (typeof raw !== 'string' || !raw) return '';
  let parsed;
  try {
    parsed = new URL(raw);
  } catch (e) {
    return '';
  }
  if (parsed.protocol !== PDF_PROXY_SCHEME + ':') return '';
  if (parsed.hostname !== PDF_PROXY_HOST) return '';
  const encoded = parsed.pathname.replace(/^\/+/, '');
  if (!encoded) return '';
  let target = '';
  try {
    target = decodeURIComponent(encoded);
  } catch (e) {
    return '';
  }
  return HTTP_URL_RE.test(target) ? target : '';
}

/**
 * 发往源站的请求头：只转「把 PDF 当静态文件读」需要的那几个。
 * 不转发 cookie（ses.fetch 会按分区自动带）、不转发 referer/origin
 * （转发 origin=应用地址反而会让一批站点 403）。
 */
export function pickPdfProxyRequestHeaders(headers) {
  const read = (name) => {
    if (!headers) return '';
    if (typeof headers.get === 'function') return String(headers.get(name) || '');
    const hit = Object.keys(headers).find((k) => k.toLowerCase() === name);
    return hit ? String(headers[hit] || '') : '';
  };
  const out = {};
  const range = read('range');
  if (range) out.Range = range;
  const etag = read('if-none-match');
  if (etag) out['If-None-Match'] = etag;
  const modified = read('if-modified-since');
  if (modified) out['If-Modified-Since'] = modified;
  const accept = read('accept');
  out.Accept = accept || 'application/pdf,*/*';
  return out;
}

const PASSTHROUGH = ['content-length', 'content-range', 'accept-ranges', 'etag', 'last-modified'];

/** 首字母大写（content-range → Content-Range），协议处理器要求普通对象头 */
function titleCaseHeader(name) {
  return name.replace(/(^|-)([a-z])/g, (_m, dash, ch) => dash + ch.toUpperCase());
}

/**
 * 回给页面的响应头：
 *   - 必须带 CORS（页面 origin 是应用自己，与本协议不同源）；
 *   - Content-Type 兜底成 application/pdf（有的源站给 octet-stream）；
 *   - 透传 Content-Length / Content-Range / Accept-Ranges，分片读取的语义不丢。
 */
export function buildPdfProxyResponseHeaders(upstream) {
  const read = (name) => {
    if (!upstream) return '';
    if (typeof upstream.get === 'function') return String(upstream.get(name) || '');
    const hit = Object.keys(upstream).find((k) => k.toLowerCase() === name);
    return hit ? String(upstream[hit] || '') : '';
  };
  const out = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Expose-Headers': 'Content-Length, Content-Range, Accept-Ranges, Content-Type',
    'Content-Type': read('content-type') || 'application/pdf',
    'Cache-Control': 'no-store',
  };
  for (const name of PASSTHROUGH) {
    const value = read(name);
    if (value) out[titleCaseHeader(name)] = value;
  }
  return out;
}

/** 协议处理器失败时的响应头：中性文案，页面据此显示「打不开」而不是白屏 */
export function buildPdfProxyErrorHeaders() {
  return {
    'Access-Control-Allow-Origin': '*',
    'Content-Type': 'text/plain; charset=utf-8',
    'Cache-Control': 'no-store',
  };
}
