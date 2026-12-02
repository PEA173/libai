/**
 * 供应商目录（T-195）：前端唯一入口 —— **只吃后端那一份**。
 *
 * 后端真源：backend/app/core/provider_catalog.py（人工覆盖层）
 *         + backend/app/services/provider_sync.py（上游 models.dev 自动同步）
 * 端点：GET /api/ai/providers?region=auto|cn|intl
 *
 * 这里刻意**不保留任何本地供应商清单、不内置地址表**：
 * 拉不到就返回空/抛错，由调用方给中性提示（绝不悄悄回退到硬编码表——
 * 那样后端改了目录前端会继续显示旧地址，问题还会更难查）。
 */
import client from './client';
import { unwrapPayload } from './unwrap';

/** 地址区域偏好：auto = 由后端按本机区域推断 */
export type AddressRegion = 'auto' | 'cn' | 'intl';

export interface ProviderCatalogEntry {
  id: string;
  name: string;
  /** 后端分类（国内/国外/本地/聚合/自建）；上游新增且未归类时为空串（不猜） */
  category: string;
  /** 只写真实存在的地址键：cn / intl / local / api */
  baseUrls: Record<string, string>;
  /** 后端按区域偏好解析出的默认地址 */
  baseUrl: string;
  requiresKey: boolean;
  keyEnv: string;
  docsUrl: string;
  aliases: string[];
  /** 上游新增、尚未人工归类（后端同步层标记） */
  needsReview?: boolean;
  /** 上游已删除，条目仍保留（后端永不自动删除） */
  removedUpstream?: boolean;
}

export interface ProviderCatalogSnapshot {
  region: AddressRegion;
  /** auto 时后端推断出的实际区域 */
  resolvedRegion: string;
  categories: string[];
  total: number;
  providers: ProviderCatalogEntry[];
  /** 是否已加载过上游同步缓存（没加载 = 只有我们的覆盖层） */
  cachePresent: boolean;
}

const str = (value: unknown): string => (typeof value === 'string' ? value : '');

/** 后端是 snake_case，前端统一转成 camelCase（client.ts 不做字段转换） */
export function toCatalogEntry(raw: any): ProviderCatalogEntry {
  const baseUrlsRaw = raw?.baseUrls ?? raw?.base_urls ?? {};
  const baseUrls: Record<string, string> = {};
  if (baseUrlsRaw && typeof baseUrlsRaw === 'object') {
    for (const [key, value] of Object.entries(baseUrlsRaw as Record<string, unknown>)) {
      const url = str(value).trim();
      if (url) baseUrls[key] = url;
    }
  }
  const needsReview = raw?.needsReview ?? raw?.needs_review;
  const removedUpstream = raw?.removedUpstream ?? raw?.removed_upstream;
  const aliasesRaw = raw?.aliases;
  return {
    id: str(raw?.id),
    name: str(raw?.name) || str(raw?.id),
    category: str(raw?.category),
    baseUrls,
    baseUrl: str(raw?.baseUrl ?? raw?.base_url).trim(),
    requiresKey: (raw?.requiresKey ?? raw?.requires_key) !== false,
    keyEnv: str(raw?.keyEnv ?? raw?.key_env),
    docsUrl: str(raw?.docsUrl ?? raw?.docs_url),
    aliases: Array.isArray(aliasesRaw) ? aliasesRaw.filter((a: unknown): a is string => typeof a === 'string') : [],
    ...(needsReview === true ? { needsReview: true } : {}),
    ...(removedUpstream === true ? { removedUpstream: true } : {}),
  };
}

/**
 * 拉供应商目录。失败直接抛（调用方给中性提示），**没有本地兜底表**。
 * 响应形状兼容「已解包」与「未解包」两种（client.ts 拦截器返回已解包的 {code,message,data}）。
 */
export async function fetchProviderCatalog(region: AddressRegion = 'auto'): Promise<ProviderCatalogSnapshot> {
  const resp: any = await client.get('/ai/providers', { params: { region } });
  const payload = unwrapPayload(resp) ?? {};
  const rawProviders = payload?.providers;
  const providers = Array.isArray(rawProviders) ? rawProviders.map(toCatalogEntry) : [];
  const regionRaw = str(payload?.region) || region;
  const resolved = str(payload?.resolvedRegion ?? payload?.resolved_region);
  return {
    region: (regionRaw === 'cn' || regionRaw === 'intl' ? regionRaw : 'auto') as AddressRegion,
    resolvedRegion: resolved || 'intl',
    categories: Array.isArray(payload?.categories) ? payload.categories.map(str).filter(Boolean) : [],
    total: providers.length,
    providers,
    cachePresent: (payload?.sync?.cachePresent ?? payload?.sync?.cache_present) === true,
  };
}
