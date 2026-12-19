/**
 * 小说 API 客户端
 * 使用统一的 HTTP 客户端和类型定义
 */
import client, { unwrapData } from './client';
import type { AxiosRequestConfig } from 'axios';
import type { ApiResponse, PaginatedResponse } from '../types/api';
import type { Novel, NovelDetail, Chapter, CreateNovelRequest, UpdateNovelRequest, CreateChapterRequest, UpdateChapterRequest } from '../types/models';
import type { FromIncubationPayload } from '../utils/incubationToNovel';

// Re-export types for backward compatibility
export type { Novel, NovelDetail, Chapter, CreateNovelRequest, UpdateNovelRequest, CreateChapterRequest, UpdateChapterRequest };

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
    },
  ) => {
    const resp: any = await client.post(`/novel/${novelId}/timeline-events`, {
      title: payload.title,
      era: payload.era ?? '',
      time_label: payload.timeLabel ?? '',
      description: payload.description ?? '',
      linked_entities: payload.linkedEntities ?? [],
      sort_order: payload.sortOrder,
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
    },
  ) => {
    const resp: any = await client.put(`/novel/${novelId}/timeline-events/${eventId}`, {
      title: payload.title,
      era: payload.era,
      time_label: payload.timeLabel,
      description: payload.description,
      linked_entities: payload.linkedEntities,
      sort_order: payload.sortOrder,
    });
    return unwrapData<any>(resp);
  },

  deleteTimelineEvent: async (novelId: string, eventId: number) => {
    const resp: any = await client.delete(`/novel/${novelId}/timeline-events/${eventId}`);
    return unwrapData<any>(resp);
  },

  /** 创作侧世界观地图概览（地点节点 + 空间连续性缺口） */
  getWorldMapOverview: async (novelId: string): Promise<{
    nodes: Array<{ id: number; name: string; entityType: string; description?: string }>;
    spatialGaps: Array<{ title?: string; message?: string; description?: string; severity?: string }>;
  }> => {
    const resp: any = await client.get(`/novel/${novelId}/world-map-overview`);
    const data: any = unwrapData<any>(resp) ?? {};
    const rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
    const rawGaps = Array.isArray(data.spatialGaps ?? data.spatial_gaps)
      ? (data.spatialGaps ?? data.spatial_gaps)
      : [];
    return {
      nodes: rawNodes.map((n: any) => ({
        id: Number(n?.id ?? 0),
        name: String(n?.name ?? n?.label ?? ''),
        entityType: String(n?.entityType ?? n?.entity_type ?? n?.type ?? 'location'),
        description: String(n?.description ?? ''),
      })),
      spatialGaps: rawGaps,
    };
  },
};
