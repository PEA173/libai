/**
* 世界设定九方面结构化清单（织网思路，只借分类法不抄实现）。
* 数据真源仍是既有 world_settings / items 实体：这里只按 category/tags/title
* 把已有设定映射到九方面，不新造孤立数据源；映射不上的明示「未归类」，
* 不硬塞。新建该类设定仍走既有 worldApi，category 预填方面名，
* 下次映射自然归入。
*/

export interface WorldAspect {
key: string;
label: string;
/** 一键新建时预填的 category（与既有自由文本分类兼容） */
categoryLabel: string;
hint: string;
keywords: string[];
}

export const WORLD_ASPECTS: WorldAspect[] = [
{
key: 'geography',
label: '地理',
categoryLabel: '地理',
hint: '大陆、城池、秘境、地形气候与疆域分布',
keywords: ['地理', '据点', '城池', '秘境', '地点', '山川', '大陆', '疆域', '地形', '气候', '关卡', '区域'],
},
{
key: 'history',
label: '历史',
categoryLabel: '历史',
hint: '纪元、起源、古史与重大往事',
keywords: ['历史', '纪元', '编年', '起源', '古史', '往事', '年代', '史事'],
},
{
key: 'factions',
label: '势力',
categoryLabel: '势力',
hint: '宗门、家族、王朝、阵营与组织',
keywords: ['势力', '宗门', '门派', '阵营', '家族', '王朝', '组织', '帮派', '冲突', '敌对'],
},
{
key: 'power',
label: '力量体系',
categoryLabel: '力量体系',
hint: '修炼境界、功法、等级与超凡力量来源',
keywords: ['力量', '修炼', '境界', '功法', '体系', '等级', '魔法', '灵力', '法则体系', '神兵', '法宝', '至宝', '异能'],
},
{
key: 'species',
label: '种族生物',
categoryLabel: '种族生物',
hint: '种族、妖兽灵兽、血脉与生物谱系',
keywords: ['种族', '生物', '妖兽', '魔兽', '灵兽', '种群', '血脉', '族群', '物种'],
},
{
key: 'culture',
label: '文化习俗',
categoryLabel: '文化习俗',
hint: '风俗礼仪、节日、语言、服饰饮食',
keywords: ['文化', '习俗', '风俗', '礼仪', '节日', '语言', '服饰', '饮食', '传说', '民俗'],
},
{
key: 'economy',
label: '经济技术',
categoryLabel: '经济技术',
hint: '货币贸易、商会与炼器炼丹等技术',
keywords: ['经济', '货币', '商会', '贸易', '技术', '科技', '炼器', '炼丹', '灵石', '产业', '工坊'],
},
{
key: 'religion',
label: '宗教信仰',
categoryLabel: '宗教信仰',
hint: '神明、祭祀、教会与信仰体系',
keywords: ['宗教', '信仰', '神明', '神祇', '祭祀', '教会', '神殿', '神灵', '供奉'],
},
{
key: 'rules',
label: '规则禁忌',
categoryLabel: '规则禁忌',
hint: '世界规则、禁忌、律法与力量代价',
keywords: ['规则', '禁忌', '禁令', '律法', '天规', '限制', '代价', '天道规则', '法则'],
},
];

export interface WorldAspectItem {
id?: string;
title: string;
content?: string;
category?: string;
tags?: string;
panelKind?: string;
}

export interface WorldAspectBucket<T extends WorldAspectItem = WorldAspectItem> {
aspect: WorldAspect;
items: T[];
}

/** 单条设定归入哪一方面：category 权重最高，其次 tags、title；同分按九方面顺序。 */
export function classifyWorldAspect(item: WorldAspectItem): string | null {
let bestKey: string | null = null;
let bestScore = 0;
for (const aspect of WORLD_ASPECTS) {
let score = 0;
const category = item.category || '';
const tags = item.tags || '';
const title = item.title || '';
for (const kw of aspect.keywords) {
if (category === kw) score = Math.max(score, 100);
else if (category.includes(kw)) score = Math.max(score, 60);
if (tags.includes(kw)) score = Math.max(score, 40);
if (title.includes(kw)) score = Math.max(score, 20);
}
// 物品道具（神兵至宝等）默认归力量体系，除非分类已明确指向别处
if (item.panelKind === 'item' && aspect.key === 'power') score = Math.max(score, 30);
if (score > bestScore) {
bestScore = score;
bestKey = aspect.key;
}
}
return bestScore > 0? bestKey: null;
}

export function groupWorldAspects<T extends WorldAspectItem>(
items: T[],
): { buckets: WorldAspectBucket<T>[]; unclassified: T[]} {
const buckets: WorldAspectBucket<T>[] = WORLD_ASPECTS.map((aspect) => ({ aspect, items: []}));
const byKey = new Map(buckets.map((b) => [b.aspect.key, b]));
const unclassified: T[] = [];
for (const item of items) {
const key = classifyWorldAspect(item);
if (key && byKey.has(key)) byKey.get(key)!.items.push(item);
else unclassified.push(item);
}
return { buckets, unclassified};
}

/** 九方面汇编 Markdown：空缺明示、未归类单列，供设定集导出复用。 */
export function buildWorldAspectMarkdown(items: WorldAspectItem[]): string {
const { buckets, unclassified} = groupWorldAspects(items);
const filled = buckets.filter((b) => b.items.length > 0).length;
let md = `## 世界设定九方面汇编（已覆盖 ${filled}/9 方面，共 ${items.length} 条）\n\n`;
buckets.forEach((bucket, idx) => {
md += `### ${idx + 1}. ${bucket.aspect.label}（${bucket.items.length} 条）\n\n`;
if (bucket.items.length === 0) {
md += `*空缺：暂无${bucket.aspect.label}设定（${bucket.aspect.hint}）。*\n\n`;
return;
}
for (const item of bucket.items) {
md += `#### ${item.title}\n\n`;
md += `${item.content || '暂无描述'}\n\n`;
}
});
if (unclassified.length > 0) {
md += `### 未归类（${unclassified.length} 条，分类未对上九方面）\n\n`;
for (const item of unclassified) {
md += `#### ${item.title}\n\n`;
md += `${item.content || '暂无描述'}\n\n`;
}
}
return md;
}

/* ── 大纲管理三页签的单一分类口径（世界观百科 / 地理空间 / 势力与冲突） ──
 * 此前三处各写一份过滤：地理/势力按 category+tags 命中，百科只按
 * category 排除且漏了「冲突」与 tags——同一条会在百科和地理/势力
 * 页签重复出现、条数重复计；category 同时命中两边（如「宗门据点」）
 * 还会在地理与势力两页签各出现一次。
 * 现在一条只归一个页签：category 命中权重高于 tags；两边同权重时
 * 取 category 里先出现的关键词那一边；都不命中归世界观百科。 */
export type WorldTabKey = 'world' | 'geography' | 'factions';

const GEOGRAPHY_KEYWORDS = ['地理', '据点', '城池', '秘境'];
const FACTION_KEYWORDS = ['势力', '宗门', '门派', '阵营', '冲突'];

function tabScore(category: string, tags: string, keywords: string[], tagKeyword: string): { score: number; pos: number } {
  let pos = -1;
  for (const kw of keywords) {
    const i = category.indexOf(kw);
    if (i >= 0 && (pos < 0 || i < pos)) pos = i;
  }
  if (pos >= 0) return { score: 2, pos };
  if (tags.includes(tagKeyword)) return { score: 1, pos: Number.MAX_SAFE_INTEGER };
  return { score: 0, pos: Number.MAX_SAFE_INTEGER };
}

export function classifyWorldTab(item: Pick<WorldAspectItem, 'category' | 'tags'>): WorldTabKey {
  const category = item.category || '';
  const tags = item.tags || '';
  const geo = tabScore(category, tags, GEOGRAPHY_KEYWORDS, '地理');
  const fac = tabScore(category, tags, FACTION_KEYWORDS, '势力');
  if (geo.score === 0 && fac.score === 0) return 'world';
  if (geo.score !== fac.score) return geo.score > fac.score ? 'geography' : 'factions';
  return geo.pos <= fac.pos ? 'geography' : 'factions';
}

/** 把 world 条目按三页签分开：三份互不重叠，合起来正好是全部。 */
export function partitionWorldTabItems<T extends Pick<WorldAspectItem, 'category' | 'tags'>>(
  items: T[],
): Record<WorldTabKey, T[]> {
  const out: Record<WorldTabKey, T[]> = { world: [], geography: [], factions: [] };
  for (const item of items) out[classifyWorldTab(item)].push(item);
  return out;
}
