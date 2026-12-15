/**
 * 「今日爆款榜对标」的数据层：篇幅 → 平台榜单 → 抓取 → 男女频清洗 → 题材胶囊 → 对标文本。
 *
 * 为什么要单独一个文件：
 *   1. 平台/榜单的选择规则（长篇排除番茄短故事与盐言、短篇只用这两个）是硬规则，
 *      写在组件里会随着 JSX 一起长成不可测的一坨；
 *   2. 「热门题材胶囊」必须由真实榜单数据算出来（题材出现次数 + 在榜名次），
 *      不能是写死的词库——所以聚合也放这里，纯函数、可单测。
 *
 * 数据来源与「AI 扫榜」完全同一条链路（services/rankingApi.getRanking），
 * 不做任何本地兜底榜单；后端标 stale 就照实往上传，界面不许自己编"刚刚更新"。
 */
import type { Book } from '@/services/rankingApi';
import { RANKING_CHANNEL_PLATFORMS } from '@/constants/rankingChannels';

/** 'long' | 'short' | '' 之外的值一律按长篇处理（历史项目没有 story_length） */
export type BenchmarkLength = 'long' | 'short' | '';

export type BenchmarkGender = 'male' | 'female' | 'short';

export interface BoardSpec {
  platform: string;
  platformLabel: string;
  rankType: string;
  gender: BenchmarkGender;
}

/** 短篇只用这两个：番茄「短故事」频道 + 盐言故事。 */
const SHORT_BOARDS: BoardSpec[] = [
  { platform: 'fanqie', platformLabel: '番茄短故事', rankType: '短故事', gender: 'short' },
  { platform: 'zhihu_yanyan', platformLabel: '盐言故事', rankType: '热度榜', gender: 'female' },
];

/**
 * 长篇：除「番茄短故事」与「盐言」之外的所有在采平台。
 * 红果短剧已于 2026-12 下架，不再纳入（用户明确要求）。
 * 每个平台只取一个代表榜（日更的大热/月票/阅读榜），避免一次抓十几个榜把页面拖死。
 */
const LONG_BOARDS_MALE: BoardSpec[] = [
  { platform: 'fanqie', platformLabel: '番茄小说', rankType: '阅读榜', gender: 'male' },
  { platform: 'qimao', platformLabel: '七猫中文网', rankType: '大热榜·日', gender: 'male' },
  { platform: 'qidian', platformLabel: '起点中文网', rankType: '月票榜', gender: 'male' },
  { platform: 'faloo', platformLabel: '飞卢小说', rankType: '月票榜', gender: 'male' },
];

const LONG_BOARDS_FEMALE: BoardSpec[] = [
  { platform: 'fanqie', platformLabel: '番茄小说', rankType: '阅读榜', gender: 'female' },
  { platform: 'qimao', platformLabel: '七猫中文网', rankType: '大热榜·日', gender: 'female' },
  { platform: 'jjwxc', platformLabel: '晋江文学城', rankType: '总分榜', gender: 'female' },
];

/**
 * 按篇幅 + 频道给出要抓的榜单。
 * 频道为空时按男频抓，并让界面明示"未选频道，暂按男频"——不静默替用户决定。
 */
export function boardSpecs(length: BenchmarkLength, channel: 'male' | 'female' | '' ): BoardSpec[] {
  if (length === 'short') return SHORT_BOARDS;
  return channel === 'female' ? LONG_BOARDS_FEMALE : LONG_BOARDS_MALE;
}

/** 该频道下所有平台的题材分类（用于判断一本书的题材是否"串频道"） */
function categorySets(gender: 'male' | 'female' | 'short'): Set<string> {
  const set = new Set<string>();
  for (const platform of RANKING_CHANNEL_PLATFORMS) {
    for (const ch of platform.channels ?? []) {
      if (ch.gender !== gender) continue;
      for (const sub of ch.subCategories ?? []) {
        const name = String(sub.name ?? '').trim();
        if (name && name !== '全部分类') set.add(name);
      }
    }
  }
  return set;
}

const MALE_CATEGORIES = categorySets('male');
const FEMALE_CATEGORIES = categorySets('female');

/**
 * 男女频清洗：后端 gender 参数只是"请求哪个频道"，多平台混榜时仍可能夹带对面频道的书。
 * 规则：题材明确属于对面频道、且不属于本频道 → 丢掉；两边都能解释的题材（如「脑洞」）保留。
 */
export function filterByChannel(books: Book[], channel: 'male' | 'female' | 'short'): Book[] {
  if (channel === 'short') return books;
  const mine = channel === 'male' ? MALE_CATEGORIES : FEMALE_CATEGORIES;
  const other = channel === 'male' ? FEMALE_CATEGORIES : MALE_CATEGORIES;
  return books.filter((b) => {
    const cat = String(b.category ?? '').trim();
    if (!cat) return true;
    const inMine = mine.has(cat);
    const inOther = other.has(cat);
    if (inMine) return true;
    if (inOther) return false;
    return true; // 两边表都没有的平台自定义题材：不擅自丢弃
  });
}

interface CategoryCrossMap {
  /** 各平台原生分类名（必须与 constants/rankingChannels.ts 一致） */
  platforms: Partial<Record<'fanqie' | 'qimao' | 'qidian' | 'faloo' | 'zhihu_yanyan', string>>;
  /** 跨平台同义词簇（用于总榜回退过滤，覆盖晋江结构串、飞卢/七猫/起点变体） */
  synonyms: string[];
}

/**
 * 标准分类（男频 19 类 + 女频 18 类）→ 各平台原生分类 & 同义词簇。
 * 保留现有 19/18 类作为统一真源（不破坏流派库、标签库和旧项目），在抓榜层完成跨平台翻译。
 */
const CATEGORY_CROSS_MAP: Record<string, CategoryCrossMap> = {
  // === 男频 19 类 ===
  西方奇幻: {
    platforms: { fanqie: '西方奇幻', qimao: '玄幻奇幻', qidian: '奇幻', faloo: '玄幻奇幻' },
    synonyms: ['西方奇幻', '奇幻', '玄幻奇幻', '西幻', '魔法', '异世', '异世大陆', '神话传说'],
  },
  东方仙侠: {
    platforms: { fanqie: '东方仙侠', qimao: '武侠仙侠', qidian: '仙侠', faloo: '武侠仙侠' },
    synonyms: ['东方仙侠', '仙侠', '修仙', '修真', '武侠仙侠', '武侠修真', '玄幻仙侠', '古典仙侠', '幻想修仙'],
  },
  传统玄幻: {
    platforms: { fanqie: '传统玄幻', qimao: '玄幻奇幻', qidian: '玄幻', faloo: '玄幻奇幻' },
    synonyms: ['传统玄幻', '东方玄幻', '玄幻', '玄幻奇幻', '高武世界', '异世大陆'],
  },
  玄幻脑洞: {
    platforms: { fanqie: '玄幻脑洞', qimao: '玄幻奇幻', qidian: '玄幻', faloo: '玄幻奇幻' },
    synonyms: ['玄幻脑洞', '玄幻', '玄幻奇幻', '东方玄幻', '诸天无限'],
  },
  科幻末世: {
    platforms: { fanqie: '科幻末世', qimao: '科幻', qidian: '科幻', faloo: '科幻网游' },
    synonyms: ['科幻末世', '科幻', '末世', '未来科幻', '科幻网游', '星际', '幻想未来'],
  },
  都市日常: {
    platforms: { fanqie: '都市日常', qimao: '都市', qidian: '都市', faloo: '都市言情' },
    synonyms: ['都市日常', '都市', '现实', '都市生活', '都市言情'],
  },
  都市修真: {
    platforms: { fanqie: '都市修真', qimao: '都市', qidian: '都市', faloo: '都市言情' },
    synonyms: ['都市修真', '都市异能', '都市', '修真', '异术超能'],
  },
  都市高武: {
    platforms: { fanqie: '都市高武', qimao: '都市', qidian: '都市', faloo: '玄幻奇幻' },
    synonyms: ['都市高武', '高武', '都市异能', '都市', '异能'],
  },
  都市种田: {
    platforms: { fanqie: '都市种田', qimao: '都市', qidian: '都市', faloo: '都市言情' },
    synonyms: ['都市种田', '种田', '都市', '乡村', '神豪'],
  },
  都市脑洞: {
    platforms: { fanqie: '都市脑洞', qimao: '都市', qidian: '都市', faloo: '都市言情' },
    synonyms: ['都市脑洞', '都市异能', '都市', '脑洞'],
  },
  战神赘婿: {
    platforms: { fanqie: '战神赘婿', qimao: '都市', qidian: '都市', faloo: '都市言情' },
    synonyms: ['战神赘婿', '战神', '赘婿', '神医', '兵王', '都市'],
  },
  历史古代: {
    platforms: { fanqie: '历史古代', qimao: '历史', qidian: '历史', faloo: '军事历史' },
    synonyms: ['历史古代', '历史', '军事历史', '架空历史', '古代'],
  },
  历史脑洞: {
    platforms: { fanqie: '历史脑洞', qimao: '历史', qidian: '历史', faloo: '军事历史' },
    synonyms: ['历史脑洞', '历史', '军事历史', '架空历史'],
  },
  抗战谍战: {
    platforms: { fanqie: '抗战谍战', qimao: '军事', qidian: '军事', faloo: '军事历史' },
    synonyms: ['抗战谍战', '军事', '抗战', '谍战', '军事历史', '战争', '战争幻想'],
  },
  悬疑灵异: {
    platforms: { fanqie: '悬疑灵异', qimao: '奇闻异事', qidian: '悬疑灵异', faloo: '恐怖灵异' },
    synonyms: ['悬疑灵异', '悬疑', '灵异', '奇闻异事', '恐怖灵异', '灵异神怪', '惊悚', '诡异'],
  },
  悬疑脑洞: {
    platforms: { fanqie: '悬疑脑洞', qimao: '奇闻异事', qidian: '悬疑灵异', faloo: '恐怖灵异' },
    synonyms: ['悬疑脑洞', '悬疑', '悬疑灵异', '恐怖灵异', '灵异神怪', '奇闻异事', '规则怪谈', '惊悚'],
  },
  游戏体育: {
    platforms: { fanqie: '游戏体育', qimao: '游戏', qidian: '游戏', faloo: '科幻网游' },
    synonyms: ['游戏体育', '游戏', '体育', '网游', '虚拟网游', '电竞', '科幻网游', '网游电竞'],
  },
  动漫衍生: {
    platforms: { fanqie: '动漫衍生', qimao: 'N次元', qidian: '轻小说', faloo: '同人小说' },
    synonyms: ['动漫衍生', '同人', '同人小说', '动漫同人', '轻小说', 'N次元', '二次元', '综漫'],
  },
  男频衍生: {
    platforms: { fanqie: '男频衍生', qimao: 'N次元', qidian: '诸天无限', faloo: '同人小说' },
    synonyms: ['男频衍生', '同人', '同人小说', '动漫同人', '影视同人', '诸天无限', '轻小说', 'N次元'],
  },

  // === 女频 18 类（与男频不重名的补充项；重名项科幻末世/游戏体育/悬疑脑洞已覆盖，按女频在 platformCategoryFor 特判） ===
  古风世情: {
    platforms: { fanqie: '古风世情', qimao: '古代言情', zhihu_yanyan: '言情' },
    synonyms: ['古风世情', '古代言情', '古言', '古色古香', '世情', '架空历史'],
  },
  古言脑洞: {
    platforms: { fanqie: '古言脑洞', qimao: '古代言情', zhihu_yanyan: '脑洞' },
    synonyms: ['古言脑洞', '古代言情', '古言', '古色古香', '架空历史', '穿越'],
  },
  宫斗宅斗: {
    platforms: { fanqie: '宫斗宅斗', qimao: '宫闱宅斗', zhihu_yanyan: '言情' },
    synonyms: ['宫斗宅斗', '宫闱宅斗', '宫斗', '宅斗', '古代言情', '古色古香', '架空历史'],
  },
  玄幻言情: {
    platforms: { fanqie: '玄幻言情', qimao: '玄幻仙侠', zhihu_yanyan: '脑洞' },
    synonyms: ['玄幻言情', '玄幻仙侠', '仙侠', '奇幻', '幻想未来', '古色古香'],
  },
  种田: {
    platforms: { fanqie: '种田', qimao: '古代言情', zhihu_yanyan: '言情' },
    synonyms: ['种田', '经商', '古代言情', '古色古香', '架空历史', '年代'],
  },
  年代: {
    platforms: { fanqie: '年代', qimao: '现代言情', zhihu_yanyan: '现实情感' },
    synonyms: ['年代', '现代言情', '近代现代', '七零', '八零', '九零'],
  },
  现言脑洞: {
    platforms: { fanqie: '现言脑洞', qimao: '现代言情', zhihu_yanyan: '脑洞' },
    synonyms: ['现言脑洞', '现代言情', '现言', '近代现代', '脑洞'],
  },
  快穿: {
    platforms: { fanqie: '快穿', qimao: '玄幻仙侠', zhihu_yanyan: '脑洞' },
    synonyms: ['快穿', '穿书', '系统', '幻想未来', '玄幻仙侠'],
  },
  青春甜宠: {
    platforms: { fanqie: '青春甜宠', qimao: '现代言情', zhihu_yanyan: '甜宠' },
    synonyms: ['青春甜宠', '甜宠', '校园', '现代言情', '近代现代'],
  },
  星光璀璨: {
    platforms: { fanqie: '星光璀璨', qimao: '现代言情', zhihu_yanyan: '言情' },
    synonyms: ['星光璀璨', '娱乐圈', '现代言情', '近代现代'],
  },
  女频悬疑: {
    platforms: { fanqie: '女频悬疑', qimao: '现代言情', zhihu_yanyan: '悬疑' },
    synonyms: ['女频悬疑', '悬疑', '推理', '惊悚', '刑侦'],
  },
  职场婚恋: {
    platforms: { fanqie: '职场婚恋', qimao: '现代言情', zhihu_yanyan: '现实情感' },
    synonyms: ['职场婚恋', '职场', '婚恋', '现代言情', '近代现代'],
  },
  豪门总裁: {
    platforms: { fanqie: '豪门总裁', qimao: '现代言情', zhihu_yanyan: '言情' },
    synonyms: ['豪门总裁', '豪门', '总裁', '现代言情', '近代现代'],
  },
  民国言情: {
    platforms: { fanqie: '民国言情', qimao: '古代言情', zhihu_yanyan: '言情' },
    synonyms: ['民国言情', '民国', '近代现代', '古代言情'],
  },
  女频衍生: {
    platforms: { fanqie: '女频衍生', qimao: '现代言情', zhihu_yanyan: '言情' },
    synonyms: ['女频衍生', '衍生', '同人', '二次元', '影视'],
  },
};

/** 把标准分类翻译成指定平台的原生分类名（供 getRanking 直抓分类榜） */
export function platformCategoryFor(
  platform: string,
  topics: string[],
  gender?: BenchmarkGender,
): string | undefined {
  const primary = topics.map((t) => String(t ?? '').trim()).filter(Boolean)[0];
  if (!primary) return undefined;
  // 七猫女频与男频的「科幻末世 / 游戏体育」原生名不同
  if (platform === 'qimao' && gender === 'female') {
    if (primary === '科幻末世') return '未来科幻';
    if (primary === '游戏体育') return '网游电竞';
    if (primary === '悬疑脑洞') return '现代言情';
  }
  const entry = CATEGORY_CROSS_MAP[primary];
  if (entry) {
    return entry.platforms[platform as keyof CategoryCrossMap['platforms']];
  }
  // 未登记的自定义词：如果是该平台自身合法分类名就直接透传
  const plat = RANKING_CHANNEL_PLATFORMS.find((p) => p.id === platform);
  if (plat) {
    for (const ch of plat.channels ?? []) {
      if (gender && ch.gender !== gender) continue;
      if ((ch.subCategories ?? []).some((s) => s.name === primary)) return primary;
    }
  }
  return undefined;
}

/** 展开跨平台同义词簇：让「东方仙侠」能命中起点的「仙侠」、飞卢的「武侠修真」、七猫的「武侠仙侠」 */
export function expandTopicSynonyms(topics: string[]): string[] {
  const out = new Set<string>();
  for (const raw of topics) {
    const key = String(raw ?? '').trim();
    if (!key) continue;
    out.add(key);
    const entry = CATEGORY_CROSS_MAP[key];
    if (entry) {
      for (const s of entry.synonyms) out.add(s);
    }
  }
  return [...out];
}

/** 只抓当前题材（分类 / 核心流派 / 关键标签任一命中，自动展开跨平台同义词），空值表示不过滤 */
export function filterByTopic(books: Book[], topic: string[]): Book[] {
  const keys = expandTopicSynonyms(topic);
  if (keys.length === 0) return books;
  return books.filter((b) => {
    const hay = [b.category, b.subCategory, ...(b.tags ?? [])]
      .map((v) => String(v ?? ''))
      .join('|');
    return keys.some((k) => hay.includes(k));
  });
}

/**
 * 热度数值格式化。只负责数量级，不带单位——单位由 heatTextOf 决定。
 * 0 / 缺失返回「未知」：平台没给就是没给，不许显示成 0（会被读成"没人看"）。
 */
export function formatHeat(heat: number | null | undefined): string {
  const n = Number(heat ?? 0);
  if (!Number.isFinite(n) || n <= 0) return '未知';
  if (n >= 100000000) return `${(n / 100000000).toFixed(1)}亿`;
  if (n >= 10000) return `${(n / 10000).toFixed(1)}万`;
  return String(Math.round(n));
}

/**
 * 「数值 + 口径」拼成一个可读片段。
 *
 * 六个平台的 heat 是六种东西：番茄=在读、晋江=总积分、起点/飞卢按榜单是月票或点击、
 * 七猫/盐言=热度。单位只认后端返回的 heatLabel；后端没给就写「热度」，
 * 绝不按平台名猜一个「在读」——把 223 亿积分写成「223.7亿在读」是最坏的一种谎。
 */
export function heatTextOf(book: Pick<Book, 'heat' | 'heatLabel'>): string {
  const label = String(book.heatLabel ?? '').trim();
  const value = Number(book.heat ?? 0);
  if (!Number.isFinite(value) || value <= 0) return `${label || '热度'}未取到`;
  return `${formatHeat(value)}${label || '热度'}`;
}

export interface PlatformGroup {
  spec: BoardSpec;
  books: Book[];
  /** 后端回报这批数据的真实时间；null = 后端也说不清 */
  asOf?: string | null;
  stale?: boolean;
  error?: string;
}

export interface GrabResult {
  groups: PlatformGroup[];
  /** 真正拿到书的平台数 / 抓取成功的榜单数 */
  platformCount: number;
  bookCount: number;
  failed: string[];
}

/** 每个平台留前 N 本（默认 5，按用户的"各平台热榜前五"） */
export function topPerPlatform(books: Book[], n = 5): Book[] {
  return [...books].sort((a, b) => (a.rank ?? 9999) - (b.rank ?? 9999)).slice(0, n);
}

export interface TopicChip {
  /** 胶囊上的字（来自榜单真实标签 / 题材） */
  name: string;
  /** 出现次数（多少本在榜） */
  count: number;
  /** 这些书来自几个平台（同一题材跨平台出现，说明是真趋势而不是单站偏好） */
  platforms: number;
}

/** 泛词不做胶囊：它们不构成"题材"，点进去也帮不上选题 */
const GENERIC_TAGS = new Set([
  '爽文', '热血', '轻松', '节奏', '爽点', '单女主', '双男主', '完结', '连载中', '免费', '会员',
  '小说', '推荐', '热门', '精品', '爆款', '新书', '老书', '爽', '甜', '虐',
]);

/**
 * 结构词不做胶囊：它们是榜单的「怎么分」，不是「写什么」。
 * 晋江的分类是「原创-言情-近代现代-爱情」这种结构串，四段全是结构词，
 * 拿它当题材会得到「言情」「近代现代」这种点进去毫无信息量的胶囊。
 */
const STRUCTURAL_TAGS = new Set([
  '原创', '言情', '纯爱', '无CP', '百合', '爱情', '剧情', '近代现代', '古色古香',
  '幻想未来', '架空历史', '未知', '全部分类', '综合',
]);

/**
 * 热门题材胶囊：从抓到的这批书里按「题材出现次数」聚合。
 *
 * 题材来源按"具体 → 笼统"取一个：二级分类（七猫的「都市高武」）> 标签 >
 * 一级分类。每本书对同一个胶囊只计一次，避免标签多的书把某个词刷上去。
 * 全部来自这次抓到的真实书目，不是固定词库。
 */
export function aggregateTopicChips(books: Book[], n = 5): TopicChip[] {
  // rankSum 只用于排序（同出现次数时，越靠榜前的题材越热），不外露
  const map = new Map<string, { name: string; count: number; rankSum: number; platforms: Set<string> }>();

  const add = (name: string, platform: string, rank: number) => {
    const key = name.trim();
    if (!key || key.length > 8) return;
    if (GENERIC_TAGS.has(key) || STRUCTURAL_TAGS.has(key)) return;
    const prev = map.get(key);
    if (prev) {
      prev.count += 1;
      prev.rankSum += rank;
      prev.platforms.add(platform);
    } else {
      map.set(key, { name: key, count: 1, rankSum: rank, platforms: new Set([platform]) });
    }
  };

  /**
   * 胶囊要读起来像「题材」（用户样例：都市高武 / 末世囤货求生），
   * 单靠标签会得到「神豪」「返利」这种散词，所以优先拼成「题材+玩法」；
   * 题材过长或标签已包含在题材里时退回信息量更大的那一个。
   */
  const compose = (category: string, tag: string): string => {
    const cat = category.trim();
    const t = tag.trim();
    if (GENERIC_TAGS.has(t) || STRUCTURAL_TAGS.has(t)) return '';
    if (!cat) return t;
    if (!t) return cat;
    if (t.includes(cat)) return t;
    if (cat.includes(t)) return cat;
    if (cat.length > 4) return t;
    const joined = `${cat}${t}`;
    return joined.length <= 8 ? joined : t;
  };

  for (const b of books) {
    const platform = String(b.platform ?? '');
    const rank = Number(b.rank ?? 9999) || 9999;
    const cat = String(b.category ?? '').trim();
    // 带分隔符的分类是结构串（晋江「原创-言情-近代现代-爱情」），整段不能当题材
    const catIsStructured = cat.includes('-') || cat.includes('·');
    const sub = String(b.subCategory ?? '').trim();
    const tags = (b.tags ?? [])
      .map((x) => String(x ?? '').trim())
      .filter((t) => t && !GENERIC_TAGS.has(t) && !STRUCTURAL_TAGS.has(t));

    let names: string[] = [];
    if (sub && !catIsStructured) {
      // 二级分类最具体：七猫「都市高武」直接就是这个胶囊该有的样子
      names = [sub];
    } else if (tags.length > 0) {
      names = tags.map((t) => compose(catIsStructured ? '' : cat, t));
    } else if (cat && !catIsStructured) {
      names = [cat];
    }

    for (const name of new Set(names.filter(Boolean))) add(name, platform, rank);
  }

  return [...map.values()]
    .map((c) => ({ name: c.name, count: c.count, platforms: c.platforms.size, rankAvg: c.rankSum / c.count }))
    // 出现次数优先；同样多时看平均在榜名次（越靠前越热），再看跨了几个平台
    .sort((a, b) => (b.count - a.count) || (a.rankAvg - b.rankAvg) || (b.platforms - a.platforms) || a.name.localeCompare(b.name))
    .slice(0, n)
    .map(({ name, count, platforms }) => ({ name, count, platforms }));
}

/** 频道 → 界面上的人话 */
export function genderLabel(gender: BenchmarkGender, length: BenchmarkLength): string {
  if (length === 'short') return '短篇';
  return gender === 'female' ? '女频' : '男频';
}

/**
 * 对标文本：按用户给的样例格式
 *   【今日番茄男频爆款榜 Top3 对标】
 *   1. 《书名》[历史脑洞 · 18.9万]：简介…
 */
export function buildBenchmarkText(groups: PlatformGroup[], opts: {
  length: BenchmarkLength;
  channel: 'male' | 'female' | '';
  topN?: number;
}): string {
  const topN = opts.topN ?? 5;
  const lines: string[] = [];
  for (const g of groups) {
    const books = topPerPlatform(g.books, topN);
    if (books.length === 0) continue;
    const label = genderLabel(g.spec.gender, opts.length);
    lines.push(`【今日${g.spec.platformLabel}${label}爆款榜 Top${books.length} 对标】`);
    books.forEach((b, i) => {
      const desc = String(b.description ?? '').replace(/\s+/g, ' ').trim();
      const tail = desc ? `：${desc}` : '';
      // 单位随书走：番茄是在读、晋江是积分、起点/飞卢是月票或点击。
      // 后端没给 heatLabel 才退回「热度」，并且同一行里不出现两个平台的数相加。
      lines.push(`${i + 1}. 《${b.name}》[${b.category || '题材未知'} · ${heatTextOf(b)}]${tail}`);
    });
    lines.push('');
  }
  return lines.join('\n').trim();
}

/**
 * 填进输入框的摘要：25 本书全塞进去会把输入框撑爆，也不便二次编辑。
 * 所以输入框只放"结论级"摘要（平台 + 前 3 书名 + 共性题材），完整清单在页面对标卡片里看。
 */
export function buildBenchmarkDigest(groups: PlatformGroup[], opts: {
  length: BenchmarkLength;
  channel: 'male' | 'female' | '';
  asOfText?: string;
}): string {
  const parts: string[] = [];
  const head = `【今日爆款对标 · ${genderLabel(opts.channel === 'female' ? 'female' : 'male', opts.length)}${opts.asOfText ? ` · ${opts.asOfText}` : ''}】`;
  parts.push(head);
  const all: Book[] = [];
  for (const g of groups) {
    const books = topPerPlatform(g.books, 5);
    if (books.length === 0) continue;
    all.push(...books);
    const names = books.slice(0, 3).map((b) => `《${b.name}》`).join('｜');
    parts.push(`${g.spec.platformLabel}：${names}`);
  }
  const chips = aggregateTopicChips(all, 5);
  if (chips.length > 0) {
    parts.push(`共性题材：${chips.map((c) => `${c.name}(${c.count})`).join('、')}`);
  }
  return parts.join('\n');
}

/**
 * 抓榜：与「AI 扫榜」同一条链路（services/rankingApi.getRanking），不读任何本地兜底榜。
 * 单榜单失败不影响其他平台；失败原因原样带回界面，不假装"已抓到"。
 */
export async function grabBenchmark(
  specs: BoardSpec[],
  opts: {
    channel: 'male' | 'female' | 'short';
    /** 只抓这些题材（分类/流派/标签）；空数组 = 全部题材 */
    topics?: string[];
    topN?: number;
    limit?: number;
    timeoutMs?: number;
  }
): Promise<GrabResult> {
  const { getRanking } = await import('@/services/rankingApi');
  const timeoutMs = opts.timeoutMs ?? 15000;
  const limit = opts.limit ?? 30;
  const topN = opts.topN ?? 5;

  const topics = (opts.topics ?? []).map((t) => String(t ?? '').trim()).filter(Boolean);

  const settled = await Promise.allSettled(specs.map(async (spec) => {
    const fetchBoard = async (category?: string) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        return await getRanking(spec.platform, spec.rankType, category, spec.gender, controller.signal, limit, 0);
      } finally {
        clearTimeout(timer);
      }
    };

    const mappedCategory = topics.length > 0 ? platformCategoryFor(spec.platform, topics, spec.gender) : undefined;
    if (mappedCategory) {
      const catRes = await fetchBoard(mappedCategory);
      if ((catRes?.books?.length ?? 0) > 0) {
        return { spec, res: catRes, usedCategoryBoard: true };
      }
    }
    // 未配置分类榜或该平台分类榜暂未入库时，回退抓全站总榜 + 跨平台同义词过滤
    const allRes = await fetchBoard(undefined);
    return { spec, res: allRes, usedCategoryBoard: false };
  }));

  const groups: PlatformGroup[] = [];
  const failed: string[] = [];
  settled.forEach((r, i) => {
    const spec = specs[i];
    if (r.status === 'rejected') {
      groups.push({ spec, books: [], error: String((r.reason as Error)?.message ?? r.reason) });
      failed.push(spec.platformLabel);
      return;
    }
    const { res, usedCategoryBoard } = r.value;
    const raw = res?.books ?? [];
    const byChannel = filterByChannel(raw, opts.channel);
    const cleaned = usedCategoryBoard ? byChannel : filterByTopic(byChannel, topics);
    groups.push({
      spec,
      books: topPerPlatform(cleaned, topN),
      asOf: res?.snapshot_at ?? res?.dataAsOf ?? null,
      stale: !!res?.stale,
      error: raw.length === 0 ? '这个榜单这次没有返回书目' : undefined,
    });
    if (raw.length === 0) failed.push(spec.platformLabel);
  });

  const bookCount = groups.reduce((n, g) => n + g.books.length, 0);
  return {
    groups,
    platformCount: groups.filter((g) => g.books.length > 0).length,
    bookCount,
    failed,
  };
}
