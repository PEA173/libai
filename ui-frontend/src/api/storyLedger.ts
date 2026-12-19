import client from './client';

/** Aris P2 · 长篇故事状态账数据面（后端 /api/ai/story-ledger/*）。
 * 归属 scope_key 恒 novel:<id>；字段保持后端 snake_case 原样。
 * 账本只存结构化事实与来源引用，不存正文。 */

export interface StoryAlias {
  id: string;
  entity_id: string;
  alias: string;
  kind: 'alias' | 'title' | 'former_name';
  valid_from: number | null;
  valid_to: number | null;
}

export interface StoryEntity {
  id: string;
  scope_key: string;
  type: string;
  name: string;
  stable_attrs: Record<string, unknown>;
  created_chapter: number | null;
  retired_chapter: number | null;
  aliases: StoryAlias[];
}

export interface StoryFact {
  id: string;
  entity_id: string;
  attribute: string;
  value: unknown;
  valid_from: number;
  valid_to: number | null;
  status: 'confirmed' | 'planned' | 'retconned';
  source_kind: string;
  source_ref: string;
  scene_ref: string;
  knowers: string[];
  author_locked: boolean;
  stale: boolean;
}

export interface StoryState {
  entity: Omit<StoryEntity, 'aliases'> | null;
  chapter: number;
  attributes: Record<string, unknown>;
  facts: StoryFact[];
  aliases: StoryAlias[];
  relations: Array<Record<string, unknown>>;
  resources: StoryResource[];
}

export interface StoryEvent {
  id: string;
  chapter: number;
  scene: string;
  story_time: string;
  story_time_seq: number | null;
  write_seq: number;
  participants: string[];
  cause: string;
  outcome: string;
  open_promises: unknown[];
  summary: string;
  source_ref: string;
}

export interface KnowledgeEntry {
  id: string;
  topic: string;
  truth: string;
  knower: string;
  learned_chapter: number;
  secrecy: string;
  source_ref: string;
}

export interface KnowledgeLedger {
  chapter: number;
  objective: KnowledgeEntry[];
  protagonist: KnowledgeEntry[];
  by_entity: Record<string, KnowledgeEntry[]>;
  reader: KnowledgeEntry[];
  author_secret: KnowledgeEntry[];
}

export interface Foreshadow {
  id: string;
  title: string;
  planted_chapter: number;
  clues: Array<{ chapter: number; note: string }>;
  payoff_from: number | null;
  payoff_to: number | null;
  last_touched: number;
  status: 'open' | 'advanced' | 'paid' | 'abandoned';
  overdue: boolean;
  due_soon: boolean;
  untouched_chapters: number;
  source_ref: string;
}

export interface StoryResource {
  id: string;
  entity_id: string;
  kind: string;
  label: string;
  amount: number | null;
  unit: string;
  valid_from: number;
  valid_to: number | null;
  source_ref: string;
}

export interface PendingChange {
  id: string;
  chapter: number;
  change: Record<string, unknown>;
  risk: string;
  reason: string;
  conflict: Record<string, unknown>;
  status: string;
}

export interface StoryOverview {
  scope_key: string;
  entities: number;
  facts: number;
  events: number;
  foreshadows_open: number;
  knowledge: number;
  resources: number;
  pending_changes: number;
  stale_facts: number;
}

const base = '/ai/story-ledger';

export const storyLedgerApi = {
  overview: (scopeKey: string) =>
    client.get(`${base}/overview`, { params: { scope_key: scopeKey } }) as Promise<StoryOverview>,
  entities: (scopeKey: string, params?: { type?: string; q?: string }) =>
    client.get(`${base}/entities`, { params: { scope_key: scopeKey, ...params } }) as Promise<{ entities: StoryEntity[] }>,
  createEntity: (body: Record<string, unknown>) =>
    client.post(`${base}/entities`, body) as Promise<{ entity: StoryEntity }>,
  stateAt: (entityId: string, scopeKey: string, chapter: number) =>
    client.get(`${base}/entities/${entityId}/state`, {
      params: { scope_key: scopeKey, chapter },
    }) as Promise<StoryState>,
  timeline: (scopeKey: string, order: 'chapter' | 'story_time' | 'write') =>
    client.get(`${base}/ledgers/timeline`, { params: { scope_key: scopeKey, order } }) as Promise<{ order: string; events: StoryEvent[] }>,
  knowledge: (scopeKey: string, chapter: number, protagonistId = '') =>
    client.get(`${base}/ledgers/knowledge`, {
      params: { scope_key: scopeKey, chapter, protagonist_id: protagonistId },
    }) as Promise<KnowledgeLedger>,
  foreshadows: (scopeKey: string, chapter: number) =>
    client.get(`${base}/ledgers/foreshadows`, { params: { scope_key: scopeKey, chapter } }) as Promise<{ foreshadows: Foreshadow[]; overdue: Foreshadow[] }>,
  resources: (scopeKey: string, chapter: number) =>
    client.get(`${base}/ledgers/resources`, { params: { scope_key: scopeKey, chapter } }) as Promise<{ resources: StoryResource[] }>,
  pendingChanges: (scopeKey: string) =>
    client.get(`${base}/pending-changes`, { params: { scope_key: scopeKey } }) as Promise<{ pending: PendingChange[] }>,
  decidePending: (id: string, approve: boolean) =>
    client.post(`${base}/pending-changes/${id}/decide`, { approve }) as Promise<{ ok: boolean; status: string }>,
  checkBeforeWrite: (body: Record<string, unknown>) =>
    client.post(`${base}/check-before-write`, body) as Promise<{
      ok: boolean;
      violations: Array<{ kind: string; entity: string; detail: string; severity: string }>;
    }>,
};
