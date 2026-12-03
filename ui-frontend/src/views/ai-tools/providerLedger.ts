/**
 * T-401：「模型配置」页的提供商分组视图。
 *
 * 数字口径（用户明确要求）：**模型数 / 密钥数 / 协议一律读后端**
 * （GET /api/ai/model-config 的 data.providers，由 T-384 的 provider ledger 计算）。
 * 前端这里只做三件事：把后端行读成结构、把它和本页已有的模型分组对齐、
 * 拼卡片摘要文案。**不自己数密钥**，也不猜协议。
 */
import {
  MODEL_PROVIDER_DELETE_MODELS_AFTER,
  MODEL_PROVIDER_DELETE_MODELS_BEFORE,
  MODEL_PROVIDER_DELETE_SIMPLE,
  MODEL_PROVIDER_LOCAL_NO_KEY,
  MODEL_PROVIDER_UNIT_KEYS,
  MODEL_PROVIDER_UNIT_MODELS,
} from '@/design-system/copy/plainCopy';

/** 后端 protocol 字段的四个取值（openai / gemini / anthropic / ollama） */
export const PROVIDER_PROTOCOLS = ['openai', 'gemini', 'anthropic', 'ollama'] as const;
export type ProviderProtocol = (typeof PROVIDER_PROTOCOLS)[number];

export interface ProviderLedgerMember {
  id: string;
  modelId: string;
  name: string;
  enabled: boolean;
}

/** 后端 data.providers 的一行（字段名与后端 provider_summary 一致） */
export interface ProviderLedgerRow {
  id: string;
  name: string;
  baseUrl: string;
  /** 后端没给就是空串：卡片上就不显示协议，绝不编一个 */
  protocol: ProviderProtocol | '';
  enabled: boolean;
  /** 后端算好的模型数 */
  modelCount: number;
  /** 后端算好的密钥数（前端不再数 apiKeys） */
  keyCount: number;
  members: ProviderLedgerMember[];
}

export function normalizeBaseUrl(url?: string | null): string {
  return String(url || '').trim().replace(/\/+$/, '').toLowerCase();
}

/**
 * 读 GET /api/ai/model-config 的返回。
 * 返回 null = **后端没给 providers 段**（老后端 / 拉取失败）：调用方退回本页原有聚合，
 * 并且不显示任何「后端数字」；返回 [] = 后端明确说一家都没有（空态）。
 */
export function readProviderLedger(payload: unknown): ProviderLedgerRow[] | null {
  const root: any = payload ?? null;
  const data: any = root && typeof root === 'object' && 'data' in root ? root.data : root;
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  const raw = data.providers;
  if (!Array.isArray(raw)) return null;
  const rows: ProviderLedgerRow[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const id = String((item as any).id || '').trim();
    if (!id) continue;
    const protocol = String((item as any).protocol || '').trim().toLowerCase();
    rows.push({
      id,
      name: String((item as any).name || id),
      baseUrl: normalizeBaseUrl((item as any).baseUrl),
      protocol: (PROVIDER_PROTOCOLS as readonly string[]).includes(protocol)
        ? (protocol as ProviderProtocol)
        : '',
      enabled: (item as any).enabled !== false,
      modelCount: Number.isFinite((item as any).modelCount) ? Number((item as any).modelCount) : 0,
      keyCount: Number.isFinite((item as any).keyCount) ? Number((item as any).keyCount) : 0,
      members: Array.isArray((item as any).models)
        ? ((item as any).models as any[]).filter(m => m && typeof m === 'object').map(m => ({
          id: String(m.id || ''),
          modelId: String(m.modelId || ''),
          name: String(m.name || ''),
          enabled: m.enabled !== false,
        }))
        : [],
    });
  }
  return rows;
}

/**
 * 「已删除」的提供商墓碑：本页删除时清空密钥并停用（后端没有删 provider 的接口，
 * 见 docs/T-401-提供商分组.md），所以 enabled=false + 0 模型 + 0 密钥 = 用户已经删掉了它。
 * 只是停用但还有模型的提供商**不会**被藏起来。
 */
export function isRemovedProvider(row: ProviderLedgerRow): boolean {
  return row.enabled === false && row.modelCount === 0 && row.keyCount === 0;
}

/** 后端行 ↔ 本页分组：先认 id，再认 baseUrl（provider 路由字符串与账本 id 不一定同名） */
export function matchLedgerRow(
  rows: ProviderLedgerRow[] | null,
  group: { provider: string; baseUrl?: string },
): ProviderLedgerRow | null {
  if (!rows) return null;
  const base = normalizeBaseUrl(group.baseUrl);
  const provLower = String(group.provider || '').trim().toLowerCase();
  return rows.find(r => r.id === group.provider)
    || (provLower ? rows.find(r => r.id.toLowerCase() === provLower || r.name.toLowerCase() === provLower) : undefined)
    || (base ? rows.find(r => r.baseUrl && r.baseUrl === base) : undefined)
    || null;
}

export function modelCountText(count: number): string {
  return `${count} ${MODEL_PROVIDER_UNIT_MODELS}`;
}

export function keyCountText(count: number): string {
  return `${count} ${MODEL_PROVIDER_UNIT_KEYS}`;
}

/** 卡片摘要：`openai · 4 个模型 · 1 份密钥`（本地家族不吃「密钥」这套，写免 Key） */
export function providerSummaryText(input: {
  protocol: ProviderProtocol | '';
  modelCount: number;
  keyCount: number;
  isLocalFamily: boolean;
}): string {
  const parts: string[] = [];
  if (input.protocol) parts.push(input.protocol);
  parts.push(modelCountText(input.modelCount));
  parts.push(input.isLocalFamily ? MODEL_PROVIDER_LOCAL_NO_KEY : keyCountText(input.keyCount));
  return parts.join(' · ');
}

/** 删除确认文案：下面还有模型时必须说清楚会连带删掉 */
export function deleteProviderConfirmText(modelCount: number): string {
  if (modelCount > 0) {
    return `${MODEL_PROVIDER_DELETE_MODELS_BEFORE} ${modelCount} ${MODEL_PROVIDER_DELETE_MODELS_AFTER}`;
  }
  return MODEL_PROVIDER_DELETE_SIMPLE;
}
