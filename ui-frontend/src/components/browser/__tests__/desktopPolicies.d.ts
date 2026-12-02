/**
 * desktopPolicies.d.ts — 主进程那两个「纯决策」模块的类型声明
 *
 * 它们故意不是 .ts：main.mjs 要能直接 import（Electron 主进程是 ESM，没有构建步骤）。
 * 单元测试却需要**同一份实现**来钉规则，于是用相对路径 import 这个 .mjs；
 * 这里补上形状声明，让 tsc 通过（而不是在各处 any 掉）。
 */
declare module '*desktop/pdfProxyPolicy.mjs' {
  export const PDF_PROXY_SCHEME: string;
  export const PDF_PROXY_HOST: string;
  export const PDF_PROXY_PRIVILEGES: Record<string, boolean>;
  export function buildPdfProxyUrl(target: string): string;
  export function parsePdfProxyUrl(raw: string): string;
  export function pickPdfProxyRequestHeaders(headers: unknown): Record<string, string>;
  export function buildPdfProxyResponseHeaders(upstream: unknown): Record<string, string>;
  export function buildPdfProxyErrorHeaders(): Record<string, string>;
}

declare module '*desktop/shortcutPolicy.mjs' {
  export const BROWSER_SHORTCUT_CHANNEL: string;
  export const SHORTCUT_TABLE: Array<{
    action: string;
    keys: string;
    key: string;
    primary: boolean;
    alt: boolean;
    shift: boolean;
  }>;
  export const NAVIGATION_ACTIONS: string[];
  export const RENDERER_ACTIONS: string[];
  export function matchShortcut(input: Record<string, unknown>):
    | { action: string; keys: string }
    | null;
  export function resolveBrowserShortcut(
    input: Record<string, unknown>,
    context?: { focus?: string },
  ): { action: string; keys: string } | null;
  export function isNavigationAction(action: string): boolean;
}
