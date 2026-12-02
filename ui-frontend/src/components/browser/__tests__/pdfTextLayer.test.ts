// @vitest-environment jsdom
/**
 * 文本层（T-334）：能选字、能复制、能页内查找，且不影响"不白屏"
 *
 * 这一组跑的是**真的 pdf.js**（pdfjs-dist 6.4.299）：真的解析 PDF、真的抽出文字、
 * 真的用 pdf.js 的 TextLayer 落 span。只有两处是桩：
 *   1. canvas 2D 上下文 —— jsdom 没有（像素本身由 Electron 冒烟在真 Chromium 里验）；
 *   2. page.render —— 同理，画布像素不在这里验。
 * 所以本文件的断言是「文本层的结构与行为」，像素归冒烟。
 *
 * 测试 PDF 全部**在文件里现造**（内联字节 + 正确的 xref），不联网、不加新依赖。
 */
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import {
  HIT_CLASS,
  HIT_CURRENT_CLASS,
  PdfViewer,
  TEXT_LAYER_CLASS,
} from '../pdf-viewer/viewer';
import type { PdfJsModuleLike } from '../pdf-viewer/viewer';
import { PDF_VIEWER_NO_TEXT, pdfFindCounter } from '@/design-system/copy/plainCopy';

/* ── 造测试 PDF（不联网、不加包）──────────────────────────────── */

/** 每页几行字：line 直接进内容流，行间距 26pt */
function textStream(lines: string[]): string {
  const body = lines
    .map((line, index) => (index === 0 ? '40 200 Td (' + line + ') Tj' : '0 -26 Td (' + line + ') Tj'))
    .join(' ');
  return lines.length ? 'BT /F1 18 Tf ' + body + ' ET' : '';
}

/**
 * 生成一份最小但**合法**（带 xref）的 PDF：pages[i] 是第 i 页的文字行。
 * 传空数组即「本页没有文字」（扫描件的形态）。
 */
function buildPdf(pages: string[][]): Uint8Array {
  const objs: string[] = [];
  const pageIds: number[] = [];
  const fontId = 3 + pages.length * 2;
  const kids: string[] = [];
  pages.forEach((lines, index) => {
    const pageId = 3 + index * 2;
    const contentId = pageId + 1;
    pageIds.push(pageId);
    kids.push(pageId + ' 0 R');
    const stream = textStream(lines);
    objs.push(
      pageId +
        ' 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 240] ' +
        '/Resources << /Font << /F1 ' + fontId + ' 0 R >> >> /Contents ' + contentId + ' 0 R >>\nendobj\n',
    );
    objs.push(
      contentId + ' 0 obj\n<< /Length ' + stream.length + ' >>\nstream\n' + stream + '\nendstream\nendobj\n',
    );
  });
  objs.unshift('2 0 obj\n<< /Type /Pages /Kids [' + kids.join(' ') + '] /Count ' + pages.length + ' >>\nendobj\n');
  objs.unshift('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');
  objs.push(fontId + ' 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n');

  let out = '%PDF-1.4\n';
  const offsets: number[] = [];
  for (const obj of objs) {
    offsets.push(out.length);
    out += obj;
  }
  const xref = out.length;
  out += 'xref\n0 ' + (objs.length + 1) + '\n0000000000 65535 f \n';
  for (const offset of offsets) out += String(offset).padStart(10, '0') + ' 00000 n \n';
  out += 'trailer\n<< /Size ' + (objs.length + 1) + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n';
  return new Uint8Array(Buffer.from(out, 'latin1'));
}

/* ── jsdom 缺的那两样（canvas 上下文 / 画布像素）───────────────── */

/**
 * 能量字的假 2D 上下文：pdf.js 的文本层只拿它算字体宽度与基线。
 * canvas 字段是给 pdf.js 的 TextLayer.cleanup() 用的（它按 { canvas } 回收）。
 */
function fakeCanvasContext(): Record<string, unknown> {
  const ctx: Record<string, unknown> = { font: '10px sans-serif', canvas: document.createElement('canvas') };
  ctx.measureText = (text: string) => {
    const matched = String(ctx.font).match(/([\d.]+)px/);
    const size = matched ? Number(matched[1]) : 10;
    return {
      width: Math.max(1, String(text).length * size * 0.5),
      actualBoundingBoxAscent: size * 0.75,
      actualBoundingBoxDescent: size * 0.25,
    };
  };
  return ctx;
}

/** 把 Uint8Array 复制成独立的 ArrayBuffer（fetchBytes 的签名只认 ArrayBuffer） */
function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(bytes.length);
  copy.set(bytes);
  return copy.buffer;
}

let pdfjsModule: PdfJsModuleLike | null = null;

/** 真 pdf.js，但把「画布像素」那一步换掉（jsdom 画不了） */
function canvasFreePdfJs(base: PdfJsModuleLike): PdfJsModuleLike {
  const wrapped = Object.create(base) as PdfJsModuleLike;
  wrapped.getDocument = (params: Record<string, unknown>) => {
    const loading = base.getDocument(params);
    return {
      destroy: () => (loading.destroy ? loading.destroy() : Promise.resolve()),
      promise: loading.promise.then((doc) => ({
        numPages: doc.numPages,
        getPage: async (index: number) => {
          const page = await doc.getPage(index);
          return {
            getViewport: (opts: { scale: number }) => page.getViewport(opts),
            getTextContent: (opts?: Record<string, unknown>) => page.getTextContent!(opts),
            render: () => ({ promise: Promise.resolve() }),
          };
        },
      })),
    };
  };
  return wrapped;
}

async function loadRealPdfJs(): Promise<PdfJsModuleLike> {
  if (!pdfjsModule) {
    // 测试债收尾：jsdom/Node 下默认构建的 getDocument 挂起（worker 缺失时现代构建
    // 的 fake-worker 路径不再自动兜底）——legacy build 是 pdf.js 官方对 Node 场景的口径
    const spec = 'pdfjs-dist/legacy/build/pdf.mjs';
    const real = (await import(/* @vite-ignore */ spec)) as unknown as PdfJsModuleLike;
    pdfjsModule = canvasFreePdfJs(real);
  }
  return pdfjsModule;
}

beforeAll(() => {
  // Node 24 还没有 Uint8Array.prototype.toHex，pdf.js 算文档指纹时要它
  const proto = Uint8Array.prototype as unknown as Record<string, unknown>;
  if (typeof proto.toHex !== 'function') {
    Object.defineProperty(proto, 'toHex', {
      configurable: true,
      writable: true,
      value: function toHex(this: Uint8Array) {
        return Array.from(this, (byte) => byte.toString(16).padStart(2, '0')).join('');
      },
    });
  }
  // jsdom 的 canvas 是空壳：给它一个能量字的上下文
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
  );
});

afterEach(() => {
  document.body.innerHTML = '';
  delete (window as unknown as Record<string, unknown>).__LIZUI_PDF_STATE__;
});

/* ── 装配 ────────────────────────────────────────────────────── */

interface Mounted {
  root: HTMLElement;
  viewer: PdfViewer;
  canvas: HTMLCanvasElement;
}

async function mount(pdf: Uint8Array, name = 'probe.pdf'): Promise<Mounted> {
  const root = document.createElement('div');
  root.id = 'pdf-viewer-root';
  document.body.appendChild(root);
  const viewer = new PdfViewer(root, {
    search: '?src=x&name=' + encodeURIComponent(name),
    loadPdfJs: () => loadRealPdfJs(),
    fetchBytes: () => Promise.resolve(toArrayBuffer(pdf)),
  });
  await viewer.mount();
  const canvas = root.querySelector('[data-role="page-canvas"]') as HTMLCanvasElement;
  return { root, viewer, canvas };
}

function layerOf(root: HTMLElement): HTMLElement | null {
  return root.querySelector('.' + TEXT_LAYER_CLASS) as HTMLElement | null;
}

function spansOf(root: HTMLElement): HTMLElement[] {
  const layer = layerOf(root);
  return layer ? Array.from(layer.querySelectorAll('span')) : [];
}

function typeFind(root: HTMLElement, query: string): void {
  const input = root.querySelector('[data-role="find-input"]') as HTMLInputElement;
  input.value = query;
  input.dispatchEvent(new window.Event('input'));
}

function selectSpanText(span: HTMLElement): string {
  const range = document.createRange();
  range.selectNodeContents(span);
  const selection = window.getSelection();
  if (!selection) return '';
  selection.removeAllRanges();
  selection.addRange(range);
  return selection.toString();
}

const THREE_LINES = ['Hello alpha', 'Hello beta', 'Hello gamma'];

/* ── a. 文本层存在且与画布同框 ─────────────────────────────────── */
describe('a. 文本层叠在画布上，尺寸与 viewport 一致', () => {
  it('带文字的 PDF → .textLayer 下 span 数 > 0，且宽高与 canvas 完全相同', async () => {
    const { root, viewer, canvas } = await mount(buildPdf([THREE_LINES]));

    const layer = layerOf(root);
    expect(layer).not.toBeNull();
    const spans = spansOf(root);
    expect(spans.length).toBeGreaterThan(0);
    expect(layer!.style.width).toBe(canvas.style.width);
    expect(layer!.style.height).toBe(canvas.style.height);
    expect(parseInt(layer!.style.width, 10)).toBeGreaterThan(0);
    // pdf.js 靠这个变量把字号从页面单位换成本次缩放的像素
    expect(layer!.style.getPropertyValue('--total-scale-factor')).not.toBe('');
    expect((window as unknown as Record<string, { text: string }>).__LIZUI_PDF_STATE__.text).toBe('ready');
    viewer.destroy();
  });
});

/* ── b. 选字可复制 ───────────────────────────────────────────── */
describe('b. 拖选即可复制真实文字', () => {
  it('程序化选中一个 span ⇒ getSelection().toString() 里是文件名词 "Hello"', async () => {
    const { root, viewer } = await mount(buildPdf([THREE_LINES]));
    const spans = spansOf(root);
    const first = spans.find((span) => (span.textContent || '').includes('Hello'));
    expect(first).toBeTruthy();
    expect(selectSpanText(first!)).toContain('Hello');
    viewer.destroy();
  });
});

/* ── c. 搜索命中 / 零命中 ───────────────────────────────────── */
describe('c. 页内查找', () => {
  it('存在的词 → 命中数 ≥ 1 且高亮元素出现，计数「第 1 项 / 共 3 项」', async () => {
    const { root, viewer } = await mount(buildPdf([THREE_LINES]));
    typeFind(root, 'Hello');
    const hits = root.querySelectorAll('.' + HIT_CLASS);
    expect(hits.length).toBeGreaterThanOrEqual(1);
    expect(root.querySelector('[data-role="find-count"]')?.textContent).toBe(pdfFindCounter(1, hits.length));
    expect(root.querySelectorAll('.' + HIT_CURRENT_CLASS).length).toBe(1);
    viewer.destroy();
  });

  it('不存在的词 → 显示「共 0 项」，不崩、页面还在', async () => {
    const { root, viewer, canvas } = await mount(buildPdf([THREE_LINES]));
    typeFind(root, 'zzz-not-here');
    expect(root.querySelector('[data-role="find-count"]')?.textContent).toBe(pdfFindCounter(0, 0));
    expect(root.querySelectorAll('.' + HIT_CLASS).length).toBe(0);
    expect(canvas.isConnected).toBe(true);
    expect((window as unknown as Record<string, { status: string }>).__LIZUI_PDF_STATE__.status).toBe('ready');
    viewer.destroy();
  });
});

/* ── d. 上一个 / 下一个 ─────────────────────────────────────── */
describe('d. 多命中之间跳转', () => {
  it('点「下一个」当前项索引 +1，点「上一个」回到原位', async () => {
    const { root, viewer } = await mount(buildPdf([THREE_LINES]));
    typeFind(root, 'Hello');
    const count = root.querySelector('[data-role="find-count"]') as HTMLElement;
    const total = root.querySelectorAll('.' + HIT_CLASS).length;
    expect(total).toBeGreaterThan(1);
    expect(count.textContent).toBe(pdfFindCounter(1, total));

    (root.querySelector('[data-act="find-next"]') as HTMLElement).click();
    expect(count.textContent).toBe(pdfFindCounter(2, total));
    expect(root.querySelectorAll('.' + HIT_CURRENT_CLASS).length).toBe(1);

    (root.querySelector('[data-act="find-next"]') as HTMLElement).click();
    expect(count.textContent).toBe(pdfFindCounter(3, total));

    (root.querySelector('[data-act="find-prev"]') as HTMLElement).click();
    expect(count.textContent).toBe(pdfFindCounter(2, total));
    viewer.destroy();
  });
});

/* ── e. 缩放后重排 ─────────────────────────────────────────── */
describe('e. 缩放后文本层跟着重排', () => {
  it('放大后文本层宽 = 新画布宽（比原来宽），且选字仍命中真实文字', async () => {
    const { root, viewer, canvas } = await mount(buildPdf([THREE_LINES]));
    const before = parseInt(layerOf(root)!.style.width, 10);
    expect(before).toBe(parseInt(canvas.style.width, 10));

    await viewer.setZoom(1.5);

    const canvasAfter = root.querySelector('[data-role="page-canvas"]') as HTMLCanvasElement;
    const layerAfter = layerOf(root)!;
    const after = parseInt(layerAfter.style.width, 10);
    expect(after).toBe(parseInt(canvasAfter.style.width, 10));
    expect(after).toBeGreaterThan(before);
    expect(layerAfter.style.height).toBe(canvasAfter.style.height);

    const first = spansOf(root).find((span) => (span.textContent || '').includes('Hello'));
    expect(first).toBeTruthy();
    expect(selectSpanText(first!)).toContain('Hello');
    viewer.destroy();
  });
});

/* ── f. 无文字层 PDF：不崩、中性提示、画布仍在 ──────────────── */
describe('f. 扫描件（无文字）不崩', () => {
  it('没有文字的页 → 不建文本层、显示「本页无文字层」、画布照旧渲染', async () => {
    const { root, viewer, canvas } = await mount(buildPdf([[]]));
    expect(layerOf(root)).toBeNull();
    const notice = root.querySelector('[data-role="no-text"]') as HTMLElement;
    expect(notice.hidden).toBe(false);
    expect(notice.textContent).toBe(PDF_VIEWER_NO_TEXT);
    expect(canvas.width).toBeGreaterThan(0);
    const state = (window as unknown as Record<string, { status: string; text: string }>).__LIZUI_PDF_STATE__;
    expect(state.status).toBe('ready');
    expect(state.text).toBe('none');
    // 没有文字层时查找条不渲染（用不了的东西不展示）
    expect((root.querySelector('[data-role="find"]') as HTMLElement).hidden).toBe(true);
    viewer.destroy();
  });
});

/* ── g. 只给可见页建文本层 ─────────────────────────────────── */
describe('g. 一次只建当前页的文本层', () => {
  it('三页 PDF → 文本层只有 1 层（< 总页数），翻页后换成新页且仍只有 1 层', async () => {
    const pdf = buildPdf([['Page one marker'], ['Page two marker'], ['Page three marker']]);
    const { root, viewer } = await mount(pdf);
    const state = () => (window as unknown as Record<string, { pages: number; page: number }>).__LIZUI_PDF_STATE__;

    expect(state().pages).toBe(3);
    expect(root.querySelectorAll('.' + TEXT_LAYER_CLASS).length).toBe(1);
    expect(layerOf(root)!.textContent).toContain('Page one marker');

    await viewer.goTo(3);
    expect(state().page).toBe(3);
    expect(root.querySelectorAll('.' + TEXT_LAYER_CLASS).length).toBeLessThan(state().pages);
    expect(root.querySelectorAll('.' + TEXT_LAYER_CLASS).length).toBe(1);
    expect(layerOf(root)!.textContent).toContain('Page three marker');
    expect(layerOf(root)!.textContent).not.toContain('Page one marker');
    viewer.destroy();
  });
});
