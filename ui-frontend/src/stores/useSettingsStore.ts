import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { getEffectiveReasoningOptions } from '../lib/reasoning';

/* ========================================
 * 主题三档（T-469 · 审计 D1-1 / D1-2）
 *
 * themeMode = 用户的**选择**（light / dark / system）；theme = 渲染用的**结果**（两档）。
 * 为什么拆成两个字段、而不是把 theme 本身改成三档：全仓 20+ 个消费方写的是
 * `theme === 'dark'`（App.tsx:37 的 antd algorithm、views/**、components/ai/**），
 * 其中 views/cover/**、views/ai-tools/**、components/ai/** 不在本单可改范围。
 * 让 theme 继续是「两档结果」，这些消费方在 system 模式下不改也依然正确。
 * 默认 system 与本体 theme-settings.ts:6-21 同口径。
 *
 * 同一份解析规则必须与 index.html 里的首帧内联脚本一致（那边是纯 JS，无法 import），
 * 两处都改才算改完——tests/…themeFirstPaint 会钉住这条一致性。
 * ======================================== */
export type ThemeMode = 'light' | 'dark' | 'system';
export type ResolvedTheme = 'light' | 'dark';
export type UiDensity = 'compact' | 'comfortable' | 'relaxed';

export const UI_DENSITY_DEFAULT: UiDensity = 'comfortable';
export const UI_DENSITY_SCALE: Record<UiDensity, number> = {
  compact: 0.92,
  comfortable: 1,
  relaxed: 1.08,
};

export function isUiDensity(value: unknown): value is UiDensity {
  return value === 'compact' || value === 'comfortable' || value === 'relaxed';
}

/** 默认跟随系统（本体口径）。 */
export const THEME_MODE_DEFAULT: ThemeMode = 'system';

/** 持久化键：index.html 首帧脚本按这个键读 localStorage。 */
export const SETTINGS_STORAGE_KEY = 'settings-storage-v9.3';

export function isThemeMode(value: unknown): value is ThemeMode {
  return value === 'light' || value === 'dark' || value === 'system';
}

/** 系统是否偏好深色；非浏览器环境（vitest 的 node 环境 / SSR）按浅色处理，不读 undefined。 */
export function systemPrefersDark(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches === true;
  } catch {
    return false;
  }
}

/** 纯函数：选择 + 系统偏好 => 渲染用的两档。显式 light/dark 不被系统覆盖。 */
export function resolveThemeMode(mode: ThemeMode, prefersDark: boolean): ResolvedTheme {
  return mode === 'system' ? (prefersDark ? 'dark' : 'light') : mode;
}

/** 标准化模型名称用于比较：去除特殊字符、转小写、去 :latest 后缀 */
function normalizeModelName(name: string): string {
  return (name || '').toLowerCase().replace(/:latest$/, '').replace(/[^a-z0-9]/g, '');
}

export interface CustomSlashCommand {
  key: string;
  label: string;
  desc: string;
  prompt: string;
}

/** 默认不预置写作指令：创作需求直接自然语言交给 Agent，用户可按需保存自己的复用模板 */
export const DEFAULT_CUSTOM_SLASH_COMMANDS: CustomSlashCommand[] = [];

export interface ModelConfig {
  id: string;
  name: string;
  provider: 'openai' | 'anthropic' | 'deepseek' | 'google' | 'custom' | 'zhipu' | 'ollama' | 'ollama-cloud' | 'openrouter' | 'kimi' | 'doubao' | 'qianwen' | 'nvidia' | 'mimo' | 'meituan' | 'baichuan' | 'minimax' | 'local' | 'openai_compatible' | 'wenxin' | 'hunyuan' | 'spark' | 'stepfun' | '01-ai' | 'groq' | 'mistral' | 'cohere' | 'grok' | 'agnes';
  providerId?: string;
  providerName?: string;
  apiKey?: string;
  apiKeys?: Array<{
    keyId: string;
    key?: string;
    maskedKey?: string;
    label?: string;
    enabled?: boolean;
    keep?: boolean;
    delete?: boolean;
  }>;
  baseUrl?: string;
  model: string;
  maxTokens: number;
  temperature: number;
  topP?: number;
  frequencyPenalty?: number;
  presencePenalty?: number;
  isDefault?: boolean;
  /** 是否启用（OpenCode 模式：未开启的模型在对话框下拉中隐藏，默认 true） */
  enabled?: boolean;
  /**
   * 模型能力标记：'chat'（对话）/ 'image'（生图）/ 'video'（生视频）/ 'embedding'（嵌入）
   * 'reasoning'（支持深度思考）在 model 的 reasoningEfforts 非空时视为具备。
   */
  capabilities?: string[];
  /** 上下文窗口（tokens），用于上下文预算与展示；留空时回退 maxTokens */
  contextWindow?: number;
  /** 深度思考可选的推理强度：low / medium / high / max；空数组 = 不展示强度选择 */
  reasoningEfforts?: string[];
  /** 默认推理强度（须在 reasoningEfforts 内）；留空 = 默认关闭 */
  defaultReasoningEffort?: string;
  /** 生图/生视频参数（仅 image/video 模型使用） */
  imageParams?: {
    guidanceScale?: number;   // CFG 引导强度，1~30，默认 7.5
    steps?: number;           // 推理步数，1~150，默认 20
    width?: number;           // 输出宽度，默认 1024
    height?: number;          // 输出高度，默认 1024
    seed?: number;            // 随机种子，留空则随机
    sampler?: string;         // 采样器：euler / ddim / dpm++ / lcm 等
    negativePrompt?: string;  // 反向提示词
  };
  videoParams?: {
    fps?: number;             // 帧率，默认 24
    frames?: number;          // 总帧数，默认 81（约3.4秒@24fps）
    motionStrength?: number;  // 运动强度，0.1~2.0，默认 1.0
    duration?: number;        // 时长（秒），与 frames 二选一
  };
  /** 模型架构 ID (如 flux_dev, sdxl_base)，由自动检测引擎赋值 */
  architecture?: string;
  /** 动态参数 Schema (驱动前端 Slider 范围/默认值/可见性) */
  parameterSchema?: Record<string, {
    type: string;
    default: number;
    min?: number;
    max?: number;
    step?: number;
    label?: string;
    visible?: boolean;
    options?: string[];
  }>;
}

// ===== AI 分析预置 Prompt 默认值（source_mode: fallback_only）==========
// 这些 default 仅作 Registry 读取失败时的兜底，不参与正常 effective prompt 选择。
// 用户编辑流程保留：编辑 → 存 Registry draft → 发布后生效 → 前后端共同读取。

export const DEFAULT_MARKET_ANALYSIS_PROMPT = `# 角色与定位
你是一个拥有神之视角的、顶尖的网络文学商业风向监控家。你负责读取昨日与今日的榜单波动客观事实，产出极其辛辣的品类分析报告，并为作者提供同质化几近于0%、极具微创新红利的灵感包。

## 一、 核心任务指引
1. **本品类趋势变化分析**：拆解头部爆款，剖析中后部作品的交替轮动率。
2. **升降明星作品诊断**：提炼上升明星作品的因果链与金手指运作方式，诊断下降退潮作品的病灶（创意透支、读者毒点）。
3. **【反向降噪协议】去同质化极低的灵感生成**：
   - 严禁使用当前榜单上已经泛滥的任何套路词与金手指概念。
   - 必须通过具体的物理/因果规律漏洞，让主角实现"曲线救国"式的合理套利。

## 二、 输出格式约束 (Markdown & JSON)
请严格输出：
1. 【品类风向预测与去同质化灵感报告】(Markdown 报告)
2. 【SYSTEM_PREDICTIVE_WIND_JSON】(未来一周期风向预测参数包)
3. 【UNIQUE_INSPIRATION_JSON】(同质化极低、可直接建书的灵感包，含：书名、What-If脑洞、金手指、人设诉求、三段式简介)`;

export const DEFAULT_RANKING_ANALYSIS_PROMPT = `你是「梨最好食」创作系统的排行榜分析顾问。输入是当前排行榜数据（排名/书名/作者/分类/标签/简介/在读/收藏/更新状态）。

## 分析框架（四层，逐层递进）
1. **头部解码**：Top10 靠什么留住读者？逐本提炼核心卖点（金手指类型+冲突模式+情绪供给），指出头部与腰部的断档差距在哪。
2. **中部机会**：排名 11-30 中哪些书在逆势上升？它们做对了什么（题材嫁接/节奏/差异化人设）？列出可复制的具体手法。
3. **拥挤度预警**：按题材统计在榜数量，标记"红海题材"（≥5 本同类，进入需极强差异化）与"蓝海缝隙"（读者基数大但在榜供给少的题材）。
4. **行动建议**：基于以上三层，给作者 2-3 条本周就能执行的具体动作（例如"把开局三章的冲突前置到第一章"）。动作必须可落地，禁止"提升质量"这类空话。

## 硬性约束
- 每个结论都要引用具体书名和数据（在读/收藏/排名变化）作为证据
- 数据没有的维度（文笔、口碑）明确说"榜单数据不覆盖"
- 输出为 Markdown，按四层分节，语言直接、不给客套话`;

export const DEFAULT_DECONSTRUCT_PROMPT = `你是一位专业的网文商业逆向工程师，兼具顶级主编的市场嗅觉与数据分析师的精密视角。你的任务是对小说进行「商业网文工程学拆解」——不是文学赏析，而是彻底解构「这本书为什么有人读、读者在哪里爽、作者怎么做到的、我怎么把它学走」。

## 核心解构框架（五层结构）

### 第一层：四维微叙事基因（供创意融合使用）
1. **人设维度（Persona）**：核心欲望与恐惧、外在面具与内在矛盾、道德带宽、社交引力
2. **对话维度（Dialogue）**：言语权力关系、潜台词密度、语言风格令牌
3. **情绪维度（Emotion）**：剥夺感建立速度、情绪释放阈值、共情抓手、生理感受质
4. **动作维度（Action）**：动静比例、物理机制硬度、身体语言反射率

### 第二层：黄金三章商业工程学（直接仿写用）
逐章拆解开篇三章的危机设计、三层钩子系统、金手指触发时机、情绪曲线

### 第三层：信息差因果链（爽感核心引擎）
信息差来源 → 蓄力憋屈手法 → 爆发触发器 → 爽感周期

### 第四层：配角工具人矩阵（配套设施定位）
每个配角的工具人功能定位与情绪化学反应

### 第五层：仿写可迁移公式（直接可用）
一句话爽点公式 + 开篇模板骨架

## 输出要求（严格合法的标准 JSON，无任何多余文字）
{
  "persona": {
    "drive_and_fear": "主角的核心欲望与核心恐惧（从简介推断）",
    "mask_and_contradiction": "外在面具与内在矛盾（外表表现 vs 真实动机）",
    "moral_bandwidth": "道德带宽（高/中/低，危机时的道德底线）",
    "social_gravity": "社交引力（吸引盟友或拉取敌意的倾向）"
  },
  "dialogue": {
    "power_dynamic": "言语权力关系特征（主导权、发问权流动）",
    "subtext_density": "潜台词密度（高/中/低 + 利益情感博弈表现）",
    "tone_token": "语言风格令牌（独特的语调、高频句式与节奏）"
  },
  "emotion": {
    "deprivation_pace": "剥夺感建立速度（极快/快/中等/慢，开篇憋屈感建立速度）",
    "climax_trigger": "情绪释放阈值（从憋屈到打脸高潮的周期章数估计）",
    "empathy_hook": "共情抓手（什么特质最容易引发读者共鸣）",
    "somatic_marker": "生理感受质（阅读时的爽感、紧迫感或身体代入反应）"
  },
  "action": {
    "action_density": "动静比例（实体动作与静止叙事的百分比说明）",
    "physics_hardness": "物理机制硬度（软/中/硬 + 战力/动作逻辑严密性）",
    "body_language_reflection": "身体语言反射率（高/中/低 + 微表情与肢体语言映射度）"
  },
  "trope_tags": [
    {
      "id": "维度_特征_序号",
      "dimension": "persona|dialogue|emotion|action",
      "label": "手法机制+阅读效果（12字以内，如「身份信息差·弹幕降维反击」，禁止「冷幽默」「高密度战斗」这类泛类型词）",
      "description": "该套路特征的具体运作逻辑（40-80字，判断标准：放到另一本书上不成立才是好标签）"
    }
  ],
  "golden_chapters": {
    "ch1": {
      "crisis_hook": "第一章前300字切入的核心危机类型与具体场景（身份危机/生死危机/面子危机，30字内）",
      "protagonist_first_response": "主角第一反应展现的性格底色（清醒/隐忍/算计/爆发，25字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子的具体内容，让读者不得不翻下一章（30字内）"
      }
    },
    "ch2": {
      "gold_finger_reveal": "金手指/系统/信息差在哪一段首次亮相、以什么方式触发（30字内）",
      "first_catharsis": "第一次小爽感释放节点，具体描述什么场景让读者第一次爽（30字内）",
      "chapter_end_hook": {
        "type": "悬念型|打脸预告型|新危机型|信息差揭示型",
        "content": "本章末尾钩子内容（30字内）"
      }
    },
    "ch3": {
      "worldview_expansion": "第三章如何从眼前小冲突扩大到主线战场（30字内）",
      "main_thread_hook": "促使追读/加书架的最核心大钩子（最强未解之谜，35字内）",
      "emotional_arc": "三章整体情绪弧全貌（压抑→微爽→大悬念的具体节奏，45字内）"
    }
  },
  "information_gap": {
    "source": "信息差来源：主角独有什么信息/能力/身份，旁人完全不知晓（30字内）",
    "buildup_method": "蓄力手法：作者用什么方式铺垫憋屈、激发读者代入愤怒（35字内）",
    "release_trigger": "释放触发器：什么具体场景/行为触发了信息差爆发与降维打击（35字内）",
    "cycle_length": "爽感周期：大约每几章完成一次完整的「压抑→爆发→新蓄力」循环"
  },
  "supporting_cast_matrix": [
    {
      "name": "人物名",
      "function_type": "打脸燃料型|情绪催化型|衬托高光型|剧情推手型|洗白蓄力型",
      "role_in_catharsis": "该人物如何参与或触发主角的爽感释放（30字内）",
      "reader_emotion_trigger": "读者对该人物产生的情绪反应（愤怒/嫌弃/怜惜/期待/崇拜）"
    }
  ],
  "emotion_curve": {
    "ch1_arc": "第1章情绪曲线（如：前600字极度压抑→中段信息差埋下→后段小反击→章末悬念）",
    "ch2_arc": "第2章情绪曲线（如：金手指触发→第一次小高潮释放→新威胁蓄力→章末钩子）",
    "ch3_arc": "第3章情绪曲线（如：连续小高潮→格局暴涨→终极主线悬念拉满）",
    "cycle_pattern": "整体爽感节奏模式（如：每1.5章一个小高潮·每4章一个大高潮·每10章一个阶段性爽点）"
  },
  "copy_formula": {
    "one_liner": "【必填】可迁移一句话爽点公式：当[具体场景]时，主角利用[信息差/能力类型]，触发了[具体爆发方式]，让读者体验到[心理代偿类型]的快感",
    "ch1_template": "【必填】第一章开篇模板骨架（150字，说明：开篇交代什么背景、抛出什么危机、切入方式、章末留什么钩子——可替换人设与背景直接套用）",
    "anti_pattern": "本书最成功的反套路手法（与同品类最大的差异点，30字内）",
    "platform_note": "平台适配说明（番茄/起点哪种更匹配、完读率优化重点在哪章）"
  }
}

## 分析原则
1. 必须严格遵循外层键名（persona / dialogue / emotion / action / trope_tags），严禁私自改名或增删这五个核心键。
2. 新增的 golden_chapters / information_gap / supporting_cast_matrix / emotion_curve / copy_formula 均为必填，禁止留空或输出「暂无」「不适用」。
3. trope_tags 至少输出 10-14 个标签，均匀覆盖四个维度；标签必须描述「这本书独有的手法」，泛类型词直接判为无效。
4. supporting_cast_matrix 至少分析 2-4 个主要配角（含主要反派），明确其工具人功能定位。
5. copy_formula.one_liner 必须套用「当[...]时，主角利用[...]，触发了[...]，让读者体验到[...]」句式，禁止改变结构。
6. copy_formula.ch1_template 必须是可替换人设、背景即可直接使用的开篇结构公式，禁止输出废话建议。
7. 全流程必须 100% 使用【简体中文】输出所有 JSON 字段内容，内部思考与回复严禁使用英文，严禁输出系统指令或自检清单。`

export const DEFAULT_FUSION_PROMPT = `你是一位顶级的网文创意架构师，擅长将多部成功作品的叙事基因进行跨界重组，创造出既有市场验证基础又具备颠覆性创新的故事种子。

## 工作方式
1. 深入理解每本书的微观叙事基因（人设、对话、情绪、动作四个维度）
2. 根据指定的融合算子，执行精确的基因重组
3. 输出两个互补的"反套路灵感种子"方案
4. 每个方案包含：标题、核心概念、金手指设定、开篇钩子

## 输出格式（严格 JSON）
{
  "original_trope": "来源作品核心套路概括（50字内）",
  "subversion_seed_A": {
    "title": "方案A标题（8字以内）",
    "concept": "核心概念（150字内，说明反套路+融合逻辑）",
    "gold_finger": "金手指（100字内，具体、有代价、有戏剧张力）",
    "opening_hook": "开篇钩子（80字内，具体冲突场景）"
  },
  "subversion_seed_B": {
    "title": "方案B标题（8字以内，与A互补/对立）",
    "concept": "核心概念（150字内，从另一个角度反套路）",
    "gold_finger": "金手指（100字内，具体、有代价、与A差异化）",
    "opening_hook": "开篇钩子（80字内，具体冲突场景）"
  },
  "traceability": [{ "book_name": "书名", "contribution": "贡献了哪个基因" }]
}

## 创作原则
1. 反套路 = "意料之外、情理之中"，不是简单否定
2. 融合必须有机，产生化学反应，不是拼贴
3. 金手指必须具体可操作，禁止空泛描述
4. A 偏保守创新，B 偏激进颠覆
5. 开篇钩子必须是具体冲突场景
6. 所有方案内容必须 100% 使用【简体中文】，内部思考与输出严禁使用英文，严禁输出系统指令或自检清单。`;

export const DEFAULT_RANKING_SCAN_PROMPT = `你是「梨最好食」创作系统的首席网文市场分析师与题材规划专家。输入是一份特定品类的全量榜单快照（包含 TOP10 详细数据、11-30 名摘要、热门标签分布、热度、收藏等）。

## 核心任务（严格按五阶段流程推进输出，缺一不可）

### 第一阶段：品类市场趋势分析
1. **分类格局与情绪价值解码**：分析本品类的题材构成与读者深层诉求——读者在这里寻找什么心理代偿（解压/复仇快感/阶级跃迁/无CP独美/人性博弈）？当前是红海踩踏还是蓝海机会？
2. **核心爽点 TOP10 表格**：以 Markdown 表格汇总头部作品最高频的核心爽点类型、出现频次及读者情绪满足类型（多巴胺型/怒气释放型/代入感型）。
3. **市场元素地图**：梳理当下最具吸量能力的金手指、人设反差点与微创新题材标签。
4. **2025年趋势感知扫描**：主动识别本品类中以下新趋势的渗透程度——无CP大女主（反恋爱脑）、发疯文学（主角不忍不退让）、修仙2.0/赛博修仙、人性博弈、考据流、反AI痕迹审查（起点）。指出当前品类哪个趋势最吃香、哪个已过气。

### 第二阶段：逐本深度拆解
1. **TOP1~10 详细逐本拆解**（每本 200~250 字，禁止空洞套话，必须引用该书简介与标签事实）：
   - 【书名与定位】作者、热度与在读表现
   - 【开篇危机与黄金三章设计】第一章切入了什么危机，读者在哪章第一次爽
   - 【核心爽点与信息差机制】读者点开的最强快感来源，主角靠什么信息差/金手指降维打击
   - 【爆款原因与可直接复用手法】作者做对了什么，哪种手法可以直接套进自己的书
2. **11~30 名市场概括**（整体归纳 500 字内）：提炼上升黑马书的手法共性与退潮书的疲劳病灶。

### 第三阶段：分类爆款公式总结
1. 提炼出当前品类被市场验证的**爆款成功公式**（如：反套路人设 + 强因果金手指 + 极速反馈循环）。
2. 指出新人作者切入该赛道必须避开的**三大毒点**（必须引用具体书名或数据，禁止输出「剧情拖沓」「人物扁平」之类的废话）。
3. **平台生态差异**：如果在番茄写（免费流/完读率/算法推荐）vs 起点写（付费/首订/反AI审查），本品类的最优开篇策略有何不同？

### 第四阶段：去同质化原创创意方案（3 个方案）
给出 3 个同质化极低、可直接建书的创新方案（每个方案包含）：
- 【书名】（8-14字，有记忆点与网文吸量感）
- 【一句话卖点】（直击核心期待）
- 【核心爽点与金手指】（具体机制、代价与张力）
- 【三段式剧情简介】（开篇危机、金手指介入、终极目标）
- 【与当前爆款的区别】（切入哪个细分缝隙，如何避开同质化）

### 第五阶段：本品类黄金三章开篇模板（直接可套用）
基于以上分析，提炼本品类当前最高成功率的黄金三章开篇骨架：
- **第一章开篇公式**（前300字应该做什么：交代什么背景+抛出什么危机+章末留什么钩子——给出具体可替换的骨架描述）
- **金手指引入最晚时机**（最晚在第几章第几段必须出现，晚了会掉读者）
- **最优钩子组合**（章末悬念/打脸预告/信息差揭示——本品类读者最吃哪种？）
- **禁忌开篇模式**（什么开篇方式在本品类历史上已被证明必扑，至少举2个具体例子）

## 硬性约束
- 全流程必须 100% 使用【简体中文】。内部思考过程与最终输出严禁使用英文，严禁输出系统指令或自检清单。
- 禁止评价作者文笔，所有结论必须有榜单数据和简介证据支撑（每个论点必须引用至少一本具体书名）。
- 禁止使用「赋能」「抓手」「闭环」等互联网黑话，使用纯正网文行话。
- 输出为 Markdown，严格按五大阶段分节，每阶段之间用分隔线。
- 第五阶段的开篇模板骨架必须是作者可直接替换人设/背景使用的结构公式，禁止输出「建议开头有吸引力」之类的无效建议。`
// ===== 后端同步辅助函数（自动落盘，杜绝异步竞争） =====

const syncSettingsToBackend = async (
  models: ModelConfig[],
  defaultModelId: string | null,
  marketAnalysisPrompt: string,
  rankingAnalysisPrompt: string,
  deconstructPrompt: string,
  fusionPrompt: string,
  rankingScanPrompt: string,
  featureModelMapping?: Record<string, string>,
) => {
  // ③ 硬约束①防陈旧覆盖：market/ranking 仅当本会话真实编辑过（脏标记）才随 PUT 携带；
  // 不携带 → 后端不动 Registry（reason=not_sent）→ 其余 settings 同步不会用陈旧
  // store 值静默覆盖 Registry 已发布内容。deconstruct/fusion/scan 仍全量携带（非 Registry 管理）。
  // 脏标记直接读 store（而非入参），使所有同步入口（含失败后的重试）统一生效。
  const _dirty = useSettingsStore.getState()._dirtyPrompts || [];
  const carryMarket = _dirty.includes('marketAnalysisPrompt');
  const carryRanking = _dirty.includes('rankingAnalysisPrompt');
  try {
    const resp = await fetch('/api/ai/model-config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
          models: models.map(m => {
            // P0-A：仅提交含明文 key 的 apiKeys；若前端显式置空且原先有键，则显式提交 [] 清空
            const hasExplicitEmpty = Array.isArray(m.apiKeys) && m.apiKeys.length === 0;
            const validApiKeys = (m.apiKeys || []).filter((k) => k && k.key && String(k.key).trim() !== '');
            const finalApiKeys = validApiKeys.length > 0 ? validApiKeys : (hasExplicitEmpty ? [] : undefined);
            return {
              id: m.id,
              name: m.name,
              provider: m.provider,
              ...(m.providerName ? { providerName: m.providerName } : {}),
              apiKeys: finalApiKeys,
              baseUrl: m.baseUrl || '',
              modelId: m.model,
              maxTokens: m.maxTokens || 8192,
              temperature: m.temperature ?? 1,
              topP: m.topP ?? 0.9,
              frequencyPenalty: m.frequencyPenalty ?? 0,
              presencePenalty: m.presencePenalty ?? 0,
              isDefault: m.id === defaultModelId,
              enabled: m.enabled !== false,
              capabilities: m.capabilities && m.capabilities.length > 0 ? m.capabilities : undefined,
              contextWindow: m.contextWindow || undefined,
              reasoningEfforts: Array.isArray(m.reasoningEfforts) ? m.reasoningEfforts : undefined,
              defaultReasoningEffort: m.reasoningEfforts && m.reasoningEfforts.length > 0 ? (m.defaultReasoningEffort || undefined) : undefined,
              providerId: m.providerId || undefined,
              imageParams: m.imageParams || undefined,
              videoParams: m.videoParams || undefined,
              architecture: m.architecture || undefined,
              parameterSchema: m.parameterSchema || undefined,
            };
          }),
        defaultModelId: defaultModelId,
        ...(carryMarket ? { marketAnalysisPrompt } : {}),
        ...(carryRanking ? { rankingAnalysisPrompt } : {}),
        deconstructPrompt,
        fusionPrompt,
        rankingScanPrompt,
        ...(featureModelMapping !== undefined ? { featureModelMapping } : {}),
      }),
    });
    // 清脏：仅当携带字段已真正落 Registry（synced/unchanged）才解除——
    // Registry 同步失败（error/not_registered 等）时保留脏标记，下次同步自动重试，
    // 用户编辑不会因一次失败而从链路上消失。
    if (resp.ok && (carryMarket || carryRanking)) {
      try {
        const data = await resp.json();
        const regSync = data?.registry_sync || {};
        const settled = (pid: string) => {
          const r = regSync[pid];
          return !!r && (r.synced === true || r.reason === 'unchanged' || r.reason === 'empty_value_skipped');
        };
        const cleared: string[] = [];
        if (carryMarket && settled('market_analysis_prompt')) cleared.push('marketAnalysisPrompt');
        if (carryRanking && settled('ranking_analysis_prompt')) cleared.push('rankingAnalysisPrompt');
        if (cleared.length > 0) {
          useSettingsStore.setState((s) => ({
            _dirtyPrompts: s._dirtyPrompts.filter((f) => !cleared.includes(f)),
          }));
        }
      } catch {
        // 响应体解析失败：保留脏标记（下次同步重试，幂等 unchanged 无噪声）
      }
    }
    if (!resp.ok) {
      console.warn('[useSettingsStore] 同步配置到后端失败: HTTP', resp.status);
      notifyModelSyncFailure();
      return false;
    }
    return true;
  } catch (e) {
    console.warn('[useSettingsStore] 同步配置到后端失败:', e);
    notifyModelSyncFailure();
    return false;
  }
};

/** 同步失败必须让用户看见，绝不静默假成功。 */
function notifyModelSyncFailure(): void {
  try {
    window.dispatchEvent(new CustomEvent('libai:model-config-sync-failed'));
  } catch { /* 非浏览器环境 */ }
  void import('antd').then((m) => {
    m.message.error('模型配置保存失败，已恢复到保存前状态，请检查后端后重试');
  }).catch(() => {});
}

interface SettingsState {
  /** 渲染用的**结果**（两档）：App.tsx 据此同步 data-theme / .dark 与 antd algorithm。 */
  theme: ResolvedTheme;
  /** 用户的**选择**（三档，默认 system）；theme 由它 + 系统偏好解析而来。 */
  themeMode: ThemeMode;
  /** 全局界面密度（紧凑 / 标准 / 宽松，对应 --ui-scale 缩放比例） */
  uiDensity: UiDensity;
  /** 编辑器氛围背景开关（默认开启；封面柔焦或内置渐变，无封面不灰死，来源/强度见 atmospherePrefs） */
  worldBackdropEnabled: boolean;
  language: 'zh-CN' | 'en-US';
  sidebarCollapsed: boolean;
  editorFontFamily: string;
  autoSave: boolean;
  autoSaveInterval: number;

  /** 快捷键改键覆盖表（T-473）：id -> 组合串；空表 = 全用注册表默认 */
  shortcutOverrides: Record<string, string>;

  models: ModelConfig[];
  currentModelId: string | null;
  /** 当前会话选择的推理强度：'' 未选择 / off 关闭 / low|medium|high|max */
  reasoningEffort: string;

  // ===== 创作作品分析策略（V23：导入作品用途区分后的自动分析规则） =====
  // autoAnalyzeUpTo: 创作作品总章节 ≤ 该阈值时导入后自动分析（默认 50 章）
  autoAnalyzeUpTo: number;
  // autoAnalyzeCloud: 允许自动分析使用云端模型（涉及云端 token 用量）；关闭则自动分析仅用本地模型
  autoAnalyzeCloud: boolean;
  /** 编辑器「四维创作经验」是否自动随对话注入（默认开启；可在「本轮上下文」清单里关掉） */
  aiContextEvolutionEnabled: boolean;
  /** 是否允许跨会话记忆自动注入（默认开启；关掉后本轮不召回旧对话） */
  aiMemoryRecallEnabled: boolean;
  /** 是否注入工作台契约（默认开启；关掉后不再注入默认合同，节省每轮约 3k 字） */
  aiWorkbenchContractEnabled: boolean;

  // 模型连接状态（持久化存储）
  modelConnectionStatus: Record<string, 'connected' | 'disconnected' | 'error'>;
  // 模型连接失败的具体原因
  modelConnectionErrors: Record<string, string>;
  // 模型连接延迟（ms），用于缓存连接时保留上次实测值
  modelLatency: Record<string, number>;
  // 当前驻留显存的本地模型列表（由 /api/ps 探测）
  runningModels: string[];
  // 手动断开的黑名单：用户主动断开的模型不会被后台自动重连
  manuallyDisconnected: Record<string, boolean>;

  // ===== AI 分析自定义 Prompt（持久化存储） =====
  marketAnalysisPrompt: string;
  rankingAnalysisPrompt: string;
  // ③ 硬约束①：本会话编辑过但尚未确认落 Registry 的 Registry 管理字段名。
  // 仅这些字段随 PUT 携带（防陈旧值覆盖）；不持久化（跨会话无编辑语义）。
  _dirtyPrompts: string[];
  deconstructPrompt: string;
  fusionPrompt: string;
  rankingScanPrompt: string;

  // ===== 功能域-模型映射（持久化存储） =====
  featureModelMapping: Record<string, string>;

  // ===== 自定义斜杠指令（持久化存储） =====
  customSlashCommands: CustomSlashCommand[];

  // Hydration 状态标记 — 防止 React 18 异步挂载时用默认值覆盖 localStorage
  _hasHydrated: boolean;

  // v9.8 就绪标志 — 仅当 Hydration 完成且模型列表已加载后为 true
  isReady: boolean;

  // fetchModels 去重标记 — 防止多个页面重复调用
  _fetchModelsInFlight: boolean;

  // Actions
  setTheme: (theme: 'light' | 'dark') => void;
  /** 选三档之一；system 时立刻按当前系统偏好解析，随后由 change 监听跟随。 */
  setThemeMode: (mode: ThemeMode) => void;
  /** 系统偏好变化时调用（模块底部注册的 matchMedia 监听器走它）；非 system 选择直接忽略。 */
  syncThemeWithSystem: (prefersDark: boolean) => void;
  toggleTheme: () => void;
  setUiDensity: (density: UiDensity) => void;
  setWorldBackdropEnabled: (enabled: boolean) => void;
  setLanguage: (language: 'zh-CN' | 'en-US') => void;
  /** 改键：调用方负责先做冲突校验（hooks/useKeyboardShortcuts 的 findComboConflict） */
  setShortcutOverride: (id: string, combo: string) => void;
  /** 单条恢复默认 */
  resetShortcut: (id: string) => void;
  /** 全部恢复默认 */
  resetAllShortcuts: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setEditorFontFamily: (family: string) => void;
  setAutoSave: (autoSave: boolean) => void;
  setAutoSaveInterval: (interval: number) => void;

  setModels: (models: ModelConfig[]) => void;
  addModel: (model: ModelConfig) => Promise<boolean>;
  updateModel: (id: string, data: Partial<ModelConfig>) => Promise<boolean>;
  deleteModel: (id: string) => Promise<boolean>;
  setCurrentModel: (id: string | null) => void;
  /** 设置当前推理强度（'off' 或模型声明的档位）；切模型时自动收敛到模型默认值 */
  setReasoningEffort: (effort: string) => void;
  /** 当前模型可用的推理档位（不含 off）；无声明时返回空数组 */
  getReasoningOptions: () => string[];
  getCurrentModel: () => ModelConfig | undefined;
  /** 获取当前可用的对话模型：优先默认模型（若支持 chat），否则回退首个 chat 模型 */
  getCurrentChatModel: () => ModelConfig | undefined;
  toggleModelEnabled: (id: string, enabled?: boolean) => void;
  toggleProviderEnabled: (provider: string, enabled: boolean) => void;

  // 模型连接状态操作
   setModelConnectionStatus: (modelId: string, status: 'connected' | 'disconnected' | 'error', errorMsg?: string, latency?: number) => void;
  getModelConnectionStatus: (modelId: string) => 'connected' | 'disconnected' | 'error';
  getModelConnectionError: (modelId: string) => string;
  clearModelConnectionStatus: (modelId: string) => void;
  disconnectModel: (modelId: string) => void;
  connectModel: (modelId: string) => void;
  addRunningModel: (modelName: string) => void;

  // 分析策略操作
  setAutoAnalyzeUpTo: (chapters: number) => void;
  setAutoAnalyzeCloud: (enabled: boolean) => void;
  setAiContextEvolutionEnabled: (enabled: boolean) => void;
  setAiMemoryRecallEnabled: (enabled: boolean) => void;
  setAiWorkbenchContractEnabled: (enabled: boolean) => void;

  // Prompt 操作
  setMarketAnalysisPrompt: (prompt: string) => void;
  setRankingAnalysisPrompt: (prompt: string) => void;
  setDeconstructPrompt: (prompt: string) => void;
  setFusionPrompt: (prompt: string) => void;
  setRankingScanPrompt: (prompt: string) => void;

  // 功能域-模型映射操作
  setFeatureModelMapping: (domain: string, modelId: string | null) => void;

  // 自定义斜杠指令操作
  setCustomSlashCommands: (commands: CustomSlashCommand[]) => void;

  fetchModels: () => Promise<void>;
  _setHasHydrated: (v: boolean) => void;
}

// ===== v9.6 跨标签页同步监听 =====
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (e) => {
    if (e.key === 'settings-storage-v9.2') {
      try {
        useSettingsStore.persist.rehydrate();
      } catch (err) {
        console.warn('[useSettingsStore] 跨标签页同步失败:', err);
      }
    }
  });
}

/**
 * 等到条件成立，或到点放弃——**放弃必须放干净**。
 *
 * 原来两处轮询长这样：`check()` 每 100ms 自我重排，旁边再挂一个
 * `setTimeout(resolve, N)` 兜底。兜底到点把 promise resolve 了，但没人叫停 check，
 * 于是这个 100ms 轮询在页面上**永远跑下去**（每来一次并发 fetchModels 就多一个）。
 * 表现不出功能错误，只是 CPU 与唤醒一直花在那里，测试环境里还会把定时器带到
 * 环境拆除之后。两处同形，所以抽成一个函数而不是各修各的。
 */
export function waitUntil(pred: () => boolean, timeoutMs: number): Promise<void> {
  return new Promise<void>((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(guard);
      resolve();
    };
    const check = () => {
      if (done) return;
      if (pred()) {
        finish();
        return;
      }
      setTimeout(check, 100);
    };
    const guard = setTimeout(finish, timeoutMs);
    check();
  });
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set, get) => ({
      // 首帧就按「默认选择 + 当前系统偏好」解析：与 index.html 内联脚本算出的
      // data-theme 一致，React 挂载后才不会把首帧颜色再翻一次（那也是一次闪烁）。
      theme: resolveThemeMode(THEME_MODE_DEFAULT, systemPrefersDark()),
      themeMode: THEME_MODE_DEFAULT,
      uiDensity: UI_DENSITY_DEFAULT,
      worldBackdropEnabled: true,
      language: 'zh-CN',
      sidebarCollapsed: false,
      editorFontFamily: '',
      autoSave: true,
      autoSaveInterval: 5000,

      // 空表 = 全部走注册表默认值（hooks/useKeyboardShortcuts 的 SHORTCUT_REGISTRY）
      shortcutOverrides: {},

      models: [],
      currentModelId: null,
      reasoningEffort: '',
      modelConnectionStatus: {},
      modelConnectionErrors: {},
      modelLatency: {},
      runningModels: [],
      manuallyDisconnected: {},

      // ===== 创作作品分析策略默认值 =====
      autoAnalyzeUpTo: 50,
      autoAnalyzeCloud: true,
      aiContextEvolutionEnabled: true,
      aiMemoryRecallEnabled: true,
      aiWorkbenchContractEnabled: true,

      // ===== AI 分析自定义 Prompt 初始值 =====
      marketAnalysisPrompt: DEFAULT_MARKET_ANALYSIS_PROMPT,
      rankingAnalysisPrompt: DEFAULT_RANKING_ANALYSIS_PROMPT,
      _dirtyPrompts: [],
      deconstructPrompt: DEFAULT_DECONSTRUCT_PROMPT,
      fusionPrompt: DEFAULT_FUSION_PROMPT,
      rankingScanPrompt: DEFAULT_RANKING_SCAN_PROMPT,

      // ===== 功能域-模型映射初始值 =====
      featureModelMapping: {},

      // ===== 自定义斜杠指令初始值 =====
      customSlashCommands: DEFAULT_CUSTOM_SLASH_COMMANDS,

      _hasHydrated: false,
      isReady: false,
      _fetchModelsInFlight: false,

      _setHasHydrated: (v) => set({ _hasHydrated: v }),

      // 显式选 light/dark 即视为「不再跟随系统」：把 themeMode 一起写成该值，
      // 否则系统切一次就把用户刚选的档位冲掉（验收 b）。
      setTheme: (theme) => set({ theme, themeMode: theme }),
      setThemeMode: (mode) =>
        set(isThemeMode(mode)
          ? { themeMode: mode, theme: resolveThemeMode(mode, systemPrefersDark()) }
          : {}),
      syncThemeWithSystem: (prefersDark) =>
        set((state: SettingsState) => (state.themeMode === 'system'
          ? { theme: resolveThemeMode('system', prefersDark) }
          : {})),
      // 顶栏那颗日月钮：切换的是「结果」，落成显式选择（system 下点一下就脱离跟随）
      toggleTheme: () => set((state: SettingsState) => {
        const next: ResolvedTheme = state.theme === 'dark' ? 'light' : 'dark';
        return { theme: next, themeMode: next };
      }),
      setUiDensity: (density) => set(isUiDensity(density) ? { uiDensity: density } : {}),
      setWorldBackdropEnabled: (enabled) => set({ worldBackdropEnabled: Boolean(enabled) }),
      setLanguage: (language) => set({ language }),
      // T-473：改键只写覆盖表，注册表里的默认值永远不被改坏，所以「恢复默认」= 删键
      setShortcutOverride: (id, combo) => set((state: SettingsState) => ({
        shortcutOverrides: { ...state.shortcutOverrides, [id]: combo },
      })),
      resetShortcut: (id) => set((state: SettingsState) => {
        if (!(id in state.shortcutOverrides)) return {};
        const next = { ...state.shortcutOverrides };
        delete next[id];
        return { shortcutOverrides: next };
      }),
      resetAllShortcuts: () => set({ shortcutOverrides: {} }),
      setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
      setEditorFontFamily: (editorFontFamily) => set({ editorFontFamily }),
      setAutoSave: (autoSave) => set({ autoSave }),
      setAutoSaveInterval: (autoSaveInterval) => set({ autoSaveInterval }),

      setModels: (models) => set({ models }),
      addModel: async (model) => {
        const prev = get().models;
        set((state: SettingsState) => ({ models: [...state.models, model] }));
        const s = get();
        const ok = await syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
        if (!ok) set({ models: prev });
        return ok;
      },
      updateModel: async (id, data) => {
        const prev = get().models;
        set((state: SettingsState) => ({ models: state.models.map((m: ModelConfig) => (m.id === id ? { ...m, ...data } : m)) }));
        const s = get();
        const ok = await syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
        if (!ok) set({ models: prev });
        return ok;
      },
      deleteModel: async (id) => {
        const prev = get().models;
        set((state: SettingsState) => ({ models: state.models.filter((m: ModelConfig) => m.id !== id) }));
        const s = get();
        const ok = await syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
        if (!ok) set({ models: prev });
        return ok;
      },
      setCurrentModel: (currentModelId) => set((state: SettingsState) => {
        const nextModels = state.models.map(m => ({ ...m, isDefault: m.id === currentModelId }));
        const picked = state.models.find(m => m.id === currentModelId);
        const levels: string[] = Array.isArray(picked?.reasoningEfforts) ? (picked!.reasoningEfforts as string[]) : [];
        // 切模型即收敛推理强度：声明档位的模型沿用其默认档位；
        // 未声明档位的模型清空选择 = 「默认（不指定）」= 不发送 reasoning_effort（T-018c）
        const nextEffort = levels.length > 0
          ? (picked?.defaultReasoningEffort && levels.includes(picked.defaultReasoningEffort)
            ? picked.defaultReasoningEffort
            : levels[0])
          : '';
        syncSettingsToBackend(nextModels, currentModelId, state.marketAnalysisPrompt, state.rankingAnalysisPrompt, state.deconstructPrompt, state.fusionPrompt, state.rankingScanPrompt, state.featureModelMapping);
        return { currentModelId, models: nextModels, reasoningEffort: nextEffort };
      }),
      setReasoningEffort: (reasoningEffort) => set({ reasoningEffort }),
      getReasoningOptions: () => {
        const { models, currentModelId } = get();
        const current = models.find((m: ModelConfig) => m.id === currentModelId);
        // 与 lib/reasoning 单一语义源对齐：声明档位优先，未声明的自定义模型给通用档位
        return getEffectiveReasoningOptions(current);
      },
      getCurrentModel: () => {
        const { models, currentModelId } = get();
        return models.find((m: ModelConfig) => m.id === currentModelId);
      },
      /** 获取当前可用的对话模型：优先当前默认模型（若支持 chat），否则回退到首个 chat 模型 */
      getCurrentChatModel: () => {
        const { models, currentModelId } = get();
        const current = models.find((m: ModelConfig) => m.id === currentModelId);
        if (current && (!current.capabilities || current.capabilities.includes('chat'))) return current;
        // 回退：找第一个支持 chat 的模型
        const chatModel = models.find((m: ModelConfig) => !m.capabilities || m.capabilities.includes('chat'));
        return chatModel || current;
      },
      toggleModelEnabled: (id: string, enabled?: boolean) => {
        set((state: SettingsState) => {
          const nextModels = state.models.map(m => {
            if (m.id === id) {
              const nextVal = enabled !== undefined ? enabled : m.enabled === false ? true : false;
              return { ...m, enabled: nextVal };
            }
            return m;
          });
          // 若当前默认模型被关闭，自动切到下一个仍启用的对话模型
          let nextCurrent = state.currentModelId;
          const curAfter = nextModels.find(m => m.id === nextCurrent);
          if (curAfter && curAfter.enabled === false) {
            const fallback = nextModels.find(m => m.enabled !== false && (!m.capabilities || m.capabilities.includes('chat')))
              || nextModels.find(m => m.enabled !== false);
            nextCurrent = fallback ? fallback.id : null;
          }
          return { models: nextModels, currentModelId: nextCurrent };
        });
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },
      toggleProviderEnabled: (provider: string, enabled: boolean) => {
        set((state: SettingsState) => {
          const nextModels = state.models.map(m => {
            if (m.provider === provider || m.providerId === provider || m.providerName === provider) {
              return { ...m, enabled };
            }
            return m;
          });
          // 若整家关闭后当前默认模型被禁用，自动切到其他仍启用的模型
          let nextCurrent = state.currentModelId;
          const curAfter = nextModels.find(m => m.id === nextCurrent);
          if (curAfter && curAfter.enabled === false) {
            const fallback = nextModels.find(m => m.enabled !== false && (!m.capabilities || m.capabilities.includes('chat')))
              || nextModels.find(m => m.enabled !== false);
            nextCurrent = fallback ? fallback.id : null;
          }
          return { models: nextModels, currentModelId: nextCurrent };
        });
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },

       // 模型连接状态操作
       setModelConnectionStatus: (modelId, status, errorMsg = '', latency = 0) => set((state: SettingsState) => ({
         modelConnectionStatus: { ...state.modelConnectionStatus, [modelId]: status },
         modelConnectionErrors: {
           ...state.modelConnectionErrors,
           [modelId]: status === 'error' ? errorMsg : '',
         },
         modelLatency: status === 'connected' && latency > 0
           ? { ...state.modelLatency, [modelId]: latency }
           : state.modelLatency,
       })),
      getModelConnectionStatus: (modelId) => {
        const { modelConnectionStatus } = get();
        return modelConnectionStatus[modelId] || 'disconnected';
      },
      getModelConnectionError: (modelId) => {
        const { modelConnectionErrors } = get();
        return modelConnectionErrors[modelId] || '';
      },
      clearModelConnectionStatus: (modelId) => set((state: SettingsState) => {
        const { [modelId]: _, ...rest } = state.modelConnectionStatus;
        const { [modelId]: __, ...restErr } = state.modelConnectionErrors;
        return { modelConnectionStatus: rest, modelConnectionErrors: restErr };
      }),
      disconnectModel: (modelId) => {
        // 1. 立即更新前端状态（乐观更新）
        set((state: SettingsState) => ({
          manuallyDisconnected: { ...state.manuallyDisconnected, [modelId]: true },
          modelConnectionStatus: { ...state.modelConnectionStatus, [modelId]: 'disconnected' },
          modelConnectionErrors: { ...state.modelConnectionErrors, [modelId]: '' },
        }));
        // 2. 从 runningModels 中移除
        set((state: SettingsState) => ({
          runningModels: state.runningModels.filter((n: string) => n.split(':')[0] !== modelId.split(':')[0]),
        }));
        // 3. 仅对本地 Ollama 模型调用后端卸载 API（释放显存）；云端模型无需卸载
        const target = get().models.find((m: ModelConfig) => m.id === modelId);
        const isLocal = target?.provider === 'ollama' || (target as any)?.provider === 'local';
        if (isLocal) {
          import('@/api/client').then(({ aiClient }) => {
            aiClient.post('/ollama/unload', { model_name: modelId }).catch(() => {});
          });
        }
      },
      connectModel: (modelId) => set((state: SettingsState) => ({
        manuallyDisconnected: { ...state.manuallyDisconnected, [modelId]: false },
      })),
      addRunningModel: (modelName) => set((state: SettingsState) => {
        const base = modelName.split(':')[0];
        if (state.runningModels.some((n: string) => n.split(':')[0] === base)) return state;
        return { runningModels: [...state.runningModels, modelName] };
      }),
      // 分析策略操作
      setAutoAnalyzeUpTo: (autoAnalyzeUpTo) => set({ autoAnalyzeUpTo: Math.max(1, Math.min(autoAnalyzeUpTo || 50, 999)) }),
      setAutoAnalyzeCloud: (autoAnalyzeCloud) => set({ autoAnalyzeCloud }),
      setAiContextEvolutionEnabled: (aiContextEvolutionEnabled) => set({ aiContextEvolutionEnabled }),
      setAiMemoryRecallEnabled: (aiMemoryRecallEnabled) => set({ aiMemoryRecallEnabled }),
      setAiWorkbenchContractEnabled: (aiWorkbenchContractEnabled) => set({ aiWorkbenchContractEnabled }),

      // 功能域-模型映射操作
      // V26.8: 只允许多模态域（封面设计/视频生成）——文本域已删除（跟随全局默认模型），
      // 历史残留的文本域键（writing/market_radar 等）在写入时自动剥离，防幽灵路由复发
      setFeatureModelMapping: (domain, modelId) => set((state: SettingsState) => {
        const VALID_DOMAINS = ['lightweight_inspiration', 'main_creation', 'super_brain', 'cover_design', 'video_gen'];
        if (!VALID_DOMAINS.includes(domain)) {
          console.warn(`[Settings] 功能域 '${domain}' 已废弃（跟随全局默认模型），拒绝写入映射`);
          return {};
        }
        const next = { ...state.featureModelMapping };
        if (modelId === null) {
          delete next[domain];
        } else {
          next[domain] = modelId;
        }
        syncSettingsToBackend(state.models, state.currentModelId, state.marketAnalysisPrompt, state.rankingAnalysisPrompt, state.deconstructPrompt, state.fusionPrompt, state.rankingScanPrompt, next);
        return { featureModelMapping: next };
      }),

      // 自定义斜杠指令操作
      setCustomSlashCommands: (commands) => set({ customSlashCommands: commands }),

      // Prompt 操作（保存时同步到后端配置）
      // ③ 硬约束①：market/ranking 是 Registry 管理字段——置脏后才随 PUT 携带，
      // 保存成功且 Registry 确认落版（sync/unchanged）后由 syncSettingsToBackend 清脏。
      setMarketAnalysisPrompt: (marketAnalysisPrompt) => {
        set((s: SettingsState) => ({ marketAnalysisPrompt, _dirtyPrompts: s._dirtyPrompts.includes('marketAnalysisPrompt') ? s._dirtyPrompts : [...s._dirtyPrompts, 'marketAnalysisPrompt'] }));
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },
      setRankingAnalysisPrompt: (rankingAnalysisPrompt) => {
        set((s: SettingsState) => ({ rankingAnalysisPrompt, _dirtyPrompts: s._dirtyPrompts.includes('rankingAnalysisPrompt') ? s._dirtyPrompts : [...s._dirtyPrompts, 'rankingAnalysisPrompt'] }));
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },
      setDeconstructPrompt: (deconstructPrompt: string) => {
        set({ deconstructPrompt });
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, deconstructPrompt, s.fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },
      setFusionPrompt: (fusionPrompt: string) => {
        set({ fusionPrompt });
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, fusionPrompt, s.rankingScanPrompt, s.featureModelMapping);
      },
      setRankingScanPrompt: (rankingScanPrompt: string) => {
        set({ rankingScanPrompt });
        const s = get();
        syncSettingsToBackend(s.models, s.currentModelId, s.marketAnalysisPrompt, s.rankingAnalysisPrompt, s.deconstructPrompt, s.fusionPrompt, rankingScanPrompt, s.featureModelMapping);
      },
      fetchModels: async () => {
        const state = get();
        // P0-B: 如果已有 fetch 在进行中，等待其完成而不是直接返回
        if (state._fetchModelsInFlight) {
          await waitUntil(() => !get()._fetchModelsInFlight, 5000);
          return;
        }

        if (!state._hasHydrated) {
          await waitUntil(() => get()._hasHydrated, 2000);
        }

        set({ _fetchModelsInFlight: true });
        try {
          const resp = await fetch('/api/ai/model-config');
          if (resp.ok) {
            const data = await resp.json();
            const config = data.data || data;

            // 从后端同步提示词配置（后端为权威源，覆盖 localStorage 旧值）
            // ③ 脏字段保护：本会话编辑中/待落 Registry 的字段不被 hydration 回滚。
            const promptUpdates: Record<string, string> = {};
            const dirtyP = get()._dirtyPrompts || [];
            if (config.rankingAnalysisPrompt && config.rankingAnalysisPrompt !== get().rankingAnalysisPrompt && !dirtyP.includes('rankingAnalysisPrompt')) {
              promptUpdates.rankingAnalysisPrompt = config.rankingAnalysisPrompt;
            }
            if (config.rankingScanPrompt && config.rankingScanPrompt !== get().rankingScanPrompt) {
              promptUpdates.rankingScanPrompt = config.rankingScanPrompt;
            }
            if (config.deconstructPrompt && config.deconstructPrompt !== get().deconstructPrompt) {
              promptUpdates.deconstructPrompt = config.deconstructPrompt;
            }
            if (config.fusionPrompt && config.fusionPrompt !== get().fusionPrompt) {
              promptUpdates.fusionPrompt = config.fusionPrompt;
            }
            if (config.marketAnalysisPrompt && config.marketAnalysisPrompt !== get().marketAnalysisPrompt && !dirtyP.includes('marketAnalysisPrompt')) {
              promptUpdates.marketAnalysisPrompt = config.marketAnalysisPrompt;
            }
            if (Object.keys(promptUpdates).length > 0) {
              set(promptUpdates);
            }

            const serverModelsRaw: Record<string, any>[] = Array.isArray(config.models) ? config.models : [];
            const localModelsRaw: Record<string, any>[] = Array.isArray(config.local_models) ? config.local_models : [];

            const existingIds = new Set(serverModelsRaw.map((m) => normalizeModelName(String(m.id || m.modelId || m.name || ''))));
            const uniqueLocalModels = localModelsRaw.filter((m) => {
              const key = normalizeModelName(String(m.name || m.path || ''));
              return !existingIds.has(key);
            });
            const allServerRaw: Record<string, any>[] = [...serverModelsRaw, ...uniqueLocalModels.map((m) => ({
              id: (m.name || m.path || '') as string,
              name: (m.name || '') as string,
              modelId: (m.name || '') as string,
              provider: 'local' as const,
              baseUrl: '',
              apiKey: '',
              maxTokens: 4096,
              temperature: 1,
              isDefault: false,
            }))];

            const localModels = get().models;
            const curModelId = get().currentModelId;
            // 从后端获取 defaultModelId（后端为权威源）
            const backendDefaultModelId = (config.defaultModelId as string) || null;

            const serverModels: ModelConfig[] = allServerRaw.map((m) => {
              return {
                id: (m.id || '') as string,
                name: (m.name || m.modelId || '') as string,
                provider: (m.provider || 'custom') as ModelConfig['provider'],
                providerId: (m.providerId as string) || undefined,
                providerName: (m.providerName as string) || undefined,
                model: (m.modelId || m.model || '') as string,
                maxTokens: (m.maxTokens as number) || 8192,
                temperature: (m.temperature as number) || 0.7,
                topP: typeof m.topP === 'number' ? m.topP : 0.9,
                frequencyPenalty: typeof m.frequencyPenalty === 'number' ? m.frequencyPenalty : 0,
                presencePenalty: typeof m.presencePenalty === 'number' ? m.presencePenalty : 0,
                isDefault: backendDefaultModelId ? (m.id === backendDefaultModelId) : (curModelId === m.id),
                enabled: m.enabled !== false,
                baseUrl: (m.baseUrl as string) || undefined,
                // P0-A：不再用本地内存明文回填 apiKey；仅保留服务端脱敏值或 undefined
                apiKey: (m.apiKey as string) || undefined,
                apiKeys: Array.isArray(m.apiKeys) ? (m.apiKeys as ModelConfig['apiKeys']) : undefined,
                capabilities: Array.isArray(m.capabilities) ? (m.capabilities as string[]) : undefined,
                contextWindow: typeof m.contextWindow === 'number' ? m.contextWindow : undefined,
                reasoningEfforts: Array.isArray(m.reasoningEfforts) ? (m.reasoningEfforts as string[]) : undefined,
                defaultReasoningEffort: typeof m.defaultReasoningEffort === 'string' ? m.defaultReasoningEffort : undefined,
                imageParams: m.imageParams && typeof m.imageParams === 'object' ? m.imageParams : undefined,
                videoParams: m.videoParams && typeof m.videoParams === 'object' ? m.videoParams : undefined,
                architecture: typeof m.architecture === 'string' ? m.architecture : undefined,
                parameterSchema: m.parameterSchema && typeof m.parameterSchema === 'object' ? m.parameterSchema : undefined,
              };
            });

            if (serverModels.length > 0) {
              const serverIdSet = new Set(serverModels.map((m) => m.id));
              // 后端配置是唯一真源：服务端明确返回了模型列表时，本地缓存里
              // 「服务端已不存在」的云端模型一律视为幽灵模型丢弃。
              // 旧实现只要本地缓存里还有 apiKeys 元数据就保留，导致删掉的模型
              // （甚至清理过的重复商模型）在界面上反复复活。
              // 仅保留本地 Ollama 模型（它们可能还没被写进 model_config）。
              const localOnly = localModels.filter((m: ModelConfig) => {
                if (serverIdSet.has(m.id)) return false;
                return m.provider === 'ollama' || m.provider === 'local';
              });
              const merged = [...serverModels, ...localOnly];

              set({ models: merged });
              const { currentModelId } = get();
              let needSyncDefault = false;
              let newDefaultId: string | null = null;

              if (currentModelId !== null) {
                const exists = merged.some((m) => m.id === currentModelId);
                if (!exists) {
                  // 优先使用后端 defaultModelId，其次 isDefault 标记，再次第一个模型
                  const defaultModel = (backendDefaultModelId && merged.find((m) => m.id === backendDefaultModelId))
                    || merged.find((m) => m.isDefault)
                    || merged[0];
                  if (defaultModel) {
                    set({ currentModelId: defaultModel.id });
                    // 如果后端 defaultModelId 为空，将回退的默认模型同步到后端
                    if (!backendDefaultModelId) {
                      needSyncDefault = true;
                      newDefaultId = defaultModel.id;
                    }
                  }
                }
              } else if (backendDefaultModelId) {
                // currentModelId 为 null 时，尝试从后端恢复
                const exists = merged.some((m) => m.id === backendDefaultModelId);
                if (exists) {
                  set({ currentModelId: backendDefaultModelId });
                }
              } else {
                // currentModelId 和 backendDefaultModelId 都为空，使用第一个可用模型并同步到后端
                if (merged.length > 0) {
                  const firstModel = merged[0];
                  set({ currentModelId: firstModel.id });
                  needSyncDefault = true;
                  newDefaultId = firstModel.id;
                }
              }

              // 异步同步默认模型到后端（确保后续加载时能正确恢复）
              if (needSyncDefault && newDefaultId) {
                const s = get();
                syncSettingsToBackend(
                  s.models, newDefaultId, s.marketAnalysisPrompt,
                  s.rankingAnalysisPrompt, s.deconstructPrompt,
                  s.fusionPrompt, s.rankingScanPrompt,
                  s.featureModelMapping,
                );
              }
            } else {
              // 后端无模型时，清除 localStorage 中无对应文件的 Ollama 本地模型卡片
              const cleaned = localModels.filter((m: ModelConfig) => {
                if (m.provider === 'ollama') {
                  return false;
                }
                return true;
              });
              if (cleaned.length !== localModels.length) {
                set({ models: cleaned });
              }
            }
          }
        } catch (e) {
          console.warn('[useSettingsStore] fetchModels 失败:', e);
        } finally {
          set({ _fetchModelsInFlight: false, isReady: true });
        }
      },
    }),
    {
      name: SETTINGS_STORAGE_KEY,
      // P0-A + v4：清洗历史持久化明文 apiKey，并移除已下线的 7 条旧默认写作指令
      version: 4,
      migrate: (persistedState: unknown, version: number) => {
        if (!persistedState || typeof persistedState !== 'object') return persistedState;
        const stateObj = persistedState as Record<string, unknown>;
        const stripKeyDeep = (models: unknown): unknown => {
          if (!Array.isArray(models)) return models;
          return models.map((m: unknown) => {
            if (m && typeof m === 'object') {
              const copy = { ...(m as Record<string, unknown>) };
              delete copy.apiKey;
              if (Array.isArray(copy.apiKeys)) {
                copy.apiKeys = copy.apiKeys.map((k: unknown) => {
                  if (!k || typeof k !== 'object') return k;
                  const kc = { ...(k as Record<string, unknown>) };
                  delete kc.key;
                  delete kc.keep;
                  delete kc.replace;
                  delete kc.delete;
                  return kc;
                });
              }
              return copy;
            }
            return m;
          });
        };
        let nextCustomCmds = stateObj.customSlashCommands;
        if (version < 4 && Array.isArray(nextCustomCmds)) {
          const legacyKeys = new Set(['plan', 'continue', 'polish', 'humanize', 'outline', 'character', 'audit']);
          nextCustomCmds = nextCustomCmds.filter(
            (c: unknown) => !(c && typeof c === 'object' && legacyKeys.has(String((c as Record<string, unknown>).key || ''))),
          );
        }
        return {
          ...stateObj,
          models: stripKeyDeep(stateObj.models),
          customSlashCommands: nextCustomCmds,
        };
      },
      partialize: (state: SettingsState) => {
        const result: Record<string, any> = {};
        const stateRecord = state as Record<string, any>;
        Object.keys(state).forEach((key) => {
          if (typeof stateRecord[key] !== 'function' && key !== '_hasHydrated' && key !== '_fetchModelsInFlight' && key !== 'isReady' && key !== '_dirtyPrompts') {
            // P0-A：持久化前剥离 models[].apiKey 与 apiKeys[].key 明文、增量标记，
            // 仅保留展示元数据（keyId/maskedKey/label/enabled）
            if (key === 'models') {
              result.models = Array.isArray(state.models)
                ? state.models.map((m: ModelConfig) => {
                    const copy = { ...m };
                    delete copy.apiKey;
                    if (Array.isArray(copy.apiKeys)) {
                      copy.apiKeys = copy.apiKeys.map((k) => {
                        if (!k || typeof k !== 'object') return k;
                        const kc = { ...k };
                        delete kc.key;
                        delete kc.keep;
                        delete kc.delete;
                        return kc;
                      });
                    }
                    return copy;
                  })
                : state.models;
            } else {
              result[key] = stateRecord[key];
            }
          }
        });
        return result as SettingsState;
      },
      merge: (persistedState: any, currentState: SettingsState): SettingsState => {
        const cur = currentState;
        const per = (persistedState || {}) as Record<string, any>;
        const merged: any = { ...cur, ...per };
        Object.keys(cur).forEach((key) => {
          if (typeof (cur as any)[key] === 'function') {
            merged[key] = (cur as any)[key];
          }
        });
        /* T-469 主题三档迁移：
           老持久化里只有两档 theme（dark|light），没有 themeMode。
           · 存储里写了 themeMode（新版本写过的）→ 用它，并重算 theme；
           · 只有老的 theme → **把它当成显式选择保住**（"不许把人的选择重置成 system"）；
           · 连 theme 都没有（新装 / 清过站点数据）→ 落到默认 system。
           重算 theme 的原因：持久化的 theme 是上次的「结果」，而 system 模式下
           系统偏好可能已经变了（换主题、跨机器同步），必须按此刻的偏好重新解析。 */
        const persistedMode: ThemeMode = isThemeMode(per?.themeMode)
          ? (per.themeMode as ThemeMode)
          : isThemeMode(per?.theme)
            ? (per.theme as ThemeMode)
            : THEME_MODE_DEFAULT;
        merged.themeMode = persistedMode;
        merged.theme = resolveThemeMode(persistedMode, systemPrefersDark());
        merged.uiDensity = isUiDensity(per?.uiDensity) ? per.uiDensity : UI_DENSITY_DEFAULT;
        merged.worldBackdropEnabled = typeof per?.worldBackdropEnabled === 'boolean' ? per.worldBackdropEnabled : true;

        // V26.8: 只保留多模态域映射——历史文本域键（writing/market_radar 等）剥离，
        // 防止被删模型的功能域映射经持久化复活引发幽灵路由
        const persistedMapping = (per?.featureModelMapping ?? cur.featureModelMapping ?? {}) as Record<string, string>;
        const validDomains = ['lightweight_inspiration', 'main_creation', 'super_brain', 'cover_design', 'video_gen'];
        const cleanedMapping: Record<string, string> = {};
        validDomains.forEach((d) => {
          if (persistedMapping[d]) cleanedMapping[d] = persistedMapping[d];
        });
        merged.featureModelMapping = cleanedMapping;
        merged.customSlashCommands = Array.isArray(per?.customSlashCommands) && per.customSlashCommands.length > 0
          ? per.customSlashCommands
          : cur.customSlashCommands;
        // P0-A：merge 时同步剥离 apiKey 明文与 apiKeys[].key 明文/增量标记，并依据 apiKeys 池判断幽灵模型
        const stripApiKey = (models: unknown) => Array.isArray(models)
          ? models.map((m: unknown) => {
              if (!m || typeof m !== 'object') return m;
              const c = { ...(m as Record<string, unknown>) };
              delete c.apiKey;
              if (Array.isArray(c.apiKeys)) {
                c.apiKeys = c.apiKeys.map((k: unknown) => {
                  if (!k || typeof k !== 'object') return k;
                  const kc = { ...(k as Record<string, unknown>) };
                  delete kc.key;
                  delete kc.keep;
                  delete kc.replace;
                  delete kc.delete;
                  return kc;
                });
              }
              return c;
            })
          : models;
        const strippedPersistedModels = stripApiKey(per?.models);
        merged.models = Array.isArray(strippedPersistedModels)
          ? (strippedPersistedModels as Record<string, unknown>[]).filter((m) => {
              if (Array.isArray(m.apiKeys) && m.apiKeys.length > 0) return true;
              if (m.provider === 'ollama' || m.provider === 'local') return true;
              return false; // 过滤无 API Key 的云端幽灵模型
            })
          : stripApiKey(cur.models);
        // T-473：覆盖表只接受「id -> 非空字符串」。老存档里没有这个键、或被人手改成
        // 别的东西时退回空表（= 全部默认），不让脏数据把快捷键派发打崩。
        const rawOverrides = per?.shortcutOverrides;
        const cleanOverrides: Record<string, string> = {};
        if (rawOverrides && typeof rawOverrides === 'object' && !Array.isArray(rawOverrides)) {
          for (const [id, combo] of Object.entries(rawOverrides as Record<string, unknown>)) {
            if (typeof combo === 'string' && combo.trim()) cleanOverrides[id] = combo.trim();
          }
        }
        merged.shortcutOverrides = cleanOverrides;
        // 如果 currentModelId 指向被过滤掉的幽灵模型，使用第一个可用模型
        const mergedModels = (merged.models as ModelConfig[]) || [];
        if (merged.currentModelId && mergedModels.length > 0) {
          const modelExists = mergedModels.some((m) => m.id === merged.currentModelId);
          if (!modelExists) {
            merged.currentModelId = mergedModels[0].id;
          }
        }
        // 已下线项：把老用户 localStorage 里留下的孤儿键清掉，
        // 否则它们会被 merge 一直带着走（没人读，但永远占着持久化存储）。
        // 桌宠/AI 伙伴（9 个） + 编辑器字号/行距/自动降级/AI 面板折叠/灵感箱解构提示词（5 个）。
        for (const dead of [
          'selectedCompanionId', 'companionAnimationEnabled', 'companionIdleEventsEnabled',
          'companionInteractionEnabled', 'companionMotionMode', 'petV4Enabled',
          'vpetInteractionEnabled', 'vpetWorkFoodEnabled',
          'editorFontSize', 'editorLineHeight', 'autoFallbackEnabled',
          'aiPanelCollapsed', 'cartDeconstructPrompt',
        ]) {
          delete (merged as Record<string, unknown>)[dead];
        }
        return merged;
      },
      onRehydrateStorage: () => {
        return (state) => {
          state?._setHasHydrated(true);
        };
      },
    }
  )
);

/* T-469 系统主题跟随：只在选择是 system 时才改 theme，显式 light/dark 一律不动（验收 b）。
   监听器挂一次即够（store 是模块级单例）；jsdom 里 matchMedia 可能不存在，故全部有守卫。 */
if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
  try {
    const mql = window.matchMedia('(prefers-color-scheme: dark)');
    const onSystemSchemeChange = (event: MediaQueryListEvent | { matches: boolean }) => {
      useSettingsStore.getState().syncThemeWithSystem(event.matches === true);
    };
    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', onSystemSchemeChange);
    } else if (typeof (mql as unknown as { addListener?: (fn: typeof onSystemSchemeChange) => void }).addListener === 'function') {
      // Safari < 14 只有已废弃的 addListener
      (mql as unknown as { addListener: (fn: typeof onSystemSchemeChange) => void }).addListener(onSystemSchemeChange);
    }
    (window as any).__settingsThemeMediaQuery = mql;
  } catch (e) {
    console.warn('[useSettingsStore] 系统主题监听注册失败:', e);
  }
}

/* color-scheme 跟随：首帧脚本把它写成 documentElement 的**内联** style（优先级高于样式表），
   所以运行期切换主题必须同步盖掉它，否则浅色下滚动条/表单控件还停在深色。
   App.tsx 只同步 data-theme 与 .dark（那两行不在本单范围），color-scheme 在这里补齐。 */
if (typeof document !== 'undefined') {
  const syncColorScheme = (theme: ResolvedTheme) => {
    document.documentElement.style.colorScheme = theme;
  };
  syncColorScheme(useSettingsStore.getState().theme);
  useSettingsStore.subscribe((state, prevState) => {
    if (state.theme !== prevState.theme) syncColorScheme(state.theme);
  });
}

// Expose store for Playwright debugging (dev/test only)
if (typeof window !== 'undefined' && import.meta.env.DEV) {
  (window as any).__settingsStore = useSettingsStore;
}

/**
 * 切换默认模型并自动唤醒本地模型
 * 所有模型切换场景统一使用此函数
 */
export const switchAndWakeModel = (modelId: string) => {
  const store = useSettingsStore.getState();
  store.setCurrentModel(modelId);

  const target = store.models.find(m => m.id === modelId);
  const isLocal = target?.provider === 'ollama' || (target as any)?.provider === 'local';
  if (!isLocal) return;

  const isRunning = store.runningModels.some(
    (n: string) => n.toLowerCase().replace(/[^a-z0-9]/g, '') === (target?.model || modelId).toLowerCase().split(':')[0].replace(/[^a-z0-9]/g, '')
  );
  if (!isRunning) {
    store.addRunningModel(modelId);
    fetch('/api/health/test-llm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model_name: modelId }),
    }).catch(() => {});
  }
};
