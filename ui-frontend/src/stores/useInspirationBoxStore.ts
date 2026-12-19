/**
 * 灵感暂存箱 Store（冻结工程链 MVP）
 * 列表 / 详情 / 搜索 / 反馈 / 魔改 / 转大纲 状态统一
 *
 * 2026-12-19 整批：过滤（状态/来源/用途/已使用/关键词）全下推后端 + 分页
 * 加载更多；页签/来源计数以后端 counts 为准（不再受 100 条截断）；扫榜查重
 * 走后端 external_id 幂等（删后可再收、换浏览器不重复）；对标分析 loading
 * 按条目 id；去向多值回写（recordUsage）。
 */
import { create } from 'zustand';
import {
  type CreateInspirationResult,
  type InspirationFeedbackAction,
  type InspirationObject,
  type InspirationSearchItem,
  type InspirationSourceType,
  type InspirationStatus,
  type InspirationTabCounts,
  batchInspirationFeedback,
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
  reinterpretInspiration,
  updateInspiration,
} from '@/api/inspirationBox';
import { message } from 'antd';
import { zhErr } from '@/api/client';
import { getGeneBlocks } from '@/api/inspiration';

export interface InspirationListFilters {
  keyword: string;
  status: InspirationStatus | undefined;
  source: string;
  usage: string;
  used: boolean;
  order: 'created' | 'updated';
}

const PAGE_SIZE = 50;

interface InspirationBoxState {
  items: InspirationObject[];
  total: number;
  counts: InspirationTabCounts | null;
  sourceCounts: Record<string, number>;
  loading: boolean;
  loadingMore: boolean;
  filters: InspirationListFilters;
  keyword: string;
  statusFilter: InspirationStatus | undefined;
  detail: InspirationObject | null;
  detailLoading: boolean;
  creating: boolean;
  transforming: boolean;
  converting: boolean;
  /** 正在对标分析的条目 id 集合（按条 loading，不再全局锁死所有卡） */
  analyzingIds: Record<string, boolean>;
  analyzingBenchmark: boolean;

  fetchList: (params?: Partial<InspirationListFilters> & { append?: boolean }) => Promise<void>;
  loadMore: () => Promise<void>;
  /** 只刷新计数（左栏分类计数，不动当前列表） */
  fetchCounts: () => Promise<void>;
  fetchDetail: (objectId: string) => Promise<void>;
  createObject: (payload: {
    title: string;
    user_note?: string;
    source_type?: string;
    source_work?: string;
    external_id?: string;
    evidence?: Array<{ raw_text: string; source_work_id?: string; chapter_id?: string }>;
  }) => Promise<CreateInspirationResult | null>;
  /** AI扫榜/排行榜 +对标：幂等真源在后端 external_id={platform}:{book_id} */
  saveRankingBook: (book: {
    book_id: string;
    name: string;
    author?: string;
    category?: string;
    platform?: string;
    heat?: number | null;
    description?: string;
  }) => Promise<'saved' | 'exists' | 'error'>;
  analyzeBenchmark: (objectId: string) => Promise<boolean>;
  appendEvidence: (objectId: string, evidence: { raw_text: string; source_work_id?: string; chapter_id?: string }) => Promise<boolean>;
  feedback: (objectId: string, action: InspirationFeedbackAction, context?: Record<string, unknown>) => Promise<boolean>;
  /** 回写去向（多值）：incubate/fusion/outline/transform 都算已使用 */
  recordUsage: (objectId: string, usage: string, extra?: Record<string, unknown>) => Promise<boolean>;
  batchFeedback: (objectIds: string[], action: 'suppress' | 'restore' | 'dormant') => Promise<number>;
  updateObject: (objectId: string, payload: { title?: string; user_note?: string }) => Promise<boolean>;
  reinterpret: (objectId: string) => Promise<boolean>;
  transform: (objectId: string, payload: { target_work_id?: string; instruction?: string }) => Promise<boolean>;
  convert: (objectId: string, targetWorkId: string, transformationId?: number, useTransformation?: boolean) => Promise<boolean>;
  deleteObject: (objectId: string) => Promise<boolean>;
  deleteObjectsBatch: (objectIds: string[]) => Promise<number>;
  search: (query: string) => Promise<InspirationSearchItem[]>;
  setKeyword: (keyword: string) => void;
  setStatusFilter: (status: InspirationStatus | undefined) => void;
  /** 旧系统一次性迁移（幂等标记 + 每条 external_id 后端幂等兜底） */
  migrateLegacyCart: () => Promise<void>;
}

export const useInspirationBoxStore = create<InspirationBoxState>((set, get) => ({
  items: [],
  total: 0,
  counts: null,
  sourceCounts: {},
  loading: false,
  loadingMore: false,
  filters: { keyword: '', status: undefined, source: '', usage: '', used: false, order: 'updated' },
  keyword: '',
  statusFilter: undefined,
  detail: null,
  detailLoading: false,
  creating: false,
  transforming: false,
  converting: false,
  analyzingIds: {},
  analyzingBenchmark: false,

  fetchList: async (params) => {
    const append = params?.append === true;
    const filters: InspirationListFilters = { ...get().filters, ...params };
    delete (filters as { append?: boolean }).append;
    set({
      filters,
      keyword: filters.keyword,
      statusFilter: filters.status,
      loading: !append,
      loadingMore: append,
    });
    try {
      const res = await listInspirations({
        keyword: filters.keyword || undefined,
        status: filters.status,
        source_type: filters.source || undefined,
        usage: filters.usage || undefined,
        used: filters.used || undefined,
        order: filters.order,
        limit: PAGE_SIZE,
        offset: append ? get().items.length : 0,
      });
      const page = Array.isArray(res?.items) ? res.items : [];
      set({
        items: append ? [...get().items, ...page] : page,
        total: typeof res?.total === 'number' ? res.total : page.length,
        counts: res?.counts ?? get().counts,
        sourceCounts: res?.source_counts ?? get().sourceCounts,
      });
    } catch (e) {
      message.error(`加载灵感失败：${zhErr(e)}`);
    } finally {
      set({ loading: false, loadingMore: false });
    }
  },

  loadMore: async () => {
    if (get().loadingMore || get().items.length >= get().total) return;
    await get().fetchList({ append: true });
  },

  fetchCounts: async () => {
    try {
      const res = await listInspirations({ limit: 1 });
      set({
        counts: res?.counts ?? get().counts,
        sourceCounts: res?.source_counts ?? get().sourceCounts,
      });
    } catch {
      /* 计数失败不打扰：左栏不出数 */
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
        source_type: (payload.source_type as InspirationSourceType) || 'manual',
        source_work: payload.source_work,
        external_id: payload.external_id,
        evidence: payload.evidence,
      });
      await get().fetchList();
      return res;
    } catch (e) {
      message.error(`收藏失败：${zhErr(e)}`);
      return null;
    } finally {
      set({ creating: false });
    }
  },

  saveRankingBook: async (book) => {
    try {
      const res = await createInspiration({
        title: `对标：《${book.name}》`,
        source_type: 'ranking',
        usage: 'fusion',
        source_work: book.name,
        external_id: `${book.platform || 'unknown'}:${book.book_id}`,
        user_note: [
          book.author ? `作者：${book.author}` : '',
          book.platform ? `平台：${book.platform}` : '',
          book.category ? `分类：${book.category}` : '',
          book.heat ? `热度：${book.heat}` : '',
          book.description ? `简介：${book.description}` : '',
        ].filter(Boolean).join('\n') || '（来自 AI 扫榜 / 排行榜的融合对标资产）',
      });
      void get().fetchCounts();
      return res.exists ? 'exists' : 'saved';
    } catch (e) {
      message.warning(`保存到灵感资产中心失败：${zhErr(e)}`);
      return 'error';
    }
  },

  analyzeBenchmark: async (objectId) => {
    set((st) => ({
      analyzingIds: { ...st.analyzingIds, [objectId]: true },
      analyzingBenchmark: true,
    }));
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
      set((st) => {
        const next = { ...st.analyzingIds };
        delete next[objectId];
        return { analyzingIds: next, analyzingBenchmark: Object.keys(next).length > 0 };
      });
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
      await sendInspirationFeedback(objectId, action, context);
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

  recordUsage: async (objectId, usage, extra) => {
    return get().feedback(objectId, 'use', { usage, ...extra });
  },

  batchFeedback: async (objectIds, action) => {
    if (objectIds.length === 0) return 0;
    try {
      const res = await batchInspirationFeedback(objectIds, action);
      await get().fetchList();
      return res.updated;
    } catch (e) {
      message.error(`批量操作失败：${zhErr(e)}`);
      return 0;
    }
  },

  updateObject: async (objectId, payload) => {
    try {
      await updateInspiration(objectId, payload);
      await get().fetchList();
      if (get().detail?.id === objectId) {
        await get().fetchDetail(objectId);
      }
      message.success('已保存');
      return true;
    } catch (e) {
      message.error(`保存失败：${zhErr(e)}`);
      return false;
    }
  },

  reinterpret: async (objectId) => {
    try {
      await reinterpretInspiration(objectId);
      await get().fetchDetail(objectId);
      await get().fetchList();
      message.success('AI 理解已更新');
      return true;
    } catch (e) {
      message.error(`重新理解失败：${zhErr(e)}`);
      return false;
    }
  },

  transform: async (objectId, payload) => {
    set({ transforming: true });
    try {
      await transformInspiration(objectId, payload);
      await get().fetchDetail(objectId);
      await get().fetchList();
      message.success('魔改方案已生成（独立变体，原灵感未改动）');
      return true;
    } catch (e) {
      message.error(`魔改失败：${zhErr(e)}`);
      return false;
    } finally {
      set({ transforming: false });
    }
  },

  convert: async (objectId, targetWorkId, transformationId, useTransformation) => {
    set({ converting: true });
    try {
      const res = await convertInspirationToOutline(objectId, {
        target_work_id: targetWorkId,
        transformation_id: transformationId,
        use_transformation: useTransformation,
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
    void get().fetchList({ keyword });
  },

  setStatusFilter: (status) => {
    void get().fetchList({ status });
  },

  migrateLegacyCart: async () => {
    const MIGRATED_KEY = 'inspiration-cart-migrated-v1';
    const FUSION_MIGRATED_KEY = 'fusion-cart-migrated';
    try {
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
            source_type: 'ranking',
            usage: 'fusion',
            source_work: b.name,
            external_id: `legacy-cart:${b.platform || 'unknown'}:${b.name}`,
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
      try {
        const box = await getGeneBlocks();
        const blocks = Array.isArray(box?.blocks) ? box.blocks : [];
        if (blocks.length > 0) {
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
                external_id: `legacy-gene:${bookKey}`,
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
      }
    } catch {
      // 迁移失败静默，不阻塞灵感箱使用
    }
  },
}));
