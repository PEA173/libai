/**
 * 上下文计量条 —— 三处 AI 面板共用。
 *
 * 复用既有 ContextBudgetBar（服务端 /context/budget 给出窗口上限与作品上下文估算，
 * 服务商真实 usage 由上层传入），本文件只做两件事：
 * 1. 把「会话消息 + 输入框草稿」换算成 activeTokenCount（前端粗略估算，明确不等于计费）；
 * 2. 给 inputBreakdown 的缺省值，让三处面板读法一致。
 *
 * 数据拿不到时不编数字：上限/比例全部来自 ContextBudgetBar 的加载态与真实返回。
 */
import React from 'react';
import ContextBudgetBar, { type ContextSessionStats } from '@/components/ContextBudgetBar';
import { useAiPanelDensity, type AiPanelDensity } from './AssistantShell';

/**
 * 窄面板下的短文案（T-228 ⑦）。
 *
 * 底栏那一行原本把读数整句摊开（「上下文用量：未知（未识别到模型窗口）· 已用 1 tok」），
 * 窄面板里折成两行还把提示挤没了。这里只做**同一份读数的压缩**：数字/结论一个不编，
 * 全文交给 title 悬浮看。判断顺序 = ContextBudgetBar 的终态顺序。
 */
export function summarizeContextUsage(text?: string | null): string {
  const t = String(text ?? '');
  if (!t) return '上下文用量';
  if (t.includes('读取中')) return '用量读取中…';
  if (t.includes('未选择模型')) return '未选模型';
  if (t.includes('未识别到模型窗口')) return '未知';
  if (t.includes('读取失败') || t.includes('没取到')) return '读取失败';
  const pct = t.match(/(\d+(?:\.\d+)?%)/);
  if (pct) return `上下文用量 ${pct[1]}`;
  return '上下文用量';
}

/**
 * 会话真实用量汇总（T-210 缺陷①的唯一数据口）。
 *
 * 服务商每次返回的 usage 已经落在每条消息上（GlobalAIAssistant 写 msg.usage，
 * 同一份数字也是「AI 用量: 77.9k tkn」的来源）。计量条此前只读本地字符估算，
 * 于是真实已发生 77.9k 时仍显示 0% —— 这里把真实用量取出来交给百分比。
 *
 * 兼容 camelCase（前端消息）与 snake_case（后端直出）两种写法；没有就是 0，不编数字。
 */
export interface MessageUsageLike {
  totalTokens?: number;
  total_tokens?: number;
  promptTokens?: number;
  prompt_tokens?: number;
  completionTokens?: number;
  completion_tokens?: number;
}

export interface UsageBearingMessage {
  usage?: MessageUsageLike | null;
  /** 消息状态：streaming / tool-running 表示正文还在产出，尚未落入任何一条已完成 usage */
  status?: string;
}

export function sumMessageUsageTokens(messages?: readonly UsageBearingMessage[] | null): number {
  if (!Array.isArray(messages)) return 0;
  return messages.reduce((sum, m) => {
    const u = m?.usage;
    if (!u) return sum;
    const total = u.totalTokens ?? u.total_tokens;
    if (typeof total === 'number' && total > 0) return sum + total;
    const prompt = u.promptTokens ?? u.prompt_tokens ?? 0;
    const completion = u.completionTokens ?? u.completion_tokens ?? 0;
    return sum + Math.max(0, prompt) + Math.max(0, completion);
  }, 0);
}

/** 前端粗略 token 估算：中文按 1 字 ≈ 1/3 token（与全局面板原口径一致） */
export function estimateTokensFromText(text?: string | null): number {
  if (!text) return 0;
  return Math.ceil(text.length / 3);
}

/**
 * 正在流式产出（streaming / tool-running）的正文 token 估算。
 *
 * 这些字已经出现在会话里，但还没有被任何一条**已完成**消息的 usage 计入；
 * 上下文用量若只读已完成 usage，模型输出的过程中读数会一直冻住，直到 done 帧
 * 到达才跳一下（用户 2026-12-08 实测：模型输出时上下文用量没同步）。
 * 这里把它们单独估出来叠加到真实用量上，让读数随输出走。
 */
export function sumInflightOutputTokens(
  messages?: readonly (UsageBearingMessage & { content?: string })[] | null,
): number {
  if (!Array.isArray(messages)) return 0;
  return messages.reduce((sum, m) => {
    const status = m?.status;
    if (status !== 'streaming' && status !== 'tool-running') return sum;
    return sum + estimateTokensFromText(m.content);
  }, 0);
}

export function estimateTokensFromMessages(
  messages?: readonly { content?: string }[] | null,
): number {
  if (!Array.isArray(messages)) return 0;
  return messages.reduce((sum, m) => sum + (m?.content?.length ?? 0), 0) === 0
    ? 0
    : Math.ceil(messages.reduce((sum, m) => sum + (m?.content?.length ?? 0), 0) / 3);
}

export interface ContextMeterProps {
  novelId?: string | number;
  chapterId?: string;
  modelId?: string;
  /** 会话消息（估算对话历史占用；带 usage 时同时提供真实用量） */
  messages?: readonly (UsageBearingMessage & { content?: string })[] | null;
  /** 输入框草稿（用于估算本轮输入占用） */
  draft?: string;
  /** 额外锚定内容（引用/附件）的字符数 */
  extraChars?: number;
  /** 显式覆盖 activeTokenCount（不传则由 messages/draft/extraChars 估算） */
  activeTokenCount?: number;
  sessionStats?: ContextSessionStats;
  actualProviderUsage?: {
    promptTokens?: number;
    completionTokens?: number;
    totalTokens?: number;
    llmCalls?: number;
    cachedTokens?: number;
  };
  /** 装配明细覆盖（不传则用 messages/draft 估算值） */
  inputBreakdown?: {
    systemPromptTokens?: number;
    historyTokens?: number;
    inputDraftTokens?: number;
    contextAnchorTokens?: number;
  };
  /** 密度覆盖；不传则跟随所在 AssistantShell 的宽度（≤700px 判为 narrow） */
  density?: AiPanelDensity;
  style?: React.CSSProperties;
}

export const ContextMeter: React.FC<ContextMeterProps> = ({
  novelId,
  chapterId,
  modelId,
  messages,
  draft,
  extraChars = 0,
  activeTokenCount,
  sessionStats,
  actualProviderUsage,
  inputBreakdown,
  density,
  style,
}) => {
  const contextDensity = useAiPanelDensity();
  const effectiveDensity: AiPanelDensity = density ?? contextDensity;
  const narrow = effectiveDensity === 'narrow';
  const barRef = React.useRef<HTMLDivElement>(null);
  const [fullLabel, setFullLabel] = React.useState('');

  // 短文案要压的是**计量条自己算出来的那句话**，所以从渲染结果里读，不另算一份。
  // 只在窄面板挂监听：宽面板原样输出计量条，多一层观察者没有意义。
  React.useEffect(() => {
    if (!narrow) return;
    const el = barRef.current;
    if (!el) return;
    const read = () => setFullLabel((el.textContent ?? '').replace(/\s+/g, ' ').trim());
    read();
    if (typeof MutationObserver === 'undefined') return;
    const observer = new MutationObserver(read);
    observer.observe(el, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [narrow]);

  const historyTokens = estimateTokensFromMessages(messages);
  const draftTokens = estimateTokensFromText(draft);
  const anchorTokens = Math.ceil(extraChars / 3);
  const estimated = activeTokenCount ?? historyTokens + draftTokens + anchorTokens;

  // 真实用量（服务商 usage 累计）优先于估算：估算只能抬高下限，不能把已发生的消耗说成 0。
  // 正在流式产出的正文还没进任何已完成 usage，单独估出来叠加，读数才会随输出同步增长。
  const realUsageTokens = sumMessageUsageTokens(messages);
  const inflightTokens = sumInflightOutputTokens(messages);
  const used = Math.max(estimated, realUsageTokens + inflightTokens);

  const providerUsage = actualProviderUsage ?? (realUsageTokens > 0
    ? { totalTokens: realUsageTokens }
    : undefined);

  // 同一份计量条，宽/窄两种位置共用（窄面板把它挂进不占位的容器）
  const bar = (
    <ContextBudgetBar
      novelId={novelId}
      chapterId={chapterId}
      modelId={modelId}
      activeTokenCount={used}
      sessionStats={sessionStats}
      actualProviderUsage={providerUsage}
      inputBreakdown={inputBreakdown ?? {
        historyTokens,
        inputDraftTokens: draftTokens,
        contextAnchorTokens: anchorTokens,
      }}
    />
  );

  return (
    <div
      data-testid="context-meter"
      data-density={effectiveDensity}
      style={{
        position: 'relative',
        display: 'flex',
        alignItems: 'center',
        minWidth: 0,
        ...style,
      }}
    >
      {narrow && (
        <span
          data-testid="context-meter-short"
          style={{
            fontSize: 11,
            color: 'var(--ds-text-secondary)',
            whiteSpace: 'nowrap',
            userSelect: 'none',
          }}
        >
          {summarizeContextUsage(fullLabel)}
        </span>
      )}
      {/* 宽面板：计量条原样是第一个子节点（悬浮/点击详情都走它自己）；
          窄面板：同一份计量条照旧挂载（读数、颜色、点击详情全由它算），
          但视觉上不占位 —— 覆盖在短文案上作为悬浮/点击热区，
          这样窄面板也能打开同一份「上下文用量」明细，不再只有一行死文字。 */}
      {narrow ? (
        <div
          ref={barRef}
          data-testid="context-meter-panel-trigger"
          aria-hidden
          style={{
            position: 'absolute',
            inset: 0,
            opacity: 0,
            overflow: 'hidden',
            cursor: 'pointer',
          }}
        >
          {bar}
        </div>
      ) : (
        bar
      )}
    </div>
  );
};

export default ContextMeter;
