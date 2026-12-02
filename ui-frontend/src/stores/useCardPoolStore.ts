/**
 * useCardPoolStore - 动态卡池 + 生成/质量/反馈记录（孵化中心 Phase 3/4/7/9）
 *
 * 四层池：素材池(material) → 候选池(candidate) → 可用池(available) → 用户池(user)。
 * 来源：AI 生成 / 扫榜分析 / 拆书分析 / 排行榜分析 / 用户收藏 / 内置种子。
 * 记录：使用次数 / 用户采用 / 成功反馈 / 权重调整接口（weight 仅保留数值，
 * 权重算法未冻结——规则 168，禁止硬编码评级/淘汰/概率公式）。
 *
 * 数据全部 IndexedDB 持久化（CARD_POOL / GENERATION_RECORDS /
 * QUALITY_RECORDS / FEEDBACK_RECORDS），与孵化项目数据分离（全局共享）。
 */
import { create } from 'zustand';
import { STORES, getAll, put, putBatch, remove } from '@/utils/idb';
import type {
  PoolCard,
  GenerationRecord,
  QualityCheckRecord,
  FeedbackRecord,
  CardPoolLayer,
} from '@/types/cardPool';
import { seedCards } from '@/utils/cardEngine';

function genId(prefix: string): string {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

function nowISO(): string {
  return new Date().toISOString();
}

interface CardPoolState {
  cards: PoolCard[];
  generationRecords: GenerationRecord[];
  qualityRecords: QualityCheckRecord[];
  feedbackRecords: FeedbackRecord[];
  isLoaded: boolean;
  loadAll: () => Promise<void>;
  /** 首次初始化：池为空时写入内置种子卡（source=seed） */
  initSeeds: () => Promise<void>;
  /** 新增卡片（默认进素材池，也可显式指定目标层如 available） */
  addCards: (cards: Array<Omit<PoolCard, 'id' | 'stats' | 'layer' | 'created_at' | 'updated_at'> & { layer?: CardPoolLayer }>) => Promise<void>;
  /** 卡片流转（素材→候选→可用→用户，向上流转） */
  promoteCard: (cardId: string, toLayer: CardPoolLayer) => Promise<void>;
  /** 从池中移除卡片 */
  removeCard: (cardId: string) => Promise<void>;
  /** 权重调整接口（未冻结：仅数值增减，后续可替换为学习算法） */
  adjustWeight: (cardId: string, delta: number) => Promise<void>;
  /** 抽卡命中：used + 1 */
  recordCardUse: (cardId: string) => Promise<void>;
  /** 用户采用：adopted + 1（成功反馈与采用合并记录） */
  recordCardAdopt: (cardId: string, projectId: string) => Promise<void>;
  /** 成功反馈：success + 1 */
  recordCardSuccess: (cardId: string) => Promise<void>;
  /** 反馈记录（候选拒绝等） */
  addFeedback: (record: Omit<FeedbackRecord, 'id' | 'created_at'>) => Promise<void>;
  /** 生成记录（抽卡/融合/孵化/AI 助手/质量检查全量留痕） */
  addGenerationRecord: (record: Omit<GenerationRecord, 'id' | 'created_at'>) => Promise<void>;
  /** 质量检查记录 */
  addQualityRecord: (record: Omit<QualityCheckRecord, 'id' | 'created_at'>) => Promise<void>;
}

export const useCardPoolStore = create<CardPoolState>((set, get) => ({
  cards: [],
  generationRecords: [],
  qualityRecords: [],
  feedbackRecords: [],
  isLoaded: false,

  loadAll: async () => {
    try {
      const [cards, generationRecords, qualityRecords, feedbackRecords] = await Promise.all([
        getAll<PoolCard>(STORES.CARD_POOL),
        getAll<GenerationRecord>(STORES.GENERATION_RECORDS),
        getAll<QualityCheckRecord>(STORES.QUALITY_RECORDS),
        getAll<FeedbackRecord>(STORES.FEEDBACK_RECORDS),
      ]);
      cards.sort((a, b) => b.created_at.localeCompare(a.created_at));
      set({ cards, generationRecords, qualityRecords, feedbackRecords, isLoaded: true });
      if (cards.length === 0) {
        await get().initSeeds();
      }
    } catch (err) {
      console.error('卡池数据加载失败:', err);
      set({ isLoaded: true });
    }
  },

  initSeeds: async () => {
    const seeds = seedCards();
    await putBatch<PoolCard>(STORES.CARD_POOL, seeds);
    set((s) => ({ cards: [...seeds, ...s.cards] }));
  },

  addCards: async (input) => {
    const now = nowISO();
    const cards: PoolCard[] = input.map((c) => ({
      ...c,
      id: genId('card'),
      stats: { used: 0, adopted: 0, success: 0 },
      layer: (c.layer ?? 'material') as CardPoolLayer,
      created_at: now,
      updated_at: now,
    }));
    await putBatch<PoolCard>(STORES.CARD_POOL, cards);
    set((s) => ({ cards: [...cards, ...s.cards] }));
  },

  promoteCard: async (cardId, toLayer) => {
    const card = get().cards.find((c) => c.id === cardId);
    if (!card) return;
    const next = { ...card, layer: toLayer, updated_at: nowISO() };
    await put<PoolCard>(STORES.CARD_POOL, next);
    set((s) => ({ cards: s.cards.map((c) => (c.id === cardId ? next : c)) }));
  },

  removeCard: async (cardId) => {
    await remove(STORES.CARD_POOL, cardId);
    set((s) => ({ cards: s.cards.filter((c) => c.id !== cardId) }));
  },

  adjustWeight: async (cardId, delta) => {
    const card = get().cards.find((c) => c.id === cardId);
    if (!card) return;
    const next = { ...card, weight: Math.max(0.1, card.weight + delta), updated_at: nowISO() };
    await put<PoolCard>(STORES.CARD_POOL, next);
    set((s) => ({ cards: s.cards.map((c) => (c.id === cardId ? next : c)) }));
  },

  recordCardUse: async (cardId) => {
    const card = get().cards.find((c) => c.id === cardId);
    if (!card) return;
    const next = {
      ...card,
      stats: { ...card.stats, used: card.stats.used + 1 },
      updated_at: nowISO(),
    };
    await put<PoolCard>(STORES.CARD_POOL, next);
    set((s) => ({ cards: s.cards.map((c) => (c.id === cardId ? next : c)) }));
  },

  recordCardAdopt: async (cardId, projectId) => {
    const card = get().cards.find((c) => c.id === cardId);
    if (!card) return;
    const next = {
      ...card,
      stats: { ...card.stats, adopted: card.stats.adopted + 1 },
      updated_at: nowISO(),
    };
    await put<PoolCard>(STORES.CARD_POOL, next);
    set((s) => ({ cards: s.cards.map((c) => (c.id === cardId ? next : c)) }));
    await get().addFeedback({
      project_id: projectId,
      kind: 'card_adopt',
      target_id: cardId,
    });
  },

  recordCardSuccess: async (cardId) => {
    const card = get().cards.find((c) => c.id === cardId);
    if (!card) return;
    const next = {
      ...card,
      stats: { ...card.stats, success: card.stats.success + 1 },
      updated_at: nowISO(),
    };
    await put<PoolCard>(STORES.CARD_POOL, next);
    set((s) => ({ cards: s.cards.map((c) => (c.id === cardId ? next : c)) }));
  },

  addFeedback: async (record) => {
    const full: FeedbackRecord = { ...record, id: genId('fb'), created_at: nowISO() };
    await put<FeedbackRecord>(STORES.FEEDBACK_RECORDS, full);
    set((s) => ({ feedbackRecords: [full, ...s.feedbackRecords] }));
  },

  addGenerationRecord: async (record) => {
    const full: GenerationRecord = { ...record, id: genId('gen'), created_at: nowISO() };
    await put<GenerationRecord>(STORES.GENERATION_RECORDS, full);
    set((s) => ({ generationRecords: [full, ...s.generationRecords] }));
  },

  addQualityRecord: async (record) => {
    const full: QualityCheckRecord = { ...record, id: genId('qc'), created_at: nowISO() };
    await put<QualityCheckRecord>(STORES.QUALITY_RECORDS, full);
    set((s) => ({ qualityRecords: [full, ...s.qualityRecords] }));
  },
}));
