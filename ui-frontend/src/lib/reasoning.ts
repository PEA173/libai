/**
 * 深度思考 / 推理强度 —— 全站唯一语义源（T-018c）
 *
 * 口径（用户 2026-10-23 决定）：
 * - 声明优先：模型声明了 reasoningEfforts → 可选档位**只有**声明内的值，声明之外一律丢弃；
 * - 未声明（键缺失 / 空数组）：通用档位 low/medium/high 是**正式来源**（不再是兜底），
 *   用户显式选择后随请求透传 reasoning_effort；
 * - 默认不选：未选择 = 空 = 不发送 reasoning_effort，界面首项就是「默认」，
 *   绝不自动替用户选 medium/high（旧版「深度思考」布尔开关也不再自动带上档位）；
 * - 通用档位不含 max：max 只在声明过它的路由上原样发出，其它网关会降级为 high，
 *   放进通用集合等于让界面显示一个永不原样发出的档位；
 * - 关闭（off）只表示不思考，始终隐式可用。
 *
 * 这里只做「档位 → 标签 / 默认值解析」，不负责发请求。
 */

import { AUTO_EFFORT, resolveAutoThinkEffort, resolveEffortSupport } from './effortSupport';

export type ReasoningEffort = 'off' | 'low' | 'medium' | 'high' | 'max';

/** 「默认（不指定）」的取值 = 空串 = 请求里不带 reasoning_effort */
export const REASONING_UNSET_VALUE = '';
/** 「默认」的展示文案（AIModelControl 未声明分支的首项）——T-211：不再写「不指定」 */
export const REASONING_UNSET_LABEL = '默认';
/** 菜单项的 key（antd Menu 不接受空串 key，只用于渲染层） */
export const REASONING_UNSET_KEY = '__reasoning_unset__';

export const REASONING_LEVELS: Array<{ value: ReasoningEffort; label: string; desc: string }> = [
  { value: 'off', label: '关闭', desc: '不做深度思考，首字最快' },
  { value: 'low', label: '低', desc: '轻量思考，适合日常问答' },
  { value: 'medium', label: '中', desc: '速度与深度平衡' },
  { value: 'high', label: '高', desc: '完整深度推演，适合复杂创作任务' },
  { value: 'max', label: '极高', desc: '最大推理预算，最慢但最稳' },
];

export const REASONING_LEVEL_VALUES: ReasoningEffort[] = REASONING_LEVELS.map((l) => l.value);

/* ────────────────────── 四档 → 请求里到底发什么（T-355）──────────────────────
 * 实测口径（docs/T-343-思考强度合并与生效核查.md §3、docs/T-355-思考强度界限.md）：
 * 这台模型**不按 reasoning_effort 调推理量**，真正生效的是 chat_template_kwargs.thinking
 * 这个二值开关。所以四档的差别只可能来自两处：
 *   ① thinking true/false（开关，模型真的认）；
 *   ② 附在系统提示里的一句要求（提示层面的差别，不是模型原生档位）。
 * 界面说明必须照这个口径写，不许把 ② 说成"模型档位"。
 */
export interface SendThinkingPlan {
  /** 仍然照发的 reasoning_effort（上游认这个字段，但它不决定思考量；空串 = 不发） */
  effort: ReasoningEffort | '';
  /** 请求里的 chat_template_kwargs.thinking（后端按 enable_thinking 注入）—— 真正生效的开关 */
  thinking: boolean;
  /** 附在系统提示前面的那句话；空串 = 不加（提示层面的差别，不是模型原生档位） */
  hint: string;
}

/** 中档的附加提示：先列要点再作答 */
export const THINKING_HINT_MEDIUM =
  '作答前请先列出要点，再展开作答；要点用短句，不要复述问题。';
/** 高档的附加提示：列要点 + 自查一遍再作答 */
export const THINKING_HINT_HIGH =
  '作答前请先列出要点；写完后自查一遍（是否答全、是否有明显漏洞），再给出最终答案。';

/** 档位 → thinking 开关 + 附加提示（唯一真源；界面与发送路径都从这里取） */
export const THINKING_LADDER: Record<ReasoningEffort, { thinking: boolean; hint: string }> = {
  off: { thinking: false, hint: '' },
  low: { thinking: true, hint: '' },
  medium: { thinking: true, hint: THINKING_HINT_MEDIUM },
  high: { thinking: true, hint: THINKING_HINT_HIGH },
  max: { thinking: true, hint: THINKING_HINT_HIGH },
};

/**
 * 一次请求实际要发的思考参数 —— 发送路径唯一入口（api/ai.ts 的两条路径都调它）。
 *
 * · 选了某一档：thinking 与附加提示查 THINKING_LADDER（四档的差别就在这里，file:line 见文档）；
 * · 选「自动」：想不想由判定给（autoThink）；落不成本模型支持的档位**不影响**开关，
 *   附加提示按「中」那一档给（任务书：命中"想"时用"中"的附加提示）；
 * · 没选择（空串）：不思考、不加提示 —— 与历史行为一致。
 */
export function resolveSendThinking(
  model: {
    reasoningEfforts?: string[];
    defaultReasoningEffort?: string;
    provider?: string;
  } | null | undefined,
  selected: string,
  autoThink?: boolean | null,
): SendThinkingPlan {
  const effort = resolveReasoningEffort(model, selected, false, autoThink);
  if (selected === AUTO_EFFORT) {
    const thinking = autoThink === true;
    return { effort, thinking, hint: thinking ? THINKING_HINT_MEDIUM : '' };
  }
  if (!effort) return { effort: '', thinking: false, hint: '' };
  const row = THINKING_LADDER[effort] ?? THINKING_LADDER.off;
  return { effort, thinking: row.thinking, hint: row.hint };
}

/** 模型声明里允许出现的思考档位（off 由界面隐式提供，不写进模型配置） */
export const REASONING_CONFIG_VALUES: ReasoningEffort[] = ['low', 'medium', 'high', 'max'];

/**
 * 未声明档位模型的通用档位 —— **正式来源**（T-018c），与后端
 * `llm_helper.GENERIC_REASONING_EFFORTS` 逐项同值；不含 off / max。
 */
export const GENERIC_REASONING_OPTIONS: ReasoningEffort[] = ['low', 'medium', 'high'];

/**
 * 未声明档位模型的完整菜单：首项「默认」= 不发送 reasoning_effort，
 * 其余为通用档位。AIModelControl 与任何需要通用档位的地方都从这里取，避免各写一套。
 */
export const GENERIC_REASONING_MENU: Array<{ value: string; label: string }> = [
  { value: REASONING_UNSET_VALUE, label: REASONING_UNSET_LABEL },
  ...GENERIC_REASONING_OPTIONS.map((value) => ({ value, label: `${reasoningLevelLabel(value)} (${value})` })),
];

export function isReasoningEffort(value: unknown): value is ReasoningEffort {
  return typeof value === 'string' && (REASONING_LEVEL_VALUES as string[]).includes(value);
}

export function reasoningLevelLabel(value: string): string {
  return REASONING_LEVELS.find((l) => l.value === value)?.label || value;
}

/** 模型声明里合法的思考档位（不含 off）；未声明返回空数组 */
export function getModelReasoningOptions(model: { reasoningEfforts?: string[] } | null | undefined): string[] {
  if (!Array.isArray(model?.reasoningEfforts)) return [];
  return model.reasoningEfforts.filter((e): e is string => REASONING_CONFIG_VALUES.includes(e as ReasoningEffort));
}

/**
 * 实际可选择的档位：声明优先；未声明的模型给通用档位（正式来源，不是兜底）。
 * 没有模型（null / undefined）时返回空数组——没有对象就没有档位可言。
 */
export function getEffectiveReasoningOptions(model: { reasoningEfforts?: string[] } | null | undefined): string[] {
  const declared = getModelReasoningOptions(model);
  return declared.length > 0 ? declared : (model ? [...GENERIC_REASONING_OPTIONS] : []);
}

/** 当前模型是否声明过推理档位（用于选择器里的诚实提示，不用于禁用） */
export function hasDeclaredReasoningOptions(model: { reasoningEfforts?: string[] } | null | undefined): boolean {
  return getModelReasoningOptions(model).length > 0;
}

/** 未声明档位模型当前是否处于「默认」态（空 / off / 集合外都算未选） */
export function isGenericReasoningUnset(selected: string): boolean {
  return !GENERIC_REASONING_OPTIONS.includes(selected as ReasoningEffort);
}

/**
 * 解析一次请求实际使用的推理强度。
 *
 * 声明了档位的模型（历史口径不变）：显式选择（且在声明内）→ 模型默认档位 → off。
 * 未声明的模型（T-018c）：只有显式选中通用档位才生效；未选择 / max / 未知值 → off，
 * 即不发送 reasoning_effort（不再回退旧版布尔开关自动带上 high）。
 */
export function resolveReasoningEffort(
  model: {
    reasoningEfforts?: string[];
    defaultReasoningEffort?: string;
    provider?: string;
  } | null | undefined,
  selected: string,
  legacyThinkingEnabled: boolean,
  /** 「自动」这次的判定结论（true=想 / false=不想 / undefined=还没判，按不想发） */
  autoThink?: boolean | null,
): ReasoningEffort {
  const declared = getModelReasoningOptions(model);

  // 「自动」（T-355）：结论由发送路径的规则表当场给出（lib/autoThinking.judgeForSend），
  // 这里只把它落成"实际发什么"：想 ⇒ 该模型能给的"中"（含中档附加提示），不想 ⇒ off。
  // 没有结论（还没判过）按不想发 —— 与规则表 R5 的兜底同口径。
  if (selected === AUTO_EFFORT) {
    if (autoThink !== true) return 'off';
    const support = resolveEffortSupport({ provider: model?.provider, declared: model?.reasoningEfforts });
    const effort = resolveAutoThinkEffort(support.levels);
    // 一档都不支持时 effort 为空串（不发档位），但「想」这件事不因此打折：
    // thinking 开关在 resolveSendThinking 里独立决定（开关 ≠ 档位）。
    return effort === '' ? 'off' : effort;
  }

  if (declared.length > 0) {
    if (selected === 'off') return 'off';
    if (selected && declared.includes(selected)) return selected as ReasoningEffort;
    const fallback = model?.defaultReasoningEffort;
    if (fallback && declared.includes(fallback)) return fallback as ReasoningEffort;
    return 'off';
  }

  // 没有模型对象：维持旧口径（不凭空替某个模型选档位）
  if (!model) return legacyThinkingEnabled ? 'high' : 'off';
  // 未声明档位：默认不选 = 不发送
  if (selected === 'off') return 'off';
  if (selected && GENERIC_REASONING_OPTIONS.includes(selected as ReasoningEffort)) {
    return selected as ReasoningEffort;
  }
  return 'off';
}
