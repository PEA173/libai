/**
 * 漫剧工坊 API（/api/creative/drama/*）
 *
 * 规则 A 消融：挂在 creative 业务域下，路径不带 /api 前缀（client baseURL 已是 /api）。
 * 批 2 前半只有 CRUD（普通 client，60s）；生成/解析类 AI 端点上线时必须改用 aiClient（规则 D）。
 */
import client, { aiClient, unwrapData } from './client';

export type DramaSourceType = 'novel' | 'ranking' | 'import';

export type DramaRightsStatus =
  | 'unknown' | 'open_ip' | 'licensed' | 'owned' | 'public_domain' | 'expired';

/** 四级计数：只报真正生效的量，asset_gap 为 null 表示「未知」而不是「没有」 */
export interface DramaCounts {
  total: number;
  requested: number;
  success: number;
  failed: number;
  generating: number;
  pending: number;
  effective: number;
  shots_total: number;
  episodes_total: number;
  asset_gap: number | null;
}

export interface DramaRightsRecord {
  id: string;
  rights_holder: string;
  authorization_type: string;
  scope: string;
  territory: string;
  media_type: string;
  start_at: number;
  end_at: number;
  verification_status: string;
  evidence_path: string;
}

/** GET /projects/{id} 里的集只带这几个字段，别按生产视图的富类型去读它 */
export interface DramaEpisodeRow {
  id: string;
  seq: number;
  title: string;
  duration_seconds: number;
  duration_override: number;
  status: string;
}

export interface DramaProject {
  id: string;
  novel_id: string;
  source_type: DramaSourceType;
  source_ref: string;
  title: string;
  author: string;
  word_count: number;
  aspect_ratio: string;
  target_episode_seconds: number;
  target_total_seconds: number;
  rights_status: DramaRightsStatus;
  budget_cents: number;
  spent_cents: number;
  status: string;
  created_at: number;
}

export interface DramaProjectDetail extends DramaProject {
  counts: DramaCounts;
  episodes: DramaEpisodeRow[];
  rights_records: DramaRightsRecord[];
  /** 正文闸门用：正文在哪个库、全不全、缺几章 */
  text_status: {
    store: 'app' | 'library' | null;
    has_text: boolean;
    chapter_count: number;
    text_words: number;
    novel_id: string | null;
    bindable_novel_id?: string | null;
    bindable_store?: string | null;
    total_chapters?: number;
    missing_chapters?: number;
    library_status?: string;
  };
}

export interface NovelSourceRow { id: string; title: string; chapter_count: number }

export interface CreateProjectPayload {
  source_type: DramaSourceType;
  novel_id?: string;
  book_id?: string;
  filename?: string;
  content?: string;
  aspect_ratio?: string;
  target_episode_seconds?: number;
  target_total_seconds?: number;
  rights_status?: DramaRightsStatus;
  budget_cents?: number;
}

export async function listNovelSources(limit = 100): Promise<NovelSourceRow[]> {
  const resp = await client.get('/creative/drama/sources/novels', { params: { limit } });
  return unwrapData<NovelSourceRow[]>(resp) ?? [];
}

/**
 * B 源（AI 扫榜）的候选列表**不在这里**：走 services/rankingApi，
 * 与孵化侧共用同一份四级降级与新鲜度口径（isFresh/dataAsOf）。
 * 这里只留"这本书本地有没有正文"的批量探测，见 RankingPicker。
 */
export interface RankingAvailability {
  book_id: string;
  has_text: boolean;
  /** 书库里下全了没有：false 且 has_text=true 表示"有部分正文但缺章" */
  text_complete: boolean;
  novel_id: string | null;
  /** 正文落在哪个 store：app=创作侧作品，library=下载书库 */
  store: 'app' | 'library' | null;
  chapter_count: number;
  missing_chapters: number;
  library_status: string;
}

export async function probeRankingAvailability(bookIds: string[]): Promise<RankingAvailability[]> {
  const resp = await client.post('/creative/drama/sources/ranking/availability', { book_ids: bookIds });
  const data = unwrapData<{ items?: RankingAvailability[] }>(resp);
  return Array.isArray(data?.items) ? data.items : [];
}

export async function linkProjectText(projectId: string): Promise<{ linked: boolean; novel_id: string }> {
  const resp = await client.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/link-text`, {});
  return unwrapData<{ linked: boolean; novel_id: string }>(resp) as { linked: boolean; novel_id: string };
}

export async function createProject(payload: CreateProjectPayload): Promise<string> {
  const resp = await client.post('/creative/drama/projects', payload);
  const data = unwrapData<{ project_id: string }>(resp);
  if (!data?.project_id) throw new Error('后端未返回 project_id，立项未真正落库');
  return data.project_id;
}

export async function listProjects(limit = 50): Promise<DramaProject[]> {
  const resp = await client.get('/creative/drama/projects', { params: { limit } });
  const data = unwrapData<{ items: DramaProject[] }>(resp);
  return Array.isArray(data?.items) ? data.items : [];
}

export async function addRightsRecord(
  projectId: string,
  payload: { rights_holder: string; authorization_type: string; evidence_path: string; scope: string; rights_status: string },
): Promise<{ id: string }> {
  const resp = await client.post(
    `/creative/drama/projects/${encodeURIComponent(projectId)}/rights`, payload);
  const data = unwrapData<{ id: string }>(resp);
  if (!data?.id) throw new Error('后端未返回记录 id，补录未落库');
  return data;
}

export async function getProject(projectId: string): Promise<DramaProjectDetail | null> {
  const resp = await client.get(`/creative/drama/projects/${encodeURIComponent(projectId)}`);
  return unwrapData<DramaProjectDetail>(resp) ?? null;
}

/* ========== 内容自动化（批 2 后半）：四个 LLM 步骤 + 两个免费读 ========== */

/** 后端字段是 snake_case —— client.ts 里并没有 camelCase 拦截器，别照着 AGENTS.md 的说明改字段名 */
export interface DramaCategoryBasis {
  measured_chars: number;
  measured_dialogue_chars: number;
  dialogue_ratio_measured: number;
  dialogue_ratio_model: number;
  model_ratio: Record<string, number>;
  total_chars_used: number;
  note: string;
}

export interface DramaAssumption {
  chars_per_screen_second: number;
  category_weights: Record<string, number>;
  verified: boolean;
  source: string;
}

export interface DramaAnalyzeResult {
  story_graph_id: string;
  version: number;
  sample_ratio: number;
  category_chars: Record<string, number>;
  effective_chars: number;
  estimated_runtime_seconds: number;
  assumption: DramaAssumption;
  category_basis: DramaCategoryBasis;
  graph: {
    mainline?: string;
    events?: Array<{ desc: string; chapter_ref: string; beat_type: string; visualizable: boolean }>;
    characters?: Array<{ name: string; role: string }>;
  };
}

export interface DramaBeatWindow {
  ep: number;
  beat_count: number;
  chapter_ref_start: string;
  chapter_ref_end: string;
}

export interface DramaCandidate {
  candidate_label: string;
  episode_seconds: number;
  episode_count: number;
  planned_total_seconds: number;
  within_platform_total: boolean;
  shots_per_episode_min: number;
  notes: string;
  windows: DramaBeatWindow[];
  /** 仅回读接口带：已落库方案的选中标记与空窗集号 */
  chosen?: boolean;
  empty_window_eps?: number[];
  runtime_estimate_seconds?: number;
}

export interface DramaBibleResult {
  bible_id: string;
  version: number;
  source_graph_version: number;
  policies: Record<string, string>;
  changes_total: number;
  changes_by_operation: Record<string, number>;
  forbidden_total: number;
  character_rules_total: number;
  bible: {
    narrative_style?: string;
    adaptation_changes?: Array<{ operation: string; target: string; reason: string }>;
    forbidden_changes?: string[];
  };
}

/** 生产视图的集（GET /projects/{id}/episodes）：script 为 null 表示这一集确实还没剧本 */
export interface DramaEpisodeProduction {
  id: string;
  seq: number;
  title: string;
  duration_seconds: number;
  duration_override: number;
  status: string;
  source_chapter_refs: string[];
  shots_total: number;
  shots_imaged: number;
  script: {
    id: string;
    version: number;
    dialogue_count: number;
    narration_count: number;
    line_count: number;
    est_speech_seconds: number;
    over_budget: boolean;
    cold_open_seconds: number | null;
    scenes_total: number | null;
    scenes_degenerate: boolean;
    scene_out_of_order: boolean;
  } | null;
}

export interface DramaScriptResult {
  script_id: string;
  version: number;
  lines_total: number;
  dialogue_count: number;
  narration_count: number;
  est_speech_seconds: number;
  duration_budget_seconds: number;
  over_budget: boolean;
  cold_open_seconds: number;
  cold_open_over_3s: boolean;
  beats_used: number;
  bible_version: number;
  speech: { chars_by_kind: Record<string, number>; assumption: DramaAssumption };
}

export interface AdaptRunPayload { provider?: string; model?: string; sample_chapters?: number }

/** 解析/圣经/剧本都是真实 LLM 调用 —— 规则 D：必须走 aiClient（300s） */
export async function runAnalyze(projectId: string, payload: AdaptRunPayload = {}): Promise<DramaAnalyzeResult> {
  const resp = await aiClient.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/analyze`, payload);
  return unwrapData<DramaAnalyzeResult>(resp) as DramaAnalyzeResult;
}

/** 分集候选是 0 token 纯计算，但仍走 aiClient 之外的普通 client */
export async function runPlanEpisodes(projectId: string): Promise<DramaCandidate[]> {
  const resp = await client.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/plan-episodes`, {});
  const data = unwrapData<{ items: DramaCandidate[] }>(resp);
  return Array.isArray(data?.items) ? data.items : [];
}

export async function runChoosePlan(projectId: string, label: string): Promise<number> {
  const resp = await client.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/choose-plan`,
    { candidate_label: label });
  return unwrapData<{ created_episodes: number }>(resp)?.created_episodes ?? 0;
}

export async function runBuildBible(projectId: string, payload: AdaptRunPayload = {}): Promise<DramaBibleResult> {
  const resp = await aiClient.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/build-bible`, payload);
  return unwrapData<DramaBibleResult>(resp) as DramaBibleResult;
}

export async function runWriteScript(episodeId: string, payload: AdaptRunPayload = {}): Promise<DramaScriptResult> {
  const resp = await aiClient.post(`/creative/drama/episodes/${encodeURIComponent(episodeId)}/script`, payload);
  return unwrapData<DramaScriptResult>(resp) as DramaScriptResult;
}

export async function listProjectEpisodes(projectId: string): Promise<DramaEpisodeProduction[]> {
  const resp = await client.get(`/creative/drama/projects/${encodeURIComponent(projectId)}/episodes`);
  const data = unwrapData<{ items: DramaEpisodeProduction[] }>(resp);
  return Array.isArray(data?.items) ? data.items : [];
}

/* ---- 免费回读：界面重开时已落库的产物必须看得见（0 token） ---- */

export async function getStoryGraph(projectId: string): Promise<DramaAnalyzeResult | null> {
  const resp = await client.get(`/creative/drama/projects/${encodeURIComponent(projectId)}/story-graph`);
  return unwrapData<{ story_graph: DramaAnalyzeResult | null }>(resp)?.story_graph ?? null;
}

export async function getEpisodePlans(projectId: string): Promise<DramaCandidate[]> {
  const resp = await client.get(`/creative/drama/projects/${encodeURIComponent(projectId)}/episode-plans`);
  const data = unwrapData<{ items: DramaCandidate[] }>(resp);
  return Array.isArray(data?.items) ? data.items : [];
}

export async function getBible(projectId: string): Promise<DramaBibleResult | null> {
  const resp = await client.get(`/creative/drama/projects/${encodeURIComponent(projectId)}/bible`);
  return unwrapData<{ bible: DramaBibleResult | null }>(resp)?.bible ?? null;
}
