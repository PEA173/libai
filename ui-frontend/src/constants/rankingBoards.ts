/**
 * AI 扫榜的平台 / 榜单页签 —— **唯一一份定义**。
 *
 * 2026-12-11 用户要求：百书熔炉的榜单页签「对齐成扫榜的完整页签」。
 * 原来扫榜把这套表写在 Ranking.tsx 组件里，熔炉只能靠后端 rankTypes 自己拼，
 * 于是七猫的女频五个榜、番茄的男频完本榜这些次级频道在熔炉里根本点不到。
 * 现在两处引用同一张表：扫榜加榜 = 熔炉同步可见，再不会各写一套。
 *
 * 结构约定（与后端 /ranking/{platform} 的参数一一对应）：
 *   · id       平台 id（与后端 PLATFORMS 的 key 一致）
 *   · label    界面上的平台名
 *   · tabs     key → { label, gender, rankType }；key 只在本平台内唯一
 *   · gender   male / female / short / all，直接进请求的 gender 参数
 *   · rankType 直接进请求的 rank_type 参数（后端按 name 或 list_key 解析）
 *
 * 2026-12-11 复核：页签与分类必须与扫榜的频道表（constants/rankingChannels.ts）
 * 一一对应，不能凭印象多写一个榜。番茄原先多出的「男频完本榜」在扫榜根本没有频道，
 * 已删除；rankingTabCategories 也从同一份频道表取分类，避免短故事只剩「婚姻家庭」。
 */
import { findRankingChannel, rankingChannelCategories, RANKING_CHANNEL_PLATFORMS } from './rankingChannels';

export interface RankingBoardTab {
  label: string;
  gender?: 'male' | 'female' | 'short' | 'all';
  rankType: string;
}

export interface RankingPlatform {
  id: string;
  label: string;
  emoji: string;
  tabs: Record<string, RankingBoardTab>;
}

export const RANKING_PLATFORMS: RankingPlatform[] = [
  {
    id: 'fanqie',
    label: '番茄小说',
    emoji: '🍅',
    tabs: {
      female_reading: { label: '女频阅读榜', gender: 'female', rankType: '阅读榜' },
      female_new: { label: '女频新书榜', gender: 'female', rankType: '新书榜' },
      male_reading: { label: '男频阅读榜', gender: 'male', rankType: '阅读榜' },
      male_new: { label: '男频新书榜', gender: 'male', rankType: '新书榜' },
      short_story: { label: '短故事', gender: 'short', rankType: '短故事' },
    },
  },
  {
    id: 'qimao',
    label: '七猫中文网',
    emoji: '🐱',
    tabs: {
      qm_hot_date: { label: '大热榜·日', gender: 'male', rankType: '大热榜·日' },
      qm_hot_month: { label: '大热榜·月', gender: 'male', rankType: '大热榜·月' },
      qm_new_date: { label: '新书榜', gender: 'male', rankType: '新书榜' },
      qm_collect_date: { label: '收藏榜', gender: 'male', rankType: '收藏榜' },
      qm_update_date: { label: '更新榜', gender: 'male', rankType: '更新榜' },
      qm_over_date: { label: '完结榜', gender: 'male', rankType: '完结榜' },
      qm_hot_female: { label: '女频大热榜', gender: 'female', rankType: '大热榜·日' },
      qm_hot_month_female: { label: '女频大热榜·月', gender: 'female', rankType: '大热榜·月' },
      qm_new_female: { label: '女频新书榜', gender: 'female', rankType: '新书榜' },
      qm_collect_female: { label: '女频收藏榜', gender: 'female', rankType: '收藏榜' },
      qm_update_female: { label: '女频更新榜', gender: 'female', rankType: '更新榜' },
      qm_over_female: { label: '女频完结榜', gender: 'female', rankType: '完结榜' },
    },
  },
  {
    id: 'qidian',
    label: '起点中文网',
    emoji: '📖',
    tabs: {
      qd_yuepiao: { label: '月票榜', gender: 'male', rankType: '月票榜' },
      qd_changxiao: { label: '畅销榜', gender: 'male', rankType: '畅销榜' },
      qd_yuedu: { label: '阅读指数榜', gender: 'male', rankType: '阅读指数榜' },
      qd_tuijian: { label: '推荐榜', gender: 'male', rankType: '推荐榜' },
      qd_shuyou: { label: '书友榜', gender: 'male', rankType: '书友榜' },
      qd_xinshu: { label: '新书榜', gender: 'male', rankType: '新书榜' },
      qd_qianyue: { label: '签约新作榜', gender: 'male', rankType: '签约新作榜' },
      qd_newauthor: { label: '新人榜', gender: 'male', rankType: '新人榜' },
    },
  },
  {
    id: 'faloo',
    label: '飞卢小说',
    emoji: '🦅',
    tabs: {
      fl_yuepiao: { label: '月票榜', gender: 'male', rankType: '月票榜' },
      fl_xinshu_pk: { label: '新书PK榜', gender: 'male', rankType: '新书PK榜' },
      fl_dianji: { label: '点击榜', gender: 'male', rankType: '点击榜' },
      fl_dashang: { label: '打赏榜', gender: 'male', rankType: '打赏榜' },
      fl_xianhua: { label: '鲜花榜', gender: 'male', rankType: '鲜花榜' },
      fl_shoucang: { label: '收藏榜', gender: 'male', rankType: '收藏榜' },
      fl_cuigeng: { label: '催更榜', gender: 'male', rankType: '催更榜' },
      fl_wanben: { label: '完本榜', gender: 'male', rankType: '完本榜' },
    },
  },
  {
    id: 'jjwxc',
    label: '晋江文学城',
    emoji: '🌸',
    tabs: {
      jj_total: { label: '总分榜', gender: 'female', rankType: '总分榜' },
      jj_month: { label: '月榜', gender: 'female', rankType: '月榜' },
      jj_season: { label: '季榜', gender: 'female', rankType: '季榜' },
      jj_half: { label: '半年榜', gender: 'female', rankType: '半年榜' },
      jj_qianzi: { label: '千字金榜', gender: 'female', rankType: '千字金榜' },
      jj_finish: { label: '完结全订榜', gender: 'female', rankType: '完结全订榜' },
      jj_new_vip: { label: 'VIP新文榜', gender: 'female', rankType: 'VIP新文榜' },
    },
  },
  {
    id: 'zhihu_yanyan',
    label: '盐言故事',
    emoji: '🧂',
    tabs: {
      yy_hot: { label: '热度榜', gender: 'female', rankType: '热度榜' },
      yy_hot_search: { label: '热搜榜', gender: 'female', rankType: '热搜榜' },
      yy_yan_value: { label: '盐气榜', gender: 'female', rankType: '盐气榜' },
      yy_new: { label: '新书榜', gender: 'female', rankType: '新书榜' },
      yy_potential: { label: '潜力榜', gender: 'female', rankType: '潜力榜' },
      yy_koubei: { label: '口碑榜', gender: 'female', rankType: '口碑榜' },
      yy_interact: { label: '互动榜', gender: 'female', rankType: '互动榜' },
      yy_changpian: { label: '长篇榜', gender: 'female', rankType: '长篇榜' },
    },
  },
  {
    id: 'hongguo',
    label: '红果短剧',
    emoji: '🎬',
    tabs: {
      hg_subject_composite: { label: '题材综合榜', gender: 'all', rankType: '题材综合榜' },
      hg_subject_supply: { label: '题材供需榜', gender: 'all', rankType: '题材供需榜' },
      hg_subject_surge: { label: '题材飙升榜', gender: 'all', rankType: '题材飙升榜' },
      hg_hot: { label: '红果热播榜', gender: 'all', rankType: '红果热播榜' },
      hg_good: { label: '红果好评榜', gender: 'all', rankType: '红果好评榜' },
      hg_reserve: { label: '红果预约榜', gender: 'all', rankType: '红果预约榜' },
      hg_dy_hot: { label: '抖音热播榜', gender: 'all', rankType: '抖音热播榜' },
      hg_ip_pool: { label: '番茄短剧IP池', gender: 'all', rankType: '番茄短剧IP池' },
    },
  },
];

/** 平台是否在扫榜的这张表里（熔炉只对表内平台铺完整页签，表外平台回落到后端 rankTypes） */
export function findRankingPlatform(platformId: string): RankingPlatform | undefined {
  return RANKING_PLATFORMS.find((p) => p.id === platformId);
}

/**
 * 进页面 / 切平台时的默认页签：
 * 优先挑与当前频道（男频/女频/短故事）相同的第一个榜，没有就取该平台第一个榜。
 */
export function defaultRankingTabKey(platformId: string, channel?: string): string {
  const platform = findRankingPlatform(platformId);
  if (!platform) return '';
  const keys = Object.keys(platform.tabs);
  if (keys.length === 0) return '';
  if (channel) {
    const matched = keys.find((k) => platform.tabs[k].gender === channel);
    if (matched) return matched;
  }
  return keys[0];
}

/** 某个页签下应该出现的分类：直接读扫榜频道表，不在熔炉里另抄一份 */
export function rankingTabCategories(platformId: string, tabKey: string): string[] {
  const tab = findRankingPlatform(platformId)?.tabs[tabKey];
  if (!tab) return [];
  const channel = findRankingChannel(platformId, tab);
  return channel ? rankingChannelCategories(channel) : [];
}

/**
 * 页签表 ↔ 扫榜频道表的一致性核对：多一个榜、少一个榜、多一个平台都会列出来。
 * 供回归测试钉死，避免「对齐过一次」之后又各写一套。
 */
export function rankingBoardParityIssues(): string[] {
  const issues: string[] = [];
  for (const platform of RANKING_CHANNEL_PLATFORMS) {
    const board = findRankingPlatform(platform.id);
    if (!board) {
      issues.push(`${platform.id}: 扫榜有频道，但页签表没有这个平台`);
      continue;
    }
    for (const channel of platform.channels) {
      if (!Object.values(board.tabs).some((t) => t.label === channel.name && t.gender === channel.gender)) {
        issues.push(`${platform.id}: 扫榜有「${channel.name}」(${channel.gender})，页签表缺`);
      }
    }
    for (const [key, tab] of Object.entries(board.tabs)) {
      if (!platform.channels.some((c) => c.name === tab.label && c.gender === tab.gender)) {
        issues.push(`${platform.id}: 页签表多了「${tab.label}」(${key})，扫榜没有这个频道`);
      }
    }
  }
  for (const board of RANKING_PLATFORMS) {
    if (!RANKING_CHANNEL_PLATFORMS.some((p) => p.id === board.id)) {
      issues.push(`${board.id}: 页签表有平台，扫榜频道表没有`);
    }
  }
  return issues;
}
