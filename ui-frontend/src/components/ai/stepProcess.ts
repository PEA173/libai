/**
 * 步骤进程状态机 —— 按 DeepSeek Harness 的 `message.stepProcess*` 原样复刻。
 *
 * 来源：DSH app.asar 的 `dsh-client-ui-chat/lib/client.js`，其中定义了
 * **13 种步骤类型 × 3 个阶段（prepare / running / done）** 的文案表，
 * 以及 kind → icon 映射与合并规则（joinTwo / sharedPrefix / more）。
 *
 * 为什么要有这个文件（2026-10-21 用户反馈）：
 *   「思考过程内容在执行时看不到」「模型的回答过程中的组件显示完全没按照 deepseek harness」
 *   「徽标状态机给我重构，也按照 deepseek harness 的徽标状态机做」
 * 我之前自创了 `used / attempted-empty / attempted-no-link` 三态徽标，那是**臆造**的。
 * DSH 的真实模型是「按工具类型分阶段」：准备搜索网页 → 正在搜索网页 → 已搜索网页。
 * 这里按 DSH 的原文文案与合并规则实现，供 AI 面板统一消费。
 */
import type { IconName } from '../../design-system/icons';

/** DSH stepProcess 的 13 种步骤类型 */
export type StepKind =
  | 'thinking'
  | 'read'
  | 'readImage'
  | 'write'
  | 'search'
  | 'edit'
  | 'commands'
  | 'code'
  | 'webSearch'
  | 'webFetch'
  | 'subagents'
  | 'plan'
  | 'questions'
  | 'tools';

/** 三种阶段（DSH 用 prepare / 进行时 / done） */
export type StepPhase = 'prepare' | 'running' | 'done';

/**
 * kind → 图标。DSH 用自家图标库（IconBrowse/IconSearch/IconEdit/IconApi/
 * IconCode/IconGlobe/IconAgentPreset/IconPlan/IconQuestion/IconSparkle），
 * 这里映射到本设计系统里语义最近的图标。
 */
export const STEP_ICON: Record<StepKind, IconName> = {
  thinking: 'brain',
  read: 'book',
  readImage: 'image',
  write: 'file-plus',
  search: 'search',
  edit: 'edit',
  commands: 'command',
  code: 'cpu',
  webSearch: 'globe',
  webFetch: 'compass',
  subagents: 'users',
  plan: 'list',
  questions: 'help',
  tools: 'sparkles',
};

/**
 * kind × phase → 文案。**逐字取自 DSH 中文语言包**，不要改写成自己的说法。
 */
export const STEP_TEXT: Record<StepKind, Record<StepPhase, string>> = {
  thinking: { prepare: '准备分析请求', running: '正在分析请求', done: '已完成分析' },
  read: { prepare: '准备读取文件', running: '正在读取文件', done: '已读取文件' },
  readImage: { prepare: '准备读取图片', running: '正在读取图片', done: '已读取图片' },
  write: { prepare: '准备写入文件', running: '正在写入文件', done: '已写入文件' },
  search: { prepare: '准备搜索代码', running: '正在搜索代码', done: '已搜索代码' },
  edit: { prepare: '准备编辑文件', running: '正在编辑文件', done: '修改了文件' },
  commands: { prepare: '准备运行命令', running: '正在运行命令', done: '执行了命令' },
  code: { prepare: '准备运行代码', running: '正在运行代码', done: '运行了代码' },
  webSearch: { prepare: '准备搜索网页', running: '正在搜索网页', done: '已搜索网页' },
  webFetch: { prepare: '准备访问网页', running: '正在访问网页', done: '已访问网页' },
  subagents: { prepare: '准备协调子智能体', running: '正在协调子智能体', done: '已协调子智能体' },
  plan: { prepare: '准备更新计划', running: '正在更新计划', done: '更新了计划' },
  questions: { prepare: '准备提问', running: '等待你的操作', done: '向用户提出了问题' },
  tools: { prepare: '准备调用工具', running: '正在调用工具', done: '已调用工具' },
};

/** DSH 合并规则里的共享前缀（done 阶段多数文案以「已」开头） */
const SHARED_PREFIX = '已';

export function stepText(kind: StepKind, phase: StepPhase): string {
  return STEP_TEXT[kind]?.[phase] ?? kind;
}

/**
 * 把工具调用状态映射到阶段。
 * pending/pending_confirm → 准备；running/starting/searching → 进行中；其余（success/error）→ 完成。
 * 注意：**error 也算「完成」**（DSH 只区分阶段，不把失败藏起来或另立状态）。
 */
export function stepPhaseFromStatus(status?: string): StepPhase {
  const s = (status || '').toLowerCase();
  if (s === 'pending' || s === 'pending_confirm') return 'prepare';
  if (s === 'running' || s === 'starting' || s === 'searching') return 'running';
  return 'done';
}

/**
 * 多步合并（复刻 DSH 的 joinTwo / sharedPrefix / more）：
 *   1 步 → 原文
 *   2 步 → 「已读取文件并搜索网页」（剥掉共享的「已」再并）
 *   3+ 步 → 「已读取文件等 3 项」
 */
export function mergeStepTexts(phase: StepPhase, kinds: StepKind[]): string {
  const texts = kinds.map((k) => stepText(k, phase)).filter(Boolean);
  if (texts.length === 0) return '';
  if (texts.length === 1) return texts[0];

  const strip = (list: string[]) =>
    list.length > 1 && list.every((t) => t.startsWith(SHARED_PREFIX))
      ? { prefix: SHARED_PREFIX, rest: list.map((t) => t.slice(SHARED_PREFIX.length)) }
      : { prefix: '', rest: list };

  const { prefix, rest } = strip(texts);
  if (rest.length === 2) return `${prefix}${rest[0]}并${rest[1]}`;
  return `${prefix}${rest[0]}等 ${rest.length} 项`;
}

/**
 * 由一步「做完了什么」反推该用哪个 kind —— 供后端工具名映射到 DSH 类型。
 * 匹配不上的落到 `tools`（DSH 也有这个兜底类型）。
 */
export function stepKindFromToolName(toolName?: string): StepKind {
  const n = (toolName || '').toLowerCase();
  if (!n) return 'tools';
  // 顺序很重要：先判「读取网页」的**具体**名字，再判 `reach_` 这类**通用**前缀。
  // 否则 reach_web_read 会先命中 reach_ 被错判成 webSearch（被本文件的单测抓到过）。
  if (n.includes('web_read') || n.includes('web_fetch') || n.includes('page_fetch') || n.includes('browser')) return 'webFetch';
  if (n.includes('web_search') || n.includes('websearch') || n.startsWith('reach_') || n.includes('exa_search')) return 'webSearch';
  if (n.includes('hybrid_search') || n.includes('search_knowledge') || n.includes('kb_search')) return 'search';
  if (n.includes('read_chapter') || n.includes('read_') || n.includes('query_novels') || n.includes('query_chapters')) return 'read';
  if (n.includes('image') || n.includes('cover') || n.includes('draw')) return 'readImage';
  if (n.includes('save_') || n.includes('write') || n.includes('create_')) return 'write';
  if (n.includes('update_') || n.includes('edit') || n.includes('patch')) return 'edit';
  if (n.includes('terminal') || n.includes('run_command') || n.includes('shell')) return 'commands';
  if (n.includes('subagent') || n.includes('agent') || n.includes('delegate')) return 'subagents';
  if (n.includes('plan') || n.includes('outline')) return 'plan';
  if (n.includes('question') || n.includes('ask_user') || n.includes('confirm')) return 'questions';
  return 'tools';
}
