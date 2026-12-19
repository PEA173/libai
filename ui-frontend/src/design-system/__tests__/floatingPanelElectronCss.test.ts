/**
 * 桌面壳旧右坞规则不许钉死悬浮面板（2026-12-18 用户实测「只能左右移动」）。
 * components.css 里 [data-electron-shell] .ai-panel { top:44px !important }
 * 是旧常驻右栏时代的规则；悬浮面板位置由内联 top/left 自由拖动决定，
 * 选择器必须排除 .ai-panel-floating，否则桌面壳里 y 永远不动。
 * jsdom 不加载 components.css，按仓库既有做法读源码文本断言。
 */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const CSS = readFileSync(
  fileURLToPath(new URL('../components.css', import.meta.url)),
  'utf8',
);

describe('electron shell panel pinning excludes floating panel', () => {
  it('top:44px !important rule does not match .ai-panel-floating', () => {
    const rule = CSS.match(
      /\[data-electron-shell='true'\][^{]*\{[^}]*top:\s*44px\s*!important[^}]*\}/,
    );
    expect(rule, 'electron top pinning rule should exist for docked panels').toBeTruthy();
    const selectors = rule![0].slice(0, rule![0].indexOf('{'));
    for (const sel of selectors.split(',')) {
      expect(sel).toContain(':not(.ai-panel-floating)');
    }
  });
});
