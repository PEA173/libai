import type React from 'react';
import { PROVIDER_LOGOS } from '@/utils/providerLogos';

// ========== 参数量(B)与显存需求推算 ==========
export const getModelParamSize = (repoId: string): string => {
  const m = repoId.match(/(\d+(?:\.\d+)?)\s*[Bb]/);
  return m ? m[1].toUpperCase() + 'B' : '';
};

export const getVramRange = (paramSize: string): { range: string; minVram: number } => {
  if (!paramSize) return { range: '', minVram: 0 };
  const n = parseFloat(paramSize);
  if (n <= 2.5) return { range: '1.5G - 2.5G', minVram: 2 };
  if (n <= 4.5) return { range: '2.5G - 4G', minVram: 4 };
  if (n <= 9) return { range: '5G - 8G', minVram: 6 };
  if (n <= 15) return { range: '8G - 12G', minVram: 10 };
  if (n <= 35) return { range: '16G - 24G', minVram: 16 };
  if (n <= 75) return { range: '40G - 48G', minVram: 40 };
  return { range: '48G+', minVram: 48 };
};

// ========== 全网 GGUF 检索的分词与关键词高亮 ==========
export type GgufMatchField = 'name' | 'id' | 'author' | 'description';
export interface GgufMatch { field: GgufMatchField; terms: string[] }
export interface GgufHighlightSegment { text: string; hit: boolean }

/** 按空白切词：qwen 3b gguf 切成 ['qwen','3b','gguf']（小写、去空、去重保序） */
export function splitSearchTerms(query: string): string[] {
  const terms: string[] = [];
  for (const raw of String(query || '').trim().split(/\s+/)) {
    const term = raw.trim().toLowerCase();
    if (term && !terms.includes(term)) terms.push(term);
  }
  return terms;
}

/**
 * 把一段文字切成「命中 / 非命中」的连续片段。
 * 大小写不敏感匹配，但切片一律取自原文 —— 显示保持原文大小写。
 */
export function highlightSegments(text: string, terms: string[]): GgufHighlightSegment[] {
  const source = String(text ?? '');
  if (!source) return [];
  const lowered = source.toLowerCase();
  const ranges: Array<[number, number]> = [];
  for (const term of terms || []) {
    const needle = String(term || '').toLowerCase();
    if (!needle) continue;
    let at = lowered.indexOf(needle);
    while (at !== -1) {
      ranges.push([at, at + needle.length]);
      at = lowered.indexOf(needle, at + 1);
    }
  }
  if (ranges.length === 0) return [{ text: source, hit: false }];
  ranges.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const merged: Array<[number, number]> = [];
  for (const range of ranges) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
    else merged.push([range[0], range[1]]);
  }
  const segments: GgufHighlightSegment[] = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor) segments.push({ text: source.slice(cursor, start), hit: false });
    segments.push({ text: source.slice(start, end), hit: true });
    cursor = end;
  }
  if (cursor < source.length) segments.push({ text: source.slice(cursor), hit: false });
  return segments;
}

/** 从模型名/文件名解析量化规格（Q4_K_M / Q8_0 / F16），解析不出返回空串（不编） */
const GGUF_QUANT_RE = /(iq[1-4](?:_[a-z0-9]+)*|q[2-8](?:_[a-z0-9]+)*|bf16|fp16|f16)/i;
export function parseGgufQuant(text: string): string {
  const found = String(text || '').match(GGUF_QUANT_RE);
  return found ? found[1].toUpperCase() : '';
}

/**
 * 关键词高亮：命中的词各自一个 span，其余文字原样输出。
 */
export function HighlightedText({ text, terms }: { text?: string | null; terms: string[] }) {
  const segments = highlightSegments(String(text ?? ''), terms);
  if (segments.length === 0) return null;
  return (
    <>
      {segments.map((segment, index) => (
        segment.hit ? (
          <span
            key={index}
            data-hit="1"
            style={{ background: 'var(--ds-accent-soft)', color: 'inherit', fontWeight: 700, borderRadius: 3, padding: '0 1px' }}
          >
            {segment.text}
          </span>
        ) : (
          <span key={index} data-hit="0">{segment.text}</span>
        )
      ))}
    </>
  );
}

/** 声明窗口的合法区间（与后端 MIN/MAX_DECLARED_CONTEXT_WINDOW 同口径） */
export const MIN_DECLARED_CONTEXT_WINDOW = 1_000;
export const MAX_DECLARED_CONTEXT_WINDOW = 10_000_000;

export type DeclaredWindowSource = 'engine' | 'model' | 'catalog:models.dev' | 'catalog:builtin' | 'unknown';

export function describeDeclaredWindowSource(source: DeclaredWindowSource): string {
  if (source === 'engine') return '引擎启动参数';
  if (source === 'model') return '模型声明';
  if (source === 'unknown') return '未识别';
  return '目录';
}

// ========== 本地推理引擎：读时归一的唯一判据 ==========
export const LOCAL_ENGINE_PROVIDER = 'local-engine';
export const LOCAL_ENGINE_GROUP_NAME = '本地引擎';

const LOCAL_MODEL_PROVIDERS: ReadonlySet<string> = new Set(['local', 'ollama', LOCAL_ENGINE_PROVIDER]);

export function isLocalModelProvider(provider?: string | null): boolean {
  return LOCAL_MODEL_PROVIDERS.has(String(provider || ''));
}

export const LOCAL_ENGINE_ENDPOINTS: Array<{ port: number; modelIds: string[] }> = [
  { port: 8090, modelIds: ['qwen2.5-vl-3b-instruct'] },
];

const LOOPBACK_HOSTS = ['127.0.0.1', 'localhost', '::1'];

export function loopbackPortOf(baseUrl?: string): number | null {
  const raw = String(baseUrl || '').trim();
  if (!raw) return null;
  const withScheme = raw.includes('://') ? raw : `http://${raw}`;
  try {
    const url = new URL(withScheme);
    const host = url.hostname.split('[').join('').split(']').join('');
    if (!LOOPBACK_HOSTS.includes(host)) return null;
    const port = url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80;
    return Number.isFinite(port) ? port : null;
  } catch {
    return null;
  }
}

export function isLocalEngineModel(
  model?: { provider?: string; baseUrl?: string; modelId?: string; model?: string; name?: string } | null,
): boolean {
  if (!model) return false;
  if (String(model.provider || '') === LOCAL_ENGINE_PROVIDER) return true;
  const modelId = String(model.modelId || model.model || '').trim();
  const port = loopbackPortOf(model.baseUrl);
  return LOCAL_ENGINE_ENDPOINTS.some(
    (ep) => (port !== null && port === ep.port) || (modelId !== '' && ep.modelIds.includes(modelId)),
  );
}

export function describeEngineState(state?: string): string {
  if (state === 'ready') return '运行中';
  if (state === 'warming') return '启动中';
  if (state === 'failed') return '启动失败';
  if (state === 'model_missing') return '模型文件缺失';
  return '未启动';
}

export interface DeclaredContextWindowParse {
  ok: boolean;
  value?: number;
  message?: string;
}

export function parseDeclaredContextWindow(raw: unknown): DeclaredContextWindowParse {
  if (raw === undefined || raw === null || String(raw).trim() === '') {
    return { ok: true, value: undefined };
  }
  const text = String(raw).trim();
  const num = Number(text);
  if (!Number.isFinite(num) || !Number.isInteger(num)) {
    return { ok: false, message: `请填 ${MIN_DECLARED_CONTEXT_WINDOW} 到 ${MAX_DECLARED_CONTEXT_WINDOW} 之间的整数；留空则按模型目录推断` };
  }
  if (num < MIN_DECLARED_CONTEXT_WINDOW || num > MAX_DECLARED_CONTEXT_WINDOW) {
    return { ok: false, message: `请填 ${MIN_DECLARED_CONTEXT_WINDOW} 到 ${MAX_DECLARED_CONTEXT_WINDOW} 之间的整数；留空则按模型目录推断` };
  }
  return { ok: true, value: num };
}

export interface ModelInfo {
  id: string;
  name: string;
  provider: string;
  enabled?: boolean;
  reasoningEfforts?: string[];
  contextWindow?: number;
  apiKey: string;
  apiKeys?: Array<{
    keyId: string;
    key?: string;
    maskedKey?: string;
    label?: string;
    enabled?: boolean;
    status?: string;
    statusLabel?: string;
    cooldownUntil?: number;
    failCount?: number;
    lastError?: string;
    lastUsedAt?: number;
    keep?: boolean;
    delete?: boolean;
  }>;
  baseUrl: string;
  modelId: string;
  maxTokens: number;
  temperature: number;
  isDefault: boolean;
  status: 'connected' | 'disconnected' | 'error';
  capabilities?: string[];
  imageParams?: Record<string, any>;
  videoParams?: Record<string, any>;
  architecture?: string;
  parameterSchema?: unknown;
}

export interface DiagnosisResult {
  status: 'connected' | 'error';
  message: string;
  provider: string;
  requestedModel: string;
  actualModel: string | null;
  requestId: string | null;
  latencyMs: number | null;
  usage: {
    promptTokens: number;
    completionTokens: number;
    totalTokens: number;
  } | null;
  reasoningContent: string | null;
  responseContent: string | null;
  rawResponse: string | null;
  errorDetail: string | null;
  diagnostics?: {
    engine_status: string;
    model_registered: string;
    vram_status: string;
    processor: string;
    size_on_disk: string;
    error_msg: string;
  } | null;
}

export const PRESET_MODEL_DEFAULTS: Record<string, { modelId: string; maxTokens?: number; temperature?: number }> = {
  deepseek:           { modelId: 'deepseek-v4-flash', maxTokens: 8192 },
  openai:             { modelId: 'gpt-4o-mini', maxTokens: 16384 },
  anthropic:          { modelId: 'claude-sonnet-4-20250514', maxTokens: 8192 },
  google:             { modelId: 'gemini-2.0-flash', maxTokens: 8192 },
  zhipu:              { modelId: 'glm-4-flash', maxTokens: 4096 },
  kimi:               { modelId: 'moonshot-v1-8k', maxTokens: 8192 },
  doubao:             { modelId: 'doubao-pro-4k', maxTokens: 4096 },
  qianwen:            { modelId: 'qwen-plus', maxTokens: 8192 },
  // 与后端 PROVIDER_DEFAULT_MODELS / provider 列表 defaultModel 收敛同一值：
  // 旧 meta/llama-3-70b-instruct 已不在英伟达预设货架（providerPresets nvidia 首选）中，
  // 改用货架首选且回退链实测在用的 nemotron-3.5-lightning，避免默认名 404/410。
  nvidia:             { modelId: 'nvidia/nemotron-3.5-lightning-30b-a3b', maxTokens: 8192 },
  mimo:               { modelId: 'mimo-v2.5-pro', maxTokens: 8192 },
  meituan:            { modelId: 'LongCat-2.0', maxTokens: 8192, temperature: 0.8 },
  baichuan:           { modelId: 'Baichuan4-Turbo', maxTokens: 4096 },
  minimax:            { modelId: 'abab6.5-chat', maxTokens: 4096 },
  wenxin:             { modelId: 'ernie-4.0-8k-latest', maxTokens: 8192 },
  hunyuan:            { modelId: 'hunyuan-pro', maxTokens: 8192 },
  spark:              { modelId: 'generalv3.5', maxTokens: 8192 },
  stepfun:            { modelId: 'step-1-8k', maxTokens: 8192 },
  '01-ai':            { modelId: 'yi-large', maxTokens: 8192 },
  groq:               { modelId: 'llama-3.3-70b-versatile', maxTokens: 8192 },
  mistral:            { modelId: 'mistral-large-latest', maxTokens: 8192 },
  cohere:             { modelId: 'command-r-plus', maxTokens: 8192 },
  grok:               { modelId: 'grok-2-latest', maxTokens: 8192 },
  openrouter:         { modelId: '', maxTokens: 8192 },
  ollama:             { modelId: 'llama3', maxTokens: 4096 },
  openai_compatible:  { modelId: '', maxTokens: 4096 },
  custom:             { modelId: '', maxTokens: 4096 },
  agnes:              { modelId: 'agnes-2.0-flash', maxTokens: 8192 },
};

export const providerColorMap: Record<string, string> = Object.fromEntries(
  Object.entries(PROVIDER_LOGOS).map(([key, value]) => [key, value.color])
);

/**
 * 功能域模型绑定（featureModelMapping）的可编辑域。
 * 键集合与 useSettingsStore.setFeatureModelMapping 的 VALID_DOMAINS 一致，
 * 保存走既有 PUT /api/ai/model-config 的 featureModelMapping 字段。
 * 值语义（后端 llm_helper.validate_and_resolve_model）：缺省=跟随默认模型，
 * 'auto'=按场景智能匹配，其余为模型配置 id，失效时级联退回当前模型。
 */
export const FEATURE_DOMAINS = [
  { key: 'main_creation', label: '主力创作', description: '正文创作优先用的模型', icon: 'play' as const },
  { key: 'lightweight_inspiration', label: '轻量灵感', description: '起名、灵感、快速检查等轻量任务', icon: 'play' as const },
  { key: 'super_brain', label: '超级大脑', description: '大纲推演、因果与世界观等重推理任务', icon: 'play' as const },
  { key: 'cover_design', label: '封面设计', description: '文生图/图生图，支持多种图片模型', icon: 'image' as const },
  { key: 'video_gen', label: '视频生成', description: '文生视频/图生视频，支持 Sora、Kling 等', icon: 'play' as const },
];

export const FEATURE_DOMAIN_CAPABILITY: Record<string, string | null> = {
  main_creation: 'chat',
  lightweight_inspiration: 'chat',
  super_brain: 'chat',
  cover_design: 'image',
  video_gen: 'video',
};

/** 回退链条目的展示形态：只保留 provider/modelId，绝不把 apiKey 带进界面状态。 */
export interface FallbackChainEntry {
  configId?: string;
  provider: string;
  modelId: string;
  enabled: boolean;
}

/**
 * 从 GET /api/ai/model-config 返回里读 fallbackChain（只读展示）。
 * 后端 PUT /model-config 目前不接收 fallbackChain/fallbackConfig，
 * 且链条目自带 apiKey/baseUrl，故前端不提供编辑、不编造保存接口。
 * 返回 null = 后端没给该段（老后端/拉取失败），[] = 明确为空链。
 */
export function readFallbackChain(payload: unknown): FallbackChainEntry[] | null {
  const root: any = payload ?? null;
  const data: any = root && typeof root === 'object' && 'data' in root ? root.data : root;
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  const raw = data.fallbackChain;
  if (!Array.isArray(raw)) return null;
  const out: FallbackChainEntry[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const provider = String((item as any).provider || '').trim();
    const modelId = String((item as any).modelId || (item as any).id || '').trim();
    if (!provider || !modelId) continue;
    out.push({ configId: String((item as any).configId || '') || undefined,
               provider, modelId, enabled: (item as any).enabled !== false });
  }
  return out;
}

export const getLaymanVerdict = (diag: any, success: boolean) => {
  if (!success) {
    return {
      title: '诊断结论：当前大模型无法使用',
      desc: '本地大脑引擎没有成功开启。通常原因为被杀毒软件拦截阻止，请确认退出杀毒软件后，重新点击刷新或重启电脑。',
      color: 'var(--ds-error-soft)',
      border: 'var(--ds-error-border)',
      titleColor: 'var(--ds-error)',
    };
  }
  const processor = diag.processor || '';
  if (processor.includes('100% GPU')) {
    return {
      title: '极佳！创作大脑处于起飞状态',
      desc: '您的模型已 100% 装载入显卡显存中！写字、续写、扩写速度将达到极速。您可以开始畅快写作了！',
      color: 'var(--ds-success-soft)',
      border: 'var(--ds-success-border)',
      titleColor: 'var(--ds-success)',
    };
  }
  if (processor.includes('混合')) {
    const gpuPercent = processor.match(/\d+/)?.[0] || '50';
    return {
      title: '良好！双重动力混合运行，写字速度正常',
      desc: `模型正由您的显卡和电脑内存混合驱动（其中显卡分担了 ${gpuPercent}% 的计算负载）。写字速度处于正常水平，可放心使用。`,
      color: 'var(--ds-warning-soft)',
      border: 'var(--ds-warning-border)',
      titleColor: 'var(--ds-warning)',
    };
  }
  if (processor.includes('100% CPU')) {
    return {
      title: '警告：大脑运行在慢速模式下',
      desc: '由于您的电脑显存较小，大模型被迫运行在纯内存中，打字速度会比较慢。建议去「模型检索」中搜索并下载更轻量的小尺寸模型（如 1.5B 或 3B），打字速度会瞬间起飞！',
      color: 'var(--ds-warning-soft)',
      border: 'var(--ds-warning-border)',
      titleColor: 'var(--ds-warning)',
    };
  }
  return {
    title: '诊断通过：大模型已就绪',
    desc: '大模型各项参数校验通过，您可以随时开始辅助创作。',
    color: 'var(--ds-success-soft)',
    border: 'var(--ds-success-border)',
    titleColor: 'var(--ds-success)',
  };
};

export const normalizeModelName = (name: string): string => {
  if (!name) return '';
  const baseName = name.split(':')[0];
  return baseName.replace(/[^a-zA-Z0-9]/g, '').toLowerCase();
};

export const getThemedStyles = (isDark: boolean): Record<string, React.CSSProperties> => ({
  container: {
    background: isDark ? 'var(--ds-bg-elevated, var(--ds-bg-base))' : 'var(--ds-bg-layout, var(--ds-bg-base))',
    minHeight: '100%',
    padding: '28px 32px 40px',
  },
  header: {
    background: isDark
      ? 'linear-gradient(135deg, var(--ds-bg-spotlight) 0%, var(--ds-bg-container) 60%)'
      : 'var(--ds-bg-container)',
    borderRadius: 16,
    padding: '20px 24px',
    marginBottom: 20,
    border: isDark ? '1px solid var(--ds-border-strong)' : '1px solid var(--ds-border-soft)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    flexWrap: 'wrap',
    gap: 12,
  },
  headerIcon: {
    width: 42,
    height: 42,
    borderRadius: 12,
    background: isDark ? 'linear-gradient(135deg, var(--ds-accent) 0%, var(--ds-accent-hover) 100%)' : 'var(--ds-accent)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    color: 'var(--ds-text-on-accent, var(--ds-text-inverse))',
    fontSize: 20,
    boxShadow: '0 4px 12px var(--ds-accent-shadow)',
  },
  modelCard: {
    background: 'var(--ds-bg-container)',
    borderRadius: 16,
    border: isDark ? '1px solid var(--ds-border-strong)' : '1px solid var(--ds-border-soft)',
  },
  modelCardDefault: {
    border: '1px solid var(--ds-accent)',
    boxShadow: '0 4px 18px var(--ds-accent-shadow)',
  },
  textMuted: { color: 'var(--ds-text-muted)', fontSize: 13 },
  textWhite: { color: 'var(--ds-text-primary)' },
  addButton: {
    borderColor: 'var(--ds-accent)',
    color: isDark ? 'var(--ds-accent-hover)' : 'var(--ds-accent)',
    background: 'var(--ds-accent-soft)',
  },
});
