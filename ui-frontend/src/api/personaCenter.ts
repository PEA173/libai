import client from './client';

/** Aris P1 · 人设中心数据面（后端 /api/ai/persona-center/*）。
 * 字段保持后端 snake_case 原样（client 不做 camel 转换），与 memoryCenter.ts 同口径。 */

export type PersonaDimension = 'direct' | 'proactive' | 'detail' | 'warmth' | 'humor' | 'explore';

export interface HexagonState {
  scene: string;
  scene_label: string;
  dimensions: { key: PersonaDimension; label: string }[];
  values: Record<PersonaDimension, number>;
  baseline: Record<PersonaDimension, number>;
  previous: Record<PersonaDimension, number>;
  locked: PersonaDimension[];
  targets: Partial<Record<PersonaDimension, number>>;
  momentum: Partial<Record<PersonaDimension, number>>;
  paused: boolean;
  version: number;
  last_signal_at: number | null;
  updated_at: number;
  scenes: { key: string; label: string }[];
  core_layer: Record<string, string>;
  caps: { single_signal: number; daily: number };
}

export interface HexagonVersion {
  version: number;
  scene: string;
  values: Record<PersonaDimension, number>;
  baseline: Record<PersonaDimension, number>;
  locked: string[];
  reason: string;
  source: string;
  source_model: string;
  evidence: string;
  created_at: number;
}

export interface HexagonChange {
  id: string;
  scene: string;
  dimension: string;
  old_value: number;
  new_value: number;
  delta: number;
  evidence: string;
  source: string;
  source_model: string;
  version: number;
  created_at: number;
}

export interface AuthorProfile {
  fields: Record<string, string | string[]>;
  field_labels: Record<string, string>;
  scalar_fields: string[];
  list_fields: string[];
  version: number;
  updated_at: number;
  field_meta?: Record<string, { source: string; manual_locked?: boolean; updated_at?: number }>;
  guide?: { status: 'pending' | 'done' | 'skipped'; fields: string[]; skipped_fields: string[] };
}

export interface LearningCandidate {
  id: string;
  topic_key: string;
  statement: string;
  category: string;
  scope_key: string;
  status: 'observing' | 'pending' | 'accepted' | 'rejected' | 'expired' | 'superseded';
  confidence: number;
  occurrences: number;
  sessions: string[];
  projects: string[];
  evidence: {
    signal_type: string;
    source: string;
    excerpt: string;
    scope_key: string;
    session_id: string;
    at: number;
  }[];
  supersedes_id: string;
  promoted_from: string;
  accepted_ref: string;
  created_at: number;
  updated_at: number;
  last_verified_at: number | null;
  needs_review?: boolean;
  expires_at: number | null;
}

export interface CompiledPersona {
  text: string;
  constraints: {
    dimension: string;
    label: string;
    value: number;
    band: string;
    rule: string;
    good: string;
    bad: string;
  }[];
  scene: string;
  values: Record<string, number>;
  temperature: number;
  tier: string;
  version?: number;
}

export const personaCenterApi = {
  hexagon: (scene: string) =>
    client.get('/ai/persona-center/hexagon', { params: { scene } }) as Promise<{ hexagon: HexagonState }>,
  manual: (scene: string, values: Partial<Record<PersonaDimension, number>>) =>
    client.post('/ai/persona-center/hexagon/manual', { scene, values }) as Promise<{ state: HexagonState }>,
  lock: (scene: string, dimension: PersonaDimension, locked: boolean) =>
    client.post('/ai/persona-center/hexagon/lock', { scene, dimension, locked }) as Promise<{ ok: boolean; state: HexagonState }>,
  pause: (scene: string, paused: boolean) =>
    client.post('/ai/persona-center/hexagon/pause', { scene, paused }) as Promise<{ ok: boolean; state: HexagonState }>,
  versions: (scene: string) =>
    client.get('/ai/persona-center/hexagon/versions', { params: { scene } }) as Promise<{ versions: HexagonVersion[] }>,
  changes: (scene: string, dimension = '') =>
    client.get('/ai/persona-center/hexagon/changes', { params: { scene, dimension } }) as Promise<{ changes: HexagonChange[] }>,
  rollback: (scene: string, version: number) =>
    client.post('/ai/persona-center/hexagon/rollback', { scene, version }) as Promise<{ ok: boolean; state: HexagonState }>,
  authorProfile: () =>
    client.get('/ai/persona-center/author-profile') as Promise<{ profile: AuthorProfile; markdown: string }>,
  saveAuthorProfile: (fields: Record<string, string | string[]>) =>
    client.put('/ai/persona-center/author-profile', { fields }) as Promise<{ profile: AuthorProfile; markdown: string }>,
  guideAuthorProfile: (action: 'complete' | 'skip', fields?: Record<string, string | string[]>) =>
    client.post('/ai/persona-center/author-profile/guide', { action, fields }) as Promise<{ profile: AuthorProfile }>,
  candidates: (status = '') =>
    client.get('/ai/persona-center/candidates', { params: { status } }) as Promise<{ candidates: LearningCandidate[] }>,
  acceptCandidate: (id: string) =>
    client.post(`/ai/persona-center/candidates/${id}/accept`) as Promise<{ ok: boolean; candidate: LearningCandidate }>,
  rejectCandidate: (id: string) =>
    client.post(`/ai/persona-center/candidates/${id}/reject`) as Promise<{ ok: boolean; candidate: LearningCandidate }>,
  compilePreview: (scene: string, provider = '', model = '') =>
    client.post('/ai/persona-center/compile-preview', { scene, provider, model }) as Promise<{ compiled: CompiledPersona }>,
};
