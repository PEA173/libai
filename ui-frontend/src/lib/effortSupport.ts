/**
 * 思考强度能力解析 —— 全站唯一真源（T-235）
 *
 * 解决的问题：判定服务只会给三档 low/high/max，但供应商与模型并不都接受这些值。
 * 硬红线：**绝不把模型未声明的强度发给它**。所以"能不能发"必须先解析出来，
 * 解析不到就不参与自动（levels 为空 = 该模型不能调思考强度，不是"用默认顶上"）。
 *
 * 查询顺序（先准后宽）：
 *   1. model   —— 模型自身声明（model_config.json 的 reasoningEfforts，后端同一字段名）
 *   2. catalog —— 目录数据（/api/ai/models 下发的 reasoning_efforts 索引）
 *   3. family  —— 内置家族表（只放"确定接受这三档"的家族；其余一律空集）
 *   4. none    —— levels: []，不参与自动
 *
 * 与后端门禁同口径：backend/app/core/llm_helper.py 的 GENERIC_REASONING_EFFORTS = low/medium/high，
 * 未声明档位的模型只放行这三档；max 只有声明过它的路由才原样发出。
 *
 * 本文档里的"强度"= 想多久（low/medium/high/max）；与"权限"（仅可查看/工作区内修改/完全权限）
 * 是两个不同的轴，界面用词不许交叉。
 */

import {
  EFFORT_PROBE_BINARY_CONCLUSION,
  EFFORT_PROBE_FAILED,
  EFFORT_PROBE_MULTI_CONCLUSION,
  EFFORT_PROBE_RUNNING,
  EFFORT_PROBE_TIMEOUT_CONCLUSION,
  EFFORT_PROBE_UNDETECTED,
} from '@/design-system/copy/plainCopy';

export type EffortLevel = 'low' | 'medium' | 'high' | 'max';

/** 档位从低到高，唯一排序源 */
export const EFFORT_LEVELS: EffortLevel[] = ['low', 'medium', 'high', 'max'];

/** 判定服务给的强度（它只认这三档） */
export type JudgeTier = 'low' | 'high' | 'max';

export type EffortSource = 'model' | 'catalog' | 'family' | 'none';

export interface EffortSupport {
  levels: EffortLevel[];
  source: EffortSource;
}

/** 「自动」在选择器里的取值（只用于界面/设置，绝不是发给模型的 effort） */
export const AUTO_EFFORT = 'auto';

/**
 * 内置家族表：只登记**确定接受 low/medium/high** 的家族。
 * 不在这里的家族（含 custom / 未知供应商）一律给空集 —— 宁可让「自动」不出现，
 * 也不发一个服务商可能拒收的值。
 */
const FAMILY_EFFORTS: Record<string, EffortLevel[]> = {
  deepseek: ['low', 'medium', 'high'],
  nvidia: ['low', 'medium', 'high'],
  agnes: ['low', 'medium', 'high'],
};

export function familyEfforts(provider: string | null | undefined): EffortLevel[] {
  const key = String(provider || '').trim().toLowerCase();
  if (!key) return [];
  for (const family of Object.keys(FAMILY_EFFORTS)) {
    if (key === family || key.startsWith(family + '-') || key.startsWith(family + '_')) {
      return [...FAMILY_EFFORTS[family]];
    }
  }
  return [];
}

/** 过滤 + 去重 + 按 EFFORT_LEVELS 排序；非法值直接丢（不再"猜"） */
export function normalizeLevels(raw: unknown): EffortLevel[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  for (const item of raw) {
    const value = String(item ?? '').trim().toLowerCase();
    if ((EFFORT_LEVELS as string[]).includes(value)) seen.add(value);
  }
  return EFFORT_LEVELS.filter((level) => seen.has(level));
}

export interface EffortSupportInput {
  provider?: string | null;
  modelId?: string | null;
  /** 模型自身声明（model_config.json / store 里的 reasoningEfforts） */
  declared?: unknown;
  /** 目录数据（/api/ai/models 的 reasoning_efforts） */
  catalog?: unknown;
}

/**
 * 一个模型到底支持哪些思考强度。
 * 模型自身声明优先；没有声明看目录；目录也没有看家族表；都没有 = 不能调（levels: []）。
 */
export function resolveEffortSupport(input: EffortSupportInput): EffortSupport {
  const declared = normalizeLevels(input.declared);
  if (declared.length > 0) return { levels: declared, source: 'model' };
  const catalog = normalizeLevels(input.catalog);
  if (catalog.length > 0) return { levels: catalog, source: 'catalog' };
  const family = familyEfforts(input.provider);
  if (family.length > 0) return { levels: family, source: 'family' };
  return { levels: [], source: 'none' };
}

/** 「自动」能不能在这个模型上出现：支持至少一档才出现 */
export function supportsAutoThinking(input: EffortSupportInput): boolean {
  return resolveEffortSupport(input).levels.length > 0;
}

export interface TierMapping {
  /** 实际发给模型的强度；空串 = 不发送（保持用户原值） */
  effort: EffortLevel | '';
  /** 需要让用户知道的原因（人话）；null = 判定值原样发出 */
  note: string | null;
}

/**
 * 判定结果 → 该模型真实支持的强度。**任何分支都不会返回 levels 之外的值**。
 *
 * · levels 为空：不参与自动，effort 空串（保持用户原值）
 * · 只有一个档：自动 = 固定那一档
 * · 判定值超出该模型：落到它支持的最高一档，并给一句原因
 * · 判定值低于该模型最低档：落到最低档，同上（"最高不超过它"退化成最低可用）
 */
export function mapTierToEffort(tier: JudgeTier | string, levels: EffortLevel[]): TierMapping {
  if (levels.length === 0) {
    return { effort: '', note: '该模型不支持思考强度调节' };
  }
  if (levels.length === 1) {
    return { effort: levels[0], note: '该模型只有一个思考强度' };
  }
  const wanted = String(tier || '').trim().toLowerCase();
  if ((levels as string[]).includes(wanted)) {
    return { effort: wanted as EffortLevel, note: null };
  }
  const wantedIndex = EFFORT_LEVELS.indexOf(wanted as EffortLevel);
  if (wantedIndex === -1) {
    return { effort: levels[levels.length - 1], note: '没有拿到判定结果，按该模型最高一档发送' };
  }
  const atOrBelow = levels.filter((level) => EFFORT_LEVELS.indexOf(level) <= wantedIndex);
  if (atOrBelow.length > 0) {
    return { effort: atOrBelow[atOrBelow.length - 1], note: '判定的强度超出该模型，已按它支持的最高一档发送' };
  }
  return { effort: levels[0], note: '判定的强度低于该模型的最低一档，已按它支持的最低一档发送' };
}

/* ────────────────────────── 「自动」→ 实际发哪一档 ──────────────────────────
 * T-355：判定本身在 lib/autoThinking.ts（本机规则表，同步、可测、有「为什么」）。
 * 本文件只负责把"想 / 不想"落成该模型**真的支持**的档位，绝不发未声明的值。
 */

/**
 * 「自动」判定为"想"时，实际发哪一档：
 * · 有该模型的声明集且含 medium → 发 medium（与"中"的附加提示配套）；
 * · 不含 medium → 发它支持的最高一档（不硬塞一个它可能拒收的值）；
 * · 一档都不支持 → 空串（不发 reasoning_effort；thinking 开关仍由判定决定）。
 */
export function resolveAutoThinkEffort(levels: EffortLevel[]): EffortLevel | '' {
  if (levels.length === 0) return '';
  if (levels.includes('medium')) return 'medium';
  return levels[levels.length - 1];
}

/* ───────────────── T-358 按模型分流：探针结论 → 界面显示几档 ─────────────────
 * 背景（docs/T-355-思考强度界限.md）：thinking 开/关是硬差别，但很多模型的低/中/高
 * 只在噪声里浮沉 —— 一律摆四档就是假档位。方案 C：每个模型先跑一次小探针（后端
 * core/effort_probe.py），按结论决定界面显示几档；没探过时按模型声明保守显示。
 *
 * 三个结论 → 三种档位集合（本文件是唯一真源，界面只渲染它的结果）：
 *   multi   ⇒ 关闭 / 低 / 中 / 高 / 自动（声明过的按声明）
 *   binary  ⇒ 关闭 / 想 / 自动（「想」用 low 承载：thinking on、无附加提示）
 *   unknown ⇒ 有声明照声明；没声明就只给 关闭 / 想 / 自动，并提示可以检测一次
 */

export type EffortVerdict = 'binary' | 'multi' | 'unknown';

/**
 * 「想」这一档在内部用 low 承载 —— lib/reasoning.ts 的 THINKING_LADDER 里
 * low = { thinking: true, hint: '' }，正是"想，但不附加任何提示要求"。
 * 绝不为此新增一个会被发到上游的取值：发出去的仍然只有低/中/高。
 */
export const THINK_ONLY_LEVEL: EffortLevel = 'low';

/** 判定为 multi 但模型没声明档位时给的三档（与后端通用档位同口径，不含 max） */
export const GENERIC_MULTI_LEVELS: EffortLevel[] = ['low', 'medium', 'high'];

/** 探针结论已经很久了，允许重测（避免同一个结论付两次成本，也不至于永远不能重测） */
export const EFFORT_PROBE_RERUN_MS = 60 * 60 * 1000;

export function normalizeEffortVerdict(raw: unknown): EffortVerdict {
  const value = String(raw ?? '').trim().toLowerCase();
  if (value === 'multi' || value === 'binary') return value;
  return 'unknown';
}

export interface EffortLadder {
  verdict: EffortVerdict;
  /** 可渲染的档位（不含「自动」与「关闭」） */
  levels: EffortLevel[];
  /** true = 只给一档，界面上写「想」 */
  thinkOnly: boolean;
  /** 这组档位从哪来：探针结论 / 模型声明（未检测时的保守渲染） */
  source: 'probe-multi' | 'probe-binary' | 'declared' | 'undetermined';
}

export function resolveEffortLadder(input: {
  verdict?: unknown;
  declared?: unknown;
  /** 目录数据（模型列表端点下发的档位索引） */
  catalog?: unknown;
}): EffortLadder {
  const verdict = normalizeEffortVerdict(input?.verdict);
  const fromModel = normalizeLevels(input?.declared);
  const declared = fromModel.length > 0 ? fromModel : normalizeLevels(input?.catalog);

  if (verdict === 'multi') {
    const levels = declared.length > 0 ? declared : [...GENERIC_MULTI_LEVELS];
    return { verdict, levels, thinkOnly: false, source: 'probe-multi' };
  }
  if (verdict === 'binary') {
    return { verdict, levels: [THINK_ONLY_LEVEL], thinkOnly: true, source: 'probe-binary' };
  }
  if (declared.length > 0) {
    return { verdict, levels: declared, thinkOnly: false, source: 'declared' };
  }
  return { verdict, levels: [THINK_ONLY_LEVEL], thinkOnly: true, source: 'undetermined' };
}

/** 探针判定为二值时，用户原来的选择该收敛到哪一档（想 = low）；不需要收敛返回空串 */
export function convergeEffortForVerdict(verdict: unknown, selected: string): EffortLevel | '' {
  if (normalizeEffortVerdict(verdict) !== 'binary') return '';
  const value = String(selected ?? '').trim().toLowerCase();
  if (value === 'medium' || value === 'high' || value === 'max') return THINK_ONLY_LEVEL;
  return '';
}

/**
 * 「检测该模型」什么时候出现：
 * · 还没有结论（unknown）= 没探过 / 探针失败 → 出现；
 * · 有结论但已经超过 EFFORT_PROBE_RERUN_MS → 可重测 → 出现；
 * · 正在探 → 不出现（界面改用一行进度）；
 * · 刚探过（结论还新）→ 不出现，免得同一个结论付两次成本。
 */
export function shouldOfferProbe(input: {
  verdict?: unknown;
  running?: boolean;
  probedAt?: number | null;
  now?: number;
}): boolean {
  if (input?.running) return false;
  if (normalizeEffortVerdict(input?.verdict) === 'unknown') return true;
  const probedAt = typeof input?.probedAt === 'number' ? input.probedAt : null;
  if (probedAt === null) return true;
  const now = typeof input?.now === 'number' ? input.now : Date.now();
  // probed_at 后端写的是秒（time.time()）；兼容毫秒写入，两种都按同一口径比
  const stamp = probedAt > 1e12 ? probedAt : probedAt * 1000;
  return now - stamp >= EFFORT_PROBE_RERUN_MS;
}

/* ───────────────────── 探针记录（界面共享一份，不轮询）───────────────────── */

export interface EffortProbeRecord {
  verdict: EffortVerdict;
  /** 探针时间（后端 time.time() 秒；null = 没探过） */
  probedAt: number | null;
  reason?: string;
  probeTimeout?: boolean;
  cached?: boolean;
}

export interface EffortProbeState {
  /** null = 还没读到（既不知道有没有缓存，也不是"探过且未知"） */
  record: EffortProbeRecord | null;
  running: boolean;
  /** 中性失败标记（人话由界面换成文案，这里只留 id） */
  error: 'probe_error' | null;
}

const EMPTY_PROBE_STATE: EffortProbeState = Object.freeze({
  record: null,
  running: false,
  error: null,
});

const PROBE_STATES = new Map<string, EffortProbeState>();
const PROBE_LISTENERS = new Set<() => void>();
const ADJUSTMENTS: Array<{ modelId: string; from: string; to: string; at: number }> = [];
const ADJUSTMENT_LIMIT = 50;

export function effortProbeKey(modelId: string | null | undefined): string {
  return String(modelId ?? '').trim();
}

export function subscribeEffortProbe(listener: () => void): () => void {
  PROBE_LISTENERS.add(listener);
  return () => {
    PROBE_LISTENERS.delete(listener);
  };
}

function notifyProbe(): void {
  PROBE_LISTENERS.forEach((listener) => listener());
}

export function getEffortProbeState(modelId: string | null | undefined): EffortProbeState {
  return PROBE_STATES.get(effortProbeKey(modelId)) ?? EMPTY_PROBE_STATE;
}

/** 合并写入（对象换引用才会触发重渲染，useSyncExternalStore 才不会死循环） */
export function patchEffortProbeState(
  modelId: string | null | undefined,
  patch: Partial<EffortProbeState>,
): EffortProbeState {
  const key = effortProbeKey(modelId);
  const next: EffortProbeState = { ...getEffortProbeState(key), ...patch };
  PROBE_STATES.set(key, next);
  notifyProbe();
  return next;
}

/** 测试与「换模型 / 清缓存」用 */
export function resetEffortProbeStates(): void {
  PROBE_STATES.clear();
  ADJUSTMENTS.length = 0;
  notifyProbe();
}

/* ───────────────────── 收敛留痕（不静默改用户的选择）───────────────────── */

export interface EffortAdjustment {
  modelId: string;
  /** 用户原来的选择（high / medium / max） */
  from: string;
  /** 收敛到哪（想 = low） */
  to: string;
  at: number;
}

export function noteEffortAdjustment(entry: { modelId: string; from: string; to: string; at?: number }): void {
  ADJUSTMENTS.push({
    modelId: effortProbeKey(entry?.modelId),
    from: String(entry?.from ?? ''),
    to: String(entry?.to ?? ''),
    at: typeof entry?.at === 'number' ? entry.at : Date.now(),
  });
  if (ADJUSTMENTS.length > ADJUSTMENT_LIMIT) ADJUSTMENTS.shift();
  notifyProbe();
}

export function getEffortAdjustments(): EffortAdjustment[] {
  return [...ADJUSTMENTS];
}

/** 这个模型最近一次被「按能力调整」的记录（弹层里据此显示留痕行） */
export function getLastEffortAdjustment(modelId: string | null | undefined): EffortAdjustment | null {
  const key = effortProbeKey(modelId);
  for (let i = ADJUSTMENTS.length - 1; i >= 0; i -= 1) {
    if (ADJUSTMENTS[i].modelId === key) return ADJUSTMENTS[i];
  }
  return null;
}

/**
 * 探针那一行的人话（进度 / 结论 / 未检测 / 失败）—— 两个强度控件共用一处，
 * 内部词（reasoning_tokens / verdict / binary / multi）一个都不出现。
 */
export function effortProbeLine(state: EffortProbeState | null | undefined): string {
  if (!state) return EFFORT_PROBE_UNDETECTED;
  if (state.running) return EFFORT_PROBE_RUNNING;
  if (state.error) return EFFORT_PROBE_FAILED;
  const record = state.record;
  if (!record) return EFFORT_PROBE_UNDETECTED;
  if (record.verdict === 'multi') return EFFORT_PROBE_MULTI_CONCLUSION;
  if (record.verdict === 'binary') {
    return record.probeTimeout ? EFFORT_PROBE_TIMEOUT_CONCLUSION : EFFORT_PROBE_BINARY_CONCLUSION;
  }
  return EFFORT_PROBE_UNDETECTED;
}

