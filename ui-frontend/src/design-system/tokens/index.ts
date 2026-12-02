/* ========================================
 * Design System V2 — JS Token（供 antd ConfigProvider）
 * 与 tokens/*.css 保持一致，尺寸使用原产品值
 * ======================================== */

export const dsJsTokens = {
  colorPrimary: '#2563eb',
  colorInfo: '#0ea5e9',
  colorSuccess: '#10b981',
  colorWarning: '#d97706',
  colorError: '#ef4444',
  borderRadius: 8,
  borderRadiusSM: 6,
  borderRadiusLG: 12,
  fontSize: 14,
  fontSizeSM: 12,
  fontSizeLG: 15,
  fontSizeHeading1: 28,
  fontSizeHeading2: 22,
  fontSizeHeading3: 18,
  fontSizeHeading4: 16,
  fontSizeHeading5: 14,
  fontWeightStrong: 600,
  lineHeight: 1.6,
  fontFamily:
    '-apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Helvetica Neue", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif',
  colorText: '#141413',
  colorTextSecondary: '#65625d',
  colorTextTertiary: '#96918a',
  colorBorder: 'rgba(20, 20, 19, 0.08)',
  colorBorderSecondary: 'rgba(20, 20, 19, 0.055)',
  colorBgContainer: '#ffffff',
  colorBgElevated: '#fffdf9',
  colorBgLayout: '#f8f7f4',
  controlHeight: 34,
  controlHeightSM: 28,
  controlHeightLG: 40,
  boxShadow: '0 1px 3px rgba(20,20,19,0.03), 0 2px 8px rgba(20,20,19,0.035)',
  boxShadowSecondary: '0 4px 16px rgba(20,20,19,0.05), 0 12px 40px rgba(20,20,19,0.045)',
} as const;

export const dsJsTokensDark = {
  colorPrimary: '#f4f4f5',
  colorTextLightSolid: '#09090b',
  colorInfo: '#8a96d8',
  colorSuccess: '#34d399',
  colorWarning: '#fbbf24',
  colorError: '#f87171',
  colorText: '#fafafa',
  colorTextSecondary: '#a1a1aa',
  colorTextTertiary: '#71717a',
  colorBorder: 'rgba(250, 250, 250, 0.07)',
  colorBorderSecondary: 'rgba(250, 250, 250, 0.05)',
  colorBgContainer: '#18181b',
  colorBgElevated: '#26262a',
  colorBgLayout: '#09090b',
  boxShadow: 'inset 0 1px 0 rgba(255, 255, 255, 0.045), 0 4px 12px -8px rgba(0, 0, 0, 0.6)',
  boxShadowSecondary: 'inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 8px 20px -10px rgba(0, 0, 0, 0.65), 0 2px 6px -4px rgba(0, 0, 0, 0.5)',
  fontSize: 14,
  fontSizeSM: 12,
  fontSizeLG: 15,
  fontSizeHeading1: 28,
  fontSizeHeading2: 22,
  fontSizeHeading3: 18,
  fontSizeHeading4: 16,
  fontSizeHeading5: 14,
  fontWeightStrong: 600,
  lineHeight: 1.6,
  borderRadius: 8,
  borderRadiusSM: 6,
  borderRadiusLG: 12,
  controlHeight: 34,
  controlHeightSM: 28,
  controlHeightLG: 40,
} as const;

/* ========================================
 * V3 三层令牌：static（基础色）→ alias（语义）→ component（组件局部）
 * 新代码取 --ds-alias-* / --ds-comp-*；换色只改 static；三层 TS 与 CSS 必须同值。
 * 守卫：仓库根 python verify_style.py（硬编码颜色棘轮 + 三层对齐 + 上层禁字面量）
 * ======================================== */

import type { DsStaticKey } from './static';
export { dsStatic, dsStaticDark } from './static';
export type { DsStaticKey } from './static';
export { dsAlias, dsAliasDark } from './alias';
import type { DsAliasKey } from './alias';
export type { DsAliasKey } from './alias';
export { dsComponent } from './component';
import type { DsComponentKey } from './component';
export type { DsComponentKey } from './component';

/** 令牌键 → CSS 变量引用（键名不含层前缀）：dsVar('bg-canvas') 得到 var(--ds-bg-canvas)。 */
export function dsVar(key: DsStaticKey | DsAliasKey | DsComponentKey): string {
  return 'var(--ds-' + key + ')';
}

/** 把某一层的键值映射拍平为 CSS 变量声明块（供 ConfigProvider 或行内 style 注入） */
export function dsCssVars(map: Readonly<Record<string, string>>): string {
  return Object.keys(map).map((k) => '--ds-' + k + ': ' + map[k] + ';').join(' ');
}
