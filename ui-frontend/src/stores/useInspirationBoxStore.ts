/**
 * 灵感暂存箱 Store（冻结工程链 MVP）
 * 列表 / 详情 / 搜索 / 反馈 / 魔改 / 转大纲 状态统一
 */
import { create } from 'zustand';
import {
  type InspirationObject,
  type InspirationSearchItem,
  type InspirationStatus,
  createInspiration,
  listInspirations,
  getInspirationDetail,
  appendInspirationEvidence,
  sendInspirationFeedback,
  transformInspiration,
  convertInspirationToOutline,
  searchInspirations,
  benchmarkAnalyze,
  deleteInspiration,
  deleteInspirationsBatch,
} from '@/api/inspirationBox';
import { message } from 'antd';
import { zhErr } from '@/api/client';
import { getGeneBlocks } from '@/api/inspiration';

interface InspirationBoxState {
  // 列表
  items: InspirationObject[];
  total: number;
  loading: boolean;
  keyword: string;
  statusFilter: InspirationStatus | undefined;
  // 详情
  detail: InspirationObject | null;
  detailLoading: boolean;
  // 操作状态
  creating: boolean;
  transforming: boolean;
  converting: boolean;
  analyzingBenchmark: boolean;

  // ===== Actions =====
  fetchList: (params?: { keyword?: string; status?: InspirationStatus }) => Promise<void>;
  fetchDetail: (objectId: string) => Promise<void>;
  createObject: (payload: {
    title: string;
    user_note?: string;
    source_type?: string;
    evidence?: Array<{ raw_text: string; source_work_id?: string; chapter_id?: string }>;
  }) => Promise<string | null>;
  /** AI扫榜/排行榜 +对标：保存对标书为灵感资产（source_type=ranking, usage=fusion）。幂等：同一本书只保存一次 */
  saveRankingBook: (book: {
    book_id: string;
    name: string;
    author?: string;
    category?: string;
    platform?: string;
    heat?: number | null;
    description?: string;
  }) => Promise<'saved' | 'exists' | 'error'>;
  /** 开始对标分析：15 字段市场对标分析（失败保持未分析） */
  analyzeBenchmark: (objectId: string) => Promise<boolean>;
  appendEvidence: (objectId: string, evidence: { raw_text: string; source_work_id?: string; chapter_id?: string }) => Promise<boolean>;
  feedback: (objectId: string, action: string, context?: Record<string, unknown>) => Promise<boolean>;
  transform: (objectId: string, payload: { target_work_id?: string; instruction?: string }) => Promise<boolean>;
  convert: (objectId: string, targetWorkId: string, transformationId?: number) => Promise<boolean>;
  /** 删除单个灵感对象（物理删除，级联清理证据/魔改/反馈/FTS） */
  deleteObject: (objectId: string) => Promise<boolean>;
  /** 批量删除灵感对象（物理删除），返回成功删除条数 */
  deleteObjectsBatch: (objectIds: string[]) => Promise<number>;
  search: (query: string) => Promise<InspirationSearchItem[]>;
  setKeyword: (keyword: string) => void;
  setStatusFilter: (status: InspirationStatus | undefined) => void;
  /** 旧系统一次性迁移（幂等 + 版本标记）：
   * 1. 旧灵感购物车（localStorage inspiration-cart）→ 灵感箱（imported_work/fusion）
   * 2. 旧基因积木（gene-blocks）→ 灵感箱（book_analysis，Asset Picker 可映射为 writing_mechanism 资产）
   * 标记 'fusion-cart-migrated' 防止重复执行 */
  migrateLegacyCart: () => Promise<void>;
}

export const useInspirationBoxStore = create<InspirationBoxState>((set, get) => ({
  items: [],
  total: 0,
  loading: false,
  keyword: '',
  statusFilter: undefined,
  detail: null,
  detailLoading: false,
  creating: false,
  transforming: false,
  converting: false,
  analyzingBenchmark: false,

  fetchList: async (params) => {
    const { keyword: k, statusFilter: s } = get();
    const keyword = params?.keyword !== undefined ? params.keyword : k;
    const status = params?.status !== undefined ? params.status : s;
    set({ loading: true });
    try {
      const res = await listInspirations({
        keyword: keyword || undefined,
        status,
        limit: 100,
      });
      const items = Array.isArray(res?.items) ? res.items : [];
      set({ items, total: typeof res?.total === 'number' ? res.total : items.length });
    } catch (e) {
      message.error(`加载灵感失败：${zhErr(e)}`);
    } finally {
      set({ loading: false });
    }
  },

  fetchDetail: async (objectId) => {
    set({ detailLoading: true });
    try {
      const data = await getInspirationDetail(objectId);
      set({ detail: data });
    } catch (e) {
      message.error(`加载详情失败：${zhErr(e)}`);
    } finally {
      set({ detailLoading: false });
    }
  },

  createObject: async (payload) => {
    set({ creating: true });
    try {
      const res = await createInspiration({
        title: payload.title,
        user_note: payload.user_note,
        source_type: (payload.source_type as 'manual' | 'imported_work' | 'ai_generated' | 'analysis_result' | 'mixed') || 'manual',
        evidence: payload.evidence,
      });
      await get().fetchList();
      return res.id;
    } catch (e) {
      message.error(`收藏失败：${zhErr(e)}`);
      return null;
    } finally {
      set({ creating: false });
    }
  },

  saveRankingBook: async (book) => {
    const SAVED_KEY = 'inspiration-box-ranking-saved';
    const readSaved = (): Set<string> => {
      try {
        return new Set<string>(JSON.parse(localStorage.getItem(SAVED_KEY) || '[]'));
      } catch {
        return new Set<string>();
      }
    };
    if (readSaved().has(book.book_id)) return 'exists';
    try {
      await createInspiration({
        title: `对标：《${book.name}》`,
        source_type: 'ranking',
        usage: 'fusion',
        source_work: book.name,
        user_note: [
          book.author ? `作者：${book.author}` : '',
          book.platform ? `平台：${book.platform}` : '',
          book.category ? `分类：${book.category}` : '',
          book.heat ? `热度：${book.heat}` : '',
          book.description ? `简介：${book.description}` : '',
        ].filter(Boolean).join('\n') || '（来自 AI 扫榜 / 排行榜的融合对标资产）',
      });
      const saved = readSaved();
      saved.add(book.book_id);
      localStorage.setItem(SAVED_KEY, JSON.stringify([...saved]));
      return 'saved';
    } catch (e) {
      message.warning(`保存到灵感资产中心失败：${zhErr(e)}`);
      return 'error';
    }
  },

  analyzeBenchmark: async (objectId) => {
    set({ analyzingBenchmark: true });
    try {
      const res = await benchmarkAnalyze(objectId);
      await get().fetchDetail(objectId);
      await get().fetchList();
      message.success('对标分析完成：已生成 15 字段市场对标资产');
      return Boolean(res?.analysis);
    } catch (e) {
      message.error(`对标分析失败：${zhErr(e)}`);
      return false;
    } finally {
      set({ analyzingBenchmark: false });
    }
  },

  appendEvidence: async (objectId, evidence) => {
    try {
      await appendInspirationEvidence(objectId, evidence);
      await get().fetchDetail(objectId);
      await get().fetchList();
      return true;
    } catch (e) {
      message.error(`追加证据失败：${zhErr(e)}`);
      return false;
    }
  },

  feedback: async (objectId, action, context) => {
    try {
      await sendInspirationFeedback(objectId, action as 'not_relevant' | 'suppress' | 'use' | 'ignore' | 'discard', context);
      await get().fetchList();
      if (get().detail?.id === objectId) {
        await get().fetchDetail(objectId);
      }
      return true;
    } catch (e) {
      message.error(`反馈失败：${zhErr(e)}`);
      return false;
    }
  },

  transform: async (objectId, payload) => {
    set({ transforming: true });
    try {
      await transformInspiration(objectId, payload);
      await get().fetchDetail(objectId);
      message.success('魔改方案已生成（独立变体，原灵感未改动）');
      return true;
    } catch (e) {
      message.error(`魔改失败：${zhErr(e)}`);
      return false;
    } finally {
      set({ transforming: false });
    }
  },

  convert: async (objectId, targetWorkId, transformationId) => {
    set({ converting: true });
    try {
      const res = await convertInspirationToOutline(objectId, {
        target_work_id: targetWorkId,
        transformation_id: transformationId,
      });
      await get().fetchDetail(objectId);
      await get().fetchList();
      message.success(`已加入大纲（大纲 #${res.outline_id}）`);
      return true;
    } catch (e) {
      message.error(`加入大纲失败：${zhErr(e)}`);
      return false;
    } finally {
      set({ converting: false });
    }
  },

  deleteObject: async (objectId) => {
    try {
      await deleteInspiration(objectId);
      // 详情抽屉若是被删对象，同步关闭（由页面调用方处理 UI，这里只清状态）
      if (get().detail?.id === objectId) set({ detail: null });
      await get().fetchList();
      message.success('灵感已删除');
      return true;
    } catch (e) {
      message.error(`删除失败：${zhErr(e)}`);
      return false;
    }
  },

  deleteObjectsBatch: async (objectIds) => {
    if (objectIds.length === 0) return 0;
    try {
      const res = await deleteInspirationsBatch(objectIds);
      const deleted = typeof res?.deleted === 'number' ? res.deleted : 0;
      const notFound = Array.isArray(res?.not_found) ? res.not_found : [];
      // 被删详情对象清状态
      const curDetail = get().detail;
      if (curDetail && objectIds.includes(curDetail.id)) set({ detail: null });
      await get().fetchList();
      if (notFound.length > 0 && deleted === 0) {
        message.warning(`所选灵感均已不存在（${notFound.length} 条）`);
      } else if (deleted > 0) {
        message.success(`已删除 ${deleted} 条灵感${notFound.length > 0 ? `（${notFound.length} 条不存在）` : ''}`);
      }
      return deleted;
    } catch (e) {
      message.error(`批量删除失败：${zhErr(e)}`);
      return 0;
    }
  },

  search: async (query) => {
    try {
      const res = await searchInspirations({ query, limit: 8 });
      return Array.isArray(res?.items) ? res.items : [];
    } catch (e) {
      message.error(`搜索失败：${zhErr(e)}`);
      return [];
    }
  },

  setKeyword: (keyword) => {
    set({ keyword });
    void get().fetchList({ keyword });
  },

  setStatusFilter: (status) => {
    set({ statusFilter: status });
    void get().fetchList({ status });
  },

  migrateLegacyCart: async () => {
    const MIGRATED_KEY = 'inspiration-cart-migrated-v1';
    const FUSION_MIGRATED_KEY = 'fusion-cart-migrated';
    try {
      // 版本标记幂等：任一标记存在即视为已完成（两个标记同时写，防旧版本回退遗漏）
      if (localStorage.getItem(MIGRATED_KEY) || localStorage.getItem(FUSION_MIGRATED_KEY)) return;
      const raw = localStorage.getItem('inspiration-cart') || '[]';
      let cart: Array<{ name?: string; author?: string; category?: string; platform?: string; heat?: number; description?: string }> = [];
      try {
        cart = JSON.parse(raw);
      } catch {
        localStorage.setItem(MIGRATED_KEY, '1');
        localStorage.setItem(FUSION_MIGRATED_KEY, '1');
        return;
      }
      if (!Array.isArray(cart) || cart.length === 0) {
        localStorage.setItem(MIGRATED_KEY, '1');
        localStorage.setItem(FUSION_MIGRATED_KEY, '1');
        return;
      }
      let ok = 0;
      for (const b of cart) {
        if (!b?.name) continue;
        try {
          await createInspiration({
            title: `对标：《${b.name}》`,
            source_type: 'imported_work',
            usage: 'fusion',
            source_work: b.name,
            user_note: [
              b.author ? `作者：${b.author}` : '',
              b.platform ? `平台：${b.platform}` : '',
              b.category ? `分类：${b.category}` : '',
              b.heat ? `热度：${b.heat}` : '',
              b.description ? `简介：${b.description}` : '',
            ].filter(Boolean).join('\n'),
          });
          ok++;
        } catch {
          // 单条失败不阻塞整体，未打标记下次刷新重试
        }
      }
      // 旧基因积木（gene-blocks）→ 灵感箱 book_analysis 对象（可被 Asset Picker 拆为 writing_mechanism 资产）
      try {
        const box = await getGeneBlocks();
        const blocks = Array.isArray(box?.blocks) ? box.blocks : [];
        if (blocks.length > 0) {
          // 按书聚合：每本书的基因块合并为一条「拆书分析」灵感
          const byBook = new Map<string, typeof blocks>();
          for (const b of blocks) {
            const key = b.source_book_id || b.source_book_name || '拆书';
            if (!byBook.has(key)) byBook.set(key, []);
            byBook.get(key)!.push(b);
          }
          let geneOk = 0;
          for (const [bookKey, bookBlocks] of byBook) {
            try {
              const lines = bookBlocks.map((b) =>
                `【${b.dimension}·${b.feature_label}】${b.description || b.core_tag || ''}${b.sample_text ? `（原文：${b.sample_text.slice(0, 40)}）` : ''}`
              );
              await createInspiration({
                title: `拆书基因：《${bookKey}》`,
                source_type: 'book_analysis',
                usage: 'fusion',
                source_work: bookKey,
                user_note: lines.join('\n'),
              });
              geneOk++;
            } catch {
              // 单条失败不阻塞整体
            }
          }
          ok += geneOk;
        }
      } catch {
        // 基因积木迁移失败不影响购物车迁移
      }
      if (ok > 0) {
        localStorage.setItem(MIGRATED_KEY, '1');
        localStorage.setItem(FUSION_MIGRATED_KEY, '1');
        message.success(`灵感资产中心已就绪（购物车 ${cart.length} 本对标书 + 基因积木），可在灵感箱「选择资产」进入融合工作台`);
      } else {
        // 全部失败不标记，下次刷新重试
      }
    } catch {
      // 迁移失败静默，不阻塞灵感箱使用
    }
  },
}));
