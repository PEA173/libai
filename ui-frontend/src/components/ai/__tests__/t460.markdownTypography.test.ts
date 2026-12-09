// @vitest-environment jsdom
/**
 * T-460 · Markdown 排版对齐层（components/ai/markdown-typography.ts）
 *
 * 锁住三件事：
 * a. 标题/列表/表格沿用 DSH 本体排版；正文段间距按 Trae 式紧凑阅读节奏收口为 14px
 *    （改哪个数字都要同步更新对应断言）；
 * b. 这一层只负责尺寸 —— 颜色/背景/圆角仍归 design-system，写进来就是越界；
 * c. 幂等挂载：多次调用只留一个 <style>。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  getMarkdownTypographyCSS,
  ensureMarkdownTypography,
} from '../markdown-typography';

const css = getMarkdownTypographyCSS();

describe('T-460 markdown 排版：与 DSH 本体对齐', () => {
  it('标题阶梯与本体一致（21/30、19/28、18/26、14/24）', () => {
    expect(css).toContain('.ai-md-root.ai-md-root > h1 { font-size: 21px; line-height: 30px; font-weight: 700; }');
    expect(css).toContain('.ai-md-root.ai-md-root > h2 { font-size: 19px; line-height: 28px; font-weight: 700; }');
    expect(css).toContain('.ai-md-root.ai-md-root > h3 { font-size: 18px; line-height: 26px; font-weight: 700; }');
    expect(css).toContain('.ai-md-root.ai-md-root > h4 { font-size: 14px; line-height: 24px; font-weight: 600; }');
  });

  it('正文基准 14px/24px，段间距 14px，字距 0.01em', () => {
    expect(css).toContain('gap: 14px; line-height: 24px; letter-spacing: 0.01em;');
  });

  it('列表缩进 18px、项间距 6px', () => {
    expect(css).toContain('padding-left: 18px;');
    expect(css).toContain('.ai-md-root.ai-md-root li + li { margin-top: 6px; }');
  });

  it('引用 2px 边框 + 14px 缩进；行内代码 0.875em；代码块 11px/19px', () => {
    expect(css).toContain('border-left-width: 2px; padding: 0 0 0 14px;');
    expect(css).toContain('font-size: 0.875em; line-height: 19px; padding: 0 5px;');
    expect(css).toContain('font-size: 11px; line-height: 19px;');
  });

  it('表格 13px/22px、单元格 10px 16px、只留行下边框', () => {
    expect(css).toContain('font-size: 13px; line-height: 22px;');
    expect(css).toContain('padding: 10px 16px;');
    expect(css).toContain('border-width: 0 0 0.5px 0;');
  });

  it('只写尺寸，不写颜色（否则越界到 design-system 的职责）', () => {
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/rgba?\(/);
    expect(css).not.toMatch(/\bcolor\s*:/);
    expect(css).not.toMatch(/background/);
  });

  it('幂等：重复挂载只留一个 style#ai-md-typography-t460', () => {
    document.head.querySelectorAll('#ai-md-typography-t460').forEach(n => n.remove());
    ensureMarkdownTypography();
    ensureMarkdownTypography();
    const nodes = document.head.querySelectorAll('#ai-md-typography-t460');
    expect(nodes.length).toBe(1);
    expect(nodes[0]?.textContent).toContain('21px');
  });
});

describe('T-460 markdown 排版：覆盖层压得住基线样式', () => {
  beforeEach(() => {
    document.head.querySelectorAll('#ai-md-typography-t460').forEach(n => n.remove());
  });

  it('每个覆盖选择器都比基线多一个 .ai-md-root（不靠 <style> 顺序）', () => {
    const rules = css.split('\n').filter(l => l.includes('.ai-md-root'));
    expect(rules.length).toBeGreaterThan(10);
    for (const rule of rules) {
      expect(rule).toContain('.ai-md-root.ai-md-root');
    }
  });
});
