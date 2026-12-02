/**
 * 首屏不带 pdf.js（T-331 缺口① · 测试 b）
 *
 * 两层保险：
 *   1. 源码层：pdfjs-dist 在 src 下**只允许**以 dynamic import 出现，且只允许出现在查看器页；
 *   2. 产物层：dist 里 pdf.js 只住在查看器那个入口/异步 chunk（由 scripts/verify-pdf-lazy.mjs 验，
 *      那条要跑过 build 才有意义，所以放在冒烟前的验证步骤里，不塞进单测）。
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC = path.resolve(__dirname, '../../..');

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    // 测试自己会提到 pdfjs-dist（正则里就有这个词），扫它们没有意义
    if (entry.isDirectory()) {
      if (entry.name !== '__tests__') walk(full, out);
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

const files = walk(SRC);
const read = (file: string) => fs.readFileSync(file, 'utf8');
const rel = (file: string) => path.relative(SRC, file).replace(/\\/g, '/');

describe('pdf.js 只在遇到 PDF 时才加载', () => {
  it('src 下没有对 pdfjs-dist 的静态 import（全部是 dynamic import）', () => {
    const offenders = files.filter((file) => {
      const text = read(file);
      // 静态写法：import x from 'pdfjs-dist' / import 'pdfjs-dist/...'
      return /(^|\n)\s*import\s+[^\n]*from\s*['"]pdfjs-dist/.test(text) || /(^|\n)\s*import\s+['"]pdfjs-dist/.test(text);
    });
    expect(offenders.map(rel)).toEqual([]);
  });

  it('pdfjs-dist 只出现在查看器页里（主应用 / 浏览器组件都不碰它）', () => {
    const mentions = files.filter((file) => read(file).includes('pdfjs-dist')).map(rel);
    expect(mentions).toEqual(['components/browser/pdf-viewer/viewer.ts']);
  });

  it('主应用的浏览器组件不会静态引入查看器页（否则等于把 PDF 那坨塞进首屏）', () => {
    const browserDir = path.join(SRC, 'components/browser');
    const offenders = fs
      .readdirSync(browserDir)
      .filter((name) => /\.(ts|tsx)$/.test(name))
      .filter((name) => /from\s+['"]\.\/pdf-viewer\//.test(read(path.join(browserDir, name))));
    expect(offenders).toEqual([]);
  });
});
