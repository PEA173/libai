/**
 * 热梗 API 客户端
 * 提供热梗预加载、智能推荐、采纳/忽略、热榜查询等功能
 */
import client from './client';

/** 热梗数据类型 */
export interface Meme {
  /** 梗 ID */
  id: string;
  /** 梗内容 */
  content: string;
  /** 梗标题/名称 */
  title: string;
  /** 题材分类 */
  genre: string;
  /** 热度分数 */
  heatScore: number;
  /** 来源平台 */
  source: string;
  /** 创建时间 */
  createdAt: string;
  /** 是否已收藏 */
  isFavorited?: boolean;
  /** 使用次数 */
  usageCount?: number;
  /** 标签列表 */
  tags?: string[];
  /** 适配说明 */
  adaptation?: string;
}

/** 后端原始数据格式 */
interface BackendMeme {
  id: string;
  title: string;
  heat: number;
  source: string;
  rank: number;
  genre_tags: string[];
  suitability_score: number;
  usage_suggestion: string;
  raw_sources: string[];
  collected_at: string;
  status: string;
}

/** 将后端数据转换为前端格式 */
function transformMeme(m: BackendMeme): Meme {
  return {
    id: m.id,
    content: m.usage_suggestion || m.title,
    title: m.title,
    genre: m.genre_tags?.[0] || 'all',
    heatScore: m.heat,
    source: m.source,
    createdAt: m.collected_at,
    tags: m.genre_tags,
  };
}

/** 智能推荐响应 */
export interface MemeSuggestion {
  /** 检测到的剧情类型 */
  detectedContext: string;
  /** 推荐的梗列表 */
  memes: Meme[];
  /** 推荐原因 */
  reason: string;
}

/** 热榜响应 */
export interface HotMemesResponse {
  /** 今日热门梗 */
  today: Meme[];
  /** 本周热门梗 */
  weekly: Meme[];
  /** 分类热门 */
  byGenre: Record<string, Meme[]>;
}

/** 预加载参数 */
export interface PreloadMemesParams {
  /** 题材分类 */
  genre: string;
  /** 预加载数量 */
  limit?: number;
}

/** 智能推荐参数 */
export interface SuggestMemesParams {
  /** 当前上下文内容 */
  context: string;
  /** 题材分类 */
  genre: string;
  /** 最近使用过的梗ID列表 */
  recentUsed?: string[];
}

/** 采纳梗参数 */
export interface AcceptMemeParams {
  /** 梗 ID */
  memeId: string;
  /** 使用上下文 */
  context: string;
  /** 适配后的内容 */
  adapted?: string;
}

/** 忽略梗参数 */
export interface DismissMemeParams {
  /** 梗 ID */
  memeId: string;
  /** 忽略原因 */
  reason?: string;
}

export const memeApi = {
  /**
   * 预加载热梗数据
   * 在编辑器打开时调用，提前缓存可能用到的梗
   */
  preloadMemes: async (genre: string, limit: number = 50) => {
    const res = await client.get('/meme/preload', { params: { genre, limit } }) as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },

  /**
   * 智能推荐梗
   * 根据当前写作上下文推荐适配的梗
   */
  suggestMemes: async (context: string, genre: string, _recentUsed: string[] = []) => {
    const res = await client.post('/meme/suggest', {
      chapter_context: context,
      genre,
      limit: 10,
    }) as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },

  /**
   * 采纳梗
   * 记录用户采纳了某个梗，用于优化推荐算法
   */
  acceptMeme: (memeId: string, context: string, _adapted?: string) =>
    client.post('/meme/accept', {
      meme_id: memeId,
      context,
    }) as Promise<any>,

  /**
   * 忽略梗
   * 记录用户忽略了某个梗，用于优化推荐算法
   */
  dismissMeme: (memeId: string, reason?: string) =>
    client.post('/meme/dismiss', {
      meme_id: memeId,
      reason,
    }) as Promise<any>,

  /**
   * 获取热榜
   * 获取今日/本周热门梗列表
   */
  getHotMemes: async () => {
    const res = await client.get('/meme/hot') as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },

  /**
   * 搜索梗
   * 根据关键词搜索梗
   */
  searchMemes: async (keyword: string, genre?: string, limit: number = 20) => {
    const res = await client.get('/meme/search', {
      params: { keyword, genre, limit },
    }) as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },

  /**
   * 收藏/取消收藏梗
   */
  toggleFavorite: (memeId: string, favorite: boolean) =>
    client.post('/meme/favorite', {
      meme_id: memeId,
      favorite,
    }) as Promise<any>,

  /**
   * 获取收藏列表
   */
  getFavorites: async () => {
    const res = await client.get('/meme/favorites') as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },

  /**
   * 获取题材分类列表
   */
  getGenres: () =>
    client.get('/meme/genres') as Promise<any>,

  /**
   * AI 适配梗文本
   * 根据当前写作语境，使用 AI 自动改写梗文本
   */
  adaptMeme: async (memeText: string, context: string, genre?: string, style?: string) => {
    const res = await client.post('/meme/adapt', {
      meme_text: memeText,
      context,
      genre,
      style,
    }) as any;
    return res;
  },

  /**
   * 强制采集全网热点
   * 无论数据库是否有数据，都会触发实时采集
   */
  collectMemes: async (source?: string) => {
    const res = await client.post('/meme/collect', null, {
      params: { source, limit: 30 },
    }) as any;
    if (res?.data && Array.isArray(res.data)) {
      res.data = res.data.map(transformMeme);
    }
    return res;
  },
};

// Types are already exported above
