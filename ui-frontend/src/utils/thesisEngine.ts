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
  SHORT_CORE_GENRES,
  SHORT_KEY_TAGS,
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
  /** 篇幅：short 时只抽短篇流派/标签池（此前短篇随机碰撞仍抽长篇池） */
  storyLength?: 'long' | 'short';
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
  /** 用户自定义扩充流派（本地持久化，动态并入候选池） */
  extraGenres?: string[];
  /** 用户自定义扩充标签（本地持久化，动态并入候选池） */
  extraTags?: string[];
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
  /** 策略定位标签（爆款稳妥 / 反差混搭 / 冷门黑马） */
  strategyLabel?: '爆款稳妥' | '反差混搭' | '冷门黑马';
  /** 0-token 一句话故事感预览 */
  pitchPreview?: string;
}

/** 互斥冲突规则组：同一组内最多保留 1 个，防止「穿越+穿书」「重生+穿越」打架 */
const MUTEX_GROUPS: string[][] = [
  ['穿越', '穿书', '重生', '重生流', '快穿', '穿越流', '穿书流', '魂穿'],
  ['无女主', '无女主流', '单女主', '单女主流', '多女主', '多女主流', '无CP', '无cp'],
  ['无系统', '系统', '系统流', '签到', '签到流'],
];

/** 冲突对：前者与后者不可共存 */
const MUTEX_PAIRS: Array<[string[], string[]]> = [
  [['暗黑', '暗黑流', '黑暗', '虐文', '悬疑惊悚'], ['治愈', '轻松', '沙雕', '甜宠', '沙雕搞笑']],
];

/** 万金油高频泛标签：未锁定时适当降权，避免每组反复刷屏 */
const GENERIC_OVERUSED_NAMES = new Set([
  '爽文', '金手指', '系统', '穿越', '重生', '打脸', '逆袭',
]);

/** 非题材杂词 + 一级大分类名：从热榜自动吸收新词时过滤掉，避免「游戏体育/东方玄幻/现代/年代」冒充细分标签 */
const DYNAMIC_NOISE_WORDS = new Set([
  '连载', '连载中', '完结', '已完结', '已完本', '免费', 'VIP', 'vip', '签约',
  '精品', '热推', '男频', '女频', '原创', '短篇', '长篇', '大热', '爆款',
  '推荐', '新书', '热门', '小说', '网文', '全本', '热榜', '畅销', '出版',
  // 一级大分类/泛时间词
  '现代', '古代', '年代', '都市', '玄幻', '仙侠', '奇幻', '武侠', '科幻',
  '历史', '军事', '游戏', '体育', '现实', '言情', '爱情', '轻小说', '二次元',
  '东方玄幻', '传统玄幻', '西方奇幻', '游戏体育', '都市日常', '都市脑洞',
  '古代言情', '现代言情', '科幻末世', '悬疑灵异', '悬疑脑洞', '历史古代',
  '历史脑洞', '战神赘婿', '抗战谍战', '玄幻脑洞', '高武世界', '都市高武',
]);

/** 明显偏女频/言情的动态词：在男频下自动过滤，避免男频科幻末世冒出「男强/爱情/霸总」 */
const FEMALE_ONLY_DYNAMIC_WORDS = new Set([
  '爱情', '言情', '男强', '女强', '纯爱', '虐恋', '古言', '现言', '霸总',
  '豪门', '甜宠', '宠妻', '团宠', '萌宝', '宫斗', '宅斗', '大女主', '双洁',
  '强强', '破镜重圆', '先婚后爱', '追妻火葬场', '白月光', '替身', '青梅竹马',
  '姐弟恋', '年下', '婚恋', '豪门总裁', '现言甜宠', '古风世情', '真假千金',
  '婆媳', '虐文', '女配', '万人迷', '病娇', '暗恋', '救赎', '双向奔赴',
]);

const STATIC_GENRE_NAMES = new Set(CORE_GENRES.map((g) => g.name));
const STATIC_TAG_NAMES = new Set(KEY_TAGS.map((t) => t.name));

/** 强题材专属词域：防止无 categories 声明的静态标签跨大类乱入 */
const ANCIENT_XIANXIA_TERMS = new Set([
  '江湖', '武林', '侠客', '皇权', '朝堂', '科举', '世家', '剑修', '炼丹', '炼器',
  '符箓', '阵法', '宗门', '道士', '僵尸', '巫师', '魔法', '骑士', '东方玄幻',
  '架空历史', '宫斗', '宅斗', '古言', '古风', '修仙', '仙侠', '玄幻', '传统玄幻',
  '权谋', '经商', '鉴宝', '赌石', '古董', '算命', '风水', '占卜', '神探', '断案',
  '感情线', '娱乐圈', '商战', '青梅竹马', '先婚后爱', '契约婚姻', '萌宝', '团宠',
]);

const SCIFI_APOCALYPSE_TERMS = new Set([
  '星际', '机甲', '丧尸', '末世', '天灾', '冰河末世', '外星入侵', '机械飞升',
  '黑科技', '赛博朋克', '避难所', '公路求生', '列车求生', '废土', '元宇宙', 'AI觉醒',
]);

const URBAN_INCOMPATIBLE_TERMS = new Set([
  '皇权', '朝堂', '科举', '江湖', '武林', '侠客', '巫师', '魔法', '骑士',
  '星际', '外星入侵', '剑修', '炼丹', '炼器', '宗门', '架空历史', '东方玄幻',
]);

/** 判断某标签/流派名是否与当前大分类明显跨界冲突 */
function isIncompatibleWithCategory(name: string, category?: string): boolean {
  const cat = String(category || '').trim();
  if (!cat) return false;
  if (cat.includes('科幻') || cat.includes('末世') || cat.includes('星际')) {
    return ANCIENT_XIANXIA_TERMS.has(name);
  }
  if (
    cat.includes('历史') ||
    cat.includes('古代') ||
    cat.includes('古风') ||
    cat.includes('古言') ||
    cat.includes('宫斗') ||
    cat.includes('玄幻') ||
    cat.includes('仙侠') ||
    cat.includes('武侠')
  ) {
    return SCIFI_APOCALYPSE_TERMS.has(name);
  }
  if (
    cat.includes('都市') ||
    cat.includes('现言') ||
    cat.includes('现代') ||
    cat.includes('职场') ||
    cat.includes('豪门') ||
    cat.includes('青春') ||
    cat.includes('星光')
  ) {
    return URBAN_INCOMPATIBLE_TERMS.has(name);
  }
  return false;
}

function isValidDynamicTerm(raw: string, channel: ChannelKey | '' = '', category?: string): boolean {
  const s = raw.trim();
  if (s.length < 2 || s.length > 6) return false;
  if (DYNAMIC_NOISE_WORDS.has(s)) return false;
  if (channel === 'male' && FEMALE_ONLY_DYNAMIC_WORDS.has(s)) return false;
  if (isIncompatibleWithCategory(s, category)) return false;
  if (/[\d\s/\\|·.,，。！？!?：:;；()（）【】《》]/.test(s)) return false;
  return true;
}

/** 从热榜 marketHeat + 用户自定义词中自动生成动态流派/标签节点（免改代码自动追新趋势） */
function buildDynamicNodes(
  marketHeat: Record<string, number>,
  channel: ChannelKey | '',
  category: string | undefined,
  extraGenres: string[] = [],
  extraTags: string[] = [],
): {
  dynGenres: LexiconGenre[];
  dynTags: LexiconTag[];
  dynGenreById: Map<string, LexiconGenre>;
  dynTagById: Map<string, LexiconTag>;
} {
  const dynGenres: LexiconGenre[] = [];
  const dynTags: LexiconTag[] = [];
  const seenG = new Set<string>(STATIC_GENRE_NAMES);
  const seenT = new Set<string>(STATIC_TAG_NAMES);
  const channels: ChannelKey[] = channel ? [channel] : ['male', 'female'];

  for (const raw of extraGenres) {
    const name = String(raw || '').trim();
    if (!name || name.length > 10 || seenG.has(name)) continue;
    seenG.add(name);
    dynGenres.push({ id: `dyn_g_${name}`, name, channels, novelty: 72, weight: 74, desc: '用户自定义流派' });
  }
  for (const raw of extraTags) {
    const name = String(raw || '').trim();
    if (!name || name.length > 10 || seenT.has(name)) continue;
    seenT.add(name);
    dynTags.push({ id: `dyn_t_${name}`, name, channels, novelty: 72, weight: 74 });
  }

  for (const [rawName, heat] of Object.entries(marketHeat || {})) {
    const name = String(rawName || '').trim();
    if (!isValidDynamicTerm(name, channel, category)) continue;
    const h = Number(heat) || 0;
    const w = Math.min(82, 54 + Math.round(h / 4));
    if (name.endsWith('流')) {
      if (!seenG.has(name)) {
        seenG.add(name);
        dynGenres.push({ id: `dyn_g_${name}`, name, channels, novelty: 68, weight: w, desc: '热榜新晋流派' });
      }
    } else if (!seenT.has(name) && !seenG.has(name)) {
      seenT.add(name);
      dynTags.push({ id: `dyn_t_${name}`, name, channels, novelty: 65, weight: w });
    }
  }

  const dynGenreById = new Map(dynGenres.map((g) => [g.id, g]));
  const dynTagById = new Map(dynTags.map((t) => [t.id, t]));
  return { dynGenres, dynTags, dynGenreById, dynTagById };
}

/** 统计 marketHeat 中自动吸收的热榜新词数量（静态词库之外的有效新词） */
export function countDynamicMarketNodes(
  marketHeat: Record<string, number>,
  channel: ChannelKey | '' = '',
  category?: string,
): number {
  let count = 0;
  for (const rawName of Object.keys(marketHeat || {})) {
    const name = String(rawName || '').trim();
    if (!isValidDynamicTerm(name, channel, category)) continue;
    if (!STATIC_GENRE_NAMES.has(name) && !STATIC_TAG_NAMES.has(name)) {
      count += 1;
    }
  }
  return count;
}

function hasMutexConflict(candidateName: string, existingNames: Set<string>): boolean {
  for (const group of MUTEX_GROUPS) {
    if (group.includes(candidateName)) {
      for (const other of existingNames) {
        if (other !== candidateName && group.includes(other)) return true;
      }
    }
  }
  for (const [sideA, sideB] of MUTEX_PAIRS) {
    if (sideA.includes(candidateName)) {
      for (const other of existingNames) {
        if (sideB.includes(other)) return true;
      }
    }
    if (sideB.includes(candidateName)) {
      for (const other of existingNames) {
        if (sideA.includes(other)) return true;
      }
    }
  }
  return false;
}

function isConflictingWithSet(
  candidate: LexiconGenre | LexiconTag,
  chosenIds: Set<string>,
  chosenNames: Set<string>,
): boolean {
  if (hasMutexConflict(candidate.name, chosenNames)) return true;
  for (const cid of chosenIds) {
    if (relationBetween(candidate.id, cid) === 'conflict') return true;
  }
  return false;
}

/** 生成 0-token 一句话故事感预览（优先突出本组新增流派/标签，避免锁多项时三组复读同一句） */
function buildPitchPreview(
  category: string | undefined,
  genres: string[],
  tags: string[],
  strategy: '爆款稳妥' | '反差混搭' | '冷门黑马',
  lockedNames?: Set<string>,
): string {
  const catPrefix = category ? `【${category}】` : '';
  const freshGenres = lockedNames?.size ? genres.filter((g) => !lockedNames.has(g)) : genres;
  const freshTags = lockedNames?.size ? tags.filter((t) => !lockedNames.has(t)) : tags;
  const hasLocked = Boolean(lockedNames && lockedNames.size > 0);
  const gText = (freshGenres.length > 0 ? freshGenres : genres).slice(0, 2).join(' + ') || '主线流派';
  const tText = (freshTags.length > 0 ? freshTags : tags).slice(0, 3).join('、') || '核心卖点';
  if (hasLocked) {
    if (strategy === '爆款稳妥') {
      return `${catPrefix}在已锁方向上补入「${gText}」与「${tText}」——稳步放大主线爽点，受众接受度高。`;
    }
    if (strategy === '反差混搭') {
      return `${catPrefix}在已锁方向上嫁接「${gText}」+「${tText}」——制造题材反差与开局记忆点。`;
    }
    return `${catPrefix}在已锁方向上切入「${gText}」辅以「${tText}」——错位竞争，适合走黑马路线。`;
  }
  if (strategy === '爆款稳妥') {
    return `${catPrefix}以「${gText}」作主轴，叠加「${tText}」——读者接受度高、开篇立得住，适合稳步冲榜。`;
  }
  if (strategy === '反差混搭') {
    return `${catPrefix}把「${gText}」与「${tText}」碰撞嫁接——用熟悉外壳装反差爽点，开局记忆点强。`;
  }
  return `${catPrefix}切入「${gText}」细分方向，辅以「${tText}」——同质竞争少，适合走差异化黑马路线。`;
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

/** 构建边索引（双向），返回 { byId, nameToId, genreNameToId, tagNameToId } */
function buildEdgeIndex() {
  const byId: EdgeIndex['byId'] = {};
  const nameToId = buildNodeMaps();
  const genreNameToId: Record<string, string> = {};
  const tagNameToId: Record<string, string> = {};
  CORE_GENRES.forEach((g) => {
    genreNameToId[g.name] = g.id;
  });
  KEY_TAGS.forEach((t) => {
    tagNameToId[t.name] = t.id;
  });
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
  return { byId, nameToId, genreNameToId, tagNameToId };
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

/** 从候选池按「关联优先 + 权重 + 互斥拦截 + 跨组去重」补足到 targetCount */
function pickAssociates(
  seeds: string[],
  pool: LexiconGenre[],
  channel: ChannelKey | '',
  marketHeat: Record<string, number>,
  targetCount: number,
  random: () => number,
  preferStrong: boolean,
  usedCounts?: Map<string, number>,
): string[] {
  const chosen = [...seeds];
  const chosenSet = new Set(chosen);
  const chosenNames = new Set(
    chosen.map((id) => GENRE_BY_ID_LOOKUP(id)?.name).filter(Boolean) as string[],
  );
  const remaining: LexiconGenre[] = pool.filter((g) => !chosenSet.has(g.id));

  while (chosen.length < targetCount && remaining.length > 0) {
    const valid = remaining.filter((g) => !isConflictingWithSet(g, chosenSet, chosenNames));
    const candidates = valid.length > 0 ? valid : remaining;
    const scored = candidates.map((g) => {
      let best = 0;
      for (const cid of chosenSet) {
        const rel = relationBetween(g.id, cid) ?? derivedRelation(g, GENRE_BY_ID_LOOKUP(cid));
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      const weight = nodeWeight(g, channel, marketHeat);
      const assocBoost = best > 0 ? (preferStrong ? best * 48 : best * 24) : 0;
      const repeatPenalty = (usedCounts?.get(g.id) ?? 0) * 35;
      const jitter = random() * 26;
      return { g, score: Math.max(1, weight + assocBoost - repeatPenalty + jitter) };
    });
    scored.sort((x, y) => y.score - x.score);
    const top = scored.slice(0, Math.min(18, scored.length));
    const pick = weightedPick(
      top.map((s) => s.g),
      top.map((s) => Math.max(1, s.score)),
      random
    );
    chosen.push(pick.id);
    chosenSet.add(pick.id);
    chosenNames.add(pick.name);
    const idx = remaining.findIndex((r) => r.id === pick.id);
    if (idx >= 0) remaining.splice(idx, 1);
  }
  return chosen.slice(0, targetCount);
}

function GENRE_BY_ID_LOOKUP(id: string): LexiconGenre | undefined {
  return CORE_GENRES.find((g) => g.id === id);
}

/** 标签选取：关联优先 + 互斥拦截 + 万金油降权 + 跨组去重 */
function pickTags(
  genres: string[],
  channel: ChannelKey | '',
  category: string | undefined,
  marketHeat: Record<string, number>,
  targetCount: number,
  random: () => number,
  lockedTagIds: string[] = [],
  usedCounts?: Map<string, number>,
  wideExplore = false,
  extraTagPool: LexiconTag[] = [],
  resolveGenre?: (id: string) => LexiconGenre | undefined,
  resolveTag?: (id: string) => LexiconTag | undefined,
): string[] {
  const getG = resolveGenre ?? GENRE_BY_ID_LOOKUP;
  const getT = resolveTag ?? ((id: string) => KEY_TAGS.find((t) => t.id === id));
  const pool = [
    ...KEY_TAGS.filter(
      (t) => fitsChannel(t, channel) && fitsCategory(t, category) && !isIncompatibleWithCategory(t.name, category),
    ),
    ...extraTagPool,
  ];
  const chosen: string[] = [...lockedTagIds];
  const chosenSet = new Set(chosen);
  const allChosenIds = new Set([...genres, ...chosen]);
  const chosenNames = new Set<string>([
    ...(genres.map((id) => getG(id)?.name ?? id).filter(Boolean) as string[]),
    ...(chosen.map((id) => getT(id)?.name ?? id).filter(Boolean) as string[]),
  ]);
  const remaining = pool.filter((t) => !chosenSet.has(t.id));

  while (chosen.length < targetCount && remaining.length > 0) {
    const deduped = remaining.filter((t) => !chosenNames.has(t.name));
    if (deduped.length === 0) break;
    const valid = deduped.filter((t) => !isConflictingWithSet(t, allChosenIds, chosenNames));
    const candidates = valid.length > 0 ? valid : deduped;
    const scored = candidates.map((t) => {
      let best = 0;
      for (const gid of genres) {
        const rel = relationBetween(t.id, gid) ?? derivedRelation(t, getG(gid));
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      for (const tid of chosenSet) {
        const rel = relationBetween(t.id, tid);
        if (rel && REL_SCORE[rel] > best) best = REL_SCORE[rel];
      }
      const weight = nodeWeight(t, channel, marketHeat);
      const genericPenalty = GENERIC_OVERUSED_NAMES.has(t.name) ? 24 : 0;
      const repeatPenalty = (usedCounts?.get(t.id) ?? 0) * 34;
      const jitter = random() * (wideExplore ? 48 : 28);
      return { t, score: Math.max(1, weight + (best > 0 ? best * 22 : 0) - genericPenalty - repeatPenalty + jitter) };
    });
    scored.sort((x, y) => y.score - x.score);
    const windowSize = wideExplore ? Math.min(40, scored.length) : Math.min(24, scored.length);
    const top = scored.slice(0, windowSize);
    const pick = weightedPick(
      top.map((s) => s.t),
      top.map((s) => Math.max(1, s.score)),
      random
    );
    chosen.push(pick.id);
    chosenSet.add(pick.id);
    allChosenIds.add(pick.id);
    chosenNames.add(pick.name);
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
/** 短篇随机碰撞：只从短篇流派/标签池抽，题材匹配优先，锁定项保留。 */
function generateShortCombinations(params: ThesisParams, count: number): ThesisCombination[] {
  const rng = params.random ?? Math.random;
  const genreCount = params.genreCount ?? 3;
  const tagCount = params.tagCount ?? 4;
  const pickWeighted = <T extends { name: string; weight: number; novelty: number }>(
    pool: T[], n: number, locked: string[],
  ): T[] => {
    const out: T[] = [];
    const used = new Set<string>();
    for (const name of locked) {
      const hit = pool.find((x) => x.name === name);
      if (hit && !used.has(hit.name)) { out.push(hit); used.add(hit.name); }
      else if (!used.has(name)) { out.push({ name, weight: 80, novelty: 60 } as T); used.add(name); }
    }
    const rest = pool.filter((x) => !used.has(x.name));
    while (out.length < n && rest.length > 0) {
      const total = rest.reduce((sum, x) => sum + Math.max(1, x.weight), 0);
      let roll = rng() * total;
      let idx = 0;
      while (idx < rest.length - 1 && roll > Math.max(1, rest[idx].weight)) {
        roll -= Math.max(1, rest[idx].weight);
        idx += 1;
      }
      out.push(rest[idx]);
      rest.splice(idx, 1);
    }
    return out;
  };
  const genrePool = [
    ...SHORT_CORE_GENRES.filter(
      (g) => !params.category || !g.categories?.length || g.categories.includes(params.category),
    ),
    ...(params.extraGenres ?? []).map((name) => ({ id: `custom_${name}`, name, channels: ['male', 'female'] as ChannelKey[], categories: [], novelty: 60, weight: 80, desc: '' })),
  ];
  const tagPool = [
    ...SHORT_KEY_TAGS,
    ...(params.extraTags ?? []).map((name) => ({ id: `custom_${name}`, name, channels: ['male', 'female'] as ChannelKey[], novelty: 60, weight: 80 })),
  ];
  const strategies = ['爆款稳妥', '反差混搭', '冷门黑马'] as const;
  return Array.from({ length: count }, (_, i) => {
    const genres = pickWeighted(genrePool, genreCount, i === 0 ? params.lockedGenres : []);
    const tags = pickWeighted(tagPool, tagCount, i === 0 ? params.lockedTags : []);
    const avg = (xs: Array<{ weight: number; novelty: number }>, k: 'weight' | 'novelty') =>
      xs.length ? Math.round(xs.reduce((s, x) => s + x[k], 0) / xs.length) : 50;
    return {
      id: `short_combo_${i}_${genres.map((g) => g.name).join('_')}`,
      genres: genres.map((g) => g.name),
      tags: tags.map((t) => t.name),
      metrics: {
        marketAffinity: avg([...genres, ...tags], 'weight'),
        novelty: avg([...genres, ...tags], 'novelty'),
        conflictRisk: '低' as const,
        relatedScore: 60,
        sampleCount: 0,
      },
      sources: ['短篇词库随机碰撞'],
      strategyLabel: strategies[i % strategies.length],
      pitchPreview: genres[0] ? `${genres[0].name} × ${tags[0]?.name ?? '强情绪'}：第一人称贴身冲突，节节反转。` : '',
    };
  });
}

export function generateCombinations(params: ThesisParams, count = 3): ThesisCombination[] {
  if (params.storyLength === 'short') return generateShortCombinations(params, count);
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
    extraGenres = [],
    extraTags = [],
    random = Math.random,
  } = params;
  const rng = random;

  const { dynGenres, dynTags, dynGenreById, dynTagById } = buildDynamicNodes(
    marketHeat,
    channel,
    category,
    extraGenres,
    extraTags,
  );
  const resolveGenre = (id: string) => GENRE_BY_ID_LOOKUP(id) ?? dynGenreById.get(id);
  const resolveTag = (id: string) => KEY_TAGS.find((t) => t.id === id) ?? dynTagById.get(id);

  const { genreNameToId, tagNameToId } = getEdgeIndex();
  const dynGenreNameToId = new Map(dynGenres.map((g) => [g.name, g.id]));
  const dynTagNameToId = new Map(dynTags.map((t) => [t.name, t.id]));
  const lockedGenreIds = Array.from(
    new Set(lockedGenres.map((n) => genreNameToId[n] ?? dynGenreNameToId.get(n) ?? n).filter(Boolean)),
  );
  const lockedTagIds = Array.from(
    new Set(lockedTags.map((n) => tagNameToId[n] ?? dynTagNameToId.get(n) ?? n).filter(Boolean)),
  );

  // 无论锁了多少个，始终保证每组再额外碰撞出 genreCount/tagCount 级别的新流派与新标签（不封死在 7/9）
  const effGenreCount = lockedGenreIds.length > 0 ? lockedGenreIds.length + Math.max(3, genreCount - 1) : genreCount;
  const effTagCount = lockedTagIds.length > 0 ? lockedTagIds.length + Math.max(4, tagCount - 1) : tagCount;

  // 候选池：静态词库（频道+分类+大类隔离过滤） + 热榜自动吸收新流派 + 用户自定义流派
  const genrePool = [
    ...CORE_GENRES.filter(
      (g) => fitsChannel(g, channel) && fitsCategory(g, category) && !isIncompatibleWithCategory(g.name, category),
    ),
    ...dynGenres,
  ];
  const categoryAnchorPool = category
    ? genrePool.filter((g) => Array.isArray(g.categories) && g.categories.includes(category))
    : [];
  const usedCounts = new Map<string, number>();
  const strategyCycle: Array<'爆款稳妥' | '反差混搭' | '冷门黑马'> = ['爆款稳妥', '反差混搭', '冷门黑马'];

  const results: ThesisCombination[] = [];
  for (let i = 0; i < count; i++) {
    let genreIds: string[];
    let sources: string[];

    if (mode === 'pure_random') {
      // 跨界脑洞混搭：先保留锁定项 + 1 个分类锚点流派（若有），其余跨池无冲突随机混搭
      const picked: string[] = [...lockedGenreIds.slice(0, effGenreCount)];
      const pickedSet = new Set(picked);
      const pickedNames = new Set(
        picked.map((id) => GENRE_BY_ID_LOOKUP(id)?.name).filter(Boolean) as string[],
      );
      if (picked.length < effGenreCount && categoryAnchorPool.length > 0) {
        const anchorCandidates = categoryAnchorPool.filter(
          (g) => !pickedSet.has(g.id) && !isConflictingWithSet(g, pickedSet, pickedNames),
        );
        if (anchorCandidates.length > 0) {
          const anchor = weightedPick(
            anchorCandidates,
            anchorCandidates.map((g) => Math.max(1, nodeWeight(g, channel, marketHeat) - (usedCounts.get(g.id) ?? 0) * 25 + rng() * 20)),
            rng,
          );
          picked.push(anchor.id);
          pickedSet.add(anchor.id);
          pickedNames.add(anchor.name);
        }
      }
      const shuffled = shuffle(genrePool.filter((g) => !pickedSet.has(g.id)), rng);
      while (picked.length < effGenreCount && shuffled.length > 0) {
        const valid = shuffled.filter((g) => !isConflictingWithSet(g, pickedSet, pickedNames));
        const srcList = valid.length > 0 ? valid : shuffled;
        const top = srcList.slice(0, Math.min(20, srcList.length));
        const pick = weightedPick(
          top,
          top.map((g) => Math.max(1, nodeWeight(g, channel, marketHeat) - (usedCounts.get(g.id) ?? 0) * 32 + rng() * 30)),
          rng
        );
        picked.push(pick.id);
        pickedSet.add(pick.id);
        pickedNames.add(pick.name);
        shuffled.splice(shuffled.indexOf(pick), 1);
      }
      genreIds = picked;
      sources = ['完全随机'];
      if (lockedGenreIds.length > 0) sources.push('用户手动选择');
    } else if (mode === 'directed') {
      // 围绕已选扩展：锁定项为锚点（绝不因分类过滤丢失用户显式锁定的流派）
      const seeds = lockedGenreIds.length ? [...lockedGenreIds.slice(0, effGenreCount)] : [];
      sources = ['定向随机'];
      if (lockedGenreIds.length > 0) sources.push('用户手动选择');
      if (seeds.length === 0) {
        const seedSource = categoryAnchorPool.length > 0 ? categoryAnchorPool : genrePool;
        if (seedSource.length > 0) {
          const pick = weightedPick(
            seedSource,
            seedSource.map((g) => Math.max(1, nodeWeight(g, channel, marketHeat) - (usedCounts.get(g.id) ?? 0) * 25 + rng() * 20)),
            rng
          );
          seeds.push(pick.id);
        }
      }
      genreIds = pickAssociates(seeds, genrePool, channel, marketHeat, effGenreCount, rng, true, usedCounts);
    } else {
      // 热榜常见搭配（默认）：优先保留全部用户锁定项，再沿强/中关联扩展
      sources = ['关联随机'];
      if (lockedGenreIds.length > 0) sources.push('用户手动选择');
      if (genrePool.length === 0 && lockedGenreIds.length === 0) {
        genreIds = [];
      } else {
        const seeds: string[] = [];
        if (lockedGenreIds.length > 0) {
          seeds.push(...lockedGenreIds.slice(0, effGenreCount));
        } else {
          const seedSource = categoryAnchorPool.length > 0 ? categoryAnchorPool : genrePool;
          const seedPick = weightedPick(
            seedSource,
            seedSource.map((g) => Math.max(1, nodeWeight(g, channel, marketHeat) - (usedCounts.get(g.id) ?? 0) * 28 + rng() * 20)),
            rng
          );
          seeds.push(seedPick.id);
        }
        genreIds = pickAssociates(
          seeds,
          genrePool,
          channel,
          marketHeat,
          effGenreCount,
          rng,
          i === 0,
          usedCounts
        );
      }
    }

    const tagIds = pickTags(
      genreIds,
      channel,
      category,
      marketHeat,
      effTagCount,
      rng,
      lockedTagIds,
      usedCounts,
      mode === 'pure_random',
      dynTags,
      resolveGenre,
      resolveTag,
    );
    for (const id of [...genreIds, ...tagIds]) {
      usedCounts.set(id, (usedCounts.get(id) ?? 0) + 1);
    }
    if (lockedTagIds.length > 0 && !sources.includes('用户手动选择')) {
      sources.push('用户手动选择');
    }
    if (Object.keys(marketHeat).length > 0 && sampleCount > 0) {
      sources.push('排行榜数据');
    }

    const metrics = computeMetrics(genreIds, tagIds, marketHeat, sampleCount);
    const genresOut = genreIds.map((id) => resolveGenre(id)?.name ?? id).filter(Boolean);
    const tagsOut = tagIds.map((id) => resolveTag(id)?.name ?? id).filter(Boolean);
    const strategyLabel = strategyCycle[i % strategyCycle.length];
    const lockedNameSet = new Set([...lockedGenres, ...lockedTags]);

    results.push({
      id: genId(),
      genres: genresOut,
      tags: tagsOut,
      metrics,
      sources,
      strategyLabel,
      pitchPreview: buildPitchPreview(category, genresOut, tagsOut, strategyLabel, lockedNameSet),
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

export interface SelectionEvaluation {
  marketAffinity: number;
  novelty: number;
  conflictRisk: '低' | '中' | '高';
  conflicts: string[];
  warnings: string[];
}

/** 实时检测「待写入融合结果」的契合度、新颖度与冲突风险（0-token 毫秒级计算） */
export function evaluateSelectionMetrics(params: {
  genres: string[];
  tags: string[];
  channel?: ChannelKey | '';
  category?: string;
  marketHeat?: Record<string, number>;
  sampleCount?: number;
}): SelectionEvaluation {
  const { genres, tags, channel = '', category, marketHeat = {}, sampleCount = 0 } = params;
  const { genreNameToId, tagNameToId } = getEdgeIndex();
  const genreIds = genres.map((n) => genreNameToId[n] ?? n);
  const tagIds = tags.map((n) => tagNameToId[n] ?? n);

  // 逐对检测互斥冲突与跨分类冲突
  const allNames = Array.from(new Set([...genres, ...tags]));
  const conflicts: string[] = [];
  const seenPairs = new Set<string>();
  for (let i = 0; i < allNames.length; i++) {
    for (let j = i + 1; j < allNames.length; j++) {
      const a = allNames[i];
      const b = allNames[j];
      if (hasMutexConflict(a, new Set([b]))) {
        const key = [a, b].sort().join('|');
        if (!seenPairs.has(key)) {
          seenPairs.add(key);
          conflicts.push(`「${a}」与「${b}」设定互斥`);
        }
      }
    }
  }
  const offCat = allNames.filter(
    (n) => isIncompatibleWithCategory(n, category) || (channel === 'male' && FEMALE_ONLY_DYNAMIC_WORDS.has(n)),
  );
  if (offCat.length > 0) {
    conflicts.push(`与当前定位存在跨界偏差：${offCat.slice(0, 3).join('、')}`);
  }

  const base = computeMetrics(genreIds, tagIds, marketHeat, sampleCount);
  // 若用户选了动态热词/自定义词，computeMetrics 找不到静态节点时会略偏低，这里把动态词热度与高新颖度补算进去
  const staticHitCount =
    genreIds.filter((id) => Boolean(GENRE_BY_ID_LOOKUP(id))).length +
    tagIds.filter((id) => Boolean(KEY_TAGS.find((t) => t.id === id))).length;
  const totalCount = genres.length + tags.length;
  let marketAffinity = base.marketAffinity;
  let novelty = base.novelty;
  if (totalCount > staticHitCount && totalCount > 0) {
    const dynNames = allNames.filter((n) => !STATIC_GENRE_NAMES.has(n) && !STATIC_TAG_NAMES.has(n));
    const dynAffAvg =
      dynNames.reduce((s, n) => s + Math.min(92, 58 + Math.round((marketHeat[n] ?? 20) * 0.35)), 0) /
      Math.max(1, dynNames.length);
    const dynRatio = dynNames.length / totalCount;
    marketAffinity = Math.round(marketAffinity * (1 - dynRatio) + dynAffAvg * dynRatio);
    novelty = Math.round(novelty * (1 - dynRatio) + 68 * dynRatio);
  }
  // 冲突扣分
  if (conflicts.length > 0) {
    marketAffinity = Math.max(20, marketAffinity - conflicts.length * 8);
  }

  const conflictRisk: SelectionEvaluation['conflictRisk'] =
    conflicts.length >= 2
      ? '高'
      : conflicts.length === 1
        ? '中'
        : base.conflictRisk === '高'
          ? '中'
          : '低';

  const warnings: string[] = [];
  if (totalCount > 10) {
    warnings.push(`当前共 ${totalCount} 个元素偏多，建议聚焦 3~5 个核心卖点避免稀释主线`);
  }

  return {
    marketAffinity: Math.max(5, Math.min(99, marketAffinity)),
    novelty: Math.max(5, Math.min(99, novelty)),
    conflictRisk,
    conflicts,
    warnings,
  };
}
