/**
 * coverCategoryPalette - T-424：番茄频道分类 ⇄ 封面配色样式 的映射与频道归属
 *
 * 分类清单**不在这里硬编码**：唯一真源是番茄榜单分类表
 * （backend/app/services/crawler_simple.py:658 FanqieCrawler.CATEGORY_MAP），
 * 前端镜像在 constants/creationLexicon.ts:29 CREATION_CATEGORIES（男频 19 / 女频 18，
 * 与后端逐条一致，由 t424 测试解析后端源码比对）。取镜像而不是新开接口，是因为
 * 后端目录本任务禁改，且该镜像已被「作品孵化中心」长期使用，是既有唯一前端真源。
 *
 * 本文件只回答两件事：
 *   1. 某个番茄分类属于哪个频道（一个分类可以两边都在，如「悬疑脑洞」）；
 *   2. 某个番茄分类用我们哪一套配色样式（COVER_TEXT_GENRES 的 6 套之一）。
 *
 * 映射依据分两档，都写在行尾：
 *   · 名称直含：分类名或它的近义词本身就是样式名的别名；
 *   · 领域推断：名称里没有近义字样，按该分类的既有题材归属取最贴的一套。
 * 领域推断的条目在 T-424 报告里单列，用户可否决后一行改完。
 */
import {
  CREATION_CATEGORIES,
  CREATION_CHANNELS,
  type ChannelKey,
} from '../../constants/creationLexicon';
import type { CoverPlatformId } from './coverPlatformSpecs';
import type { CoverTextGenreId } from './coverTextStyleSpecs';

/** 频道就是「男频 / 女频」，与孵化中心同一套键（male / female），不另造词 */
export type CoverChannelId = ChannelKey;

export type CoverTextPlatformId = CoverPlatformId;

export interface CoverTextPlatformDef {
  readonly id: CoverTextPlatformId;
  readonly label: string;
  readonly categories: Readonly<Record<CoverChannelId, readonly string[]>>;
}

export const DEFAULT_COVER_PLATFORM: CoverTextPlatformId = 'fanqie';

/** 各平台分类表：番茄沿用 CREATION_CATEGORIES 唯一真源，其余平台使用各自常见主分类 */
export const COVER_TEXT_PLATFORMS: readonly CoverTextPlatformDef[] = [
  {
    id: 'fanqie',
    label: '番茄',
    categories: CREATION_CATEGORIES,
  },
  {
    id: 'qimao',
    label: '七猫',
    categories: {
      male: ['都市', '玄幻奇幻', '武侠仙侠', '历史', '军事', '科幻末世', '悬疑灵异', '游戏体育', '奇幻脑洞', '现实题材'],
      female: ['现代言情', '古代言情', '幻想言情', '浪漫青春', '悬疑推理', '年代重生', '宫闱宅斗', '总裁豪门', '种田经商'],
    },
  },
  {
    id: 'qidian',
    label: '起点',
    categories: {
      male: [
        '玄幻', '奇幻', '武侠', '仙侠', '都市', '现实', '军事', '历史',
        '游戏', '体育', '科幻', '诸天无限', '悬疑', '轻小说', '短篇',
      ],
      female: [
        '古代言情', '仙侠奇缘', '现代言情', '浪漫青春', '玄幻言情',
        '悬疑推理', '科幻空间', '游戏竞技', '轻小说', '现实生活',
      ],
    },
  },
  {
    id: 'jinjiang',
    label: '晋江',
    categories: {
      male: [
        '无CP', '原创男主', '衍生男主', '科幻未来', '玄幻奇幻', '悬疑推理', '历史架空',
      ],
      female: [
        '古代言情', '现代言情', '幻想未来', '纯爱', '百合',
        '衍生同人', '无CP', '悬疑灵异', '穿书快穿', '年代种田',
      ],
    },
  },
  {
    id: '17k',
    label: '17K',
    categories: {
      male: ['玄幻奇幻', '仙侠武侠', '都市小说', '历史军事', '游戏竞技', '科幻末世', '悬疑灵异'],
      female: ['古装言情', '都市言情', '幻想言情', '浪漫青春', '悬疑推理', '现实题材'],
    },
  },
  {
    id: 'zongheng',
    label: '纵横',
    categories: {
      male: ['奇幻玄幻', '武侠仙侠', '历史军事', '都市娱乐', '科幻游戏', '悬疑灵异', '竞技同人'],
      female: ['古代言情', '现代言情', '玄幻言情', '青春校园', '悬疑灵异'],
    },
  },
  {
    id: 'feilu',
    label: '飞卢',
    categories: {
      male: ['同人小说', '都市言情', '玄幻奇幻', '科幻网游', '历史军事', '恐怖灵异', '武侠仙侠', '二次元'],
      female: ['同人言情', '现代言情', '古代言情', '幻想言情', '青春甜宠'],
    },
  },
];

export const COVER_CHANNELS: readonly CoverChannelId[] = CREATION_CHANNELS.map((item) => item.id);

export const DEFAULT_COVER_CHANNEL: CoverChannelId = 'male';

/** 默认分类与 DEFAULT_GENRE（xuanhuan）对得上：东方仙侠 → xuanhuan */
export const DEFAULT_COVER_CATEGORY = '东方仙侠';

/** 映射缺项时的兜底样式（有 t424 完整性测试盯着，正常跑不到） */
const FALLBACK_GENRE: CoverTextGenreId = 'xuanhuan';

/**
 * 番茄分类 → 配色样式。按分类名索引，两个频道共有的分类只写一次。
 * 依据见行尾注释；「领域推断」= 名称无近义字样，按既有题材归属取最贴的一套。
 */
export const CATEGORY_PALETTE_GENRE: Readonly<Record<string, CoverTextGenreId>> = {
  /* ── 男频 ── */
  '西方奇幻': 'xifang', // 名称直含
  '东方仙侠': 'xuanhuan', // 名称直含（xuanhuan 的别名里就有「东方仙侠」）
  '都市日常': 'dushi', // 名称直含
  '都市修真': 'dushi', // 名称直含
  '都市高武': 'dushi', // 名称直含
  '都市种田': 'dushi', // 名称直含
  '都市脑洞': 'dushi', // 名称直含
  '传统玄幻': 'xuanhuan', // 名称直含（玄幻）
  '玄幻脑洞': 'xuanhuan', // 名称直含（玄幻）
  '悬疑灵异': 'xuanyi', // 名称直含（悬疑）
  '历史古代': 'xuanhuan', // 领域推断：古装东方叙事，书法体 + 金白最贴
  '历史脑洞': 'xuanhuan', // 领域推断：同「历史古代」
  '战神赘婿': 'dushi', // 领域推断：都市爽文典型（dushi 别名含「都市爽文」）
  '抗战谍战': 'xuanyi', // 领域推断：冷色紧张叙事，六套里没有军事向
  '动漫衍生': 'xuanhuan', // 领域推断：幻想向，六套里没有二次元向
  '男频衍生': 'xuanhuan', // 领域推断：同人衍生，取幻想向
  /* ── 两频道共有 ── */
  '科幻末世': 'kehuan', // 名称直含（科幻）
  '悬疑脑洞': 'xuanyi', // 名称直含（悬疑）
  '游戏体育': 'dushi', // 领域推断：电竞/竞技都是现代都市底
  /* ── 女频 ── */
  '玄幻言情': 'yanqing', // 名称直含（言情）
  '民国言情': 'yanqing', // 名称直含（言情）
  '现言脑洞': 'yanqing', // 名称直含（现言在别名里）
  '古言脑洞': 'yanqing', // 名称直含（古言在别名里）
  '青春甜宠': 'yanqing', // 名称直含（青春 / 甜宠都在别名里）
  '古风世情': 'yanqing', // 领域推断：古代言情
  '宫斗宅斗': 'yanqing', // 领域推断：古代言情
  '豪门总裁': 'yanqing', // 领域推断：现代言情
  '职场婚恋': 'yanqing', // 领域推断：现代言情
  '年代': 'yanqing', // 领域推断：年代情感
  '快穿': 'yanqing', // 领域推断：女频快穿以情感线为主
  '星光璀璨': 'yanqing', // 领域推断：娱乐圈情感
  '种田': 'yanqing', // 领域推断：女频田园生活，柔色不抢戏
  '女频衍生': 'yanqing', // 领域推断：女频同人衍生
  '女频悬疑': 'xuanyi', // 名称直含（悬疑）
};

/** 该频道在指定平台下有哪些分类（缺省平台回落番茄分类表） */
export function categoriesOfPlatformChannel(
  platform: CoverTextPlatformId,
  channel: CoverChannelId,
): readonly string[] {
  const hit = COVER_TEXT_PLATFORMS.find((p) => p.id === platform) ?? COVER_TEXT_PLATFORMS[0];
  return hit.categories[channel] ?? [];
}

/** 该频道有哪些分类（顺序即番茄分类表顺序，不重排） */
export function categoriesOfChannel(channel: CoverChannelId): readonly string[] {
  return CREATION_CATEGORIES[channel] ?? [];
}

/** 该分类在哪些频道出现；查不到返回空数组 */
export function channelsOfCategory(
  category: string,
  platform: CoverTextPlatformId = DEFAULT_COVER_PLATFORM,
): readonly CoverChannelId[] {
  return COVER_CHANNELS.filter((channel) =>
    categoriesOfPlatformChannel(platform, channel).includes(category),
  );
}

/** 分类属于哪个频道；两频道共有时取列表里的第一个（男频），只用于「初始 tab 反推」 */
export function channelOfCategory(
  category: string,
  platform: CoverTextPlatformId = DEFAULT_COVER_PLATFORM,
): CoverChannelId {
  return channelsOfCategory(category, platform)[0] ?? DEFAULT_COVER_CHANNEL;
}

export function isCategoryInChannel(
  category: string,
  channel: CoverChannelId,
  platform: CoverTextPlatformId = DEFAULT_COVER_PLATFORM,
): boolean {
  return categoriesOfPlatformChannel(platform, channel).includes(category);
}

/** 分类用哪套配色样式；表里没有就按关键词推断再兜底（完整性由 t424 测试保证） */
export function paletteGenreOf(category: string): CoverTextGenreId {
  if (CATEGORY_PALETTE_GENRE[category]) return CATEGORY_PALETTE_GENRE[category];
  if (/科幻|未来|星际|末世|网游/.test(category)) return 'kehuan';
  if (/悬疑|灵异|恐怖|推理|军事|谍战/.test(category)) return 'xuanyi';
  if (/西方|奇幻/.test(category) && !/玄幻/.test(category)) return 'xifang';
  if (/言情|青春|甜宠|纯爱|百合|校园|穿书|年代|种田|浪漫|宫闱|宅斗|总裁|豪门|经商/.test(category)) return 'yanqing';
  if (/都市|现实|游戏|体育|竞技|娱乐/.test(category)) return 'dushi';
  return FALLBACK_GENRE;
}
