/**
 * verify-pdf-lazy.mjs — 构建产物断言：首屏 bundle 里没有 pdf.js
 *
 * 只做一件事，但它是「pdf.js 不进首屏」这条要求的**唯一硬证据**：
 * 源码里写了 dynamic import 不等于打包器就一定分出去（有人加个 manualChunks、
 * 或者某个组件顺手静态 import 一下，就会悄悄回到主 chunk）。所以直接读产物：
 *   1. dist/pdf-viewer.html 存在（查看器是独立入口）；
 *   2. index.html 引的入口 chunk 里**不出现** pdf.js 的标识字符串；
 *   3. pdf.js 那块 chunk 只被查看器入口引用，不被主入口引用；
 *   4. dist/pdfjs-assets（cmaps/standard_fonts/wasm）已就位（离线可用）。
 *
 * 用法：node desktop/verify-pdf-lazy.mjs   （先 npm --prefix ui-frontend run build）
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DIST = path.resolve(__dirname, '..', 'ui-frontend', 'dist');

/** pdf.js 产物里稳定出现的标识（版本号、类名、worker 常量都可） */
const PDFJS_MARKERS = ['PDFWorker', 'pdfjs-', 'getDocument', 'PDFDocumentLoadingTask'];

const fail = (message, detail) => {
  console.error('FAIL', message, detail === undefined ? '' : JSON.stringify(detail));
  process.exitCode = 1;
};
const pass = (message, detail) => {
  console.log('PASS', message, detail === undefined ? '' : JSON.stringify(detail));
};

if (!fs.existsSync(DIST)) {
  fail('dist 不存在，先跑 npm --prefix ui-frontend run build');
  process.exit(1);
}

// 1) 查看器是独立入口
const viewerHtml = path.join(DIST, 'pdf-viewer.html');
if (!fs.existsSync(viewerHtml)) fail('dist/pdf-viewer.html 不存在（查看器没有独立入口）');
else pass('查看器是独立入口：dist/pdf-viewer.html');

const readEntryScripts = (htmlFile) => {
  const html = fs.readFileSync(htmlFile, 'utf8');
  return Array.from(html.matchAll(/<script[^>]+src="([^"]+)"/g)).map((m) => m[1].replace(/^\//, ''));
};

const mainEntries = readEntryScripts(path.join(DIST, 'index.html'));
const viewerEntries = fs.existsSync(viewerHtml) ? readEntryScripts(viewerHtml) : [];

// 2) 主入口里没有 pdf.js
const markerHits = (file) => {
  const text = fs.readFileSync(path.join(DIST, file), 'utf8');
  return PDFJS_MARKERS.filter((m) => text.includes(m));
};
let mainDirty = [];
for (const entry of mainEntries) {
  const text = fs.readFileSync(path.join(DIST, entry), 'utf8');
  // 主入口里出现 pdf.js 标识 = 首屏带上了它（验收线就是这一条）
  const hits = PDFJS_MARKERS.filter((m) => text.includes(m));
  if (hits.length) mainDirty.push({ entry, hits });
}
if (mainDirty.length) fail('主入口 bundle 里出现了 pdf.js', mainDirty);
else pass('主入口 bundle 不含 pdf.js', { entries: mainEntries });

// 3) pdf.js 的 chunk 只被查看器入口引用
const assets = fs.readdirSync(path.join(DIST, 'assets'));
const pdfChunks = assets.filter((name) => name.startsWith('pdf-') && name.endsWith('.js'));
if (!pdfChunks.length) fail('没有找到 pdf.js 的独立 chunk', { assets: assets.slice(0, 20) });
else pass('pdf.js 打成了独立 chunk', { chunks: pdfChunks });

const referencingChunks = assets
  .filter((name) => name.endsWith('.js') && !pdfChunks.includes(name))
  .filter((name) => pdfChunks.some((chunk) => fs.readFileSync(path.join(DIST, 'assets', name), 'utf8').includes(chunk)));
const mainRefsPdf = referencingChunks.filter((name) => mainEntries.some((e) => e.endsWith(name)));
if (mainRefsPdf.length) fail('主入口静态引用了 pdf.js 的 chunk', mainRefsPdf);
else pass('主入口没有静态引用 pdf.js 的 chunk', { referencingChunks, viewerEntries });

// 4) 离线资源
const assetsDir = path.join(DIST, 'pdfjs-assets');
const assetDirs = fs.existsSync(assetsDir) ? fs.readdirSync(assetsDir) : [];
const expected = ['cmaps', 'standard_fonts', 'wasm'];
const missing = expected.filter((d) => !assetDirs.includes(d));
if (missing.length) fail('pdfjs-assets 缺目录', missing);
else pass('离线资源已随构建产出', { dirs: assetDirs });

console.log(process.exitCode ? '结果：FAIL' : '结果：PASS（首屏不含 pdf.js）');
