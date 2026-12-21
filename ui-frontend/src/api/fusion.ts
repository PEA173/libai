/**
 * 融合工作台 V2 API（Fusion Workspace）
 *
 * 领域模型（V22.24 重构，四层彻底分离）：
 * - FusionAsset     = 可加工创作资产（InspirationObject 可拆出的资产片段）
 * - FusionSession   = 融合会话（作者正在组合什么，自动保存 + 状态恢复）
 * - FusionBlueprint = 融合方案（作者最后形成的原创方案，版本化）
 * - FusionVersion   = 版本快照（查看/比较/恢复/复制）
 *
 * 端点统一 /v1/fusion/*（规则 A 消融，非独立前缀）。
 * 生成/原创检查 = AI 推理端点（规则 D：走 aiClient 300s 超时）；
 * CRUD = 普通端点（clientV1 60s）。
 */
import { clientV1, aiClient } from './client';
import { unwrapPayload } from './unwrap';

/* ========== 类型定义 ========== */

/** 资产来源类型（可扩展枚举） */
export type FusionSourceType =
  | 'book'
  | 'inspiration'
  | 'analysis'
  | 'reading'
  | 'ranking'
  | 'ai_reader'
  | 'manual'
  | 'fusion_result';

/** 资产类型维度（可扩展枚举，中文文案在前端映射，不写死进数据库） */
export type FusionAssetType =
  | 'overall_work'      // 整体作品
  | 'market_position'   // 商业定位
  | 'selling_point'     // 核心卖点
  | 'target_reader'     // 目标读者
  | 'opening_hook'      // 开篇钩子
  | 'protagonist_model' // 主角模型
  | 'antagonist_model'  // 反派模型
  | 'world_rule'        // 世界观规则
  | 'power_system'      // 力量体系
  | 'pleasure_mechanism'// 爽点机制
  | 'plot_structure'    // 剧情结构
  | 'rhythm'            // 节奏模型
  | 'paywall_node'      // 付费节点
  | 'long_term_driver'  // 长期追读驱动力
  | 'writing_mechanism' // 创作技巧资产
  | 'user_idea'         // 用户灵感
  | 'other';            // 其他

/** 融合资产片段：作者准备拿来创作的原材料 */
export interface FusionAsset {
  id: string;
  session_id: string;
  source_inspiration_id: string;
  source_type: FusionSourceType;
  source_work_id: string;
  source_work_title: string;
  asset_type: FusionAssetType;
  title: string;
  content: string;
  source_excerpt: string;
  source_ref: string;
  benchmark_field: string;
  selected: boolean;
  modified_content: string;
  created_at: string;
  updated_at: string;
}

/** 创建资产的载荷 */
export interface FusionAssetPayload {
  source_inspiration_id?: string;
  source_type?: FusionSourceType;
  source_work_id?: string;
  source_work_title?: string;
  asset_type?: FusionAssetType;
  title?: string;
  content?: string;
  source_excerpt?: string;
  source_ref?: string;
  benchmark_field?: string;
  selected?: boolean;
  modified_content?: string;
}

/** 融合会话：作者正在组合什么的容器 */
export interface FusionSession {
  id: string;
  name: string;
  status: 'draft' | 'active' | 'completed' | 'archived';
  current_draft: string;
  current_version: string;
  current_blueprint_id: string;
  assets: FusionAsset[];
  /** 会话当前拍板记录（版本恢复时整体回滚） */
  decisions?: FusionDecision[];
  /** 熔炼时挂载的创作 Skill（会话级持久化，工作台复用入口继续生效） */
  skill_id?: string;
  skill_title?: string;
  created_at: string;
  updated_at: string;
  saved_at: string;
  /** 列表行区分同名会话：源书名 / 聊天阶段 / 已挑定候选（列表端点附带） */
  source_titles?: string[];
  chat_stage?: string;
  picked_title?: string;
}

/**
 * 书级来源（**已弃用**）：不再由 UI 产生，仅用于读取旧版本快照。
 *
 * 为什么不设"各书占比"（用户裁定）：①作者无法判断「《凡骨》35%」意味着成品里
 * 哪几句是谁的；②占比把融合退化成加权平均，最容易产出没有作者主张的四不像；
 * ③真正的决策是「从哪本借什么、为什么借、会不会撞车」——逐条、有理由的判断。
 */
export interface FusionBook {
  title: string;
  weight: number;
  asset_ids?: string[];
}

/** 拍板裁决：采纳 / 否决 / 改成什么 */
export type FusionDecisionVerdict = 'adopt' | 'reject' | 'revise';

/** 一条拍板记录：作者对某条 AI 融合主张做出的决定 */
export interface FusionDecision {
  topic: string;
  verdict: FusionDecisionVerdict;
  /** 采纳/改写后的机制描述（否决时为空） */
  chosen: string;
  /** 作者理由（否决理由会作为"不要用 X"传给生成） */
  rationale: string;
  options: string[];
  by: string;
  at: string;
}

/** AI 融合主张：一条带理由与风险的机制级建议（**不含任何百分比**） */
export interface FusionProposal {
  topic: string;
  recommendation: string;
  why: string;
  options: string[];
  risk: string;
}

/** 融合配方：算子 + 自定义提示词 + 模板 + 作者逐条拍板的决策 */
export interface FusionRecipe {
  operator: string;
  /** @deprecated 不再由 UI 自调（作者不拧这个旋钮） */
  anti_trope_intensity: number;
  prompt: string;
  template?: string;
  /** @deprecated 仅读旧版本；新逻辑用 decisions */
  books?: FusionBook[];
  /** 已拍板决策：生成时的硬约束（含被否决项） */
  decisions?: FusionDecision[];
}

/** 融合方案：作者最后形成的原创创作方案（版本化） */
export interface FusionBlueprint {
  id: string;
  session_id: string;
  version: string;
  status: 'draft' | 'adopted';
  // 结构化方案字段（14 模块）
  positioning: string;
  target_reader: string;
  selling_points: string;
  story_core: string;
  worldview: string;
  characters: string;
  main_conflict: string;
  plot_framework: string;
  opening_hook: string;
  pleasure_mechanism: string;
  rhythm: string;
  commercial_strategy: string;
  writing_rules: string;
  // 元信息
  source_assets: Array<Record<string, unknown>>;
  traceability: Record<string, unknown>;
  originality_report: Record<string, unknown>;
  legacy_seed_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** 版本快照 */
export interface FusionVersion {
  id: string;
  session_id: string;
  version: string;
  blueprint_id: string;
  assets_snapshot: Array<Record<string, unknown>>;
  blueprint_snapshot: Record<string, unknown>;
  recipe: Record<string, unknown>;
  originality_report: Record<string, unknown>;
  created_at: string;
}

/* ========== API 调用 ========== */

/** 创建融合会话（可携带初始资产） */
export async function createFusionSession(
  payload: {
    name?: string;
    status?: string;
    initial_assets?: FusionAssetPayload[];
    skill_id?: string;
    skill_title?: string;
  }
): Promise<FusionSession> {
  const res: any = await clientV1.post('/fusion/sessions', payload);
  return res?.session;
}

/** 列出融合会话（按最近保存倒序） */
export async function listFusionSessions(status?: string, limit = 50): Promise<FusionSession[]> {
  const res: any = await clientV1.get('/fusion/sessions', { params: { status, limit } });
  return res?.sessions ?? [];
}

/** 获取会话（含资产列表，用于刷新后恢复） */
export async function getFusionSession(sessionId: string): Promise<FusionSession> {
  const res: any = await clientV1.get(`/fusion/sessions/${sessionId}`);
  return res?.session;
}

/** AI 聊天熔炼阶段（方向→候选→挑定扩写→蓝图→完成），页签与聊天联动的真源 */
export interface FusionChatStage {
  started: boolean;
  stage: '' | 'direction' | 'candidates' | 'expansion' | 'blueprint' | 'done';
  direction_answers: string;
  picked_no: number;
  picked_title: string;
  coverage_missing: string[];
}

export async function getFusionChatStage(sessionId: string): Promise<FusionChatStage | null> {
  try {
    const res: any = await clientV1.get(`/fusion/sessions/${sessionId}/chat-stage`);
    return (res?.chat_stage ?? null) as FusionChatStage | null;
  } catch {
    return null; // 读不到就明示未知，不编造阶段
  }
}

/** 局部更新会话（自动保存语义） */
export async function updateFusionSession(
  sessionId: string,
  patch: Partial<Pick<FusionSession, 'name' | 'status' | 'current_draft' | 'current_version' | 'current_blueprint_id' | 'skill_id' | 'skill_title'>>
): Promise<FusionSession> {
  const res: any = await clientV1.patch(`/fusion/sessions/${sessionId}`, patch);
  return res?.session;
}

/** 添加资产到会话（后端幂等：同 session+来源+字段+类型已存在时 duplicate=true 且不重复插入） */
export async function addFusionAsset(
  sessionId: string,
  payload: FusionAssetPayload
): Promise<{ asset: FusionAsset | null; duplicate: boolean }> {
  const res: any = await clientV1.post(`/fusion/sessions/${sessionId}/assets`, payload);
  return { asset: res?.asset ?? null, duplicate: res?.duplicate === true };
}

/** 更新资产（标题/内容/选中/作者改造版本等） */
export async function updateFusionAsset(
  sessionId: string,
  assetId: string,
  patch: Partial<Omit<FusionAssetPayload, 'source_type'>>
): Promise<FusionAsset> {
  const res: any = await clientV1.patch(`/fusion/sessions/${sessionId}/assets/${assetId}`, patch);
  return res?.asset;
}

/** 删除资产（作者中途反悔） */
export async function deleteFusionAsset(sessionId: string, assetId: string): Promise<boolean> {
  const res: any = await clientV1.delete(`/fusion/sessions/${sessionId}/assets/${assetId}`);
  return res?.ok === true;
}

/** 删除融合会话 */
export async function deleteFusionSession(sessionId: string): Promise<boolean> {
  const res: any = await clientV1.delete(`/fusion/sessions/${sessionId}`);
  return res?.ok === true;
}

/** 生成融合方案（AI 推理端点：5 分钟超时——规则 D；LLM 失败返回 ai_available=false 不破坏 session） */
export async function generateFusionBlueprint(
  sessionId: string,
  payload: { assets?: FusionAssetPayload[]; recipe: FusionRecipe }
): Promise<{ blueprint: FusionBlueprint; ai_available: boolean; error?: string }> {
  const res: any = await aiClient.post(`/v1/fusion/sessions/${sessionId}/generate`, payload);
  return res;
}

export interface FusionDeconstructionItem {
  source: string;
  reusable_techniques: string[];
  avoid_elements: string[];
}

export interface FusionCandidateDirection {
  id: string;
  title: string;
  tagline: string;
  score: number;
  genre_tags: string[];
  core_hook: string;
  fusion_rationale: string;
  opening_10_chapters_preview: string;
}

export interface FusionCandidatesResult {
  deconstruction: FusionDeconstructionItem[];
  candidates: FusionCandidateDirection[];
  ai_available: boolean;
  error?: string;
}

/** 第一阶段：自动拆解源书（通用技巧 vs 不可复制设定）+ 生成 3 套带评分原创融合方向 */
export async function generateFusionCandidates(
  sessionId: string,
  payload: { assets?: FusionAssetPayload[]; need?: string; operator?: string }
): Promise<FusionCandidatesResult> {
  const res: any = await aiClient.post(`/v1/fusion/sessions/${sessionId}/candidates`, payload);
  return {
    deconstruction: Array.isArray(res?.deconstruction) ? res.deconstruction : [],
    candidates: Array.isArray(res?.candidates) ? res.candidates : [],
    ai_available: Boolean(res?.ai_available),
    error: res?.error || '',
  };
}

/** 请求 AI 给出融合主张（讨论阶段：从哪本借什么、为什么借、会不会撞车；不给百分比） */
export async function proposeFusionDecisions(
  sessionId: string,
  payload: { assets?: FusionAssetPayload[]; need?: string; operator?: string }
): Promise<{ proposals: FusionProposal[]; ai_available: boolean; error?: string }> {
  const res: any = await aiClient.post(`/v1/fusion/sessions/${sessionId}/propose`, payload);
  return {
    proposals: Array.isArray(res?.proposals) ? res.proposals : [],
    ai_available: Boolean(res?.ai_available),
    error: res?.error || '',
  };
}

/** 追加一条拍板记录（采纳 / 否决 / 改成什么），返回最新 decisions */
export async function appendFusionDecision(
  sessionId: string,
  decision: Omit<FusionDecision, 'by' | 'at'>
): Promise<FusionDecision[]> {
  const res: any = await clientV1.post(`/fusion/sessions/${sessionId}/decisions`, decision);
  return Array.isArray(res?.decisions) ? res.decisions : [];
}

/** 列出会话全部方案（版本记录） */
export async function listFusionBlueprints(sessionId: string): Promise<FusionBlueprint[]> {
  const res: any = await clientV1.get(`/fusion/sessions/${sessionId}/blueprints`);
  return res?.blueprints ?? [];
}

/** 作者手动编辑方案字段 / 确认采用（status → adopted） */
export async function updateFusionBlueprint(
  blueprintId: string,
  patch: Partial<Pick<FusionBlueprint, 'status' | 'positioning' | 'target_reader' | 'selling_points' | 'story_core' | 'worldview' | 'characters' | 'main_conflict' | 'plot_framework' | 'opening_hook' | 'pleasure_mechanism' | 'rhythm' | 'commercial_strategy' | 'writing_rules'>> & { confirmed_modules?: string[] }
): Promise<FusionBlueprint> {
  const res: any = await clientV1.patch(`/fusion/blueprints/${blueprintId}`, patch);
  return res?.blueprint;
}

/** 确认采用当前方案（AI 草稿 → 正式 Blueprint）并固化版本 */
export async function adoptFusionBlueprint(
  sessionId: string,
  blueprintId?: string
): Promise<{ blueprint: FusionBlueprint; version: FusionVersion }> {
  const res: any = await clientV1.post(`/fusion/sessions/${sessionId}/adopt`, { blueprint_id: blueprintId });
  return res;
}

/** 固化当前方案为版本快照（版本号自动递增 V1→V2→V3） */
export async function createFusionVersion(
  sessionId: string,
  payload?: { version?: string; recipe?: FusionRecipe }
): Promise<FusionVersion> {
  const res: any = await clientV1.post(`/fusion/sessions/${sessionId}/versions`, payload ?? {});
  return res?.version;
}

/** 列出会话全部版本快照 */
export async function listFusionVersions(sessionId: string): Promise<FusionVersion[]> {
  const res: any = await clientV1.get(`/fusion/sessions/${sessionId}/versions`);
  return res?.versions ?? [];
}

/** 恢复版本：将版本快照复制为新草稿方案（不覆盖旧方案） */
export async function restoreFusionVersion(sessionId: string, versionId: string): Promise<FusionBlueprint> {
  const res: any = await clientV1.post(`/fusion/sessions/${sessionId}/versions/${versionId}/restore`);
  return res?.blueprint;
}

/** 原创性检查（AI 推理端点：5 分钟超时——规则 D；创作相似度辅助，非法律结论） */
export async function runOriginalityCheck(blueprintId: string): Promise<Record<string, unknown>> {
  const res: any = await aiClient.post(`/v1/fusion/blueprints/${blueprintId}/originality-check`);
  return res?.originality_report;
}

/** 融合方案 → 孵化中心（记录血缘，返回方案数据供前端注入孵化上下文） */
export async function incubateFusionBlueprint(
  blueprintId: string,
  payload: { project_id: string; project_name?: string }
): Promise<{ blueprint: FusionBlueprint; project_id: string }> {
  const res: any = await clientV1.post(`/fusion/blueprints/${blueprintId}/incubate`, payload);
  return res;
}

/** Step 3：融合方案 → 正式作品（幂等，重复点击返回同一本书） */
export async function materializeFusionBlueprint(
  blueprintId: string,
  title?: string,
): Promise<{ novel_id: string; title: string; idempotent: boolean }> {
  const res: any = await clientV1.post(`/fusion/blueprints/${blueprintId}/materialize`, { title: title || '' }, { timeout: 120_000 });
  const data = unwrapPayload(res);
  return {
    novel_id: data?.novel_id || data?.id || '',
    title: data?.title || '',
    idempotent: Boolean(data?.idempotent),
  };
}

export interface FusionSourceDigestItem {
  asset_id: string;
  book_title: string;
  source_ref: string;
  total_chars: number;
  chapter_count: number;
  chapters_toc: string[];
  digest: string;
  opening_sample: string;
}

/** 方案 2：分批提炼当前融合会话已落库的超长源书正文（支持百万字级，走 aiClient 300s 超时） */
export async function digestFusionSources(
  sessionId: string,
  maxChunkChars = 32000,
  options?: { signal?: AbortSignal },
): Promise<{ session_id: string; digests: FusionSourceDigestItem[]; total_source_chars: number }> {
  const res: any = await aiClient.post(`/v1/fusion/sessions/${sessionId}/digest-sources`, {
    max_chunk_chars: maxChunkChars,
  }, options?.signal ? { signal: options.signal } : undefined);
  const data = unwrapPayload(res);
  return {
    session_id: data?.session_id || sessionId,
    digests: Array.isArray(data?.digests) ? data.digests : [],
    total_source_chars: Number(data?.total_source_chars || 0),
  };
}

/* ========== 流式生成（真实进度事件） ========== */

/**
 * 后端 /generate/stream 的事件契约（与 backend/app/api/v1/fusion.py 一一对应）。
 *
 * 只有两个阶段：read_sources（建流前资产已读完，带数量/字数）与
 * generate（一次真实 LLM 长调用的 running → done/error，带真实耗时）。
 * 前端**不得**自己造阶段名——面板上出现的每一步都必须来自这里的 stage 事件。
 */
export interface FusionStageEvent {
  type: 'stage';
  key: string;
  label: string;
  state?: 'running' | 'done' | 'error';
  at?: number;
  detail?: Record<string, unknown>;
}

export interface FusionDoneEvent {
  type: 'done';
  at?: number;
  elapsed_ms?: number;
  data?: {
    blueprint?: FusionBlueprint | null;
    ai_available?: boolean;
    modules?: number;
    modules_total?: number;
    assets?: number;
    decisions?: number;
  };
}

export interface FusionErrorEvent {
  type: 'error';
  detail?: string;
  at?: number;
}

export type FusionStreamEvent = FusionStageEvent | FusionDoneEvent | FusionErrorEvent;

/**
 * 流式生成融合方案：原生 fetch + ReadableStream（axios 不适合 SSE）。
 *
 * 调用方（store 模块作用域）持有 signal：请求生命周期不绑定任何组件，
 * 组件卸载/最小化不会 abort；只有显式 abort() 或关闭应用才会断流。
 */
export async function streamFusionGenerate(
  sessionId: string,
  payload: { assets?: FusionAssetPayload[]; recipe: FusionRecipe },
  handlers: { signal?: AbortSignal; onEvent?: (evt: FusionStreamEvent) => void } = {},
): Promise<{ blueprint: FusionBlueprint | null; ai_available: boolean }> {
  const res = await fetch(`/api/v1/fusion/sessions/${sessionId}/generate/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: handlers.signal,
  });
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '');
    let detail = `HTTP ${res.status}`;
    try {
      detail = (JSON.parse(text) as { detail?: string }).detail ?? detail;
    } catch (err) {
      console.warn('[融合工作台] 流式接口错误体不是 JSON:', err);
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let result: FusionDoneEvent['data'] | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith('data:')) continue;
      let evt: FusionStreamEvent;
      try {
        evt = JSON.parse(trimmed.slice(5).trim()) as FusionStreamEvent;
      } catch (err) {
        console.warn('[融合工作台] 跳过无法解析的流事件:', err);
        continue;
      }
      handlers.onEvent?.(evt);
      if (evt.type === 'done') {
        result = evt.data ?? {};
      } else if (evt.type === 'error') {
        throw new Error(String(evt.detail || '生成失败'));
      }
    }
  }

  if (!result) throw new Error('生成未返回结果，请重试');
  return { blueprint: result.blueprint ?? null, ai_available: Boolean(result.ai_available) };
}

