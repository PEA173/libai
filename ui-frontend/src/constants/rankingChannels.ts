/**
 * AI 扫榜的平台 / 榜单频道 / 分类 —— **唯一一份定义**。
 *
 * 2026-12-11：百书熔炼的页签与分类要和扫榜同步，但这些频道表原先埋在
 * useRankingStore.ts 里，熔炉拿不到，只能另写一份（于是番茄多出「男频完本榜」、
 * 短故事只剩「婚姻家庭」）。现在把频道表提到 constants，扫榜 store 与
 * constants/rankingBoards.ts（页签表）共用同一份，改一处两边都跟上。
 */
import type { PlatformData, PlatformChannel } from '../types/ranking';
import { isPlatformAvailable } from '../lib/platformAvailability';

// ===== 番茄小说分类（从真实数据提取） =====
// 短故事频道：App 端 new_category/book_list（gender=1）实测可用的真实标签。
// 只收录当前上游确有 genre=8 短故事的分类，避免出现点进去永远空白的假标签。
const fanqieShortStorySubCategories = [
  { name: '婚姻家庭' },
  { name: '女生生活' },
  { name: '男生生活' },
  { name: '青春虐恋' },
  { name: '虐心婚恋' },
  { name: '男生情感' },
  { name: '悬疑惊悚' },
  { name: '养崽文' },
  { name: '追夫火葬场' },
  { name: '打脸逆袭' },
  { name: '沙雕搞笑' },
  { name: '爽文' },
  { name: '现代' },
  { name: '大女主' },
  { name: '家庭' },
  { name: '虐文' },
  { name: '救赎' },
  { name: '古代' },
  { name: '现实情感' },
  { name: '甜宠' },
  { name: '白月光' },
  { name: '追妻火葬场' },
  { name: '霸总' },
  { name: '玄幻仙侠' },
  { name: '现代言情' },
  { name: '职场' },
  { name: '励志' },
  { name: '先虐后甜' },
  { name: '婚恋' },
  { name: '现言甜宠' },
  { name: '校园' },
  { name: '豪门世家' },
  { name: '逆袭' },
  { name: '古代言情' },
  { name: '脑洞' },
  { name: '金手指' },
  { name: '暗恋' },
  { name: '女配' },
  { name: '复仇' },
  { name: '婆媳' },
  { name: '纯爱' },
  { name: '民间奇闻' },
  { name: '豪门总裁' },
  { name: '宫斗宅斗' },
  { name: '其他' },
  { name: '青梅竹马' },
  { name: '年代' },
  { name: '先婚后爱' },
  { name: '替身' },
  { name: '破镜重圆' },
  { name: '古风世情' },
  { name: '真假千金' },
  { name: '追妻' },
  { name: '病娇' },
  { name: '萌宝' },
  { name: '科幻' },
  { name: '女性成长' },
  { name: '医生' },
  { name: '犯罪' },
  { name: '万人迷' },
  { name: '女频衍生' },
  { name: '姐弟恋' },
  { name: '团宠' },
  { name: '玄学' },
  { name: '奇妙物语' },
  { name: '豪门' },
];

const fanqieChannels: PlatformChannel[] = [
  {
    id: 'fanqie-female-read',
    name: '女频阅读榜',
    gender: 'female',
    rankType: 'read',
    subCategories: [
      { name: '古风世情' },
      { name: '科幻末世' },
      { name: '游戏体育' },
      { name: '女频衍生' },
      { name: '玄幻言情' },
      { name: '种田' },
      { name: '年代' },
      { name: '现言脑洞' },
      { name: '宫斗宅斗' },
      { name: '悬疑脑洞' },
      { name: '古言脑洞' },
      { name: '快穿' },
      { name: '青春甜宠' },
      { name: '星光璀璨' },
      { name: '女频悬疑' },
      { name: '职场婚恋' },
      { name: '豪门总裁' },
      { name: '民国言情' },
    ],
  },
  {
    id: 'fanqie-female-new',
    name: '女频新书榜',
    gender: 'female',
    rankType: 'new',
    subCategories: [
      { name: '古风世情' },
      { name: '科幻末世' },
      { name: '游戏体育' },
      { name: '女频衍生' },
      { name: '玄幻言情' },
      { name: '种田' },
      { name: '年代' },
      { name: '现言脑洞' },
      { name: '宫斗宅斗' },
      { name: '悬疑脑洞' },
      { name: '古言脑洞' },
      { name: '快穿' },
      { name: '青春甜宠' },
      { name: '星光璀璨' },
      { name: '女频悬疑' },
      { name: '职场婚恋' },
      { name: '豪门总裁' },
      { name: '民国言情' },
    ],
  },
  {
    id: 'fanqie-male-read',
    name: '男频阅读榜',
    gender: 'male',
    rankType: 'read',
    subCategories: [
      { name: '西方奇幻' },
      { name: '东方仙侠' },
      { name: '科幻末世' },
      { name: '都市日常' },
      { name: '都市修真' },
      { name: '都市高武' },
      { name: '历史古代' },
      { name: '战神赘婿' },
      { name: '都市种田' },
      { name: '传统玄幻' },
      { name: '历史脑洞' },
      { name: '悬疑脑洞' },
      { name: '都市脑洞' },
      { name: '玄幻脑洞' },
      { name: '悬疑灵异' },
      { name: '抗战谍战' },
      { name: '游戏体育' },
      { name: '动漫衍生' },
      { name: '男频衍生' },
    ],
  },
  {
    id: 'fanqie-male-new',
    name: '男频新书榜',
    gender: 'male',
    rankType: 'new',
    subCategories: [
      { name: '西方奇幻' },
      { name: '东方仙侠' },
      { name: '科幻末世' },
      { name: '都市日常' },
      { name: '都市修真' },
      { name: '都市高武' },
      { name: '历史古代' },
      { name: '战神赘婿' },
      { name: '都市种田' },
      { name: '传统玄幻' },
      { name: '历史脑洞' },
      { name: '悬疑脑洞' },
      { name: '都市脑洞' },
      { name: '玄幻脑洞' },
      { name: '悬疑灵异' },
      { name: '抗战谍战' },
      { name: '游戏体育' },
      { name: '动漫衍生' },
      { name: '男频衍生' },
    ],
  },
  {
    id: 'fanqie-short-story',
    name: '短故事',
    gender: 'short',
    rankType: '短故事',
    subCategories: fanqieShortStorySubCategories,
  },
];

// ===== 平台数据（6大真实采集平台：番茄、七猫、起点、飞卢、晋江、盐言） =====
const qimaoMaleSubCategories = [
  { name: '全部分类' },
  { name: '玄幻奇幻' },
  { name: '都市' },
  { name: '武侠仙侠' },
  { name: '历史' },
  { name: '军事' },
  { name: '科幻' },
  { name: '游戏' },
  { name: '奇闻异事' },
  { name: '体育' },
  { name: 'N次元' },
];

const qimaoFemaleSubCategories = [
  { name: '全部分类' },
  { name: '现代言情' },
  { name: '古代言情' },
  { name: '玄幻仙侠' },
  { name: '宫闱宅斗' },
  { name: '未来科幻' },
  { name: '网游电竞' },
];

const qimaoChannels: PlatformChannel[] = [
  { id: 'qimao-hot_date', name: '大热榜·日', gender: 'male', rankType: '大热榜·日', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-hot_month', name: '大热榜·月', gender: 'male', rankType: '大热榜·月', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-new_date', name: '新书榜', gender: 'male', rankType: '新书榜', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-collect_date', name: '收藏榜', gender: 'male', rankType: '收藏榜', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-update_date', name: '更新榜', gender: 'male', rankType: '更新榜', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-over_date', name: '完结榜', gender: 'male', rankType: '完结榜', subCategories: qimaoMaleSubCategories },
  { id: 'qimao-hot_date-female', name: '女频大热榜', gender: 'female', rankType: '大热榜·日', subCategories: qimaoFemaleSubCategories },
  { id: 'qimao-hot_month-female', name: '女频大热榜·月', gender: 'female', rankType: '大热榜·月', subCategories: qimaoFemaleSubCategories },
  { id: 'qimao-new_date-female', name: '女频新书榜', gender: 'female', rankType: '新书榜', subCategories: qimaoFemaleSubCategories },
  { id: 'qimao-collect_date-female', name: '女频收藏榜', gender: 'female', rankType: '收藏榜', subCategories: qimaoFemaleSubCategories },
  { id: 'qimao-update_date-female', name: '女频更新榜', gender: 'female', rankType: '更新榜', subCategories: qimaoFemaleSubCategories },
  { id: 'qimao-over_date-female', name: '女频完结榜', gender: 'female', rankType: '完结榜', subCategories: qimaoFemaleSubCategories },
];

const qidianSubCategories = [
  { name: '全部分类' },
  { name: '玄幻' },
  { name: '奇幻' },
  { name: '武侠' },
  { name: '仙侠' },
  { name: '都市' },
  { name: '现实' },
  { name: '军事' },
  { name: '历史' },
  { name: '游戏' },
  { name: '体育' },
  { name: '科幻' },
  { name: '悬疑灵异' },
  { name: '诸天无限' },
  { name: '轻小说' },
];

const qidianChannels: PlatformChannel[] = [
  { id: 'qidian-yuepiao', name: '月票榜', gender: 'male', rankType: '月票榜', subCategories: qidianSubCategories },
  { id: 'qidian-changxiao', name: '畅销榜', gender: 'male', rankType: '畅销榜', subCategories: qidianSubCategories },
  { id: 'qidian-yuedu', name: '阅读指数榜', gender: 'male', rankType: '阅读指数榜', subCategories: qidianSubCategories },
  { id: 'qidian-tuijian', name: '推荐榜', gender: 'male', rankType: '推荐榜', subCategories: qidianSubCategories },
  { id: 'qidian-shuyou', name: '书友榜', gender: 'male', rankType: '书友榜', subCategories: qidianSubCategories },
  { id: 'qidian-xinshu', name: '新书榜', gender: 'male', rankType: '新书榜', subCategories: qidianSubCategories },
  { id: 'qidian-qianyue', name: '签约新作榜', gender: 'male', rankType: '签约新作榜', subCategories: qidianSubCategories },
  { id: 'qidian-newauthor', name: '新人榜', gender: 'male', rankType: '新人榜', subCategories: qidianSubCategories },
];

const falooSubCategories = [
  { name: '全部分类' },
  { name: '同人小说' },
  { name: '玄幻奇幻' },
  { name: '武侠仙侠' },
  { name: '都市言情' },
  { name: '军事历史' },
  { name: '科幻网游' },
  { name: '恐怖灵异' },
  { name: '青春校园' },
  { name: '轻小说' },
  { name: '女生小说' },
];

const falooChannels: PlatformChannel[] = [
  { id: 'faloo-yuepiao', name: '月票榜', gender: 'male', rankType: '月票榜', subCategories: falooSubCategories },
  { id: 'faloo-xinshu_pk', name: '新书PK榜', gender: 'male', rankType: '新书PK榜', subCategories: falooSubCategories },
  { id: 'faloo-dianji', name: '点击榜', gender: 'male', rankType: '点击榜', subCategories: falooSubCategories },
  { id: 'faloo-dashang', name: '打赏榜', gender: 'male', rankType: '打赏榜', subCategories: falooSubCategories },
  { id: 'faloo-xianhua', name: '鲜花榜', gender: 'male', rankType: '鲜花榜', subCategories: falooSubCategories },
  { id: 'faloo-shoucang', name: '收藏榜', gender: 'male', rankType: '收藏榜', subCategories: falooSubCategories },
  { id: 'faloo-cuigeng', name: '催更榜', gender: 'male', rankType: '催更榜', subCategories: falooSubCategories },
  { id: 'faloo-wanben', name: '完本榜', gender: 'male', rankType: '完本榜', subCategories: falooSubCategories },
];

const jjwxcChannels: PlatformChannel[] = [
  { id: 'jjwxc-totalpoints', name: '总分榜', gender: 'female', rankType: '总分榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-month', name: '月榜', gender: 'female', rankType: '月榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-season', name: '季榜', gender: 'female', rankType: '季榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-half', name: '半年榜', gender: 'female', rankType: '半年榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-qianzi', name: '千字金榜', gender: 'female', rankType: '千字金榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-end_vip', name: '完结全订榜', gender: 'female', rankType: '完结全订榜', subCategories: [{ name: '全部分类' }] },
  { id: 'jjwxc-new_vip', name: 'VIP新文榜', gender: 'female', rankType: 'VIP新文榜', subCategories: [{ name: '全部分类' }] },
];

const yanyanHotSubCategories = [
  { name: '全部分类' }, { name: '言情' }, { name: '虐恋' }, { name: '甜宠' },
  { name: '现实情感' }, { name: '悬疑' }, { name: '爽文' }, { name: '脑洞' },
  { name: '大女主' }, { name: '校园' }, { name: '追妻火葬场' }, { name: '重生' },
];

const yanyanHotSearchSubCategories = [
  { name: '全部分类' }, { name: '言情' }, { name: '现实情感' }, { name: '悬疑' },
  { name: '惊悚' }, { name: '权谋' }, { name: '脑洞' }, { name: '古言' },
  { name: '现言' }, { name: '悬疑推理' }, { name: '恐怖惊悚' },
];

const yanyanSaltSubCategories = [
  { name: '全部分类' }, { name: '言情' }, { name: '虐恋' }, { name: '甜宠' },
  { name: '现实情感' }, { name: '悬疑' }, { name: '大女主' },
];

const yanyanNewKoubeiSubCategories = [
  { name: '全部分类' }, { name: '言情' }, { name: '现实情感' }, { name: '爽文' },
  { name: '大女主' }, { name: '家庭' }, { name: '复仇' }, { name: '恐怖' },
  { name: '追妻火葬场' }, { name: '脑洞' }, { name: '悬疑' }, { name: '病娇' },
  { name: '娱乐圈' }, { name: '沙雕文' }, { name: '重生' },
];

const yanyanPotentialSubCategories = [
  { name: '全部分类' }, { name: '言情' }, { name: '现实情感' }, { name: '爽文' },
  { name: '大女主' }, { name: '家庭' }, { name: '复仇' }, { name: '追妻火葬场' },
  { name: '脑洞' }, { name: '病娇' }, { name: '沙雕文' }, { name: '重生' },
];

const yanyanChannels: PlatformChannel[] = [
  { id: 'yanyan-hot', name: '热度榜', gender: 'female', rankType: '热度榜', subCategories: yanyanHotSubCategories },
  { id: 'yanyan-hot_search', name: '热搜榜', gender: 'female', rankType: '热搜榜', subCategories: yanyanHotSearchSubCategories },
  { id: 'yanyan-yan_value', name: '盐气榜', gender: 'female', rankType: '盐气榜', subCategories: yanyanSaltSubCategories },
  { id: 'yanyan-new', name: '新书榜', gender: 'female', rankType: '新书榜', subCategories: yanyanNewKoubeiSubCategories },
  { id: 'yanyan-potential', name: '潜力榜', gender: 'female', rankType: '潜力榜', subCategories: yanyanPotentialSubCategories },
  { id: 'yanyan-koubei', name: '口碑榜', gender: 'female', rankType: '口碑榜', subCategories: yanyanNewKoubeiSubCategories },
  { id: 'yanyan-interact', name: '互动榜', gender: 'female', rankType: '互动榜', subCategories: yanyanHotSubCategories },
  { id: 'yanyan-long', name: '长篇榜', gender: 'female', rankType: '长篇榜', subCategories: yanyanHotSubCategories },
];

const hongguoWorkSubCategories = [
  { name: '全部分类' }, { name: '真人剧' }, { name: '漫剧' }, { name: 'AI剧' },
];

const hongguoChannels: PlatformChannel[] = [
  { id: 'hongguo-subject_composite', name: '题材综合榜', gender: 'all', rankType: '题材综合榜', subCategories: [{ name: '全部分类' }] },
  { id: 'hongguo-subject_supply', name: '题材供需榜', gender: 'all', rankType: '题材供需榜', subCategories: [{ name: '全部分类' }] },
  { id: 'hongguo-subject_surge', name: '题材飙升榜', gender: 'all', rankType: '题材飙升榜', subCategories: [{ name: '全部分类' }] },
  { id: 'hongguo-hg_hot', name: '红果热播榜', gender: 'all', rankType: '红果热播榜', subCategories: hongguoWorkSubCategories },
  { id: 'hongguo-hg_good', name: '红果好评榜', gender: 'all', rankType: '红果好评榜', subCategories: hongguoWorkSubCategories },
  { id: 'hongguo-hg_reserve', name: '红果预约榜', gender: 'all', rankType: '红果预约榜', subCategories: hongguoWorkSubCategories },
  { id: 'hongguo-dy_hot', name: '抖音热播榜', gender: 'all', rankType: '抖音热播榜', subCategories: hongguoWorkSubCategories },
  { id: 'hongguo-ip_pool', name: '番茄短剧IP池', gender: 'all', rankType: '番茄短剧IP池', subCategories: [{ name: '全部分类' }] },
];

export const RANKING_CHANNEL_PLATFORMS: PlatformData[] = [
  {
    id: 'fanqie',
    name: '番茄小说',
    channels: fanqieChannels,
  },
  {
    id: 'qimao',
    name: '七猫中文网',
    channels: qimaoChannels,
  },
  {
    id: 'qidian',
    name: '起点中文网',
    channels: qidianChannels,
  },
  {
    id: 'faloo',
    name: '飞卢小说',
    channels: falooChannels,
  },
  {
    id: 'jjwxc',
    name: '晋江文学城',
    channels: jjwxcChannels,
  },
  {
    id: 'zhihu_yanyan',
    name: '盐言故事',
    channels: yanyanChannels,
  },
  {
    id: 'hongguo',
    name: '红果短剧',
    channels: hongguoChannels,
  },
 ];

/** 扫榜 store 的初始 platforms：只保留当前上架的平台 */
export const generateRankingChannelPlatforms = (): PlatformData[] =>
  RANKING_CHANNEL_PLATFORMS.filter((platform) => isPlatformAvailable(platform.id));

/** 频道的可选分类（「全部分类」是筛选器自带的 UI 项，不作为一条真实分类返回） */
export function rankingChannelCategories(channel: PlatformChannel): string[] {
  return channel.subCategories
    .map((c) => c.name)
    .filter((name) => Boolean(name) && name !== '全部分类');
}

/**
 * 用「平台 + 榜单名 + 频道 + rank_type」找扫榜自己的频道定义。
 * 三档匹配是为了兼容番茄长篇频道 rank_type 用 read/new 简称、页签表用中文榜名。
 */
export function findRankingChannel(
  platformId: string,
  opts: { label?: string; gender?: string; rankType?: string },
): PlatformChannel | undefined {
  const channels = RANKING_CHANNEL_PLATFORMS.find((p) => p.id === platformId)?.channels || [];
  return (
    channels.find((c) => c.name === opts.label && c.gender === opts.gender && c.rankType === opts.rankType) ||
    channels.find((c) => c.name === opts.label && c.gender === opts.gender) ||
    channels.find((c) => c.name === opts.label)
  );
}

