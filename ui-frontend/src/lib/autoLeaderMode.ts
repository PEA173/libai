/**
 * 指挥模式自适应判定（用户 2026-12-19：不应该自适应吗，怎么还让用户选）
 *
 * 不再有手动开关：每轮发送时按任务信号自动判定——复杂多步任务自动进入
 * 指挥模式（拆解范围、分步执行、独立验收），简单聊天/单步写作自动不开。
 * 逐轮重判，不锁死会话；界面只明示本轮状态与原因，不让用户选。
 *
 * 复用自动思考（autoThinking）的信号源：字数、分析类词、会话工具史，
 * 不另造一套。判定是可解释计分：信号逐条列出，分数与阈值写死在这里，
 * 单测逐条对得上。判不准时偏向不开（不无故多耗 token）。
 */
import { countChars, firstAnalysisKeyword, sessionSignals } from './autoThinking';

/** 达到此分数自动进入指挥模式 */
export const LEADER_SCORE_THRESHOLD = 3;

/** 达到此分数且指挥模式开启 ⇒ 同时自动委派子代理（同一判定，不另造一套） */
export const DELEGATE_SCORE_THRESHOLD = 5;

/** 明确多步词：出现即基本是复杂任务（3 分，单独命中就开） */
const EXPLICIT_MULTI_STEP = [
  '多步', '分步', '拆解', '排查一遍', '检查一遍', '完整检查', '全面检查',
  '系统性', '逐个', '逐项', '逐页', '全软件', '全部修', '全修', '重构',
  '迁移', '从零开始', '一整套', '全链路', '端到端',
];

/** 范围词：任务面铺得开（2 分） */
const SCOPE_WORDS = [
  '全部', '所有', '整个', '各处', '批量', '多处', '几处',
  '多个', '各平台', '全站', '全书', '整本', '全卷',
];

/** 复合动词对：查+修、分析+方案这类两段式任务（命中一组 2 分） */
const VERB_PAIRS: Array<[string[], string[]]> = [
  [['排查', '检查', '核查', '审查', '审计'], ['修', '改', '优化', '落地', '处理']],
  [['分析', '研究', '对比'], ['方案', '建议', '结论', '报告']],
  [['设计', '规划'], ['实现', '落地', '做出来', '写出来']],
  [['扫榜', '拆书'], ['熔炼', '大纲', '开书', '脑洞']],
];

/** 单步创作：默认不开，除非信号强到压过（分数 >= 5） */
const SINGLE_STEP_CREATIVE = [
  '续写', '润色', '扩写', '缩写', '改写这一段', '改一下这段', '写一章',
  '写一段', '起个名', '取个名', '翻译一下', '解释一下', '什么意思',
];

export interface LeaderVerdict {
  /** 本轮是否自动进入指挥模式 */
  active: boolean;
  score: number;
  /** 命中的信号（人话，界面 tooltip 直接显示） */
  signals: string[];
  /** 一行原因 */
  why: string;
  /** 本轮是否应自动委派子代理并行推进（指挥模式的子集，信号更强才派） */
  delegate: boolean;
  delegateWhy: string;
  at: number;
}

function firstHit(text: string, words: string[]): string {
  return words.find((w) => text.includes(w.trim())) || '';
}

/** 枚举信号：编号条目 >=3，或顿号/分号分隔 >=3 段 */
function enumerationScore(text: string): number {
  const numbered = text.match(/(^|[\n\s])(\d+[.、)]|[一二三四五六七八九十]+[、.])/g);
  if (numbered && numbered.length >= 4) return 3;
  if (numbered && numbered.length >= 3) return 2;
  const separators = (text.match(/[；;]/g) || []).length;
  return separators >= 2 && countChars(text) >= 60 ? 2 : 0;
}

export function judgeLeaderMode(input: {
  text: string;
  hasToolHistory?: boolean;
  now?: number;
}): LeaderVerdict {
  const text = String(input.text || '').trim();
  const chars = countChars(text);
  const signals: string[] = [];
  let score = 0;

  const explicit = firstHit(text, EXPLICIT_MULTI_STEP);
  if (explicit) { score += 3; signals.push(`多步任务词「${explicit}」`); }

  const scope = firstHit(text, SCOPE_WORDS);
  if (scope) { score += 2; signals.push(`范围词「${scope.trim()}」`); }

  for (const [left, right] of VERB_PAIRS) {
    const a = firstHit(text, left);
    const b = firstHit(text, right);
    if (a && b) { score += 2; signals.push(`两段式任务「${a}+${b}」`); break; }
  }

  const enumScore = enumerationScore(text);
  if (enumScore > 0) { score += enumScore; signals.push('任务列了多条'); }

  const keyword = firstAnalysisKeyword(text);
  if (keyword) { score += 1; signals.push(`分析类词「${keyword}」`); }

  if (chars >= 120) { score += 1; signals.push(`任务描述 ${chars} 字`); }
  if (chars >= 240) { score += 1; signals.push('描述很长，细节多'); }

  const hasToolHistory = input.hasToolHistory === true;
  if (hasToolHistory && chars >= 40) { score += 1; signals.push('本会话已在用工具推进多步任务'); }

  const singleStep = firstHit(text, SINGLE_STEP_CREATIVE);
  let active = score >= LEADER_SCORE_THRESHOLD;
  if (singleStep && score < 5) {
    active = false;
    signals.push(`单步创作「${singleStep}」，不进指挥模式`);
  }

  const why = active
    ? `本轮自动进入指挥模式：${signals.join('、')}。先拆解、分步执行、独立验收。`
    : '本轮是简单任务，不进指挥模式，直接回答。复杂多步任务会自动开启，不用手动选。';

  // 子代理委派是指挥模式的子集：任务面够大、能切成互不依赖的并行片才派。
  // 只进指挥模式但分数不够的（单线分析/两段式小任务）主会话自己做，不为派而派。
  const delegate = active && score >= DELEGATE_SCORE_THRESHOLD;
  const delegateWhy = delegate
    ? `任务信号 ${score} 分，可并行拆分：自动派子代理分片推进，主会话统筹汇总验收。`
    : '本轮不派子代理：任务不够大或不可并行拆分，主会话直接做。';

  return {
    active, score, signals, why, delegate, delegateWhy,
    at: typeof input.now === 'number' ? input.now : Date.now(),
  };
}

/* ── 本轮状态 store：发送路径写入，底行状态提示订阅 ── */
let lastVerdict: LeaderVerdict | null = null;
const listeners = new Set<() => void>();

export function noteLeaderVerdict(verdict: LeaderVerdict): void {
  lastVerdict = verdict;
  listeners.forEach((fn) => fn());
}

export function getLastLeaderVerdict(): LeaderVerdict | null {
  return lastVerdict;
}

export function subscribeLeaderVerdict(fn: () => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

/** 发送路径入口：取会话信号判一次并落状态，返回判定 */
export function judgeLeaderForSend(text: string): LeaderVerdict {
  const verdict = judgeLeaderMode({ text, hasToolHistory: sessionSignals().hasToolHistory });
  noteLeaderVerdict(verdict);
  return verdict;
}

/** 测试/新会话用 */
export function resetLeaderMode(): void {
  lastVerdict = null;
  listeners.forEach((fn) => fn());
}
