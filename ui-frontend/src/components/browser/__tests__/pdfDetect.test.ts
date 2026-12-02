// @vitest-environment jsdom
/**
 * PDF 判定与查看器地址（T-331 缺口①）
 *
 * 钉子：
 *   1. 后缀判定只认路径（?file=/a.pdf 不该被当 PDF）；
 *   2. lizui-pdf:// 的编解码与主进程那份**逐字一致**（两边各写一次，靠这条对齐）；
 *   3. 查看器页地址带着 src/name，且壳里走代取字节、Web 里走直连。
 */
import { describe, expect, it } from 'vitest';
import {
  buildPdfProxyUrl,
  isPdfContentType,
  isPdfUrl,
  isPdfViewerUrl,
  pdfDisplayName,
  pdfViewerPageUrl,
  resolveAppOrigin,
} from '../pdfDetect';
import {
  buildPdfProxyUrl as buildInMainProcess,
  parsePdfProxyUrl as parseInMainProcess,
} from '../../../../../desktop/pdfProxyPolicy.mjs';

describe('isPdfUrl：后缀判定', () => {
  it.each([
    'https://a.example/doc.pdf',
    'https://a.example/doc.PDF',
    'https://a.example/reports/2026/q1.pdf?token=abc',
    'http://127.0.0.1:8000/paper.pdf#page=3',
  ])('认 PDF：%s', (url) => {
    expect(isPdfUrl(url)).toBe(true);
  });

  it.each([
    'https://a.example/doc.html',
    'https://a.example/search?file=/x.pdf',
    'https://a.example/pdf',
    'about:blank',
    'lizui-pdf://fetch/https%3A%2F%2Fa.example%2Fx.pdf',
    '',
  ])('不认：%s', (url) => {
    expect(isPdfUrl(url)).toBe(false);
  });
});

describe('isPdfContentType', () => {
  it('只认真正的 PDF 类型', () => {
    expect(isPdfContentType('application/pdf')).toBe(true);
    expect(isPdfContentType('application/pdf; charset=binary')).toBe(true);
    expect(isPdfContentType('application/x-pdf')).toBe(true);
    expect(isPdfContentType('text/html')).toBe(false);
    expect(isPdfContentType('application/octet-stream')).toBe(false);
    expect(isPdfContentType('')).toBe(false);
  });
});

describe('lizui-pdf:// 协议地址', () => {
  const target = 'https://a.example/papers/q1 报告.pdf?x=1&y=2';

  it('渲染层与主进程对同一个目标产出同一个地址', () => {
    const renderer = buildPdfProxyUrl(target);
    const main = buildInMainProcess(target);
    expect(renderer).toBe(main);
    expect(renderer.startsWith('lizui-pdf://fetch/')).toBe(true);
  });

  it('主进程能把地址解回原目标', () => {
    expect(parseInMainProcess(buildPdfProxyUrl(target))).toBe(target);
  });

  it('非 http(s) 目标不给地址（避免把 file:/javascript: 塞进协议）', () => {
    expect(buildPdfProxyUrl('file:///C:/x.pdf')).toBe('');
    expect(buildPdfProxyUrl('javascript:alert(1)')).toBe('');
    expect(buildPdfProxyUrl('')).toBe('');
    expect(parseInMainProcess('lizui-pdf://evil/http://a.example/x.pdf')).toBe('');
  });
});

describe('查看器页地址', () => {
  it('壳里走代取字节：src 是 lizui-pdf://，name 是原文件名', () => {
    const url = pdfViewerPageUrl('https://a.example/%E6%8A%A5%E5%91%8A.pdf', {
      origin: 'http://127.0.0.1:5200',
      proxy: true,
    });
    const params = new URL(url).searchParams;
    expect(url.startsWith('http://127.0.0.1:5200/pdf-viewer.html?')).toBe(true);
    expect(params.get('src')).toBe(buildPdfProxyUrl('https://a.example/%E6%8A%A5%E5%91%8A.pdf'));
    expect(params.get('name')).toBe('报告.pdf');
  });

  it('Web 模式直连原地址（没有主进程可代取）', () => {
    const url = pdfViewerPageUrl('https://a.example/x.pdf', { origin: 'http://localhost:5200' });
    expect(new URL(url).searchParams.get('src')).toBe('https://a.example/x.pdf');
  });

  it('isPdfViewerUrl 认得出自己的查看器页（防止嗅探打转）', () => {
    expect(isPdfViewerUrl('http://h/pdf-viewer.html?src=x')).toBe(true);
    expect(isPdfViewerUrl('http://h/other.pdf')).toBe(false);
  });

  it('pdfDisplayName 取路径最后一段并解码', () => {
    expect(pdfDisplayName('https://a.example/a/b/%E6%8A%A5%E5%91%8A.pdf?x=1')).toBe('报告.pdf');
    expect(pdfDisplayName('https://a.example/dir/')).toBe('document.pdf');
  });

  it('resolveAppOrigin：http 用 origin，file 用当前目录', () => {
    expect(resolveAppOrigin({ protocol: 'http:', origin: 'http://127.0.0.1:5200', href: 'http://127.0.0.1:5200/#/x' })).toBe('http://127.0.0.1:5200');
    expect(resolveAppOrigin({ protocol: 'file:', origin: 'null', href: 'file:///C:/app/index.html' })).toBe('file:///C:/app');
    expect(resolveAppOrigin(null)).toBe('');
  });
});
