/**
 * pdfDetect.ts — 「这个目标是不是 PDF」与「交给哪个查看器」的纯函数层
 *
 * 背景（T-328 实测）：Electron 45 不自带 Chrome 的 PDF 阅读器——webview 打开
 * application/pdf 后 document.embeds === 0，对照组普通 BrowserWindow + plugins:true
 * 也是 0。真浏览器能内嵌显示 PDF 靠的是 Chromium 里那个 PDFium 插件，Electron 里没有。
 * 所以 PDF 只能交给**应用自己的查看器页**（pdf.js 渲染）。
 *
 * 判定走两条路（真浏览器也是这么干的）：
 *   1. 地址后缀 .pdf → 直接换成查看器页，不先导航到 PDF（少一次白屏）；
 *   2. 页面文档的 contentType 是 application/pdf（后缀伪装/重定向/查询串下载口）
 *      → 导航完立即换到查看器页。
 */

export const PDF_PROXY_SCHEME = 'lizui-pdf';
export const PDF_PROXY_HOST = 'fetch';
/** 应用自己的 PDF 查看器页（vite 的第二个入口，独立 chunk：首屏 bundle 里没有 pdf.js） */
export const PDF_VIEWER_PAGE = 'pdf-viewer.html';

const NON_WEB_SCHEME_RE = /^(about|data|blob|chrome|devtools|lizui-pdf):/i;
/** 后缀判定只认路径部分：?file=/a.pdf 这种查询串不算「目标就是 PDF」 */
export function isPdfUrl(raw: string): boolean {
  const text = typeof raw === 'string' ? raw.trim() : '';
  if (!text || NON_WEB_SCHEME_RE.test(text)) return false;
  let path = text;
  try {
    path = new URL(text).pathname;
  } catch (e) {
    path = text.split(/[?#]/)[0];
  }
  return /\.pdf$/i.test(path);
}

/** 文档 content type 是不是 PDF（Chromium 会给出 application/pdf，少数站点给 x-pdf） */
export function isPdfContentType(contentType: string): boolean {
  return /application\/(x-)?pdf\b/i.test(String(contentType || ''));
}

/**
 * 目标 URL → lizui-pdf:// 协议 URL（主进程据此代取字节，绕开 CORS）。
 * desktop/pdfProxyPolicy.mjs 里有一份等价实现（那份给主进程用），
 * 两边格式必须逐字一致 —— 单测里交叉断言，任何一边改了都会红。
 */
export function buildPdfProxyUrl(target: string): string {
  const url = typeof target === 'string' ? target.trim() : '';
  if (!/^https?:\/\//i.test(url)) return '';
  return PDF_PROXY_SCHEME + '://' + PDF_PROXY_HOST + '/' + encodeURIComponent(url);
}

/** 下载/标题用的文件名：取路径最后一段，解不出就退回 document.pdf */
export function pdfDisplayName(raw: string): string {
  const text = typeof raw === 'string' ? raw.trim() : '';
  let path = text;
  try {
    path = new URL(text).pathname;
  } catch (e) {
    path = text.split(/[?#]/)[0];
  }
  // 目录式地址（以 / 结尾）没有文件名，退回兜底名
  const last = path.endsWith('/') ? '' : path.split('/').filter(Boolean).pop() || '';
  try {
    const decoded = decodeURIComponent(last);
    return decoded || 'document.pdf';
  } catch (e) {
    return last || 'document.pdf';
  }
}

export interface PdfViewerUrlOptions {
  /** 应用自己的 origin（http(s)://host:port 或 file:// 的基础目录） */
  origin: string;
  /** 用主进程代取字节（桌面壳必须开：跨站 PDF 直连会被 CORS 挡死） */
  proxy?: boolean;
}

/**
 * 查看器页地址。src 是**取字节**用的地址（壳里是 lizui-pdf://，Web 里就是原地址），
 * name 只用于标题与下载文件名。
 */
export function pdfViewerPageUrl(target: string, options: PdfViewerUrlOptions): string {
  const origin = (options.origin || '').replace(/\/+$/, '');
  if (!origin) return '';
  const proxied = options.proxy ? buildPdfProxyUrl(target) : '';
  const params = new URLSearchParams({
    src: proxied || target,
    name: pdfDisplayName(target),
  });
  return origin + '/' + PDF_VIEWER_PAGE + '?' + params.toString();
}

/** 当前页面是不是「我们自己的 PDF 查看器页」（避免对查看器再做一次 PDF 嗅探） */
export function isPdfViewerUrl(raw: string): boolean {
  const text = typeof raw === 'string' ? raw.trim() : '';
  if (!text) return false;
  return text.split(/[?#]/)[0].endsWith('/' + PDF_VIEWER_PAGE);
}

/**
 * 应用 origin：壳里窗口加载的是本机前端（http），打包后可能是 file://。
 * file:// 时用当前目录当基础路径（同级多入口就是这么发的）。
 */
export function resolveAppOrigin(loc: Pick<Location, 'protocol' | 'origin' | 'href'> | null | undefined): string {
  if (!loc) return '';
  if (loc.protocol === 'file:') return loc.href.replace(/[^/]*$/, '').replace(/\/$/, '');
  return loc.origin || '';
}
