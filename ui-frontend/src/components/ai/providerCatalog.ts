/**
 * 供应商目录的读取与地址解析（T-195）。
 *
 * 一份数据源：后端 GET /api/ai/providers。
 * 前端**没有**第二份供应商表，也没有本地地址表：拉不到就给中性提示，
 * 绝不悄悄回退到硬编码清单（后端改了目录前端却照旧显示旧地址，是最难查的一类 bug）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchProviderCatalog,
  type AddressRegion,
  type ProviderCatalogEntry,
} from '@/api/providers';

/** 读不到时的中性文案：不回显端点名/状态码/内部错误 */
export const PROVIDER_LOAD_ERROR = '暂时读取不到供应商列表';
/** 后端确实一家都没有时的空态文案（不是错误） */
export const PROVIDER_EMPTY_HINT = '暂时没有可选的供应商';

export const REGION_LABELS: Record<AddressRegion, string> = {
  auto: '自动',
  cn: '国内',
  intl: '国际',
};

/** 这家供应商是否真的有国内站与国际站两条（只有这种家才给区域选项） */
export function hasAddressRegions(entry?: ProviderCatalogEntry | null): boolean {
  if (!entry) return false;
  const urls = entry.baseUrls || {};
  return Boolean((urls.cn || '').trim() && (urls.intl || '').trim());
}

/** 地址区域选项：单地址家返回空数组（界面据此整块不渲染） */
export function addressRegionOptions(entry?: ProviderCatalogEntry | null): Array<{ value: AddressRegion; label: string }> {
  if (!hasAddressRegions(entry)) return [];
  return (['auto', 'cn', 'intl'] as AddressRegion[]).map(value => ({ value, label: REGION_LABELS[value] }));
}

/**
 * 取该供应商在当前区域下的地址。
 * local 优先（本地服务与地区无关）；cn/intl 取目录里对应的那一键；
 * auto 用后端解析好的 baseUrl（本机区域判定只在后端做，前端不猜）。
 */
export function entryAddress(entry?: ProviderCatalogEntry | null, region: AddressRegion = 'auto'): string {
  if (!entry) return '';
  const urls = entry.baseUrls || {};
  const local = (urls.local || '').trim();
  if (local) return local;
  const cn = (urls.cn || '').trim();
  const intl = (urls.intl || '').trim();
  if (region === 'cn' && cn) return cn;
  if (region === 'intl' && intl) return intl;
  return (entry.baseUrl || '').trim() || cn || intl || (urls.api || '').trim();
}

/** 按 id 或历史别名找条目（别名展开在后端也做过，这里只是防旧配置里的写法） */
export function findCatalogEntry(
  providers: ProviderCatalogEntry[],
  providerId: string,
): ProviderCatalogEntry | undefined {
  if (!providerId) return undefined;
  const direct = providers.find(p => p.id === providerId);
  if (direct) return direct;
  return providers.find(p => Array.isArray(p.aliases) && p.aliases.includes(providerId));
}

/** 便利版：直接拿某家在某区域下的地址（找不到返回空串，调用方自己决定怎么提示） */
export function catalogAddress(
  providers: ProviderCatalogEntry[],
  providerId: string,
  region: AddressRegion = 'auto',
): string {
  return entryAddress(findCatalogEntry(providers, providerId), region);
}

export interface ProviderCatalogState {
  providers: ProviderCatalogEntry[];
  loading: boolean;
  /** 非空 = 拉取失败（中性文案）；此时 providers 为空数组，**不做本地兜底** */
  error: string;
  resolvedRegion: string;
  cachePresent: boolean;
  reload: () => void;
}

/**
 * 读供应商目录。每次都从 region=auto 拉一份完整目录（含每家全部地址键），
 * 区域选择在本地按目录里的 cn/intl 键取——不再为切区域多打一次请求。
 */
export function useProviderCatalog(enabled: boolean = true): ProviderCatalogState {
  const [providers, setProviders] = useState<ProviderCatalogEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [resolvedRegion, setResolvedRegion] = useState('intl');
  const [cachePresent, setCachePresent] = useState(false);
  const [tick, setTick] = useState(0);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!enabled) return;
    setLoading(true);
    fetchProviderCatalog('auto')
      .then(snapshot => {
        if (!aliveRef.current) return;
        setProviders(snapshot.providers);
        setResolvedRegion(snapshot.resolvedRegion);
        setCachePresent(snapshot.cachePresent);
        setError('');
      })
      .catch(() => {
        if (!aliveRef.current) return;
        // 细节进控制台，界面只给中性一句；绝不用本地表兜底
        // eslint-disable-next-line no-console
        console.warn('[provider-catalog] 供应商目录读取失败');
        setProviders([]);
        setError(PROVIDER_LOAD_ERROR);
      })
      .finally(() => {
        if (aliveRef.current) setLoading(false);
      });
  }, [enabled, tick]);

  const reload = useCallback(() => setTick(v => v + 1), []);

  return { providers, loading, error, resolvedRegion, cachePresent, reload };
}
