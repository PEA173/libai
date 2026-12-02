// @vitest-environment jsdom
/**
 * PDF 查看器页（T-331 缺口① · 测试 a 的失败路径部分）
 *
 * 钉三件事：
 *   1. 取字节成功 + pdf.js 可用 → 画出页面、页码是「当前 / 总数」（首屏像素由 Electron 冒烟验）；
 *   2. pdf.js **加载失败** → 中性提示 + 下载按钮（字节已在手上，能真下载）；
 *   3. 取字节失败 → 中性提示 + 只留重试（绝不出现点了没反应的下载按钮，也绝不白屏）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PdfViewer, VIEWER_COPY, clampZoom, pageLabel, readViewerParams } from '../pdf-viewer/viewer';
import type { PdfJsModuleLike } from '../pdf-viewer/viewer';

function mountRoot(): HTMLElement {
  const root = document.createElement('div');
  root.id = 'pdf-viewer-root';
  document.body.appendChild(root);
  return root;
}

/** 假的 pdf.js：只要接口形状对上，就能把「渲染成功」这条路径走完（真渲染由冒烟验） */
function fakePdfJs(pages = 3): PdfJsModuleLike {
  return {
    GlobalWorkerOptions: { workerSrc: '' },
    getDocument: () => ({
      promise: Promise.resolve({
        numPages: pages,
        getPage: () =>
          Promise.resolve({
            getViewport: () => ({ width: 600, height: 800 }),
            render: () => ({ promise: Promise.resolve() }),
          }),
        destroy: () => Promise.resolve(),
      }),
    }),
  };
}

afterEach(() => {
  document.body.innerHTML = '';
  delete (window as unknown as Record<string, unknown>).__LIZUI_PDF_STATE__;
  vi.restoreAllMocks();
});

describe('参数解析（纯函数）', () => {
  it('读 src / name，缺 name 时兜底', () => {
    expect(readViewerParams('?src=http%3A%2F%2Fa.example%2Fx.pdf&name=x.pdf')).toEqual({
      src: 'http://a.example/x.pdf',
      name: 'x.pdf',
    });
    expect(readViewerParams('?src=lizui-pdf%3A%2F%2Ffetch%2Fabc').name).toBe('document.pdf');
    expect(readViewerParams('')).toEqual({ src: '', name: 'document.pdf' });
  });

  it('页码与缩放钳制', () => {
    expect(pageLabel(1, 12)).toBe('1 / 12');
    expect(pageLabel(1, 0)).toBe('1');
    expect(clampZoom(0.1)).toBe(0.5);
    expect(clampZoom(9)).toBe(3);
    expect(clampZoom(1.5000000000000002)).toBe(1.5);
  });
});

describe('渲染成功', () => {
  it('取到字节 + pdf.js 可用 → 画出画布、页码「1 / 3」、状态机 ready', async () => {
    // jsdom 没有 canvas 实现：给 pdf.js 的 render 一个能接受的对象就够了（我们打了桩）
    const context = {} as CanvasRenderingContext2D;
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);

    const root = mountRoot();
    const viewer = new PdfViewer(root, {
      search: '?src=http%3A%2F%2Fa.example%2Fdoc.pdf&name=doc.pdf',
      loadPdfJs: () => Promise.resolve(fakePdfJs(3)),
      fetchBytes: () => Promise.resolve(new ArrayBuffer(2048)),
    });
    await viewer.mount();

    expect(root.querySelector('[data-role="page-canvas"]')).not.toBeNull();
    expect(root.querySelector('[data-role="pageinfo"]')?.textContent).toBe('1 / 3');
    expect(root.querySelector<HTMLElement>('[data-role="fail"]')?.hidden).toBe(true);
    const state = (window as unknown as Record<string, { pages: number; status: string }>)
      .__LIZUI_PDF_STATE__;
    expect(state.status).toBe('ready');
    expect(state.pages).toBe(3);
    viewer.destroy();
  });

  it('翻页与缩放都重新画（页码跟着变）', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({} as CanvasRenderingContext2D);
    const root = mountRoot();
    const viewer = new PdfViewer(root, {
      search: '?src=x&name=doc.pdf',
      loadPdfJs: () => Promise.resolve(fakePdfJs(3)),
      fetchBytes: () => Promise.resolve(new ArrayBuffer(16)),
    });
    await viewer.mount();
    await viewer.goTo(2);
    expect(root.querySelector('[data-role="pageinfo"]')?.textContent).toBe('2 / 3');
    await viewer.setZoom(1.5);
    expect(root.querySelector('[data-role="zoom"]')?.textContent).toBe('150%');
    viewer.destroy();
  });
});

describe('失败兜底（不许白屏）', () => {
  it('pdf.js 加载失败 → 中性提示 + 可用的下载按钮', async () => {
    const root = mountRoot();
    const createObjectURL = vi.fn(() => 'blob:pdf');
    (URL as unknown as { createObjectURL: () => string }).createObjectURL = createObjectURL;
    (URL as unknown as { revokeObjectURL: () => void }).revokeObjectURL = () => undefined;

    const viewer = new PdfViewer(root, {
      search: '?src=x&name=doc.pdf',
      loadPdfJs: () => Promise.reject(new Error('chunk 404')),
      fetchBytes: () => Promise.resolve(new ArrayBuffer(64)),
    });
    await viewer.mount();

    const fail = root.querySelector<HTMLElement>('[data-role="fail"]');
    expect(fail?.hidden).toBe(false);
    expect(root.querySelector('[data-role="fail-text"]')?.textContent).toBe(VIEWER_COPY.readerFailed);
    const download = root.querySelector<HTMLButtonElement>('[data-role="fail"] [data-act="download"]');
    expect(download).not.toBeNull();
    expect(download?.hidden).toBe(false);
    download?.click();
    expect(createObjectURL).toHaveBeenCalled();
    expect(root.querySelector('[data-role="fail-text"]')?.textContent).not.toContain('chunk 404');
    viewer.destroy();
  });

  it('取字节失败 → 中性提示 + 只给重试（不放假按钮）', async () => {
    const root = mountRoot();
    const viewer = new PdfViewer(root, {
      search: '?src=x&name=doc.pdf',
      loadPdfJs: () => Promise.resolve(fakePdfJs(1)),
      fetchBytes: () => Promise.reject(new Error('CORS blocked')),
    });
    await viewer.mount();

    expect(root.querySelector('[data-role="fail-text"]')?.textContent).toBe(VIEWER_COPY.fetchFailed);
    expect(root.querySelector<HTMLElement>('[data-act="retry"]')?.hidden).toBe(false);
    expect(root.querySelector<HTMLElement>('[data-role="fail"] [data-act="download"]')?.hidden).toBe(true);
    const state = (window as unknown as Record<string, { error: string }>).__LIZUI_PDF_STATE__;
    expect(state.error).toBe('fetch');
    viewer.destroy();
  });

  it('没有 src → 直接给中性提示（不是空白页）', async () => {
    const root = mountRoot();
    const viewer = new PdfViewer(root, { search: '', fetchBytes: () => Promise.resolve(new ArrayBuffer(1)) });
    await viewer.mount();
    expect(root.querySelector<HTMLElement>('[data-role="fail"]')?.hidden).toBe(false);
    expect(root.querySelector('[data-role="fail-text"]')?.textContent).toBe(VIEWER_COPY.missing);
    viewer.destroy();
  });
});
