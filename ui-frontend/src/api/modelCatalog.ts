/**
 * T-444：模型选择器的「显示名 + 分组名」读取口。
 *
 * 两件事，两份后端真源（前端不存第二份表，也不猜）：
 * 1. **目录里的模型显示名**：POST /api/ai/models/fetch-remote {provider}
 *    命中 DSH 内置目录时后端不联网（T-423）；目录不认识的 provider，因为请求里不带
 *    baseUrl，后端立刻回 code 1（同样不联网）。所以选择器展开时可以放心按家拉一遍。
 * 2. **提供商显示名 + 模型归属哪一家**：GET /api/ai/model-config 的 data.providers
 *    —— 与「模型配置」页同一份账本（T-401）。分组标题用它，绝不用 provider 内部 id。
 *
 * 缓存按「本次要查的 provider 集合」做模块级记忆：三个 AI 面板共用一个选择器，
 * 同一个集合只打一轮请求。
 */
import client from './client';
import { unwrapPayload } from './unwrap';

/** 账本里的一行提供商（只取选择器要用的三件事） */
export interface LedgerProviderEntry {
  id: string;
  /** 提供商显示名（「NVIDIA NIM」「Agnes AI」「本地引擎」…） */
  name: string;
  /** 这家名下的模型 id（用于把一条模型配置归到正确的那一家） */
  modelIds: string[];
}

export interface ModelDisplaySources {
  /** providerId → (模型 id → 目录显示名) */
  catalogNames: Record<string, Record<string, string>>;
  /** 账本顺序 = 分组顺序（T-401 同一份账本） */
  ledger: LedgerProviderEntry[];
}

export const EMPTY_DISPLAY_SOURCES: ModelDisplaySources = { catalogNames: {}, ledger: [] };

const str = (v: unknown): string => (typeof v === 'string' ? v : '');

/** GET /api/ai/model-config → 账本里的提供商行（读不到给空数组，不编造） */
export function readLedgerEntries(payload: unknown): LedgerProviderEntry[] {
  const data: any = unwrapPayload(payload);
  const raw = data?.providers;
  if (!Array.isArray(raw)) return [];
  const rows: LedgerProviderEntry[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const id = str((item as any).id).trim();
    if (!id) continue;
    const members = Array.isArray((item as any).models) ? (item as any).models : [];
    const modelIds = members
      .map((m: any) => str(m?.modelId ?? m?.model_id ?? m?.id).trim())
      .filter(Boolean);
    rows.push({ id, name: str((item as any).name).trim() || id, modelIds });
  }
  return rows;
}

/** POST /api/ai/models/fetch-remote → (模型 id → 目录显示名)；名字与 id 相同的不收（没有信息量） */
export function readCatalogNames(payload: unknown): Record<string, string> {
  const data: any = unwrapPayload(payload);
  const raw = data?.models;
  if (!Array.isArray(raw)) return {};
  const map: Record<string, string> = {};
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const id = str((item as any).id).trim();
    const name = str((item as any).name).trim();
    if (id && name && name !== id) map[id] = name;
  }
  return map;
}

const cache = new Map<string, Promise<ModelDisplaySources>>();

/** 只给测试用：清掉模块级记忆，让下一轮重新读后端 */
export function resetModelDisplaySourcesCache(): void {
  cache.clear();
}

async function loadOne(provider: string): Promise<Record<string, string>> {
  try {
    const resp = await client.post('/ai/models/fetch-remote', { provider });
    return readCatalogNames(resp);
  } catch {
    // 目录里没有这家：不算错误，选择器照常显示它自己的名字
    return {};
  }
}

async function load(providers: string[]): Promise<ModelDisplaySources> {
  let ledger: LedgerProviderEntry[] = [];
  try {
    const resp = await client.get('/ai/model-config');
    ledger = readLedgerEntries(resp);
  } catch {
    // 账本读不到：分组退回目录名/provider 本身，界面不空
    ledger = [];
  }
  // 账本能把模型归到「另一家」名下（例如配置里 provider=custom，账本记在 Ollama Cloud），
  // 所以真正要拉目录名的是「请求的 provider ∪ 账本里的 provider」。
  const wanted = Array.from(new Set(
    [...providers, ...ledger.map(p => p.id)].map(p => str(p).trim()).filter(Boolean),
  ));
  const pairs = await Promise.all(wanted.map(async id => [id, await loadOne(id)] as const));
  const catalogNames: Record<string, Record<string, string>> = {};
  for (const [id, map] of pairs) {
    if (Object.keys(map).length > 0) catalogNames[id] = map;
  }
  return { catalogNames, ledger };
}

/**
 * 读一批 provider 的显示名来源。**不会 reject**（读不到就少几条名字，界面照常能用）。
 */
export function fetchModelDisplaySources(providers: string[]): Promise<ModelDisplaySources> {
  const key = Array.from(new Set((providers || []).map(p => str(p).trim()).filter(Boolean))).sort().join('|');
  if (!key) return Promise.resolve(EMPTY_DISPLAY_SOURCES);
  const hit = cache.get(key);
  if (hit) return hit;
  const pending = load(key.split('|'));
  cache.set(key, pending);
  return pending;
}
