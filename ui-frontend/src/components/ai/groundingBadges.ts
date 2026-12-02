/**
 * 联网步骤徽标 —— 按 DeepSeek Harness 的状态机重做（2026-10-21）。
 *
 * 之前这里是**我自创**的三态（used / attempted-empty / attempted-no-link），
 * 文案是「已使用网络搜索」「已尝试网络搜索 · 无结果」——DSH 里根本没有这些说法。
 *
 * DSH 的真实模型（`dsh-client-ui-chat` 的 `message.stepProcess*`）是
 * **按步骤类型分阶段**：`准备搜索网页` → `正在搜索网页` → `已搜索网页`，
 * 配同一个 globe 图标。本文件因此改为直接委托给 `stepProcess`；
 * 只在「已完成但一条可引用来源都没有」时**追加一句诚实的括号说明**
 * —— DSH 没有这个状态，但把 0 条来源说成「已搜索网页」而不加限定，
 * 正是用户此前反馈的「徽标过度声称」，所以保留这个补丁式说明。
 */
import { stepText, type StepPhase } from './stepProcess';

/** none = 本次回答没有联网；其余三种即 DSH 的三阶段 */
export type WebBadgeState = 'none' | StepPhase;

export interface WebBadgeInput {
  /** 本条消息里 web 类型的来源条数（有链接才算） */
  webSourceCount: number;
  /** 本条消息是否调用过联网类工具（web_search / reach_* / browser*） */
  hasWebCalls: boolean;
  /** 是否正在流式输出 */
  isStreaming: boolean;
  /** 后端决策层给出的工具决策（如 WEB_SEARCH） */
  toolDecision?: string;
}

export function resolveWebBadgeState(input: WebBadgeInput): WebBadgeState {
  const { webSourceCount, hasWebCalls, isStreaming, toolDecision } = input;
  const webRan = hasWebCalls || toolDecision === 'WEB_SEARCH';
  const hasSources = webSourceCount > 0;
  if (!webRan && !hasSources) return 'none';
  // 流式中且还没拿到来源 → 进行中（DSH 的 running）
  if (isStreaming && !hasSources) return 'running';
  return 'done';
}

/**
 * 徽标文案：**主文案逐字用 DSH 的 stepProcess.webSearch**，
 * 仅在「已完成但 0 条可引用来源」时追加限定语，避免过度声称。
 */
export function webBadgeText(state: WebBadgeState, webSourceCount = 0): string {
  if (state === 'none') return '';
  const base = stepText('webSearch', state);
  if (state === 'done' && webSourceCount <= 0) {
    return `${base}（0 条可引用来源）`;
  }
  return base;
}

/** 徽标 tooltip：说明该不该期待下方出现来源链接 */
export function webBadgeTitle(state: WebBadgeState, webSourceCount = 0): string {
  switch (state) {
    case 'prepare':
    case 'running':
      return '正在联网检索外部资料';
    case 'done':
      return webSourceCount > 0
        ? `本次回答参考了网络资料，来源链接见下方（共 ${webSourceCount} 条）`
        : '已经联网检索过，但没有拿到可引用的链接；本次回答依据来自创作库资料与模型已有知识';
    default:
      return '';
  }
}

/** 是否属于「本次回答动用了联网」（决定是否渲染该徽标） */
export function isWebBadgeActive(state: WebBadgeState): boolean {
  return state !== 'none';
}
