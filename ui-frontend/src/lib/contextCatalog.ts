/**
 * contextCatalog.ts — models.dev 上下文目录客户端（OpenCode 同源数据，2026-10-22）
 *
 * 解决的问题：悬浮卡「上下文」对没声明 contextWindow 的模型只能显示「未知」或错拿
 * maxTokens 冒充。models.dev 是 OpenCode 等工具的模型元数据源（limit.context /
 * limit.output），由后端 /api/ai/models/context-catalog 代理并缓存 24h。
 *
 * 本模块：加载（模块级单例 + localStorage 24h）→ 同步查询（精确 id → '/'
 * 末段匹配 → 跨商末段兜底）。查不到返回 null，调用方如实显示「未知」。
 *
 * 刻意用裸 fetch 不走 axios client：axios 拦截器会递归 camelCase 化响应 key，
 * 会把带下划线的 modelId（如 meta_llama）改坏导致匹配不上——目录的 key 是
 * 供应商/模型 id 本身，一个字符都不能动。
 */

const LS_KEY = 'model-context-catalog-v1';
const TTL_MS = 24 * 60 * 60 * 1000;

export interface CatalogEntry {
  context: number;
  output?: number | null;
}
type ContextCatalog = Record<string, Record<string, CatalogEntry>>;

let catalog: ContextCatalog | null = null;
let loadPromise: Promise<boolean> | null = null;

function readLocal(): ContextCatalog | null {
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed.ts === 'number' &&
      Date.now() - parsed.ts < TTL_MS &&
      parsed.catalog && typeof parsed.catalog === 'object'
    ) {
      return parsed.catalog as ContextCatalog;
    }
  } catch {
    /* 坏缓存当作无缓存 */
  }
  return null;
}

function writeLocal(c: ContextCatalog) {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify({ ts: Date.now(), catalog: c }));
  } catch {
    /* 存储满/隐私模式：退化为本次会话内存缓存 */
  }
}

/** 已加载的目录（可能为 null：尚未加载或加载失败） */
export function peekContextCatalog(): ContextCatalog | null {
  return catalog;
}

/**
 * 确保目录已加载（模块级单例，多组件并发调用只发一次请求）。
 * 优先 localStorage 24h 缓存 → 后端代理。失败返回 false（调用方显示「未知」）。
 */
export async function ensureContextCatalog(): Promise<boolean> {
  if (catalog) return true;
  if (loadPromise) return loadPromise;
  loadPromise = (async () => {
    const local = readLocal();
    if (local) {
      catalog = local;
      return true;
    }
    try {
      const resp = await fetch('/api/ai/models/context-catalog');
      const result = await resp.json();
      if (result?.code === 0 && result?.data?.catalog) {
        catalog = result.data.catalog as ContextCatalog;
        writeLocal(catalog);
        return true;
      }
    } catch (e) {
      console.warn('[ContextCatalog] 目录加载失败（悬浮卡将只按内置目录/未知显示）:', e);
    }
    return false;
  })();
  return loadPromise;
}

/** 我们的 provider id → models.dev 规范 provider id（canonical_model_id 反推的别名表） */
const PROVIDER_ALIASES: Record<string, string[]> = {
  deepseek: ['deepseek'],
  openai: ['openai'],
  anthropic: ['anthropic'],
  google: ['google', 'google-vertex'],
  zhipu: ['zhipuai', 'zai'],
  kimi: ['moonshotai', 'moonshot'],
  qianwen: ['alibaba', 'qwen', 'dashscope'],
  doubao: ['bytedance', 'volcengine', 'doubao'],
  nvidia: ['nvidia'],
  openrouter: ['openrouter'],
  ollama: ['ollama'],
  local: ['ollama', 'lmstudio'],
  groq: ['groq'],
  mistral: ['mistral'],
  cohere: ['cohere'],
  xai: ['xai'],
  grok: ['xai'],
  minimax: ['minimax'],
  stepfun: ['stepfun'],
  wenxin: ['baidu'],
  hunyuan: ['tencent', 'hunyuan'],
  spark: ['iflytek', 'spark'],
  '01-ai': ['zero-one-ai'],
  baichuan: ['baichuan'],
  agnes: ['agnes'],
};

function providerCandidates(provider: string): string[] {
  const p = (provider || '').toLowerCase();
  const cands = [p, ...(PROVIDER_ALIASES[p] || [])];
  if (catalog) {
    // 模糊补位：models.dev 的 provider id 与我们的 id 互相包含即视为候选（去重）
    for (const pid of Object.keys(catalog)) {
      const pl = pid.toLowerCase();
      if (p && (pl.includes(p) || p.includes(pl)) && !cands.includes(pid)) cands.push(pid);
    }
  }
  return cands;
}

export interface ContextLookup {
  context?: number;
  output?: number | null;
}

const tailOf = (id: string) => id.split('/').pop() || id;

/**
 * 从 models.dev 目录查模型的上下文窗口 / 输出上限。
 * 匹配顺序：候选 provider 内精确 id → 候选内 '/' 末段 → 全目录 '/' 末段兜底。
 * 未加载或查不到返回 null（调用方如实显示「未知」）。
 */
export function lookupModelsDevContext(provider: string, modelId: string): ContextLookup | null {
  if (!catalog || !modelId) return null;
  const mid = modelId.trim();
  const tail = tailOf(mid);
  for (const pid of providerCandidates(provider)) {
    const pmap = catalog[pid];
    if (!pmap) continue;
    if (pmap[mid]) return pmap[mid];
    const hit = Object.keys(pmap).find((k) => tailOf(k) === tail);
    if (hit) return pmap[hit];
  }
  // 跨 provider 末段兜底（如 nvidia 的 deepseek-ai/xxx 在 deepseek-ai 名下）
  for (const pmap of Object.values(catalog)) {
    const hit = Object.keys(pmap).find((k) => tailOf(k) === tail);
    if (hit) return pmap[hit];
  }
  return null;
}

/** 测试注入（仅 __tests__ 使用） */
export function __setContextCatalogForTest(c: ContextCatalog | null) {
  catalog = c;
  loadPromise = null;
}
