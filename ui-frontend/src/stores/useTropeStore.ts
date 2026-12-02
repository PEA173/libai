import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { v4 as uuidv4 } from 'uuid';
import { aiChat } from '../api/ai';
import { useSettingsStore } from './useSettingsStore';

/* ================================================================
 *  全量梗库系统 - 状态管理（20大分类终极版）
 *  五大维度层级：内容载体层(7) · 文本表现层(6) · 创作技法层(3) · 文化来源层(3) · 意象美学层(1)
 *  支持多维标签：载体位置、来源属性、叙事功能
 * ================================================================ */

/* ---- 维度一：载体/位置 ---- */
export type TropeCarrier =
  | 'plot'        // 剧情载体：表现为特定桥段或情节走向
  | 'character'   // 人设载体：表现为角色性格或外貌特征
  | 'dialogue'    // 对话载体：局限在台词或旁白内
  | 'worldview'   // 世界观载体：属于设定层面的趣味
  | 'format'      // 排版载体：通过排版、标点符号传递
  | 'action'      // 动作载体：身体反应、神态描写
  | 'style'       // 文风载体：句式、修辞、文体模仿
  | 'visual';     // 视觉载体：画面感、构图、环境意象

/* ---- 维度二：来源/属性 ---- */
export type TropeSource =
  | 'trending'    // 网络热梗：主流互联网流行语
  | 'classic'     // 经典网文：行业内部套路与黑话
  | 'media'       // 影视动漫：来源于特定IP
  | 'academic'    // 历史/学术：来源于现实历史、科学定律
  | 'niche';      // 圈层梗：来源于亚文化社群

/* ---- 维度三：叙事功能 ---- */
export type TropeFunction =
  | 'light'       // 轻量彩蛋：不影响剧情，随时可删
  | 'mood'        // 基调支撑：微调当前场景氛围
  | 'framework';  // 框架伏笔：关联主线，需长期埋线

/* ---- 梗分类（20大分类）---- */
export type TropeCategory =
  // 第一维度：内容载体层（7个大类）
  | 'plot-progression'      // 1. 剧情演进梗
  | 'character-archetype'   // 2. 人设标签梗
  | 'relationship-dynamic'  // 3. 关系羁绊梗
  | 'worldbuilding-core'    // 4. 世界观底层梗
  | 'item-system'           // 5. 道具物件与金手指功能梗
  | 'social-career'         // 6. 阶层身份与社会职业梗
  | 'faction-org'           // 7. 势力与组织架构梗
  // 第二维度：文本表现层（6个大类）
  | 'dialogue-line'         // 8. 经典对话台词梗
  | 'format-typographic'    // 9. 符号与排版修辞梗
  | 'naming-pun'            // 10. 命名与谐音双关梗
  | 'physical-reaction'     // 11. 动作与生理反应描摹梗
  | 'metaphor-analogy'      // 12. 修辞比喻与拟物/拟人梗
  | 'stylistic-parody'      // 13. 文风文体模仿梗
  // 第三维度：创作技法层（3个大类）
  | 'genre-formula'         // 14. 流派/题材底层公式梗
  | 'pacing-structure'      // 15. 叙事结构与节奏掌控梗
  | 'meta-fourth-wall'      // 16. 元叙事与打破第四面墙梗
  // 第四维度：文化来源层（3个大类）
  | 'internet-meme'         // 17. 网络时代热梗
  | 'webnovel-heritage'     // 18. 网文历史名梗
  | 'acg-reference'         // 19. 影视动漫/ACG名梗
  // 第五维度：意象美学层（1个大类）
  | 'aesthetic-visual';     // 20. 视觉意象与美学名场面梗

/* ---- 五大维度层级 ---- */
export type NarrativeLayer =
  | 'content'     // 内容载体层：构成小说实体要素的梗（7类）
  | 'text'        // 文本表现层：文字与修辞细节的梗（6类）
  | 'technique'   // 创作技法层：编剧、逻辑与节奏调控的梗（3类）
  | 'culture'     // 文化来源层：梗的历史起源与文化脉络（3类）
  | 'aesthetic';  // 意象美学层：画面感与审美格调的梗（1类）

export interface NarrativeLayerInfo {
  key: NarrativeLayer;
  name: string;
  description: string;
  categories: TropeCategory[];
}

export const NARRATIVE_LAYERS: NarrativeLayerInfo[] = [
  {
    key: 'content',
    name: '内容载体层',
    description: '构成小说实体要素的梗 — 梗发生在小说的哪个实体元素上',
    categories: ['plot-progression', 'character-archetype', 'relationship-dynamic', 'worldbuilding-core', 'item-system', 'social-career', 'faction-org'],
  },
  {
    key: 'text',
    name: '文本表现层',
    description: '文字与修辞细节的梗 — 文字表现形式、词汇和语法格式上的梗',
    categories: ['dialogue-line', 'format-typographic', 'naming-pun', 'physical-reaction', 'metaphor-analogy', 'stylistic-parody'],
  },
  {
    key: 'technique',
    name: '创作技法层',
    description: '编剧、逻辑与节奏调控的梗 — 作者在创作管理、结构、叙事视角和逻辑博弈上的梗',
    categories: ['genre-formula', 'pacing-structure', 'meta-fourth-wall'],
  },
  {
    key: 'culture',
    name: '文化来源层',
    description: '梗的历史起源与文化脉络 — 梗的文化背景、社会来源和次元分类',
    categories: ['internet-meme', 'webnovel-heritage', 'acg-reference'],
  },
  {
    key: 'aesthetic',
    name: '意象美学层',
    description: '画面感与审美格调的梗 — 画面感、构图和美学偏好',
    categories: ['aesthetic-visual'],
  },
];

/* ---- 多维标签元数据 ---- */
export const CARRIER_INFO: Record<TropeCarrier, { label: string; description: string }> = {
  plot:      { label: '剧情', description: '表现为特定桥段或情节走向' },
  character: { label: '人设', description: '表现为角色性格、外貌特征或互动' },
  dialogue:  { label: '对话', description: '局限在台词、旁白或括号符号内' },
  worldview: { label: '世界观', description: '属于设定层面的趣味' },
  format:    { label: '排版', description: '通过排版、标点符号传递' },
  action:    { label: '动作', description: '身体反应、神态、生理本能描写' },
  style:     { label: '文风', description: '句式、修辞、文体模仿' },
  visual:    { label: '视觉', description: '画面感、构图、环境意象' },
};

export const SOURCE_INFO: Record<TropeSource, { label: string; description: string; lifespan: string }> = {
  trending: { label: '网络热梗', description: '来源于主流中文互联网流行语', lifespan: '时效性强' },
  classic:  { label: '经典网文', description: '行业内部积累的套路与黑话', lifespan: '生命力长' },
  media:    { label: '影视动漫', description: '来源于特定IP或经典作品', lifespan: '视IP热度' },
  academic: { label: '历史/学术', description: '来源于现实历史、科学定律、行业术语', lifespan: '长期有效' },
  niche:    { label: '圈层梗', description: '来源于特定亚文化社群', lifespan: '圈层内有效' },
};

export const FUNCTION_INFO: Record<TropeFunction, { label: string; description: string; color: string }> = {
  light:     { label: '轻量彩蛋', description: '不影响剧情，随时可以替换或删除', color: 'var(--ds-success)' },
  mood:      { label: '基调支撑', description: '影响当前场景氛围，谨慎删除', color: 'var(--ds-warning)' },
  framework: { label: '框架伏笔', description: '关联主线，需跨章节回收提醒', color: 'var(--ds-error)' },
};

/* ---- 20大分类完整元数据 ---- */
export const TROPE_CATEGORIES: {
  key: TropeCategory;
  label: string;
  shortLabel: string;
  icon: string;
  color: string;
  layer: NarrativeLayer;
  carrier: TropeCarrier;
  source: TropeSource;
  description: string;
  extractionHint: string;
}[] = [
  // ===== 第一维度：内容载体层（7个大类）=====
  {
    key: 'plot-progression',
    label: '剧情演进梗',
    shortLabel: '剧情',
    icon: '📖',
    color: 'var(--ds-primary)',
    layer: 'content',
    carrier: 'plot',
    source: 'classic',
    description: '具有高度程式化、能够推动故事走向或制造局部冲突的经典情节片段',
    extractionHint: '包含完整的"起因-发展-冲突-解决"情节链条',
  },
  {
    key: 'character-archetype',
    label: '人设标签梗',
    shortLabel: '人设',
    icon: '👤',
    color: 'var(--ds-accent)',
    layer: 'content',
    carrier: 'character',
    source: 'classic',
    description: '角色个体的标志性性格、行为习惯、身份伪装或反差属性',
    extractionHint: '绑定在特定角色上的高频行为特征、心理描写或旁白定性词',
  },
  {
    key: 'relationship-dynamic',
    label: '关系羁绊梗',
    shortLabel: '关系',
    icon: '💕',
    color: 'var(--ds-error)',
    layer: 'content',
    carrier: 'character',
    source: 'classic',
    description: '两人或多人之间，因性格、立场的碰撞而产生的经典互动套路或CP关系模式',
    extractionHint: '多人对话与互动中，一方行为高概率触发另一方特定反馈的循环模式',
  },
  {
    key: 'worldbuilding-core',
    label: '世界观底层梗',
    shortLabel: '世界观',
    icon: '🌍',
    color: 'var(--ds-warning)',
    layer: 'content',
    carrier: 'worldview',
    source: 'classic',
    description: '幻想世界的底层逻辑、力量法则或社会规则被解构后产生的奇特趣味',
    extractionHint: '设定说明书、宗门律法、历史背景介绍中，现代常识与幻想力量体系的碰撞',
  },
  {
    key: 'item-system',
    label: '道具物件与金手指功能梗',
    shortLabel: '道具/金手指',
    icon: '⚔️',
    color: 'var(--ds-primary)',
    layer: 'content',
    carrier: 'worldview',
    source: 'classic',
    description: '针对特定装备、特殊能力或主角携带的"系统"功能进行的无厘头、因果律设定',
    extractionHint: '技能面板、系统提示音、装备属性说明文字',
  },
  {
    key: 'social-career',
    label: '阶层身份与社会职业梗',
    shortLabel: '社会职业',
    icon: '💼',
    color: 'var(--ds-warning)',
    layer: 'content',
    carrier: 'character',
    source: 'trending',
    description: '对现代职场身份、社会阶层关系在小说设定中的投射、自嘲与恶搞',
    extractionHint: '涉及角色社会分工、劳资关系、日常劳作的特定用语',
  },
  {
    key: 'faction-org',
    label: '势力与组织架构梗',
    shortLabel: '势力组织',
    icon: '🏛️',
    color: 'var(--ds-accent)',
    layer: 'content',
    carrier: 'worldview',
    source: 'classic',
    description: '故事中的宗门、国家或反派组织的运作模式、名字、选拔机制呈现出高度雷同的滑稽感',
    extractionHint: '组织名称、职位头衔、晋升体制的描写',
  },

  // ===== 第二维度：文本表现层（6个大类）=====
  {
    key: 'dialogue-line',
    label: '经典对话台词梗',
    shortLabel: '台词',
    icon: '💬',
    color: 'var(--ds-success)',
    layer: 'text',
    carrier: 'dialogue',
    source: 'classic',
    description: '具有极强情绪渲染力、常作为转折点或爽点标志的标志性句式、Flag台词',
    extractionHint: '纯台词（""内文本），通常语气词、感叹号密集，或具有高度格式化句式',
  },
  {
    key: 'format-typographic',
    label: '符号与排版修辞梗',
    shortLabel: '排版',
    icon: '📝',
    color: 'var(--ds-success)',
    layer: 'text',
    carrier: 'format',
    source: 'trending',
    description: '依赖括弧、特定符号、删除线或标点符号的特殊堆叠，传递非言语性吐槽',
    extractionHint: '正则匹配括号对（）、删除线~~、中括号[]等非正文符号',
  },
  {
    key: 'naming-pun',
    label: '命名与谐音双关梗',
    shortLabel: '命名',
    icon: '🎭',
    color: 'var(--ds-accent)',
    layer: 'text',
    carrier: 'format',
    source: 'trending',
    description: '名字、功法或地名本身通过谐音、双关或历史/流行文化置换，充当细节笑料',
    extractionHint: '专有名词的声母韵母谐音分析、中外名字混搭',
  },
  {
    key: 'physical-reaction',
    label: '动作与生理反应描摹梗',
    shortLabel: '动作反应',
    icon: '🏃',
    color: 'var(--ds-warning)',
    layer: 'text',
    carrier: 'action',
    source: 'classic',
    description: '网文写作中极度高频、套路化，甚至违背生理常识的动作、神态与身体本能描写',
    extractionHint: '涉及身体部位（嘴角、瞳孔、膝盖、虎躯、呼吸）的机械重复性动作描写',
  },
  {
    key: 'metaphor-analogy',
    label: '修辞比喻与拟物/拟人梗',
    shortLabel: '比喻',
    icon: '🦊',
    color: 'var(--ds-warning)',
    layer: 'text',
    carrier: 'style',
    source: 'trending',
    description: '将角色通过夸张修辞比作特定物品、动物或概念，用以概括某种处境或状态',
    extractionHint: '比喻句（像……一样）、名词代指',
  },
  {
    key: 'stylistic-parody',
    label: '文风文体模仿梗',
    shortLabel: '文风',
    icon: '✒️',
    color: 'var(--ds-error)',
    layer: 'text',
    carrier: 'style',
    source: 'media',
    description: '全篇或局部段落刻意模仿特定的文学风格、翻译格调或网络经典句式',
    extractionHint: '句式长度、特定虚词的高频使用、特定的标点和修辞习惯',
  },

  // ===== 第三维度：创作技法层（3个大类）=====
  {
    key: 'genre-formula',
    label: '流派/题材底层公式梗',
    shortLabel: '流派公式',
    icon: '🧬',
    color: 'var(--ds-primary)',
    layer: 'technique',
    carrier: 'plot',
    source: 'classic',
    description: '决定整部小说核心走向、卖点与目标受众情绪弧线的经典商业流派核心套路',
    extractionHint: '卷纲或大纲级别的核心冲突模型、高潮配置',
  },
  {
    key: 'pacing-structure',
    label: '叙事结构与节奏掌控梗',
    shortLabel: '节奏结构',
    icon: '🏗️',
    color: 'var(--ds-warning)',
    layer: 'technique',
    carrier: 'plot',
    source: 'classic',
    description: '关于创作行为本身、更新节奏、读者期待管理的套路或吐槽',
    extractionHint: '章节结尾的悬念设计（钩子）、作者有话说（作话）、特定断章处的文本',
  },
  {
    key: 'meta-fourth-wall',
    label: '元叙事与打破第四面墙梗',
    shortLabel: '元叙事',
    icon: '🎬',
    color: 'var(--ds-accent)',
    layer: 'technique',
    carrier: 'dialogue',
    source: 'media',
    description: '角色或旁白展现出对自身虚构属性、主角光环、剧本逻辑的调侃与自省',
    extractionHint: '角色直接提及"作者"、"读者"、"剧本"、"主线任务"、"外挂"',
  },

  // ===== 第四维度：文化来源层（3个大类）=====
  {
    key: 'internet-meme',
    label: '网络时代热梗',
    shortLabel: '网络热梗',
    icon: '🔥',
    color: 'var(--ds-error)',
    layer: 'culture',
    carrier: 'dialogue',
    source: 'trending',
    description: '诞生于泛大众互联网、具有强时效性与社会传播度的热词和段子',
    extractionHint: '实时同步当下网络热搜词库、流行短视频配乐或台词文本',
  },
  {
    key: 'webnovel-heritage',
    label: '网文历史名梗',
    shortLabel: '网文名梗',
    icon: '📚',
    color: 'var(--ds-primary)',
    layer: 'culture',
    carrier: 'dialogue',
    source: 'classic',
    description: '伴随网文发展史沉淀下来的经典桥段、金句或名作典故，是网文老读者的暗号',
    extractionHint: '针对经典网文作品标志性段落的微调或直接致敬',
  },
  {
    key: 'acg-reference',
    label: '影视动漫/ACG名梗',
    shortLabel: 'ACG梗',
    icon: '🎥',
    color: 'var(--ds-accent)',
    layer: 'culture',
    carrier: 'dialogue',
    source: 'media',
    description: '来源于国内外动漫、游戏、特摄、经典电视剧中的标志性画面、台词或名场面',
    extractionHint: '特定二次元黑话、ACG名台词翻译格式',
  },

  // ===== 第五维度：意象美学层（1个大类）=====
  {
    key: 'aesthetic-visual',
    label: '视觉意象与美学名场面梗',
    shortLabel: '视觉美学',
    icon: '🎨',
    color: 'var(--ds-accent)',
    layer: 'aesthetic',
    carrier: 'visual',
    source: 'media',
    description: '具有强烈画面感、氛围感或特定美学倾向的经典场景构图与环境描写',
    extractionHint: '密集的色彩描写、环境意象（雨、雪、残阳、废墟）、特定人物姿态',
  },
];

/* ---- 梗类型（长线/短线）---- */
export type TropeType = 'long' | 'short';

/* ---- 梗条目 ---- */
export interface Trope {
  id: string;
  name: string;
  description: string;
  category: TropeCategory;
  tropeType: TropeType;        // long=长线伏笔梗, short=短线彩蛋梗
  // 多维标签
  carrier: TropeCarrier;        // 维度一：载体/位置
  source: TropeSource;          // 维度二：来源/属性
  function: TropeFunction;      // 维度三：叙事功能
  // 原有字段
  tags: string[];
  notes: string;
  applicableScenes: string[];  // 适用场景标注
  isFavorite: boolean;         // 收藏
  isBuiltIn: boolean;          // 是否为内置梗（不可删除）
  usageCount: number;          // 使用次数
  sourceNote: string;           // 来源备注
  createdAt: string;
  updatedAt: string;
}

/* ---- 推荐结果 ---- */
export interface TropeRecommendation {
  trope: Trope;
  reason: string;  // AI推荐理由
  score: number;   // 匹配度 0-100
}

/* ---- 导入分析结果 ---- */
export interface ImportedTrope {
  tropeId?: string;           // 匹配到的已有梗ID
  name: string;               // 识别出的梗名称
  category: TropeCategory;    // 分类
  confidence: number;         // 置信度 0-100
  evidence: string;           // 证据文本片段
  lineNumber?: number;        // 所在行号
  context: string;            // 上下文
}

export interface ImportAnalysis {
  id: string;
  fileName: string;
  content: string;
  contentLength: number;
  tropes: ImportedTrope[];
  summary: string;            // AI分析总结
  stats: {
    totalTropes: number;
    byCategory: Record<TropeCategory, number>;
    byLayer: Record<NarrativeLayer, number>;
    byCarrier: Record<TropeCarrier, number>;
    byFunction: Record<TropeFunction, number>;
  };
  analyzedAt: string;
}

/* ---- Store 类型 ---- */
interface TropeStore {
  tropes: Trope[];
  recommendations: TropeRecommendation[];
  refreshCount: number;
  importAnalyses: ImportAnalysis[];
  isAnalyzing: boolean;

  // CRUD
  addTrope: (trope: Omit<Trope, 'id' | 'createdAt' | 'updatedAt' | 'usageCount' | 'isBuiltIn'>) => void;
  updateTrope: (id: string, updates: Partial<Trope>) => void;
  deleteTrope: (id: string) => void;
  toggleFavorite: (id: string) => void;
  incrementUsage: (id: string) => void;

  // 查询（支持多维筛选）
  getByCategory: (category: TropeCategory) => Trope[];
  getByLayer: (layer: NarrativeLayer) => Trope[];
  getByCarrier: (carrier: TropeCarrier) => Trope[];
  getBySource: (source: TropeSource) => Trope[];
  getByFunction: (fn: TropeFunction) => Trope[];
  getFavorites: () => Trope[];
  search: (keyword: string) => Trope[];
  filter: (filters: {
    category?: TropeCategory | 'all';
    layer?: NarrativeLayer | 'all';
    carrier?: TropeCarrier | 'all';
    source?: TropeSource | 'all';
    function?: TropeFunction | 'all';
    tropeType?: TropeType | 'all';
    keyword?: string;
  }) => Trope[];

  // 推荐
  generateRecommendations: (context: {
    scene?: string;
    emotion?: string;
    characters?: string[];
    sceneType?: 'serious' | 'light' | 'transition';
  }) => void;
  refreshRecommendations: () => void;
  clearRecommendations: () => void;

  // 导入分析
  analyzeNovel: (fileName: string, content: string, options?: { useAI?: boolean; modelId?: string }) => Promise<ImportAnalysis>;
  deleteAnalysis: (id: string) => void;
  getAnalysisById: (id: string) => ImportAnalysis | undefined;
}

/* ================================================================
 *  内置梗数据（空 - 用户自定义）
 * ================================================================ */
const BUILT_IN_TROPES: Omit<Trope, 'id' | 'createdAt' | 'updatedAt' | 'usageCount' | 'isBuiltIn'>[] = [];

/* ================================================================
 *  梗识别关键词库（用于导入分析 - 适配20大分类）
 * ================================================================ */
export const TROPE_KEYWORDS: Record<string, { category: TropeCategory; patterns: RegExp[] }> = {
  // ===== 1. 剧情演进梗 =====
  '扮猪吃虎':   { category: 'plot-progression', patterns: [/扮猪吃虎|隐藏.*实力|低调.*高调|打脸/i] },
  '退婚之约':   { category: 'plot-progression', patterns: [/退婚|休书|三年之约|莫欺少年穷/i] },
  '金手指觉醒': { category: 'plot-progression', patterns: [/金手指|觉醒|突然.*力量|系统.*激活/i] },
  '拍卖会捡漏': { category: 'plot-progression', patterns: [/拍卖|捡漏|低价.*宝物|无人问津.*宝/i] },
  '秘境夺宝':   { category: 'plot-progression', patterns: [/秘境|夺宝|遗迹|古墓|传承之地/i] },
  '主角死遁':   { category: 'plot-progression', patterns: [/假死|死遁|金蝉脱壳|脱身/i] },
  '天降横财':   { category: 'plot-progression', patterns: [/意外获得|天降.*财|横财|稀有资源/i] },

  // ===== 2. 人设标签梗 =====
  '傲娇':       { category: 'character-archetype', patterns: [/傲娇|口是心非|嘴上.*心里|冷面.*温柔/i] },
  '病娇':       { category: 'character-archetype', patterns: [/病娇|病态.*喜欢|占有欲.*强|囚禁/i] },
  '腹黑':       { category: 'character-archetype', patterns: [/腹黑|笑面虎|算计|城府/i] },
  '废柴逆袭':   { category: 'character-archetype', patterns: [/废柴|废物|曾经的.*天才|跌落谷底/i] },
  '美强惨':     { category: 'character-archetype', patterns: [/美强惨|美丽.*强大.*悲惨|心疼/i] },
  '迪化脑补':   { category: 'character-archetype', patterns: [/脑补|误会.*强大|实际上.*普通|他们.*以为/i] },
  '稳健流':     { category: 'character-archetype', patterns: [/稳健|谨慎|九成八.*把握|留.*后手|苟道/i] },
  '社恐天才':   { category: 'character-archetype', patterns: [/社恐|社交恐惧.*天才|专业.*强.*不善/i] },

  // ===== 3. 关系羁绊梗 =====
  '追妻火葬场': { category: 'relationship-dynamic', patterns: [/追妻|火葬场|后悔|曾经.*爱答不理/i] },
  '相爱相杀':   { category: 'relationship-dynamic', patterns: [/相爱相杀|宿敌|立场对立.*欣赏/i] },
  '欢喜冤家':   { category: 'relationship-dynamic', patterns: [/欢喜冤家|互怼|斗嘴.*默契/i] },
  '修罗场':     { category: 'relationship-dynamic', patterns: [/修罗场|被迫营业|醋意|争风吃醋/i] },
  '双向暗恋':   { category: 'relationship-dynamic', patterns: [/双向暗恋|互相喜欢.*不说|暗恋.*对方也/i] },
  '血脉压制':   { category: 'relationship-dynamic', patterns: [/血脉压制|一秒变怂|威风.*怂/i] },

  // ===== 4. 世界观底层梗 =====
  '灵气复苏':   { category: 'worldbuilding-core', patterns: [/灵气复苏|天地.*变化|可以.*修炼/i] },
  '赛博修仙':   { category: 'worldbuilding-core', patterns: [/赛博.*修仙|修仙.*科技|灵力.*芯片/i] },
  '等级体系':   { category: 'worldbuilding-core', patterns: [/等级|境界|突破.*层|炼气|筑基/i] },
  '万族林立':   { category: 'worldbuilding-core', patterns: [/万族|种族|势力.*林立|百族/i] },
  '末世废土':   { category: 'worldbuilding-core', patterns: [/末世|废土|资源匮乏|幸存者/i] },

  // ===== 5. 道具物件与金手指功能梗 =====
  '系统':       { category: 'item-system', patterns: [/系统.*激活|宿主|任务完成|奖励|系统.*提示/i] },
  '随身老爷爷': { category: 'item-system', patterns: [/戒指.*声音|体内.*声音|前辈.*指导|老夫/i] },
  '神秘戒指':   { category: 'item-system', patterns: [/神秘.*戒指|空间戒指|储物.*戒/i] },
  '降智光环':   { category: 'item-system', patterns: [/降智|光环.*弱智|敌人.*变蠢/i] },
  '无敌领域':   { category: 'item-system', patterns: [/领域|无敌.*范围|安全区/i] },

  // ===== 6. 阶层身份与社会职业梗 =====
  '打工人':     { category: 'social-career', patterns: [/打工人|搬砖|牛马|社畜|996|007/i] },
  '霸总':       { category: 'social-career', patterns: [/霸总|总裁|少爷好久没这么笑过|万能管家/i] },
  '资本家':     { category: 'social-career', patterns: [/资本家|黑心.*老板|剥削|加班/i] },

  // ===== 7. 势力与组织架构梗 =====
  '新手村宗门': { category: 'faction-org', patterns: [/新手村|必灭.*宗门|外门.*弟子.*被欺负/i] },
  '反派组织':   { category: 'faction-org', patterns: [/黑暗组织|全员内鬼|反派.*开会|地下室/i] },
  '霍格沃茨':   { category: 'faction-org', patterns: [/霍格沃茨|分院|驻京办/i] },

  // ===== 8. 经典对话台词梗 =====
  '恐怖如斯':   { category: 'dialogue-line', patterns: [/恐怖如斯|此子.*不可留|竟然.*强/i] },
  '霸气宣言':   { category: 'dialogue-line', patterns: [/我.*无敌|还有谁|一起上.*我赶时间/i] },
  '桀桀桀':     { category: 'dialogue-line', patterns: [/桀桀桀|冷笑|嘿嘿嘿|哈哈哈.*阴/i] },
  'Flag台词':   { category: 'dialogue-line', patterns: [/打完.*回家.*结婚|我一定.*回来|等我.*就/i] },
  '反派洗白':   { category: 'dialogue-line', patterns: [/反派.*理由|你不懂|我也有.*苦衷/i] },
  '懂的都懂':   { category: 'dialogue-line', patterns: [/懂的都懂|细品|自行体会/i] },

  // ===== 9. 符号与排版修辞梗 =====
  '括号吐槽':   { category: 'format-typographic', patterns: [/\（[^）]+\）|大雾|手动滑稽/i] },
  '删除线':     { category: 'format-typographic', patterns: [/~~|划掉|删除/i] },
  '意图显化':   { category: 'format-typographic', patterns: [/\(震声\)|\(即答\)|此处应有/i] },
  '连续标点':   { category: 'format-typographic', patterns: [/！？！？|\?\?\?!|……{3,}/i] },

  // ===== 10. 命名与谐音双关梗 =====
  '谐音梗':     { category: 'naming-pun', patterns: [/谐音|张三.*法外|梅川|龙傲天|赵日天|苟富贵/i] },
  '地名致敬':   { category: 'naming-pun', patterns: [/帝丹|霍格沃茨.*驻|分校/i] },
  '功法恶搞':   { category: 'naming-pun', patterns: [/含笑半步颠|物理超度|板砖/i] },

  // ===== 11. 动作与生理反应描摹梗 =====
  '倒吸凉气':   { category: 'physical-reaction', patterns: [/倒吸.*凉气|倒吸一口/i] },
  '邪魅一笑':   { category: 'physical-reaction', patterns: [/邪魅.*笑|嘴角.*上扬|勾唇/i] },
  '嘴角抽搐':   { category: 'physical-reaction', patterns: [/嘴角.*抽搐|眼角.*抽搐/i] },
  '虎躯一震':   { category: 'physical-reaction', patterns: [/虎躯.*震|娇躯.*颤|浑身.*一震/i] },
  '瞳孔地震':   { category: 'physical-reaction', patterns: [/瞳孔.*地震|瞳孔.*收缩|瞳孔.*放大/i] },
  '膝盖一软':   { category: 'physical-reaction', patterns: [/膝盖.*软|双腿.*发软|腿软/i] },

  // ===== 12. 修辞比喻与拟物/拟人梗 =====
  '单身狗':     { category: 'metaphor-analogy', patterns: [/单身狗|柠檬精|工具人|炮灰|经验包/i] },
  '工具人':     { category: 'metaphor-analogy', patterns: [/工具人|棋子|垫脚石/i] },
  '柠檬精':     { category: 'metaphor-analogy', patterns: [/柠檬精|酸了|吃醋/i] },

  // ===== 13. 文风文体模仿梗 =====
  '鲁迅体':     { category: 'stylistic-parody', patterns: [/我家门前|两棵树|一棵是.*另一棵也是/i] },
  '翻译腔':     { category: 'stylistic-parody', patterns: [/哦.*上帝|瞧瞧|我的老伙计|该死/i] },
  '甄嬛体':     { category: 'stylistic-parody', patterns: [/本宫|臣妾|极好|真真是|不负恩泽/i] },
  '王家卫风格': { category: 'stylistic-parody', patterns: [/\d{4}.*\d{1,2}.*\d{1,2}.*[分秒]/] },

  // ===== 14. 流派/题材底层公式梗 =====
  '马甲文':     { category: 'genre-formula', patterns: [/马甲|掉马|隐藏身份|真实身份.*揭露/i] },
  '万人迷':     { category: 'genre-formula', patterns: [/万人迷|全员.*箭头|所有人都.*喜欢/i] },
  '真假千金':   { category: 'genre-formula', patterns: [/真假千金|抱错|血统|认亲/i] },
  '无敌流':     { category: 'genre-formula', patterns: [/无敌流|开局.*无敌|装逼/i] },
  '幕后黑手':   { category: 'genre-formula', patterns: [/幕后|操控|马甲.*身份|终极Boss/i] },

  // ===== 15. 叙事结构与节奏掌控梗 =====
  '黄金三章':   { category: 'pacing-structure', patterns: [/黄金三章|开头.*快速|开局.*冲突/i] },
  '断章狗':     { category: 'pacing-structure', patterns: [/断章|戛然而止|未完待续|下章.*分解/i] },
  '卡文':       { category: 'pacing-structure', patterns: [/卡文|写不出来|更新.*鸽|停更/i] },
  '换地图':     { category: 'pacing-structure', patterns: [/换地图|飞升|迁移.*世界|新区域/i] },
  '时间循环':   { category: 'pacing-structure', patterns: [/时间循环|读档|重来|循环/i] },

  // ===== 16. 元叙事与打破第四面墙梗 =====
  '元叙事':     { category: 'meta-fourth-wall', patterns: [/按照.*套路|系统.*差评|打破第四面墙|旁白.*表示/i] },
  '主角光环':   { category: 'meta-fourth-wall', patterns: [/主角光环|我是主角|死不了|剧本/i] },
  '作者吐槽':   { category: 'meta-fourth-wall', patterns: [/作者|读者|导演.*剧本|说好的/i] },

  // ===== 17. 网络时代热梗 =====
  '凡尔赛':     { category: 'internet-meme', patterns: [/凡尔赛|不是.*炫耀|真的.*不是/i] },
  '破防':       { category: 'internet-meme', patterns: [/破防|绷不住|蚌埠住/i] },
  '绝绝子':     { category: 'internet-meme', patterns: [/绝绝子|太绝了/i] },
  '尊嘟假嘟':   { category: 'internet-meme', patterns: [/尊嘟|真的假的|不敢相信/i] },
  '疯狂星期四': { category: 'internet-meme', patterns: [/疯狂星期四|V我50|肯德基/i] },
  '命运齿轮':   { category: 'internet-meme', patterns: [/命运的齿轮|齿轮.*转动|一切.*开始/i] },

  // ===== 18. 网文历史名梗 =====
  '恐怖如斯经典': { category: 'webnovel-heritage', patterns: [/恐怖如斯|此子.*不可留/i] },
  '赞美愚者':   { category: 'webnovel-heritage', patterns: [/赞美愚者|诡秘之主|愚者/i] },
  '顺为凡逆则仙': { category: 'webnovel-heritage', patterns: [/顺为凡|逆则仙|遮天/i] },
  '莫欺少年穷': { category: 'webnovel-heritage', patterns: [/莫欺少年穷|三十年河东|三十年河西/i] },

  // ===== 19. 影视动漫/ACG名梗 =====
  'JOJO立':     { category: 'acg-reference', patterns: [/JOJO|替身|欧拉欧拉|木大木大/i] },
  '前方高能':   { category: 'acg-reference', patterns: [/前方高能|高能预警|注意/i] },
  '错的不是我': { category: 'acg-reference', patterns: [/错的不是我|而是世界|错的不是/i] },
  '男人变态':   { category: 'acg-reference', patterns: [/男人变态|有什么错/i] },
  '我命由我':   { category: 'acg-reference', patterns: [/我命由我不由天|逆天改命|哪吒/i] },
  '我要打十个': { category: 'acg-reference', patterns: [/我要打十个|叶问|一个打十个/i] },

  // ===== 20. 视觉意象与美学名场面梗 =====
  '战损美学':   { category: 'aesthetic-visual', patterns: [/战损|带伤.*战斗|破碎感|伤痕累累.*美/i] },
  '白月光':     { category: 'aesthetic-visual', patterns: [/白月光|初见|月光.*下|白衣/i] },
  '雨中痛哭':   { category: 'aesthetic-visual', patterns: [/雨中.*哭|暴雨.*泪|大雨.*跪/i] },
  '废土背影':   { category: 'aesthetic-visual', patterns: [/废土|孤独.*背影|夕阳.*独/i] },
  '伞下回眸':   { category: 'aesthetic-visual', patterns: [/伞下|回眸|转身.*微笑/i] },
};

/* ================================================================
 *  Store 实现
 * ================================================================ */

function initBuiltInTropes(): Trope[] {
  const now = new Date().toISOString();
  return BUILT_IN_TROPES.map((t) => ({
    ...t,
    id: uuidv4(),
    usageCount: 0,
    isBuiltIn: true,
    createdAt: now,
    updatedAt: now,
  }));
}

/* ---- 分析小说文本中的梗 ---- */
/** 校验分类是否合法 */
function isValidCategory(cat: any): cat is TropeCategory {
  const valid: string[] = [
    'plot-progression', 'character-archetype', 'dialogue-line',
    'worldview-setting', 'stylistic-parody', 'meta-fourth-wall',
    'narrative-hook', 'emotional-beat', 'power-fantasy',
    'romance-trope', 'mystery-suspense', 'comedy-gag',
    'training-montage', 'tournament-arc', 'betrayal-revenge',
    'identity-reveal', 'sacrifice-rescue', 'prophecy-destiny',
    'social-dynamics', 'breaking-rules',
  ];
  return valid.includes(cat);
}

function analyzeTextForTropes(content: string): ImportedTrope[] {
  const lines = content.split('\n');
  const foundTropes: ImportedTrope[] = [];
  const foundSet = new Set<string>();

  Object.entries(TROPE_KEYWORDS).forEach(([tropeName, { category, patterns }]) => {
    lines.forEach((line, index) => {
      patterns.forEach((pattern) => {
        if (pattern.test(line) && !foundSet.has(`${tropeName}-${index}`)) {
          foundSet.add(`${tropeName}-${index}`);
          foundTropes.push({
            name: tropeName,
            category,
            confidence: Math.floor(Math.random() * 20) + 70,
            evidence: line.trim().slice(0, 100),
            lineNumber: index + 1,
            context: lines.slice(Math.max(0, index - 2), index + 3).join('\n'),
          });
        }
      });
    });
  });

  return foundTropes;
}

export const useTropeStore = create<TropeStore>()(
  persist(
    (set, get) => ({
      tropes: initBuiltInTropes(),
      recommendations: [],
      refreshCount: 0,
      importAnalyses: [],
      isAnalyzing: false,

      /* ---- CRUD ---- */
      addTrope: (tropeData) => {
        const now = new Date().toISOString();
        const trope: Trope = {
          ...tropeData,
          id: uuidv4(),
          usageCount: 0,
          isBuiltIn: false,
          createdAt: now,
          updatedAt: now,
        };
        set((s) => ({ tropes: [trope, ...s.tropes] }));
      },

      updateTrope: (id, updates) => {
        set((s) => ({
          tropes: s.tropes.map((t) =>
            t.id === id ? { ...t, ...updates, updatedAt: new Date().toISOString() } : t
          ),
        }));
      },

      deleteTrope: (id) => {
        const trope = get().tropes.find((t) => t.id === id);
        if (trope?.isBuiltIn) return;
        set((s) => ({ tropes: s.tropes.filter((t) => t.id !== id) }));
      },

      toggleFavorite: (id) => {
        set((s) => ({
          tropes: s.tropes.map((t) =>
            t.id === id ? { ...t, isFavorite: !t.isFavorite, updatedAt: new Date().toISOString() } : t
          ),
        }));
      },

      incrementUsage: (id) => {
        set((s) => ({
          tropes: s.tropes.map((t) =>
            t.id === id ? { ...t, usageCount: t.usageCount + 1 } : t
          ),
        }));
      },

      /* ---- 查询 ---- */
      getByCategory: (category) => get().tropes.filter((t) => t.category === category),
      getByLayer: (layer) => {
        const layerInfo = NARRATIVE_LAYERS.find((l) => l.key === layer);
        if (!layerInfo) return [];
        return get().tropes.filter((t) => layerInfo.categories.includes(t.category));
      },
      getByCarrier: (carrier) => get().tropes.filter((t) => t.carrier === carrier),
      getBySource: (source) => get().tropes.filter((t) => t.source === source),
      getByFunction: (fn) => get().tropes.filter((t) => t.function === fn),
      getFavorites: () => get().tropes.filter((t) => t.isFavorite),
      search: (keyword) => {
        const kw = keyword.toLowerCase();
        return get().tropes.filter(
          (t) =>
            t.name.toLowerCase().includes(kw) ||
            t.description.toLowerCase().includes(kw) ||
            t.tags.some((tag) => tag.toLowerCase().includes(kw))
        );
      },
      filter: (filters) => {
        let result = [...get().tropes];

        if (filters.keyword?.trim()) {
          const kw = filters.keyword.toLowerCase();
          result = result.filter(
            (t) =>
              t.name.toLowerCase().includes(kw) ||
              t.description.toLowerCase().includes(kw) ||
              t.tags.some((tag) => tag.toLowerCase().includes(kw))
          );
        }

        if (filters.category && filters.category !== 'all') {
          result = result.filter((t) => t.category === filters.category);
        }

        if (filters.layer && filters.layer !== 'all') {
          const layerInfo = NARRATIVE_LAYERS.find((l) => l.key === filters.layer);
          if (layerInfo) {
            result = result.filter((t) => layerInfo.categories.includes(t.category));
          }
        }

        if (filters.carrier && filters.carrier !== 'all') {
          result = result.filter((t) => t.carrier === filters.carrier);
        }

        if (filters.source && filters.source !== 'all') {
          result = result.filter((t) => t.source === filters.source);
        }

        if (filters.function && filters.function !== 'all') {
          result = result.filter((t) => t.function === filters.function);
        }

        if (filters.tropeType && filters.tropeType !== 'all') {
          result = result.filter((t) => t.tropeType === filters.tropeType);
        }

        return result;
      },

      /* ---- AI推荐 ---- */
      generateRecommendations: (context) => {
        const { tropes } = get();
        const sceneType = context.sceneType || 'transition';

        const scored = tropes.map((trope) => {
          let score = Math.floor(Math.random() * 30) + 40;

          if (sceneType === 'serious') {
            if (trope.function === 'light' || trope.source === 'trending') {
              score -= 30;
            }
            if (trope.source === 'classic' || trope.source === 'academic') {
              score += 20;
            }
          } else if (sceneType === 'light') {
            if (trope.function === 'light') {
              score += 25;
            }
            if (trope.carrier === 'format' || trope.carrier === 'action') {
              score += 15;
            }
          }

          if (context.scene) {
            const sceneMatch = trope.applicableScenes.some((s) =>
              s.includes(context.scene!) || context.scene!.includes(s)
            );
            if (sceneMatch) score += 25;
          }
          if (context.emotion) {
            const emotionMatch = trope.tags.some((tag) =>
              tag.includes(context.emotion!) || context.emotion!.includes(tag)
            );
            if (emotionMatch) score += 15;
          }

          if (trope.isFavorite) score += 5;

          let reason = `适用于「${trope.applicableScenes[0] || '通用'}」场景`;
          if (trope.source === 'trending') reason += ' · 时效性强';
          if (trope.function === 'light') reason += ' · 随时可删';
          if (trope.function === 'framework') reason += ' · 长线伏笔';

          return { trope, reason, score: Math.min(score, 99) };
        });

        scored.sort((a, b) => b.score - a.score);
        set({
          recommendations: scored.slice(0, 3),
          refreshCount: 0,
        });
      },

      refreshRecommendations: () => {
        const { tropes, refreshCount } = get();
        if (refreshCount >= 3) return;

        const existingIds = new Set(get().recommendations.map((r) => r.trope.id));
        const remaining = tropes.filter((t) => !existingIds.has(t.id));
        const shuffled = remaining.sort(() => Math.random() - 0.5);
        const newRecs = shuffled.slice(0, 3).map((trope) => ({
          trope,
          reason: trope.applicableScenes[0]
            ? `适用于「${trope.applicableScenes[0]}」场景`
            : `标签：${trope.tags[0] || '通用'}`,
          score: Math.floor(Math.random() * 20) + 70,
        }));

        set({
          recommendations: newRecs,
          refreshCount: refreshCount + 1,
        });
      },

      clearRecommendations: () => {
        set({ recommendations: [], refreshCount: 0 });
      },

      /* ---- 导入分析 ---- */
      analyzeNovel: async (fileName, content, options?: { useAI?: boolean; modelId?: string }) => {
        set({ isAnalyzing: true });

        const useAI = options?.useAI ?? true;
        let foundTropes: ImportedTrope[] = [];
        let summary = '';

        if (useAI) {
          // ---- AI 模型分析 ----
          try {
            // 如果指定了 modelId，临时切换模型
            const settingsStore = useSettingsStore.getState();
            const prevModelId = settingsStore.currentModelId;
            if (options?.modelId && options.modelId !== prevModelId) {
              settingsStore.setCurrentModel(options.modelId);
            }

            // 分块发送给AI（每次最多8000字）
            const CHUNK_SIZE = 8000;
            const chunks: string[] = [];
            for (let i = 0; i < content.length; i += CHUNK_SIZE) {
              chunks.push(content.slice(i, i + CHUNK_SIZE));
            }

            const allResults: ImportedTrope[] = [];

            for (let i = 0; i < chunks.length; i++) {
              const chunk = chunks[i];
              const prompt = `你是一个资深的网文梗解构编辑。请阅读以下小说片段，识别其中存在的经典"剧情套路(Trope)"、"人设梗"或"人物互动模式梗"。

【输入文本】（第${i + 1}/${chunks.length}段）：
${chunk}

【输出要求】：请直接以 JSON 数组格式输出，不要包含任何多余释义。每个元素包含：
- name: 梗的名称（如：退婚流、扮猪吃虎、打脸流、金手指觉醒、迪化脑补等）
- category: 分类（plot-progression/character-archetype/dialogue-line/worldview-setting/stylistic-parody/meta-fourth-wall 之一）
- confidence: 置信度 0-100
- evidence: 对应的原文证据（不超过80字）
- context: 上下文（前后几行，不超过150字）

【JSON Schema】:
[{"name":"梗名","category":"plot-progression","confidence":85,"evidence":"原文片段","context":"上下文"}]

只输出JSON数组，不要输出其他内容。`;

              const response = await aiChat([
                { role: 'user', content: prompt },
              ], { temperature: 0.3 });

              // 解析AI返回的JSON
              try {
                // 尝试提取JSON部分
                const jsonMatch = response.match(/\[[\s\S]*\]/);
                if (jsonMatch) {
                  const parsed = JSON.parse(jsonMatch[0]);
                  if (Array.isArray(parsed)) {
                    for (const item of parsed) {
                      allResults.push({
                        name: item.name || '未知梗',
                        category: isValidCategory(item.category) ? item.category : 'plot-progression',
                        confidence: Math.min(100, Math.max(0, Number(item.confidence) || 70)),
                        evidence: String(item.evidence || '').slice(0, 100),
                        context: String(item.context || '').slice(0, 200),
                      });
                    }
                  }
                }
              } catch (parseErr) {
                console.warn(`AI分析第${i + 1}段JSON解析失败:`, parseErr);
              }
            }

            foundTropes = allResults;

            // 生成AI摘要
            const summaryPrompt = `请用2-3句话总结以下小说片段的梗特征：识别到${foundTropes.length}个梗，包括：${[...new Set(foundTropes.map(t => t.name))].slice(0, 10).join('、')}${foundTropes.length > 10 ? '等' : ''}。`;
            try {
              summary = await aiChat([{ role: 'user', content: summaryPrompt }], { temperature: 0.5 });
            } catch {
              summary = `AI分析完成，从文本中识别出 ${foundTropes.length} 个梗。`;
            }

            // 恢复之前的模型选择
            if (options?.modelId && options.modelId !== prevModelId) {
              settingsStore.setCurrentModel(prevModelId);
            }
          } catch (aiError) {
            console.error('AI分析失败，回退到正则匹配:', aiError);
            // 回退到正则匹配
            foundTropes = analyzeTextForTropes(content);
            summary = `AI分析失败，已回退到规则匹配，识别出 ${foundTropes.length} 个梗。`;
          }
        } else {
          // ---- 纯正则匹配（原有逻辑）----
          await new Promise((resolve) => setTimeout(resolve, 500));
          foundTropes = analyzeTextForTropes(content);
          summary = `规则匹配完成，从文本中识别出 ${foundTropes.length} 个梗。`;
        }

        const byCategory = {} as Record<TropeCategory, number>;
        const byLayer = {} as Record<NarrativeLayer, number>;
        const byCarrier = {} as Record<TropeCarrier, number>;
        const byFunction = {} as Record<TropeFunction, number>;

        foundTropes.forEach((t) => {
          byCategory[t.category] = (byCategory[t.category] || 0) + 1;
          const layer = TROPE_CATEGORIES.find((c) => c.key === t.category)?.layer || 'culture';
          byLayer[layer] = (byLayer[layer] || 0) + 1;
          const carrier = TROPE_CATEGORIES.find((c) => c.key === t.category)?.carrier || 'dialogue';
          byCarrier[carrier] = (byCarrier[carrier] || 0) + 1;
          const fn = BUILT_IN_TROPES.find((bt) => bt.name === t.name)?.function || 'light';
          byFunction[fn] = (byFunction[fn] || 0) + 1;
        });

        const analysis: ImportAnalysis = {
          id: uuidv4(),
          fileName,
          content,
          contentLength: content.length,
          tropes: foundTropes,
          summary: summary || `分析完成，从文本中识别出 ${foundTropes.length} 个梗。`,
          stats: {
            totalTropes: foundTropes.length,
            byCategory,
            byLayer,
            byCarrier,
            byFunction,
          },
          analyzedAt: new Date().toISOString(),
        };

        set((s) => ({
          importAnalyses: [analysis, ...s.importAnalyses],
          isAnalyzing: false,
        }));

        return analysis;
      },

      deleteAnalysis: (id) => {
        set((s) => ({
          importAnalyses: s.importAnalyses.filter((a) => a.id !== id),
        }));
      },

      getAnalysisById: (id) => {
        return get().importAnalyses.find((a) => a.id === id);
      },
    }),
    {
      name: 'trope-storage-v4',  // 升级版本号，避免旧数据污染
    }
  )
);
