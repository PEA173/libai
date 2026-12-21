import client from './client';

/** Aris P3/P4 · 连接器中心数据面（后端 /api/ai/connectors-center/*）。
 * 字段保持后端 snake_case 原样（client 不做 camel 转换）。
 * 外部笔记默认资料非指令；导入只生成候选，人设/档案外部修改只生成
 * 待确认草稿；冲突不静默覆盖，外部删除只打墓碑待确认。 */

export type ConnectorDirection = 'read_only' | 'export_only' | 'bidirectional';
export type ConnectorTrust = 'external_data' | 'managed' | 'author_rule';

export interface ConnectorBinding {
  id: string;
  connector_id: string;
  root_path: string;
  scope_key: string;
  direction: ConnectorDirection;
  trust_level: ConnectorTrust;
  label: string;
  enabled: number;
  last_synced_at: number | null;
  health: { ok: boolean; detail?: { is_obsidian_vault?: boolean } };
  permissions: {
    can_read: boolean;
    can_write: boolean;
    can_watch: boolean;
    can_delete: boolean;
    notes?: string;
  };
  open_conflicts: number;
  tombstones_pending: number;
}

export interface ConnectorsOverview {
  connectors: { connector_id: string; display_name: string }[];
  bindings: ConnectorBinding[];
}

export interface ConnectorConflict {
  id: string;
  connector_id: string;
  binding_id: string;
  external_id: string;
  kind: 'both_changed' | 'external_deleted' | string;
  local_body: string;
  external_body: string;
  status: string;
  created_at: number;
}

export interface ConnectorTombstone {
  id: string;
  connector_id: string;
  external_id: string;
  path: string;
  scope_key: string;
  memory_id: string;
  status: string;
}

export interface ConnectorSearchHit {
  connector_id: string;
  external_id: string;
  path: string;
  scope_key: string;
  title: string;
  excerpt: string;
  managed: boolean;
  importable: boolean;
  trust: ConnectorTrust;
  is_instruction: boolean;
  source_ref: string;
}

export const connectorsCenterApi = {
  overview: () =>
    client.get('/ai/connectors-center') as Promise<ConnectorsOverview>,
  bind: (body: {
    connector_id?: string;
    root_path: string;
    scope_key: string;
    direction: ConnectorDirection;
    trust_level?: ConnectorTrust;
    label?: string;
  }) =>
    client.post('/ai/connectors-center/bindings', body) as Promise<{
      ok: boolean;
      binding: ConnectorBinding;
    }>,
  unbind: (bindingId: string) =>
    client.post(`/ai/connectors-center/bindings/${bindingId}/unbind`) as Promise<{
      ok: boolean;
    }>,
  scan: (bindingId: string) =>
    client.post(`/ai/connectors-center/bindings/${bindingId}/scan`) as Promise<{
      ok: boolean;
      changed: unknown[];
      unchanged: number;
      deleted: unknown[];
      rejected: { path: string; reason: string }[];
    }>,
  search: (params: { q?: string; scope_key?: string }) =>
    client.get('/ai/connectors-center/search', { params }) as Promise<{
      results: ConnectorSearchHit[];
    }>,
  exportProjection: (
    bindingId: string,
    body: { kind: string; scope_key?: string; label?: string },
  ) =>
    client.post(`/ai/connectors-center/bindings/${bindingId}/export`, body) as Promise<{
      ok: boolean;
      reason?: string;
      results?: { external_id: string }[];
    }>,
  importChanges: (bindingId: string) =>
    client.post(`/ai/connectors-center/bindings/${bindingId}/import`, {}) as Promise<{
      ok: boolean;
      reason?: string;
      imported?: unknown[];
      drafts?: { external_id: string; diff: string }[];
      conflicts?: ConnectorConflict[];
      tombstones?: unknown[];
    }>,
  conflicts: () =>
    client.get('/ai/connectors-center/conflicts') as Promise<{
      conflicts: ConnectorConflict[];
    }>,
  resolveConflict: (conflictId: string, choice: 'keep_external' | 'keep_local') =>
    client.post(`/ai/connectors-center/conflicts/${conflictId}/resolve`, {
      choice,
    }) as Promise<{ ok: boolean; reason?: string }>,
  tombstones: () =>
    client.get('/ai/connectors-center/tombstones') as Promise<{
      tombstones: ConnectorTombstone[];
    }>,
  reassignScope: (bindingId: string, fromScope: string, toScope: string, label = '') =>
    client.post(`/ai/connectors-center/bindings/${bindingId}/reassign-scope`, {
      from_scope: fromScope, to_scope: toScope, label,
    }) as Promise<{ ok: boolean; reason?: string; moved?: unknown[]; binding_updated?: number }>,
  confirmTombstone: (mappingId: string, deleteMemory = false) =>
    client.post(`/ai/connectors-center/tombstones/${mappingId}/confirm`, {
      delete_memory: deleteMemory,
    }) as Promise<{ ok: boolean }>,
};
