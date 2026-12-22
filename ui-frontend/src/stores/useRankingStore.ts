import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { getRanking, getSyncConfig, updateSyncConfig, triggerSyncNow, getSyncStatus, getSyncProgress, clearRankingCache } from '../services/rankingApi';
import type { SyncProgress } from '../services/rankingApi';
import type { Book } from '../services/rankingApi';
import type { RankedBook, CategoryTrend, PlatformData } from '../types/ranking';
import { clientV1, API_CONFIG } from '../api/client';
import { isAlreadyRunningSyncMessage, progressAdvanceKey } from '../components/ranking/syncProgressModel';
import { SYNC_ALREADY_RUNNING, SYNC_LAST_FAILED } from '../design-system/copy/plainCopy';
import { isPlatformAvailable, normalizeAvailablePlatform } from '../lib/platformAvailability';

// ===== 类型定义（从独立类型文件重新导出，保持向后兼容） =====
export type { RankedBook, CategoryTrend, PlatformData, PlatformChannel, SubCategory } from '../types/ranking';

export interface HotTag {
  id: string;
  name: string;
  count: number;
  heat: number;
  trend: 'up' | 'down' | 'stable';
  relatedCategories: string[];
}

export interface AIAnalysisReport {
  id: string;
  title: string;
  summary: string;
  content: string;
  category: 'market' | 'trend' | 'opportunity' | 'warning';
  confidence: number;
  createdAt: string;
  dataPoints: {
    label: string;
    value: string;
    change?: number;
  }[];
}

export interface BestsellerPattern {
  id: string;
  name: string;
  description: string;
  successRate: number;
  avgHeat: number;
  examples: string[];
  keyElements: string[];
  applicableCategories: string[];
}

// ==================== T-203 三档新鲜度（唯一口径） ====================
// 修之前这里只有一句话：`Date.now() - cached.timestamp < 24h` ⇒ 当成新鲜直接渲染。
// 后果：取到过一份榜单之后，一整天都拿它当"当前数据"，后台刷新失败也没人知道。
// 现在明确三档：新鲜（<30 分钟，无标记）/ 陈旧（30 分钟–24 小时，先渲染但必须
// 标"数据来自 X 前"并自动刷新）/ 过期（>24 小时或后端 stale=true，不得当正常数据）。
export const RANKING_FRESH_WINDOW_MS = 30 * 60 * 1000;
export const RANKING_EXPIRE_WINDOW_MS = 24 * 60 * 60 * 1000;

export type RankingFreshnessTier = 'fresh' | 'stale' | 'expired' | 'unknown';

/** 按"这份缓存是什么时候取回来的"分档；时间解析不了 = unknown（不是新鲜）。 */
export function classifyRankingTier(
  timestamp?: string | null,
  now: number = Date.now(),
): RankingFreshnessTier {
  if (!timestamp) return 'unknown';
  const ts = new Date(timestamp).getTime();
  if (!Number.isFinite(ts)) return 'unknown';
  const age = now - ts;
  if (age < RANKING_FRESH_WINDOW_MS) return 'fresh';
  if (age <= RANKING_EXPIRE_WINDOW_MS) return 'stale';
  return 'expired';
}

export interface RankingState {
  // v9.7 Hydration 状态标志
  _hasHydrated: boolean;

  // 数据
  rankedBooks: RankedBook[];
  categoryTrends: CategoryTrend[];
  platforms: PlatformData[];
  hotTags: HotTag[];
  aiReports: AIAnalysisReport[];
  bestsellerPatterns: BestsellerPattern[];

  // 筛选状态
  selectedPlatform: string;
  selectedChannel: string;
  selectedSubCategory: string;
  selectedTimeRange: 'day' | 'week' | 'month';
  searchKeyword: string;

  // 加载状态
  isLoading: boolean;
  lastSyncTime: string | null;
  // V27.0：这批榜单数据的"真实时间"与新鲜度，一律由后端判定后回报。
  // 前端不再 new Date() 伪造"刚刚同步"——dataAsOf 为 null 就是"时间未知"。
  dataAsOf: string | null;
  dataIsFresh: boolean;
  // V27.0：取数失败时记下来，界面要显示"加载失败 + 重试"而不是"暂无数据"
  lastError: string | null;
  // ===== T-203：三档新鲜度 + 刷新失败 + 同步状态 =====
  /** 当前这批数据属于哪一档；expired 时 rankedBooks 必须是空的（不许当正常数据渲染） */
  dataTier: RankingFreshnessTier;
  /** 数据真正拿到手的时刻：只有成功才更新，刷新失败必须保持原值 */
  fetchedAt: string | null;
  /** 后端回报的 stale（过期 / 无快照 / 拉取失败）——前端不许把它当正常数据 */
  backendStale: boolean;
  backendStaleReason: string | null;
  /** 连续刷新失败次数（成功归零）；>=3 时界面要显式提示 */
  consecutiveFetchFailures: number;
  lastFetchFailedAt: string | null;
  /** 调度器上报的真实同步状态 */
  lastSyncError: string | null;
  lastSyncAttemptAt: string | null;
  consecutiveSyncFailures: number;
  isAutoSync: boolean;
  syncInterval: number;

  // 同步配置
  syncFrequency: string;
  nextSyncAt: string | null;
  /** 上一次「完整全量同步」完成时间（调度器口径，不是当前这一榜的数据时间） */
  lastFullSyncAt: string | null;
  lastSyncDurationSeconds?: number | null;
  isSyncRunning: boolean;
  syncFrequencyOptions: { value: string; label: string; minutes: number }[];

  // V21.0: 分类级同步进度
  syncProgress: SyncProgress | null;
  // T-239：进度最后一次"真的推进"的时刻（毫秒）。10 分钟不动 = 疑似中断。
  syncProgressUpdatedAt: number | null;

  // 数据缓存（避免重复抓取）
  // V27.0：asOf/isFresh 必须**随每条缓存**存，不能只放全局——
  // 全局 lastSyncTime 配上"当前分类"的列表，会让 A 分类的同步时间挂到 B 分类头上
  rankingCache: Record<string, { data: RankedBook[], timestamp: string, asOf?: string | null, isFresh?: boolean }>;

  // V10 SWR：静默后台刷新指示器（不阻断用户交互）
  isBackgroundRefreshing: boolean;
  // V10 SWR：每个分类独立的加载状态（仅无缓存时为 true）
  loadingStates: Record<string, boolean>;

  // Actions
setRankedBooks: (books: RankedBook[]) => void;
setCategoryTrends: (trends: CategoryTrend[]) => void;
setPlatforms: (platforms: PlatformData[]) => void;
setHotTags: (tags: HotTag[]) => void;
setBestsellerPatterns: (patterns: BestsellerPattern[]) => void;

  setSelectedPlatform: (platform: string) => void;
  setSelectedChannel: (channel: string) => void;
  setSelectedSubCategory: (category: string) => void;
  setSelectedTimeRange: (range: 'day' | 'week' | 'month') => void;
  setSearchKeyword: (keyword: string) => void;

  fetchRankingData: (platformId: string, channelId: string, forceRefresh?: boolean) => Promise<void>;
startAutoSync: () => void;
stopAutoSync: () => void;

  // 同步配置管理
  fetchSyncConfig: (platform?: string) => Promise<void>;
  updateSyncFrequency: (frequency: string, isAutoSync: boolean, platform?: string) => Promise<boolean>;
  triggerManualSync: (platform?: string, priorityCategory?: string) => Promise<{ success: boolean; message: string; duration?: number; alreadyRunning?: boolean }>;
  fetchSyncStatus: (platform?: string) => Promise<void>;
  fetchSyncProgress: () => Promise<void>;
  /** T-239：把界面挂到"已经在跑的那个同步"上（不重复触发、不弹红） */
  attachToRunningSync: () => Promise<void>;

  // V10 增量：双轨搜索与作者权重
  searchResults: any[];
  searchLoading: boolean;
  authorMetadata: Record<string, any>;
  activeAuthorProfile: any | null;
  isLocalTextImported: Record<string, boolean>; // book_id -> imported

  // V10 作者搜索：作者信息 + 全部作品
  authorSearchResults: any[];
  authorSearchLoading: boolean;
  searchedAuthorInfo: any | null;

  // V10 Actions
  searchBooks: (query: string, platform: string) => Promise<void>;
  searchAuthor: (author: string, platform: string) => Promise<void>;
  clearAuthorSearch: () => void;
  setActiveAuthorProfile: (profile: any | null) => void;
  uploadFulltext: (bookId: string) => Promise<boolean>;

  // V10 SWR：清空所有缓存
  clearCache: () => void;

  // V10 趋势分析报告持久化
  historicalReports: Record<string, TrendReportItem[]>;
  reportsLoading: boolean;
  fetchHistoricalReports: (platform: string, category: string) => Promise<void>;
  generateNewAnalysis: (platform: string, category: string, rankType?: string, gender?: string) => Promise<any>;
}

// V10 趋势分析报告类型
export interface TrendReportItem {
  id?: number;
  platform: string;
  category: string;
  report_content: string;
  analysis_date: string;
  created_at?: string;
}

import { generateRankingChannelPlatforms } from '../constants/rankingChannels';


// ===== 自动同步定时器 =====
let syncTimer: ReturnType<typeof setInterval> | null = null;

// V10 竞态熔断器：每次 fetchRankingData 前 abort 上一次 pending 请求
let activeAbortController: AbortController | null = null;

// 输入联动搜索序号：只认最后一次请求的结果
let searchBooksSeq = 0;
let searchAuthorSeq = 0;

// ===== 获取默认初始书籍 =====
const getDefaultBooks = (): RankedBook[] => {
  return [];
};

// ===== Store创建 =====

export const useRankingStore = create<RankingState>()(
  persist(
    (set, get) => ({
      // v9.7 Hydration 标志
      _hasHydrated: false,

      // 初始数据
      rankedBooks: [],
      categoryTrends: [],
      platforms: generateRankingChannelPlatforms(),
      hotTags: [],
      aiReports: [],
      bestsellerPatterns: [],

      // 筛选状态
      selectedPlatform: 'fanqie',
      selectedChannel: 'fanqie-male-read',
      selectedSubCategory: getDefaultBooks().length > 0 ? getDefaultBooks()[0].category : '',
      selectedTimeRange: 'week',
      searchKeyword: '',

      // 加载状态
      isLoading: false,
      // V27.0：初始值曾是 new Date()——一次数据都没拉，界面就显示"更新: 刚刚"。
      // 现在只有后端回报 dataAsOf 才写时间，null 由界面显示"时间未知"。
      lastSyncTime: null,
      dataAsOf: null,
      dataIsFresh: false,
      lastError: null,
      dataTier: 'unknown',
      fetchedAt: null,
      backendStale: false,
      backendStaleReason: null,
      consecutiveFetchFailures: 0,
      lastFetchFailedAt: null,
      lastSyncError: null,
      lastSyncAttemptAt: null,
      consecutiveSyncFailures: 0,
      isAutoSync: false,
      syncInterval: 300,

      // 同步配置
      syncFrequency: 'daily',
      nextSyncAt: null,
      lastFullSyncAt: null,
      lastSyncDurationSeconds: null,
      isSyncRunning: false,
      syncFrequencyOptions: [
        { value: 'realtime', label: '实时(15分钟)', minutes: 15 },
        { value: 'hourly', label: '每小时', minutes: 60 },
        { value: '6hours', label: '每6小时', minutes: 360 },
        { value: 'daily', label: '每天', minutes: 1440 },
        { value: 'weekly', label: '每周', minutes: 10080 },
        { value: 'manual', label: '手动', minutes: 0 },
      ],
      // V21.0: 分类级同步进度
      syncProgress: null,
      syncProgressUpdatedAt: null,

      // 数据缓存
      rankingCache: {},

      // V10 SWR 状态
      isBackgroundRefreshing: false,
      loadingStates: {},

      // V10 趋势分析报告持久化
      historicalReports: {},
      reportsLoading: false,

      // Actions
      setRankedBooks: (books) => set({ rankedBooks: books }),
      setCategoryTrends: (trends) => set({ categoryTrends: trends }),
      setPlatforms: (platforms) => set({
        platforms: (Array.isArray(platforms) ? platforms : []).filter((p) => isPlatformAvailable(p.id)),
      }),
      setHotTags: (tags) => set({ hotTags: tags }),
      setBestsellerPatterns: (patterns) => set({ bestsellerPatterns: patterns }),

      setSelectedPlatform: (platform) => {
        // 已暂时下架的平台不允许被选中（外部事件/旧缓存仍可能传进来）
        const nextPlatformId = normalizeAvailablePlatform(platform);
        const platObj = get().platforms.find((p) => p.id === nextPlatformId);
        const firstChan = platObj?.channels?.[0];
        const nextChannel = firstChan?.id || (nextPlatformId === 'fanqie' ? 'fanqie-male-read' : '');
        const nextSubCat = firstChan?.subCategories?.[0]?.name || '';
        set({
          selectedPlatform: nextPlatformId,
          selectedChannel: nextChannel,
          selectedSubCategory: nextSubCat,
        });
        if (nextChannel) {
          get().fetchRankingData(nextPlatformId, nextChannel);
        }
      },
      setSelectedChannel: (channel) => set({ selectedChannel: channel }),
      setSelectedSubCategory: (category) => {
        set({ selectedSubCategory: category });
        // 切换分类时自动加载对应数据
        const { selectedPlatform, selectedChannel } = get();
        get().fetchRankingData(selectedPlatform, selectedChannel);
        // V10 Action Cascade：级联拉取该分类的历史 AI 分析报告
        get().fetchHistoricalReports(selectedPlatform, category);
      },
      setSelectedTimeRange: (range) => set({ selectedTimeRange: range }),
      setSearchKeyword: (keyword) => set({ searchKeyword: keyword }),

      fetchRankingData: async (platformId, channelId, forceRefresh = false) => {
        const state = get();

        // v9.7 Hydration 防护：如果 localStorage 尚未恢复，跳过（防止空值覆盖正确数据）
        if (!state._hasHydrated) {
          console.warn('[useRankingStore] Hydration 未完成，跳过 fetchRankingData');
          return;
        }

        // 暂时下架的平台不再发起请求（入口已隐藏，这里兜底旧缓存/外部调用）
        if (!isPlatformAvailable(platformId)) {
          console.warn('[useRankingStore] 平台已暂时下架，跳过请求:', platformId);
          return;
        }

        const subCategory = state.selectedSubCategory;

        // 生成会话级内存缓存键（仅内存，不持久化到 localStorage；手动同步/刷新时 clearCache 清空）
        const cacheKey = `${platformId}-${channelId}-${subCategory}`;
        const SESSION_CACHE_TTL_MS = 15 * 60 * 1000;
        const cached = !forceRefresh ? state.rankingCache[cacheKey] : undefined;
        if (cached && cached.data.length > 0 && cached.isFresh !== false) {
          const cachedAt = Date.parse(cached.timestamp);
          if (!Number.isNaN(cachedAt) && Date.now() - cachedAt < SESSION_CACHE_TTL_MS) {
            if (activeAbortController) {
              activeAbortController.abort();
              activeAbortController = null;
            }
            set((s) => ({
              rankedBooks: cached.data,
              dataAsOf: cached.asOf ?? null,
              dataIsFresh: cached.isFresh === true,
              lastSyncTime: cached.asOf ?? s.lastSyncTime,
              dataTier: 'fresh',
              backendStale: false,
              backendStaleReason: null,
              lastError: null,
              isLoading: false,
              isBackgroundRefreshing: false,
              loadingStates: { ...s.loadingStates, [cacheKey]: false },
            }));
            return;
          }
        }

        // V10 竞态熔断：abort 上一次 pending 请求，确保只有最后一次点击的分类数据被采纳
        if (activeAbortController) {
          activeAbortController.abort();
        }
        const controller = new AbortController();
        activeAbortController = controller;
        // V26.8 兜底看门狗；V27.0 补上清理——原来句柄只 void 掉，请求早已回来
        // 也照样在 20 秒后触发一次 setState（同一 cacheKey 可能已经开始新一轮刷新）
        let loadingGuard: ReturnType<typeof setTimeout> | null = null;

        // 进入加载态并向后端请求最新榜单数据
        set((s) => ({
          rankedBooks: [],
          lastError: null,
          isLoading: true,
          isBackgroundRefreshing: false,
          loadingStates: { ...s.loadingStates, [cacheKey]: true },
        }));
        // V26.8 防御性兜底：任何竞态/abort 死锁导致 isLoading 永不复位时，
        // 20 秒后若该请求仍是活跃请求则强制复位（用户最多转圈 20 秒）
        loadingGuard = setTimeout(() => {
          if (activeAbortController === controller) {
            set((s) => ({
              isLoading: false,
              loadingStates: { ...s.loadingStates, [cacheKey]: false },
            }));
          }
        }, 20000);

        // T-203：后端回报的 stale 要能带出 try 作用域（空响应分支也要用）
        let backendStaleFlag = false;
        let backendHintFromApi: string | null = null;
        let backendStaleWhy: string | null = null;

        try {
          if (['fanqie', 'qimao', 'qidian', 'faloo', 'feilu', 'jjwxc', 'zhihu_yanyan', 'yanyue', 'hongguo'].includes(platformId)) {
            // 调用后端统一榜单 API（7大平台真采集通道）
            try {
              const platObj = state.platforms.find((p) => p.id === platformId);
              const chanObj = platObj?.channels?.find((c) => c.id === channelId) || platObj?.channels?.[0];
              const isFanqieShort =
                platformId === 'fanqie'
                && (channelId.includes('-short') || chanObj?.rankType === '短故事' || chanObj?.gender === 'short');
              const rankType =
                platformId === 'fanqie'
                  ? (isFanqieShort ? '短故事' : (channelId.includes('-new') ? '新书榜' : '阅读榜'))
                  : (chanObj?.rankType || chanObj?.name || '月票榜');
              const gender =
                platformId === 'hongguo'
                  ? 'all'
                  : platformId === 'fanqie'
                    ? (isFanqieShort ? 'short' : (channelId.includes('-female-') ? 'female' : 'male'))
                    : (chanObj?.gender || (platformId === 'jjwxc' || platformId === 'zhihu_yanyan' ? 'female' : 'male'));
              const catParam = subCategory === '全部分类' ? '' : subCategory;

              const response = await getRanking(platformId, rankType, catParam, gender, controller.signal);

              // V10 竞态防护：如果请求已被取消（用户切到了其他分类），丢弃响应
              if (controller.signal.aborted) return;

              const backendErrorHint: string | null =
                (response as any)?.errorHint || (response as any)?.error_hint || null;
              if (backendErrorHint) {
                backendHintFromApi = backendErrorHint;
              }

              if (response && response.books && response.books.length > 0) {
                // V27.0：数据时间只认后端回报的 dataAsOf。
                // null = 后端自己也说不清（json 兜底快照），那就保持 null，
                // 由界面显示"时间未知"——绝不再写 new Date() 把旧库洗成"刚刚更新"。
                const dataAsOf = response.dataAsOf ?? null;
                const rankedBooks: RankedBook[] = response.books.map((book: Book) => ({
                  id: (book as any).bookId || book.id,  // 优先使用平台真实ID（番茄bookId），确保「阅读」跳转正确
                  rank: book.rank,
                  name: book.name,
                  author: book.author,
                  category: book.category,
                  wordCount: book.words ? `${(book.words / 10000).toFixed(1)}万` : '0',
                  // V27.0 修正字段口径：后端只发"连载中"/"已完结"两个值，从不发"完本"。
                  // 原来的 `status === '完本' ? '已完结' : '连载中'` 把每一本已完结
                  // 都显示成连载中（实测库内 2220/2222 本为"已完结"→ 界面全对不上）
                  // T-106：后端在平台没给状态时发「未知」——它既不是连载中也不是已完结，
                  // 不许被这个三元式翻成「已完结」（那等于替平台断言完本）。
                  status: (book.status === '连载中' || book.status === '已完结' ? book.status : '未知') as '连载中' | '已完结' | '未知',
                  platform: book.platform,
                  // T-107：平台没给在读就是 null（未知），不许写 0 让界面/提示词当成"没人看"
                  readCount: book.heat ?? null,
                  heatLabel: book.heatLabel || undefined,
                  // V27.1：幅度真正入库了（rank_pos_diff 列），不再恒 0。
                  // 拿不到的老数据仍是 0，界面此时退回 heatTrend 的方向。
                  rankChange: book.rankPosDiff ?? 0,
                  heatTrend: book.heatTrend || 'stable',
                  // T-100：lastChapter 有自己的字段了。原来拿 subCategory 顶（那是"子分类"，
                  // 后端也把章名塞在里面），语义错位；真子分类现在只当分类用
                  lastChapter: book.lastChapter || '',
                  coverUrl: (book as any).coverUrl || '',
                  description: book.description,
                  tags: (book as any).tags || [],
                  rating: (book as any).rating,
                  lastUpdated: dataAsOf || '',
                }));

                // T-203 + 质量环 P0-3：后端 stale=true（快照过期 / 拉取失败）时
                // 这批书目不得当新鲜数据、不得写进"看起来新鲜"的缓存，但也不得
                // 清空藏成空榜——库里有 1903 本却显示没数据比过期更误导。
                // 保留展示 + tier=expired + 过期横幅（RankingSyncStamp）明示。
                backendStaleFlag = response.stale === true;
                backendStaleWhy = response.stale_reason ?? null;
                const tier: RankingFreshnessTier = backendStaleFlag ? 'expired' : 'fresh';

                set((s) => ({
                  rankedBooks,
                  rankingCache: backendStaleFlag
                    ? s.rankingCache
                    : {
                        ...s.rankingCache,
                        [cacheKey]: {
                          data: rankedBooks,
                          timestamp: new Date().toISOString(),
                          asOf: dataAsOf,
                          isFresh: response.isFresh === true,
                        },
                      },
                  categoryTrends: [],
                  hotTags: [],
                  dataAsOf,
                  dataIsFresh: response.isFresh === true,
                  lastSyncTime: dataAsOf,
                  dataTier: tier,
                  backendStale: backendStaleFlag,
                  backendStaleReason: backendStaleWhy,
                  // fetchedAt 只在真正拿到可用数据时前进
                  fetchedAt: backendStaleFlag ? s.fetchedAt : new Date().toISOString(),
                  consecutiveFetchFailures: 0,
                  lastFetchFailedAt: null,
                  lastError: backendStaleFlag
                    ? `数据已过期（无法更新）：${backendStaleWhy === 'stale_snapshot' ? '榜单快照已超过 24 小时' : backendStaleWhy === 'no_snapshot' ? '本地还没有任何榜单快照' : '最近一次更新失败'}`
                    : null,
                  isLoading: false,
                  isBackgroundRefreshing: false,
                  loadingStates: { ...s.loadingStates, [cacheKey]: false },
                }));
                return;
              }
            } catch (apiError: any) {
              // V10 竞态熔断：被 abort 的请求属于正常业务熔断，静默丢弃
              if (apiError?.name === 'CanceledError' || apiError?.name === 'AbortError') {
                return;
              }
              console.warn('后端 API 调用失败:', apiError);
              // V27.0：失败必须留下可读原因。原来只 console.warn 然后把列表清成
              // 空数组，界面显示「暂无数据」——把"后端挂了"伪装成"这个榜是空的"。
              const detail = apiError?.response?.data?.detail
                || apiError?.message
                || String(apiError);
              set((s) => ({
                lastError: `榜单接口请求失败：${detail}`,
                rankedBooks: [],
                // fetchedAt 保持原值：它是"上次真正拿到数据"的时刻，不是"这次尝试"的时刻
                consecutiveFetchFailures: s.consecutiveFetchFailures + 1,
                lastFetchFailedAt: new Date().toISOString(),
                isLoading: false,
                isBackgroundRefreshing: false,
                loadingStates: { ...s.loadingStates, [cacheKey]: false },
              }));
              return;
            }
          }

          // 走到这里只有两种可能，都必须写清楚，不能统一成「暂无数据」：
          // ① 番茄这个榜后端返回了 0 本（后端已顺手触发后台同步，稍后重试会有）
          // ② 选中的平台还没接数据通道（不是抓不到，是没有这个源）
          if (!controller.signal.aborted) {
            set((s) => ({
              rankedBooks: [],
              // T-203：后端说 stale（无快照）时，这就是"过期/无数据"，不是"这一榜恰好是空的"。
              // 空响应同样算一次刷新没拿到新数据，失败计数要涨——否则连续失败永远数不出来。
              dataTier: backendStaleFlag ? 'expired' : s.dataTier,
              backendStale: backendStaleFlag,
              backendStaleReason: backendStaleWhy,
              consecutiveFetchFailures: s.consecutiveFetchFailures + 1,
              lastFetchFailedAt: new Date().toISOString(),
              lastError: backendHintFromApi
                || (platformId === 'fanqie'
                  ? (backendStaleFlag
                    ? '暂未获取到榜单数据，请稍后刷新重试'
                    : `「${subCategory || '全局'}」榜暂无数据，请稍后刷新重试`)
                  : '该榜单暂无数据，请稍后刷新重试'),
              isLoading: false,
              isBackgroundRefreshing: false,
              loadingStates: { ...s.loadingStates, [cacheKey]: false },
            }));
          }
        } catch (error: any) {
          // V10 竞态熔断：被 abort 的请求静默处理
          if (error?.name === 'CanceledError' || error?.name === 'AbortError') {
            return;
          }
          console.error('获取榜单数据失败:', error);
          set((s) => ({
            rankedBooks: [],
            lastError: `榜单加载失败：${error?.message || String(error)}`,
            consecutiveFetchFailures: s.consecutiveFetchFailures + 1,
            lastFetchFailedAt: new Date().toISOString(),
            isLoading: false,
            isBackgroundRefreshing: false,
            loadingStates: { ...s.loadingStates, [cacheKey]: false },
          }));
        } finally {
          // V27.0：看门狗用完就拆，不留 20 秒后还会自己触发的定时器
          if (loadingGuard) {
            clearTimeout(loadingGuard);
            loadingGuard = null;
          }
          // V10 清理：仅当当前 controller 仍是活跃的那个时才清理引用
          if (activeAbortController === controller) {
            activeAbortController = null;
          }
        }
      },

      // 批1B：这只是页面停留期间的榜单刷新定时器，不是自动同步本身。
      // 原实现挂载就 set isAutoSync=true、卸载 set false，与后端配置互相覆盖
      // （用户关了自动同步，进页面界面又显示开着）。开关只认后端配置
      // （fetchSyncConfig/updateSyncFrequency 写），这里只启停刷新。
      startAutoSync: () => {
        if (syncTimer) clearInterval(syncTimer);
        syncTimer = setInterval(() => {
          const { selectedPlatform, selectedChannel, isAutoSync } = get();
          if (isAutoSync) {
            get().fetchRankingData(selectedPlatform, selectedChannel);
          }
        }, get().syncInterval * 1000);
      },

      stopAutoSync: () => {
        if (syncTimer) {
          clearInterval(syncTimer);
          syncTimer = null;
        }
      },

      // 同步配置管理
      fetchSyncConfig: async (platform = 'fanqie') => {
        try {
          const config = await getSyncConfig(platform);
          set({
            syncFrequency: config.syncFrequency,
            isAutoSync: config.isAutoSync,
            // V27.0：这两个字段分开。lastSyncTime 是"当前这一榜数据的真实时间"
            // （由 fetchRankingData 按 dataAsOf 写），lastFullSyncAt 才是调度器
            // 记录的"上一次全量同步完成时间"——只在完整全量时更新。
            // 原来把后者塞进 lastSyncTime，头部"更新:"显示的是全量时间，
            // 而列表里可能是 3 天前 json 兜底快照，两个数互相打脸。
            lastFullSyncAt: config.lastSyncAt,
            nextSyncAt: config.nextSyncAt,
            // V27.0：删掉 `(status as any).lastSyncDurationSeconds`——本作用域里
            // 根本没有 status 这个变量，它读到的是 window.status（字符串），
            // 于是每次都把耗时清成 null。耗时只有 /sync/status 才回报。
          });
        } catch (error) {
          console.error('获取同步配置失败:', error);
        }
      },

      updateSyncFrequency: async (frequency: string, autoSync: boolean, platform = 'fanqie') => {
        try {
          const config = await updateSyncConfig(platform, frequency, autoSync);
          set({
            syncFrequency: config.syncFrequency,
            isAutoSync: config.isAutoSync,
            nextSyncAt: config.nextSyncAt,
          });
          return true;
        } catch (error) {
          console.error('更新同步配置失败:', error);
          return false;
        }
      },

      triggerManualSync: async (platform = 'fanqie', priorityCategory?: string) => {
        try {
          set({ isSyncRunning: true, syncProgress: null, syncProgressUpdatedAt: Date.now(), lastError: null });
          // T-239：把「已有任务在跑」从"错误"里摘出来。
          // 后端 /sync/now 用 success:false + HTTP 200 表示它（ranking.py:838），
          // client.ts:163 会把 success:false 抛成 Error 并先弹一次全局红条，
          // 所以 rankingApi 里给这个请求挂了 X-Silent-Error，这里再按文案识别。
          const result = await triggerSyncNow(platform, priorityCategory);
          if (!result.success && isAlreadyRunningSyncMessage(result.message)) {
            await get().attachToRunningSync();
            return { success: false, alreadyRunning: true, message: SYNC_ALREADY_RUNNING };
          }
          if (result.success) {
            // triggerSyncNow 是非阻塞后台任务，返回 success 只表示"任务已启动"
            // 保持 isSyncRunning: true，由调用方通过 fetchSyncProgress 轮询同步状态
            // 同步真正完成后，再清除缓存并刷新数据（避免在同步未完成时读到空数据）
            // V27.0：这里不再写 lastSyncTime——任务刚提交，一条数据都还没落地，
            // 写上"此刻"就等于在进度条旁边先报一次"刚刚更新过"。
          } else {
            set({ isSyncRunning: false });
          }
          return result;
        } catch (error) {
          const raw = String((error as Error)?.message ?? error ?? '');
          if (isAlreadyRunningSyncMessage(raw)) {
            // 正常态：后台真有一个同步在跑。接上它的进度，不弹红、不写 lastError。
            await get().attachToRunningSync();
            return { success: false, alreadyRunning: true, message: SYNC_ALREADY_RUNNING };
          }
          set({ isSyncRunning: false });
          console.error('手动同步失败:', error);
          // 界面只给中性人话；异常原文留在控制台与后端 last_sync_error 里
          return { success: false, message: SYNC_LAST_FAILED };
        }
      },

      /** T-239：把界面挂到"已经在跑的那个同步"上（并发点击/双入口都走这里） */
      attachToRunningSync: async () => {
        set({ isSyncRunning: true, lastError: null });
        try {
          await get().fetchSyncProgress();
        } catch (progressError) {
          console.warn('[sync] 已有任务在跑，但这次进度没拉回来，交给轮询重试:', progressError);
        }
      },

      fetchSyncStatus: async (platform = 'fanqie') => {
        try {
          const status = await getSyncStatus(platform);
          set({
            isSyncRunning: status.isRunning,
            // T-203：last_sync_at 是"数据真正被写入的最新时刻"，优先用它；
            // 老后端只给 camelCase 的 lastSyncAt 时退回那个值。
            lastFullSyncAt: status.last_sync_at ?? status.lastSyncAt ?? null,
            nextSyncAt: status.nextSyncAt,
            lastSyncDurationSeconds: (status as any).lastSyncDurationSeconds ?? null,
            syncFrequency: status.syncFrequency,
            isAutoSync: status.isAutoSync,
            // V21.0: 同步进度
            syncProgress: status.progress || null,
            // T-203：调度器上报的真实同步状态（"没跑"和"连着失败"都要一眼看出）
            lastSyncError: status.last_sync_error ?? null,
            lastSyncAttemptAt: status.last_sync_attempt_at ?? null,
            consecutiveSyncFailures: status.consecutive_failures ?? 0,
          });
        } catch (error) {
          console.error('获取同步状态失败:', error);
        }
      },

      // V21.0: 轻量级进度轮询（仅获取分类级进度，不拉取完整配置）
      // V27.0：这里不再吞异常——原来 catch 掉什么都不做，外层 MarketRadar 的
      // pollFails 永远加不起来，POLL_MAX_FAILS=5 形同虚设：后端挂掉时轮询
      // 会安静地一直转，界面却显示"同步中 0/74"。现在让异常穿出去，
      // 由轮询方决定第几次算失败、什么时候停。
      fetchSyncProgress: async () => {
        const progress = await getSyncProgress();
        // T-239：只有"进度真的推进了"才刷新时间戳——10 分钟不动就是疑似中断
        const advanced = progressAdvanceKey(get().syncProgress) !== progressAdvanceKey(progress);
        set({
          isSyncRunning: progress.isRunning,
          syncProgressUpdatedAt: advanced ? Date.now() : get().syncProgressUpdatedAt,
          // V27.0：完成时**保留**最后一份进度快照。原来 isRunning 一变 false 就
          // 置 null，等于把刚拿到的 completed/success/failed 数字扔掉，
          // 界面只剩一句"数据已更新"——哪怕 74 个分类里失败了 40 个。
          syncProgress: progress,
        });
      },

      // ===== V10 增量：双轨搜索与作者权重 =====
      searchResults: [],
      searchLoading: false,
      authorMetadata: {},
      activeAuthorProfile: null,
      isLocalTextImported: {},

      // V10 作者搜索
      authorSearchResults: [],
      authorSearchLoading: false,
      searchedAuthorInfo: null,

      searchBooks: async (query, platform) => {
        // 输入联动搜索竞态守卫：旧请求晚回不许覆盖新词结果
        const seq = ++searchBooksSeq;
        set({ searchLoading: true });
        try {
          // 注意：clientV1 的 responseInterceptor 已将 response.data 解包，
          // 所以 res 直接就是响应体 { success, results, author_metadata }
          const res: any = await clientV1.get('/ranking/search', { params: { query, platform } });
          if (seq !== searchBooksSeq) return;
          const results = Array.isArray(res?.results) ? res.results : [];
          const authorMeta = (res && typeof res === 'object' && res.author_metadata)
            ? res.author_metadata
            : {};
          set({ searchResults: results, authorMetadata: authorMeta, searchLoading: false });
        } catch (error) {
          if (seq !== searchBooksSeq) return;
          console.error('[useRankingStore] searchBooks 失败:', error);
          set({ searchResults: [], searchLoading: false });
        }
      },

      setActiveAuthorProfile: (profile) => set({ activeAuthorProfile: profile }),

      searchAuthor: async (author, platform) => {
        if (!author.trim()) return;
        const seq = ++searchAuthorSeq;
        set({ authorSearchLoading: true });
        try {
          // 单一端点调用：后端通过Playwright无头浏览器实时调用番茄API
          // 不读本地DB缓存，所有数据实时抓取，确保时效性准确性
          const res: any = await clientV1.get('/ranking/search-author', { params: { author, platform } });
          if (seq !== searchAuthorSeq) return;
          const books = Array.isArray(res?.books) ? res.books : [];
          const info = (res && typeof res === 'object' && res.author_info) ? res.author_info : null;
          set({ authorSearchResults: books, searchedAuthorInfo: info, authorSearchLoading: false });
        } catch (error) {
          if (seq !== searchAuthorSeq) return;
          console.error('[useRankingStore] searchAuthor 失败:', error);
          set({ authorSearchResults: [], searchedAuthorInfo: null, authorSearchLoading: false });
        }
      },

      clearAuthorSearch: () => set({ authorSearchResults: [], searchedAuthorInfo: null }),

      // 已下线：后端 upload-fulltext 为 410 空端点，前端不再发起、不再假标记已导入
      uploadFulltext: async () => false,

      // V10 SWR：一键清空所有缓存
      clearCache: () => {
        if (activeAbortController) {
          activeAbortController.abort();
          activeAbortController = null;
        }
        clearRankingCache(); // 清除 rankingApi.ts 的内存缓存
        set({ rankingCache: {}, loadingStates: {}, isBackgroundRefreshing: false });
      },

      // V10 趋势分析：拉取指定分类的历史 AI 分析报告
      fetchHistoricalReports: async (platform, category) => {
        const cacheKey = `${platform}_${category}`;
        set({ reportsLoading: true });
        try {
          const res: any = await clientV1.get('/ranking/trends/history', {
            params: { platform, category },
          });
          const reports = Array.isArray(res?.reports) ? res.reports : [];
          set((state) => ({
            historicalReports: {
              ...state.historicalReports,
              [cacheKey]: reports,
            },
          }));
        } catch (error) {
          console.error('[useRankingStore] 拉取历史分析报告失败:', error);
        } finally {
          set({ reportsLoading: false });
        }
      },

      // V10 趋势分析：生成新的 AI 分析报告（后端幂等持久化）
      generateNewAnalysis: async (platform, category, rankType, gender) => {
        // 只驱动 AI 分析按钮，不复用历史列表的 loading，否则历史区会一直转圈。
        try {
          // V24.0:
          // - force_refresh=true: 用户每次点击按钮强制重新生成，不读今日缓存
          // - analyze_count=30: 全量分析30本（不再截断为15本）
          // - timeout: AI 分析需要 2~5 分钟，必须用 aiTimeout(300s) 而非默认 timeout(60s)
          const res: any = await clientV1.post('/ranking/trends/analyze', null, {
            params: {
              platform,
              category,
              rank_type: rankType || '阅读榜',
              gender: gender || 'male',
              analyze_count: 30,
              force_refresh: true,
            },
            timeout: API_CONFIG.aiTimeout,
          });
          if (res?.success && res?.analysis) {
            // 重新刷新历史列表，将新报告纳入
            await get().fetchHistoricalReports(platform, category);
          }
          return res;
        } catch (error) {
          console.error('[useRankingStore] 生成新分析报告失败:', error);
          throw error;
        }
      },
    }),
    {
      name: 'ranking-storage-v5',
      partialize: (state) => ({
        selectedPlatform: state.selectedPlatform,
        selectedChannel: state.selectedChannel,
        selectedSubCategory: state.selectedSubCategory,
        selectedTimeRange: state.selectedTimeRange,
        // 严禁持久化离线榜单缓存（不写入 rankingCache 到 localStorage）
        // V10 趋势分析：持久化历史报告缓存
        historicalReports: state.historicalReports,
      }),
      onRehydrateStorage: () => (state) => {
        // v9.7 标记 Hydration 完成，防止 fetchRankingData 在 localStorage 恢复前执行
        if (state) {
          state._hasHydrated = true;
          let selectedPlatform = state.selectedPlatform;
          let selectedChannel = state.selectedChannel;

          // 暂时下架的平台不能作为恢复目标：旧 localStorage 里可能还留着红果，
          // 直接回退到番茄，否则选择器是空值、榜单接口也会一直报错。
          if (!isPlatformAvailable(selectedPlatform)) {
            selectedPlatform = normalizeAvailablePlatform(selectedPlatform);
            selectedChannel = 'fanqie-male-read';
            useRankingStore.setState({
              selectedPlatform,
              selectedChannel,
              selectedSubCategory: '',
            });
          }

          // V21.0: 分类自动进入 + 历史分类校验
          // 1) 首次进入（无 localStorage 历史）时 selectedSubCategory 为空
          //    → 自动进入当前频道第一个分类，否则页面无高亮、无数据
          // 2) 从 localStorage 恢复的分类若不属于当前频道子分类（频道结构变更/平台切换）
          //    → 回退到第一个分类，避免"选中一个不存在的分类"
          const platform = (state.platforms || []).find(p => p.id === selectedPlatform);
          const channel = platform?.channels?.find((ch) => ch.id === selectedChannel)
            || platform?.channels?.[0];
          if (channel && channel.id !== selectedChannel) {
            selectedChannel = channel.id;
            useRankingStore.setState({ selectedChannel });
          }
          const validCategories = channel?.subCategories?.map((c) => c.name) || [];
          let category = state.selectedSubCategory;
          if (!category || (validCategories.length > 0 && !validCategories.includes(category))) {
            category = validCategories[0] || '';
            useRankingStore.setState({ selectedSubCategory: category });
          }

          // 延迟执行，确保 store 完全初始化
          setTimeout(() => {
            useRankingStore.getState().fetchRankingData(selectedPlatform, selectedChannel);
            // V10 Action Cascade：Hydration 后也拉取当前分类的历史报告
            if (category) {
              useRankingStore.getState().fetchHistoricalReports(selectedPlatform, category);
            }
          }, 100);
        }
      },
    }
  )
);
