/**
 * 终端主题跟随系统 —— 防回退守卫（纯源码扫描）
 *
 * 背景：工作台终端曾经是一块固定深色面板（固定深灰黑底 + slate 文字色），
 * 切到浅色主题时它仍然全黑，与梨最好食的 Design System V2 主题脱节。
 * 现在所有配色都走 `--ds-*` 语义变量（由 <html data-theme> 驱动），
 * 这条测试钉住两件事：
 *  1. 文件里不许再出现硬编码颜色（白色徽标字也改成 --ds-text-inverse）；
 *  2. 表面/文字/语义色必须仍然引用语义变量，防止有人改回十六进制。
 *
 * 没测到的部分：实际像素对比度与主题切换动画需要在真浏览器里看，
 * jsdom 不解析 CSS 变量；本测试守的是「配色来源」，不是「渲染结果」。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const SOURCE = readFileSync(resolve(__dirname, '../WorkbenchConsole.tsx'), 'utf-8');

describe('工作台终端主题跟随系统', () => {
  it('不写死任何十六进制 / rgba 颜色', () => {
    const literals = SOURCE.match(/#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)/g) ?? [];
    expect(literals, `终端出现硬编码颜色：${literals.join('，')}`).toEqual([]);
  });

  it('表面、文字与日志语义色全部引用 Design System 语义变量', () => {
    const required = [
      'var(--ds-canvas)',
      'var(--ds-canvas-secondary)',
      'var(--ds-surface)',
      'var(--ds-border)',
      'var(--ds-text-primary)',
      'var(--ds-text-secondary)',
      'var(--ds-text-tertiary)',
      'var(--ds-accent)',
      'var(--ds-success)',
      'var(--ds-warning)',
      'var(--ds-error)',
      'var(--ds-font-mono)',
    ];
    for (const token of required) {
      expect(SOURCE, `终端缺少语义变量 ${token}，可能被改回了固定色`).toContain(token);
    }
  });
});
