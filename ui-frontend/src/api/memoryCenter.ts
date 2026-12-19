import client from './client';

/** Aris P0 · 记忆中心只读版数据面（后端 /api/ai/memory-center/*）。
 * 字段保持后端 snake_case 原样（client 不做 camel 转换）。 */

export interface MemoryCapsule {
  scope_key: string;
  kind: string;
  content: string;
  sections: Record<string, string[]>;
  locked: boolean;
  version: number;
  chars: number;
  budget: number;
  updated_at: number;
}

export interface RegistryEntry {
  id: string;
  kind: string;
  scope_key: string;
  topic_key: string;
  title: string;
  excerpt: string;
  status: string;
  confidence: number;
  author_confirmed: number;
  source_type: string;
  source_ref: string;
  version: number;
  updated_at: number;
}

export interface MemoryCenterOverview {
  enabled: boolean;
  sync: { curated: number; preference: number; episodic: number; errors: string[] };
  registry: {
    total: number;
    by_kind: Record<string, number>;
    by_status: Record<string, number>;
    by_scope: Record<string, number>;
    evidence: number;
  };
  capsules: MemoryCapsule[];
}

export const memoryCenterApi = {
  overview: (scopeKey?: string) =>
    client.get('/ai/memory-center/overview', { params: scopeKey ? { scope_key: scopeKey } : {} }) as Promise<MemoryCenterOverview>,
  registry: (params: { q?: string; kind?: string; status?: string; scope_key?: string }) =>
    client.get('/ai/memory-center/registry', { params }) as Promise<{ entries: RegistryEntry[] }>,
  setStatus: (id: string, status: string) =>
    client.post(`/ai/memory-center/registry/${id}/status`, { status }) as Promise<{ ok: boolean }>,
  saveCapsule: (scopeKey: string, content: string) =>
    client.put(`/ai/memory-center/capsules/${scopeKey}`, { content }) as Promise<{ capsule: MemoryCapsule }>,
  rederiveCapsule: (scopeKey: string) =>
    client.post(`/ai/memory-center/capsules/${scopeKey}/rederive`) as Promise<{ capsule: MemoryCapsule }>,
};
