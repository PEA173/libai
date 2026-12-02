/**
 * 应用品牌、发布仓库与反馈配置（唯一真源）。
 * 所有界面展示名、GitHub 跳转链接、反馈目标邮箱均从此文件读取。
 */
export const APP_FULL_NAME = '梨白 · 笔最好使';
export const APP_SHORT_NAME = '梨白';
export const APP_TAGLINE = 'AI 小说创作工作台';
export const APP_VERSION_FALLBACK = '1.0.0';

export const GITHUB_OWNER = 'PEA173';
export const GITHUB_REPO = 'libai';
export const GITHUB_REPO_URL = `https://github.com/${GITHUB_OWNER}/${GITHUB_REPO}`;
export const GITHUB_RELEASES_URL = `${GITHUB_REPO_URL}/releases`;

export const FEEDBACK_EMAIL = '915376513@qq.com';
/** 反馈附件建议上限（留出 Base64 编码与服务商 40MB 邮件体安全余量，设为 30MB） */
export const FEEDBACK_MAX_TOTAL_BYTES = 30 * 1024 * 1024;
/**
 * 反馈中转 Cloudflare Worker 地址（可在构建时通过 VITE_FEEDBACK_ENDPOINT 注入）。
 * 密钥仅存于云端环境变量，客户端零密钥。未配置时自动提供本地导出与邮箱客户端兜底。
 */
export const FEEDBACK_ENDPOINT = (
  (import.meta.env.VITE_FEEDBACK_ENDPOINT as string | undefined) ||
  'https://libai-feedback.915376513.workers.dev'
).trim();
/** 自动更新代理基址（同时兼容 GitHub 私有仓库与公开仓库，客户端零密钥） */
export const UPDATE_PROXY_BASE = `${FEEDBACK_ENDPOINT.replace(/\/+$/, '')}/updates`;

/** 统一打开外部链接：桌面壳走系统默认浏览器（shell.openExternal），浏览器环境走新标签 */
export function openExternalUrl(url: string): void {
  const safe = String(url || '').trim();
  if (!safe) return;
  const shell = (window as unknown as {
    __LIZUI_SHELL__?: { openExternal?: (target: string) => Promise<boolean> };
  }).__LIZUI_SHELL__;
  if (shell?.openExternal) {
    void shell.openExternal(safe);
    return;
  }
  window.open(safe, '_blank', 'noopener,noreferrer');
}
