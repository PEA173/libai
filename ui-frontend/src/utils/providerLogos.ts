/**
 * 供应商Logo映射
 * 为所有AI模型供应商提供统一的logo显示
 *
 * Logo 加载策略：
 * 1. 优先通过 Lobe Icons CDN 加载官方矢量 SVG（支持深色模式自适应）
 * 2. CDN 加载失败时回退到 emoji 系统（品牌色背景 + emoji 居中）
 *
 * CDN 数据源：Lobe Icons（由 LobeHub 维护，专为大模型/AI 品牌设计）
 * - 国内镜像：registry.npmmirror.com（阿里云）
 * - 国际加速：unpkg.com
 */

/**
 * 只留「图标 / 颜色」两件事。
 *
 * 展示名（OpenAI / 智谱 / 通义千问…）**不在这里**：那是目录层的字段，
 * 唯一真源是后端 GET /api/ai/providers（见 api/providers.ts）。
 * 这里再存一份名字，后端改了目录前端不会跟着变，测试也会被这份本地表兜住变假绿（T-216）。
 */
export interface ProviderLogo {
  emoji: string;
  color: string;
}

export const PROVIDER_LOGOS: Record<string, ProviderLogo> = {
  // ===== 国际供应商 =====
  openai: { emoji: '🟢', color: 'var(--ds-success)' },
  anthropic: { emoji: '🟤', color: 'var(--ds-warning)' },
  google: { emoji: '🔵', color: 'var(--ds-info)' },
  nvidia: { emoji: '💚', color: 'var(--ds-success)' },
  groq: { emoji: '⚡', color: 'var(--ds-error)' },
  mistral: { emoji: '🌬️', color: 'var(--ds-warning)' },
  cohere: { emoji: '🔗', color: 'var(--ds-primary)' },
  grok: { emoji: '✖️', color: 'var(--ds-text-primary)' },
  xai: { emoji: '✖️', color: 'var(--ds-text-primary)' },
  together: { emoji: '🤝', color: 'var(--ds-primary)' },
  fireworks: { emoji: '🎆', color: 'var(--ds-error)' },
  cerebras: { emoji: '⚡', color: 'var(--ds-warning)' },
  perplexity: { emoji: '🔮', color: 'var(--ds-info)' },
  deepinfra: { emoji: '🚀', color: 'var(--ds-primary)' },
  cloudflare: { emoji: '⛅', color: 'var(--ds-warning)' },
  lmstudio: { emoji: '🧪', color: 'var(--ds-primary)' },
  siliconflow: { emoji: '🌊', color: 'var(--ds-primary)' },

  // ===== 国内供应商 =====
  deepseek: { emoji: '🐋', color: 'var(--ds-primary)' },
  zhipu: { emoji: '🧠', color: 'var(--ds-primary)' },
  kimi: { emoji: '🌙', color: 'var(--ds-primary)' },
  doubao: { emoji: '🫘', color: 'var(--ds-warning)' },
  qianwen: { emoji: '☁️', color: 'var(--ds-info)' },
  mimo: { emoji: '🤖', color: 'var(--ds-warning)' },
  meituan: { emoji: '🐱', color: 'var(--ds-warning)' },
  baichuan: { emoji: '🌊', color: 'var(--ds-info)' },
  minimax: { emoji: '✨', color: 'var(--ds-primary)' },
  wenxin: { emoji: '🔍', color: 'var(--ds-primary)' },
  hunyuan: { emoji: '🌐', color: 'var(--ds-info)' },
  spark: { emoji: '✦', color: 'var(--ds-success)' },
  stepfun: { emoji: '👣', color: 'var(--ds-primary)' },
  yi: { emoji: ' Yi', color: 'var(--ds-primary)' },
  '01-ai': { emoji: ' Yi', color: 'var(--ds-primary)' },
  agnes: { emoji: '🍀', color: 'var(--ds-success)' },

  // ===== 本地/通用 =====
  ollama: { emoji: '🦙', color: 'var(--ds-surface-elevated)' },
  'ollama-cloud': { emoji: '🦙', color: 'var(--ds-surface-elevated)' },
  local: { emoji: '💻', color: 'var(--ds-surface-elevated)' },
  openrouter: { emoji: '🔀', color: 'var(--ds-primary)' },
  openai_compatible: { emoji: '🔗', color: 'var(--ds-success)' },
  custom: { emoji: '⚙️', color: 'var(--ds-surface-elevated)' },
};

/**
 * provider key → Lobe Icons CDN slug 映射
 *
 * 部分供应商的内部 key 与 Lobe Icons 图标 slug 不一致，需做转换：
 * - meituan → longcat（美团龙猫大模型）
 * - qianwen → qwen（通义千问）
 * - 其余多数供应商 key 与 slug 一致
 */
const CDN_SLUG_MAP: Record<string, string> = {
  meituan: 'longcat',
  qianwen: 'qwen',
  '01-ai': 'yi',
  'ollama-cloud': 'ollama',
};

/** 无 CDN 的供应商（本地模型/通用兼容/自定义）— 直接走 emoji 降级 */
const NO_CDN_PROVIDERS = new Set([
  'local',
  'custom',
  'openai_compatible',
  'self-hosted',
]);

/** 国内镜像 CDN 基础路径 */
const CDN_CHINA_BASE = 'https://registry.npmmirror.com/@lobehub/icons-static-svg/latest/files/icons';

/** 国际加速 CDN 基础路径 */
const CDN_GLOBAL_BASE = 'https://unpkg.com/@lobehub/icons-static-svg@latest/icons';

/**
 * 判断当前是否为国内网络环境
 * 通过检测浏览器语言来推断（zh-CN / zh-TW / zh-Hans 视为国内）
 */
function isChinaRegion(): boolean {
  const lang = navigator.language || (navigator as any).userLanguage || '';
  return lang.toLowerCase().startsWith('zh');
}

/**
 * 获取供应商的 Lobe Icons CDN SVG URL
 * @param provider 供应商标识
 * @returns CDN URL 字符串，若无对应 CDN 图标则返回 null
 */
export function getProviderCdnUrl(provider: string): string | null {
  if (NO_CDN_PROVIDERS.has(provider)) return null;

  const slug = CDN_SLUG_MAP[provider] || provider;
  const cdnBase = isChinaRegion() ? CDN_CHINA_BASE : CDN_GLOBAL_BASE;
  return `${cdnBase}/${slug}.svg`;
}

/**
 * 获取供应商logo
 * @param provider 供应商标识
 * @returns 只有 emoji 与颜色（展示名请从目录取，不在这里）
 */
export function getProviderLogo(provider: string): ProviderLogo {
  return PROVIDER_LOGOS[provider] || { emoji: '🤖', color: 'var(--ds-surface-elevated)' };
}

/**
 * 获取供应商颜色
 * @param provider 供应商标识
 * @returns 颜色代码
 */
export function getProviderColor(provider: string): string {
  return getProviderLogo(provider).color;
}

/**
 * 获取供应商emoji
 * @param provider 供应商标识
 * @returns emoji字符串
 */
export function getProviderEmoji(provider: string): string {
  return getProviderLogo(provider).emoji;
}