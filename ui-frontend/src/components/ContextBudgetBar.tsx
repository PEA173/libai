/**
 * 上下文预算条（T-214 口径：跟随**当前模型**的真实窗口，不假装 1M）
 *
 * 口径（用户原话：「上下文 0% (2k/1M)，这个上下文是窗口的上下文吗？会影响当前选择的模型自身的上下文么？」）：
 *  · 上限 = 当前模型自己声明的窗口(contextWindow) − 输出预留(reserved)；
 *  · 认不到窗口就写「未知（未识别到模型窗口）」，百分比与上限都不出数字；
 *  · 界面要能看出上限来自模型本身，且越大的窗口越慢越贵；
 *  · 材料超过窗口时给「建议分块/摘要」，不给「无限」这种假解法。
 *
 * 严格区分：模型窗口上限、本轮输入装配估算、服务商真实返回消耗，绝不把估算伪装成精确计费。
 */
import React, { useEffect, useState, useCallback, useRef } from 'react';
import { Progress, Tooltip, Tag, Space } from 'antd';
import { Icon } from '../design-system/icons';
import client from '../api/client';
import {
  CONTEXT_METER_LOADING_LABEL,
  CONTEXT_METER_UNREADABLE_LABEL,
  CONTEXT_METER_UNREADABLE_NOTE,
  CONTEXT_NO_MODEL_LABEL,
  CONTEXT_NO_MODEL_NOTE,
  CONTEXT_OVER_LIMIT_BADGE,
  CONTEXT_OVER_LIMIT_HINT,
  CONTEXT_USAGE_HINT,
  CONTEXT_WINDOW_COST_HINT,
  CONTEXT_WINDOW_IS_MODEL_NOTE,
  CONTEXT_WINDOW_UNKNOWN_LABEL,
  CONTEXT_WINDOW_UNKNOWN_NOTE,
  formatContextUsage,
  formatContextWindowUsage,
} from '../design-system/copy/plainCopy';

interface BudgetDetails {
  sections?: number;
  truncated?: boolean;
  section_types?: string[];
}

export interface BudgetData {
  /** 可用上限 = 模型窗口 − 输出预留；未识别到模型窗口时为 null */
  context_limit: number | null;
  /** 当前模型自己声明的上下文窗口；未识别时为 null */
  window?: number | null;
  /** 窗口是否识别到（false ⇒ 上面两个数字都不可展示） */
  window_known?: boolean;
  reserved: number;
  used: number;
  remaining: number | null;
  usage_pct: number | null;
  compression_status: 'normal' | 'notice' | 'warning' | 'critical' | 'unknown';
  auto_clear: boolean;
  details?: BudgetDetails;
  /** 窗口来源：model:<id> = 模型配置声明；unknown = 没识别到模型窗口 */
  limit_source?: string;
}

/**
 * 「已用多少」的唯一算法（T-210 缺陷①）。三份来源取最大，绝不取最低：
 * - serverUsed：/context/budget 的装配估算（只覆盖锚定内容，实测常见 0~1）
 * - activeTokenCount：本轮装配的前端字符估算
 * - actualTokens：服务商真实返回的累计 usage，唯一能与账单对齐的数字
 *
 * 旧口径 = serverUsed + activeTokenCount，于是「真实已发生 77.9k」时 1M 窗口下仍是 0%。
 * 真实消耗已经发生，就不允许被更小的估算值盖过去。
 */
export interface ContextUsageInput {
  serverUsed?: number;
  activeTokenCount?: number;
  actualTokens?: number;
  contextLimit: number;
}

export function computeContextUsage({
  serverUsed = 0,
  activeTokenCount = 0,
  actualTokens = 0,
  contextLimit,
}: ContextUsageInput): { used: number; pct: number } {
  const assembled = Math.max(0, serverUsed) + Math.max(0, activeTokenCount);
  const used = Math.max(assembled, Math.max(0, actualTokens));
  const pct = contextLimit > 0 ? Math.min(100, Math.round((used / contextLimit) * 100)) : 0;
  return { used, pct };
}

/**
 * 认得的窗口来源（T-219 四级兜底）：模型自己声明 / models.dev 目录 / 内置目录。
 * 其它任何来源（含旧后端的 "default" 那一类兜底数字）一律按未知处理——不认假上限。
 */
export const KNOWN_WINDOW_SOURCES = ['model:', 'catalog:models.dev', 'catalog:builtin'] as const;

/**
 * 窗口是否识别到了（T-214 的唯一判定口，T-219 扩到目录来源）：
 * 只有「来源在上述三种之内，且上限是个正数」才算已知。
 */
export function isWindowKnown(budget?: BudgetData | null): boolean {
  if (!budget) return false;
  const source = String(budget.limit_source ?? '');
  const sourceKnown = KNOWN_WINDOW_SOURCES.some((prefix) => source.startsWith(prefix));
  return sourceKnown && typeof budget.context_limit === 'number' && budget.context_limit > 0;
}

/** 窗口来源的人话说明（界面要说得清这个数字哪来的） */
export function describeWindowSource(source?: string | null): string {
  const value = String(source ?? '');
  if (value.startsWith('model:')) return '模型自己声明';
  if (value === 'catalog:models.dev') return '模型目录';
  if (value === 'catalog:builtin') return '内置模型目录';
  return '未知';
}

/** 从 /context/budget 的响应里取出荷载（兼容 {data:{…}} 与裸对象两种嵌套） */
export function pickBudgetPayload(raw: any): BudgetData | undefined {
  const body = raw?.data ?? raw;
  for (const candidate of [body, body?.data]) {
    if (!candidate || typeof candidate !== 'object') continue;
    if (
      'context_limit' in candidate ||
      'limit_source' in candidate ||
      'window_known' in candidate ||
      'window' in candidate
    ) {
      return candidate as BudgetData;
    }
  }
  return undefined;
}

/** 剩余可用 = 上限 − 已用，夹到 0：超长材料只报「不够了」，不给负剩余 */
export function remainingAfterUse(used: number, limit: number): number {
  if (!Number.isFinite(used) || !Number.isFinite(limit) || limit <= 0) return 0;
  return Math.max(0, limit - Math.max(0, used));
}

/** 服务商真实 usage 的单一取值口：totalTokens 优先，缺失时 prompt+completion 兜底 */
export function actualUsageTokens(usage?: {
  promptTokens?: number;
  completionTokens?: number;
  totalTokens?: number;
} | null): number {
  if (!usage) return 0;
  if (typeof usage.totalTokens === 'number' && usage.totalTokens > 0) return usage.totalTokens;
  return Math.max(0, usage.promptTokens ?? 0) + Math.max(0, usage.completionTokens ?? 0);
}

/** 毫秒 → 中文时长（1031分41秒 这种读法），用于会话统计 */
export function formatDurationCn(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '0秒';
  const totalSecs = ms / 1000;
  if (totalSecs < 1) return `${Math.round(ms)}毫秒`;
  const secs = Math.round(totalSecs);
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = secs % 60;
  if (h > 0) return `${h}小时${m}分${s}秒`;
  if (m > 0) return `${m}分${s}秒`;
  return `${secs}秒`;
}

/** 会话级累计统计（由父组件从全部消息聚合，均为真实数据） */
export interface ContextSessionStats {
  /** 会话内模型的累计用时（ms）——来自每条消息的 durationMs */
  modelMs: number;
  /** 会话内工具调用的累计用时（ms）——来自 toolCalls[].duration_ms */
  toolMs: number;
  /** 会话内 LLM 调用轮次 */
  llmCalls: number;
  /** 会话内累计输出 tokens */
  completionTokens: number;
  /**
   * 首 token 平均延迟（ms）。**未采集时保持 undefined，绝不编造**：
   * 该指标需要后端在首个 content 分片处打点，目前尚未接线。
   */
  avgTtftMs?: number;
}

const statusColor: Record<string, string> = {
  normal: 'var(--ds-success)',
  notice: 'var(--ds-warning)',
  warning: 'var(--ds-warning)',
  critical: 'var(--ds-error)',
};

const statusText: Record<string, string> = {
  normal: '正常 (宽裕)',
  notice: '注意 (偏高)',
  warning: '紧张 (建议压缩)',
  critical: '临界 (触发截断/压缩)',
};

export interface ContextBudgetBarProps {
  novelId?: string | number;
  chapterId?: string;
  /** 当前模型 id：后端据此取该模型声明的 contextWindow（没声明就是「未知」） */
  modelId?: string;
  activeTokenCount?: number;
  /** 会话级累计统计（可选；不传则不显示该版块） */
  sessionStats?: ContextSessionStats;
  actualProviderUsage?: {
    promptTokens?: number;
    completionTokens?: number;
    totalTokens?: number;
    llmCalls?: number;
    cachedTokens?: number;
  };
  inputBreakdown?: {
    systemPromptTokens?: number;
    historyTokens?: number;
    inputDraftTokens?: number;
    contextAnchorTokens?: number;
  };
  style?: React.CSSProperties;
  className?: string;
}

/**
 * 五种读数状态（T-219 补两种终态）：
 *   loading       —— 正在读（只应短暂出现）
 *   ready         —— 拿到真实窗口
 *   unknown-window—— 指定了模型但认不到它的窗口
 *   no-model      —— 压根没有可算的模型（没选模型/没识别到当前模型）
 *   unreachable   —— 指定了模型但这次没读到（失败/超时），可点重试
 */
type MeterStatus = 'loading' | 'ready' | 'unknown-window' | 'no-model' | 'unreachable';

/** 读取预算的等待上限：超过就当「这次没读到」，绝不让读数永远停在「读取中」 */
export const BUDGET_TIMEOUT_MS = 8_000;

/** 给请求加一道时限（超时按失败处理，不是永远等） */
function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('timeout')), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err) => {
        clearTimeout(timer);
        reject(err);
      },
    );
  });
}

export const ContextBudgetBar: React.FC<ContextBudgetBarProps> = ({
  novelId,
  chapterId,
  modelId,
  activeTokenCount = 0,
  sessionStats,
  actualProviderUsage,
  inputBreakdown,
  style,
  className,
}) => {
  const [budget, setBudget] = useState<BudgetData | null>(null);
  // 四态：读取中 / 拿到真实上限 / 窗口没识别到 / 压根没取到。
  // T-210 缺陷①：拿不到时绝不允许画成 0%（旧实现 catch 之后 budget 仍为 null，界面永远停在"读取中"）。
  const [status, setStatus] = useState<MeterStatus>('loading');
  const retryCountRef = useRef(0);

  const fetchBudget = useCallback(async () => {
    // 已在「已就绪」时不退回读取中，避免同一份数字闪一下（换模型由新荷载覆盖）
    setStatus((prev) => (prev === 'ready' ? 'ready' : 'loading'));
    // 有没有明确指定模型：决定「读不到」时该说「未选择模型」还是「读取失败」
    const hasModel = String(modelId ?? '').trim().length > 0;
    try {
      const res: any = await withTimeout(
        client.get('/context/budget', {
          params: { novel_id: novelId, chapter_id: chapterId, model_id: modelId },
          headers: { 'X-Silent-Error': '1' },
        }),
        BUDGET_TIMEOUT_MS,
      );
      const payload = pickBudgetPayload(res);
      retryCountRef.current = 0;
      if (payload && isWindowKnown(payload)) {
        setBudget(payload);
        setStatus('ready');
        return;
      }
      // 没拿到可用窗口：没有模型可算 ⇒ 未选择模型；指定了模型 ⇒ 窗口未识别
      setBudget(payload ?? null);
      setStatus(hasModel ? 'unknown-window' : 'no-model');
    } catch (err) {
      console.warn('[ContextBudgetBar] 获取上下文预算失败:', err);
      setBudget(null);
      // 同上：没指定模型时说「未选择模型」，指定了才说「读取失败」
      setStatus(hasModel ? 'unreachable' : 'no-model');
    }
  }, [novelId, chapterId, modelId]);

  useEffect(() => {
    retryCountRef.current = 0;
    fetchBudget();
  }, [fetchBudget]);

  // 后端冷启动预热期（前 2~5 秒）可能返回 503，自动退避重试最多 3 次，避免永久卡在「读取失败」
  useEffect(() => {
    if (status !== 'unreachable') return;
    if (retryCountRef.current >= 3) return;
    const delays = [2500, 5000, 10000];
    const delay = delays[retryCountRef.current] ?? 10000;
    const timer = globalThis.setTimeout(() => {
      retryCountRef.current += 1;
      void fetchBudget();
    }, delay);
    return () => globalThis.clearTimeout(timer);
  }, [status, fetchBudget]);

  const actualTokens = actualUsageTokens(actualProviderUsage);
  // 系统提示词目前没有可靠的客户端计数；有调用方给了才计入总量，没给就如实显示「未统计」，
  // 绝不再用 850 这种写死的默认值冒充真实装配（用户 2026-12-10 截图：分项与总数对不上）。
  const systemPromptTokens = Math.max(0, inputBreakdown?.systemPromptTokens ?? 0);

  if (status !== 'ready' || !budget) {
    // 拿不到上限/用量时如实说清楚是哪一种：既不是 0%，也不编数字；点击重试，宽度与正常态同位不跳动。
    // T-219：三种终态必须能分辨（窗口未识别 / 未选择模型 / 读取失败），不许都停在「读取中」。
    const label =
      status === 'no-model'
        ? CONTEXT_NO_MODEL_LABEL
        : status === 'unknown-window'
          ? CONTEXT_WINDOW_UNKNOWN_LABEL
          : status === 'loading'
            ? CONTEXT_METER_LOADING_LABEL
            : CONTEXT_METER_UNREADABLE_LABEL;
    const note =
      status === 'no-model'
        ? CONTEXT_NO_MODEL_NOTE
        : status === 'unknown-window'
          ? CONTEXT_WINDOW_UNKNOWN_NOTE
          : status === 'loading'
            ? CONTEXT_USAGE_HINT
            : CONTEXT_METER_UNREADABLE_NOTE;
    // 窗口未知时仍可展示「已用」这一侧的实测值（真实拿到的），但绝不出现百分比与上限数字。
    const measuredUsed = budget
      ? computeContextUsage({
        serverUsed: budget.used,
        activeTokenCount: activeTokenCount + systemPromptTokens,
        actualTokens,
        contextLimit: 0,
      }).used
      : 0;
    return (
      <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', ...style }} className={className}>
        <Tooltip
          placement="top"
          overlayClassName="ctx-budget-tip"
          title={
            <div className="cb-body">
              <div className="cb-hint">{CONTEXT_USAGE_HINT}</div>
              <div className="cb-hint" style={{ marginTop: 6 }}>
                {note}
              </div>
            </div>
          }
        >
          <span
            data-testid="context-meter-unknown"
            /* T-219：三种终态在 DOM 上可分辨（unknown-window / no-model / unreachable） */
            data-meter-state={status}
            data-window-known={status === 'unknown-window' ? 'no' : status === 'loading' ? 'pending' : 'unreachable'}
            style={{ cursor: 'pointer' }}
            onClick={fetchBudget}
          >
            {label}
            {status === 'unknown-window' && measuredUsed > 0 ? ` · 已用约 ${measuredUsed.toLocaleString()} tok（估算）` : ''}
          </span>
        </Tooltip>
      </div>
    );
  }

  const { context_limit, used, auto_clear, details, reserved } = budget;
  // 已知态一定拿得到正数上限（isWindowKnown 已保证），这里只做类型收窄
  const limit = typeof context_limit === 'number' && context_limit > 0 ? context_limit : 0;
  const window = typeof budget.window === 'number' && budget.window > 0 ? budget.window : limit + reserved;

  // 装配估算（服务端锚定 + 前端对话/草稿）与服务商真实 usage 取大：真实用量优先，
  // 这样「AI 用量 77.9k」时上下文不会再显示 0%。
  const { used: effectiveUsed } = computeContextUsage({
    serverUsed: used,
    activeTokenCount: activeTokenCount + systemPromptTokens,
    actualTokens: actualTokens,
    contextLimit: limit,
  });

  // 百分比按「真实已用 / 可用上限」算，可复算；超上限时封顶 100，不出现负剩余。
  const rawPct = limit > 0 ? Math.round((effectiveUsed / limit) * 100) : 0;
  const effectivePct = Math.min(100, Math.max(0, rawPct));
  const overLimit = limit > 0 && effectiveUsed > limit;
  const remainingTokens = remainingAfterUse(effectiveUsed, limit);

  const effectiveStatus: string = overLimit
    ? 'critical'
    : effectivePct >= 90 ? 'critical'
    : effectivePct >= 75 ? 'warning'
    : effectivePct >= 60 ? 'notice'
    : 'normal';
  const color = statusColor[effectiveStatus] || 'var(--ds-success)';

  return (
    <Tooltip
      placement="top"
      // 每次打开明细都重新取一次服务端装配数据：面板里的窗口/挂载区块随作品/章节变化，
      // 只在 mount 时取一次会让打开的面板停在旧值（用户反馈「数据不是实时同步」）。
      onOpenChange={(nextOpen) => { if (nextOpen) void fetchBudget(); }}
      // 宽度必须由外层容器给：antd 默认 .ant-tooltip-inner{max-width:250px}，
      // 而这里原来给内容写了 minWidth:260 —— 比自己的容器还宽，文字就溢出到面板外了。
      overlayClassName="ctx-budget-tip"
      title={
        <div className="cb-body">
          <div className="cb-hint" style={{ marginBottom: 8 }}>{CONTEXT_USAGE_HINT}</div>
          {/* 明细默认折叠：顶部只留占用% + 已用/上限 + 一句人话（2026-12-19 面板优化） */}
          {/* 顶部总览：大字占比 + 进度条 + 窗口来源（一眼看清「用了多少 / 上限多少 / 上限谁给的」） */}
          <div className="cb-head">
            <div className="cb-pct" style={{ color }}>
              约 {effectivePct}%<small>已占用（估算）</small>
            </div>
            <div className="cb-sub">
              <b>{formatContextUsage(effectiveUsed, limit)}</b>
              <div className="cb-sub-src">
                {formatContextWindowUsage(effectiveUsed, window, reserved)}
              </div>
            </div>
          </div>
          <div className="cb-bar">
            <i style={{ width: `${effectivePct}%`, background: color }} />
          </div>

          <details className="cb-details">
            <summary>查看明细（本地估算与服务商真实消耗分开列）</summary>
          {/* 口径说明：上限是模型给的，且更大的窗口不是白来的 */}
          <div className="cb-hint" data-testid="context-window-source">
            {CONTEXT_WINDOW_IS_MODEL_NOTE}
          </div>
          <div className="cb-hint" data-testid="context-window-cost">
            {CONTEXT_WINDOW_COST_HINT}
          </div>
          {overLimit ? (
            <div className="cb-hint" data-testid="context-over-limit" style={{ color: statusColor.warning }}>
              {CONTEXT_OVER_LIMIT_HINT}
            </div>
          ) : null}

          {/* 1. 这一轮要发给 AI 的内容（明确标注是估算，不与真实计费混充） */}
          <div className="cb-sec">
            <div className="cb-sec-title">
              <Icon name="layers" size={12} />
              本轮装配估算
              <span className="cb-tag" style={{ color: 'var(--ds-warning)' }}>本地估算</span>
            </div>
            {inputBreakdown ? (
              <>
                <div className="cb-row">
                  <span>系统设定</span>
                  <span>
                    {inputBreakdown.systemPromptTokens != null
                      ? `~${inputBreakdown.systemPromptTokens} tok`
                      : '未统计'}
                  </span>
                </div>
                <div className="cb-row"><span>对话历史累计</span><span>~{inputBreakdown.historyTokens ?? 0} tok</span></div>
                <div className="cb-row"><span>引用的作品/章节/设定</span><span>~{used} tok</span></div>
                <div className="cb-row"><span>手动引用的内容</span><span>~{inputBreakdown.contextAnchorTokens ?? 0} tok</span></div>
                <div className="cb-row"><span>输入框里还没发的</span><span>~{inputBreakdown.inputDraftTokens ?? 0} tok</span></div>
              </>
            ) : (
              <div className="cb-empty">包含作品设定、对话记录与当前输入</div>
            )}
          </div>

          {/* 2. 模型能装多少策略：三个数字一条链（窗口 − 预留 = 可用上限） */}
          <div className="cb-sec" data-testid="context-window-figures">
            <div className="cb-sec-title">
              <Icon name="gauge" size={12} />
              窗口与压缩
              <span className="cb-tag">来自模型</span>
            </div>
            <div className="cb-row" data-testid="context-window-origin">
              <span>窗口来源</span>
              <span>{describeWindowSource(budget.limit_source)}</span>
            </div>
            <div className="cb-row"><span>当前模型窗口</span><span>{window.toLocaleString()} tok</span></div>
            <div className="cb-row"><span>扣除输出预留</span><span>{reserved.toLocaleString()} tok</span></div>
            <div className="cb-row"><span>可用上限（窗口 − 预留）</span><span>{limit.toLocaleString()} tok</span></div>
            <div className="cb-row"><span>剩余可用空间</span><span>{remainingTokens.toLocaleString()} tok</span></div>
            <div className="cb-row">
              <span>空间状态</span>
              <span style={{ color }}>{statusText[effectiveStatus] || effectiveStatus}</span>
            </div>
            <div className="cb-row"><span>空间不够时自动压缩旧对话</span><span>{auto_clear ? '已开启' : '已关闭'}</span></div>
          </div>

          {/* 3. 服务商真实计费（唯一可与账单对齐的数字来源） */}
          <div className="cb-sec">
            <div className="cb-sec-title">
              <Icon name="globe" size={12} />
              服务商实际消耗
              <span className="cb-tag" style={{ color: 'var(--ds-success)' }}>API 真实返回</span>
            </div>
            {actualProviderUsage && (actualProviderUsage.totalTokens || actualProviderUsage.promptTokens) ? (
              <>
                <div className="cb-row"><span>输入消耗</span><span>{actualProviderUsage.promptTokens?.toLocaleString() ?? 0} tok</span></div>
                <div className="cb-row"><span>生成消耗</span><span>{actualProviderUsage.completionTokens?.toLocaleString() ?? 0} tok</span></div>
                <div className="cb-row"><span>本轮总计</span><span>{actualProviderUsage.totalTokens?.toLocaleString() ?? 0} tok</span></div>
                {actualProviderUsage.llmCalls ? (
                  <div className="cb-row"><span>调用次数</span><span>{actualProviderUsage.llmCalls} 次 AI</span></div>
                ) : null}
                {!!actualProviderUsage.cachedTokens && !!actualProviderUsage.promptTokens ? (
                  <div className="cb-row">
                    <span>缓存命中率</span>
                    <span>
                      {Math.round((actualProviderUsage.cachedTokens / actualProviderUsage.promptTokens) * 100)}%
                      <span className="cb-dim">（{actualProviderUsage.cachedTokens.toLocaleString()} 命中）</span>
                    </span>
                  </div>
                ) : null}
              </>
            ) : (
              <div className="cb-empty">服务商这次没返回真实用量；上面只是本地估算，不冒充计费</div>
            )}
          </div>

          {/* 4. 会话统计：全部真实数据；TTFT 未采集时如实写「尚未采集」，不编数字 */}
          {sessionStats && (sessionStats.modelMs > 0 || sessionStats.toolMs > 0) && (
            <div className="cb-sec">
              <div className="cb-sec-title">
                <Icon name="clock" size={12} />
                会话统计
                <span className="cb-tag">本会话累计</span>
              </div>
              <div className="cb-row"><span>模型用时</span><span>{formatDurationCn(sessionStats.modelMs)}</span></div>
              <div className="cb-row"><span>工具调用用时</span><span>{formatDurationCn(sessionStats.toolMs)}</span></div>
              <div className="cb-row"><span>调用次数</span><span>{sessionStats.llmCalls} 次 AI</span></div>
              {sessionStats.modelMs > 0 && sessionStats.completionTokens > 0 ? (
                <div className="cb-row">
                  <span>输出速度（TPS）</span>
                  <span>{Math.round(sessionStats.completionTokens / (sessionStats.modelMs / 1000))} tok/s</span>
                </div>
              ) : null}
              {sessionStats.avgTtftMs !== undefined ? (
                <div className="cb-row"><span>首 token 平均（TTFT）</span><span>{formatDurationCn(sessionStats.avgTtftMs)}</span></div>
              ) : (
                <div className="cb-row"><span>首 token 延迟（TTFT）</span><span className="cb-dim">尚未采集</span></div>
              )}
              <div className="cb-hint">
                模型用时 = 各轮总时长 − 工具调用用时；TPS = 输出 token ÷ 模型用时。
              </div>
            </div>
          )}

          {details?.section_types && details.section_types.length > 0 && (
            <div className="cb-sec">
              <div className="cb-sec-title">
                <Icon name="boxes" size={12} />
                本轮带上的内容块
                <span className="cb-tag">{details.sections || details.section_types.length} 个</span>
              </div>
              <div className="cb-empty">{details.section_types.join(' · ')}</div>
            </div>
          )}

          </details>
        </div>
      }
    >
      <Space size={6} align="center" style={{ cursor: 'pointer', ...style }} className={className} onClick={fetchBudget}>
        <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)', userSelect: 'none' }}>
          上下文用量
        </span>
        <Progress
          percent={effectivePct}
          size="small"
          strokeColor={color}
          showInfo={false}
          style={{ width: 68, margin: 0 }}
          railColor="var(--ds-border)"
        />
        <Tag color={color} style={{ fontSize: 10, padding: '0 4px', lineHeight: '18px', margin: 0, borderRadius: 3 }}>
          约{effectivePct}%
        </Tag>
        <span
          data-testid="context-window-usage"
          style={{ fontSize: 10, color: 'var(--ds-text-secondary)', opacity: 0.9 }}
        >
          {formatContextWindowUsage(effectiveUsed, window, reserved)}
        </span>
        {overLimit ? (
          // 超长材料的正解不是「无限」：直说分块/摘要，就摆在读数旁边
          <span data-testid="context-over-limit-badge" style={{ fontSize: 10, color: statusColor.warning, whiteSpace: 'nowrap' }}>
            {CONTEXT_OVER_LIMIT_BADGE}
          </span>
        ) : null}
      </Space>
    </Tooltip>
  );
};

export default ContextBudgetBar;
