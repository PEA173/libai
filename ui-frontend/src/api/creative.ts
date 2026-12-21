import client, { aiClient } from './client';
import { unwrapPayload } from './unwrap';
import type { ApiResponse } from '../types/api';

// ==================== 通用返回类型 ====================

export interface CreativeItem {
  id: string;
  novelId: string;
  title: string;
  content: string;
  order: number;
  createdAt: string;
  updatedAt: string;
  [key: string]: any;
}

// ==================== 1. 角色管理 ====================

export const charactersApi = {
  // 领域化入口：/api/characters（与旧 /creative/characters/list 同表同字段）
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/characters', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/characters', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/characters/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/characters/${id}`),
};

// ==================== 2. 大纲规划 ====================

export const outlinesApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/outlines/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/outlines/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/outlines/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/outlines/${id}`),

  reorder: (novelId: string | number, outlineIds: (string | number)[]) =>
    client.post<any, ApiResponse<{ updated: number }>>('/creative/outlines/reorder', {
      novel_id: Number(novelId),
      outline_ids: outlineIds.map(Number),
    }),
};

// ==================== 3. 世界观设定 ====================

export const worldApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/world/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/world/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/world/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/world/${id}`),
};

// ==================== 3b. 物品道具（items 表，与 world_settings 分开） ====================

/**
 * 世界观百科页混排世界观设定与物品，但两者是两张表：
 * 物品改/删必须走这里（/creative/items），走 worldApi 会打错 world_settings。
 */
export const itemsApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<any[]>>('/creative/items/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Record<string, any>) =>
    client.post<any, ApiResponse<any>>('/creative/items', data),

  /** novel_id 一并传给后端做归属校验（不符 404，不跨作品改） */
  update: (id: string, data: Record<string, any>) =>
    client.put<any, ApiResponse<any>>(`/creative/items/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<any>>(`/creative/items/${id}`),
};

// ==================== 4. 伏笔系统 ====================

export const foreshadowingsApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/foreshadowings/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/foreshadowings/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/foreshadowings/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/foreshadowings/${id}`),

  /**
   * 伏笔全生命周期闭环校验与健康度评估（阶段 M.3）
   */
  checkLifecycle: (novelId: string | number) =>
    client.get<any, ApiResponse<{
      novel_id: string;
      total_count: number;
      score: number;
      health_level: 'healthy' | 'warning' | 'critical';
      status_distribution: { planted: number; fermenting: number; resolved: number; abandoned: number };
      dormant_count: number;
      issues: Array<{
        foreshadowing_id: number;
        title: string;
        severity: 'info' | 'warning' | 'error';
        code: string;
        message: string;
      }>;
      items: Array<{
        id: number;
        title: string;
        content: string;
        planted_chapter: number;
        resolved_chapter: number | null;
        lifecycle_state: 'planted' | 'fermenting' | 'resolved' | 'abandoned';
        is_dormant: boolean;
        span_chapters: number;
      }>;
      summary: string;
    }>>(`/creative/foreshadowings/lifecycle-check/${novelId}`),
};

// ==================== 5. 因果链 ====================

export const causalityApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/causality/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/causality/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/causality/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/causality/${id}`),
};


// ==================== 5b. 世界模型事件因果视图（m2_10） ====================
// 与上方 causalityApi（因果条目 CRUD）是两套数据：这里读 per-novel
// world_model.db 的 events 表，parent_event_id 为因果边，查前因后果。

export interface CausalEvent {
  id: string;
  novel_id?: string;
  branch_id?: string;
  event_type?: string;
  occurred_at?: string | null;
  story_position?: string | null;
  description: string;
  parent_event_id?: string | null;
  status?: string;
  created_at?: string;
  child_count?: number;
}

export interface CausalEventList {
  events: CausalEvent[];
  total: number;
  linked_total: number;
  branch_id: string;
  truncated: boolean;
}

export interface CausalViewData {
  event: CausalEvent;
  ancestors: CausalEvent[];
  descendants: CausalEvent[];
  branch_id: string;
  ancestors_truncated: boolean;
  descendants_truncated: boolean;
  integrity: { is_valid: boolean; error_code: string | null; message: string | null };
}

export const eventCausalityApi = {
  listEvents: async (novelId: string): Promise<CausalEventList> => {
    const res = await client.get<any, any>(
      `/m2_10/${encodeURIComponent(novelId)}/events`,
      { params: { branch_id: 'main', limit: 200 } },
    );
    return unwrapPayload(res) as CausalEventList;
  },

  causalView: async (novelId: string, eventId: string): Promise<CausalViewData> => {
    const res = await client.get<any, any>(
      `/m2_10/${encodeURIComponent(novelId)}/event/${encodeURIComponent(eventId)}/causal-view`,
      { params: { branch_id: 'main', max_depth: 10 } },
    );
    return unwrapPayload(res) as CausalViewData;
  },
};

// ==================== 6. 真相文件 ====================

export const truthsApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/truths/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/truths/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/truths/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/truths/${id}`),
};

// ==================== 7. 剧情时序 ====================

export const timelineApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/timeline/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/timeline/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/timeline/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/timeline/${id}`),
};

// ==================== 8. 情感曲线 ====================

export const emotionsApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/emotions/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/emotions/', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/emotions/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/emotions/${id}`),
};

// ==================== 9. 备忘录 ====================

export const memosApi = {
  list: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/memos/list', {
      params: { novel_id: novelId },
    }),

  create: (data: Partial<CreativeItem>) =>
    client.post<any, ApiResponse<CreativeItem>>('/creative/memos', data),

  update: (id: string, data: Partial<CreativeItem>) =>
    client.put<any, ApiResponse<CreativeItem>>(`/creative/memos/${id}`, data),

  remove: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/creative/memos/${id}`),
};

// ==================== 10. 极简客户端 API ====================

export const creativeApi = {
  /**
   * 获取指定作品的角色列表
   * 领域化入口：/api/characters（与旧 /creative/characters/list 同表同字段，见 domain_api.py）
   */
  listCharacters: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/characters', {
      params: { novel_id: novelId },
    }),

  /**
   * 获取指定作品的剧情时序列表
   */
  listTimeline: (novelId: string) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/timeline/list', {
      params: { novel_id: novelId },
    }),

  /**
   * 获取指定作品的伏笔列表
   * @param novelId 作品ID
   * @param isTruthFile 是否查询真相文件中的伏笔（可选）
   */
  listForeshadowings: (novelId: string, isTruthFile?: boolean) =>
    client.get<any, ApiResponse<CreativeItem[]>>('/creative/foreshadowings/list', {
      params: {
        novel_id: novelId,
        ...(isTruthFile !== undefined ? { is_truth_file: isTruthFile } : {}),
      },
    }),

  /**
   * 获取指定作品的道具物品列表
   */
  listItems: (novelId: string) =>
    client.get<any, ApiResponse<any[]>>('/creative/items/list', {
      params: { novel_id: novelId },
    }),

  /**
   * 获取物品轨迹档案列表（持有者/地理位置/状态演变，供本地任务引擎物理冲突核对）
   */
  listItemTrajectories: (novelId: string) =>
    client.get<any, ApiResponse<{ trajectories: any[]; total: number }>>('/creative/item-trajectories/list', {
      params: { novel_id: novelId },
    }),

  /**
   * 创建物品轨迹档案（V22.7 道具与时空轨迹面板）
   */
  createItemTrajectory: (data: {
    novel_id: number;
    item_id?: number;
    item_name: string;
    description?: string;
    current_holder?: string;
    current_location?: string;
    status?: string;
  }) =>
    client.post<any, ApiResponse<{ id: number }>>('/creative/item-trajectories', data),

  /**
   * 更新物品轨迹快照（持有者/位置/状态）
   */
  updateItemTrajectory: (id: number, data: {
    item_name?: string;
    description?: string;
    current_holder?: string;
    current_location?: string;
    status?: string;
  }) =>
    client.put<any, ApiResponse<{ id: number; updated: boolean }>>(`/creative/item-trajectories/${id}`, data),

  /**
   * 删除物品轨迹档案
   */
  deleteItemTrajectory: (id: number) =>
    client.delete<any, ApiResponse<{ deletedId: number }>>(`/creative/item-trajectories/${id}`),

  /** 追加一条轨迹流水（换主人/换地点）；novel_id 做归属校验，同步回物品主人/地点 */
  appendItemTrajectoryEvent: (id: number, data: {
    novel_id?: string | number;
    chapter: string;
    holder?: string;
    location?: string;
    event?: string;
    status?: string;
  }) =>
    client.post<any, ApiResponse<{ id: number; event_count: number }>>(
      `/creative/item-trajectories/${id}/events`, data,
    ),

  /**
   * AI 全书实体提取（V22.8 后台异步版）：端点秒回 task_id，
   * 提取/审批/落库全部在后台完成，结果经 WS 推送 entity_extraction_done|failed。
   * 已不是 AI 长请求，改用默认 client。
   */
  extractEntities: (novelId: string, forceFull: boolean = false) =>
    client.post<any, ApiResponse<{
      task_id?: string;
      total_chunks?: number;
      estimated_seconds?: number;
      incremental_from?: number;
      no_new_chapters?: boolean;
      last_chapter_number?: number;
    }>>('/creative/extract-entities', { novel_id: novelId, force_full: forceFull }),

  /**
   * 查询后台实体提取任务状态（面板载入/轮询用）
   */
  getExtractStatus: (novelId: string) =>
    client.get<any, ApiResponse<{
      state: 'idle' | 'running' | 'awaiting_approval' | 'done' | 'failed' | 'rejected';
      done_chunks: number;
      total_chunks: number;
      error?: string;
      // V22.8.1: 审批恢复字段（仅 state=awaiting_approval 时存在）
      pending_dialog_id?: string;
      pending_diff?: any;
    }>>('/creative/extract-entities/status', { params: { novel_id: novelId } }),

  /**
   * 文本人性化优化
   * @param text 需要优化的文本
   */
  humanize: (text: string) =>
    aiClient.post<any, ApiResponse<string>>('/creative/optimize/humanize', { text }),
};

// ==================== 11. 写前推演 (SSE 流式) ====================

export interface BrainstormLog {
  type: 'info' | 'success' | 'warning' | 'error' | 'dialogue' | 'director';
  content: string;
  character_name?: string;
  stress_delta?: number;
  old_stress?: number;
  new_stress?: number;
}

export interface BrainstormResult {
  logs: BrainstormLog[];
  plot_events: any[];
  foreshadows: any[];
  inspirations: any[];
}

export const brainstormApi = {
  /**
   * 获取写前推演 SSE 流式接口 URL
   */
  getStreamUrl: (novelId: string) =>
    `${client.defaults.baseURL || ''}/creative/characters/simulate?novel_id=${novelId}`,

  /**
   * 写前推演 SSE 流式调用
   * @param novelId 小说ID
   * @param chapterId 章节ID（可选）
   * @param outlineConstraint 大纲约束（可选）
   * @param rounds 推演轮数（可选，默认3）
   * @param onMessage 消息回调
   */
  streamBrainstorm: async (
    novelId: string,
    chapterId?: string,
    outlineConstraint?: string,
    rounds?: number,
    onMessage?: (data: any) => void,
  ) => {
    const url = brainstormApi.getStreamUrl(novelId);
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        novel_id: parseInt(novelId, 10),
        chapter_id: chapterId,
        outline_constraint: outlineConstraint,
        rounds: rounds || 3,
      }),
    });

    if (!response.ok) {
      throw new Error(`SSE 请求失败: ${response.status}`);
    }

    const reader = response.body?.getReader();
    if (!reader) {
      throw new Error('无法获取响应流');
    }

    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n\n');
      buffer = lines.pop() || '';

      for (const line of lines) {
        if (line.startsWith('data: ')) {
          try {
            const data = JSON.parse(line.slice(6));
            onMessage?.(data);
          } catch {
            // 忽略解析失败的行
          }
        }
      }
    }
  },
};

// ==================== 12. G-008 情节细化（资深网文策划 0.85） ====================

export const plotApi = {
  /** 情节细化：把单章梗概拆解为 开场-推进-高潮-收尾 四段可执行大纲（temp 0.85） */
  refine: (data: {
    novel_id: string;
    chapter_id?: string;
    chapter_number?: number;
    chapter_outline: string;
    extra_instructions?: string;
    provider?: string;
    model?: string;
    temperature?: number;
  }) => aiClient.post<any, any>('/creative/plot/refine', data),
};

// ==================== 13. M2 创作控制（世界分支/剧情模拟/一致性检查） ====================
// 对应后端：
// - 持久化世界分支：/api/creative/world/branches（spatiotemporal_engine，timeline_branches 表）
// - 剧情模拟：/api/world/{novel_id}/simulation/*（M2.15 内存推演沙箱，commit 后分支出现在内存分支库）
// - 一致性检查：/api/creative/world/detect-contradictions（时空守卫规则引擎，非 LLM，用 default client）

export interface WorldBranch {
  id: string;
  novel_id: number;
  branch_name: string;
  parent_branch_id: string | null;
  parent_name?: string | null;
  split_chapter_no: number;
  created_at?: string;
  [key: string]: any;
}

export interface SimulationBranch {
  id: string;
  name?: string;
  parent?: string | null;
  /** 挂靠的世界分支 id（V23：模拟版本可挂靠 timeline_branches 持久化平行线） */
  world_branch_id?: string | null;
  [key: string]: any;
}

export interface SimulationIntervention {
  type: string;
  entity_id: string;
  field?: string;
  old_value?: unknown;
  new_value: unknown;
}

export const m2ControlApi = {
  /** 世界分支列表（持久化，来自 timeline_branches 表） */
  listWorldBranches: (novelId: number | string) =>
    client.get<any, { success: boolean; branches: WorldBranch[]; error?: string }>(
      '/creative/world/branches',
      { params: { novel_id: novelId } },
    ),

  /** 创建世界分支（持久化，父分支可选，split_chapter_no 为分裂章节） */
  createWorldBranch: (data: {
    novel_id: number | string;
    branch_id?: string;
    branch_name?: string;
    parent_branch_id?: string;
    split_chapter_no?: number;
  }) => client.post<any, { success?: boolean; error?: string; [key: string]: unknown }>('/creative/world/branches', data),

  /** 一致性检查：时空守卫质检，检测正文与当前世界线事实的冲突 */
  detectContradictions: (data: {
    novel_id: number | string;
    branch_id?: string;
    current_chapter_no?: number;
    text: string;
  }) =>
    client.post<any, { success: boolean; contradictions: any[]; error?: string }>(
      '/creative/world/detect-contradictions',
      data,
    ),

  /** V23 批量一致性检查：对指定章节范围逐章跑时空守卫质检（纯规则引擎零 LLM），返回按章节分组结果 */
  detectContradictionsBatch: (data: {
    novel_id: number | string;
    branch_id?: string;
    chapter_nos?: number[];
    max_chapters?: number;
  }) =>
    client.post<any, {
      success: boolean;
      branch_id: string;
      checked: number;
      results: Array<{
        chapter_no: number;
        chapter_title: string;
        contradictions: any[];
        has_issue: boolean;
      }>;
      issue_count: number;
      error?: string;
    }>('/creative/world/detect-contradictions/batch', data),

  /** 剧情模拟分支列表（M2.15 内存分支库，commit 后累计） */
  listSimulationBranches: (novelId: number | string) =>
    client.get<any, { branches: SimulationBranch[]; error?: string }>(`/world/${novelId}/branches`),

  /** 剧情模拟预览（不落库，返回差异 + 因果链） */
  previewSimulation: (novelId: number | string, data: {
    source_branch_id?: string;
    interventions: SimulationIntervention[];
    options?: Record<string, unknown>;
  }) => client.post<any, any>(`/world/${novelId}/simulation/preview`, data),

  /** 剧情模拟提交（持久化：创建新版本分支；world_branch_id 可挂靠时间线世界分支） */
  commitSimulation: (novelId: number | string, data: {
    source_branch_id?: string;
    name: string;
    interventions: SimulationIntervention[];
    options?: Record<string, unknown>;
    world_branch_id?: string;
  }) =>
    client.post<any, { branch_id: string; simulation_id: string; result: any }>(
      `/world/${novelId}/simulation/commit`,
      data,
    ),
};

// ==================== 创作后回写（双流派融合⑤） ====================

export interface ExtractedCharacter {
  name: string;
  faction?: string;
  identity?: string;
  importance?: string;
  description?: string;
}

export interface ExtractedWorldNode {
  name: string;
  category?: string;
  description?: string;
  parent_name?: string;
}

export interface ExtractedRelationship {
  source: string;
  target: string;
  relation_type?: string;
  description?: string;
}

export interface ExtractEntitiesResult {
  characters: ExtractedCharacter[];
  worldview_nodes: ExtractedWorldNode[];
  relationships: ExtractedRelationship[];
  existing_skipped: string[];
  stats: { extracted: number; new: number; existing_skipped: number };
}

export const entitiesApi = {
  /** 从正文中抽取「库里还没有」的人物 / 世界观设定。
   *  后端 150 秒超时明示失败；前端 160 秒兜底 + 可取消，不许干等四分钟。 */
  extract: (novelId: number | string, content: string, maxChars?: number, signal?: AbortSignal) =>
    aiClient.post<any, ApiResponse<ExtractEntitiesResult>>(
      '/creative/entities/extract',
      {
        novel_id: Number(novelId),
        content,
        max_chars: maxChars ?? 6000,
      },
      { timeout: 160_000, ...(signal ? { signal } : {}) },
    ),
};

/** 单人格审稿（7 个审稿技能共用；AI 推理端点，走 aiClient） */
export async function runPersonaReview(params: {
  content: string;
  persona: string;
  chapter_no?: number;
  novel_id?: string;
  /** 批次 H：作者创作策略（锁定内容/边界/去AI味/补充要求），审稿按同一份策略判定 */
  strategy?: Record<string, any>;
  /** 取消审稿（不进请求体） */
  signal?: AbortSignal;
}): Promise<{
  persona: string;
  report: string;
  /** 解析不到分数时为 null（明示无分，不造默认分） */
  overallScore: number | null;
  scoreStatus: string;
  scoreNote: string;
  truncated: boolean;
  reasoningStripped: boolean;
  fallback: boolean;
  contextManifest?: Record<string, any>;
}> {
  const { signal, ...body } = params;
  const res: any = await aiClient.post('/creative/persona-review', body, signal ? { signal } : undefined);
  const data = unwrapPayload(res);
  return {
    persona: data?.persona || params.persona,
    report: data?.report || '',
    overallScore: typeof data?.overall_score === 'number' ? data.overall_score : null,
    scoreStatus: data?.score_status || 'unparsed',
    scoreNote: data?.score_note || '',
    truncated: Boolean(data?.truncated),
    reasoningStripped: Boolean(data?.reasoning_stripped),
    fallback: Boolean(data?.fallback),
    contextManifest: data?.context_manifest,
  };
}

// ==================== 剧情沙盘实战推演 API（走 aiClient 300s 超时） ====================

export interface SandboxBranchOption {
  id: string;
  title: string;
  tone: string;
  hook_score?: number;
  hookScore?: number;
  summary: string;
  beats: string[];
  key_dialogue?: string;
  keyDialogue?: string;
  ripple_effects?: string;
  rippleEffects?: string;
  risk_note?: string;
  riskNote?: string;
}

export interface SandboxEmergeResult {
  scene_summary?: string;
  sceneSummary?: string;
  turns: Array<{
    round: number;
    actor: string;
    action: string;
    dialogue: string;
    inner_thought?: string;
    innerThought?: string;
  }>;
  emerged_twist?: string;
  emergedTwist?: string;
  relation_shifts?: string[];
  relationShifts?: string[];
  new_hooks?: string[];
  newHooks?: string[];
  draft_outline?: string;
  draftOutline?: string;
}

export interface SandboxConsistencyIssue {
  severity: 'high' | 'medium' | 'low';
  category: string;
  quote?: string;
  problem: string;
  suggestion: string;
}

export interface SandboxConsistencyResult {
  /** 模型未给出分数时为 null，界面显示「未评分」，不拿默认分冒充 */
  score: number | null;
  summary: string;
  issues: SandboxConsistencyIssue[];
}

export const storySandboxApi = {
  deduce: async (params: {
    novel_id: string;
    chapter_no?: number;
    chapter_content: string;
    hypothesis: string;
    style_hint?: string;
  }): Promise<{ branches: SandboxBranchOption[] }> => {
    const res: any = await aiClient.post('/creative/sandbox/deduce', params);
    const data = unwrapPayload(res);
    return { branches: Array.isArray(data?.branches) ? data.branches : [] };
  },
  emerge: async (params: {
    novel_id: string;
    chapter_no?: number;
    chapter_content: string;
    scene: string;
    characters: Array<{ name: string; goal: string; secret: string }>;
    rounds?: number;
  }): Promise<SandboxEmergeResult> => {
    const res: any = await aiClient.post('/creative/sandbox/emerge', params);
    return unwrapPayload(res) || { turns: [] };
  },
  consistency: async (params: {
    novel_id: string;
    chapter_no?: number;
    chapter_content: string;
  }, signal?: AbortSignal): Promise<SandboxConsistencyResult> => {
    const res: any = await aiClient.post('/creative/sandbox/consistency', params, signal ? { signal } : undefined);
    const data = unwrapPayload(res);
    return {
      score: typeof data?.score === 'number' && Number.isFinite(data.score) ? data.score : null,
      summary: String(data?.summary || '体检完成'),
      issues: Array.isArray(data?.issues) ? data.issues : [],
    };
  },
  extractTimeline: async (params: {
    novel_id: string;
    chapter_no: number;
    chapter_title?: string;
    chapter_content: string;
    known_characters?: string[];
    known_locations?: string[];
  }, signal?: AbortSignal): Promise<{
    events: Array<{
      era: string;
      time_label?: string;
      timeLabel?: string;
      title: string;
      description: string;
      characters: string[];
      locations: string[];
      chapter_no?: number;
      chapterNo?: number;
    }>;
  }> => {
    const res: any = await aiClient.post('/creative/timeline/extract', params, { signal });
    const data = unwrapPayload(res);
    return { events: Array.isArray(data?.events) ? data.events : [] };
  },
};


// ==================== 11. 3D 人物关系与大纲分析一体化同步 ====================

export interface CharacterGraph3DData {
  nodes?: any[];
  links?: any[];
  factions?: string[];
  entities?: any[];
  relationships?: any[];
  [key: string]: any;
}

export interface GraphExtractResult {
  characters: Array<{ name: string; faction?: string; identity?: string; description?: string; exists?: boolean }>;
  relationships: Array<{ source: string; target: string; relation_type: string; category?: string; description?: string }>;
}

export const characterGraph3DApi = {
  getGraph: (novelId: string | number) =>
    client.get<any, ApiResponse<CharacterGraph3DData>>(`/creative/character-graph-3d/${novelId}`),
  // 批4 改错：真源 characters + character_relationships
  createCharacter: (novelId: string | number, data: { name: string; description?: string; faction?: string; role?: string }) =>
    client.post<any, ApiResponse<any>>('/creative/character-graph/characters', { novel_id: novelId, ...data }),
  updateCharacter: (novelId: string | number, characterId: number, data: { name?: string; description?: string; faction?: string; role?: string }) =>
    client.put<any, ApiResponse<any>>(`/creative/character-graph/characters/${characterId}`, { novel_id: novelId, ...data }),
  deleteCharacter: (novelId: string | number, characterId: number) =>
    client.delete<any, ApiResponse<any>>(`/creative/character-graph/characters/${characterId}`, { params: { novel_id: novelId } }),
  createRelation: (novelId: string | number, data: { source: string; target: string; relation_type: string; description?: string }) =>
    client.post<any, ApiResponse<any>>('/creative/character-graph/relations', { novel_id: novelId, ...data }),
  updateRelation: (novelId: string | number, relationId: number, data: { relation_type?: string; description?: string }) =>
    client.put<any, ApiResponse<any>>(`/creative/character-graph/relations/${relationId}`, { novel_id: novelId, ...data }),
  deleteRelation: (novelId: string | number, relationId: number) =>
    client.delete<any, ApiResponse<any>>(`/creative/character-graph/relations/${relationId}`, { params: { novel_id: novelId } }),
  hideReaderItem: (novelId: string | number, data: { kind: 'person' | 'relation'; name?: string; source?: string; target?: string; relation_type?: string }) =>
    client.post<any, ApiResponse<any>>('/creative/character-graph/hide', { novel_id: novelId, ...data }),
  importExtracted: (novelId: string | number, characters: any[], relationships: any[]) =>
    client.post<any, ApiResponse<any>>('/creative/character-graph/import', { novel_id: novelId, characters, relationships }),
  /** 单章抽取（AI 端点）：前端逐章分批跑进度/取消，结果预览确认后才 importExtracted */
  extractChapter: async (params: {
    novel_id: string; chapter_no: number; chapter_title: string;
    chapter_content: string; known_characters: string[];
  }, signal?: AbortSignal): Promise<GraphExtractResult> => {
    const res: any = await aiClient.post('/creative/character-graph/extract', params, { signal });
    const data = unwrapPayload(res);
    return {
      characters: Array.isArray(data?.characters) ? data.characters : [],
      relationships: Array.isArray(data?.relationships) ? data.relationships : [],
    };
  },
  syncAnalysisToOutline: (novelId: string | number) =>
    client.post<any, ApiResponse<{
      characters_synced: number;
      relationships_synced: number;
      world_synced: number;
      outlines_synced: number;
      total_synced: number;
      status: 'synced' | 'nothing_new' | 'no_data';
      message: string;
    }>>('/creative/sync-analysis-to-outline', { novel_id: novelId }),
};

export const analyticsApi = {
  getProductivity: (novelId: string | number) =>
    client.get<any, ApiResponse<{
      novel_id: string;
      novel_title: string;
      author: string;
      total_words: number;
      total_chapters: number;
      avg_chapter_words: number;
      estimated_reading_minutes: number;
      peak_hour: number;
      peak_hour_words: number;
      hourly_distribution: Array<{ hour: number; label: string; words: number }>;
      daily_trends: Array<{ date: string; label: string; words: number }>;
    }>>(`/creative/analytics/${novelId}/productivity`),

  getInformationGap: (novelId: string | number) =>
    client.get<any, ApiResponse<{
      novel_id: string;
      characters: Array<{ id: number; name: string; role: string }>;
      secrets_count: number;
      matrix: Array<{
        secret_id: string;
        secret_title: string;
        secret_detail: string;
        planted_chapter: number;
        resolved_chapter: number | null;
        states: Record<string, 'known' | 'blind' | 'misinformed'>;
      }>;
      conflict_points: number;
      summary: string;
    }>>(`/creative/story/information-gap/${novelId}`),

  getOpeningHooks: (novelId: string | number) =>
    client.get<any, ApiResponse<{
      novel_id: string;
      novel_title: string;
      genre: string;
      chapters_evaluated: number;
      total_words: number;
      hook_score: number;
      commercial_rating: string;
      cognitive_load_level: 'low' | 'balanced' | 'high';
      cognitive_load_desc: string;
      radar_metrics: {
        crisis_intensity: number;
        golden_finger_timing: number;
        antagonist_tension: number;
        cliffhanger_hook: number;
      };
      chapter_breakdowns: Array<{
        chapter_id: number;
        chapter_number: number;
        chapter_title: string;
        word_count: number;
        crisis_signals: number;
        golden_finger_signals: number;
        antagonist_signals: number;
        has_cliffhanger: boolean;
        characters_introduced: string[];
      }>;
      suggestions: string[];
      summary: string;
    }>>(`/creative/analytics/${novelId}/opening-hooks`),
};

/**
 * 章节平行剧情分支推演与选择支沙盒 API（阶段 M.2）
 */
export const plotBranchApi = {
  create: (chapterId: number | string, data: { novel_id: string; branch_name: string; content: string; description?: string }) =>
    client.post<any, ApiResponse<{
      id: number;
      chapter_id: number;
      novel_id: string;
      branch_name: string;
      description: string;
      base_word_count: number;
      branch_word_count: number;
      is_merged: boolean;
      created_at: string;
    }>>(`/creative/chapters/${chapterId}/branches`, data),

  list: (chapterId: number | string) =>
    client.get<any, ApiResponse<Array<{
      id: number;
      chapter_id: number;
      novel_id: string;
      branch_name: string;
      description: string;
      content: string;
      base_word_count: number;
      branch_word_count: number;
      is_merged: boolean;
      created_at: string;
      updated_at: string;
    }>>>(`/creative/chapters/${chapterId}/branches`),

  merge: (chapterId: number | string, branchId: number | string) =>
    client.post<any, ApiResponse<{
      chapter_id: number;
      merged_branch_id: number;
      branch_name: string;
      new_word_count: number;
      merged_at: string;
    }>>(`/creative/chapters/${chapterId}/branches/${branchId}/merge`),

  delete: (chapterId: number | string, branchId: number | string) =>
    client.delete<any, ApiResponse<{ deleted: boolean }>>(`/creative/chapters/${chapterId}/branches/${branchId}`),
};

export type EvolutionAssetKind = 'memory' | 'process' | 'reflection' | 'craft';

export interface EvolutionAssetItem {
  id: string;
  novel_id: string;
  kind: EvolutionAssetKind;
  kind_label: string;
  title: string;
  content: string;
  source: string;
  priority: number;
  updated_at: number;
}

export const creativeEvolutionApi = {
  list: async (novelId: string | number, kind?: EvolutionAssetKind): Promise<{ items: EvolutionAssetItem[]; prompt_block: string }> => {
    const res: any = await client.get(`/creative/evolution/assets/${novelId}`, { params: kind ? { kind } : undefined });
    const d = res?.data ?? res ?? {};
    return {
      items: Array.isArray(d.items) ? d.items : [],
      prompt_block: typeof d.prompt_block === 'string' ? d.prompt_block : (typeof d.promptBlock === 'string' ? d.promptBlock : ''),
    };
  },
  save: async (payload: {
    novel_id: string;
    kind: EvolutionAssetKind;
    title: string;
    content: string;
    source?: string;
    overwrite?: boolean;
  }): Promise<EvolutionAssetItem> => {
    const res: any = await client.post('/creative/evolution/assets', payload);
    return (res?.data ?? res) as EvolutionAssetItem;
  },
  remove: async (assetId: string): Promise<boolean> => {
    const res: any = await client.delete(`/creative/evolution/assets/${assetId}`);
    return Boolean((res?.data ?? res)?.deleted);
  },
};

