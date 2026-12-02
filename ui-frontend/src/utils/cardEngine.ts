/**
 * cardEngine - AI 抽卡引擎基础版（孵化中心 Phase 3）
 *
 * 九类卡：分类卡 / 流派卡 / 标签卡 / 世界变量卡 / 金手指卡 / 人物卡 / 冲突卡 / 剧情卡 / 爽点卡。
 * 支持：随机组合 / 关联随机（锚点匹配）/ 多方案融合（基础合并）。
 * 关联依据：分类匹配 / 流派匹配 / 标签关系（词库强/中/弱关联）+ 市场热度（扫榜/排行榜数据由调用方注入）。
 *
 * 边界（设计方案 v0.1，规则 168）：权重公式 / 评级体系 / 淘汰机制 / 抽卡概率 = 未冻结。
 * 本引擎只提供可替换的接口形态：drawPlans / fusePlans 为纯函数，内部使用简单
 * 关联打分（基础实现），后续可整体替换为冻结后的正式算法，不改变调用方。
 */
import type { PoolCard, CardCategory, CardSource, CardPoolLayer } from '@/types/cardPool';
import { CORE_GENRES, KEY_TAGS, ASSOCIATION_EDGES, GENRE_BY_NAME, TAG_BY_NAME } from '@/constants/creationLexicon';

/* ---------------- 内置种子卡（source=seed，首次加载写入素材池） ---------------- */

export const SEED_CATEGORIES = ['男频', '女频'] as const;

interface SeedDef {
  category: CardCategory;
  title: string;
  content: string;
}

const SEED_DEFS: SeedDef[] = [
  // 世界变量卡
  { category: 'world_variable', title: '灵气复苏但规则残缺', content: '世界灵气复苏，但天道法则残缺，突破大境界需要付出不可逆代价；规则真空地带成为势力争夺的核心。' },
  { category: 'world_variable', title: '因果货币化', content: '善恶有报被量化成可交易的因果币，行善积德成为硬通货；高利贷因果成为最暴利的灰色产业。' },
  { category: 'world_variable', title: '记忆可开采', content: '记忆成为可开采的矿产资源，强者掠夺弱者记忆拼凑天才人生；遗忘症患者被视为破产者。' },
  { category: 'world_variable', title: '修炼资质逆淘汰', content: '世界规则反常：资质越高修炼越快、死得越早；天才被社会恐惧，废物反而长寿，形成反直觉秩序。' },
  { category: 'world_variable', title: '众生意志投票', content: '神权来自众生信仰投票，每百年重新洗牌；神明为了连任必须讨好凡人，凡人则用信仰勒索神明。' },
  { category: 'world_variable', title: '时间流速分层', content: '时间在不同区域流速不同，上层区域一天、下层一年；时间差成为阶层鸿沟与修炼捷径的根源。' },
  // 金手指卡
  { category: 'gold_finger', title: '返利型系统', content: '消费即返利：消耗的资源、付出的努力按比例返还并增值，鼓励主角疯狂投入与冒险。' },
  { category: 'gold_finger', title: '存档读档', content: '死亡或失败后可回到最近存档点重来，信息差成为最大优势；代价是记忆逐渐磨损。' },
  { category: 'gold_finger', title: '交易商店', content: '可兑换任意能力/物品的隐藏商店，但每次交易都要支付主角最珍贵的东西（寿命/记忆/情感）。' },
  { category: 'gold_finger', title: '共感连接', content: '与某个强者/群体建立共感连接，共享感官与技能，但对方情绪与痛苦也会同步降临。' },
  { category: 'gold_finger', title: '万物吞噬', content: '可吞噬万物转化为自身属性，但吞噬越强的东西越接近失控；力量来自自我边界的消融。' },
  { category: 'gold_finger', title: '预言碎片', content: '看见未来的碎片画面，但每次动用都会让未来加速坍缩——看到的越多，越难改变。' },
  // 人物卡
  { category: 'character', title: '伪装废物的天才', content: '主角因故隐藏真实实力，在轻视与误解中被迫以小博大，身份揭穿成为高光时刻。' },
  { category: 'character', title: '失忆的归来者', content: '主角带着残缺记忆归来，世界已面目全非；旧人旧事逐块拼回，每一次回忆都是伏笔回收。' },
  { category: 'character', title: '被放逐的继承者', content: '主角是某大势力的弃子/流放者，带着规则漏洞重返棋盘，用体制内的人脉反杀体制。' },
  { category: 'character', title: '沉默的执行者', content: '主角话少事密，用行动而非言语回应一切；敌人永远低估他的决心，队友永远高估他的冷酷。' },
  { category: 'character', title: '疯批学者型', content: '主角以研究者的心态面对生死危机，把世界规则当论文课题；冷静到近乎疯癫的好奇心驱动一切选择。' },
  // 冲突卡
  { category: 'conflict', title: '规则真空之争', content: '世界规则出现空白地带，谁先定义规则谁就掌控话语权；主角与旧势力争夺解释权。' },
  { category: 'conflict', title: '资源代际垄断', content: '关键资源被上代势力垄断，新生代只能依附或背叛；主角选择第三条路：重写分配规则。' },
  { category: 'conflict', title: '信仰与实证', content: '统治阶层以信仰维持秩序，主角的实证方法动摇根基；真相的传播本身成为战争。' },
  { category: 'conflict', title: '等价交换悖论', content: '世界的基本法则要求等价交换，但总有人试图偷渡代价；主角发现法则本身的漏洞并利用它。' },
  { category: 'conflict', title: '阵营忠诚撕裂', content: '主角被夹在故乡阵营与成长阵营之间，每一次站队都损失一半朋友；忠诚成为最昂贵的货币。' },
  // 剧情卡
  { category: 'plot', title: '开局即危机', content: '开篇三章内主角被卷入致命危机，被迫启动金手指求生，世界规则在求生中自然展开。' },
  { category: 'plot', title: '追猎与反追猎', content: '主线以一场跨越地图的追猎展开：主角被追杀→反杀→发现追杀真相→真相指向更高层的阴谋。' },
  { category: 'plot', title: '身份错位入场', content: '主角以错误身份（替身/冒名/误认）进入大势力，必须在暴露前完成不可能的任务。' },
  { category: 'plot', title: '倒计时副本', content: '每次冒险都有倒计时约束（结界开放/天灾降临/系统任务），时间压力驱动快节奏推进。' },
  { category: 'plot', title: '势力博弈棋局', content: '主角以棋手姿态介入多方势力博弈，每一步落子都同时服务多个目标，读者享受信息差。' },
  // 爽点卡
  { category: 'satisfaction', title: '扮猪吃虎打脸', content: '故意示弱引出对手轻视，随后亮出真实实力完成碾压；打脸对象层层升级，从路人到巨头。' },
  { category: 'satisfaction', title: '资源跃迁', content: '主角的资源等级跳跃式增长（境界/财富/势力），每次跃迁都触发旧格局的连锁反应。' },
  { category: 'satisfaction', title: '预言兑现', content: '前期埋下的预言/伏笔在关键时刻精准兑现，读者获得「早就料到」的参与式快感。' },
  { category: 'satisfaction', title: '规则反杀', content: '敌人利用规则压制主角，主角反向利用规则漏洞反杀，以彼之道还施彼身。' },
  { category: 'satisfaction', title: '集体仰望时刻', content: '主角在公开场合完成壮举，全场由嘲讽转为震惊，舆论随之反转。' },
];

/** 固定 id 的种子卡（初始化时写入，全局唯一） */
export function seedCards(): PoolCard[] {
  const ts = '2026-08-19T00:00:00.000Z';
  const base: PoolCard = {
    id: '',
    category: 'plot',
    title: '',
    content: '',
    source: 'seed' as CardSource,
    layer: 'material' as CardPoolLayer,
    weight: 1.0,
    stats: { used: 0, adopted: 0, success: 0 },
    created_at: ts,
    updated_at: ts,
  };
  const seeds: PoolCard[] = SEED_DEFS.map((d, i) => ({
    ...base,
    id: `seed_${i + 1}`,
    category: d.category,
    title: d.title,
    content: d.content,
  }));
  // 流派卡 / 标签卡：从确认版词库抽取代表项（分类/流派/标签三类卡随词库扩展）
  const genreSeeds: PoolCard[] = CORE_GENRES.slice(0, 12).map((g, i) => ({
    ...base,
    id: `seed_genre_${i + 1}`,
    category: 'genre' as CardCategory,
    title: g.name,
    content: g.desc ?? `${g.name} 流派`,
  }));
  const tagSeeds: PoolCard[] = KEY_TAGS.slice(0, 12).map((t, i) => ({
    ...base,
    id: `seed_tag_${i + 1}`,
    category: 'tag' as CardCategory,
    title: t.name,
    content: `${t.name} 标签`,
  }));
  return [...seeds, ...genreSeeds, ...tagSeeds];
}

/* ---------------- 抽卡参数与结果 ---------------- */

export interface DrawAnchors {
  channel: string;
  category: string;
  genres: string[];
  tags: string[];
}

export interface DrawParams {
  mode: 'random' | 'associated';
  anchors: DrawAnchors;
  /** 每组方案卡片数（默认 5：变量/金手指/人物/冲突/剧情/爽点中抽 5 张） */
  count: number;
  /** 方案组数（默认 2） */
  groupCount: number;
  /** 市场热度（扫榜/排行榜数据，{ 名称: 热度 }，缺省 = 无榜单数据） */
  marketHeat?: Record<string, number>;
}

export interface CardPlanMetrics {
  /** 新颖度（0-100，基础实现：种子卡 vs 高频卡的简单区分） */
  novelty: number;
  /** 关联度（0-100：锚点匹配 + 词库关联边加权） */
  relevance: number;
  /** 冲突风险：'低' | '中' | '高'（基础实现：无冲突检测时为低） */
  conflictRisk: '低' | '中' | '高';
}

export interface CardPlan {
  id: string;
  cards: PoolCard[];
  metrics: CardPlanMetrics;
  /** 来源依据（用户手动选择 / 关联随机 / 排行榜数据 / 扫榜数据 / 用户历史选择） */
  sources: string[];
}

/* ---------------- 基础关联打分（可替换实现） ---------------- */

function randInt(n: number): number {
  return Math.floor(Math.random() * n);
}

/** 卡片与锚点的关联度（0-1）：词库关联边 + 分类/流派/标签名匹配 */
function anchorAffinity(card: PoolCard, anchors: DrawAnchors): number {
  let score = 0;
  const name = card.title;
  if (anchors.genres.includes(name) || anchors.tags.includes(name) || anchors.category === name) {
    score += 1; // 直接匹配锚点
  }
  // 词库关联边：锚点流派/标签 ↔ 卡片（仅对流派/标签卡有效）
  const edgeWeight: Record<string, number> = { strong: 0.8, medium: 0.5, weak: 0.25, conflict: 0 };
  for (const edge of ASSOCIATION_EDGES) {
    const touchesAnchor =
      anchors.genres.includes(edge.a) || anchors.genres.includes(edge.b) ||
      anchors.tags.includes(edge.a) || anchors.tags.includes(edge.b);
    const touchesCard = edge.a === name || edge.b === name;
    if (touchesAnchor && touchesCard) {
      score += edgeWeight[edge.rel] ?? 0.3;
    }
  }
  return Math.min(1, score);
}

/** 方案关联度得分（0-100） */
function planRelevance(plan: PoolCard[], anchors: DrawAnchors): number {
  if (plan.length === 0) return 0;
  const avg = plan.reduce((s, c) => s + anchorAffinity(c, anchors), 0) / plan.length;
  return Math.round(avg * 100);
}

/**
 * 从池中抽一组卡片（基础实现）：
 * - random：全池随机（避开已选卡）；
 * - associated：锚点关联度加权抽样（分类匹配/流派匹配/标签关系 + 市场热度微调）。
 * 权重公式未冻结：当前仅用关联度与热度做简单加权，接口保持。
 */
function drawOneGroup(
  pool: PoolCard[],
  params: DrawParams,
  excludeIds: Set<string>
): PoolCard[] {
  const { mode, anchors, count, marketHeat } = params;
  const candidates = pool.filter((c) => !excludeIds.has(c.id));
  if (candidates.length === 0) return [];
  const picked: PoolCard[] = [];
  const remaining = [...candidates];
  while (picked.length < count && remaining.length > 0) {
    let idx = randInt(remaining.length);
    if (mode === 'associated') {
      // 关联加权：affinity(0-1) × 0.8 + 市场热度(0-1) × 0.2（无热度数据时退化为 affinity）
      const scored = remaining.map((c) => {
        const aff = anchorAffinity(c, anchors);
        const heat = marketHeat && marketHeat[c.title] ? Math.min(1, marketHeat[c.title] / 100) : 0;
        return { c, w: aff * 0.8 + heat * 0.2 };
      });
      const total = scored.reduce((s, x) => s + x.w + 0.15, 0); // +0.15 保底随机性
      let r = Math.random() * total;
      idx = 0;
      for (let i = 0; i < scored.length; i++) {
        r -= scored[i].w + 0.15;
        if (r <= 0) {
          idx = i;
          break;
        }
      }
    }
    const card = remaining.splice(idx, 1)[0];
    picked.push(card);
  }
  return picked;
}

/**
 * 抽卡主入口：生成 N 组方案（纯函数，LLM 不可用时仍可用；融合解释由后端 LLM 补充）
 */
export function drawPlans(pool: PoolCard[], params: DrawParams): CardPlan[] {
  const groups: CardPlan[] = [];
  const exclude = new Set<string>();
  const hasMarket = !!(params.marketHeat && Object.keys(params.marketHeat).length > 0);
  for (let g = 0; g < params.groupCount; g++) {
    const cards = drawOneGroup(pool, params, exclude);
    cards.forEach((c) => exclude.add(c.id));
    if (cards.length === 0) continue;
    const relevance = planRelevance(cards, params.anchors);
    // 基础指标：新颖度以「非锚点直接匹配卡占比」近似；冲突风险基础实现恒为低（AI 融合时再检测）
    const noveltyCards = cards.filter((c) => ![...params.anchors.genres, ...params.anchors.tags, params.anchors.category].includes(c.title));
    const novelty = Math.round((noveltyCards.length / cards.length) * 100);
    const sources: string[] = ['用户手动选择'];
    if (params.mode === 'associated') sources.push('关联随机');
    if (hasMarket) sources.push('排行榜数据');
    groups.push({
      id: `plan_${Date.now().toString(36)}_${g}`,
      cards,
      metrics: { novelty, relevance, conflictRisk: '低' },
      sources,
    });
  }
  return groups;
}

/**
 * 多方案融合（基础实现，接口化）：
 * - 合并各组卡片并去重；标注被多组同时选中的卡（共识卡）；
 * - 融合解释文本为规则模板（后端 LLM 融合端点可生成更优版本并替换）。
 */
export function fusePlans(plans: CardPlan[]): { cards: PoolCard[]; notes: string } {
  const merged = new Map<string, PoolCard>();
  const consensus = new Map<string, number>();
  plans.forEach((p) => {
    const seen = new Set<string>();
    p.cards.forEach((c) => {
      if (!seen.has(c.id)) {
        seen.add(c.id);
        consensus.set(c.id, (consensus.get(c.id) ?? 0) + 1);
      }
      merged.set(c.id, c);
    });
  });
  const consensusCards = [...consensus.entries()]
    .filter(([, n]) => n >= 2)
    .map(([id]) => merged.get(id))
    .filter((c): c is PoolCard => !!c);
  const notes =
    consensusCards.length > 0
      ? `多组方案共识卡：${consensusCards.map((c) => c.title).join('、')}——这些卡片被多数方案同时选中，作为融合基础；其余卡片按差异互补保留，具体取舍建议结合 AI 融合解释。`
      : '各组方案差异较大，无共识卡；建议保留各组最独特的卡片后重新抽卡，或使用 AI 融合生成解释。';
  return { cards: [...merged.values()], notes };
}

/** 卡类型中文名 */
export const CARD_CATEGORY_LABEL: Record<CardCategory, string> = {
  category: '分类卡',
  genre: '流派卡',
  tag: '标签卡',
  world_variable: '世界变量卡',
  gold_finger: '金手指卡',
  character: '人物卡',
  conflict: '冲突卡',
  plot: '剧情卡',
  satisfaction: '爽点卡',
};

export function cardCategoryLabel(c: CardCategory): string {
  return CARD_CATEGORY_LABEL[c] ?? c;
}

/** 卡名 → 词库流派/标签对象（供融合解释与关联展示） */
export function resolveLexicon(name: string) {
  return GENRE_BY_NAME[name] ?? TAG_BY_NAME[name] ?? undefined;
}
