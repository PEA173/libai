/**
 * 榜单数据 API 服务
 * 调用后端爬虫服务获取实时榜单数据
 * 
 * 重构说明：使用统一的 clientV1 替代独立 axios 实例
 * - 统一请求/响应拦截器
 * - 统一错误处理
 * - 统一 token 注入
 */

import { clientV1, aiClient } from '../api/client';

// 使用统一的 clientV1 (baseURL: /api/v1)
const api = clientV1;

// 严格直连后端实时平台抓取链路，不在前端内存缓存离线榜单

export interface Book {
  id: string;
  bookId?: string;  // 平台真实书籍ID（番茄等），用于跳转详情页
  rank: number;
  name: string;
  author: string;
  category: string;
  subCategory?: string;
  /** T-100：最后章节的独立字段；后端不给就是空（不再用 subCategory 顶） */
  lastChapter?: string;
  words: number;
  status: string;
  platform: string;
  heat: number;
  heatTrend: 'up' | 'down' | 'stable';
  /** 榜单涨跌幅度（后端 rank_pos_diff 列）；heatTrend 只是方向 */
  rankPosDiff?: number;
  /** T-100：平台不给周点击，后端恒为 null（未知），界面不展示 */
  weeklyClicks?: number | null;
  /** 平台热度口径标签（番茄=在读；多平台后各自不同，不做跨平台归一） */
  heatLabel?: string;
  /** 来源榜单元型（六平台后用于回溯与身份） */
  listKey?: string;
  collectionCount: number;
  rating: number;
  tags: string[];
  historyRanks?: number[];
  momentumScore?: number;
  momentumLabel?: string;
  description?: string;
  coverUrl?: string;
}

export interface PlatformInfo {
  id: string;
  name: string;
  rankTypes: string[];
}

export interface CategoryInfo {
  name: string;
  catId: number;
}

export interface FanqieCategoriesResponse {
  gender: string;
  categories: CategoryInfo[];
  total: number;
}

/**
 * 获取番茄小说分类列表
 * @param gender - 性别频道 male=男频 / female=女频
 */
export async function getCategories(gender: 'male' | 'female' = 'male'): Promise<FanqieCategoriesResponse> {
  return api.get('/ranking/fanqie/categories', {
    params: { gender },
  });
}

export interface RankingResponse {
  platform: string;
  rankType: string;
  books: Book[];
  total: number;
  /**
   * V27.0：这批数据到底新不新鲜，由后端判定（行内 updated_at 的最大值）。
   * 后端降级链的每一级都能返回 30 本，但只有"新鲜库"那一级是真·当天数据；
   * 不带这个字段时前端只能自己 new Date() 编一个"刚刚更新"。
   */
  isFresh?: boolean;
  /** 数据实际时间（ISO 字符串）；null = 后端也说不清，前端就不许显示"刚刚" */
  dataAsOf?: string | null;
  // ===== T-203 新鲜度契约（后端每条榜单响应都带） =====
  /** 后端出这次响应的时刻 */
  fetched_at?: string | null;
  /** 这批数据真正被采到的时间；null = 时间未知 */
  snapshot_at?: string | null;
  /** 数据来源：sqlite / live_crawl / json_fallback / db_fallback / empty */
  source?: string;
  /** 后端判定这批数据不可当新鲜数据用（过期 / 无快照 / 最近一次拉取失败） */
  stale?: boolean;
  /** no_snapshot / stale_snapshot / fetch_failed */
  stale_reason?: string | null;
  /** snapshot_at 距今秒数；null = 时间未知 */
  age_seconds?: number | null;
}

/**
 * 获取支持的平台列表
 */
export async function getPlatforms(): Promise<PlatformInfo[]> {
  return api.get('/ranking/platforms');
}

/**
 * 清除客户端榜单缓存（手动刷新时调用）
 */
export function clearRankingCache(): void {
  // 前端已禁用榜单缓存，保留空操作以兼容调用方
}

/**
 * 获取指定平台的榜单数据（带客户端缓存）
 * V10：支持 AbortSignal 用于竞态熔断
 * @param platform - 平台ID
 * @param rankType - 榜单类型（阅读榜/新书榜）
 * @param category - 分类名称，为空时返回跨分类全局排行
 * @param gender - 性别频道（male/female），为空时根据分类自动推导
 * @param signal - AbortSignal，用于取消请求（竞态熔断）
 */
export async function getRanking(
  platform: string,
  rankType: string,
  category?: string,
  gender?: string,
  signal?: AbortSignal,
  limit?: number,
  offset?: number,
): Promise<RankingResponse> {
  return api.get(`/ranking/${platform}`, {
    params: { rank_type: rankType, category, gender, limit: limit || 30, offset: offset || 0 },
    signal,
  });
}

/**
 * 获取所有平台的榜单数据
 */
export async function getAllRankings(): Promise<Record<string, RankingResponse>> {
  return api.get('/ranking/');
}

/**
 * 转换后端书籍数据为前端格式
 */
/**
 * 转换后端书籍数据为前端格式
 * @param dataAsOf - 后端回报的"这批数据的真实时间"。V27.0：原来 lastUpdated
 *   一律写 new Date()，等于把"3 天前的库"洗成"刚刚更新"；拿不到时间就留空，
 *   由界面显示"时间未知"，不许在前端自己编一个。
 */
export function convertToFrontendBook(book: Book, dataAsOf?: string | null): any {
  return {
    id: book.bookId || book.id,  // 优先使用平台真实ID（番茄bookId），确保「阅读」跳转正确
    rank: book.rank,
    name: book.name,
    author: book.author,
    category: book.category,
    subCategory: book.subCategory,
    lastChapter: book.lastChapter,
    words: book.words,
    status: book.status as '连载中' | '完本' | '暂停',
    platform: book.platform,
    heat: book.heat,
    heatTrend: book.heatTrend,
    weeklyClicks: book.weeklyClicks,
    rankPosDiff: book.rankPosDiff ?? undefined,
    heatLabel: book.heatLabel ?? undefined,
    // 批1B：历史排位/动量原样透传；后端没给就是 undefined，界面不许自己编轨迹
    historyRanks: Array.isArray(book.historyRanks) ? book.historyRanks : undefined,
    momentumScore: book.momentumScore ?? undefined,
    momentumLabel: book.momentumLabel ?? undefined,
    listKey: book.listKey ?? undefined,
    collectionCount: book.collectionCount,
    rating: book.rating,
    tags: book.tags,
    description: book.description,
    coverUrl: book.coverUrl,
    lastUpdated: dataAsOf || '',
    createdAt: dataAsOf || '',
  };
}

// ===== 同步配置相关接口 =====

export interface SyncFrequencyOption {
  value: string;
  label: string;
  minutes: number;
}

export interface SyncConfigResponse {
  platform: string;
  syncFrequency: string;
  isAutoSync: boolean;
  lastSyncAt: string | null;
  nextSyncAt: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SyncStatusResponse {
  platform: string;
  isRunning: boolean;
  lastSyncAt: string | null;
  nextSyncAt: string | null;
  syncFrequency: string;
  isAutoSync: boolean;
  // V21.0: 分类级进度
  progress?: SyncProgress | null;
  // ===== T-203 真实同步状态（调度器上报，不是前端推测） =====
  /** 数据真正被写入的最新时刻 */
  last_sync_at?: string | null;
  /** 最近一次同步尝试的错误；成功即 null */
  last_sync_error?: string | null;
  last_sync_attempt_at?: string | null;
  last_sync_success_at?: string | null;
  /** >=1 表示调度器在连续失败 */
  consecutive_failures?: number;
}

/** T-239：分类级同步明细（后端 details[] 原样透传，界面点开才看） */
export interface SyncProgressDetail {
  category: string;
  status: 'success' | 'failed' | 'skipped' | 'syncing' | 'pending' | string;
  count?: number;
  source?: string;
}

export interface SyncProgress {
  total: number;
  completed: number;
  success: number;
  failed: number;
  skipped: number;
  current_category: string;
  phase: 'idle' | 'syncing' | 'done';
  started_at: string | null;
  /** 每个分类跑到哪了（后端 /ranking/sync/progress 实测会带） */
  details?: SyncProgressDetail[];
}

export interface TriggerSyncResponse {
  success: boolean;
  message: string;
  totalCategories: number;
  successCount: number;
  failCount: number;
  duration: number;
}

/**
 * 获取同步频率选项列表
 */
export async function getFrequencyOptions(): Promise<SyncFrequencyOption[]> {
  return api.get('/ranking/sync/frequency-options');
}

/**
 * 获取指定平台的同步配置
 */
export async function getSyncConfig(platform: string = 'fanqie'): Promise<SyncConfigResponse> {
  return api.get('/ranking/sync/config', {
    params: { platform },
  });
}

/**
 * 更新指定平台的同步配置
 */
export async function updateSyncConfig(
  platform: string,
  syncFrequency: string,
  isAutoSync: boolean
): Promise<SyncConfigResponse> {
  return api.post('/ranking/sync/config', {
    syncFrequency,
    isAutoSync,
  }, {
    params: { platform },
  });
}

/**
 * 获取同步状态
 */
export async function getSyncStatus(platform: string = 'fanqie'): Promise<SyncStatusResponse> {
  return api.get('/ranking/sync/status', {
    params: { platform },
  });
}

/**
 * 立即触发同步任务
 * V21.0: 支持 priorityCategory 优先同步用户当前浏览分类
 */
export async function triggerSyncNow(
  platform: string = 'fanqie',
  priorityCategory?: string,
): Promise<TriggerSyncResponse> {
  return api.post('/ranking/sync/now', null, {
    params: { platform, priority_category: priorityCategory },
    // T-239：后端用 HTTP 200 + success:false 表达「已有同步任务正在运行」（这是正常态），
    // 而 client.ts:163 会先把 success:false 扔进全局红条再抛错。挂 X-Silent-Error
    // 让这一条由调用方（store.triggerManualSync）自己判断，避免"正常态弹红"。
    headers: { 'X-Silent-Error': '1' },
  });
}

/**
 * V21.0: 获取分类级同步进度（轻量端点）
 */
export async function getSyncProgress(): Promise<SyncProgress & { isRunning: boolean }> {
  return api.get('/ranking/sync/progress');
}

// ===== 今日创作风向标 =====
export interface CreationTrendRepresentative {
  name: string;
  rank: number;
  author?: string;
  bookId?: string;
}

export interface CreationTrendHotTerm {
  term: string;
  why: string;
  evidence: string;
  /** 后端确定性命中本数（0=无证据，慎用） */
  hitCount?: number;
  share?: number;
  tagDelta?: number | null;
  representatives?: CreationTrendRepresentative[];
}

export interface CreationTrendScope {
  platform: string;
  platformLabel: string;
  gender: string;
  genderLabel: string;
  rankType: string;
  category: string;
  sampleTopN: number;
  snapshotDate: string;
  snapshotAt: string;
  scopeText: string;
}

export interface CreationTrendHardMetrics {
  metricsVersion: number;
  snapshotDates: string[];
  snapshotCount: number;
  hasHistory: boolean;
  historyNote?: string;
  baselineDate?: string | null;
  baselineDaysAgo?: number | null;
  current: {
    bookCount: number;
    heatMedian?: number | null;
    heatTop3Share?: number | null;
    wordsMedian?: number | null;
    wordsBuckets?: Record<string, number>;
    wordsSampleCount?: number;
    topTags?: Array<{ tag: string; count: number; share: number }>;
  };
  vsYesterday?: CreationTrendComparison | null;
  vsBaseline?: CreationTrendComparison | null;
}

export interface CreationTrendComparison {
  fromDate: string;
  toDate: string;
  daysAgo?: number | null;
  risers: Array<{ name: string; from: number; to: number; delta: number }>;
  droppers: Array<{ name: string; from: number; to: number; delta: number }>;
  newEntries: Array<{ name: string; rank: number }>;
  newEntriesTotal: number;
  dropouts: Array<{ name: string; prevRank: number }>;
  dropoutsTotal: number;
  tagDeltas: Array<{ tag: string; current: number; baseline: number; delta: number }>;
  heatMedianDelta?: number | null;
  heatTop3ShareDelta?: number | null;
  wordsMedianDelta?: number | null;
}

export interface CreationTrendCandidate {
  id: string;
  sellingPoint: string;
  geneSources: CreationTrendRepresentative[];
  difference: string;
  marketEvidence: {
    hitCount: number;
    share: number;
    tagDelta?: number | null;
    score: number;
    scoreBasis: string;
  };
  expansion: {
    title: string;
    intro: string;
    openingHooks: string[];
    goldenFinger: string;
    goldenFingerCost: string;
    cognitionChecks: Array<{ item: string; pass: boolean; note: string }>;
  };
}

export interface CreationTrendInspiration {
  title: string;
  /** 书名质量分（后端打分选优，依据可解释） */
  titleScore?: number;
  titleScoreBasis?: string;
  titleCandidates?: Array<{ title: string; score: number; basis: string }>;
  /** 本地模板兜底且未达 80 分门槛时为 true，界面明示降级 */
  titleDegraded?: boolean;
  titleQualityNote?: string;

  // 炼字工坊 writing-trends 契约
  hook?: string;
  coreSetting?: string;
  protagonist: string;
  conflict?: string;
  goldenFinger?: string;
  openingScene?: string;
  sellingPoints?: string[];
  keywords?: string[];
  // 兼容别名
  one_liner?: string;
  mechanism?: string;
  opening?: string[];
  tags?: string[];
}

export interface CreationTrendReport {
  headline: string;
  overview: string;
  readerMood: string;
  laneTrend: string;
  topicOpportunity: string;
  commercialAdvice: string;
  riskNotes: string;
}

/** T-222：不可用原因枚举（后端 creation_trend_service.UNAVAILABLE_REASONS 同源） */
export type CreationTrendUnavailableReason =
  | 'empty_corpus'
  | 'too_few_samples'
  | 'ai_not_configured'
  | 'upstream_failed'
  | 'structure_changed';

export interface CreationTrend {
  success: boolean;
  message?: string;
  platform?: string;
  rank_type?: string;
  gender?: string;
  category?: string;
  data_as_of?: string;
  books_count?: number;
  generated_at?: string;
  cached?: boolean;
  /** today=当日已生成读缓存 / historical=历史期号已生成 / generated=本次新生成 */
  cache_status?: 'today' | 'historical' | 'generated' | string;
  /** 生成后榜单又更新了：不自动重生成，提示可手动刷新 */
  board_updated_since_generation?: boolean;
  duplicate_warning?: string;
  // ===== T-203：灵感推荐所依赖的榜单快照到底多旧 =====
  /** 后端判定这份推荐基于过期/无快照数据 */
  stale?: boolean;
  stale_reason?: string | null;
  /** 榜单快照的真实采集时间 */
  snapshot_at?: string | null;
  fetched_at?: string | null;
  age_seconds?: number | null;
  /** 过期时后端给的一句说明（含日期），前端按真实时差二次渲染 */
  stale_notice?: string;
  /** 快照来源（daily_snapshot / empty …）；报告自身的 source 仍表示 llm/heuristic */
  snapshot_source?: string;
  source?: 'llm' | 'heuristic' | 'empty' | string;
  // ===== T-222：这份简报到底能不能用、为什么不可用（不许前端自己猜）=====
  /** 后端判定：本分类样本够不够、结论能不能立 */
  available?: boolean;
  /** 该分类在 crawler.db 里真实在榜的条数（现算，不是字面量） */
  sample_count?: number;
  /** 阈值（commercial_benchmark.MIN_SAMPLE） */
  min_sample?: number;
  /** 不可用原因；available=true 时为 null */
  unavailable_reason?: CreationTrendUnavailableReason | null;
  /** 这一期快照实际取到的书数（诊断用，sample_count 是库里在榜总数） */
  snapshot_count?: number;
  version?: number;
  issue?: string;
  report?: CreationTrendReport;
  hotWords?: Array<{
    word: string; reason: string; usage: string;
    hitCount?: number; share?: number; tagDelta?: number | null;
    representatives?: CreationTrendRepresentative[];
  }>;
  contractVersion?: number;
  scope?: CreationTrendScope;
  hardMetrics?: CreationTrendHardMetrics;
  evidenceHotWords?: Array<{
    word: string; hitCount: number; share: number;
    tagDelta?: number | null;
    representatives: CreationTrendRepresentative[];
    reason: string; usage: string;
  }>;
  candidates?: CreationTrendCandidate[];
  candidateDiversity?: { maxSimilarity: number; ok: boolean };
  tags?: string[];
  sentimentKeywords?: string[];
  writingToolkit?: {
    titlePatterns?: string[];
    openingHooks?: string[];
    characterArcs?: string[];
    plotDevices?: string[];
    avoidPitfalls?: string[];
  };
  headline?: string;
  thesis?: string;
  reader_emotion?: string;
  market_opportunity?: string;
  writing_advice?: string[];
  risk_alerts?: string[];
  hot_terms?: CreationTrendHotTerm[];
  inspirations?: CreationTrendInspiration[];
  title_patterns?: string[];
  opening_hooks?: string[];
  plot_devices?: string[];
  pitfalls?: string[];
}

export async function getCreationTrend(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  force?: boolean;
  date?: string;
  model?: string;
}): Promise<CreationTrend> {
  return api.get('/ranking/creation-trend', {
    params: {
      platform: params.platform,
      rank_type: params.rankType,
      gender: params.gender,
      category: params.category,
      force: params.force || false,
      date_str: params.date || '',
      model: params.model || '',
    },
    // 风向标失败由面板自己一行播报，不走全局 toast（避免与页面内提示重复、压标签栏）
    headers: { 'X-Silent-Error': '1' },
    // 风向标是 AI 端点：后端主跑 240s + 结构化补跑 120s，前端超时必须高于两者之和
    timeout: 400000,
  });
}

export interface CoverPromptResult {
  success: boolean;
  title: string;
  author: string;
  genre: string;
  prompt: string;
  negative_prompt: string;
  elements: {
    genre: string;
    gender: string;
    objects: string[];
    scene: string;
    palette: string;
  };
  source: string;
}

export async function getCoverPrompt(book: {
  name: string;
  author?: string;
  description?: string;
  tags?: string[];
  category?: string;
  platform?: string;
}): Promise<CoverPromptResult> {
  return api.post('/ranking/cover-prompt', {
    name: book.name,
    author: book.author || '',
    description: book.description || '',
    tags: book.tags || [],
    category: book.category || '',
    platform: book.platform || 'fanqie',
  });
}

export interface BookImitationResult {
  success: boolean;
  type: string;
  content: string;
  error?: string;
}

export async function getBookImitation(params: {
  name: string;
  author?: string;
  description?: string;
  tags?: string[];
  category?: string;
  platform?: string;
  imitateType: 'title' | 'intro' | 'brainstorm';
}): Promise<BookImitationResult> {
  return api.post('/ranking/imitation', {
    name: params.name,
    author: params.author || '',
    description: params.description || '',
    tags: params.tags || [],
    category: params.category || '',
    platform: params.platform || 'fanqie',
    imitate_type: params.imitateType,
  });
}

export async function getRankingHistoryDates(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  days?: number;
}): Promise<{ dates: string[]; total: number }> {
  return api.get('/ranking/history/dates', {
    params: {
      platform: params.platform,
      rank_type: params.rankType,
      gender: params.gender,
      category: params.category,
      days: params.days || 60,
    },
  });
}


// ===== 榜单确定性统计 + AI 解读（/ranking/board-stats、/ranking/board-insight） =====
// 后端字段是 snake_case —— client.ts 拦截器不做键名转换，这里按原样读。

export interface BoardStatsResponse {
  success: boolean;
  message?: string;
  scope?: { platform?: string; rank_type?: string; gender?: string; category?: string; snapshot_date?: string };
  is_first_snapshot?: boolean;
  prev_snapshot_date?: string | null;
  available?: boolean;
  sample_count?: number;
  min_sample?: number;
  unavailable_reason?: string | null;
  stats?: {
    book_count?: number;
    status?: { serializing?: number | null; completed?: number | null; unknown?: number };
    words?: { median?: number | null; buckets?: Record<string, number>; n?: number; coverage?: number | null };
    heat?: {
      max?: number | null; median?: number | null;
      top3_share?: number | null; top10_share?: number | null;
      n?: number; coverage?: number | null; label?: string;
    };
    top_tags?: Array<{ tag: string; count: number }>;
  };
  deltas?: {
    new_entries?: Array<{ name: string; rank: number }>;
    new_entries_total?: number;
    risers?: Array<{ name: string; from: number; to: number; delta: number }>;
    droppers?: Array<{ name: string; from: number; to: number; delta: number }>;
    dropouts?: Array<{ name: string; prev_rank: number }>;
    dropouts_total?: number;
    max_rise?: { name: string; from: number; to: number; delta: number } | null;
    words_median_delta?: number | null;
    heat_median_delta?: number | null;
    top3_share_delta?: number | null;
  } | null;
}

export async function getBoardStats(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  date?: string;
}): Promise<BoardStatsResponse> {
  return api.get('/ranking/board-stats', {
    params: {
      platform: params.platform,
      rank_type: params.rankType,
      gender: params.gender,
      category: params.category,
      date_str: params.date || '',
    },
  });
}

export interface BoardInsightResponse {
  success: boolean;
  message?: string;
  insight?: {
    sections?: Array<{ key: string; title: string; markdown: string }>;
    citation_validation?: { cited_total?: number; unverifiable?: string[]; all_verifiable?: boolean };
    generated_at?: string;
  } | null;
  ai_unavailable_reason?: string | null;
}

/** AI 解读走 aiClient（300s，规则 D）；统计走 api 即可 */
export async function getBoardInsight(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  date?: string;
  model?: string;
  provider?: string;
  force?: boolean;
}): Promise<BoardInsightResponse> {
  const { data } = await aiClient.post('/ranking/board-insight', {
    platform: params.platform,
    rank_type: params.rankType,
    gender: params.gender,
    category: params.category,
    date_str: params.date || '',
    model: params.model || '',
    provider: params.provider || '',
    force: params.force || false,
  });
  return data;
}


// ===== 平台来源注册表（/ranking/sources）：平台选择器由后端驱动，未过健康门的平台不渲染 =====

export interface RankingSourceList {
  list_key: string;
  name: string;
  rank_type: string;
  gender: string;
}

export interface RankingSource {
  id: string;
  name: string;
  status: 'active' | 'dryrun_ok' | 'planned';
  heat_label?: string;
  lists?: RankingSourceList[];
  adapter?: string;
  last_dryrun_at?: string | null;
  ok_streak?: number;
}

export async function getRankingSources(): Promise<{
  success: boolean;
  sources: RankingSource[];
  active_ids: string[];
}> {
  return api.get('/ranking/sources');
}

export async function syncRankingSource(params: {
  platform: string;
  list_key: string;
  gender?: string;
}): Promise<any> {
  return api.post('/ranking/sources/sync', null, { params });
}

export async function syncAllSources(): Promise<any> {
  return api.post('/ranking/sources/sync-all');
}

export interface ManualImportPayload {
  platform: string;
  board_name: string;
  channel?: string;
  category_name?: string;
  list_key?: string;
  snapshot_date?: string;
  raw_text: string;
}

export async function manualImportRanking(data: ManualImportPayload): Promise<any> {
  return api.post('/ranking/sources/manual-import', data);
}

// ===== 趋势与历史（共用抽屉第三段自取数；与 MarketRadar 原 Modal 同源同口径） =====

export async function getTrendAnalysis(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  period: number;
}): Promise<Record<string, unknown>> {
  return api.get('/ranking/trend-analysis', {
    params: {
      platform: params.platform,
      rank_type: params.rankType,
      gender: params.gender,
      category: params.category,
      period: params.period,
    },
  });
}

export async function getHistoryByDate(params: {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  date: string;
}): Promise<Record<string, unknown>> {
  return api.get(`/ranking/history/${params.date}`, {
    params: {
      platform: params.platform,
      rank_type: params.rankType,
      gender: params.gender,
      category: params.category,
    },
  });
}

export async function getTrendReportsHistory(params: {
  platform: string;
  category: string;
}): Promise<{ reports: Array<{ id?: string; analysis_date?: string; report_content?: string }> }> {
  return api.get('/ranking/trends/history', { params: { platform: params.platform, category: params.category } });
}



export async function triggerLiveSync(platform: string, rankType?: string, category?: string, gender?: string): Promise<any> {
  return api.post(`/ranking/sync-live/${platform}`, null, { params: { rank_type: rankType, category, gender } });
}
