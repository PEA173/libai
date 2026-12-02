/**
 * 测试用供应商目录固定快照（T-204）。
 *
 * T-195 之后前端**没有任何本地供应商表**：ModelManagerModal 的下拉只来自
 * GET /api/ai/providers（经 components/ai/providerCatalog.ts 的 useProviderCatalog）。
 * 老测试按"本地表里有 openai/nvidia"断言，改造后不 mock 目录就必然下拉为空，
 * 所以这里给测试一份固定目录，字段形状与后端 entry_payload 一致（snake_case），
 * 由真实的 toCatalogEntry 转成 camelCase——测的是组件的取数方式，不是另造一份真相。
 *
 * 字段值取自 backend/app/core/provider_catalog.py（人工覆盖层，非猜测）。
 */
import { toCatalogEntry, type ProviderCatalogEntry, type ProviderCatalogSnapshot } from '@/api/providers';

type RawEntry = Record<string, unknown>;

const OPENAI_DOCS = 'https://platform.openai.com/docs/api-reference/introduction';

/** id → 后端 /api/ai/providers 里那一条（只写真实存在的字段） */
export const CATALOG_RAW: Record<string, RawEntry> = {
  openai: {
    id: 'openai',
    name: 'OpenAI',
    category: '国外',
    base_urls: { api: 'https://api.openai.com/v1' },
    base_url: 'https://api.openai.com/v1',
    requires_key: true,
    key_env: 'OPENAI_API_KEY',
    docs_url: OPENAI_DOCS,
    aliases: [],
  },
  deepseek: {
    id: 'deepseek',
    name: 'DeepSeek',
    category: '国内',
    base_urls: { api: 'https://api.deepseek.com/v1' },
    base_url: 'https://api.deepseek.com/v1',
    requires_key: true,
    key_env: 'DEEPSEEK_API_KEY',
    docs_url: 'https://api-docs.deepseek.com/',
    aliases: [],
  },
  nvidia: {
    id: 'nvidia',
    name: 'NVIDIA NIM',
    category: '聚合',
    base_urls: { api: 'https://integrate.api.nvidia.com/v1' },
    base_url: 'https://integrate.api.nvidia.com/v1',
    requires_key: true,
    key_env: 'NVIDIA_API_KEY',
    docs_url: 'https://docs.api.nvidia.com/nim/reference/llm-apis',
    aliases: [],
  },
  agnes: {
    id: 'agnes',
    name: 'Agnes AI',
    category: '国内',
    base_urls: { api: 'https://api.agnes-ai.cn/v1' },
    base_url: 'https://api.agnes-ai.cn/v1',
    requires_key: true,
    key_env: 'AGNES_API_KEY',
    docs_url: 'https://agnes-ai.cn/',
    aliases: [],
  },
  ollama: {
    id: 'ollama',
    name: 'Ollama (本地)',
    category: '本地',
    base_urls: { local: 'http://127.0.0.1:11434' },
    base_url: 'http://127.0.0.1:11434',
    requires_key: false,
    key_env: 'OLLAMA_API_KEY',
    docs_url: 'https://docs.ollama.com/api',
    aliases: ['local'],
  },
  custom: {
    id: 'custom',
    name: '自定义 OpenAI 兼容',
    category: '自建',
    base_urls: { local: 'https://api.openai.com/v1' },
    base_url: 'https://api.openai.com/v1',
    requires_key: false,
    key_env: 'MIMO_API_KEY',
    docs_url: OPENAI_DOCS,
    aliases: ['openai_compatible'],
  },
};

/** 默认目录（顺序即下拉展示顺序） */
export const CATALOG_IDS = ['openai', 'deepseek', 'nvidia', 'agnes', 'ollama', 'custom'];

/** 目录条目：默认整份，也可只取指定几家的 id（用来断言"返回 2 家就只显示 2 家"） */
export function catalogEntries(ids: string[] = CATALOG_IDS): ProviderCatalogEntry[] {
  return ids.map(id => toCatalogEntry(CATALOG_RAW[id]));
}

/** 目录接口（fetchProviderCatalog）成功时应返回的快照 */
export function catalogSnapshot(ids: string[] = CATALOG_IDS): ProviderCatalogSnapshot {
  const providers = catalogEntries(ids);
  return {
    region: 'auto',
    resolvedRegion: 'intl',
    categories: ['国外', '聚合', '国内', '本地', '自建'],
    total: providers.length,
    providers,
    cachePresent: true,
  };
}
