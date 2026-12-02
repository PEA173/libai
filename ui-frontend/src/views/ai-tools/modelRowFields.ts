/**
 * T-386：提供商弹窗里的模型行——容量的文本读写与整表请求体。
 *
 * 结构照 DSH 本体（packages/client/ui-settings-models/src/client/ModelListEditor.tsx）
 * 行内编辑：容量按人写的样子编辑（`256K` / `32K`），保存前才换成数字；
 * 留空 = 那一行**不声明**这个数字，请求体里连字段都不出现（T-382 的「不编数」）。
 */
import type { ModelConfig } from '@/stores/useSettingsStore';

/** 一行容量文本 → 数字。空文本/读不懂 = undefined（不声明，不编默认值）。 */
export function parseCapacityText(raw: unknown): number | undefined {
  if (typeof raw === 'number') return Number.isFinite(raw) && raw > 0 ? Math.round(raw) : undefined;
  const text = String(raw ?? '').trim();
  if (text.length === 0) return undefined;
  const matched = /^(\d+(?:\.\d+)?)\s*([kKmM])?$/.exec(text);
  if (!matched) return undefined;
  const scale = matched[2] === undefined ? 1 : (matched[2].toLowerCase() === 'k' ? 1000 : 1_000_000);
  const value = Number(matched[1]) * scale;
  return Number.isFinite(value) && value > 0 ? Math.round(value) : undefined;
}

/** 数字 → 该行输入框里显示的文本。没有数字就是空（靠 placeholder 提示，不写假值）。 */
export function formatCapacityText(value: unknown): string {
  const parsed = typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : undefined;
  return parsed === undefined ? '' : String(parsed);
}

/**
 * 模型行覆盖：只写这一行真正拥有的字段。
 * 密钥与地址是提供商级，不在这里（层级：改它们影响该提供商下所有模型）。
 */
export interface ModelRowPatch {
  /** 已保存的模型配置 id；新行没有 */
  configId: string;
  /** 调用名（模型 ID） */
  modelId: string;
  /** 显示名；留空 = 用调用名（与本体一致） */
  name: string;
  contextWindow?: number;
  maxTokens?: number;
  capabilities?: string[];
  reasoningEfforts?: string[];
  enabled?: boolean;
}

/** 提供商级覆盖：地址与密钥池，写一次，落在这个提供商下的每一行上 */
export interface ProviderLevelPatch {
  provider: string;
  baseUrl?: string;
  /** 只有用户真改过密钥才传（未改就整段不提交，后端保留旧池） */
  apiKeys?: unknown[];
  /**
   * custom 路由下按地址圈定作用域：账本型提供商（ly 等）的 provider 字符串是 custom，
   * 不带这个字段会把其它自定义端点的模型一起改写。
   */
  scopeBaseUrl?: string;
}

const positive = (value: unknown): number | undefined =>
  typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.round(value) : undefined;

const present = (value: unknown): boolean => Array.isArray(value) ? value.length > 0 : value !== undefined && value !== null;

/** 一行存量模型 → 请求体里那一项 */
export function serializeModelConfig(model: ModelConfig): Record<string, unknown> {
  const raw = model as Record<string, any>;
  const maxTokens = positive(raw.maxTokens);
  const contextWindow = positive(raw.contextWindow);
  const reasoningEfforts = Array.isArray(raw.reasoningEfforts) && raw.reasoningEfforts.length > 0
    ? raw.reasoningEfforts
    : undefined;
  const capabilities = Array.isArray(raw.capabilities) && raw.capabilities.length > 0 ? raw.capabilities : undefined;
  return {
    id: model.id,
    name: model.name,
    provider: model.provider,
    baseUrl: model.baseUrl || '',
    modelId: String(raw.model || raw.modelId || ''),
    ...(maxTokens === undefined ? {} : { maxTokens }),
    ...(contextWindow === undefined ? {} : { contextWindow }),
    temperature: raw.temperature ?? 1,
    topP: raw.topP ?? 0.9,
    frequencyPenalty: raw.frequencyPenalty ?? 0,
    presencePenalty: raw.presencePenalty ?? 0,
    isDefault: raw.isDefault === true,
    enabled: raw.enabled !== false,
    ...(capabilities === undefined ? {} : { capabilities }),
    ...(reasoningEfforts === undefined ? {} : { reasoningEfforts }),
    ...(raw.defaultReasoningEffort ? { defaultReasoningEffort: raw.defaultReasoningEffort } : {}),
    ...(present(raw.imageParams) ? { imageParams: raw.imageParams } : {}),
    ...(present(raw.videoParams) ? { videoParams: raw.videoParams } : {}),
    ...(raw.architecture ? { architecture: raw.architecture } : {}),
    ...(raw.parameterSchema ? { parameterSchema: raw.parameterSchema } : {}),
  };
}

/**
 * 把一行的改动盖到它自己那一项上。
 *
 * T-386（用户拍板）：模型行只编辑调用名与显示名。**没提供的字段一律原样留着**——
 * contextWindow / maxTokens / capabilities / reasoningEfforts / enabled 界面不编辑，
 * 所以不能因为 patch 里没有就把它们删掉（整表替换会真的抹掉）。只有明确提供了值时才覆盖。
 */
export function applyModelRowPatch(
  base: Record<string, unknown>,
  patch: ModelRowPatch,
): Record<string, unknown> {
  const next: Record<string, any> = { ...base };
  next.modelId = patch.modelId;
  next.name = patch.name || patch.modelId;
  for (const field of ["contextWindow", "maxTokens"] as const) {
    const value = positive(patch[field]);
    if (value !== undefined) next[field] = value;
  }
  if (Array.isArray(patch.capabilities) && patch.capabilities.length > 0) next.capabilities = patch.capabilities;
  if (Array.isArray(patch.reasoningEfforts) && patch.reasoningEfforts.length > 0) next.reasoningEfforts = patch.reasoningEfforts;
  if (patch.enabled !== undefined) next.enabled = patch.enabled !== false;
  return next;
}

/** 提供商级覆盖：地址与密钥池落在该提供商下的每一行（数据层还没有 provider 对象） */
export function applyProviderPatch(
  base: Record<string, unknown>,
  patch: ProviderLevelPatch,
): Record<string, unknown> {
  const next: Record<string, any> = { ...base };
  if (patch.baseUrl !== undefined && patch.baseUrl !== '') next.baseUrl = patch.baseUrl;
  if (patch.apiKeys !== undefined) next.apiKeys = patch.apiKeys;
  return next;
}

/**
 * 整表请求体：**别的行原样带上**（T-382 修过的坑：整表替换会抹掉没提交的字段）。
 * 只改传进来的那几行，其余行按 store 里的值还原。
 */
export function buildModelConfigTable(opts: {
  models: ModelConfig[];
  rowPatches?: ModelRowPatch[];
  provider?: ProviderLevelPatch;
}): Record<string, unknown>[] {
  const patches = new Map((opts.rowPatches || []).map(patch => [patch.configId, patch]));
  const normUrl = (value: unknown): string =>
    String(value ?? '').trim().replace(/\/+$/, '').toLowerCase();
  const scope = normUrl(opts.provider?.scopeBaseUrl);
  return opts.models.map((model) => {
    const base = serializeModelConfig(model);
    let next = base;
    if (opts.provider && model.provider === opts.provider.provider
      && (!scope || normUrl((model as { baseUrl?: string }).baseUrl) === scope)) {
      next = applyProviderPatch(next, opts.provider);
    }
    const patch = patches.get(model.id);
    return patch ? applyModelRowPatch(next, patch) : next;
  });
}
