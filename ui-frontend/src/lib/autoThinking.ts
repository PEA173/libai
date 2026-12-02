/**
 * 「自动」思考强度的判定 —— 规则表（T-355）
 *
 * 用户原话：「四档『思考强度』，『自动』必须界限」。所以「自动」不是玄学，是下面这张表：
 * 判据 → 结论，一条一条能对上代码行（R1..R5 注释），也能在界面上看到「为什么」。
 *
 * 纪律：
 * · 纯本机规则：不打网络、不看模型、不猜 token 预算。同一段文本 + 同一组信号 ⇒ 永远同一结论；
 * · 每条消息只判一次：发送路径走 judgeForSend()，结论落进 VERDICTS / HISTORY，
 *   界面读记录（getLastAutoVerdict），不每轮重算，避免同一条消息两次结论不一样；
 * · 判不出来就按快的那一类发（结论 = 不想），并把这条兜底写进弹层说明，不假装"自动很聪明"。
 *
 * 规则表（数组顺序即优先级：先看会话上下文，再看消息本身，最后兜底）：
 *   R1 retry      上一轮被说"不对/重来"（或这条消息本身是重来口令） → 想
 *   R2 multi-step 这个会话已经在做多步任务（出现过工具调用）         → 想
 *   R3 analytical 消息含分析类词，或 80 字以上                       → 想
 *   R4 short      消息 20 字以内且不含分析类词                       → 不想
 *   R5 no-signal  以上都不成立（判不出来）                           → 不想（默认快）
 *
 * 文案纪律（AGENTS.md「界面文案纪律」）：界面上的字只来自 design-system/copy/plainCopy.ts；
 * 本文件只负责判据与「为什么」一行，不出现档位 / tier / low / high / max 这类词。
 */

import {
  AUTO_RULE_ANALYTICAL,
  AUTO_RULE_MULTI_STEP,
  AUTO_RULE_NO_SIGNAL,
  AUTO_RULE_RETRY,
  AUTO_RULE_SHORT_SIMPLE,
  AUTO_VERDICT_NONE,
  AUTO_WHY_PREFIX,
  THINKING_AUTO,
  THINKING_AUTO_FAST,
  THINKING_AUTO_THINK,
} from '@/design-system/copy/plainCopy';

/** 短消息上限（含）：不超过这个字数且没有分析类词 ⇒ 不用想 */
export const AUTO_SHORT_MAX_CHARS = 20;
/** 长消息下限（含）：达到这个字数 ⇒ 要想 */
export const AUTO_LONG_MIN_CHARS = 80;

/** 分析类词：出现任意一个就算"在要分析/设计/权衡"，不是闲聊 */
export const ANALYSIS_KEYWORDS: string[] = [
  '为什么', '为何', '原因', '分析', '推理', '推演', '推导', '设计', '方案',
  '对比', '比较', '证明', '论证', '原理', '利弊', '权衡', '取舍', '策略',
  '架构', '规划', '拆解', '排查', '定位', '评估', '判断', '优化',
];

/** 重来口令：这条消息本身就在说"上一条不对 / 重来" */
const RETRY_PATTERN = /^(重来|再来|重新|重写|重做|不对|不行|不准|不够|再试|换个|换一个|换种)/;

export type AutoRuleId = 'retry' | 'multi-step' | 'analytical' | 'short-simple' | 'no-signal';
export type AutoVerdictKind = 'think' | 'fast';

export interface AutoRule {
  id: AutoRuleId;
  /** 判据（人话，来自 plainCopy；顺序即优先级） */
  criterion: string;
  verdict: AutoVerdictKind;
}

/** 规则表本身 —— 界面直接渲染这张表，判定函数按同一顺序求值（R1..R5） */
export const AUTO_THINKING_RULES: AutoRule[] = [
  { id: 'retry', criterion: AUTO_RULE_RETRY, verdict: 'think' }, // R1
  { id: 'multi-step', criterion: AUTO_RULE_MULTI_STEP, verdict: 'think' }, // R2
  { id: 'analytical', criterion: AUTO_RULE_ANALYTICAL, verdict: 'think' }, // R3
  { id: 'short-simple', criterion: AUTO_RULE_SHORT_SIMPLE, verdict: 'fast' }, // R4
  { id: 'no-signal', criterion: AUTO_RULE_NO_SIGNAL, verdict: 'fast' }, // R5
];

/** 字数：去掉空白后按字符算（代理对算一个，避免把 emoji 算成两个） */
export function countChars(text: string): number {
  return Array.from(String(text || '').replace(/\s+/g, '')).length;
}

/** 命中的第一个分析类词；没有就空串 */
export function firstAnalysisKeyword(text: string): string {
  const raw = String(text || '');
  return ANALYSIS_KEYWORDS.find((word) => raw.includes(word)) || '';
}

export interface AutoJudgeInput {
  text: string;
  /** 上一轮被用户判定"不对/重来"（发送路径按会话信号传入） */
  retriedLastTurn?: boolean;
  /** 这个会话已经出现过工具调用（多步任务） */
  hasToolHistory?: boolean;
  /** 仅测试用：固定时间戳 */
  now?: number;
}

export interface AutoThinkVerdict {
  /** 结论：要不要它先想清楚 */
  think: boolean;
  verdict: AutoVerdictKind;
  ruleId: AutoRuleId;
  /** 命中的判据原文（表格里那一行） */
  rule: string;
  /** 「为什么」一行：带具体依据（字数 / 命中的词 / 哪一个信号） */
  why: string;
  chars: number;
  keyword: string;
  retriedLastTurn: boolean;
  hasToolHistory: boolean;
  /** 判定的是哪段文本（前 60 字，仅用于事后核对） */
  text: string;
  at: number;
}

function whyOf(ruleId: AutoRuleId, ctx: { chars: number; keyword: string }): string {
  switch (ruleId) {
    case 'retry':
      return AUTO_RULE_RETRY;
    case 'multi-step':
      return AUTO_RULE_MULTI_STEP;
    case 'analytical':
      return ctx.keyword
        ? '消息里有分析类词「' + ctx.keyword + '」'
        : '消息 ' + ctx.chars + ' 字，够长（80 字以上）';
    case 'short-simple':
      return '消息 ' + ctx.chars + ' 字，很短（20 字以内），也没有分析类词';
    default:
      return '消息 ' + ctx.chars + ' 字，没有分析类词，也没有别的依据，按快的那一类发';
  }
}

/**
 * 判一次（纯函数）：给出"这条消息要不要先想清楚"，并说明命中哪一条。
 * 求值顺序就是 AUTO_THINKING_RULES 的顺序 —— R1 → R2 → R3 → R4 → R5。
 */
export function judgeAutoThinking(input: AutoJudgeInput): AutoThinkVerdict {
  const text = String(input.text || '').trim();
  const chars = countChars(text);
  const keyword = firstAnalysisKeyword(text);
  // R1：会话上下文优先 —— 重来口令也算"上一轮不对"
  const retriedLastTurn = input.retriedLastTurn === true || RETRY_PATTERN.test(text);
  // R2：多步任务
  const hasToolHistory = input.hasToolHistory === true;

  let ruleId: AutoRuleId;
  if (retriedLastTurn) ruleId = 'retry';
  else if (hasToolHistory) ruleId = 'multi-step';
  else if (keyword || chars >= AUTO_LONG_MIN_CHARS) ruleId = 'analytical';
  else if (chars <= AUTO_SHORT_MAX_CHARS) ruleId = 'short-simple';
  else ruleId = 'no-signal';

  const rule = AUTO_THINKING_RULES.find((item) => item.id === ruleId) as AutoRule;
  return {
    verdict: rule.verdict,
    think: rule.verdict === 'think',
    ruleId,
    rule: rule.criterion,
    why: whyOf(ruleId, { chars, keyword }),
    chars,
    keyword,
    retriedLastTurn,
    hasToolHistory,
    text: text.slice(0, 60),
    at: typeof input.now === 'number' ? input.now : Date.now(),
  };
}

/* ───────────────────────── 会话信号（只由发送路径写入）─────────────────────────
 * 规则表要看"上一轮对不对/重来"和"这个会话是否多步"，这两件事只有发送路径知道，
 * 所以由 api/ai.ts 在发送前/收到工具事件/失败时调用下面两个 note* 写入。
 */
let toolActivity = false;
let retryPending = false;

/** 这个会话出现过工具调用（多步任务） */
export function noteToolActivity(): void {
  toolActivity = true;
}

/** 上一条消息没成功（失败 / 被中断）：下一条按"重来"处理 */
export function noteRetrySignal(): void {
  retryPending = true;
}

/** 发送成功：清掉"重来"信号（工具信号在整个会话内保留，见任务书的 R2） */
export function clearRetrySignal(): void {
  retryPending = false;
}

export function sessionSignals(): { retriedLastTurn: boolean; hasToolHistory: boolean } {
  return { retriedLastTurn: retryPending, hasToolHistory: toolActivity };
}

/* ───────────────────────── 判定记录（每条消息只判一次）───────────────────────── */
const VERDICTS = new Map<string, AutoThinkVerdict>();
const HISTORY: AutoThinkVerdict[] = [];
const HISTORY_LIMIT = 50;
let lastVerdict: AutoThinkVerdict | null = null;
const LISTENERS = new Set<() => void>();

/** 界面订阅：判定一落记录（发送时）就刷新「本次：想 / 不想」，不用轮询 */
export function subscribeAutoVerdict(listener: () => void): () => void {
  LISTENERS.add(listener);
  return () => {
    LISTENERS.delete(listener);
  };
}

function notifyVerdict(): void {
  LISTENERS.forEach((listener) => listener());
}

function keyOf(input: AutoJudgeInput): string {
  const retry = input.retriedLastTurn === true ? '1' : '0';
  const tools = input.hasToolHistory === true ? '1' : '0';
  return retry + tools + '|' + String(input.text || '').trim();
}

/**
 * 发送路径唯一入口：同一段文本 + 同一组信号只判一次（结论不抖动），每次都进历史。
 * 未显式给信号时取会话信号（noteToolActivity / noteRetrySignal 写入）。
 */
export function judgeForSend(input: AutoJudgeInput): AutoThinkVerdict {
  const signals = sessionSignals();
  const merged: AutoJudgeInput = {
    text: input.text,
    retriedLastTurn: input.retriedLastTurn === undefined ? signals.retriedLastTurn : input.retriedLastTurn,
    hasToolHistory: input.hasToolHistory === undefined ? signals.hasToolHistory : input.hasToolHistory,
    now: input.now,
  };
  const key = keyOf(merged);
  const cached = VERDICTS.get(key);
  const verdict = cached ?? judgeAutoThinking(merged);
  if (!cached) VERDICTS.set(key, verdict);
  HISTORY.push(verdict);
  if (HISTORY.length > HISTORY_LIMIT) HISTORY.shift();
  lastVerdict = verdict;
  notifyVerdict();
  return verdict;
}

/** 最近一次判定（界面读它显示「本次：想 / 不想」） */
export function getLastAutoVerdict(): AutoThinkVerdict | null {
  return lastVerdict;
}

/** 判定记录（事后核对用：每条消息一条，含命中规则与依据） */
export function getAutoVerdictHistory(): AutoThinkVerdict[] {
  return [...HISTORY];
}

/** 测试与"新会话"用：清空记录与会话信号 */
export function resetAutoThinking(): void {
  VERDICTS.clear();
  HISTORY.length = 0;
  lastVerdict = null;
  toolActivity = false;
  retryPending = false;
  notifyVerdict();
}

/** 收起态文案：自动（本次：想）/ 自动（本次：不想）；还没发过消息就只显示"自动" */
export function autoVerdictLabel(verdict: AutoThinkVerdict | null | undefined): string {
  if (!verdict) return THINKING_AUTO;
  return verdict.think ? THINKING_AUTO_THINK : THINKING_AUTO_FAST;
}

/** 弹层里的「为什么」一行（带前缀，直接显示，不留空） */
export function autoVerdictWhy(verdict: AutoThinkVerdict | null | undefined): string {
  return AUTO_WHY_PREFIX + (verdict ? verdict.why : AUTO_VERDICT_NONE);
}
