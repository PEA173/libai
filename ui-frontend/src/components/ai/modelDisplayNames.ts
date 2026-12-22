/**
 * T-444：选择器里的「这一行该写什么名字、归到哪一组」——纯函数 + 一个读来源的 hook。
 *
 * 用户对比 DSH 本体提的口径：
 *   · 行里的主文本是**目录里的显示名**（不是模型 id，也不许省略号截断）；
 *   · 列表**按提供商分组**，标题是**账本里的提供商显示名**（「NVIDIA NIM」），不是内部 id；
 *   · 当前选中的那一组置顶，其余按账本顺序。
 *
 * 这里是唯一一处决定「读哪个名字」的地方：目录名 → 配置自己登记的显示名 → 只能用 id。
 * 不编造名字（后端没给就如实显示它登记的 id，并在界面上给足宽度让它换行可见）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { useEffect, useState } from 'react';
import {
  EMPTY_DISPLAY_SOURCES,
  fetchModelDisplaySources,
  type LedgerProviderEntry,
  type ModelDisplaySources,
} from '@/api/modelCatalog';

/** 选择器只关心这几个字段（ModelConfig 结构的最小投影） */
export interface DisplayNameModel {
  id: string;
  name?: string | null;
  model?: string | null;
  provider?: string | null;
}

export interface ModelGroup<T extends DisplayNameModel = DisplayNameModel> {
  providerId: string;
  /** 分组标题：账本显示名 */
  label: string;
  rows: T[];
}

const low = (v: unknown): string => String(v ?? '').trim().toLowerCase();

/** 这条模型配置归哪一家：账本里认领它的那家优先（配置里的 provider 可能是 custom） */
export function ledgerProviderOfModel(
  model: DisplayNameModel,
  ledger: LedgerProviderEntry[],
): string {
  const candidates = [model.model, model.id].map(low).filter(Boolean);
  if (candidates.length > 0) {
    const hit = ledger.find(p => p.modelIds.some(mid => candidates.includes(low(mid))));
    if (hit) return hit.id;
  }
  return String(model.provider || '').trim();
}

/** 分组标题：账本显示名 → 供应商目录名 → 只好写 provider 本身（不编造） */
export function providerGroupLabel(
  providerId: string,
  ledger: LedgerProviderEntry[],
  directoryName?: string,
): string {
  const ledgerName = ledger.find(p => low(p.id) === low(providerId))?.name?.trim() || '';
  if (ledgerName) return ledgerName;
  const dir = String(directoryName || '').trim();
  if (dir) return dir;
  return String(providerId || '').trim();
}

/** 目录名（按 provider 查，找不到再看配置自己的 provider 键） */
function catalogNameOf(model: DisplayNameModel, providerId: string, sources: ModelDisplaySources): string {
  const ids = [model.model, model.id].map(v => String(v ?? '').trim()).filter(Boolean);
  const tables = [
    sources.catalogNames[providerId],
    sources.catalogNames[String(model.provider || '').trim()],
  ].filter(Boolean) as Record<string, string>[];
  for (const table of tables) {
    for (const id of ids) {
      const exact = table[id];
      if (exact) return exact;
      const key = Object.keys(table).find(k => low(k) === low(id));
      if (key) return table[key];
    }
  }
  return '';
}

/**
 * 行里的主文本：
 * 1. 目录显示名（T-423 快照里的 name）；
 * 2. 配置里登记的显示名（**不等于** id / model 时才算显示名）；
 * 3. 都没有 → 只能用后端登记的 id。
 */
export function modelMainLabel(
  model: DisplayNameModel,
  providerId: string,
  sources: ModelDisplaySources,
): string {
  const fromCatalog = catalogNameOf(model, providerId, sources);
  if (fromCatalog) return fromCatalog;
  const own = String(model.name || '').trim();
  const rawIds = [String(model.model || '').trim(), String(model.id || '').trim()].filter(Boolean);
  if (own && !rawIds.some(id => low(id) === low(own))) return own;
  return String(model.model || model.id || '').trim();
}

/** 搜索命中：显示名片段 / id 片段 / 提供商显示名片段（用户可能只记得 id） */
export function modelMatchesQuery(
  model: DisplayNameModel,
  label: string,
  groupLabel: string,
  query: string,
): boolean {
  const kw = low(query);
  if (!kw) return true;
  const haystack = [
    label,
    String(model.model || ''),
    String(model.id || ''),
    String(model.name || ''),
    String(model.provider || ''),
    groupLabel,
  ];
  return searchMatch(haystack, kw);
}

/**
 * 分组 + 排序：选中项所在组置顶，其余按账本顺序，账本不认识的家排在最后
 * （保持它们第一次出现的先后，不随机重排）。
 */
export function groupModels<T extends DisplayNameModel>(
  models: T[],
  sources: ModelDisplaySources,
  selectedProviderId: string,
  directoryNameOf?: (providerId: string) => string | undefined,
): Array<ModelGroup<T>> {
  const byProvider = new Map<string, T[]>();
  for (const model of models) {
    const providerId = ledgerProviderOfModel(model, sources.ledger);
    const bucket = byProvider.get(providerId);
    if (bucket) bucket.push(model);
    else byProvider.set(providerId, [model]);
  }
  const ledgerOrder = sources.ledger.map(p => p.id);
  const unknownOrder = Array.from(byProvider.keys()).filter(id => !ledgerOrder.some(l => low(l) === low(id)));
  const ordered = [selectedProviderId, ...ledgerOrder, ...unknownOrder]
    .map(id => String(id || '').trim())
    .filter((id, index, arr) => Boolean(id) && arr.findIndex(x => low(x) === low(id)) === index);

  const groups: Array<ModelGroup<T>> = [];
  for (const providerId of ordered) {
    const key = Array.from(byProvider.keys()).find(k => low(k) === low(providerId));
    if (!key) continue;
    groups.push({
      providerId: key,
      label: providerGroupLabel(key, sources.ledger, directoryNameOf?.(key)),
      rows: byProvider.get(key) || [],
    });
  }
  return groups;
}

/**
 * 读显示名来源。providers 变了才重新读（模块级缓存，三个面板共用一轮请求）。
 */
export function useModelDisplaySources(providerIds: readonly string[]): ModelDisplaySources {
  const key = Array.from(new Set(providerIds.map(p => String(p || '').trim()).filter(Boolean))).sort().join('|');
  const [sources, setSources] = useState<ModelDisplaySources>(EMPTY_DISPLAY_SOURCES);
  useEffect(() => {
    let alive = true;
    if (!key) {
      setSources(EMPTY_DISPLAY_SOURCES);
      return () => { alive = false; };
    }
    fetchModelDisplaySources(key.split('|')).then(next => {
      if (alive) setSources(next);
    });
    return () => { alive = false; };
  }, [key]);
  return sources;
}
