/**
 * creationLexicon - 作品孵化中心「分类与标签」词库 + 关联图谱（选题入口）
 *
 * 数据规范（与作品孵化中心方案对齐）：
 * - 频道单选：男频 / 女频
 * - 分类单选：男频 19 类 / 女频 18 类（与番茄 crawler_simple.CATEGORY_MAP 一致）
 * - 核心流派多选：100+ 词库（创作套路/写法流派）
 * - 关键标签多选：80+ 词库（题材/设定/元素标签，推荐 3-5 个）
 * - 关联图谱：节点（适配频道/分类/市场活跃度/新颖度/推荐权重）+
 *   边（强关联/中关联/弱关联/冲突），驱动「AI 选题探索」随机组合。
 *
 * 图谱规则：节点通过 id 相互引用；未显式声明的关系由引擎按
 * 「同频道同分类 → 弱关联」自动推导，频道不适配直接过滤。
 */

export type ChannelKey = 'male' | 'female';

export interface ChannelDef {
  id: ChannelKey;
  name: string;
}

export const CREATION_CHANNELS: ChannelDef[] = [
  { id: 'male', name: '男频' },
  { id: 'female', name: '女频' },
];

/** 短篇目标字数档位（知乎盐言 / 番茄短篇 / 中短篇全覆盖） */
export const SHORT_WORD_TIERS: Array<{
  id: 'under_1w' | '1w_3w' | '3w_8w';
  label: string;
  desc: string;
  sections: number;
  wordsPerSection: number;
}> = [
  { id: 'under_1w', label: '1万字内', desc: '快节奏高反转短篇（8 节 · 约 8 千字）', sections: 8, wordsPerSection: 1000 },
  { id: '1w_3w', label: '1~3万字', desc: '盐选/番茄主流黄金短篇（12 节 · 约 1.2 万字）', sections: 12, wordsPerSection: 1050 },
  { id: '3w_8w', label: '3~8万字', desc: '中短篇多反转结构（18 节 · 约 3.2 万字）', sections: 18, wordsPerSection: 1800 },
];

export function shortWordTierLabel(tier?: string): string {
  return SHORT_WORD_TIERS.find((t) => t.id === tier)?.label ?? '1~3万字';
}

/**
 * 短篇题材（单选）：**男女通用题材 + 少量指定频道题材**。
 *
 * 2026-12-11 用户反馈：原来男女频各 10 类、其中大半被硬拆到某一频道，
 * 可实际上短篇题材绝大多数不分男女（悬疑反转、打脸逆袭、婚姻家庭、追妻火葬场…
 * 男频女频都能写），只有个别词天然带频道指向（如「女生生活」「男频衍生」）。
 * 现在共用一份大词库，频道专属只留少数几条；题材名与 AI 扫榜「番茄短故事」
 * 频道及短篇情绪标签对齐，避免同一个题材在两处叫两个名字。
 */
export const SHORT_STORY_COMMON_CATEGORIES: string[] = [
  // 原来就共用的 6 个
  '爽文打脸', '悬疑反转', '脑洞规则', '年代重生', '现实情感', '奇幻志怪',
  // 情感 / 家庭
  '婚姻家庭', '家庭', '婆媳', '萌宝', '救赎', '虐文', '先虐后甜', '破镜重圆',
  '青梅竹马', '白月光', '替身', '真假千金', '身份掉马', '追妻火葬场', '追夫火葬场',
  '青春虐恋', '虐心婚恋', '婚恋', '暗恋', '先婚后爱', '甜宠', '现言甜宠',
  '现代言情', '古风世情', '古代言情', '宫斗宅斗', '豪门世家', '豪门总裁', '霸总',
  '姐弟恋', '团宠', '养崽文', '高情绪拉扯', '发疯文学',
  // 反转 / 爽点 / 悬疑
  '复仇爽文', '打脸逆袭', '逆袭', '极限反转', '规则怪谈', '悬疑惊悚',
  '犯罪', '民间奇闻', '玄学', '奇妙物语', '沙雕搞笑', '爽文',
  // 世界 / 职业 / 成长
  '玄幻仙侠', '科幻', '脑洞', '金手指', '职场', '职场逆袭', '励志', '医生',
  '校园', '现代', '古代', '女性成长', '万人迷', '女配', '病娇', '适合改短剧',
];

/** 只有天然带频道指向的少数题材才分男女；其余一律进通用池 */
export const SHORT_STORY_CHANNEL_ONLY_CATEGORIES: Record<ChannelKey, string[]> = {
  female: ['现言虐恋', '古言宅斗', '校园甜虐', '女生生活', '大女主', '女频衍生'],
  male: ['都市逆袭', '古风权谋', '科幻脑洞', '职场博弈', '男生生活', '男生情感', '男频衍生'],
};

/** 兼容原有导出形态：按频道取「通用 + 该频道专属」 */
export const SHORT_STORY_CATEGORIES: Record<ChannelKey, string[]> = {
  female: [...SHORT_STORY_COMMON_CATEGORIES, ...SHORT_STORY_CHANNEL_ONLY_CATEGORIES.female],
  male: [...SHORT_STORY_COMMON_CATEGORIES, ...SHORT_STORY_CHANNEL_ONLY_CATEGORIES.male],
};

/** 短篇高频题材/情绪标签 */
export const SHORT_STORY_TAGS: string[] = [
  '现言虐恋', '古言宅斗', '悬疑反转', '脑洞规则', '现实情感', '爽文打脸',
  '真假千金', '追妻火葬场', '身份掉马', '全员恶人', '极限反转', '规则怪谈',
  '先婚后爱', '替身白月光', '发疯文学', '年代逆袭', '复仇爽文', '高情绪拉扯',
];

/** 分类（单选）：key = 分类名，值与番茄榜单分类一致 */
export const CREATION_CATEGORIES: Record<ChannelKey, string[]> = {
  male: [
    '西方奇幻', '东方仙侠', '科幻末世', '都市日常', '都市修真', '都市高武',
    '历史古代', '战神赘婿', '都市种田', '传统玄幻', '历史脑洞', '悬疑脑洞',
    '都市脑洞', '玄幻脑洞', '悬疑灵异', '抗战谍战', '游戏体育', '动漫衍生', '男频衍生',
  ],
  female: [
    '古风世情', '科幻末世', '游戏体育', '女频衍生', '玄幻言情', '种田',
    '年代', '现言脑洞', '宫斗宅斗', '悬疑脑洞', '古言脑洞', '快穿',
    '青春甜宠', '星光璀璨', '女频悬疑', '职场婚恋', '豪门总裁', '民国言情',
  ],
};

/** 关联强度：strong 强关联 / medium 中关联 / weak 弱关联 / conflict 冲突 */
export type RelationStrength = 'strong' | 'medium' | 'weak' | 'conflict';

export interface LexiconGenre {
  /** 英文标识（图谱引用用） */
  id: string;
  /** 中文名（展示/落库用） */
  name: string;
  /** 适配频道 */
  channels: ChannelKey[];
  /** 适配分类（缺省 = 所有分类） */
  categories?: string[];
  /** 新颖度 0-100（新套路高、烂大街低） */
  novelty: number;
  /** 基础推荐权重 0-100（市场偏好 × 成熟度） */
  weight: number;
  /** 一句话说明 */
  desc?: string;
}

export interface LexiconTag {
  id: string;
  name: string;
  channels: ChannelKey[];
  /** 适配分类（缺省 = 所有分类） */
  categories?: string[];
  /** 新颖度 0-100 */
  novelty: number;
  /** 基础推荐权重 0-100 */
  weight: number;
}

export interface AssociationEdge {
  a: string;
  b: string;
  rel: RelationStrength;
}

/** 核心流派词库（100+） */
export const CORE_GENRES: LexiconGenre[] = [
  // ---------- 男频向 ----------
  { id: 'fanren', name: '凡人流', channels: ['male'], categories: ['传统玄幻', '东方仙侠'], novelty: 28, weight: 86, desc: '凡人起步无金手指，步步为营苦修攀升' },
  { id: 'goudao', name: '苟道流', channels: ['male'], categories: ['东方仙侠', '传统玄幻'], novelty: 58, weight: 80, desc: '猥琐发育不装逼，苟到最后才是赢家' },
  { id: 'wudi', name: '无敌流', channels: ['male'], categories: ['东方仙侠', '都市高武', '传统玄幻'], novelty: 24, weight: 74, desc: '开局即无敌，全程碾压看爽点' },
  { id: 'xitong', name: '系统流', channels: ['male', 'female'], novelty: 38, weight: 92, desc: '金手指系统驱动，任务/奖励/面板' },
  { id: 'muhou', name: '幕后流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 66, weight: 70, desc: '幕后黑手操控全局，本人不出场' },
  { id: 'moniqi', name: '模拟器流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 62, weight: 78, desc: '人生模拟器/模拟修仙，用失败换经验' },
  { id: 'qiandao', name: '签到流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 46, weight: 72, desc: '每日签到领奖励，越苟越强' },
  { id: 'zhibo', name: '直播流', channels: ['male', 'female'], categories: ['都市脑洞', '女频衍生', '现言脑洞'], novelty: 56, weight: 68, desc: '直播/观众互动驱动剧情与金手指' },
  { id: 'shengji', name: '升级流', channels: ['male'], categories: ['传统玄幻', '东方仙侠', '科幻末世'], novelty: 18, weight: 84, desc: '打怪升级变强的经典骨架' },
  { id: 'kaiju', name: '开局流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 34, weight: 70, desc: '「开局XXX」高能开局吸睛' },
  { id: 'jiadian', name: '加点流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 52, weight: 74, desc: '属性/技能加点分配，策略养成' },
  { id: 'choujiang', name: '抽奖流', channels: ['male'], categories: ['都市脑洞'], novelty: 48, weight: 70, desc: '抽奖/盲盒开金手指，欧皇驱动' },
  { id: 'shenhao', name: '神豪流', channels: ['male'], categories: ['都市日常'], novelty: 40, weight: 76, desc: '金钱系统买买买，都市爽点拉满' },
  { id: 'jingying', name: '经营流', channels: ['male', 'female'], categories: ['都市种田', '种田', '女频衍生'], novelty: 38, weight: 76, desc: '经营店铺/产业/宗门，养成系爽点' },
  { id: 'jinhua', name: '进化流', channels: ['male'], categories: ['科幻末世', '玄幻脑洞'], novelty: 50, weight: 72, desc: '进化/变异/血脉攀升' },
  { id: 'zhutian', name: '诸天流', channels: ['male'], categories: ['玄幻脑洞', '都市脑洞'], novelty: 58, weight: 74, desc: '穿梭诸天万界薅资源' },
  { id: 'wuxian', name: '无限流', channels: ['male'], categories: ['悬疑脑洞', '玄幻脑洞'], novelty: 36, weight: 80, desc: '主神空间/副本循环求生' },
  { id: 'honghuang', name: '洪荒流', channels: ['male'], categories: ['东方仙侠'], novelty: 44, weight: 70, desc: '洪荒神话背景，圣人之下皆蝼蚁' },
  { id: 'jiazu', name: '修仙家族流', channels: ['male'], categories: ['东方仙侠'], novelty: 56, weight: 66, desc: '家族传承经营，几代人的修仙史' },
  { id: 'xueyuan', name: '学院流', channels: ['male'], categories: ['西方奇幻', '东方仙侠'], novelty: 34, weight: 62, desc: '学院修炼成长，同学老师群像' },
  { id: 'yushou', name: '御兽流', channels: ['male', 'female'], categories: ['东方仙侠', '玄幻言情', '科幻末世'], novelty: 40, weight: 72, desc: '灵宠/召唤兽养成战斗' },
  { id: 'zhongtian', name: '种田流', channels: ['male', 'female'], categories: ['都市种田', '种田'], novelty: 28, weight: 74, desc: '种田发展闷声发大财' },
  { id: 'zhengbai', name: '争霸流', channels: ['male'], categories: ['历史古代', '传统玄幻'], novelty: 34, weight: 68, desc: '争霸天下/王朝争鼎' },
  { id: 'lingzhu', name: '领主流', channels: ['male'], categories: ['历史古代', '科幻末世'], novelty: 46, weight: 62, desc: '领地/基地发展，人心经营' },
  { id: 'jijian', name: '基建流', channels: ['male'], categories: ['历史脑洞', '科幻末世'], novelty: 54, weight: 60, desc: '现代科技改造异界/末世' },
  { id: 'guoshu', name: '国术流', channels: ['male'], categories: ['都市高武'], novelty: 48, weight: 66, desc: '国术/武道/气功实战' },
  { id: 'lingqi', name: '灵气复苏流', channels: ['male'], categories: ['都市高武', '科幻末世', '都市脑洞'], novelty: 44, weight: 74, desc: '世界灵气复苏全民修行' },
  { id: 'kelusu', name: '克苏鲁流', channels: ['male'], categories: ['悬疑灵异', '悬疑脑洞'], novelty: 64, weight: 60, desc: '不可名状恐惧，san值崩溃' },
  { id: 'guaize', name: '规则怪谈流', channels: ['male'], categories: ['悬疑脑洞', '都市脑洞'], novelty: 72, weight: 66, desc: '诡异规则下求生，找出隐藏规律' },
  { id: 'hongyue', name: '红月流', channels: ['male'], categories: ['科幻末世'], novelty: 70, weight: 58, desc: '红月降临异变爆发' },
  { id: 'dianjing', name: '电竞流', channels: ['male'], categories: ['游戏体育'], novelty: 40, weight: 66, desc: '职业电竞选手成长之路' },
  { id: 'jingji', name: '竞技流', channels: ['male'], categories: ['游戏体育'], novelty: 34, weight: 62, desc: '体育/竞技赛场夺冠' },
  { id: 'xueba', name: '学霸流', channels: ['male'], categories: ['都市日常'], novelty: 42, weight: 60, desc: '学霸做题家逆袭' },
  { id: 'yisheng', name: '医生流', channels: ['male'], categories: ['都市日常'], novelty: 36, weight: 58, desc: '神医/医生救死扶伤' },
  { id: 'guanchang', name: '官场流', channels: ['male'], categories: ['都市日常', '历史古代'], novelty: 46, weight: 54, desc: '体制内升迁博弈' },
  { id: 'wencaogong', name: '文抄公流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 50, weight: 58, desc: '抄地球文化/作品征服异界' },
  { id: 'daomu', name: '盗墓流', channels: ['male'], categories: ['悬疑灵异'], novelty: 44, weight: 60, desc: '盗墓探险/考古解密' },
  { id: 'fengshui', name: '风水相师流', channels: ['male'], categories: ['悬疑灵异'], novelty: 48, weight: 62, desc: '风水相术窥探天机' },
  { id: 'junlv', name: '军旅流', channels: ['male'], categories: ['抗战谍战', '历史古代'], novelty: 40, weight: 58, desc: '军人成长/战争题材' },
  { id: 'bingwang', name: '兵王流', channels: ['male'], categories: ['都市高武', '战神赘婿'], novelty: 34, weight: 66, desc: '兵王退役回归都市' },
  { id: 'zhanshen', name: '战神流', channels: ['male'], categories: ['战神赘婿'], novelty: 30, weight: 68, desc: '战神归来护妻宠妻' },
  { id: 'zhuxu', name: '赘婿流', channels: ['male'], categories: ['战神赘婿', '都市日常'], novelty: 28, weight: 72, desc: '上门女婿扮猪吃虎' },
  { id: 'shenyi', name: '神医流', channels: ['male'], categories: ['都市日常', '战神赘婿'], novelty: 34, weight: 64, desc: '神医圣手救美打脸' },
  { id: 'xiaohua', name: '校花流', channels: ['male'], categories: ['都市日常'], novelty: 28, weight: 54, desc: '校园美女环绕的都市日常' },
  { id: 'gaoshou', name: '都市高手流', channels: ['male'], categories: ['都市日常', '都市高武'], novelty: 30, weight: 60, desc: '身怀绝技隐藏都市' },
  { id: 'yincang', name: '隐藏大佬流', channels: ['male'], categories: ['都市日常', '都市脑洞'], novelty: 46, weight: 66, desc: '看似普通实为大佬' },
  { id: 'banzhu', name: '扮猪吃虎流', channels: ['male'], categories: ['都市日常', '都市高武'], novelty: 34, weight: 72, desc: '压制实力装弱再惊艳打脸' },
  { id: 'chongsheng', name: '重生流', channels: ['male', 'female'], novelty: 38, weight: 86, desc: '带着记忆重来一次' },
  { id: 'chuanyue', name: '穿越流', channels: ['male', 'female'], novelty: 32, weight: 82, desc: '穿越异世界/古代/异时空' },
  { id: 'kuaichuan', name: '快穿流', channels: ['male', 'female'], categories: ['快穿', '玄幻脑洞'], novelty: 42, weight: 76, desc: '穿梭多个世界完成任务' },
  { id: 'bianbai', name: '变百流', channels: ['male'], novelty: 56, weight: 44, desc: '变身百合向小众题材' },
  { id: 'wunvzhu', name: '无女主流', channels: ['male'], categories: ['传统玄幻', '东方仙侠'], novelty: 40, weight: 58, desc: '专注事业线不写感情' },
  { id: 'dannvzhu', name: '单女主流', channels: ['male'], novelty: 36, weight: 62, desc: '专一感情线' },
  { id: 'wuxia', name: '武侠流', channels: ['male'], categories: ['历史古代', '传统玄幻'], novelty: 44, weight: 68, desc: '传统江湖侠义' },
  { id: 'lishi', name: '历史架空流', channels: ['male'], categories: ['历史古代', '历史脑洞'], novelty: 46, weight: 70, desc: '架空朝代搞事/争霸/改革' },
  { id: 'diezhan', name: '谍战流', channels: ['male'], categories: ['抗战谍战'], novelty: 52, weight: 60, desc: '潜伏谍报生死博弈' },
  { id: 'moshi', name: '末世流', channels: ['male'], categories: ['科幻末世'], novelty: 38, weight: 74, desc: '末日废土求生建设' },
  { id: 'xingji', name: '星际流', channels: ['male'], categories: ['科幻末世'], novelty: 46, weight: 60, desc: '星际战争/殖民/文明' },
  { id: 'jiajia', name: '机甲流', channels: ['male'], categories: ['科幻末世', '游戏体育'], novelty: 40, weight: 58, desc: '机甲驾驶战斗' },
  { id: 'wushi', name: '巫师流', channels: ['male'], categories: ['西方奇幻'], novelty: 46, weight: 62, desc: '巫师学徒成长，理性超凡' },
  { id: 'mofa', name: '魔法流', channels: ['male'], categories: ['西方奇幻'], novelty: 32, weight: 66, desc: '传统剑与魔法' },
  { id: 'qishi', name: '骑士流', channels: ['male'], categories: ['西方奇幻'], novelty: 38, weight: 58, desc: '骑士精神与王国战争' },
  { id: 'xuezui', name: '血族流', channels: ['male'], categories: ['西方奇幻', '悬疑灵异'], novelty: 52, weight: 54, desc: '吸血鬼/血族贵族' },
  { id: 'tulong', name: '屠龙流', channels: ['male'], categories: ['西方奇幻'], novelty: 44, weight: 52, desc: '屠龙勇士/龙族博弈' },

  // ---------- 女频向 ----------
  { id: 'tianchong', name: '甜宠流', channels: ['female'], categories: ['青春甜宠', '现言脑洞'], novelty: 28, weight: 90, desc: '全程撒糖无虐心情节' },
  { id: 'nuelian', name: '虐恋流', channels: ['female'], novelty: 34, weight: 68, desc: '虐心催泪，玻璃渣里找糖' },
  { id: 'gongdou', name: '宫斗流', channels: ['female'], categories: ['宫斗宅斗', '古风世情'], novelty: 38, weight: 78, desc: '后宫争宠权谋' },
  { id: 'zhaiodou', name: '宅斗流', channels: ['female'], categories: ['宫斗宅斗', '古风世情'], novelty: 36, weight: 72, desc: '内宅争斗，妇人心计' },
  { id: 'zhongtianwen', name: '种田文', channels: ['female'], categories: ['种田'], novelty: 34, weight: 76, desc: '田园生活发家致富' },
  { id: 'niandai', name: '年代文', channels: ['female'], categories: ['年代'], novelty: 42, weight: 78, desc: '七八九十年代的时代记忆' },
  { id: 'chuanshu', name: '穿书流', channels: ['female'], categories: ['现言脑洞', '古言脑洞'], novelty: 56, weight: 82, desc: '穿进书里改写命运' },
  { id: 'majia', name: '马甲流', channels: ['female'], categories: ['现言脑洞', '女频悬疑'], novelty: 60, weight: 74, desc: '多重马甲身份一层层揭开' },
  { id: 'tuanchong', name: '团宠流', channels: ['female'], categories: ['青春甜宠'], novelty: 46, weight: 70, desc: '全家/全队团宠主角' },
  { id: 'nvqiang', name: '女强流', channels: ['female'], categories: ['现言脑洞', '玄幻言情'], novelty: 40, weight: 78, desc: '女主自强不息事业爱情双收' },
  { id: 'danvzhu', name: '大女主流', channels: ['female'], categories: ['古风世情', '玄幻言情'], novelty: 42, weight: 76, desc: '以女主视角撑起整个故事' },
  { id: 'jingshang', name: '经商流', channels: ['female'], categories: ['种田', '古风世情'], novelty: 40, weight: 68, desc: '商战/从商发家' },
  { id: 'meishi', name: '美食流', channels: ['male', 'female'], categories: ['种田', '都市日常', '古风世情'], novelty: 42, weight: 70, desc: '以美食征服世界/人心' },
  { id: 'yifei', name: '医妃流', channels: ['female'], categories: ['古言脑洞', '古风世情'], novelty: 46, weight: 66, desc: '医术超群的王妃' },
  { id: 'wangfei', name: '王妃流', channels: ['female'], categories: ['古风世情'], novelty: 36, weight: 72, desc: '王妃身份与王府风云' },
  { id: 'dinv', name: '嫡女流', channels: ['female'], categories: ['古风世情', '宫斗宅斗'], novelty: 42, weight: 70, desc: '嫡女身份斗嫡母庶妹' },
  { id: 'shunv', name: '庶女流', channels: ['female'], categories: ['古风世情'], novelty: 44, weight: 62, desc: '庶女逆袭之路' },
  { id: 'baiyueguang', name: '白月光流', channels: ['female'], categories: ['现言脑洞', '青春甜宠'], novelty: 50, weight: 60, desc: '男主心中的白月光' },
  { id: 'tishen', name: '替身流', channels: ['female'], categories: ['职场婚恋', '豪门总裁'], novelty: 48, weight: 68, desc: '替身文学，错位爱情' },
  { id: 'pojing', name: '破镜重圆流', channels: ['female'], categories: ['青春甜宠', '现言脑洞'], novelty: 42, weight: 66, desc: '分手/离婚后复合' },
  { id: 'zhuqi', name: '追妻火葬场流', channels: ['female'], categories: ['现言脑洞'], novelty: 54, weight: 72, desc: '男主作死追妻火葬场' },
  { id: 'bazong', name: '霸总文学', channels: ['female'], categories: ['豪门总裁'], novelty: 28, weight: 80, desc: '霸道总裁爱上我' },
  { id: 'zongcai', name: '总裁文', channels: ['female'], categories: ['豪门总裁'], novelty: 28, weight: 78, desc: '商界精英与灰姑娘' },
  { id: 'shanhun', name: '闪婚流', channels: ['female'], categories: ['职场婚恋'], novelty: 44, weight: 70, desc: '闪婚先婚后爱' },
  { id: 'qiyue', name: '契约婚姻流', channels: ['female'], categories: ['职场婚恋', '豪门总裁'], novelty: 42, weight: 66, desc: '契约婚姻各取所需' },
  { id: 'daipao', name: '带球跑流', channels: ['female'], categories: ['现言脑洞'], novelty: 48, weight: 62, desc: '女主带娃离开男主' },
  { id: 'mengbao', name: '萌宝文', channels: ['female'], categories: ['青春甜宠', '现言脑洞'], novelty: 40, weight: 68, desc: '萌娃助攻父母爱情' },
  { id: 'yulequan', name: '娱乐圈文', channels: ['female'], categories: ['星光璀璨'], novelty: 40, weight: 72, desc: '娱乐圈影后/爱豆成长' },
  { id: 'dingliu', name: '顶流文学', channels: ['female'], categories: ['星光璀璨'], novelty: 46, weight: 66, desc: '顶流偶像与粉丝/同行' },
  { id: 'xuanxue', name: '玄学大佬流', channels: ['female'], categories: ['女频悬疑', '现言脑洞'], novelty: 62, weight: 70, desc: '玄学/命理大佬马甲' },
  { id: 'suanming', name: '算命流', channels: ['female'], categories: ['女频悬疑'], novelty: 50, weight: 60, desc: '算命占卜窥探天机' },
  { id: 'fuchou', name: '复仇重生流', channels: ['female'], categories: ['现言脑洞', '古言脑洞'], novelty: 46, weight: 78, desc: '重生复仇打脸渣男' },
  { id: 'minguo', name: '民国文', channels: ['female'], categories: ['民国言情'], novelty: 40, weight: 68, desc: '民国乱世里的爱情' },
  { id: 'gonglue', name: '攻略流', channels: ['female'], categories: ['快穿', '现言脑洞'], novelty: 56, weight: 70, desc: '攻略目标人物完成任务' },
  { id: 'yangzai', name: '养崽流', channels: ['female'], categories: ['青春甜宠', '现言脑洞'], novelty: 46, weight: 64, desc: '养孩子/养小动物的治愈系' },
  { id: 'shitulian', name: '师徒恋', channels: ['female'], categories: ['古言脑洞', '玄幻言情'], novelty: 42, weight: 66, desc: '师尊与徒弟的感情' },
  { id: 'jinyu', name: '禁欲流', channels: ['female'], categories: ['古言脑洞', '现言脑洞'], novelty: 40, weight: 60, desc: '高冷禁欲男主被拉下神坛' },
  { id: 'bingjiao', name: '病娇流', channels: ['female'], categories: ['现言脑洞'], novelty: 48, weight: 58, desc: '偏执占有欲强的男主' },
  { id: 'shugang', name: '书穿古代流', channels: ['female'], categories: ['古言脑洞'], novelty: 52, weight: 64, desc: '穿书成为古代配角' },
  { id: 'nvpei', name: '女配逆袭流', channels: ['female'], categories: ['现言脑洞', '古言脑洞'], novelty: 50, weight: 66, desc: '恶毒女配翻身做主角' },
  // ---------- 确认版词库扩充（方案 3.5，2026-08-19）----------
  { id: 'wenchao', name: '文抄流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 44, weight: 62, desc: '抄地球文化作品征服异界' },
  { id: 'feitu', name: '废土流', channels: ['male'], categories: ['科幻末世'], novelty: 52, weight: 64, desc: '废土末世求生重建文明' },
  { id: 'quanmin', name: '全民流', channels: ['male', 'female'], categories: ['都市脑洞', '科幻末世'], novelty: 58, weight: 66, desc: '全民觉醒/全民穿越的群体叙事' },
  { id: 'zhutianwuxian', name: '诸天无限流', channels: ['male'], categories: ['玄幻脑洞'], novelty: 60, weight: 72, desc: '穿梭诸天+主神任务融合' },
  { id: 'hezi', name: '盒子流', channels: ['male'], categories: ['玄幻脑洞', '都市脑洞'], novelty: 62, weight: 60, desc: '世界套世界，真假难辨' },
  { id: 'jidao', name: '极道流', channels: ['male'], categories: ['都市高武', '传统玄幻'], novelty: 60, weight: 64, desc: '杀伐果断的武道极路' },
  { id: 'guoyun', name: '国运流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 66, weight: 66, desc: '个人胜负绑定国运' },
  { id: 'lezi', name: '乐子文', channels: ['male', 'female'], categories: ['都市脑洞', '现言脑洞'], novelty: 58, weight: 60, desc: '读者看乐子为主，剧情服务于乐子' },
  { id: 'tongren', name: '同人文', channels: ['male', 'female'], novelty: 36, weight: 58, desc: '基于既有 IP 的同人创作' },
  { id: 'xiyou', name: '西游', channels: ['male'], categories: ['东方仙侠', '玄幻脑洞'], novelty: 34, weight: 60, desc: '西游背景/角色改写' },
  { id: 'hupo', name: '琥珀流', channels: ['male'], categories: ['玄幻脑洞'], novelty: 70, weight: 56, desc: '琥珀化石中封存的远古力量' },
  { id: 'houhui', name: '后悔流', channels: ['male'], categories: ['都市脑洞'], novelty: 64, weight: 58, desc: '让伤害主角的人后悔' },
  { id: 'baoguang', name: '曝光流', channels: ['male'], categories: ['都市脑洞'], novelty: 60, weight: 60, desc: '身份/能力曝光引爆剧情' },
  { id: 'buju', name: '布局流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 62, weight: 62, desc: '多年布局步步为营' },
  { id: 'yishou', name: '异兽流', channels: ['male', 'female'], categories: ['东方仙侠', '科幻末世'], novelty: 44, weight: 60, desc: '驾驭/化身异兽战斗' },
  { id: 'shuxing', name: '属性流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 54, weight: 66, desc: '属性面板加点养成' },
  { id: 'suishen', name: '随身流', channels: ['male', 'female'], categories: ['都市脑洞', '种田'], novelty: 56, weight: 62, desc: '随身空间/随身世界' },
  { id: 'boss', name: 'BOSS流', channels: ['male'], categories: ['游戏体育', '玄幻脑洞'], novelty: 58, weight: 56, desc: '以 BOSS/反派视角展开' },
  { id: 'zhangmen', name: '掌门流', channels: ['male'], categories: ['东方仙侠'], novelty: 50, weight: 60, desc: '担任掌门经营门派' },
  { id: 'banyan', name: '扮演流', channels: ['male', 'female'], categories: ['都市脑洞', '现言脑洞'], novelty: 60, weight: 58, desc: '扮演他人身份展开故事' },
  { id: 'shipin', name: '视频流', channels: ['male', 'female'], categories: ['都市脑洞'], novelty: 54, weight: 58, desc: '视频/短视频驱动剧情' },
  { id: 'zhaohuan', name: '召唤流', channels: ['male', 'female'], categories: ['东方仙侠', '西方奇幻'], novelty: 44, weight: 62, desc: '召唤英灵/契约生物' },
  { id: 'kaigua', name: '开挂流', channels: ['male'], categories: ['都市高武', '玄幻脑洞'], novelty: 50, weight: 66, desc: '明牌开挂的爽快叙事' },
  { id: 'ruanfan', name: '软饭流', channels: ['male'], categories: ['都市日常'], novelty: 62, weight: 56, desc: '吃软饭也能变强的另类路线' },
  { id: 'qiyun', name: '气运流', channels: ['male', 'female'], categories: ['东方仙侠', '玄幻脑洞'], novelty: 52, weight: 64, desc: '气运加身逆天改命' },
  { id: 'zuzong', name: '祖宗流', channels: ['male'], categories: ['历史古代', '玄幻脑洞'], novelty: 64, weight: 58, desc: '召唤/继承祖宗庇佑' },
  { id: 'chuangshi', name: '创世流', channels: ['male'], categories: ['玄幻脑洞'], novelty: 58, weight: 60, desc: '创造世界/种族设定' },
  { id: 'feichai', name: '废柴流', channels: ['male'], categories: ['传统玄幻', '东方仙侠'], novelty: 46, weight: 62, desc: '废柴逆袭打脸' },
  { id: 'huangdi', name: '皇帝流', channels: ['male'], categories: ['历史古代', '历史脑洞'], novelty: 50, weight: 60, desc: '以帝王视角治国理政' },
  { id: 'celue', name: '策略流', channels: ['male'], categories: ['历史古代', '游戏体育'], novelty: 52, weight: 62, desc: '谋略博弈制胜' },
  { id: 'wencao', name: '文抄', channels: ['male'], categories: ['都市脑洞'], novelty: 46, weight: 60, desc: '文抄公题材（与文抄流同源）' },
  { id: 'yuanshi', name: '原始时代', channels: ['male', 'female'], categories: ['历史古代', '历史脑洞'], novelty: 60, weight: 58, desc: '原始部落生存进化' },
  { id: 'duoziduo', name: '多子多福', channels: ['male'], categories: ['都市种田', '历史古代'], novelty: 58, weight: 62, desc: '家族人丁兴旺的种田叙事' },
  { id: 'tiancai', name: '天才流', channels: ['male', 'female'], categories: ['都市日常', '东方仙侠'], novelty: 42, weight: 66, desc: '天赋异禀一路碾压' },
  { id: 'xuanyi_liu', name: '悬疑流', channels: ['male', 'female'], categories: ['悬疑脑洞', '悬疑灵异'], novelty: 44, weight: 60, desc: '以悬念为核心驱动' },
  { id: 'qiangzhe', name: '强者流', channels: ['male'], categories: ['传统玄幻', '都市高武'], novelty: 44, weight: 62, desc: '强者对决强者' },
  { id: 'chengshen', name: '成神流', channels: ['male'], categories: ['东方仙侠', '玄幻脑洞'], novelty: 48, weight: 60, desc: '从凡俗一路成神' },
  { id: 'dianzhu', name: '店主流', channels: ['male', 'female'], categories: ['都市日常', '种田'], novelty: 48, weight: 58, desc: '经营店铺的日常故事' },
  { id: 'rudao', name: '儒道流', channels: ['male'], categories: ['历史脑洞', '玄幻脑洞'], novelty: 56, weight: 60, desc: '以文入道以笔为剑' },
  { id: 'wenhao', name: '文豪流', channels: ['male'], categories: ['都市脑洞', '历史脑洞'], novelty: 58, weight: 58, desc: '文学创作征服世界' },
  { id: 'zhuansheng', name: '转生流', channels: ['male', 'female'], categories: ['玄幻脑洞', '西方奇幻'], novelty: 46, weight: 66, desc: '异世界转生重来' },
  { id: 'mianban', name: '面板流', channels: ['male', 'female'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 48, weight: 68, desc: '属性面板数据化成长' },
  { id: 'chouka', name: '抽卡流', channels: ['male', 'female'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 50, weight: 64, desc: '抽卡获得能力/角色' },
  { id: 'dudang', name: '读档流', channels: ['male'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 60, weight: 66, desc: '死亡/失败可读档重来' },
  { id: 'tianfu', name: '天赋流', channels: ['male', 'female'], categories: ['东方仙侠', '玄幻脑洞'], novelty: 48, weight: 64, desc: '天赋系统解锁成长' },
  { id: 'yangcheng', name: '养成流', channels: ['male', 'female'], categories: ['都市日常', '种田'], novelty: 42, weight: 68, desc: '培养角色/宠物/势力' },
  { id: 'liaotianqun', name: '聊天群流', channels: ['male', 'female'], categories: ['都市脑洞', '玄幻脑洞'], novelty: 54, weight: 66, desc: '跨世界聊天群互助' },
  { id: 'hongbao_liu', name: '红包群流', channels: ['male', 'female'], categories: ['都市脑洞'], novelty: 52, weight: 62, desc: '红包群里抢机缘' },
  { id: 'danmu', name: '弹幕流', channels: ['male', 'female'], categories: ['都市脑洞'], novelty: 58, weight: 58, desc: '弹幕/观众吐槽互动' },
  { id: 'luntan', name: '论坛流', channels: ['male', 'female'], categories: ['都市脑洞'], novelty: 56, weight: 60, desc: '跨世界论坛水帖互助' },
  { id: 'weimian', name: '位面流', channels: ['male'], categories: ['玄幻脑洞', '科幻末世'], novelty: 58, weight: 62, desc: '位面穿梭贸易/征服' },
  { id: 'moriqiusheng', name: '末日求生流', channels: ['male'], categories: ['科幻末世'], novelty: 54, weight: 64, desc: '末日环境下求生经营' },
  { id: 'zaibian', name: '灾变流', channels: ['male'], categories: ['科幻末世'], novelty: 56, weight: 60, desc: '灾变世界觉醒进化' },
  { id: 'guiyi', name: '诡异流', channels: ['male', 'female'], categories: ['悬疑灵异', '悬疑脑洞'], novelty: 56, weight: 62, desc: '诡异事件缠身求生' },
  { id: 'chuanqi', name: '传奇流', channels: ['male'], categories: ['历史古代', '传统玄幻'], novelty: 50, weight: 60, desc: '传奇人生史诗叙事' },
  { id: 'keju_liu', name: '科举流', channels: ['male'], categories: ['历史古代', '历史脑洞'], novelty: 48, weight: 60, desc: '科举入仕改变命运' },
  { id: 'wenyu', name: '文娱流', channels: ['male', 'female'], categories: ['都市脑洞', '星光璀璨'], novelty: 52, weight: 62, desc: '文娱行业成长史' },
  { id: 'yule_liu', name: '娱乐流', channels: ['male', 'female'], categories: ['都市日常', '星光璀璨'], novelty: 48, weight: 60, desc: '娱乐圈/娱乐产业题材' },
  { id: 'naiba', name: '奶爸流', channels: ['male'], categories: ['都市日常', '都市种田'], novelty: 54, weight: 60, desc: '奶爸带娃日常' },
  { id: 'ganhai', name: '赶海流', channels: ['male'], categories: ['都市种田', '都市日常'], novelty: 58, weight: 56, desc: '赶海收获发家致富' },
  { id: 'kaihuang', name: '开荒流', channels: ['male', 'female'], categories: ['都市种田', '历史古代'], novelty: 48, weight: 60, desc: '荒土开垦建设家园' },
  { id: 'zongman', name: '综漫流', channels: ['male', 'female'], categories: ['动漫衍生'], novelty: 44, weight: 58, desc: '综合动漫世界穿梭' },
  { id: 'dongmanyansheng', name: '动漫衍生流', channels: ['male', 'female'], categories: ['动漫衍生'], novelty: 42, weight: 56, desc: '动漫世界衍生创作' },
  { id: 'gongye', name: '工业流', channels: ['male'], categories: ['历史脑洞', '都市种田'], novelty: 52, weight: 58, desc: '工业建设强国之路' },
  { id: 'keji', name: '科技流', channels: ['male'], categories: ['科幻末世', '都市脑洞'], novelty: 46, weight: 60, desc: '科技发展改变世界' },
  { id: 'saibopunk', name: '赛博朋克流', channels: ['male'], categories: ['科幻末世'], novelty: 54, weight: 58, desc: '赛博朋克都市黑科技' },
];

/** 关键标签词库（80+） */
export const KEY_TAGS: LexiconTag[] = [
  { id: 'gold_finger', name: '金手指', channels: ['male', 'female'], novelty: 24, weight: 88 },
  { id: 'system', name: '系统', channels: ['male', 'female'], novelty: 36, weight: 90 },
  { id: 'space', name: '空间', channels: ['male', 'female'], novelty: 40, weight: 70 },
  { id: 'hongbao', name: '红包群', channels: ['male', 'female'], novelty: 52, weight: 58 },
  { id: 'chuanshu_tag', name: '穿书', channels: ['female', 'male'], novelty: 50, weight: 78 },
  { id: 'chongsheng_tag', name: '重生', channels: ['male', 'female'], novelty: 36, weight: 84 },
  { id: 'chuanyue_tag', name: '穿越', channels: ['male', 'female'], novelty: 32, weight: 82 },
  { id: 'qiandao_tag', name: '签到', channels: ['male'], novelty: 44, weight: 68 },
  { id: 'zhibo_tag', name: '直播', channels: ['male', 'female'], novelty: 48, weight: 66 },
  { id: 'yuzhi', name: '预知', channels: ['male', 'female'], novelty: 46, weight: 56 },
  { id: 'duxin', name: '读心', channels: ['male', 'female'], novelty: 50, weight: 58 },
  { id: 'toushi', name: '透视', channels: ['male'], novelty: 44, weight: 54 },
  { id: 'jianbao', name: '鉴宝', channels: ['male'], categories: ['都市日常'], novelty: 42, weight: 56 },
  { id: 'dushi', name: '赌石', channels: ['male'], novelty: 44, weight: 50 },
  { id: 'gudong', name: '古董', channels: ['male'], novelty: 40, weight: 52 },
  { id: 'chongwu', name: '宠物', channels: ['male', 'female'], novelty: 38, weight: 60 },
  { id: 'mengchong', name: '萌宠', channels: ['female'], novelty: 40, weight: 66 },
  { id: 'jijia_tag', name: '机甲', channels: ['male'], novelty: 36, weight: 54 },
  { id: 'yineng', name: '异能', channels: ['male', 'female'], novelty: 34, weight: 64 },
  { id: 'tianzai', name: '天灾', channels: ['male'], novelty: 46, weight: 60 },
  { id: 'moshi_tag', name: '末世', channels: ['male'], novelty: 34, weight: 68 },
  { id: 'shishi', name: '丧尸', channels: ['male'], novelty: 38, weight: 56 },
  { id: 'xingji_tag', name: '星际', channels: ['male'], novelty: 40, weight: 54 },
  { id: 'wushi_tag', name: '巫师', channels: ['male'], novelty: 42, weight: 56 },
  { id: 'mofa_tag', name: '魔法', channels: ['male', 'female'], novelty: 34, weight: 62 },
  { id: 'qishi_tag', name: '骑士', channels: ['male'], novelty: 38, weight: 52 },
  { id: 'jianxiu', name: '剑修', channels: ['male'], categories: ['东方仙侠'], novelty: 40, weight: 66 },
  { id: 'danlian', name: '炼丹', channels: ['male'], categories: ['东方仙侠'], novelty: 38, weight: 58 },
  { id: 'lianqi', name: '炼器', channels: ['male'], categories: ['东方仙侠'], novelty: 40, weight: 54 },
  { id: 'fulu', name: '符箓', channels: ['male'], categories: ['东方仙侠', '悬疑灵异'], novelty: 44, weight: 52 },
  { id: 'zhenfa', name: '阵法', channels: ['male'], categories: ['东方仙侠'], novelty: 42, weight: 54 },
  { id: 'zongmen', name: '宗门', channels: ['male'], categories: ['东方仙侠'], novelty: 36, weight: 62 },
  { id: 'shijia', name: '世家', channels: ['male', 'female'], novelty: 36, weight: 60 },
  { id: 'huangquan', name: '皇权', channels: ['male', 'female'], novelty: 38, weight: 58 },
  { id: 'chaotang', name: '朝堂', channels: ['male', 'female'], novelty: 40, weight: 56 },
  { id: 'keju', name: '科举', channels: ['male'], categories: ['历史古代'], novelty: 46, weight: 54 },
  { id: 'jingshang_tag', name: '经商', channels: ['female', 'male'], novelty: 38, weight: 62 },
  { id: 'meishi_tag', name: '美食', channels: ['male', 'female'], novelty: 40, weight: 66 },
  { id: 'jianghu', name: '江湖', channels: ['male'], novelty: 38, weight: 62 },
  { id: 'wulin', name: '武林', channels: ['male'], novelty: 40, weight: 58 },
  { id: 'xiake', name: '侠客', channels: ['male'], novelty: 42, weight: 54 },
  { id: 'shentan', name: '神探', channels: ['male'], novelty: 44, weight: 52 },
  { id: 'duanan', name: '断案', channels: ['male'], novelty: 42, weight: 50 },
  { id: 'guigui', name: '鬼怪', channels: ['male', 'female'], novelty: 40, weight: 56 },
  { id: 'jiangshi', name: '僵尸', channels: ['male'], novelty: 46, weight: 48 },
  { id: 'daoshi', name: '道士', channels: ['male'], novelty: 42, weight: 54 },
  { id: 'fengshui_tag', name: '风水', channels: ['male', 'female'], novelty: 44, weight: 58 },
  { id: 'suanming_tag', name: '算命', channels: ['male', 'female'], novelty: 42, weight: 56 },
  { id: 'zhanbu', name: '占卜', channels: ['female', 'male'], novelty: 44, weight: 54 },
  { id: 'banzhu_tag', name: '扮猪吃虎', channels: ['male'], novelty: 32, weight: 70 },
  { id: 'dalian', name: '打脸', channels: ['male', 'female'], novelty: 34, weight: 72 },
  { id: 'nixi', name: '逆袭', channels: ['male', 'female'], novelty: 32, weight: 74 },
  { id: 'fuchou_tag', name: '复仇', channels: ['male', 'female'], novelty: 38, weight: 68 },
  { id: 'shaguo', name: '杀伐果断', channels: ['male'], novelty: 40, weight: 62 },
  { id: 'fuhei', name: '腹黑', channels: ['male', 'female'], novelty: 38, weight: 66 },
  { id: 'xinji', name: '心机', channels: ['female'], novelty: 40, weight: 58 },
  { id: 'lvcha', name: '绿茶', channels: ['female'], novelty: 46, weight: 54 },
  { id: 'sabaitian', name: '傻白甜', channels: ['female'], novelty: 42, weight: 52 },
  { id: 'gaoleng', name: '高冷', channels: ['female'], novelty: 38, weight: 62 },
  { id: 'aojiao', name: '傲娇', channels: ['female'], novelty: 40, weight: 58 },
  { id: 'zhongquan', name: '忠犬', channels: ['female'], novelty: 42, weight: 56 },
  { id: 'bingjiao_tag', name: '病娇', channels: ['female'], novelty: 48, weight: 52 },
  { id: 'pianzhi', name: '偏执', channels: ['female'], novelty: 44, weight: 54 },
  { id: 'zhuqi_tag', name: '追妻火葬场', channels: ['female'], novelty: 52, weight: 66 },
  { id: 'pojing_tag', name: '破镜重圆', channels: ['female'], novelty: 42, weight: 62 },
  { id: 'jiubie', name: '久别重逢', channels: ['female'], novelty: 44, weight: 60 },
  { id: 'tishen_tag', name: '替身', channels: ['female'], novelty: 46, weight: 60 },
  { id: 'baiyueguang_tag', name: '白月光', channels: ['female'], novelty: 48, weight: 58 },
  { id: 'qingmei', name: '青梅竹马', channels: ['female'], novelty: 42, weight: 58 },
  { id: 'shishenglian', name: '师生恋', channels: ['female'], novelty: 46, weight: 50 },
  { id: 'jiedilian', name: '姐弟恋', channels: ['female'], novelty: 44, weight: 54 },
  { id: 'nianxia', name: '年下', channels: ['female'], novelty: 42, weight: 56 },
  { id: 'xianhun', name: '先婚后爱', channels: ['female'], novelty: 40, weight: 66 },
  { id: 'qiyue_tag', name: '契约婚姻', channels: ['female'], novelty: 40, weight: 60 },
  { id: 'mengbao_tag', name: '萌宝', channels: ['female'], novelty: 38, weight: 64 },
  { id: 'tuanchong_tag', name: '团宠', channels: ['female'], novelty: 40, weight: 62 },
  { id: 'shadiao', name: '沙雕', channels: ['male', 'female'], novelty: 46, weight: 66 },
  { id: 'zhangli', name: '治愈', channels: ['female', 'male'], novelty: 40, weight: 60 },
  { id: 'shuangwen', name: '爽文', channels: ['male', 'female'], novelty: 26, weight: 84 },
  { id: 'tianwen', name: '甜文', channels: ['female'], novelty: 28, weight: 82 },
  { id: 'nuewen', name: '虐文', channels: ['female'], novelty: 34, weight: 56 },
  { id: 'shuangjie', name: '双洁', channels: ['female'], novelty: 40, weight: 54 },
  { id: 'shiye', name: '事业线', channels: ['male', 'female'], novelty: 36, weight: 70 },
  { id: 'ganqingxian', name: '感情线', channels: ['female', 'male'], novelty: 36, weight: 68 },
  { id: 'danyuanju', name: '单元剧', channels: ['male', 'female'], novelty: 44, weight: 58 },
  { id: 'qunxiang', name: '群像', channels: ['male', 'female'], novelty: 42, weight: 62 },
  { id: 'shaonao', name: '烧脑', channels: ['male', 'female'], novelty: 48, weight: 60 },
  { id: 'xuanyi', name: '悬疑', channels: ['male', 'female'], novelty: 38, weight: 64 },
  { id: 'tuili', name: '推理', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'lingyi', name: '灵异', channels: ['male', 'female'], novelty: 42, weight: 56 },
  { id: 'dushiguaitan', name: '都市怪谈', channels: ['male'], novelty: 54, weight: 56 },
  { id: 'ai_theme', name: 'AI觉醒', channels: ['male', 'female'], novelty: 62, weight: 58 },
  { id: 'yuanyuzhou', name: '元宇宙', channels: ['male'], novelty: 60, weight: 50 },
  // ---------- 确认版词库扩充（方案 3.6，2026-08-19）----------
  { id: 'daozi', name: '刀子', channels: ['male', 'female'], novelty: 52, weight: 58 },
  { id: 'ronggeng', name: '融梗', channels: ['male', 'female'], novelty: 60, weight: 54 },
  { id: 'qingsonggaoxiao', name: '轻松搞笑', channels: ['male', 'female'], novelty: 34, weight: 72 },
  { id: 'dianwen', name: '癫文', channels: ['male', 'female'], novelty: 62, weight: 60 },
  { id: 'disitianzai', name: '第四天灾', channels: ['male'], novelty: 60, weight: 62 },
  { id: 'dihua', name: '迪化', channels: ['male'], novelty: 56, weight: 60 },
  { id: 'zhongtian_tag', name: '种田', channels: ['male', 'female'], novelty: 30, weight: 72 },
  { id: 'quanmou', name: '权谋', channels: ['male', 'female'], novelty: 38, weight: 64 },
  { id: 'yibaozhibao', name: '以暴制暴', channels: ['male'], novelty: 44, weight: 60 },
  { id: 'hougong', name: '后宫', channels: ['male'], novelty: 36, weight: 62 },
  { id: 'dannvzhu_tag', name: '单女主', channels: ['male'], novelty: 38, weight: 66 },
  { id: 'duonvzhu', name: '多女主', channels: ['male'], novelty: 40, weight: 60 },
  { id: 'aoteman', name: '奥特曼', channels: ['male'], novelty: 36, weight: 52 },
  { id: 'huoying', name: '火影', channels: ['male'], novelty: 36, weight: 52 },
  { id: 'yirenzhixia', name: '一人之下', channels: ['male'], novelty: 38, weight: 52 },
  { id: 'tongren_tag', name: '同人', channels: ['male', 'female'], novelty: 34, weight: 56 },
  { id: 'longaotian', name: '龙傲天', channels: ['male'], novelty: 32, weight: 68 },
  { id: 'tianxuanzhizi', name: '天选之子', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'feichai_tag', name: '废柴', channels: ['male'], novelty: 38, weight: 60 },
  { id: 'xianyu', name: '咸鱼', channels: ['male', 'female'], novelty: 48, weight: 64 },
  { id: 'fengpi', name: '疯批', channels: ['male', 'female'], novelty: 50, weight: 58 },
  { id: 'meiqiangcan', name: '美强惨', channels: ['female', 'male'], novelty: 48, weight: 60 },
  { id: 'gaozhishang', name: '高智商', channels: ['male', 'female'], novelty: 40, weight: 62 },
  { id: 'zhidou', name: '智斗', channels: ['male', 'female'], novelty: 42, weight: 62 },
  { id: 'majia_tag', name: '马甲', channels: ['male', 'female'], novelty: 44, weight: 66 },
  { id: 'nvqiang_tag', name: '女强', channels: ['female'], novelty: 36, weight: 70 },
  { id: 'nanqiang', name: '男强', channels: ['male'], novelty: 38, weight: 62 },
  { id: 'wanrenmi', name: '万人迷', channels: ['female'], novelty: 40, weight: 60 },
  { id: 'fanpaizhujue', name: '反派主角', channels: ['male', 'female'], novelty: 48, weight: 60 },
  { id: 'shuangzhujue', name: '双主角', channels: ['male', 'female'], novelty: 44, weight: 56 },
  { id: 'duozhujue', name: '多主角', channels: ['male', 'female'], novelty: 42, weight: 54 },
  { id: 'rexue', name: '热血', channels: ['male'], novelty: 32, weight: 68 },
  { id: 'qingsong', name: '轻松', channels: ['male', 'female'], novelty: 30, weight: 70 },
  { id: 'baoxiao', name: '爆笑', channels: ['male', 'female'], novelty: 36, weight: 66 },
  { id: 'gouxue', name: '狗血', channels: ['female'], novelty: 42, weight: 56 },
  { id: 'yapogan', name: '压迫感', channels: ['male', 'female'], novelty: 40, weight: 56 },
  { id: 'gaoran', name: '高燃', channels: ['male', 'female'], novelty: 36, weight: 66 },
  { id: 'fantao', name: '反套路', channels: ['male', 'female'], novelty: 46, weight: 64 },
  { id: 'fanzhuan', name: '反转', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'chengzhang', name: '成长', channels: ['male', 'female'], novelty: 32, weight: 64 },
  { id: 'jiemi', name: '解谜', channels: ['male', 'female'], novelty: 44, weight: 56 },
  { id: 'maoxian', name: '冒险', channels: ['male', 'female'], novelty: 36, weight: 60 },
  { id: 'qiusheng', name: '求生', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'taowang', name: '逃亡', channels: ['male', 'female'], novelty: 42, weight: 54 },
  { id: 'shengcun', name: '生存', channels: ['male', 'female'], novelty: 38, weight: 62 },
  { id: 'tunhuo', name: '囤货', channels: ['male', 'female'], novelty: 44, weight: 58 },
  { id: 'kaihuang_tag', name: '开荒', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'jingying_tag', name: '经营', channels: ['male', 'female'], novelty: 36, weight: 66 },
  { id: 'chuangye', name: '创业', channels: ['male', 'female'], novelty: 42, weight: 58 },
  { id: 'shangzhan', name: '商战', channels: ['male', 'female'], novelty: 40, weight: 60 },
  { id: 'gongdou_tag', name: '宫斗', channels: ['female'], novelty: 34, weight: 70 },
  { id: 'zhaidou_tag', name: '宅斗', channels: ['female'], novelty: 34, weight: 66 },
  { id: 'lingqifusu', name: '灵气复苏', channels: ['male', 'female'], novelty: 38, weight: 66 },
  { id: 'feitu_tag', name: '废土', channels: ['male'], novelty: 42, weight: 58 },
  { id: 'saibopunk_tag', name: '赛博朋克', channels: ['male'], novelty: 44, weight: 56 },
  { id: 'zhengqipunk', name: '蒸汽朋克', channels: ['male', 'female'], novelty: 46, weight: 54 },
  { id: 'guiyi_tag', name: '诡异', channels: ['male', 'female'], novelty: 42, weight: 58 },
  { id: 'guizeguitan', name: '规则怪谈', channels: ['male', 'female'], novelty: 52, weight: 62 },
  { id: 'xuanxue_tag', name: '玄学', channels: ['male', 'female'], novelty: 42, weight: 60 },
  { id: 'shenhua', name: '神话', channels: ['male', 'female'], novelty: 36, weight: 60 },
  { id: 'dongfangxuanhuan', name: '东方玄幻', channels: ['male'], novelty: 32, weight: 66 },
  { id: 'xihuan', name: '西幻', channels: ['male', 'female'], novelty: 36, weight: 60 },
  { id: 'zhongshiji', name: '中世纪', channels: ['male', 'female'], novelty: 38, weight: 54 },
  { id: 'xiandaijiakong', name: '现代架空', channels: ['male', 'female'], novelty: 40, weight: 58 },
  { id: 'jiakonglishi', name: '架空历史', channels: ['male'], novelty: 38, weight: 60 },
  { id: 'weilaijiakong', name: '未来架空', channels: ['male', 'female'], novelty: 42, weight: 54 },
  // ---------- 2026 网文高频细分标签扩充 ----------
  { id: 'tunwuzi', name: '囤物资', channels: ['male', 'female'], novelty: 48, weight: 68 },
  { id: 'binansuo', name: '避难所', channels: ['male', 'female'], novelty: 52, weight: 66 },
  { id: 'gongluqiusheng', name: '公路求生', channels: ['male', 'female'], novelty: 58, weight: 68 },
  { id: 'liecheqiusheng', name: '列车求生', channels: ['male', 'female'], novelty: 62, weight: 66 },
  { id: 'binghemoshi', name: '冰河末世', channels: ['male', 'female'], novelty: 56, weight: 64 },
  { id: 'quanminqiusheng', name: '全民求生', channels: ['male', 'female'], novelty: 50, weight: 66 },
  { id: 'guizeguaitan', name: '规则怪谈', channels: ['male', 'female'], novelty: 58, weight: 70 },
  { id: 'citiaohecheng', name: '词条合成', channels: ['male'], novelty: 60, weight: 68 },
  { id: 'jixiefeisheng', name: '机械飞升', channels: ['male'], novelty: 60, weight: 64 },
  { id: 'jiyinjinhua', name: '基因进化', channels: ['male', 'female'], novelty: 50, weight: 64 },
  { id: 'kesulu', name: '克苏鲁', channels: ['male', 'female'], novelty: 62, weight: 60 },
  { id: 'goudaofayu', name: '苟道发育', channels: ['male'], novelty: 52, weight: 66 },
  { id: 'muhouheishou', name: '幕后黑手', channels: ['male', 'female'], novelty: 54, weight: 68 },
  { id: 'wenmingzhengba', name: '文明争霸', channels: ['male'], novelty: 54, weight: 60 },
  { id: 'kejishu', name: '科技树', channels: ['male'], novelty: 52, weight: 62 },
  { id: 'waixingruqin', name: '外星入侵', channels: ['male'], novelty: 50, weight: 58 },
  { id: 'zhiyejuexing', name: '职业觉醒', channels: ['male', 'female'], novelty: 52, weight: 66 },
  { id: 'minsuguiyi', name: '民俗诡异', channels: ['male', 'female'], novelty: 60, weight: 66 },
  { id: 'xinxichadalian', name: '信息差打脸', channels: ['male', 'female'], novelty: 56, weight: 68 },
  { id: 'dicengnixi', name: '底层逆袭', channels: ['male', 'female'], novelty: 46, weight: 66 },
  { id: 'fanpaixibai', name: '反派洗白', channels: ['male', 'female'], novelty: 54, weight: 60 },
  { id: 'quanyuaneren', name: '全员恶人', channels: ['male', 'female'], novelty: 62, weight: 62 },
  { id: 'weikong', name: '微恐', channels: ['male', 'female'], novelty: 54, weight: 60 },
  { id: 'fubentongguan', name: '副本通关', channels: ['male', 'female'], novelty: 48, weight: 64 },
  { id: 'shijianxunhuan', name: '时间循环', channels: ['male', 'female'], novelty: 60, weight: 62 },
  { id: 'heikeji', name: '黑科技', channels: ['male'], novelty: 48, weight: 66 },
  { id: 'wuxianbeibao', name: '无限背包', channels: ['male', 'female'], novelty: 52, weight: 62 },
  { id: 'shengjiyangcheng', name: '升级养成', channels: ['male', 'female'], novelty: 42, weight: 64 },
  { id: 'zhidou', name: '智斗', channels: ['male', 'female'], novelty: 52, weight: 66 },
  { id: 'shuangxiangbenfu', name: '双向奔赴', channels: ['female'], novelty: 46, weight: 66 },
];

/** 关联图谱种子边（强/中/弱/冲突）；未覆盖的关系由引擎自动推导 */
export const ASSOCIATION_EDGES: AssociationEdge[] = [
  // 系统流核心关联（方案示例）
  { a: 'xitong', b: 'shengji', rel: 'strong' },
  { a: 'xitong', b: 'kaiju', rel: 'strong' },
  { a: 'xitong', b: 'jiadian', rel: 'strong' },
  { a: 'xitong', b: 'wudi', rel: 'strong' },
  { a: 'xitong', b: 'choujiang', rel: 'strong' },
  { a: 'xitong', b: 'moniqi', rel: 'strong' },
  { a: 'xitong', b: 'muhou', rel: 'medium' },
  { a: 'xitong', b: 'jingying', rel: 'medium' },
  { a: 'xitong', b: 'zhibo', rel: 'medium' },
  { a: 'xitong', b: 'shenhao', rel: 'medium' },
  // 苟道流
  { a: 'goudao', b: 'muhou', rel: 'strong' },
  { a: 'goudao', b: 'fanren', rel: 'medium' },
  { a: 'goudao', b: 'banzhu', rel: 'medium' },
  { a: 'goudao', b: 'wudi', rel: 'conflict' },
  // 凡人流
  { a: 'fanren', b: 'jiazu', rel: 'medium' },
  { a: 'fanren', b: 'zhongtian', rel: 'medium' },
  { a: 'fanren', b: 'wudi', rel: 'conflict' },
  { a: 'fanren', b: 'shenhao', rel: 'conflict' },
  // 模拟器/签到/神豪
  { a: 'moniqi', b: 'chongsheng', rel: 'strong' },
  { a: 'moniqi', b: 'qiandao', rel: 'strong' },
  { a: 'moniqi', b: 'wuxian', rel: 'medium' },
  { a: 'moniqi', b: 'zhutian', rel: 'medium' },
  { a: 'qiandao', b: 'shenhao', rel: 'strong' },
  { a: 'qiandao', b: 'xitong', rel: 'strong' },
  { a: 'zhibo', b: 'majia', rel: 'medium' },
  { a: 'zhibo', b: 'muhou', rel: 'medium' },
  { a: 'zhibo', b: 'shenhao', rel: 'strong' },
  { a: 'shenhao', b: 'hongbao', rel: 'strong' },
  { a: 'shenhao', b: 'xitong', rel: 'medium' },
  // 经营/种田/基建
  { a: 'jingying', b: 'zhongtian', rel: 'strong' },
  { a: 'jingying', b: 'lingzhu', rel: 'strong' },
  { a: 'jingying', b: 'jijian', rel: 'medium' },
  { a: 'zhongtian', b: 'meishi', rel: 'medium' },
  { a: 'zhongtian', b: 'zhongtianwen', rel: 'strong' },
  { a: 'zhongtian', b: 'zhaiodou', rel: 'medium' },
  { a: 'zhongtianwen', b: 'niandai', rel: 'strong' },
  { a: 'zhongtianwen', b: 'jingshang', rel: 'strong' },
  { a: 'zhongtianwen', b: 'meishi', rel: 'medium' },
  { a: 'niandai', b: 'jingshang', rel: 'strong' },
  { a: 'niandai', b: 'meishi', rel: 'medium' },
  { a: 'niandai', b: 'minguo', rel: 'medium' },
  // 诸天/无限/快穿/穿书
  { a: 'zhutian', b: 'wuxian', rel: 'strong' },
  { a: 'zhutian', b: 'chuanyue', rel: 'strong' },
  { a: 'zhutian', b: 'kuaichuan', rel: 'medium' },
  { a: 'wuxian', b: 'kuaichuan', rel: 'medium' },
  { a: 'wuxian', b: 'xitong', rel: 'medium' },
  { a: 'kuaichuan', b: 'chuanshu', rel: 'strong' },
  { a: 'kuaichuan', b: 'gonglue', rel: 'strong' },
  { a: 'chuanshu', b: 'majia', rel: 'strong' },
  { a: 'chuanshu', b: 'nvpei', rel: 'strong' },
  { a: 'chuanshu', b: 'kuaichuan', rel: 'strong' },
  { a: 'majia', b: 'xuanxue', rel: 'strong' },
  { a: 'majia', b: 'yincang', rel: 'strong' },
  { a: 'majia', b: 'zhibo', rel: 'medium' },
  // 洪荒/仙侠族谱
  { a: 'honghuang', b: 'jianxiu', rel: 'strong' },
  { a: 'honghuang', b: 'zongmen', rel: 'medium' },
  { a: 'jiazu', b: 'zhongtian', rel: 'medium' },
  { a: 'jiazu', b: 'fanren', rel: 'medium' },
  { a: 'xueyuan', b: 'wushi', rel: 'medium' },
  { a: 'xueyuan', b: 'mofa', rel: 'medium' },
  // 都市高武族谱
  { a: 'lingqi', b: 'guoshu', rel: 'strong' },
  { a: 'lingqi', b: 'jinhua', rel: 'strong' },
  { a: 'lingqi', b: 'gaoshou', rel: 'medium' },
  { a: 'guoshu', b: 'wuxia', rel: 'medium' },
  { a: 'zhuxu', b: 'zhanshen', rel: 'strong' },
  { a: 'zhuxu', b: 'bingwang', rel: 'strong' },
  { a: 'zhuxu', b: 'shenyi', rel: 'medium' },
  { a: 'zhanshen', b: 'bingwang', rel: 'strong' },
  { a: 'banzhu', b: 'yincang', rel: 'strong' },
  { a: 'banzhu', b: 'zhuxu', rel: 'strong' },
  { a: 'banzhu', b: 'dalian', rel: 'strong' },
  // 悬疑/怪谈族谱
  { a: 'kelusu', b: 'guaize', rel: 'medium' },
  { a: 'guaize', b: 'dushiguaitan', rel: 'strong' },
  { a: 'daomu', b: 'fengshui', rel: 'medium' },
  { a: 'fengshui', b: 'xuanxue', rel: 'strong' },
  { a: 'suanming', b: 'xuanxue', rel: 'strong' },
  { a: 'fengshui_tag', b: 'suanming_tag', rel: 'strong' },
  // 历史族谱
  { a: 'lishi', b: 'zhengbai', rel: 'strong' },
  { a: 'lishi', b: 'guanchang', rel: 'medium' },
  { a: 'zhengbai', b: 'lingzhu', rel: 'medium' },
  { a: 'zhengbai', b: 'jijian', rel: 'medium' },
  { a: 'diezhan', b: 'junlv', rel: 'medium' },
  { a: 'minguo', b: 'diezhan', rel: 'medium' },
  // 科幻族谱
  { a: 'moshi', b: 'jinhua', rel: 'strong' },
  { a: 'moshi', b: 'hongyue', rel: 'medium' },
  { a: 'xingji', b: 'jijia', rel: 'strong' },
  { a: 'xingji', b: 'moshi', rel: 'medium' },
  // 西方奇幻族谱
  { a: 'wushi', b: 'mofa', rel: 'strong' },
  { a: 'mofa', b: 'qishi', rel: 'strong' },
  { a: 'qishi', b: 'tulong', rel: 'medium' },
  { a: 'xuezui', b: 'kelusu', rel: 'medium' },
  // 电竞族谱
  { a: 'dianjing', b: 'jingji', rel: 'strong' },
  // 女频族谱
  { a: 'tianchong', b: 'tuanchong', rel: 'medium' },
  { a: 'tianchong', b: 'mengbao', rel: 'medium' },
  { a: 'tianchong', b: 'pojing', rel: 'medium' },
  { a: 'tianchong', b: 'nuelian', rel: 'conflict' },
  { a: 'tianchong', b: 'zhuqi', rel: 'conflict' },
  { a: 'tianchong', b: 'nuewen', rel: 'conflict' },
  { a: 'gongdou', b: 'zhaiodou', rel: 'strong' },
  { a: 'gongdou', b: 'dinv', rel: 'strong' },
  { a: 'gongdou', b: 'shunv', rel: 'medium' },
  { a: 'zhaiodou', b: 'dinv', rel: 'strong' },
  { a: 'dinv', b: 'shunv', rel: 'medium' },
  { a: 'dinv', b: 'nvpei', rel: 'medium' },
  { a: 'zhuqi', b: 'pojing', rel: 'medium' },
  { a: 'zhuqi', b: 'tishen', rel: 'medium' },
  { a: 'zhuqi', b: 'tianchong', rel: 'conflict' },
  { a: 'pojing', b: 'jiubie', rel: 'strong' },
  { a: 'tishen', b: 'baiyueguang', rel: 'strong' },
  { a: 'bazong', b: 'zongcai', rel: 'strong' },
  { a: 'bazong', b: 'qiyue', rel: 'strong' },
  { a: 'bazong', b: 'shanhun', rel: 'strong' },
  { a: 'zongcai', b: 'qiyue', rel: 'medium' },
  { a: 'shanhun', b: 'xianhun', rel: 'strong' },
  { a: 'shanhun', b: 'qiyue', rel: 'medium' },
  { a: 'qiyue', b: 'daipao', rel: 'medium' },
  { a: 'mengbao', b: 'daipao', rel: 'strong' },
  { a: 'mengbao', b: 'tuanchong', rel: 'medium' },
  { a: 'yulequan', b: 'dingliu', rel: 'strong' },
  { a: 'nvqiang', b: 'danvzhu', rel: 'strong' },
  { a: 'nvqiang', b: 'shiye', rel: 'strong' },
  { a: 'nvqiang', b: 'tianchong', rel: 'medium' },
  { a: 'fuchou', b: 'nvpei', rel: 'strong' },
  { a: 'fuchou', b: 'chongsheng', rel: 'strong' },
  { a: 'gonglue', b: 'chuanshu', rel: 'strong' },
  { a: 'bingjiao', b: 'pianzhi', rel: 'strong' },
  { a: 'bingjiao', b: 'shuangjie', rel: 'conflict' },
  { a: 'wunvzhu', b: 'ganqingxian', rel: 'conflict' },
  { a: 'wunvzhu', b: 'tianchong', rel: 'conflict' },
];

/** 按 id 建立索引（运行时用） */
export const GENRE_BY_ID: Record<string, LexiconGenre> = Object.fromEntries(
  CORE_GENRES.map((g) => [g.id, g])
);
export const TAG_BY_ID: Record<string, LexiconTag> = Object.fromEntries(
  KEY_TAGS.map((t) => [t.id, t])
);
export const GENRE_BY_NAME: Record<string, LexiconGenre> = Object.fromEntries(
  CORE_GENRES.map((g) => [g.name, g])
);
export const TAG_BY_NAME: Record<string, LexiconTag> = Object.fromEntries(
  KEY_TAGS.map((t) => [t.name, t])
);

/**
 * 短篇专属核心流派（36 个，分 6 大类：情感虐恋 / 悬疑反转 / 脑洞规则 / 现实讽刺 / 甜宠治愈 / 恐怖志怪）
 * 对齐知乎盐选与番茄爆款短篇，与长篇 170 流派彻底隔离。
 */
export const SHORT_CORE_GENRES: LexiconGenre[] = [
  // 1. 情感虐恋（6）
  { id: 'sg_first_person_angst', name: '第一人称虐恋', channels: ['female', 'male'], categories: ['现言虐恋', '古言宅斗'], novelty: 78, weight: 95, desc: '第一人称直击背叛与错付，高情绪拉扯' },
  { id: 'sg_zhuqi_short', name: '追妻火葬场', channels: ['female'], categories: ['现言虐恋', '古言宅斗'], novelty: 72, weight: 94, desc: '先极致委屈后彻底抽身，渣男后悔莫及' },
  { id: 'sg_tishen_short', name: '替身白月光', channels: ['female'], categories: ['现言虐恋', '古言宅斗'], novelty: 74, weight: 90, desc: '被当替身或错认白月光，真相揭开后反杀' },
  { id: 'sg_pojing_short', name: '破镜不重圆', channels: ['female', 'male'], categories: ['现言虐恋', '现实情感'], novelty: 84, weight: 88, desc: '拒绝原谅与内耗，清醒断舍离' },
  { id: 'sg_divorce_counter', name: '婚内出轨反杀', channels: ['female', 'male'], categories: ['现言虐恋', '爽文打脸', '现实情感'], novelty: 80, weight: 92, desc: '抓包出轨后冷静搜证，一击清算净身出户' },
  { id: 'sg_fake_death', name: '假死跑路', channels: ['female'], categories: ['现言虐恋', '古言宅斗', '爽文打脸'], novelty: 85, weight: 86, desc: '大婚或绝境下假死脱身，留下烂摊子打脸' },
  // 2. 悬疑反转（6）
  { id: 'sg_suspense_puzzle', name: '悬疑拼图', channels: ['female', 'male'], categories: ['悬疑反转'], novelty: 88, weight: 92, desc: '碎片线索逐节拼合，结尾颠覆全部认知' },
  { id: 'sg_all_villains', name: '全员恶人', channels: ['female', 'male'], categories: ['悬疑反转', '爽文打脸'], novelty: 86, weight: 90, desc: '无圣母纯博弈，人人各怀鬼胎互相算计' },
  { id: 'sg_narrative_trick', name: '叙述性诡计', channels: ['female', 'male'], categories: ['悬疑反转'], novelty: 92, weight: 84, desc: '利用视角盲区误导读者，终章一瞬揭底' },
  { id: 'sg_crime_witness', name: '日常犯罪目击', channels: ['female', 'male'], categories: ['悬疑反转', '现实情感'], novelty: 85, weight: 86, desc: '出租屋/婚内/校园等日常空间暗藏致命危机' },
  { id: 'sg_time_loop_short', name: '死亡循环破局', channels: ['female', 'male'], categories: ['悬疑反转', '脑洞规则'], novelty: 83, weight: 85, desc: '在有限次循环中排查真凶并反杀' },
  { id: 'sg_identity_swap', name: '身份错位反转', channels: ['female', 'male'], categories: ['悬疑反转', '古言宅斗', '爽文打脸'], novelty: 84, weight: 88, desc: '真假千金/替嫁/冒名顶替，掉马瞬间逆转' },
  // 3. 脑洞规则（6）
  { id: 'sg_danmu', name: '弹幕剧透文', channels: ['female', 'male'], categories: ['脑洞规则', '现言虐恋', '爽文打脸'], novelty: 90, weight: 96, desc: '眼前飘过剧透弹幕，主角提前看破算计反杀' },
  { id: 'sg_rule_horror', name: '规则怪谈', channels: ['female', 'male'], categories: ['脑洞规则', '悬疑反转', '奇幻志怪'], novelty: 86, weight: 92, desc: '遵守/利用诡异规则求生，抓住规则漏洞破局' },
  { id: 'sg_mind_reading', name: '读心术反杀', channels: ['female', 'male'], categories: ['脑洞规则', '爽文打脸', '古言宅斗'], novelty: 82, weight: 89, desc: '听见绿茶/反派心声，表面装傻实则精准拆招' },
  { id: 'sg_rebirth_revenge', name: '重生不拦放任', channels: ['female', 'male'], categories: ['脑洞规则', '爽文打脸', '年代重生'], novelty: 80, weight: 95, desc: '上辈子好心救人反被坑，重生后笑看对方作死' },
  { id: 'sg_nonhuman_pov', name: '动物/非人视角', channels: ['female', 'male'], categories: ['脑洞规则', '奇幻志怪'], novelty: 93, weight: 82, desc: '猫狗/神兽/昆虫视角旁观或介入人类闹剧' },
  { id: 'sg_book_transmigrate', name: '觉醒女配反杀', channels: ['female'], categories: ['脑洞规则', '现言虐恋', '爽文打脸'], novelty: 84, weight: 91, desc: '女配觉醒拒绝当男女主垫脚石，抢先改写结局' },
  // 4. 现实讽刺（6）
  { id: 'sg_toxic_family', name: '极品亲戚反杀', channels: ['female', 'male'], categories: ['现实情感', '爽文打脸'], novelty: 82, weight: 95, desc: '没苦硬吃/孝心外包/吸血亲戚，主角干脆反制' },
  { id: 'sg_workplace_counter', name: '职场压榨反杀', channels: ['female', 'male'], categories: ['职场逆袭', '职场博弈', '爽文打脸'], novelty: 84, weight: 91, desc: '面对无良老板与甩锅同事，用规则与证据一击必杀' },
  { id: 'sg_school_counter', name: '校园/室友反杀', channels: ['female', 'male'], categories: ['校园甜虐', '爽文打脸', '现实情感'], novelty: 80, weight: 88, desc: '奇葩室友/助学金/保研算计，当场反转打脸' },
  { id: 'sg_property_dispute', name: '学位/房产维权爽文', channels: ['female', 'male'], categories: ['现实情感', '爽文打脸', '都市逆袭'], novelty: 87, weight: 90, desc: '切中真实生活痛点，以彼之道还施彼身' },
  { id: 'sg_low_energy', name: '低精力/钝感力破局', channels: ['female', 'male'], categories: ['现实情感', '现言虐恋'], novelty: 91, weight: 84, desc: '不争不吵不内耗，极度松弛反而让算计者破防' },
  { id: 'sg_women_help', name: '女性互助觉醒', channels: ['female'], categories: ['现实情感', '古言宅斗'], novelty: 86, weight: 85, desc: '打破雌竞，女性联手对抗原生家庭与婚姻压迫' },
  // 5. 甜宠治愈（6）
  { id: 'sg_wrong_msg_love', name: '发错消息/乌龙甜宠', channels: ['female', 'male'], categories: ['校园甜虐', '现言虐恋'], novelty: 82, weight: 88, desc: '一次乌龙互动拉近距离，轻喜拉扯双向奔赴' },
  { id: 'sg_hidden_crush', name: '蓄谋已久暗恋', channels: ['female'], categories: ['校园甜虐', '现言虐恋'], novelty: 78, weight: 90, desc: '以为是偶遇，实则对方暗恋多年步步为营' },
  { id: 'sg_marriage_first', name: '先婚后爱甜拉扯', channels: ['female'], categories: ['现言虐恋', '古言宅斗'], novelty: 75, weight: 87, desc: '契约婚姻里细节动心，表面克制实则偏爱' },
  { id: 'sg_contrast_cute', name: '高冷反差萌', channels: ['female', 'male'], categories: ['校园甜虐', '现言虐恋'], novelty: 79, weight: 85, desc: '外人面前禁欲高冷，主角面前秒变粘人精' },
  { id: 'sg_healing_redemption', name: '互相救赎治愈', channels: ['female', 'male'], categories: ['现言虐恋', '现实情感'], novelty: 81, weight: 84, desc: '两个伤痕累累的灵魂在短篇幅内完成双向托举' },
  { id: 'sg_comedy_romance', name: '沙雕轻喜恋爱', channels: ['female', 'male'], categories: ['校园甜虐', '脑洞规则'], novelty: 85, weight: 86, desc: '反套路爆笑吐槽，笑点与糖点高频交替' },
  // 6. 恐怖志怪（6）
  { id: 'sg_folk_horror', name: '中式民俗惊悚', channels: ['female', 'male'], categories: ['奇幻志怪', '悬疑反转'], novelty: 89, weight: 92, desc: '冥婚/守村人/纸人/老宅禁忌，氛围拉满后反转' },
  { id: 'sg_urban_ghost', name: '都市怪谈灵异', channels: ['female', 'male'], categories: ['奇幻志怪', '脑洞规则'], novelty: 85, weight: 86, desc: '电梯/外卖/合租房里的细思极恐异变' },
  { id: 'sg_karma_horror', name: '恶有恶报因果志怪', channels: ['female', 'male'], categories: ['奇幻志怪', '爽文打脸'], novelty: 84, weight: 87, desc: '借志怪外衣清算人间恶行，恐怖中带着解气' },
  { id: 'sg_palace_scheme', name: '宫斗宅斗速杀', channels: ['female'], categories: ['古言宅斗'], novelty: 80, weight: 91, desc: '不拖沓的短篇宫宅博弈，3 节内设局 10 节内封神' },
  { id: 'sg_court_intrigue', name: '古风权谋反转', channels: ['male', 'female'], categories: ['古风权谋', '古言宅斗'], novelty: 86, weight: 85, desc: '朝堂/科举/边关短篇智斗，局中局层层反转' },
  { id: 'sg_scifi_twist', name: '微科幻/赛博反转', channels: ['male', 'female'], categories: ['科幻脑洞', '悬疑反转'], novelty: 90, weight: 82, desc: '记忆篡改/仿生人/AI 替身，高概念强余韵' },
];

/**
 * 短篇专属关键标签（60 个题材标签 + 写法/情绪风格标签，与长篇 159 标签彻底隔离）
 */
export const SHORT_KEY_TAGS: LexiconTag[] = [
  { id: 'st_first_person', name: '第一人称', channels: ['female', 'male'], novelty: 70, weight: 96 },
  { id: 'st_crazy_lit', name: '发疯文学', channels: ['female', 'male'], novelty: 88, weight: 92 },
  { id: 'st_high_emotion', name: '高情绪拉扯', channels: ['female', 'male'], novelty: 80, weight: 95 },
  { id: 'st_extreme_twist', name: '极限反转', channels: ['female', 'male'], novelty: 85, weight: 96 },
  { id: 'st_calm_revenge', name: '冷静复仇', channels: ['female', 'male'], novelty: 84, weight: 93 },
  { id: 'st_no_forgive', name: '绝不原谅', channels: ['female', 'male'], novelty: 86, weight: 94 },
  { id: 'st_fast_paced', name: '快节奏爽感', channels: ['female', 'male'], novelty: 75, weight: 92 },
  { id: 'st_bittersweet_be', name: 'BE美学', channels: ['female', 'male'], novelty: 82, weight: 84 },
  { id: 'st_he_closure', name: 'HE治愈闭环', channels: ['female', 'male'], novelty: 76, weight: 86 },
  { id: 'st_dark_humor', name: '黑色幽默', channels: ['female', 'male'], novelty: 88, weight: 85 },
  { id: 'st_danmu_spoiler', name: '弹幕剧透', channels: ['female', 'male'], novelty: 90, weight: 96 },
  { id: 'st_self_inflicted_hardship', name: '没苦硬吃', channels: ['female', 'male'], novelty: 92, weight: 94 },
  { id: 'st_outsourced_filial', name: '孝心外包', channels: ['female', 'male'], novelty: 91, weight: 93 },
  { id: 'st_identity_reveal', name: '身份掉马', channels: ['female', 'male'], novelty: 80, weight: 92 },
  { id: 'st_all_villains_tag', name: '全员恶人', channels: ['female', 'male'], novelty: 86, weight: 90 },
  { id: 'st_real_fake_heiress', name: '真假千金', channels: ['female'], novelty: 76, weight: 91 },
  { id: 'st_substitute_moon', name: '替身白月光', channels: ['female'], novelty: 74, weight: 90 },
  { id: 'st_crematorium', name: '追妻火葬场', channels: ['female'], novelty: 72, weight: 94 },
  { id: 'st_cheating_karma', name: '渣男/渣女清算', channels: ['female', 'male'], novelty: 78, weight: 92 },
  { id: 'st_green_tea_slap', name: '手撕绿茶', channels: ['female'], novelty: 75, weight: 91 },
  { id: 'st_let_them_fail', name: '重生不拦看戏', channels: ['female', 'male'], novelty: 85, weight: 95 },
  { id: 'st_fake_death_escape', name: '假死跑路', channels: ['female'], novelty: 85, weight: 87 },
  { id: 'st_no_saint', name: '拒绝圣母', channels: ['female', 'male'], novelty: 82, weight: 93 },
  { id: 'st_anti_neihao', name: '反内耗清醒', channels: ['female', 'male'], novelty: 87, weight: 90 },
  { id: 'st_info_gap', name: '信息差博弈', channels: ['female', 'male'], novelty: 86, weight: 89 },
  { id: 'st_public_exposure', name: '当众社死打脸', channels: ['female', 'male'], novelty: 80, weight: 91 },
  { id: 'st_evidence_trap', name: '设局录音取证', channels: ['female', 'male'], novelty: 83, weight: 89 },
  { id: 'st_karma_backfire', name: '自食恶果', channels: ['female', 'male'], novelty: 78, weight: 90 },
  { id: 'st_toxic_relatives', name: '极品亲戚', channels: ['female', 'male'], novelty: 78, weight: 92 },
  { id: 'st_original_family', name: '原生家庭', channels: ['female', 'male'], novelty: 76, weight: 89 },
  { id: 'st_mother_in_law', name: '婆媳博弈', channels: ['female'], novelty: 74, weight: 87 },
  { id: 'st_bad_roommate', name: '奇葩室友', channels: ['female', 'male'], novelty: 80, weight: 88 },
  { id: 'st_bad_boss', name: '无良老板', channels: ['female', 'male'], novelty: 82, weight: 90 },
  { id: 'st_childhood_sweetheart', name: '青梅竹马', channels: ['female', 'male'], novelty: 74, weight: 86 },
  { id: 'st_wrong_message', name: '发错消息', channels: ['female', 'male'], novelty: 83, weight: 85 },
  { id: 'st_secret_crush', name: '双向暗恋', channels: ['female', 'male'], novelty: 76, weight: 87 },
  { id: 'st_contract_marriage', name: '先婚后爱', channels: ['female'], novelty: 74, weight: 88 },
  { id: 'st_wealthy_family', name: '豪门恩怨', channels: ['female', 'male'], novelty: 72, weight: 86 },
  { id: 'st_yandere', name: '病娇偏执', channels: ['female'], novelty: 82, weight: 87 },
  { id: 'st_low_energy_lead', name: '低精力主角', channels: ['female', 'male'], novelty: 92, weight: 85 },
  { id: 'st_female_lead_strong', name: '清醒大女主', channels: ['female'], novelty: 80, weight: 92 },
  { id: 'st_female_alliance', name: '女性互助', channels: ['female'], novelty: 85, weight: 86 },
  { id: 'st_rule_taboo', name: '规则禁忌', channels: ['female', 'male'], novelty: 86, weight: 91 },
  { id: 'st_read_mind', name: '偷听心声', channels: ['female', 'male'], novelty: 82, weight: 89 },
  { id: 'st_awaken_sidechar', name: '女配觉醒', channels: ['female'], novelty: 84, weight: 91 },
  { id: 'st_rebirth_fix', name: '重生改命', channels: ['female', 'male'], novelty: 76, weight: 92 },
  { id: 'st_time_loop', name: '时间循环', channels: ['female', 'male'], novelty: 84, weight: 85 },
  { id: 'st_folk_taboo', name: '中式民俗', channels: ['female', 'male'], novelty: 88, weight: 90 },
  { id: 'st_creepy_detail', name: '细思极恐', channels: ['female', 'male'], novelty: 86, weight: 91 },
  { id: 'st_palace_fight', name: '宫斗宅斗', channels: ['female'], novelty: 76, weight: 89 },
  { id: 'st_substitute_bride', name: '替嫁反转', channels: ['female'], novelty: 79, weight: 87 },
  { id: 'st_imperial_decree', name: '赐婚破局', channels: ['female'], novelty: 81, weight: 85 },
  { id: 'st_ancient_scheme', name: '古风权谋', channels: ['male', 'female'], novelty: 84, weight: 86 },
  { id: 'st_nonhuman_cute', name: '动物主角', channels: ['female', 'male'], novelty: 93, weight: 83 },
  { id: 'st_era_80s', name: '八零九零年代', channels: ['female', 'male'], novelty: 80, weight: 86 },
  { id: 'st_school_district', name: '学位房/户口', channels: ['female', 'male'], novelty: 89, weight: 88 },
  { id: 'st_wedding_drama', name: '婚礼现场翻盘', channels: ['female', 'male'], novelty: 82, weight: 90 },
  { id: 'st_inheritance_fight', name: '遗产争夺', channels: ['female', 'male'], novelty: 81, weight: 87 },
  { id: 'st_ai_cyber', name: 'AI/记忆篡改', channels: ['male', 'female'], novelty: 90, weight: 82 },
  { id: 'st_short_drama_fit', name: '适合改短剧', channels: ['female', 'male'], novelty: 85, weight: 88 },
];

/**
 * 频道名 → 分类列表（UI 选项；短篇不分男女频，合并展示全部短篇题材分类）
 */
export function categoriesOfChannel(
  channel: ChannelKey | '',
  storyLength: 'long' | 'short' = 'long',
): string[] {
  if (storyLength === 'short') {
    const merged = new Set<string>([
      ...SHORT_STORY_CATEGORIES.female,
      ...SHORT_STORY_CATEGORIES.male,
    ]);
    return [...merged];
  }
  if (!channel) return [];
  return CREATION_CATEGORIES[channel];
}

/**
 * 频道名 → 核心流派列表（短篇不分男女频，返回全部 SHORT_CORE_GENRES）
 */
export function genresOfChannel(
  channel: ChannelKey | '',
  storyLength: 'long' | 'short' = 'long',
): LexiconGenre[] {
  if (storyLength === 'short') return SHORT_CORE_GENRES;
  if (!channel) return CORE_GENRES;
  return CORE_GENRES.filter((g) => g.channels.includes(channel));
}

/**
 * 频道名 → 关键标签列表（短篇不分男女频，返回全部 SHORT_KEY_TAGS）
 */
export function tagsOfChannel(
  channel: ChannelKey | '',
  storyLength: 'long' | 'short' = 'long',
): LexiconTag[] {
  if (storyLength === 'short') return SHORT_KEY_TAGS;
  if (!channel) return KEY_TAGS;
  return KEY_TAGS.filter((t) => t.channels.includes(channel));
}

/** 频道中文名 */
export function channelName(channel: ChannelKey | ''): string {
  if (!channel) return '';
  return CREATION_CHANNELS.find((c) => c.id === channel)?.name ?? '';
}

/** 按名称反查流派节点（找不到返回 undefined） */
export function findGenreByName(name: string): LexiconGenre | undefined {
  return GENRE_BY_NAME[name];
}

/** 按名称反查标签节点 */
export function findTagByName(name: string): LexiconTag | undefined {
  return TAG_BY_NAME[name];
}
