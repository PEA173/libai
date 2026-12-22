/**
 * 小说 API 客户端
 * 使用统一的 HTTP 客户端和类型定义
 */
import client, { aiClient, unwrapData } from './client';
import type { AxiosRequestConfig } from 'axios';
import type { ApiResponse, PaginatedResponse } from '../types/api';
import type { Novel, NovelDetail, Chapter, CreateNovelRequest, UpdateNovelRequest, CreateChapterRequest, UpdateChapterRequest } from '../types/models';
import type { FromIncubationPayload } from '../utils/incubationToNovel';

// Re-export types for backward compatibility
export type { Novel, NovelDetail, Chapter, CreateNovelRequest, UpdateNovelRequest, CreateChapterRequest, UpdateChapterRequest };

/* ===== 世界观地图概览（world_engine.get_world_map 透传）=====
 * 后端节点 id 是字符串「entity:5」，绝不能 Number() 转（会变 0 且全撞）；
 * 节点正文在 summary（description 后端不下发）；空间关系在 links
 * （端点也可能叫 edges，两者都兼容）；图层在 layers。
 */
export interface WorldMapNode {
  /** 原样保留后端 id，如 'entity:5' */
  id: string;
  entityId: number | null;
  name: string;
  entityType: string;
  /** 取 summary，缺失时回退 description */
  description: string;
  summary: string;
  importance: number;
  mapLayerId: number | string | null;
  /** 后端坐标（固定虚拟画布）；x/y 任一缺失为 null，前端走层级布局 */
  position: { x: number; y: number } | null;
  /** 地点类型（大陆/城市/宗门…，清单编辑用） */
  locationType: string;
  /** 父级地点 entity_id，顶级为 null */
  parentId: number | null;
  /** 出现章节（来源章节 + 关联事件章节） */
  chapters: number[];
  /** 关联人物（关系实体 + 同事件角色） */
  characters: Array<{ name: string; relation: string }>;
  /** 在此发生的事件（时间线真源） */
  events: Array<{ id: number; title: string; chapterNo: number | null }>;
}

/** 地图变更记录一条（新增/编辑/删除/移动/重新布局） */
export interface WorldMapChange {
  id: number;
  entityId: number | null;
  action: string;
  summary: string;
  createdAt: string;
}

/** 空间连贯性提醒一条（后端 detect_spatial_gaps 的 name/reason 口径） */
export interface WorldSpatialGap {
  entityId: number | null;
  name: string;
  gapType: string;
  reason: string;
}

/** AI 补地点建议一条（预览确认后才入库） */
export interface WorldLocationSuggestion {
  name: string;
  locationType: string;
  parentName: string;
  description: string;
  reason: string;
}

export interface WorldMapEdge {
  id: string;
  source: string;
  target: string;
  /** located_in / contains / adjacent_to / route / portal */
  predicate: string;
  label: string;
  weight: number;
  description: string;
}

export interface WorldMapLayer {
  id: number | string;
  name: string;
  description: string;
  backgroundImageUrl: string;
  width: number | null;
  height: number | null;
  mapStyle: string;
}

export interface WorldMapOverview {
  nodes: WorldMapNode[];
  edges: WorldMapEdge[];
  layers: WorldMapLayer[];
  spatialGaps: WorldSpatialGap[];
  /** 待确认提案（抽取的实体/关系/空间缺口）：地图页给确认/拒绝入口，不再堆死信 */
  pendingProposals: WorldProposal[];
  /** 最近变更记录 */
  changeLog: WorldMapChange[];
}

/** 一条待确认的世界观提案（world_change_proposals pending 行） */
export interface WorldProposal {
  id: number;
  chapterId: number | null;
  proposalType: string;
  payload: any;
  confidence: number;
  status: string;
  createdAt: string;
  /** 给人看的一行摘要（实体名/关系/缺口地点） */
  summary: string;
}

export function summarizeWorldProposal(raw: any): WorldProposal {
  const payload = raw?.payload ?? {};
  const parts: string[] = [];
  if (Array.isArray(payload?.entities)) {
    for (const e of payload.entities) {
      if (e?.name) parts.push(`${e.name}${e?.type ? `（${e.type}）` : ''}`);
    }
  }
  if (Array.isArray(payload?.relationships)) {
    for (const r of payload.relationships) {
      if (r?.source && r?.target) parts.push(`${r.source} → ${r.target}${r?.predicate ? `（${r.predicate}）` : ''}`);
    }
  }
  if (Array.isArray(payload?.gaps)) {
    for (const g of payload.gaps) {
      if (g?.name) parts.push(`${g.name}（空间关系缺口）`);
    }
  }
  if (payload?.name) parts.push(String(payload.name));
  return {
    id: Number(raw?.id ?? 0),
    chapterId: raw?.chapter_id ?? raw?.chapterId ?? null,
    proposalType: String(raw?.proposal_type ?? raw?.proposalType ?? ''),
    payload,
    confidence: Number(raw?.confidence ?? 0),
    status: String(raw?.status ?? 'pending'),
    createdAt: String(raw?.created_at ?? raw?.createdAt ?? ''),
    summary: parts.length > 0 ? parts.join('、') : '（无摘要）',
  };
}

/* ===== 设定完整度检查（批5）=====
 * 后端一处算分（setting_completeness.py），口径随数据下发、界面明示，
 * 前端不另算一份免得两边对不上。每条问题带 fix 落点，点「去修」直达定位。 */
export interface SettingCompletenessFix {
  type: 'map' | 'timeline' | 'graph' | 'outline_tab' | 'foreshadow' | 'aspect_create';
  label: string;
  entity_id?: number;
  event_id?: number;
  foreshadow_id?: number;
  aspect_key?: string;
  tab?: string;
  keyword?: string;
  name?: string;
  description?: string;
  status?: string;
  importance?: string;
}

export interface SettingCompletenessIssue {
  kind: string;
  id: number | string;
  name: string;
  detail: string;
  fix: SettingCompletenessFix;
}

export interface SettingCompletenessDomain {
  key: string;
  label: string;
  score: number;
  total: number;
  ok: number;
  formula: string;
  summary: string;
  emptyHint: string;
  applicable: boolean;
  issues: SettingCompletenessIssue[];
  issueCount: number;
}

export interface SettingCompleteness {
  novelId: string;
  title: string;
  overallScore: number;
  formula: string;
  domains: SettingCompletenessDomain[];
  issueTotal: number;
  counts: Record<string, number>;
}

/* ===== 章节版本与发布（T-261）=====
 * 后端字段一律 snake_case（client.ts 只解包信封，不做键名转换），
 * 本层统一映射成 camelCase —— 界面层不再碰下划线字段。
 */

/** 章节发布状态：publishedVersion 为 0 表示从未发布（编辑页据此决定是否显示徽标） */
export interface ChapterPublishState {
  publishedAt: string;
  publishedVersion: number;
}

/** 版本摘要（列表项，不含正文：一版正文可能上万字） */
/* ===== 章节回收站（B-01：删章进 recycle_bin，此前前端无恢复入口）===== */

/** 已删除章节一条（不含正文；标题/字数由后端从原始数据摘要） */
export interface RecycleChapterItem {
  id: string;
  chapterId: string;
  title: string;
  chapterNumber: number | null;
  wordCount: number | null;
  deletedAt: string;
}

export interface ChapterVersionSummary {
  version: number;
  createdAt: string;
  wordCount: number;
  source: string;
  published: boolean;
}

/** 单版详情（含正文全文） */
export interface ChapterVersionDetail extends ChapterVersionSummary {
  content: string;
  publishedAt: string;
  revisionId: string;
}

/** 发布结果：publishedVersion 就是徽标要显示的版本号 */
export interface ChapterPublishResult {
  version: number;
  publishedVersion: number;
  publishedAt: string;
}

export interface FanqieBinding {
  novelId?: string;
  platform?: string;
  bookId?: string;
  bookName?: string;
  authorName?: string;
  authorUrl?: string;
  createChapterUrl?: string;
  boundAt?: string;
  bound?: boolean;
}

export interface FanqieDraftPreview {
  title: string;
  content: string;
  wordCount: number;
  paragraphsCount: number;
  isStandard: boolean;
  advice: string;
  binding?: FanqieBinding | null;
}

const toVersionSummary = (raw: any): ChapterVersionSummary => ({
  version: Number(raw?.version ?? 0),
  createdAt: String(raw?.created_at ?? ''),
  wordCount: Number(raw?.word_count ?? 0),
  source: String(raw?.source ?? ''),
  published: Boolean(raw?.published),
});

export const novelApi = {
  // 小说 CRUD
  list: (params?: { page?: number; pageSize?: number; status?: string }, config?: AxiosRequestConfig) =>
    client.get<any, PaginatedResponse<Novel>>('/novel/list', { params, ...config }),
  
  get: (id: string) =>
    client.get<any, ApiResponse<NovelDetail>>(`/novel/${id}`),
  
  create: (data: Partial<Novel> & { _mode?: string }) => {
    const mode = (data as any)._mode;
    const payload = { ...data } as any;
    delete payload._mode;
    const qs = mode ? `?mode=${encodeURIComponent(mode)}` : '';
    return client.post<any, ApiResponse<Novel>>(`/novel/create${qs}`, payload);
  },

  // 孵化项目落地为正式作品（携带世界观/金手指/人设/大纲/创作规范/来源资料）
  fromIncubation: (data: FromIncubationPayload) =>
    client.post<any, ApiResponse<Novel & { incubation_summary?: Record<string, unknown> }>>(
      '/novel/from-incubation',
      data
    ),
  
  update: (id: string, data: Partial<Novel>) =>
    client.put<any, ApiResponse<Novel>>(`/novel/${id}`, data),
  
  delete: (id: string) =>
    client.delete<any, ApiResponse<void>>(`/novel/${id}`),

  /** 上传作品封面：后端校验图片格式与 2 MB 大小并持久化 cover_url。 */
  uploadCover: (id: string, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return client.post<any, ApiResponse<{ coverUrl: string; filename: string }>>(
      `/novel/${encodeURIComponent(id)}/upload-cover`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
  },

  /** 一键生成本地极简离线封面（纯离线，零网络与零模型依赖） */
  generateLocalCover: (id: string) =>
    client.post<any, ApiResponse<{ coverUrl: string; filename: string }>>(
      `/novel/${encodeURIComponent(id)}/generate-local-cover`
    ),

  // 批量删除
  batchDelete: (novelIds: string[]) =>
    client.post<any, ApiResponse<{ deleted_count: number; deleted_ids: string[] }>>(
      '/novel/batch-delete',
      { novel_ids: novelIds }
    ),

  // 章节 CRUD
  listChapters: (novelId: string) =>
    client.get<any, Chapter[]>(`/novel/${novelId}/chapters`),
  
  getChapter: (novelId: string, chapterId: string) =>
    client.get<any, ApiResponse<Chapter>>(`/novel/${novelId}/chapters/${chapterId}`),
  
  createChapter: (novelId: string, data: Partial<Chapter>) =>
    client.post<any, ApiResponse<Chapter>>(`/novel/${novelId}/chapters`, data),
  
  updateChapter: (novelId: string, chapterId: string, data: Partial<Chapter>) =>
    client.put<any, ApiResponse<Chapter>>(`/novel/${novelId}/chapters/${chapterId}`, data),
  
  deleteChapter: (novelId: string, chapterId: string) =>
    client.delete<any, ApiResponse<void>>(`/novel/${novelId}/chapters/${chapterId}`),

  /** 批量重排：一次请求单事务写完 1..N（拖拽/删章/恢复后连续编号） */
  reorderChapters: async (novelId: string, chapterIds: string[]): Promise<void> => {
    const resp: any = await client.post(`/novel/${novelId}/chapters/reorder`, {
      chapter_ids: chapterIds,
    });
    if (resp?.code !== undefined && resp.code !== 0) {
      throw new Error(resp?.message || '章节顺序保存失败');
    }
  },

  // ===== 章节回收站：列表 / 恢复 / 彻底删除 / 清空 =====
  // 失败一律抛错让界面明示，不塌成「回收站是空的」。

  listRecycleChapters: async (novelId: string): Promise<RecycleChapterItem[]> => {
    const resp: any = await client.get(`/novel/${novelId}/recycle/list`);
    const data: any = unwrapData<any>(resp);
    const items: any = data?.items;
    if (!Array.isArray(items)) throw new Error('回收站列表读取失败');
    return items
      .filter((it: any) => String(it?.item_type ?? 'chapter') === 'chapter')
      .map((it: any) => ({
        id: String(it.id),
        chapterId: String(it.chapter_id ?? ''),
        title: String(it.title ?? ''),
        chapterNumber: it.chapter_number == null ? null : Number(it.chapter_number),
        wordCount: it.word_count == null ? null : Number(it.word_count),
        deletedAt: String(it.deleted_at ?? ''),
      }));
  },

  restoreRecycleChapter: async (novelId: string, itemId: string): Promise<void> => {
    const resp: any = await client.post(`/novel/${novelId}/recycle/restore/${itemId}`);
    if (resp?.code !== undefined && resp.code !== 0) {
      throw new Error(resp?.message || '恢复失败');
    }
  },

  deleteRecycleChapter: async (novelId: string, itemId: string): Promise<void> => {
    const resp: any = await client.delete(`/novel/${novelId}/recycle/${itemId}`);
    if (resp?.code !== undefined && resp.code !== 0) {
      throw new Error(resp?.message || '彻底删除失败');
    }
  },

  emptyRecycleChapters: async (novelId: string): Promise<number> => {
    const resp: any = await client.delete(`/novel/${novelId}/recycle/empty`);
    if (resp?.code !== undefined && resp.code !== 0) {
      throw new Error(resp?.message || '清空回收站失败');
    }
    return Number(unwrapData<any>(resp)?.deleted_count ?? 0);
  },

  // ===== 章节版本与发布（T-261）=====

  /** 章节发布状态：读章节自身记录的 published_at / published_version（唯一真相） */
  getChapterPublishState: async (novelId: string, chapterId: string): Promise<ChapterPublishState> => {
    const resp: any = await client.get(`/novel/${novelId}/chapters/${chapterId}`);
    const data: any = unwrapData<any>(resp) ?? {};
    return {
      publishedAt: String(data.published_at ?? ''),
      publishedVersion: Number(data.published_version ?? 0),
    };
  },

  /** 版本列表（按 version 倒序，不含正文） */
  listChapterVersions: async (novelId: string, chapterId: string): Promise<ChapterVersionSummary[]> => {
    const resp: any = await client.get(`/novel/${novelId}/chapters/${chapterId}/versions`);
    const rows: any = unwrapData<any[]>(resp);
    // 拿到的不是数组 = 这次没读通，不能塌成「一版都没有」——抛出去让界面说「读不到」
    if (!Array.isArray(rows)) throw new Error('unexpected versions payload');
    return rows.map(toVersionSummary);
  },

  /** 单版详情（含正文） */
  getChapterVersion: async (
    novelId: string,
    chapterId: string,
    version: number,
  ): Promise<ChapterVersionDetail> => {
    const resp: any = await client.get(`/novel/${novelId}/chapters/${chapterId}/versions/${version}`);
    const data: any = unwrapData<any>(resp);
    if (!data || typeof data !== 'object') throw new Error('unexpected version payload');
    return {
      ...toVersionSummary(data),
      content: String(data.content ?? ''),
      publishedAt: String(data.published_at ?? ''),
      revisionId: String(data.revision_id ?? ''),
    };
  },

  /** 发布某版；省略 version 时后端发布最新一版 */
  publishChapter: async (
    novelId: string,
    chapterId: string,
    version?: number,
  ): Promise<ChapterPublishResult> => {
    const resp: any = await client.post(
      `/novel/${novelId}/chapters/${chapterId}/publish`,
      version ? { version } : {},
    );
    const data: any = unwrapData<any>(resp) ?? {};
    const published = Number(data.published_version ?? data.version ?? version ?? 0);
    return {
      version: Number(data.version ?? version ?? 0),
      publishedVersion: published,
      publishedAt: String(data.published_at ?? ''),
    };
  },

  /** 手动创建章节快照 */
  createSnapshot: async (
    novelId: string,
    chapterId: string,
    note?: string,
    content?: string,
  ): Promise<{ version: number }> => {
    const resp: any = await client.post(`/novel/${novelId}/chapters/${chapterId}/snapshots`, {
      note: note || '',
      content,
    });
    const data = unwrapData<any>(resp);
    return { version: Number(data?.version ?? 0) };
  },

  /** 回滚至指定版本 */
  rollbackVersion: async (
    novelId: string,
    chapterId: string,
    version: number,
  ): Promise<{ version: number; content: string; wordCount: number }> => {
    const resp: any = await client.post(`/novel/${novelId}/chapters/${chapterId}/rollback`, {
      version,
    });
    const data = unwrapData<any>(resp);
    return {
      version: Number(data?.version ?? 0),
      content: String(data?.content ?? ''),
      wordCount: Number(data?.wordCount ?? 0),
    };
  },

  // 文件导入（后端解析章节，支持 .txt / .md / .docx）
  importFile: (
    novelId: string,
    file: File,
    options?: {
      encoding?: string;
      autoChapter?: boolean;
      onUploadProgress?: (progressEvent: any) => void;
    }
  ) => {
    const formData = new FormData();
    formData.append('file', file);
    const params = new URLSearchParams();
    if (options?.encoding) params.set('encoding', options.encoding);
    params.set('auto_chapter', String(options?.autoChapter ?? true));
    const qs = params.toString();
    return client.post<any, ApiResponse<{
      novel_id: string;
      title: string;
      chapter_count: number;
      total_words: number;
      chapters: { id: string; title: string; word_count: number }[];
    }>>(`/novel/${novelId}/import-file${qs ? `?${qs}` : ''}`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: options?.onUploadProgress,
    });
  },

  // 从文件直接创建新小说 + 自动分章（一步到位，支持 .txt / .md / .docx）
  createFromFile: (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return client.post<any, ApiResponse<{
      novel_id: string;
      title: string;
      description: string;
      chapter_count: number;
      total_words: number;
      chapters: { id: string; title: string; word_count: number }[];
    }>>('/novel/create-from-file', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },

  // 获取小说全部章节完整正文（核心工具自动检测用）
  getFullContent: (novelId: string, maxChars?: number) =>
    client.get<any, ApiResponse<{
      novel_id: string;
      novel_title: string;
      full_text: string;
      chapters: Array<{ id: string; title: string; chapter_number: number; word_count: number; content: string }>;
      total_chars: number;
      chapter_count: number;
      truncated: boolean;
      max_chars: number;
    }>>(`/novel/${novelId}/full-content`, { params: maxChars ? { max_chars: maxChars } : undefined }),

  // 章节摘要：AI 生成单章摘要
  generateChapterSummary: (novelId: string, chapterId: string) =>
    client.post<any, ApiResponse<{ chapter_id: string; title: string; summary: string }>>(
      `/novel/${novelId}/chapters/${chapterId}/generate-summary`
    ),

  // 章节摘要：批量生成所有章节摘要
  batchGenerateSummaries: (novelId: string) =>
    client.post<any, ApiResponse<{
      novel_id: string;
      total: number;
      generated: number;
      skipped: number;
      summaries: Array<{ chapter_id: string; title: string; summary: string; status: string; progress: string }>;
    }>>(`/novel/${novelId}/chapters/batch-summary`),

  // 章节摘要：手动更新摘要
  updateChapterSummary: (novelId: string, chapterId: string, summary: string) =>
    client.put<any, ApiResponse<{ chapter_id: string; summary: string }>>(
      `/novel/${novelId}/chapters/${chapterId}/summary`,
      summary,
      { headers: { 'Content-Type': 'text/plain' } }
    ),

  // 摘要管线：异步触发批量章节摘要生成（Celery 异步任务）
  triggerSummaryPipeline: (novelId: string, params?: {
    chapter_ids?: string[];
    force_regenerate?: boolean;
    model?: string;
    provider?: string;
  }) =>
    client.post<any, ApiResponse<{
      task_id: string;
      novel_id: string;
      mode: string;
      status_query_url: string;
    }>>(`/novel/${novelId}/summary-pipeline`, params || {}),

  // 摘要管线：查询任务进度
  getSummaryPipelineStatus: (taskId: string) =>
    client.get<any, ApiResponse<{
      task_id: string;
      status: string;
      current?: number;
      total?: number;
      current_chapter_title?: string;
      completed_chapters?: Array<{ chapter_id: string; title: string; summary: string }>;
      errors?: Array<{ chapter_id: string; title: string; error: string }>;
      elapsed_seconds?: number;
      novel_id?: string;
      processed?: number;
      skipped?: number;
      succeeded?: number;
      failed?: number;
      error?: string;
    }>>(`/novel/summary-status/${taskId}`),

  // ===== 学习引擎 =====

  /** 学习结果类型 */
  LearningResults: {} as {
    foreshadowings: Array<{
      id: string; novel_id: string; title: string; description: string;
      category: string; plant_chapter: string; resolve_chapter: string; status: string;
    }>;
    character_relations: Array<{
      id: string; novel_id: string; source_character: string; target_character: string;
      relation_type: string; description: string;
    }>;
    learning_cards: Array<{
      id: string; novel_id: string; card_type: string; title: string; content: string;
      chapter_range: string; created_at: string;
    }>;
    gepa_skills: Array<{
      id: string; name: string; description: string;
      confidence: number; success_rate: number; usage_count: number;
    }>;
  },

  /** 触发学习流水线：对小说执行战略拆书分析 */
  learnPipeline: (novelId: string, params?: {
    paywall_chapter?: number;
    trace_keywords?: string[];
    max_sample_chapters?: number;
  }) =>
    client.post<any, ApiResponse<{
      success: boolean;
      msg: string;
      foreshadowings_found?: number;
      relations_found?: number;
      chapters_analyzed?: number;
      total_chapters?: number;
      elapsed_seconds?: number;
    }>>(`/novel/${novelId}/learn-pipeline`, params || {}),

  /** 获取学习引擎分析结果 */
  getLearningResults: (novelId: string) =>
    client.get<any, { code: number; data: {
      foreshadowings: any[];
      character_relations: any[];
      learning_cards: any[];
      gepa_skills: any[];
    } }>(`/novel/${novelId}/learning-results`),

  // ===== 番茄小说绑定与发布助手 =====
  getFanqieBinding: (novelId: string) =>
    client.get<any, ApiResponse<FanqieBinding>>(`/novel/${encodeURIComponent(novelId)}/binding/fanqie`).then(unwrapData),

  bindFanqieBook: (novelId: string, payload: { book_id: string; book_name?: string; author_name?: string }) =>
    client.post<any, ApiResponse<FanqieBinding>>(`/novel/${encodeURIComponent(novelId)}/binding/fanqie`, payload).then(unwrapData),

  unbindFanqieBook: (novelId: string) =>
    client.delete<any, ApiResponse<{ unbound: boolean }>>(`/novel/${encodeURIComponent(novelId)}/binding/fanqie`).then(unwrapData),

  previewFanqieDraft: (novelId: string, chapterId: string) =>
    client.get<any, ApiResponse<FanqieDraftPreview>>(`/novel/${encodeURIComponent(novelId)}/chapters/${encodeURIComponent(chapterId)}/fanqie/preview`).then(unwrapData),

  // ===== 正文排版与多端投稿导出（T-030 / I.1 & I.2）=====
  /**
   * 导出正文排版稿件（支持 Word / TXT / Markdown / EPUB，以及番茄、起点、七猫投稿专用格式）
   */
  exportManuscript: (payload: {
    novelId: string;
    format: 'docx' | 'txt' | 'md' | 'epub';
    platform?: 'fanqie' | 'qidian' | 'qimao';
    includeToc?: boolean;
    includeSynopsis?: boolean;
    pageBreak?: boolean;
    chapterIds?: number[];
    typesettingPreset?: string;
    editorialMode?: 'clean' | 'annotated';
  }) =>
    client.post<any, ApiResponse<{
      record_id: string;
      filename: string;
      filepath: string;
      file_size: number;
      format: string;
      total_chapters: number;
      total_words: number;
      novel_title: string;
      download_url: string;
    }>>('/book/export-manuscript', {
      novel_id: payload.novelId,
      format: payload.format,
      platform: payload.platform,
      typesetting_preset: payload.typesettingPreset || 'classic',
      editorial_mode: payload.editorialMode || 'clean',
      include_toc: payload.includeToc ?? true,
      include_synopsis: payload.includeSynopsis ?? true,
      page_break: payload.pageBreak ?? true,
      chapter_ids: payload.chapterIds,
    }),

  /** 生成全维度容灾热快照归档包 (.lzhbook) */
  createSnapshotArchive: (novelId: string) =>
    client.post<any, ApiResponse<{
      record_id: string;
      filename: string;
      filepath: string;
      file_size: number;
      sha256: string;
      stats: Record<string, number>;
      novel_title: string;
      download_url: string;
    }>>(`/book/novels/${novelId}/archive`),

  /** 查询实体在全书各章节中的反向出场索引（章节、次数与语境摘录） */
  getEntityBacklinks: async (
    novelId: string,
    keyword: string,
    limit = 30,
  ): Promise<{
    keyword: string;
    totalChapters: number;
    totalMentions: number;
    items: Array<{
      chapterId: string;
      chapterNumber: number;
      title: string;
      count: number;
      snippets: string[];
    }>;
  }> => {
    const resp: any = await client.get(`/novel/${novelId}/entity-backlinks`, {
      params: { keyword, limit },
    });
    const data: any = unwrapData<any>(resp) ?? {};
    const rawItems = Array.isArray(data.items) ? data.items : [];
    return {
      keyword: String(data.keyword ?? keyword),
      totalChapters: Number(data.totalChapters ?? data.total_chapters ?? 0),
      totalMentions: Number(data.totalMentions ?? data.total_mentions ?? 0),
      items: rawItems.map((it: any) => ({
        chapterId: String(it?.chapterId ?? it?.chapter_id ?? ''),
        chapterNumber: Number(it?.chapterNumber ?? it?.chapter_number ?? 0),
        title: String(it?.title ?? ''),
        count: Number(it?.count ?? 0),
        snippets: Array.isArray(it?.snippets) ? it.snippets.map(String) : [],
      })),
    };
  },

  /** 获取架空历法与故事时间线事件 */
  listTimelineEvents: async (novelId: string): Promise<Array<{
    id: number;
    novelId: string;
    title: string;
    era: string;
    timeLabel: string;
    description: string;
    linkedEntities: string[];
    sortOrder: number;
    autoExtracted: boolean;
    isTurningPoint: boolean;
    /** 挂轴上/轴下，''=自动交错 */
    side: string;
    /** 故事年份（年单位刻度），未填为 null */
    storyYear: number | null;
  }>> => {
    const resp: any = await client.get(`/novel/${novelId}/timeline-events`);
    const rows = unwrapData<any[]>(resp);
    if (!Array.isArray(rows)) return [];
    return rows.map((r: any) => ({
      id: Number(r?.id ?? 0),
      novelId: String(r?.novelId ?? r?.novel_id ?? novelId),
      title: String(r?.title ?? ''),
      era: String(r?.era ?? ''),
      timeLabel: String(r?.timeLabel ?? r?.time_label ?? ''),
      description: String(r?.description ?? ''),
      linkedEntities: Array.isArray(r?.linkedEntities ?? r?.linked_entities)
        ? (r.linkedEntities ?? r.linked_entities).map(String)
        : [],
      sortOrder: Number(r?.sortOrder ?? r?.sort_order ?? 0),
      autoExtracted: Boolean(r?.autoExtracted ?? r?.auto_extracted),
      isTurningPoint: Boolean(r?.isTurningPoint ?? r?.is_turning_point),
      side: String(r?.side ?? ''),
      storyYear: r?.storyYear ?? r?.story_year ?? null,
      causedBy: String(r?.causedBy ?? r?.caused_by ?? ''),
    }));
  },

  createTimelineEvent: async (
    novelId: string,
    payload: {
      title: string;
      era?: string;
      timeLabel?: string;
      description?: string;
      linkedEntities?: string[];
      sortOrder?: number;
      isTurningPoint?: boolean;
      side?: string;
      storyYear?: number | null;
      causedBy?: string;
    },
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/timeline-events`, {
      title: payload.title,
      era: payload.era ?? '',
      time_label: payload.timeLabel ?? '',
      description: payload.description ?? '',
      linked_entities: payload.linkedEntities ?? [],
      sort_order: payload.sortOrder,
      is_turning_point: payload.isTurningPoint ?? false,
      side: payload.side ?? '',
      story_year: payload.storyYear ?? null,
      caused_by: payload.causedBy ?? '',
    });
    return unwrapData<any>(resp);
  },

  updateTimelineEvent: async (
    novelId: string,
    eventId: number,
    payload: {
      title?: string;
      era?: string;
      timeLabel?: string;
      description?: string;
      linkedEntities?: string[];
      sortOrder?: number;
      isTurningPoint?: boolean;
      side?: string;
      storyYear?: number | null;
      causedBy?: string;
    },
  ) => {
    const resp: any = await client.put(`/novel/${novelId}/timeline-events/${eventId}`, {
      title: payload.title,
      era: payload.era,
      time_label: payload.timeLabel,
      description: payload.description,
      linked_entities: payload.linkedEntities,
      sort_order: payload.sortOrder,
      is_turning_point: payload.isTurningPoint,
      side: payload.side,
      story_year: payload.storyYear,
      caused_by: payload.causedBy,
    });
    return unwrapData<any>(resp);
  },

  deleteTimelineEvent: async (novelId: string, eventId: number) => {
    const resp: any = await client.delete(`/novel/${novelId}/timeline-events/${eventId}`);
    return unwrapData<any>(resp);
  },

  /** 分支列表（主线/暗线…，空分支也留住） */
  listTimelineBranches: async (novelId: string): Promise<string[]> => {
    const resp: any = await client.get(`/novel/${novelId}/timeline-branches`);
    const data: any = unwrapData<any>(resp) ?? {};
    return Array.isArray(data.branches) ? data.branches.map(String) : ['主线'];
  },

  createTimelineBranch: async (novelId: string, name: string) => {
    const resp: any = await client.post(`/novel/${novelId}/timeline-branches`, { name });
    return unwrapData<any>(resp);
  },

  deleteTimelineBranch: async (novelId: string, name: string) => {
    const resp: any = await client.delete(
      `/novel/${novelId}/timeline-branches/${encodeURIComponent(name)}`,
    );
    return unwrapData<any>(resp);
  },

  /** 伏笔埋收（伏笔表 + 故事账合并，未收明示） */
  listTimelineForeshadows: async (novelId: string): Promise<Array<{
    id: string;
    title: string;
    description: string;
    plantChapter: number | null;
    resolveChapter: number | null;
    resolved: boolean;
    status: string;
  }>> => {
    const resp: any = await client.get(`/novel/${novelId}/timeline-foreshadows`);
    const data: any = unwrapData<any>(resp) ?? {};
    const items = Array.isArray(data.items) ? data.items : [];
    return items.map((it: any) => ({
      id: String(it?.id ?? ''),
      title: String(it?.title ?? ''),
      description: String(it?.description ?? ''),
      plantChapter: it?.plant_chapter ?? it?.plantChapter ?? null,
      resolveChapter: it?.resolve_chapter ?? it?.resolveChapter ?? null,
      resolved: Boolean(it?.resolved),
      status: String(it?.status ?? ''),
    }));
  },

  /** 创作侧世界观地图概览（地点节点 + 空间关系 + 图层 + 空间连续性缺口，完整透传） */
  getWorldMapOverview: async (novelId: string): Promise<WorldMapOverview> => {
    const resp: any = await client.get(`/novel/${novelId}/world-map-overview`);
    const data: any = unwrapData<any>(resp) ?? {};
    const rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
    // 后端 get_world_map 的关系字段叫 links，端点层可能改名 edges —— 两边都认
    const rawEdges = Array.isArray(data.edges)
      ? data.edges
      : Array.isArray(data.links)
        ? data.links
        : [];
    const rawLayers = Array.isArray(data.layers) ? data.layers : [];
    const rawGaps = Array.isArray(data.spatialGaps ?? data.spatial_gaps)
      ? (data.spatialGaps ?? data.spatial_gaps)
      : [];
    const nodeIdOf = (v: any): string => {
      if (v === null || v === undefined || v === '') return '';
      // 裸数字 id 归一成后端同款 entity:N，才能和关系端点对上
      return typeof v === 'number' || /^\d+$/.test(String(v)) ? `entity:${v}` : String(v);
    };
    const numOrNull = (v: any): number | null => {
      const n = Number(v);
      return v === null || v === undefined || v === '' || !Number.isFinite(n) ? null : n;
    };
    const rawProposals = Array.isArray(data.pendingProposals ?? data.pending_proposals)
      ? (data.pendingProposals ?? data.pending_proposals)
      : [];
    const rawChanges = Array.isArray(data.changeLog ?? data.change_log)
      ? (data.changeLog ?? data.change_log)
      : [];
    return {
      pendingProposals: rawProposals.map(summarizeWorldProposal),
      changeLog: rawChanges.map((c: any) => ({
        id: Number(c?.id ?? 0),
        entityId: numOrNull(c?.entity_id ?? c?.entityId),
        action: String(c?.action ?? ''),
        summary: String(c?.summary ?? ''),
        createdAt: String(c?.created_at ?? c?.createdAt ?? ''),
      })),
      nodes: rawNodes.map((n: any) => {
        const summary = String(n?.summary ?? '');
        const px = numOrNull(n?.position?.x ?? n?.map_x ?? n?.x);
        const py = numOrNull(n?.position?.y ?? n?.map_y ?? n?.y);
        const entityId = numOrNull(n?.entity_id ?? n?.entityId);
        return {
          id: nodeIdOf(n?.id) || (entityId !== null ? `entity:${entityId}` : ''),
          entityId,
          name: String(n?.name ?? n?.label ?? n?.canonical_name ?? ''),
          entityType: String(n?.entityType ?? n?.entity_type ?? n?.type ?? 'location'),
          description: summary || String(n?.description ?? ''),
          summary,
          importance: numOrNull(n?.importance) ?? 3,
          mapLayerId: n?.map_layer_id ?? n?.mapLayerId ?? n?.layer_id ?? n?.layerId ?? null,
          position: px !== null && py !== null ? { x: px, y: py } : null,
          locationType: String(n?.location_type ?? n?.locationType ?? '其他'),
          parentId: numOrNull(n?.parent_id ?? n?.parentId),
          chapters: Array.isArray(n?.chapters)
            ? n.chapters.map((c: any) => Number(c)).filter((c: number) => c > 0)
            : [],
          characters: Array.isArray(n?.characters)
            ? n.characters.map((c: any) => ({
                name: String(c?.name ?? ''),
                relation: String(c?.relation ?? ''),
              })).filter((c: any) => c.name)
            : [],
          events: Array.isArray(n?.events)
            ? n.events.map((e: any) => ({
                id: Number(e?.id ?? 0),
                title: String(e?.title ?? ''),
                chapterNo: numOrNull(e?.chapter_no ?? e?.chapterNo),
              }))
            : [],
        };
      }),
      edges: rawEdges
        .map((e: any, i: number) => ({
          id: String(e?.id ?? `edge:${i}`),
          source: nodeIdOf(e?.source ?? e?.source_id ?? e?.sourceId),
          target: nodeIdOf(e?.target ?? e?.target_id ?? e?.targetId),
          predicate: String(e?.predicate ?? e?.relation_type ?? e?.type ?? ''),
          label: String(e?.label ?? ''),
          weight: numOrNull(e?.weight) ?? 1,
          description: String(e?.description ?? ''),
        }))
        .filter((e: WorldMapEdge) => e.source && e.target),
      layers: rawLayers.map((l: any) => ({
        id: l?.id ?? '',
        name: String(l?.name ?? ''),
        description: String(l?.description ?? ''),
        backgroundImageUrl: String(l?.background_image_url ?? l?.backgroundImageUrl ?? ''),
        width: numOrNull(l?.width),
        height: numOrNull(l?.height),
        mapStyle: String(l?.map_style ?? l?.mapStyle ?? 'grid'),
      })),
      // 后端缺口字段是 name/reason/gap_type（此前前端只认 title/message，
      // 提醒条渲染成空白橙条）——这里完整映射，空白条不再出现
      spatialGaps: rawGaps
        .map((g: any) => ({
          entityId: numOrNull(g?.entity_id ?? g?.entityId),
          name: String(g?.name ?? g?.title ?? ''),
          gapType: String(g?.gap_type ?? g?.gapType ?? ''),
          reason: String(g?.reason ?? g?.message ?? g?.description ?? ''),
        }))
        .filter((g: WorldSpatialGap) => g.name || g.reason),
    };
  },

  /** 设定完整度检查（批5）：六方面完成度 + 逐项问题清单 */
  getSettingCompleteness: async (novelId: string): Promise<SettingCompleteness> => {
    const resp: any = await client.get(`/novel/${novelId}/setting-completeness`);
    const data: any = unwrapData<any>(resp) ?? {};
    return {
      novelId: String(data.novel_id ?? novelId),
      title: String(data.title ?? ''),
      overallScore: Number(data.overall_score ?? 0),
      formula: String(data.formula ?? ''),
      issueTotal: Number(data.issue_total ?? 0),
      counts: (data.counts ?? {}) as Record<string, number>,
      domains: (Array.isArray(data.domains) ? data.domains : []).map((d: any) => ({
        key: String(d?.key ?? ''),
        label: String(d?.label ?? ''),
        score: Number(d?.score ?? 0),
        total: Number(d?.total ?? 0),
        ok: Number(d?.ok ?? 0),
        formula: String(d?.formula ?? ''),
        summary: String(d?.summary ?? ''),
        emptyHint: String(d?.empty_hint ?? ''),
        applicable: d?.applicable !== false,
        issueCount: Number(d?.issue_count ?? (Array.isArray(d?.issues) ? d.issues.length : 0)),
        issues: (Array.isArray(d?.issues) ? d.issues : []).map((i: any) => ({
          kind: String(i?.kind ?? ''),
          id: i?.id ?? '',
          name: String(i?.name ?? ''),
          detail: String(i?.detail ?? ''),
          fix: (i?.fix ?? { type: 'outline_tab', label: '去修' }) as SettingCompletenessFix,
        })),
      })),
    };
  },

  /** 导出设定书（离线 Wiki .html，汇编全部设定真源）；返回 Blob 由界面触发下载 */
  exportSettingBookWiki: async (novelId: string): Promise<Blob> => {
    const resp: any = await client.get(`/novel/${novelId}/export-wiki`, {
      responseType: 'blob',
    });
    const blob = resp instanceof Blob ? resp : resp?.data;
    if (!(blob instanceof Blob) || blob.size === 0) {
      throw new Error('设定书导出没有生成文件，请稍后再试');
    }
    return blob;
  },

  /** 待确认提案列表（地图页确认入口） */
  listWorldProposals: async (novelId: string): Promise<WorldProposal[]> => {
    const resp: any = await client.get(`/novel/${novelId}/world-proposals`);
    const rows = unwrapData<any[]>(resp);
    return Array.isArray(rows) ? rows.map(summarizeWorldProposal) : [];
  },

  /** 确认一条提案：实体/关系真进图 */
  applyWorldProposal: async (novelId: string, proposalId: number) => {
    const resp: any = await client.post(`/novel/${novelId}/world-proposals/${proposalId}/apply`);
    return unwrapData<any>(resp);
  },

  /** 拒绝一条提案 */
  rejectWorldProposal: async (novelId: string, proposalId: number) => {
    const resp: any = await client.post(`/novel/${novelId}/world-proposals/${proposalId}/reject`);
    return unwrapData<any>(resp);
  },

  /** 三视图数据层·分档 1：本地零 token 粗扫候选人名/地名 + 深度精抽预算估算 */
  autoCompleteCoarseScan: async (
    novelId: string,
    opts?: { targetInputTokens?: number },
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/auto-complete/coarse-scan`, {
      target_input_tokens: opts?.targetInputTokens ?? 40000,
    });
    return unwrapData<any>(resp);
  },

  /** 三视图数据层·分档 2：模型分段精抽预览（必须 confirmSendText=true 显式授权，走 aiClient 300s 超时） */
  autoCompleteDeepExtract: async (
    novelId: string,
    params: {
      confirmSendText: boolean;
      targetInputTokens?: number;
      model?: string;
      provider?: string;
      maxConcurrency?: number;
      signal?: AbortSignal;
    },
  ) => {
    const resp: any = await aiClient.post(`/novel/${novelId}/auto-complete/deep-extract`, {
      confirm_send_text: params.confirmSendText,
      target_input_tokens: params.targetInputTokens ?? 40000,
      model: params.model,
      provider: params.provider,
      max_concurrency: params.maxConcurrency ?? 2,
    }, { signal: params.signal });
    return unwrapData<any>(resp);
  },

  /** 三视图数据层·分档 3：预览确认后单事务原子入库 */
  autoCompleteApply: async (
    novelId: string,
    params: {
      previewId?: string;
      selections?: Record<string, number[]>;
      payload?: Record<string, any[]>;
    },
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/auto-complete/apply`, {
      preview_id: params.previewId,
      selections: params.selections,
      payload: params.payload,
    });
    return unwrapData<any>(resp);
  },

  /** 批量确认/拒绝提案 */
  batchWorldProposals: async (novelId: string, ids: number[], action: 'apply' | 'reject') => {
    const resp: any = await client.post(`/novel/${novelId}/world-proposals/batch`, { ids, action });
    return unwrapData<{ action: string; done: number; failed: number[] }>(resp);
  },

  /* ===== 地点清单（批3：清单先行，增删改/存位/AI 补全预览）===== */

  createWorldLocation: async (
    novelId: string,
    payload: { name: string; locationType?: string; parentId?: number | null; description?: string },
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/world-locations`, {
      name: payload.name,
      location_type: payload.locationType ?? '',
      parent_id: payload.parentId ?? null,
      description: payload.description ?? '',
    });
    return unwrapData<{ entity_id: number; name: string }>(resp);
  },

  updateWorldLocation: async (
    novelId: string,
    entityId: number,
    payload: {
      name?: string;
      locationType?: string;
      /** 传 null = 改成顶级；不传 = 不改父级 */
      parentId?: number | null;
      description?: string;
    },
  ) => {
    const body: Record<string, unknown> = {};
    if (payload.name !== undefined) body.name = payload.name;
    if (payload.locationType !== undefined) body.location_type = payload.locationType;
    if ('parentId' in payload) body.parent_id = payload.parentId ?? null;
    if (payload.description !== undefined) body.description = payload.description;
    const resp: any = await client.put(`/novel/${novelId}/world-locations/${entityId}`, body);
    return unwrapData<{ entity_id: number; name: string }>(resp);
  },

  deleteWorldLocation: async (novelId: string, entityId: number) => {
    const resp: any = await client.delete(`/novel/${novelId}/world-locations/${entityId}`);
    return unwrapData<{ entity_id: number; name: string; children_reparented: number }>(resp);
  },

  /** 保存图钉位置（拖动单个或重新布局批量），刷新还在 */
  saveWorldMapPositions: async (
    novelId: string,
    positions: Array<{ entityId: number; x: number; y: number }>,
  ) => {
    const resp: any = await client.put(`/novel/${novelId}/world-map-positions`, {
      positions: positions.map((p) => ({ entity_id: p.entityId, x: p.x, y: p.y })),
    });
    return unwrapData<{ saved: number }>(resp);
  },

  /** AI 补地点建议（耗模型一次，只建议不入库，预览确认后 batch 入库） */
  aiSuggestWorldLocations: async (novelId: string): Promise<WorldLocationSuggestion[]> => {
    const resp: any = await client.post(`/novel/${novelId}/world-locations/ai-suggest`);
    const data: any = unwrapData<any>(resp) ?? {};
    const rows = Array.isArray(data.suggestions) ? data.suggestions : [];
    return rows.map((r: any) => ({
      name: String(r?.name ?? ''),
      locationType: String(r?.location_type ?? r?.locationType ?? '其他'),
      parentName: String(r?.parent_name ?? r?.parentName ?? ''),
      description: String(r?.description ?? ''),
      reason: String(r?.reason ?? ''),
    })).filter((r: WorldLocationSuggestion) => r.name);
  },

  /** 批量确认入库（AI 预览确认；父级可按名称引用本批新地点） */
  batchCreateWorldLocations: async (
    novelId: string,
    items: Array<{
      name: string;
      locationType?: string;
      parentId?: number | null;
      parentName?: string;
      description?: string;
    }>,
    source: 'manual' | 'ai' = 'manual',
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/world-locations/batch`, {
      source,
      items: items.map((it) => ({
        name: it.name,
        location_type: it.locationType ?? '',
        parent_id: it.parentId ?? null,
        parent_name: it.parentName ?? '',
        description: it.description ?? '',
      })),
    });
    return unwrapData<{
      created: Array<{ entity_id: number; name: string }>;
      failed: Array<{ name: string; error: string }>;
    }>(resp);
  },
};
