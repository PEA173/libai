/**
 * Canonical Store API — 统一创作上下文读取层
 *
 * 提供编辑器所需的完整上下文数据：
 * - 人物列表（含别名、能力）
 * - 人物关系图
 * - 世界实体（势力、地点、物品）
 * - 世界设定
 * - 时间线事件
 * - 冲突检测结果
 */

import client, { unwrapData } from './client';

// ============================================================
// 类型定义
// ============================================================

export interface CanonicalCharacter {
  id: number;
  name: string;
  alias: string | null;
  description: string | null;
  personality: string | null;
  background: string | null;
  cognitive_state: string | null;
  stress_state: number | null;
  avatar: string | null;
  faction: string | null;
  identity: string | null;
  importance: string | null;
  status: string | null;
  analyzed_aliases: string[];
  created_at: string;
  updated_at: string;
}

export interface CanonicalRelationship {
  id: number;
  source_character_id: number;
  target_character_id: number;
  relation_type: string;
  affinity_score: number | null;
  description: string | null;
  source_name: string | null;
  target_name: string | null;
}

export interface CanonicalWorldEntity {
  id: number;
  entity_type: string;
  name: string;
  canonical_name: string | null;
  aliases: string | null;
  summary: string | null;
  description: string | null;
  properties: string | null;
  importance: number | null;
  source_chapters: string | null;
  auto_extracted: boolean | null;
  confidence: number | null;
  last_seen_chapter: number | null;
}

export interface CanonicalWorldSetting {
  id: number;
  category: string | null;
  name: string;
  description: string | null;
  rules: string | null;
  map_type: string | null;
  node_type: string | null;
  parent_id: number | null;
  status: string | null;
}

export interface CanonicalTimelineEvent {
  id: number;
  title: string;
  description: string | null;
  time_label: string | null;
  chapter: string | null;
  event_type: string | null;
  sort_order: number | null;
  importance: string | null;
  caused_by: string | null;
  emotion_intensity: number | null;
  emotion_type: string | null;
}

export interface CanonicalConflict {
  type: string;
  severity: string;
  description: string;
  entities: string[];
  chapter: number | null;
}

export interface CanonicalContext {
  characters: CanonicalCharacter[];
  relationships: CanonicalRelationship[];
  world_entities: CanonicalWorldEntity[];
  world_settings: CanonicalWorldSetting[];
  timeline: CanonicalTimelineEvent[];
  conflicts: CanonicalConflict[];
  summary: {
    character_count: number;
    relationship_count: number;
    world_entity_count: number;
    timeline_count: number;
    conflict_count: number;
  };
}

export interface SyncResult {
  entities_synced: number;
  relationships_synced: number;
  events_synced: number;
  aliases_synced: number;
  errors: string[];
  alias_resolution?: AliasResolution;
}

export interface AliasResolution {
  entities_updated: number;
  alias_groups_found: number;
  total_aliases_resolved: number;
}

export interface AliasEntry {
  canonical_name: string;
  entity_id: number;
}

export interface EntityMergeRequest {
  source_entity_ids: number[];
  target_entity_id: number;
  reason?: string;
}

export interface EntityMergeResult {
  merged: boolean;
  target_entity_id: number;
  target_entity_name: string;
  source_names_merged: string[];
  aliases_added: string[];
  reason: string;
}

export interface MergeLogEntry {
  id: number;
  source_entity_ids: number[];
  target_entity_id: number;
  target_entity_name: string;
  merged_aliases: string[];
  reason: string;
  created_at: string;
}

// ============================================================
// API 函数
// ============================================================

/**
 * 获取编辑器完整上下文（一次请求获取所有创作所需数据）
 */
export async function getEditorContext(
  novelId: string,
  chapterNum?: number
): Promise<CanonicalContext> {
  const params: Record<string, string | number> = {};
  if (chapterNum !== undefined) {
    params.chapter_num = chapterNum;
  }
  const response = await client.get(`/canonical/${novelId}/context`, { params });
  return unwrapData(response) || {
    characters: [],
    relationships: [],
    world_entities: [],
    world_settings: [],
    timeline: [],
    conflicts: [],
    summary: {
      character_count: 0,
      relationship_count: 0,
      world_entity_count: 0,
      timeline_count: 0,
      conflict_count: 0,
    },
  };
}

/**
 * 获取人物列表（含 reader 分析增强的别名）
 */
export async function getCanonicalCharacters(
  novelId: string
): Promise<CanonicalCharacter[]> {
  const response = await client.get(`/canonical/${novelId}/characters`);
  return unwrapData(response) || [];
}

/**
 * 获取人物关系列表
 */
export async function getCanonicalRelationships(
  novelId: string
): Promise<CanonicalRelationship[]> {
  const response = await client.get(`/canonical/${novelId}/relationships`);
  return unwrapData(response) || [];
}

/**
 * 获取世界实体和设定
 */
export async function getCanonicalWorld(
  novelId: string
): Promise<{ entities: CanonicalWorldEntity[]; settings: CanonicalWorldSetting[] }> {
  const response = await client.get(`/canonical/${novelId}/world`);
  return unwrapData(response) || { entities: [], settings: [] };
}

/**
 * 获取时间线事件
 */
export async function getCanonicalTimeline(
  novelId: string,
  chapterNum?: number
): Promise<CanonicalTimelineEvent[]> {
  const params: Record<string, string | number> = {};
  if (chapterNum !== undefined) {
    params.chapter_num = chapterNum;
  }
  const response = await client.get(`/canonical/${novelId}/timeline`, { params });
  return unwrapData(response) || [];
}

/**
 * 获取冲突检测结果
 */
export async function getCanonicalConflicts(
  novelId: string
): Promise<CanonicalConflict[]> {
  const response = await client.get(`/canonical/${novelId}/conflicts`);
  return unwrapData(response) || [];
}

/**
 * 触发 Reader → Canonical 同步
 */
export async function triggerCanonicalSync(
  novelId: string
): Promise<SyncResult> {
  const response = await client.post(`/canonical/${novelId}/sync`);
  return unwrapData(response) || {
    entities_synced: 0,
    relationships_synced: 0,
    events_synced: 0,
    aliases_synced: 0,
    errors: [],
  };
}

/**
 * 获取别名解析结果（含 entity_id）
 */
export async function getCanonicalAliases(
  novelId: string
): Promise<Record<string, AliasEntry>> {
  const response = await client.get(`/canonical/${novelId}/aliases`);
  return unwrapData(response) || {};
}

/**
 * 受控实体合并（P1-2）
 */
export async function entityMerge(
  novelId: string,
  request: EntityMergeRequest
): Promise<EntityMergeResult> {
  const response = await client.post(`/canonical/${novelId}/entity-merge`, request);
  return unwrapData(response) || {
    merged: false,
    target_entity_id: 0,
    target_entity_name: '',
    source_names_merged: [],
    aliases_added: [],
    reason: '',
  };
}

/**
 * 获取实体合并审计日志
 */
export async function getEntityMergeLog(
  novelId: string
): Promise<MergeLogEntry[]> {
  const response = await client.get(`/canonical/${novelId}/merge-log`);
  return unwrapData(response) || [];
}

// ============================================================
// P1-3: Encyclopedia, Resolve, Propagate
// ============================================================

export interface EncyclopediaEntry {
  entity_id: number;
  name: string;
  canonical_name: string;
  entity_type: string;
  aliases: string[];
  confidence: number;
  source: string;
}

export interface EncyclopediaResult {
  entries: EncyclopediaEntry[];
  total: number;
  type_counts: Record<string, number>;
}

export interface ResolvedEntity {
  entity_id: number;
  canonical_name: string;
  entity_type: string;
  aliases: string[];
  confidence: number;
  source: string;
}

export interface PropagationResult {
  entity_dictionary_updated: number;
  world_entities_updated: number;
  relationships_redirected: number;
  reader_cache_invalidated: boolean;
  errors: string[];
}

/**
 * Canonical 百科实体列表 (Hybrid 模式)
 */
export async function getCanonicalEncyclopedia(
  novelId: string,
  entityType?: string
): Promise<EncyclopediaResult> {
  const params: Record<string, string> = {};
  if (entityType) {
    params.entity_type = entityType;
  }
  const response = await client.get(`/canonical/${novelId}/encyclopedia`, { params });
  return unwrapData(response) || { entries: [], total: 0, type_counts: {} };
}

/**
 * 统一实体解析
 */
export async function resolveCanonicalEntity(
  novelId: string,
  query: string,
  entityType?: string
): Promise<ResolvedEntity | null> {
  const params: Record<string, string> = { q: query };
  if (entityType) {
    params.entity_type = entityType;
  }
  const response = await client.get(`/canonical/${novelId}/resolve`, { params });
  return unwrapData(response) || null;
}

/**
 * 手动触发合并传播
 */
export async function propagateMerge(
  novelId: string,
  request: {
    source_entity_ids: number[];
    target_entity_id: number;
    target_entity_name: string;
  }
): Promise<PropagationResult> {
  const response = await client.post(`/canonical/${novelId}/propagate`, request);
  return unwrapData(response) || {
    entity_dictionary_updated: 0,
    world_entities_updated: 0,
    relationships_redirected: 0,
    reader_cache_invalidated: false,
    errors: [],
  };
}
