/**
 * thesisEngine - AI 选题探索随机组合引擎
 *
 * 三种模式（与作品孵化中心方案对齐）：
 * - pure_random  完全随机：全词库按推荐权重抽样，不参考关联图谱
 * - associated   关联随机（默认）：随机选种子 → 沿关联图谱（强>中>弱）扩展
 * - directed     定向随机：以用户锁定项为锚点，围绕锁定项生成关联组合
 *
 * 图谱驱动：节点（适配频道/分类/市场活跃度/新颖度/推荐权重）+
 * 边（强关联/中关联/弱关联/冲突）。未显式声明的组合关系按
 * 「同频道同分类 → 弱关联」自动推导；频道不适配直接过滤。
 * 市场活跃度（marketHeat）可注入后端「市场特征关联库」统计结果，
 * 使推荐权重随真实榜单热度浮动。
 */
import {
  CORE_GENRES,
  KEY_TAGS,
  ASSOCIATION_EDGES,
  channelName,
  type ChannelKey,
  type LexiconGenre,
  type LexiconTag,
  type RelationStrength,
} from '@/constants/creationLexicon';

export type ThesisMode = 'pure_random' | 'associated' | 'directed';

export interface ThesisParams {
  mode: ThesisMode;
  channel: ChannelKey | '';
  category?: string;
  /** 定向随机/关联随机时用户已锁定的流派（🔒） */
  lockedGenres: string[];
  /** 定向随机/关联随机时用户已锁定的标签 */
  lockedTags: string[];
  /** 目标流派数（默认 3） */
  genreCount?: number;
  /** 目标标签数（默认 4） */
  tagCount?: number;
  /** 市场特征关联库注入：{ 节点名: 热度 0-100 }（来自排行榜统计，可缺省） */
  marketHeat?: Record<string, number>;
  /** 参考样本数（市场特征关联库的统计样本量，缺省 0） */
  sampleCount?: number;
  /** 随机种子（测试可注入，缺省用 Math.random） */
  random?: () => number;
}

export interface ThesisMetrics {
  /** 市场关联度 0-100：组合内节点市场热度均值（静态权重 + 榜单热度） */
  marketAffinity: number;
  /** 组合新颖度 0-100：组合内节点新颖度均值 */
  novelty: number;
  /** 冲突风险：组合内冲突边 / 频道错配判定 */
  conflictRisk: '低' | '中' | '高';
  /** 内部关联度 0-100：组合内强/中/弱关联边的加权占比 */
  relatedScore: number;
  /** 参考样本数（市场数据提供的同分类样本量） */
  sampleCount: number;
}

export interface ThesisCombination {
  id: string;
  genres: string[];
  tags: string[];
  metrics: ThesisMetrics;
  /** 来源依据（用户手动选择 / AI扫榜推荐 / 排行榜数据 / 关联随机 / AI综合推荐） */
  sources: string[];
}

interface EdgeIndex {
  byId: Record<string, Array<{ target: string; rel: RelationStrength }>>;
}

const REL_SCORE: Record<RelationStrength, number> = {
  strong: 1,
  medium: 0.6,
  weak: 0.25,
  conflict: -1,
};

/** 生成组合 id（时间戳 + 随机） */
function genId(): string {
  return `tc_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** 节点名 → id 的映射（流派/标签统一空间） */
function buildNodeMaps() {
  const nameToId: Record<string, string> = {};
  CORE_GENRES.forEach((g) => {
    nameToId[g.name] = g.id;
  });
  KEY_TAGS.forEach((t) => {
    nameToId[t.name] = t.id;
  });
  return nameToId;
}

/** 构建边索引（双向），返回 { byId, names } */
function buildEdgeIndex() {
  const byId: EdgeIndex['byId'] = {};
  const nameToId = buildNodeMaps();
  const seen = new Set<string>();
  for (const edge of ASSOCIATION_EDGES) {
    const a = nameToId[edge.a] ?? edge.a;
    const b = nameToId[edge.b] ?? edge.b;
    const key = [a, b].sort().join('|');
    if (seen.has(key)) continue; // 去重，先声明者优先
    seen.add(key);
    (byId[a] ??= []).push({ target: b, rel: edge.rel });
    (byId[b] ??= []).push({ target: a, rel: edge.rel });
  }
  return { byId, nameToId };
}

let edgeIndexCache: ReturnType<typeof buildEdgeIndex> | null = null;
function getEdgeIndex() {
  if (!edgeIndexCache) edgeIndexCache = buildEdgeIndex();
  return edgeIndexCache;
}

/** 流派/标签是否适配频道 */
function fitsChannel(node: { channels: ChannelKey[] }, channel: ChannelKey | ''): boolean {
  if (!channel) return true;
  return node.channels.includes(channel);
}

/** 流派/标签是否适配分类（未声明分类 = 全适配） */
function fitsCategory(
  node: { categories?: string[] },
  category?: string
): boolean {
  if (!category || !node.categories || node.categories.length === 0) return true;
  return node.categories.includes(category);
}

/** 两节点间的声明关系（无声明返回 undefined） */
function relationBetween(aId: string, bId: string): RelationStrength | undefined {
  const { byId } = getEdgeIndex();
  const list = byId[aId];
  if (!list) return undefined;
  const hit = list.find((e) => e.target === bId);
  return hit?.rel;
}

/** 自动推导关系：同频道同分类 → weak，否则 undefined */
function derivedRelation(
  a: LexiconGenre | LexiconTag | undefined,
  b: LexiconGenre | LexiconTag | undefined
): RelationStrength | undefined {
  if (!a || !b) return undefined;
  const aCats = 'categories' in a ? a.categories ?? [] : [];
  const bCats = 'categories' in b ? b.categories ?? [] : [];
  const sharedCats = aCats.filter((c) => bCats.includes(c));
  const sharedChannel = a.channels.some((c) => b.channels.includes(c));
  if (sharedChannel && sharedCats.length > 0) return 'weak';
  return undefined;
}

/** 计算组合内所有节点对的关系分（-1 ~ 1） */
function pairScores(genreIds: string[], tagIds: string[]): number[] {
  const scores: number[] = [];
  const all = [...genreIds, ...tagIds];
  const nodes = new Map<string, LexiconGenre | LexiconTag>();
  CORE_GENRES.forEach((g) => nodes.set(g.id, g));
  KEY_TAGS.forEach((t) => nodes.set(t.id, t));
  for (let i = 0; i < all.length; i++) {
    for (let j = i + 1; j < all.length; j++) {
      const a = nodes.get(all[i]);
      const b = nodes.get(all[j]);
      if (!a || !b) continue;
      const rel = relationBetween(all[i], all[j]) ?? derivedRelation(a, b);
      scores.push(rel ? REL_SCORE[rel] : 0);
    }
  }
  return scores;
}

/** 节点权重 = 基础推荐权重 × 频道适配 + 市场热度加成 */
function nodeWeight(
  node: LexiconGenre | LexiconTag,
  channel: ChannelKey | '',
  marketHeat: Record<string, number>
): number {
  let w = node.weight;
  // 精确适配频道加成 10%，泛频道（both）小幅度
  if (channel && node.channels.includes(channel)) {
    w += node.channels.length === 1 ? 10 : 4;
  }
  // 市场特征关联库注入：同名节点热度直接加成（0-100 → 0-20）
  const heat = marketHeat[node.name];
  if (heat != null && heat > 0) {
    w += Math.min(20, Math.round(heat / 5));
  }
  return Math.max(0, w);
}

/** 按权重随机抽 1 个（返回索引） */
function weightedPick<T>(items: T[], weights: number[], random: () => number): T {
  const total = weights.reduce((s, w) => s + Math.max(0, w), 0);
  let r = random() * (total || 1);
  for (let i = 0; i < items.length; i++) {
    r -= Math.max(0, weights[i]);
    if (r <= 0) return items[i];
  }
  return items[items.length - 1];
}

function shuffle<T>(arr: T[], random: () => number): T[] {
  const copy = [...arr];
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

/** 从候选池按「关联优先 + 权重」补足到 targetCount */
function pickAssociates(
  seeds: string[],
  pool: LexiconGenre[],
  channel: ChannelKey | '',
  marketHeat: Record<string, number>,
  targetCount: number,
  random: () => number,
  preferStrong: boolean
): string[] {
  const chosen = [...seeds];
  const chosenSet = new Set(chosen);
  const remaining: LexiconGenre[] = pool.filter((g) => !chosenSet.has(g.id));

  while (chosen.length < targetCount && remaining.length > 0) {
    // 评分：与已选节点的最好关系分（strong=1 / medium=0.6 / weak=0.25）加权
    const scored = remaining.map((g) => {
      let best = 0;
      for (const cid of chosenSet) {
        const rel = relationBetween(g.id, cid) ?? derivedRelation(g, GENRE_BY_ID_LOOKUP(cid));
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      const weight = nodeWeight(g, channel, marketHeat);
      // 关联优先：声明关系加分；preferStrong 时强关联翻倍
      const assocBoost = best > 0 ? (preferStrong ? best * 60 : best * 30) : 0;
      return { g, score: weight + assocBoost };
    });
    scored.sort((x, y) => y.score - x.score);
    // 从前 6 名中按权重随机，避免每次都取同一批
    const top = scored.slice(0, Math.min(6, scored.length));
    const pick = weightedPick(
      top.map((s) => s.g),
      top.map((s) => Math.max(1, s.score)),
      random
    );
    chosen.push(pick.id);
    chosenSet.add(pick.id);
    const idx = remaining.findIndex((r) => r.id === pick.id);
    if (idx >= 0) remaining.splice(idx, 1);
  }
  return chosen.slice(0, targetCount);
}

function GENRE_BY_ID_LOOKUP(id: string): LexiconGenre | undefined {
  return CORE_GENRES.find((g) => g.id === id);
}

/** 标签选取：关联优先（与已选流派有关系/同分类）+ 权重 */
function pickTags(
  genres: string[],
  channel: ChannelKey | '',
  category: string | undefined,
  marketHeat: Record<string, number>,
  targetCount: number,
  random: () => number,
  lockedTagIds: string[] = []
): string[] {
  const pool = KEY_TAGS.filter((t) => fitsChannel(t, channel) && fitsCategory(t, category));
  const chosen: string[] = [...lockedTagIds];
  const chosenSet = new Set(chosen);
  const remaining = pool.filter((t) => !chosenSet.has(t.id));

  while (chosen.length < targetCount && remaining.length > 0) {
    const scored = remaining.map((t) => {
      let best = 0;
      for (const gid of genres) {
        const rel = relationBetween(t.id, gid) ?? derivedRelation(t, GENRE_BY_ID_LOOKUP(gid));
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      // 已选标签间的关联
      for (const tid of chosenSet) {
        const rel = relationBetween(t.id, tid);
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      const weight = nodeWeight(t, channel, marketHeat);
      return { t, score: weight + (best > 0 ? best * 25 : 0) };
    });
    scored.sort((x, y) => y.score - x.score);
    const top = scored.slice(0, Math.min(6, scored.length));
    const pick = weightedPick(
      top.map((s) => s.t),
      top.map((s) => Math.max(1, s.score)),
      random
    );
    chosen.push(pick.id);
    chosenSet.add(pick.id);
    const idx = remaining.findIndex((r) => r.id === pick.id);
    if (idx >= 0) remaining.splice(idx, 1);
  }
  return chosen.slice(0, targetCount);
}

/** 计算组合指标 */
function computeMetrics(
  genreIds: string[],
  tagIds: string[],
  marketHeat: Record<string, number>,
  sampleCount: number
): ThesisMetrics {
  const scores = pairScores(genreIds, tagIds);
  const positive = scores.filter((s) => s > 0);
  const negative = scores.filter((s) => s < 0);
  const relatedScore = scores.length
    ? Math.round(
        ((positive.reduce((s, v) => s + v, 0) / scores.length) * 100 +
          (positive.length / scores.length) * 20) /
          1.2
      )
    : 50;
  const conflictRisk: ThesisMetrics['conflictRisk'] =
    negative.length > 0
      ? negative.length >= 2
        ? '高'
        : '中'
      : relatedScore >= 55
        ? '低'
        : '中';

  const allNodes = [
    ...genreIds.map((id) => GENRE_BY_ID_LOOKUP(id)),
    ...tagIds.map((id) => KEY_TAGS.find((t) => t.id === id)),
  ].filter(Boolean) as Array<LexiconGenre | LexiconTag>;

  const novelty = allNodes.length
    ? Math.round(allNodes.reduce((s, n) => s + n.novelty, 0) / allNodes.length)
    : 50;
  const marketAffinity = allNodes.length
    ? Math.round(
        allNodes.reduce((s, n) => {
          const heat = marketHeat[n.name];
          if (heat != null) return s + Math.min(100, n.weight * 0.7 + heat * 0.3);
          return s + n.weight;
        }, 0) / allNodes.length
      )
    : 50;

  return {
    marketAffinity: Math.max(5, Math.min(99, marketAffinity)),
    novelty: Math.max(5, Math.min(99, novelty)),
    conflictRisk,
    relatedScore: Math.max(0, Math.min(100, relatedScore)),
    sampleCount,
  };
}

/**
 * 生成一组随机组合（一次产出 count 个）。
 * 结果来源依据：pure_random → 完全随机；associated → 关联随机；
 * directed → 定向随机；含锁定项 → 追加「用户手动选择」；
 * 注入 marketHeat 且样本数 > 0 → 追加「排行榜数据」。
 */
export function generateCombinations(params: ThesisParams, count = 3): ThesisCombination[] {
  const {
    mode,
    channel,
    category,
    lockedGenres,
    lockedTags,
    genreCount = 3,
    tagCount = 4,
    marketHeat = {},
    sampleCount = 0,
    random = Math.random,
  } = params;
  const rng = random;

  const { nameToId } = getEdgeIndex();
  const lockedGenreIds = lockedGenres.map((n) => nameToId[n] ?? n);
  const lockedTagIds = lockedTags.map((n) => nameToId[n] ?? n);

  // 候选池：频道 + 分类双过滤
  const genrePool = CORE_GENRES.filter(
    (g) => fitsChannel(g, channel) && fitsCategory(g, category)
  );

  const results: ThesisCombination[] = [];
  for (let i = 0; i < count; i++) {
    let genreIds: string[];
    let sources: string[];

    if (mode === 'pure_random') {
      // 完全随机：全池按权重抽样，不做关联约束
      const shuffled = shuffle(genrePool, rng);
      const picked: string[] = [];
      while (picked.length < genreCount && shuffled.length > 0) {
        const top = shuffled.slice(0, Math.min(8, shuffled.length));
        const pick = weightedPick(
          top,
          top.map((g) => nodeWeight(g, channel, marketHeat)),
          rng
        );
        picked.push(pick.id);
        shuffled.splice(shuffled.indexOf(pick), 1);
      }
      genreIds = picked;
      sources = ['完全随机'];
    } else if (mode === 'directed') {
      // 定向随机：锁定项为锚点
      const anchorPool = lockedGenreIds.length
        ? genrePool.filter((g) => lockedGenreIds.includes(g.id))
        : [];
      const seeds = anchorPool.length ? [...lockedGenreIds] : [];
      sources = ['定向随机'];
      if (lockedGenreIds.length > 0) sources.push('用户手动选择');
      // 种子不足时补随机种子
      if (seeds.length === 0 && genrePool.length > 0) {
        const pick = weightedPick(
          genrePool,
          genrePool.map((g) => nodeWeight(g, channel, marketHeat)),
          rng
        );
        seeds.push(pick.id);
      }
      genreIds = pickAssociates(seeds, genrePool, channel, marketHeat, genreCount, rng, true);
    } else {
      // 关联随机（默认）：随机选 1 个种子，沿强/中关联扩展
      sources = ['关联随机'];
      if (lockedGenreIds.length > 0) sources.push('用户手动选择');
      if (genrePool.length === 0) {
        genreIds = [];
      } else {
        const seed =
          lockedGenreIds.length > 0
            ? genrePool.filter((g) => lockedGenreIds.includes(g.id))
            : [];
        const seedPick =
          seed.length > 0
            ? seed[Math.floor(rng() * seed.length)]
            : weightedPick(
                genrePool,
                genrePool.map((g) => nodeWeight(g, channel, marketHeat)),
                rng
              );
        genreIds = pickAssociates(
          [seedPick.id],
          genrePool,
          channel,
          marketHeat,
          genreCount,
          rng,
          true
        );
      }
    }

    const tagIds = pickTags(
      genreIds,
      channel,
      category,
      marketHeat,
      tagCount,
      rng,
      lockedTagIds
    );
    if (lockedTagIds.length > 0 && !sources.includes('用户手动选择')) {
      sources.push('用户手动选择');
    }
    if (Object.keys(marketHeat).length > 0 && sampleCount > 0) {
      sources.push('排行榜数据');
    }

    const metrics = computeMetrics(genreIds, tagIds, marketHeat, sampleCount);

    results.push({
      id: genId(),
      genres: genreIds.map((id) => GENRE_BY_ID_LOOKUP(id)?.name ?? id).filter(Boolean),
      tags: tagIds.map((id) => KEY_TAGS.find((t) => t.id === id)?.name ?? id).filter(Boolean),
      metrics,
      sources,
    });
  }
  return results;
}

/** 组合展示摘要（频道/分类/流派数/标签数） */
export function describeParams(params: ThesisParams): string {
  const parts: string[] = [];
  if (params.channel) parts.push(channelName(params.channel));
  if (params.category) parts.push(params.category);
  const g = params.lockedGenres.length;
  const t = params.lockedTags.length;
  if (g || t) parts.push(`锁定 ${g} 流派 / ${t} 标签`);
  return parts.join(' · ') || '全词库';
}
