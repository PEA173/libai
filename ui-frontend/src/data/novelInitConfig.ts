/**
 * G-004 7维初始化配置 — 数据驱动 (源自 WriterHelper F-005 novel_init_config.json)
 * 7维: audiences, genres, storyTypes, lengths, tones, forbiddenPitfalls, timeEras + lengthToChapters
 */
export const NOVEL_INIT_CONFIG = {
  audiences: ['男频', '女频', '不限'] as const,
  genres: [
    '都市', '古风玄幻', '仙侠', '武侠', '奇幻', '科幻', '悬疑', '言情', '校园', '历史',
    '游戏', '末世', '军事', '灵异', '二次元', '年代', '玄幻', '都市脑洞', '现实', '其他',
  ] as const,
  storyTypes: [
    '爽文', '甜宠', '虐恋', '复仇', '治愈', '推理', '种田', '穿越', '重生', '系统', '无敌', '经营', '搞笑', '热血', '逆袭', '成长',
  ] as const,
  lengths: ['中篇', '长篇', '超长篇', '无限制'] as const,
  tones: ['轻松', '温馨', '搞笑', '治愈', '高能', '刺激', '悬疑', '虐心', '暗黑', '平淡'] as const,
  forbiddenPitfalls: [
    '虐主', '悲剧', '狗血', '烂尾', '太监', '注水', '后宫', 'NTR', '绿帽', '恐怖', '圣母', '龙傲天', '玛丽苏', '三观不正',
  ] as const,
  timeEras: ['古代', '现代', '未来', '兽代', '民国', '架空', '星际', '末世', '赛博朋克', '洪荒', '高武', '都市'] as const,
  lengthToChapters: {
    '中篇': 30,
    '长篇': 50,
    '超长篇': 100,
    '无限制': 0,
  } as const,
};

export type InitDimensionId = 'audience' | 'genre' | 'storyType' | 'length' | 'tone' | 'pitfall' | 'timeEra';

export interface InitDimension {
  id: InitDimensionId;
  label: string;
  options: readonly string[];
  defaultValue: string;
  required: boolean;
  description: string;
  aiRelevant: boolean; // 是否进入 AI Context
}

export const INIT_DIMENSIONS: InitDimension[] = [
  { id: 'audience', label: '受众', options: NOVEL_INIT_CONFIG.audiences, defaultValue: '不限', required: true, description: '决定叙事视角与读者期待', aiRelevant: false },
  { id: 'genre', label: '题材', options: NOVEL_INIT_CONFIG.genres, defaultValue: '都市', required: true, description: '核心题材，关联风格与世界观', aiRelevant: true },
  { id: 'storyType', label: '故事类型', options: NOVEL_INIT_CONFIG.storyTypes, defaultValue: '爽文', required: true, description: '叙事模式与爽点类型', aiRelevant: true },
  { id: 'length', label: '篇幅', options: NOVEL_INIT_CONFIG.lengths, defaultValue: '长篇', required: true, description: '预估章节数', aiRelevant: false },
  { id: 'tone', label: '基调', options: NOVEL_INIT_CONFIG.tones, defaultValue: '轻松', required: false, description: '情感基调', aiRelevant: true },
  { id: 'pitfall', label: '避坑', options: NOVEL_INIT_CONFIG.forbiddenPitfalls, defaultValue: '', required: false, description: '需规避的雷点', aiRelevant: true },
  { id: 'timeEra', label: '时代', options: NOVEL_INIT_CONFIG.timeEras, defaultValue: '现代', required: true, description: '故事时代背景', aiRelevant: true },
];

export interface NovelInitSelections {
  audience: string;
  genre: string;
  storyType: string;
  length: string;
  tone: string;
  pitfall: string;
  timeEra: string;
}

export function getDefaultSelections(): NovelInitSelections {
  return {
    audience: '不限',
    genre: '都市',
    storyType: '爽文',
    length: '长篇',
    tone: '轻松',
    pitfall: '',
    timeEra: '现代',
  };
}

export function getEstimatedChapters(length: string): number {
  return (NOVEL_INIT_CONFIG.lengthToChapters as Record<string, number>)[length] ?? 0;
}
