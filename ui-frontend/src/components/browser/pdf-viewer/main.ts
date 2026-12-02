/**
 * main.ts — PDF 查看器页的入口（ui-frontend/pdf-viewer.html 里挂它）
 *
 * 单独一个 vite 入口的理由：pdf.js 有一大坨（解析器 + worker + 字体/cmap 资源），
 * 绝不能随着主应用首屏一起下发。用户第一次真的点开一个 PDF 时，这个页面才被加载，
 * 里面的 dynamic import 才去拉 pdf.js 的 chunk。
 */
import { PdfViewer } from './viewer';

const root = document.getElementById('pdf-viewer-root');

if (root) {
  const viewer = new PdfViewer(root);
  void viewer.mount();
  window.addEventListener('beforeunload', () => viewer.destroy());
}
