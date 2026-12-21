import client, { aiClient } from './client';
import { unwrapPayload } from './unwrap';
import type { ApiResponse } from '../types/api';
import { useSettingsStore } from '../stores/useSettingsStore';
import { useTraceStore } from '../stores/useTraceStore';
import { resolveSendThinking } from '../lib/reasoning';
import { AUTO_EFFORT } from '../lib/effortSupport';
import {
  clearRetrySignal,
  judgeForSend,
  noteRetrySignal,
  noteToolActivity,
} from '../lib/autoThinking';
import { judgeLeaderForSend } from '../lib/autoLeaderMode';
// T-013o：创作面板的入口切换（老路径 /api/ai/chat/stream ↔ 服务端固定 creative 档的新入口）
import { LEGACY_CHAT_STREAM_ENDPOINT } from './agentTierEntry';
// T-360：轨迹 = 对话时间线的投影（同一条事件流、同一份解析，不另开一套）
import {
  projectTrace,
  markerKindOfPhase,
  type TraceMarker,
  type TraceRunStatus,
} from '../components/ai/trace/traceProjection';
// T-430：冷启动实测样本（最近几次 boot 耗时的中位数 ⇒ 界面上的「预计还需 N 秒」）
import { pushBootSample } from '../components/ai/bootEstimate';
// T-449：传输层（默认 SSE；判定被边缘缓冲就自动切 WS，输出对下游完全同形的字节流）
import { openChatStreamTransport } from './aiWs';
// 批次 H：所有 AI 对话入口按 novel_id 自动携带作者创作策略（锁定内容/边界/去AI味/补充要求）。
// enhancementTypes 是纯函数模块，不反向依赖 UI，这里只读 localStorage。
import { readStoredGenerationStrategy } from '../views/editor/enhancementTypes';
import { classifyAIError } from '../utils/aiErrorHandler';

/**
 * 对话结果即模型状态的最新证据：
 * - 成功 → 立即刷新为在线（不再依赖用户手动「重新检查」）
 * - 失败 → 若是模型不可用类错误，立即标记连接失败（面板与聊天错误同步）
 */
function markChatModelHealthy(model: { id?: string } | null | undefined): void {
  const id = String(model?.id || '').trim();
  if (!id) return;
  useSettingsStore.getState().setModelConnectionStatus(id, 'connected');
}

function markChatModelFailure(
  model: { id?: string } | null | undefined,
  error: unknown,
): void {
  const id = String(model?.id || '').trim();
  if (!id) return;
  const classified = classifyAIError(error);
  // 工具/业务类 unknown 不误伤模型的在线状态；连接、鉴权、限流、超时、服务异常都要落状态。
  if (classified.kind === 'unknown') return;
  useSettingsStore.getState().setModelConnectionStatus(id, 'error', classified.short);
}

/**
 * C-12（T-400）：后端 done.citations 的形状（引用逐条回查的结论）。
 * 只用行内结构声明，不从 components 反向 import —— 后端给什么就带什么，前端不重算。
 */
type CitationReportWire = {
  total: number;
  verified: number;
  missing: string[];
  unreachable: string[];
};

/**
 * C-13（T-406）：SSE `done` 事件带到前端的**唯一白名单**。
 *
 * 后端加了字段而这里没写，组件就永远拿不到 —— 那时只能按同一份规则在前端再判一次，
 * 两份逻辑必然分叉（后端改了判据，前端还按老规则报）。所以本轮把 T-390 已有的
 * 「本轮证据」字段一并透传：
 *   · unverifiedClaims ← done.unverified_claims（零工具调用却写了链接/检索声明）
 *   · toolCalls        ← done.tool_calls（本轮真实工具调用数）
 *   · memoryWritten    ← done.memory_written（本轮是否真的写进情节记忆）
 * 字段缺省 = 这个后端还没给（旧后端 / 非内核链路），调用方必须能分清「false」和「没给」，
 * 所以这里用可选字段、缺省时不补默认值。
 */
/** 认知 L4：后端 context_manifest 事件（本轮实际注入的上下文清单，只报告不改变行为）。 */
export interface ChatContextManifestItem {
  id: string;
  label: string;
  /** always=每轮固定；auto=自动注入；explicit=用户显式引用 */
  kind?: string;
  chars?: number;
  removable?: boolean;
  /** 输入侧片段预览（点击可展开；没有预览表示该项只有元数据） */
  preview?: string;
  /** 明细说明（如记忆命中条数/通道/id），点击展开查看 */
  detail?: string;
}
export interface ChatContextManifest {
  engine?: string;
  items: ChatContextManifestItem[];
}

/** 后端 error 帧里可展示/可诊断的结构化字段（缺失即无）。 */
export interface ChatFailureDetails {
  reasonKind?: string;
  /** 服务方原始原因（可能是英文；只进“查看原始错误信息”，不直接当主文案） */
  rawReason?: string;
  status?: string;
  attempts?: Array<{
    provider?: string;
    model_id?: string;
    model?: string;
    kind?: string;
    status?: string;
    reason?: string;
  }>;
  suggestion?: string;
}

export interface ChatStreamFinalData {
  thinking?: string;
  toolDecision?: ToolDecisionInfo;
  sources?: ChatSource[];
  /** 本轮上下文清单（后端 context_manifest） */
  contextManifest?: ChatContextManifest;
  aborted?: boolean;
  hasToolActivity?: boolean;
  qualityGate?: QualityGateInfo;
  userQuestions?: ChatUserQuestion[];
  ttftMs?: number;
  protocolGuard?: ProtocolGuardInfo;
  researchStatus?: 'DONE' | 'TIMEOUT' | 'ERROR' | 'CANCELLED';
  timeline?: MessageTimelineItem[];
  elapsedSeconds?: number;
  citations?: CitationReportWire;
  /** 后端 done.unverified_claims：本轮零工具调用却写了链接/「已检索」这类声明 */
  unverifiedClaims?: boolean;
  /** 后端 done.tool_calls：本轮真实工具调用数 */
  toolCalls?: number;
  /** 后端 done.memory_written：本轮是否真的把对话写进情节记忆 */
  memoryWritten?: boolean;
}

/**
 * 「深度思考」的唯一真源：settings store 的推理档位（模型控件 AIModelControl 旁可选、可写）。
 * 旧版 localStorage 布尔开关 agent_enableThinking 的唯一写入点随 AgentCenter 一起删除，
 * 读它恒为 false（历史模型因此永远拿不到深度思考）——已整块移除，不再保留半死开关。
 */
function reasoningRequested(selected: string): boolean {
  return typeof selected === 'string' && selected !== '' && selected !== 'off';
}

/** 「自动」判定只读最后一条用户原话（系统提示 / 工具结果不参与判定） */
export function lastUserMessageText(messages: Array<Record<string, any>>): string {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i];
    if (!message || message.role !== 'user') continue;
    const content = message.content;
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) {
      return content
        .map((part) => (typeof part === 'string' ? part : String((part as { text?: string })?.text || '')))
        .join('');
    }
  }
  return '';
}

/** 附加提示并成一条系统消息：不改用户原话，也不改已有系统提示的内容 */
function withThinkingHint(
  messages: Array<Record<string, any>>,
  hint: string,
): Array<Record<string, any>> {
  return [{ role: 'system', content: hint }, ...messages];
}

/**
 * 思考强度落到请求体 —— **两条发送路径共用这一处**（T-355，避免两处分叉）。
 *
 * 1. 选「自动」：按规则表现场判定一次（judgeForSend：同一段文本只判一次，结论进记录）；
 * 2. 结论落成 effort + thinking + 附加提示（resolveSendThinking，唯一真源）；
 * 3. reasoning_effort 照发 —— 上游认这个字段，但它**不决定思考量**（T-343 实测）；
 * 4. 附加提示并成 system 消息 —— 这是提示层面的差别，不是模型原生档位；
 * 5. 判定结果写进请求体 auto_thinking（事后核对用；后端不读未知字段，不会被当档位）。
 */
function applyThinkingPlan(
  payload: Record<string, any>,
  messages: Array<Record<string, any>>,
  model: Record<string, any> | null | undefined,
  selected: string,
): void {
  const autoVerdict = selected === AUTO_EFFORT
    ? judgeForSend({ text: lastUserMessageText(messages) })
    : null;
  const plan = resolveSendThinking(model, selected, autoVerdict ? autoVerdict.think : null);
  payload.reasoning_effort = plan.effort;
  payload.enable_thinking = plan.thinking;
  if (plan.hint) payload.messages = withThinkingHint(messages, plan.hint);
  if (autoVerdict) {
    payload.auto_thinking = {
      rule: autoVerdict.ruleId,
      think: autoVerdict.think,
      why: autoVerdict.why,
    };
  }
  // 没有模型对象时维持旧口径（不发档位，但仍表达"想思考"）
  if (!model && reasoningRequested(selected)) payload.enable_thinking = true;
}

/** 指挥模式自适应：逐轮自动判定（复杂多步自动开/简单自动关），不让用户选 */
function applyLeaderPlan(payload: Record<string, any>, messages: Array<Record<string, any>>): void {
  const verdict = judgeLeaderForSend(lastUserMessageText(messages));
  if (verdict.active) {
    payload.leader_mode = true;
    payload.leader_mode_reason = verdict.why;
  }
  // 子代理自动委派：同一判定信号更强才派，后端据此注入委派合同
  if (verdict.delegate) {
    payload.auto_delegate = true;
    payload.auto_delegate_reason = verdict.delegateWhy;
  }
}

export const aiApi = {
  // AI 续写
  continue: (params: { content: string; context?: string; maxTokens?: number }) =>
    aiClient.post<any, ApiResponse<{ content: string; continued_text?: string }>>('/ai/continue', {
      ...params,
      context: params.context || params.content,
    }),

  // AI 润色
  polish: (params: { content?: string; text?: string; style?: string; intensity?: number; focus?: string[]; signal?: AbortSignal }) => {
    const { signal, ...body } = params;
    return aiClient.post<any, ApiResponse<{ content: string; polished_text?: string; suggestions: string[] }>>('/ai/polish', {
      ...body,
      text: params.text ?? params.content ?? '',
      content: params.content ?? params.text ?? '',
    }, signal ? { signal } : undefined);
  },

  // 文本优化
  optimize: (params: { content?: string; text?: string; type?: 'expand' | 'condense' | 'rewrite' | string; optimize_type?: string }) =>
    aiClient.post<any, ApiResponse<{ content: string; optimized_text?: string }>>('/ai/optimize', {
      ...params,
      text: params.text ?? params.content ?? '',
      content: params.content ?? params.text ?? '',
      optimize_type: params.optimize_type ?? params.type ?? 'readability',
    }),

  // 33维审计：只有评审模型真的返回可解析评分才有分。
  // available=false 时调用方必须显示「暂无评分」，不得把空结果当 0 分展示。
  audit: (params: { text: string; dimensions?: string[] }) =>
    aiClient.post<any, ApiResponse<{
      available: boolean;
      reason?: string;
      audit_results: Array<{ dimension: string; score: number; comment: string }>;
      overall_score: number | null;
      dimensions_checked: string[];
      model?: string;
    }>>('/ai/audit', params),

  // 获取模型列表
  listModels: () =>
    client.get<any, ApiResponse<{ id: string; name: string; provider: string }[]>>('/ai/models'),

  // 运行流水线
  runPipeline: (params: { pipelineId: string; input: Record<string, any> }) =>
    aiClient.post<any, ApiResponse<{ runId: string; status: string }>>('/ai/pipeline/run', params),

  // 去AI味（Humanizer-zh）
  humanize: (params: { text: string; stylePreset?: string }) =>
    aiClient.post<any, ApiResponse<{
      score: { conciseness: number; flow: number; directness: number; rhythm: number; trust: number };
      total_score: number;
      audit_log: Array<{ pattern: string; raw: string; fixed: string; reason: string }>;
      humanized_text: string;
      is_fallback: boolean;
      style_preset: string;
    }>>('/ai/humanize', params),

  // 抽卡对比模式：同一模型高温度并发生成多个候选版本
  drawCardCompare: (params: {
    prompt: string;
    context?: string;
    count?: number;
    temperature?: number;
    maxTokens?: number;
  }) =>
    aiClient.post<any, ApiResponse<{
      candidates: Array<{ index: number; content: string; word_count: number; status: string; error?: string }>;
      total: number;
      success: number;
      failed: number;
      model: string;
      temperature: number;
    }>>('/ai/draw-card-compare', params),

  // 正文抽卡 / 多模型分屏同写：完整一致性闭环生成（含 Generation Base Freeze + Context Manifest）
  generateCards: (params: {
    novel_id: string;
    chapter_id: string;
    chapter_number?: number;
    title?: string;
    existing_text: string;
    card_count?: number;
    target_word_count?: number;
    instruction?: string;
    model?: string;
    provider?: string;
    strategy?: any;
    models?: Array<{ id?: string; model?: string; provider?: string; label?: string }>;
  }, config?: any) =>
    aiClient.post<any, ApiResponse<{
      task_id: string;
      cards: Array<{
        id: string;
        direction: string;
        preview: string;
        content: string;
        word_count: number;
        continuity: { status: string; issues: string[] };
        risk_level: string;
        model: string;
        provider?: string;
        model_label?: string;
        elapsed_ms?: number;
        temperature: number;
        status: string;
        error?: string;
        transitions?: Array<{ entity_type: string; entity_name: string; from_state: string; to_state: string; risk_level: string }>;
      }>;
      total: number;
      success: number;
      failed: number;
      model: string;
      temperature: number;
      generation_base_frozen: boolean;
      context_manifest_stored: boolean;
    }>>('/ai/generate-cards', params, config),

  // 原子提交：Compatibility Check → Optimistic Commit Gate → Atomic Commit
  commitCard: (params: {
    card_id: string;
    instruction?: string;
    model?: string;
  }) =>
    aiClient.post<any, ApiResponse<{
      commit_id: string;
      compatibility: 'DIRECT_REUSE' | 'ADAPT_REQUIRED' | 'INVALID';
      atomic_commit: boolean;
      body_revision_id: string;
      chapter_id: string;
      word_count: number;
      transitions_confirmed: number;
      transitions?: Array<{ entity_type: string; entity_name: string; from_state: string; to_state: string; evidence_span: string; risk_level: string }>;
      warnings: string[];
      updated_at?: string;
    }>>('/ai/commit-card', params),

  // 风格技能自动生成：从小说文本分析风格，生成可复用的风格技能指南
  generateStyleSkill: (params: {
    novel_text: string;
    skill_name?: string;
  }) =>
    aiClient.post<any, ApiResponse<{
      skill_name: string;
      content: string;
      text_length: number;
    }>>('/ai/generate-style-skill', params),

  // AI 命名生成：角色/地点/招式/道具名称
  generateNames: (params: {
    category: 'character' | 'location' | 'skill' | 'item' | 'organization';
    context?: string;
    count?: number;
    style?: string;
  }) =>
    aiClient.post<any, ApiResponse<{
      category: string;
      names: Array<{ name: string; desc: string }>;
      total: number;
    }>>('/ai/generate-names', params),

  // 联网搜索辅助创作：DuckDuckGo 免费搜索，无需 API Key
  webSearch: (params: {
    query: string;
    max_results?: number;
  }) =>
    aiClient.post<any, ApiResponse<{
      query: string;
      results: Array<{ title: string; url: string; snippet: string }>;
      total: number;
      error?: string;
    }>>('/ai/web-search', params),

  // 密钥池健康状态（多密钥自动轮换）
  getKeyPools: () =>
    client.get<any, ApiResponse<Array<{
      baseUrl: string;
      keys: Array<{
        keyId: string;
        maskedKey: string;
        label: string;
        enabled: boolean;
        status: string;
        statusLabel: string;
        cooldownUntil: number;
        failCount: number;
        lastError: string;
        lastUsedAt: number;
      }>;
    }>>>('/ai/model-config/key-pools'),

  // 手动解除密钥冷却/标记
  resetKeyPool: (params: { baseUrl: string; keyId: string }) =>
    client.post<any, ApiResponse<{ message: string }>>('/ai/model-config/key-pools/reset', params),

  // T-401：模型配置账本（data.providers 每行带 protocol / modelCount / keyCount，密钥只给掩码）
  getModelConfigLedger: () =>
    client.get<any, ApiResponse<{ providers?: any[]; models?: any[] }>>('/ai/model-config'),

  // T-401：只改提供商层（密钥/名称/地址/协议/启用）——改一次，它下面所有模型同时生效
  updateModelProviders: (providers: Array<Record<string, any>>, allowShrink?: boolean) =>
    client.put<any, ApiResponse<{ providers: any[] }>>('/ai/model-config/providers', { providers, allowShrink }),

  // 原子化删除提供商（物理删除提供商及下属所有模型，级联清洗残留，放行 D3 缩水）
  deleteProvider: (providerId: string) =>
    client.delete<any, ApiResponse<{ message: string }>>('/ai/model-config/providers/' + encodeURIComponent(providerId)),

  // T-401：删单个模型
  deleteModelEntry: (modelId: string) =>
    client.delete<any, ApiResponse<{ message: string }>>('/ai/config/models/' + encodeURIComponent(modelId)),

  // 多模态生成
  generateImage: (params: {
    prompt: string; provider: string; modelId: string; apiKey?: string; keyId?: string; baseUrl: string;
    width?: number; height?: number; steps?: number; guidanceScale?: number; seed?: number; negativePrompt?: string;
  }) => aiClient.post<any, ApiResponse<{ imageBase64?: string; imageUrl?: string; format?: string }>>('/ai/generate-image', params),

  generateVideo: (params: {
    prompt: string; provider: string; modelId: string; apiKey?: string; keyId?: string; baseUrl: string;
    fps?: number; frames?: number; width?: number; height?: number;
  }) => aiClient.post<any, ApiResponse<{ videoUrl?: string; videoBase64?: string; format?: string }>>('/ai/generate-video', params),

  /**
   * SSE 流式生图：返回 AbortController + 回调
   * 事件序列：image_start → image_progress* → image_result → image_end
   *           或 image_error / cancelled
   */
  generateImageStream: (
    params: {
      prompt: string; provider: string; modelId: string; apiKey?: string; keyId?: string; baseUrl: string;
      width?: number; height?: number; steps?: number; guidanceScale?: number; seed?: number; negativePrompt?: string;
      signal?: AbortSignal;
    },
    callbacks: {
      onStart?: () => void;
      onProgress?: (message: string) => void;
      onResult?: (result: { imageBase64?: string; imageUrl?: string; format?: string }) => void;
      onEnd?: () => void;
      onError?: (error: string) => void;
      onCancelled?: () => void;
    },
  ): AbortController => {
    const controller = new AbortController();
    if (params.signal) {
      if (params.signal.aborted) {
        controller.abort();
      } else {
        params.signal.addEventListener('abort', () => controller.abort(), { once: true });
      }
    }

    const { signal: _signal, ...bodyParams } = params;

    (async () => {
      let idleTimer: ReturnType<typeof setTimeout> | null = null;
      let settled = false;

      const settle = () => {
        if (settled) return;
        settled = true;
        if (idleTimer) clearTimeout(idleTimer);
      };

      const resetIdleTimer = () => {
        if (idleTimer) clearTimeout(idleTimer);
        idleTimer = setTimeout(() => {
          if (settled) return;
          settled = true;
          controller.abort();
          callbacks.onError?.('图片生成响应超时（长时间无新内容），请重试');
        }, 120 * 1000); // 120s 空闲超时（image_progress 会重置）
      };

      try {
        const resp = await fetch('/api/ai/generate-image/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(bodyParams),
          signal: controller.signal,
        });

        if (!resp.ok) {
          const errText = await resp.text().catch(() => `HTTP ${resp.status}`);
          settle();
          callbacks.onError?.(`生图请求失败: ${errText}`);
          return;
        }

        const reader = resp.body!.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';
          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed.startsWith('data: ')) continue;
            try {
              const data = JSON.parse(trimmed.slice(6));
              if (data.type === 'image_start') {
                resetIdleTimer();
                callbacks.onStart?.();
              } else if (data.type === 'image_progress') {
                resetIdleTimer();
                callbacks.onProgress?.(data.message || '正在生成图片…');
              } else if (data.type === 'image_result') {
                settle();
                callbacks.onResult?.({
                  imageBase64: data.imageBase64,
                  imageUrl: data.imageUrl,
                  format: data.format,
                });
              } else if (data.type === 'image_end') {
                settle();
                callbacks.onEnd?.();
              } else if (data.type === 'image_error') {
                settle();
                callbacks.onError?.(data.message || '生图失败');
              } else if (data.type === 'cancelled') {
                settle();
                callbacks.onCancelled?.();
              }
            } catch { /* skip malformed lines */ }
          }
        }
        settle();
      } catch (e: any) {
        if (e?.name === 'AbortError') {
          settle();
          callbacks.onCancelled?.();
        } else {
          settle();
          callbacks.onError?.(e?.message || '生图请求失败');
        }
      }
    })();

    return controller;
  },
};

/** 单次对话的真实 token 消耗（后端从 API usage 字段捕获，含 Agent 多轮累加） */
export interface ChatUsage {
  promptTokens: number;
  completionTokens: number;
  cachedTokens: number;
  totalTokens: number;
  llmCalls: number;
  /** 实测首 token 延迟（ms，来自后端 metrics 事件）。未采集时不存在，界面须显示"尚未采集"。 */
  ttftMs?: number;
}

/**
 * 后端统一底座 ToolDecision 层的审计返回：
 * mode = NO_TOOL / PROJECT_SEARCH / WEB_SEARCH / PROJECT_SEARCH_AND_WEB_SEARCH
 */
export interface ToolDecisionInfo {
  mode: 'NO_TOOL' | 'PROJECT_SEARCH' | 'WEB_SEARCH' | 'PROJECT_SEARCH_AND_WEB_SEARCH' | 'AGENT_TOOL';
  reason_code?: string;
  confidence?: number;
}

/**
 * AI 回答的结构化来源审计（后端 /ai/chat 返回）：
 * - type='novel'：当前作品知识库 / 勾选参考作品 / 提问中提及自动识别（novel_id 为创作侧 id）
 * - type='web'：DuckDuckGo 联网搜索结果
 */
export interface ChatSource {
  type: 'novel' | 'web';
  /** 创作库作品 id（不是 reader 侧 bridge-{id}，前端跳转以此为准） */
  novel_id?: number | string;
  /** reader 侧镜像 id（bridge-{novel_id}），仅审计用 */
  reader_novel_id?: string;
  novel_title?: string;
  /** 来源通道：knowledge_base=知识库检索 / novel_memory=作品长记忆 RAG */
  source?: string;
  chapters?: Array<{
    chapter: number;
    /** 创作库真实章节 id，供 /chapters/{novel_id}?chapter= 跳转 */
    chapter_id?: number | string;
    title?: string;
    snippet?: string;
  }>;
  url?: string;
  title?: string;
}

/**
 * Answer Integrity V1：后端 Quality Gate 随流下发的提交指令。
 * commit 边界的唯一权威依据：
 * - allow_commit=false（decision=FAIL）→ 不得将原始回答写入聊天历史；
 * - commit_action=commit_with_disclaimer（PARTIAL）→ 提交原文 + disclaimer 后缀。
 */
/** 助手主动提问（ask_user_question，对齐 DSH 的同名工具） */
export interface ChatUserQuestionOption {
  label: string;
  description?: string;
}

export interface ChatUserQuestion {
  id: string;
  header?: string;
  question: string;
  /** DSH plan-review 等场景的补充正文（例如完整 plan markdown） */
  detail?: string;
  /** DSH 展示意图：plan-review 表示这张卡是计划审批 */
  intent?: { kind: string; approve?: string };
  /** 后端始终归一化成对象；这里同时接受纯字符串（历史会话/外部来源的防御） */
  options?: Array<ChatUserQuestionOption | string>;
  multi_select?: boolean;
}

/** P0-7：内核 todo_write 的任务清单（全量） */
export type ChatTodoStatus = 'pending' | 'in_progress' | 'completed';

export interface ChatTodoItem {
  content: string;
  status: ChatTodoStatus;
}

export interface ChatTodoCounts {
  pending: number;
  inProgress: number;
  completed: number;
}

/** P0-7：内核 goal 三件套的目标状态（phase 四态） */
export interface ChatGoalState {
  id: string;
  revision: number;
  objective: string;
  phase: 'active' | 'paused' | 'blocked' | 'complete' | string;
  roundsStarted?: number;
  maxGoalRounds?: number;
  blockedReason?: { code?: string; message?: string };
}

/** P0-7：schedule_* 的单条提醒 */
export interface ChatScheduleItem {
  id: string;
  title?: string;
  prompt?: string;
  scheduledAt?: string;
  state?: string;
  kind?: string;
  everySeconds?: number;
}

export interface ChatScheduleEvent {
  action: 'list' | 'create' | 'update' | 'delete' | string;
  items: ChatScheduleItem[];
  item?: ChatScheduleItem | null;
  id?: string;
  pending?: boolean;
  title?: string;
  prompt?: string;
}

/** P1-1：子代理（内核 subagent/start|end 投影） */
export interface ChatSubagentInfo {
  runId: string;
  provider: string;
  /** 梨白命名角色（排查员/核查员/资料员/修复员/审查员），后端从 brief 首行解析；无则不显示 */
  role?: string;
  childSessionId: string;
  local: boolean;
  status: 'running' | 'done' | 'failed' | 'cancelled';
  stopReason?: string;
  lastMessage?: string;
  /** 前端收到启动/结束事件的时刻（界面显示耗时，不靠内核字段） */
  startedAt?: number;
  finishedAt?: number;
}

/** P1-1：工作流阶段日志（内核 workflow/* 投影） */
export interface ChatWorkflowLogLine {
  seq: number;
  message: string;
}

/** P1-1：一条工作流的状态（按 workflowId 累积） */
export interface ChatWorkflowState {
  workflowId: string;
  meta?: Record<string, unknown>;
  title: string;
  phase: string;
  logs: ChatWorkflowLogLine[];
  agents: Array<{ seq: number; label: string; phase?: string; childId?: string; outcome?: string }>;
  status: 'running' | 'done' | 'failed';
  result?: { stopReason: string; error?: string; agentsStarted?: number };
}

/** P1-1：内核 workflow/* 事件的原始载荷（界面按 workflowId 累积） */
export interface ChatWorkflowEvent {
  type: string;
  workflowId?: string;
  meta?: Record<string, unknown>;
  title?: string;
  phase?: string;
  message?: string;
  seq?: number;
  label?: string;
  childId?: string;
  outcome?: string;
  stopReason?: string;
  error?: string;
  agentsStarted?: number;
}

/** P1-1：后台作业事件（内核 jobs.events 投影；job 形状随内核版本，前端只展示安全字段） */
export interface ChatJobEvent {
  jobType: string;
  job: Record<string, unknown> | null;
}

/** 协议体检：模型输出了本软件不认识的工具语法时的拦截结果 */
export interface ProtocolGuardInfo {
  found: boolean;
  /** 命中的语法种类：tool_call / invoke / function_calls */
  kinds: string[];
  /** 模型试图调用的工具名（如 bash） */
  names: string[];
  /** 给用户看的诚实说明 */
  notice: string;
  /** 整段都是协议语法（清洗后为空）→ 用 notice 顶替展示 */
  was_all_protocol: boolean;
  /** 清洗后的正文（已剔除协议语法） */
  cleaned: string;
}

export interface QualityGateInfo {
  decision: 'PASS' | 'PARTIAL' | 'FAIL';
  allow_commit: boolean;
  commit_action: 'commit' | 'commit_with_disclaimer' | 'commit_repaired' | 'block';
  disclaimer?: string;
  block_reason?: string;
  blocker_count?: number;
  major_count?: number;
  minor_count?: number;
  risk_tier?: string;
  repair_count?: number;
  answer_hash?: string;
  claim_count?: number;
  /** observe = 只体检、不改写（旧链路）；enforce = 会拦截 / 自动修复（DSH 路径） */
  mode?: 'observe' | 'enforce';
  rewritten?: boolean;
  issue_count?: number;
  /** 可读问题清单 */
  issues?: Array<{ validator?: string; severity?: string; message?: string }>;
  /** 未经裁决过滤的原始门禁决策（enforce 下 decision 只表达提交裁决） */
  gate_decision?: 'PASS' | 'PARTIAL' | 'FAIL';
  /** 是否存在真正阻断提交的失败项 */
  severe?: boolean;
  /** 原回答被自动修复并通过复核：正文应整段替换为 repaired_answer */
  repaired?: boolean;
  repaired_answer?: string;
  /** ProseForge 守卫结论（失败只标注，不阻断） */
  guards?: {
    available?: boolean;
    mode?: string;
    status?: string;
    score?: number;
    guards_run?: number;
    summary?: string;
    findings?: Array<{ level?: string; category?: string; message?: string }>;
    findings_count?: { error?: number; warning?: number; info?: number };
    error?: string;
  } | null;
}

/**
 * 统一 AI 对话接口（带真实用量版）
 * 自动从模型配置中读取当前默认模型（provider、model、apiKey、baseUrl）
 *
 * @param messages - 消息数组 [{ role: 'system'|'user'|'assistant', content: string }]
 * @param options - 可选参数（temperature、stream、novelId 等）
 * @returns { content, usage, sources } — AI 回复文本 + 真实 token 消耗 + 结构化来源审计
 */
export async function aiChatWithUsage(
  messages: Array<{ role: string; content: string }>,
  options?: {
    temperature?: number;
    maxTokens?: number;
    stream?: boolean;
    modelId?: string;
    novelId?: number;
    /** 记忆归属：孵化项目 id（后端按 project:<id> 隔离召回/写入） */
    incubationProjectId?: string;
    referenceNovelIds?: number[];
    webSearch?: boolean;
    authorRules?: boolean;
    /** 认知 L4：false = 本轮不召回跨会话记忆（后端默认开） */
    memoryRecall?: boolean;
    /** 认知 L4：false = 本轮不注入工作台契约（后端默认开） */
    workbenchContract?: boolean;
    leaderMode?: boolean;
    signal?: AbortSignal;
  },
): Promise<{ content: string; usage: ChatUsage | null; sources: ChatSource[]; toolDecision?: ToolDecisionInfo | null }> {
  // 从 store 读取当前模型配置
  const settingsState = useSettingsStore.getState();
  let model = settingsState.getCurrentModel();

  // 如果指定了 modelId，优先使用指定模型
  if (options?.modelId) {
    model = settingsState.models.find((m) => m.id === options.modelId) || model;
  }

  const payload: Record<string, any> = {
    messages,
    temperature: options?.temperature ?? model?.temperature ?? 1,
    max_tokens: options?.maxTokens ?? model?.maxTokens ?? 0,
    stream: options?.stream ?? false,
    // 性格场景自适应：后端按当前页面自动判定，不手动设置
    page_path: typeof window !== 'undefined' ? window.location.pathname : '',
  };

  // V19: 传递 novel_id 以启用 CreativeAgentLoop 的创作语境自动注入
  if (options?.novelId) {
    payload.novel_id = options.novelId;
    const strategy = readStoredGenerationStrategy(String(options.novelId));
    if (strategy) payload.strategy = strategy;
  }
  if (options?.incubationProjectId) {
    payload.incubation_project_id = options.incubationProjectId;
    payload.scene = 'incubate';
  }

  // V27: 跨书参考通道（AI 助手勾选的其他作品，后端经 build_knowledge_context 检索并标注来源）
  if (options?.referenceNovelIds && options.referenceNovelIds.length > 0) {
    payload.reference_novel_ids = options.referenceNovelIds;
  }

  // V27: 联网搜索通道（DuckDuckGo 免费，标注网络来源链接）。
  // 三态语义与后端 ai.py `web_flag`（None=自动 / True=强制 / False=关闭）对齐：
  // 必须显式携带 false 表达「关闭」，此前只在 true 时携带，调用方传 false 会被
  // 丢成「自动判定」，面板上的联网开关失去关闭语义。
  if (options?.webSearch !== undefined) {
    payload.web_search = options.webSearch;
  }

  // P1-7：作者规则本轮开关（两态）。只有「关」显式携带 author_rules=false，
  // 「开」不携带 —— 后端口径是 `request.get("author_rules") is not False`（默认开），
  // 与 ComposerAuthorRulesToggle.authorRulesPayload 同一份映射，不许两条口径。
  if (options?.authorRules === false) {
    payload.author_rules = false;
  }
  // 认知 L4：记忆召回 / 工作台契约同样只有显式 false 才关
  if (options?.memoryRecall === false) {
    payload.include_memory = false;
  }
  if (options?.workbenchContract === false) {
    payload.include_workbench_contract = false;
  }
  applyLeaderPlan(payload, messages as Array<Record<string, any>>);

  // 深度思考 / 推理强度（T-355）：选「自动」就先按规则表现场判一次，
  // 四档统一落成 thinking 开关 + 附加提示（resolveSendThinking，唯一真源）
  applyThinkingPlan(payload, messages as Array<Record<string, any>>, model, settingsState.reasoningEffort);

  // 传递新增的困惑度控制参数
  if (model) {
    payload.top_p = model.topP ?? 0.9;
    if (model.frequencyPenalty) payload.frequency_penalty = model.frequencyPenalty;
    if (model.presencePenalty) payload.presence_penalty = model.presencePenalty;
  }

  // 如果有模型配置，传入 provider、model、apiKey、baseUrl
  if (model) {
    payload.provider = model.provider;
    payload.model = model.model;
    if (model.apiKey) payload.apiKey = model.apiKey;
    if (model.baseUrl) payload.baseUrl = model.baseUrl;
  }

  let resp: any;
  try {
    resp = await aiClient.post<any, any>('/ai/chat', payload, options?.signal ? { signal: options.signal } : undefined);
  } catch (err) {
    // 上一条没成功：下一条按「重来」处理（规则表 R1 的输入之一）
    noteRetrySignal();
    // 对话失败即模型状态的最新证据：立即把在线改成连接失败，不再等用户重新检查。
    markChatModelFailure(model, err);
    throw err;
  }
  clearRetrySignal();
  // 成功一次就证明模型可用：同步刷新面板状态（含此前被标失败的情况）。
  markChatModelHealthy(model);

  // 兼容多种响应格式
  // axios 拦截器已返回 response.data，所以 resp 就是 { code, data, message }
  const content = resp?.data?.response || resp?.response || resp?.content || '';
  // V22.3: 后端返回的真实 token 消耗（无 usage 字段时返回 null，前端降级为估算展示）
  const rawUsage = resp?.data?.usage || resp?.usage || null;
  const usage: ChatUsage | null = rawUsage && typeof rawUsage.totalTokens === 'number' ? rawUsage : null;
  // V27: 结构化来源审计（当前作品/勾选参考/语言识别/联网搜索）
  const sources: ChatSource[] = Array.isArray(resp?.data?.sources) ? resp.data.sources : (Array.isArray(resp?.sources) ? resp.sources : []);
  // 统一底座：后端 ToolDecision 审计（NO_TOOL/PROJECT_SEARCH/WEB_SEARCH/混合），供编辑器抽屉展示本次是否联网/检索
  const rawDecision = resp?.data?.tool_decision || resp?.tool_decision || null;
  const toolDecision: ToolDecisionInfo | null =
    rawDecision && typeof rawDecision.mode === 'string'
      ? {
          mode: rawDecision.mode as ToolDecisionInfo['mode'],
          reason_code: rawDecision.reason_code,
          confidence: typeof rawDecision.confidence === 'number' ? rawDecision.confidence : undefined,
        }
      : null;
  return { content, usage, sources, toolDecision };
}

/**
 * 消息时间线条目：记录 SSE 事件的真实到达顺序（text/thinking/tool 三类段）。
 * 由 aiChatStream 在流内构建，渲染层按序穿插展示思考块与工具行（对标 DeepSeek 穿插形态）。
 */
/** P1-3：后端 `tool_result.view` 的结构化视图（抽不出就留空，前端不补默认值） */
export interface ToolResultViewInfo {
  kind?: string;
  result_chars?: number;
  result_preview?: string;
  truncated?: boolean;
  duration_ms?: number;
  exit_code?: number;
  signal?: string;
  error_kind?: string;
  /** file_read：读的是哪个文件 */
  path?: string;
  /** file_write / present：写/投递了哪些文件 */
  artifacts?: string[];
  /** search：命中的文件路径（不是猜的命中数） */
  matches?: string[];
}

export type MessageTimelineItem =
  | { kind: 'text'; text: string }
  | { kind: 'thinking'; text: string }
  | {
      kind: 'tool';
      call: {
        id: string;
        name: string;
        arguments?: Record<string, unknown>;
        status: 'running' | 'success' | 'error' | 'pending_confirm';
        message?: string;
        result?: string;
        error?: string;
        duration_ms?: number;
        /** T-342：这一步算什么卡片（内核没有「代码」事件类型：代码执行按工具名归类） */
        kind?: 'tool' | 'code';
        /** T-342：参数一行摘要（后端按真实参数生成，前端不自己拼） */
        summary?: string;
        /** P1-3：结构化结果视图（退出码 / 截断 / 落点 / 错误类别） */
        view?: ToolResultViewInfo;
        result_chars?: number;
        result_preview?: string;
        truncated?: boolean;
        exit_code?: number;
        signal?: string;
        error_kind?: string;
      };
    };

/** 轮级撤回（熔炼续轮）：删全部 text/thinking 段，保留工具步（交错边界不丢工具记录） */
export function retractTurnTimeline(timeline: MessageTimelineItem[]): MessageTimelineItem[] {
  return timeline.filter((it) => it.kind === 'tool');
}

/** appendTimelineEvent 接受的 SSE 事件（字段与后端 chat/stream 事件载荷对齐） */
export interface TimelineEvent {
  type:
    | 'content'
    | 'thinking'
    | 'tool_start'
    | 'tool_progress'
    | 'tool_result'
    | 'tool_confirm'
    /** T-342：内核（DSH）的工具调用事件名，语义等同 tool_start（开始执行） */
    | 'tool_call';
  content?: string;
  tool?: string;
  tool_call_id?: string;
  status?: string;
  message?: string;
  arguments?: Record<string, unknown>;
  result?: string;
  duration_ms?: number;
  error?: string;
  /** T-088 确认门一次性凭据：后端签发，执行时原样回传（参数指纹在服务端核销） */
  confirm_token?: string;
  /** T-342：工具 vs 代码执行（后端按工具名归类，前端只负责渲染成不同卡片） */
  kind?: 'tool' | 'code';
  /** T-342：参数一行摘要 */
  summary?: string;
  /** P1-3：结构化结果视图 */
  view?: ToolResultViewInfo;
  result_chars?: number;
  result_preview?: string;
  truncated?: boolean;
  exit_code?: number;
  signal?: string;
  error_kind?: string;
}

/** SSE 工具状态 → 时间线状态映射（与 GlobalAIAssistant.types 的 mapToolStatus 同语义，本地实现避免反向依赖成环） */
function mapTimelineToolStatus(sseStatus: string | undefined): 'running' | 'success' | 'error' {
  switch (sseStatus) {
    case 'done':
    case 'success':
      return 'success';
    case 'error':
    case 'cancelled':
      return 'error';
    default:
      return 'running';
  }
}

/**
 * 纯函数：把一条 SSE 事件按真实到达顺序归并进时间线。
 * - 文本/思考：仅当**上一个事件**同类时追加（lastKind 显式跟踪，工具事件按原位归并后
 *   数组末项可能仍是 text，靠数组自身推导会错误并段）；否则新开一段
 * - 工具：优先按 tool_call_id 精确归并；无 id 时 running 态按 name 匹配、终态回退同名最后一项（同 mergeToolProgress 语义）
 * 返回新数组（不可变更新，供 React 状态直接使用）。
 */
export function appendTimelineEvent(
  timeline: MessageTimelineItem[],
  evt: TimelineEvent,
  lastKind: 'text' | 'thinking' | 'tool' | null = timeline.length ? timeline[timeline.length - 1].kind : null,
): MessageTimelineItem[] {
  const last = timeline[timeline.length - 1];

  if (evt.type === 'content') {
    const delta = evt.content || '';
    if (delta && lastKind === 'text' && last && last.kind === 'text') {
      return [...timeline.slice(0, -1), { kind: 'text' as const, text: last.text + delta }];
    }
    if (!delta) return timeline;
    return [...timeline, { kind: 'text' as const, text: delta }];
  }

  if (evt.type === 'thinking') {
    const delta = evt.content || '';
    if (delta && lastKind === 'thinking' && last && last.kind === 'thinking') {
      return [...timeline.slice(0, -1), { kind: 'thinking' as const, text: last.text + delta }];
    }
    if (!delta) return timeline;
    return [...timeline, { kind: 'thinking' as const, text: delta }];
  }

  if (
    evt.type === 'tool_start'
    || evt.type === 'tool_call'
    || evt.type === 'tool_progress'
    || evt.type === 'tool_result'
  ) {
    if (!evt.tool || evt.tool === 'llm') return timeline; // llm 心跳事件不入时间线
    const status = mapTimelineToolStatus(evt.status);
    const isTerminal = evt.status === 'done' || evt.status === 'success' || evt.status === 'error';

    let matchIdx = -1;
    if (evt.tool_call_id) {
      matchIdx = timeline.findIndex((it) => it.kind === 'tool' && it.call.id === evt.tool_call_id);
    } else {
      matchIdx = timeline.findIndex(
        (it) => it.kind === 'tool' && it.call.name === evt.tool && it.call.status === 'running',
      );
      if (matchIdx < 0 && isTerminal) {
        // 终态兜底：同名最后一项（串行同名调用）
        for (let i = timeline.length - 1; i >= 0; i -= 1) {
          const it = timeline[i];
          if (it.kind === 'tool' && it.call.name === evt.tool) { matchIdx = i; break; }
        }
      }
    }

    if (matchIdx >= 0) {
      const it = timeline[matchIdx];
      if (it.kind !== 'tool') return timeline;
      const mergedCall = {
        ...it.call,
        id: evt.tool_call_id || it.call.id,
        status,
        arguments: evt.arguments && Object.keys(evt.arguments).length ? evt.arguments : it.call.arguments,
        message: evt.message || it.call.message,
        result: evt.result ?? (evt.message || it.call.result),
        duration_ms: evt.duration_ms ?? it.call.duration_ms,
        error: evt.error ?? it.call.error,
        kind: evt.kind === 'code' || it.call.kind === 'code' ? ('code' as const) : it.call.kind,
        summary: evt.summary || it.call.summary,
        view: evt.view ?? it.call.view,
        result_chars: evt.result_chars ?? it.call.result_chars,
        result_preview: evt.result_preview ?? it.call.result_preview,
        truncated: evt.truncated ?? it.call.truncated,
        exit_code: evt.exit_code ?? it.call.exit_code,
        signal: evt.signal ?? it.call.signal,
        error_kind: evt.error_kind ?? it.call.error_kind,
      };
      const next = timeline.slice();
      next[matchIdx] = { kind: 'tool', call: mergedCall };
      return next;
    }

    return [
      ...timeline,
      {
        kind: 'tool',
        call: {
          id: evt.tool_call_id || `tool-${evt.tool}-${Date.now()}`,
          name: evt.tool,
          arguments: evt.arguments && Object.keys(evt.arguments).length ? evt.arguments : {},
          status,
          message: evt.message,
          result: evt.result ?? (isTerminal ? evt.message : undefined),
          duration_ms: evt.duration_ms,
          error: evt.error,
          kind: evt.kind === 'code' ? 'code' : undefined,
          summary: evt.summary,
          view: evt.view,
          result_chars: evt.result_chars,
          result_preview: evt.result_preview,
          truncated: evt.truncated,
          exit_code: evt.exit_code,
          signal: evt.signal,
          error_kind: evt.error_kind,
        },
      },
    ];
  }

  if (evt.type === 'tool_confirm') {
    if (!evt.tool) return timeline;
    return [
      ...timeline,
      {
        kind: 'tool',
        call: {
          id: evt.tool_call_id || `confirm-${evt.tool}-${Date.now()}`,
          name: evt.tool,
          arguments: evt.arguments || {},
          status: 'pending_confirm',
        },
      },
    ];
  }

  return timeline;
}

/**
 * T-088 确认门一次性凭据暂存。
 * 后端在 tool_confirm 事件里下发 confirm_token（绑定工具名 + 参数指纹，一次性、有期限）；
 * 作者点「允许」时随执行请求原样回传，服务端核销通过才可能执行。这里只负责把
 * 「刚收到的那份确认」和「即将执行的那次调用」对上，安全判定全在服务端。
 */
interface PendingToolConfirm {
  tool: string;
  argumentsKey: string;
  confirmToken: string;
}

const pendingToolConfirms: PendingToolConfirm[] = [];
const PENDING_TOOL_CONFIRM_LIMIT = 32;

function toolConfirmArgsKey(args: Record<string, unknown> | undefined): string {
  const entries = Object.entries(args || {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return JSON.stringify(entries);
}

function rememberToolConfirm(tool: string, args: Record<string, unknown> | undefined, token: string): void {
  if (!token) return;
  const key = toolConfirmArgsKey(args);
  const at = pendingToolConfirms.findIndex((item) => item.tool === tool && item.argumentsKey === key);
  if (at >= 0) pendingToolConfirms.splice(at, 1);
  pendingToolConfirms.push({ tool, argumentsKey: key, confirmToken: token });
  while (pendingToolConfirms.length > PENDING_TOOL_CONFIRM_LIMIT) pendingToolConfirms.shift();
}

/** 刷新后 pending_confirm 步骤的凭据是否还在（不在=已失效，界面明示重发） */
export function hasToolConfirmToken(tool: string, args: Record<string, unknown> | undefined): boolean {
  const key = toolConfirmArgsKey(args);
  return pendingToolConfirms.some((item) => item.tool === tool && item.argumentsKey === key);
}

function takeToolConfirmToken(tool: string, args: Record<string, unknown> | undefined): string | undefined {
  const key = toolConfirmArgsKey(args);
  for (let i = pendingToolConfirms.length - 1; i >= 0; i -= 1) {
    const item = pendingToolConfirms[i];
    if (item.tool === tool && item.argumentsKey === key) {
      pendingToolConfirms.splice(i, 1);
      return item.confirmToken;
    }
  }
  return undefined;
}

/**
 * SSE 流式 AI 对话
 * 通过 fetch + ReadableStream 消费后端 /ai/chat/stream 的 SSE 数据
 * @param onChunk - 每次收到内容片段时的回调（accumulated 全量文本）
 * @param onThinking - 收到思考过程片段时的回调
 * @param onToolDecision - 收到工具决策时的回调
 * @param onSources - 收到来源信息时的回调
 * @param onDone - 流结束时的回调（含 usage 信息）
 * @returns AbortController 用于取消流
 */
export function aiChatStream(
  messages: Array<{ role: string; content: string | Array<Record<string, unknown>> }>,
  options: {
    temperature?: number;
    maxTokens?: number;
    modelId?: string;
    novelId?: number;
    /** 记忆归属：孵化项目 id（后端按 project:<id> 隔离召回/写入） */
    incubationProjectId?: string;
    referenceNovelIds?: number[];
    webSearch?: boolean;
    authorRules?: boolean;
    /** 认知 L4：false = 本轮不召回跨会话记忆（后端默认开） */
    memoryRecall?: boolean;
    /** 认知 L4：false = 本轮不注入工作台契约（后端默认开） */
    workbenchContract?: boolean;
    leaderMode?: boolean;
    sessionId?: string;
    /** 百书熔炼：只传会话 id，上下文由服务端组装 */
    fusionSessionId?: string;
    fusionMeta?: Record<string, unknown>;
    signal?: AbortSignal;
    /**
     * T-013o：流式端点（不传 = 老路径 /api/ai/chat/stream，行为与改造前完全一致）。
     * 创作面板经 resolveCreativePanelEndpoint() 取值：开关打开才会指到
     * /api/agent/chat/stream（服务端固定 creative 档）。事件格式两条路径相同。
     */
    endpoint?: string;
  },
  callbacks: {
    onChunk: (accumulated: string) => void;
    onThinking?: (thinking: string) => void;
    onToolDecision?: (toolDecision: ToolDecisionInfo) => void;
    onSources?: (sources: ChatSource[]) => void;
    /** 认知 L4：本轮上下文清单（后端在 done 前下发） */
    onContextManifest?: (manifest: ChatContextManifest) => void;
    onToolProgress?: (progress: { tool: string; tool_call_id?: string; status: string; message: string; arguments?: Record<string, unknown>; result?: string; duration_ms?: number; error?: string }) => void;
    /**
     * T-466：内核 `present` 的成功投递（成果画布的唯一数据源）。
     * 只转交，不在这里判断"能不能渲染" —— 那是 components/ai/presentedArtifacts 的事。
     */
    onPresented?: (frame: { turn?: number; tool_call_id?: string; files?: unknown }) => void;
    /** P2 确认门：模型请求执行 WRITE 工具（前端确认后经 executeAgentTool 执行） */
    onToolConfirm?: (c: { tool: string; tool_call_id?: string; arguments: Record<string, unknown>; confirm_token?: string; card_id?: string; capability?: string; capability_label?: string }) => void;
    /** P0-3：内核挂起提问（ask_user_question / plan review），本轮仍在等回答 */
    onUserQuestion?: (questions: ChatUserQuestion[], callId: string, chatSessionId?: string) => void;
    /** P0-7：todo_write 的全量清单（任务面板实时数据源） */
    onTodo?: (todos: ChatTodoItem[], counts: ChatTodoCounts) => void;
    /** P0-7：goal 状态（goal=null 表示没有目标/已清空） */
    onGoal?: (goal: ChatGoalState | null, meta?: { pending?: boolean; objective?: string }) => void;
    /** P0-7：schedule_* 的列表/单条/删除投影 */
    onSchedule?: (event: ChatScheduleEvent) => void;
    /** P1-1：子代理启动（内核 subagent/start） */
    onSubagentStarted?: (info: ChatSubagentInfo) => void;
    /** P1-1：子代理结束（内核 subagent/end） */
    onSubagentFinished?: (info: ChatSubagentInfo) => void;
    /** P1-1：工作流事件（start/phase/log/agent/end，按 workflowId 累积由界面负责） */
    onWorkflow?: (event: ChatWorkflowEvent) => void;
    /** P1-1：后台作业事件 */
    onJob?: (event: ChatJobEvent) => void;
    /** P1-B：改写补丁或草稿对比事件（实时触发编辑器预览沙盒或主编审批流） */
    onDraftPatch?: (patch: {
      content?: string;
      diff?: any;
      dialogId?: string;
      intent?: string;
      stats?: any;
    }) => void;
    /** 消息时间线：SSE 事件按真实到达顺序归并（穿插渲染思考/工具/正文的单一数据源） */
    onTimeline?: (timeline: MessageTimelineItem[]) => void;
    /**
     * T-430：引擎就绪（首次收到后端 session / status 事件）。
     * 首字之前的十多秒是内核进程冷启动（T-392 实测 8~13 秒，期间零事件），
     * 这条回调让界面能把「正在启动」换成「已就绪，等待模型」。
     */
    onEngineReady?: () => void;
    onDone: (usage: ChatUsage | null, finalData?: ChatStreamFinalData) => void;
    onError: (error: string, failure?: ChatFailureDetails) => void;
    onTraceEvent?: (event: { trace_id: string; request_id: string; generation_id: string; event_type: string; summary: string; status: string; duration_ms?: number; stage?: string; metadata?: Record<string, any> }) => void;
  },
): AbortController {
  const controller = new AbortController();
  // 接通外部 abort 信号：外部取消（停止生成/回退/卸载）时同步取消内部流
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort();
    } else {
      options.signal.addEventListener('abort', () => controller.abort(), { once: true });
    }
  }
  const settingsState = useSettingsStore.getState();
  let model = settingsState.getCurrentModel();
  if (options.modelId) {
    model = settingsState.models.find((m) => m.id === options.modelId) || model;
  }

  const payload: Record<string, any> = {
    messages,
    temperature: options.temperature ?? model?.temperature ?? 1,
    max_tokens: options.maxTokens ?? model?.maxTokens ?? 0,
    page_path: typeof window !== 'undefined' ? window.location.pathname : '',
  };
  if (options.novelId) {
    payload.novel_id = options.novelId;
    const strategy = readStoredGenerationStrategy(String(options.novelId));
    if (strategy) payload.strategy = strategy;
  }
  if (options.incubationProjectId) {
    payload.incubation_project_id = options.incubationProjectId;
    payload.scene = 'incubate';
  }
  if (options.referenceNovelIds?.length) payload.reference_novel_ids = options.referenceNovelIds;
  // 与 aiChatWithUsage 同款三态语义：true=强制联网 / false=明确关闭 / 不传=后端 ToolDecision 自动
  if (options.webSearch !== undefined) payload.web_search = options.webSearch;
  // P1-7：作者规则两态 —— 只有「关」显式携带 author_rules=false（后端默认开），口径同上
  if (options.authorRules === false) payload.author_rules = false;
  // 认知 L4：记忆召回 / 工作台契约也走两态（只有显式 false 才关）
  if (options.memoryRecall === false) payload.include_memory = false;
  if (options.workbenchContract === false) payload.include_workbench_contract = false;
  applyLeaderPlan(payload, messages as Array<Record<string, any>>);
  // P1 服务端会话收编：带 session_id 的轮次由后端写入 SQLite（旁路）
  if (options.sessionId) payload.session_id = options.sessionId;
  if (options.fusionSessionId) {
    payload.fusion_session_id = options.fusionSessionId;
    payload.fusion_meta = options.fusionMeta || {};
    payload.scene = 'incubate';
  }
  // 批次 D：客户端回合号。同一轮的 SSE→WS 重放 / 断线重连复用同一个 turn_id，
  // 后端据此附着到原回合（回放+续传），绝不重复执行工具；新发送 = 新的 turn_id。
  payload.turn_id = (() => {
    try {
      return crypto.randomUUID();
    } catch {
      return `turn_${Date.now()}_${Math.random().toString(16).slice(2)}`;
    }
  })();
  // 深度思考 / 推理强度：与一次性调用同一处口径（applyThinkingPlan，两条路径不分叉）
  applyThinkingPlan(payload, messages as Array<Record<string, any>>, model, settingsState.reasoningEffort);
  if (model) {
    payload.top_p = model.topP ?? 0.9;
    if (model.frequencyPenalty) payload.frequency_penalty = model.frequencyPenalty;
    if (model.presencePenalty) payload.presence_penalty = model.presencePenalty;
    payload.provider = model.provider;
    payload.model = model.model;
    payload.apiKey = model.apiKey;
    payload.baseUrl = model.baseUrl;
  }

  // 保证 onDone/onError 恰好触发一次（abort/超时/异常都不会让 Promise 悬挂，
  // 否则调用方 isStreaming 会永久卡在 true，消息永远停在 streaming 状态）
    let settled = false;
    let idleTimer: ReturnType<typeof setTimeout>;
    let hasToolActivity = false;
    // 等用户回答 ask_user_question 期间：可能几分钟没有新帧，不能按“模型超时”中止
    let awaitingUserQuestion = false;
    const settleDone = (usage: ChatUsage | null, finalData?: ChatStreamFinalData) => {
      if (settled) return;
      settled = true;
      clearTimeout(idleTimer);
      // 成功完成一轮 = 模型当前可用，面板状态立即回到在线。
      markChatModelHealthy(model);
      // 会话信号（规则表要的输入）：这一轮用过工具 ⇒ 之后按多步任务；本轮成功 ⇒ 清掉「重来」
      if (hasToolActivity) noteToolActivity();
      clearRetrySignal();
      callbacks.onDone(usage, { ...finalData, hasToolActivity });
    };
  const settleError = (err: string, failure?: ChatFailureDetails) => {
    if (settled) return;
    settled = true;
    clearTimeout(idleTimer);
    // 失败即模型状态的最新证据：连接/鉴权/限流/超时类错误立即标记为连接失败。
    markChatModelFailure(model, err);
    // 这一轮失败/中断 ⇒ 下一条按「重来」处理（规则表 R1）
    noteRetrySignal();
    callbacks.onError(err, failure);
  };
  // 兜底：流长时间无新内容时强制结束，避免 UI 永久卡在「正在检索/生成」
  // tool_progress/search_query 事件会重置此定时器，搜索/生图期间不会超时
  const resetIdleTimer = () => {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (settled) return;
      // 提问等待是业务上的静默：继续等，不中止本轮
      if (awaitingUserQuestion) {
        resetIdleTimer();
        return;
      }
      settled = true;
      controller.abort();
      markChatModelFailure(model, new Error('AI 响应超时（长时间无新内容）'));
      callbacks.onError('AI 响应超时（长时间无新内容），请重试');
    }, 300 * 1000); // 300s 空闲超时（遵守规则 D：AI 统一 300s 超时，涵盖本地模型加载显卡冷启动与推理时延）
  };
  resetIdleTimer();

  (async () => {
    let accumulated = '';
    let accumulatedThinking = '';
    let stepAccumulatedStart = 0;
    let stepThinkingStart = 0;
    let stepTimelineStart = 0;
    let stepTailTextLen = 0;
    // 消息时间线：按 SSE 事件真实到达顺序归并（穿插渲染的单一数据源）。
    // lastKind 跟踪上一个事件的段类型：工具事件按原位归并后数组末项可能仍是 text，
    // 必须靠它决定 content/thinking 是并段还是新开段。
    let timeline: MessageTimelineItem[] = [];
    let lastKind: 'text' | 'thinking' | 'tool' | null = null;
    const kindOfEvent = (t: string): 'text' | 'thinking' | 'tool' | null =>
      (t === 'content' || t === 'chunk') ? 'text'
        : (t === 'thinking' || t === 'reasoning') ? 'thinking'
        : (t === 'tool_start' || t === 'tool_call' || t === 'tool_progress' || t === 'tool_result' || t === 'tool_confirm') ? 'tool'
        : lastKind;
    /* T-360：轨迹投影的伴随账本——与 timeline 一一对应的到达序/到达时间，
       以及同一流里 status 帧给出的轮/步标记。轨迹条目只是投影，不另做一套解析。 */
    let itemSeq: number[] = [];
    let itemAt: number[] = [];
    let traceSeq = 1;
    const traceMarkers: TraceMarker[] = [];
    let traceActive = false;
    const traceIds = { requestId: '', traceId: '', generationId: '' };
    let traceStartedAt = 0;
    let traceEndedAt: number | undefined;
    let traceStatus: TraceRunStatus = 'running';
    let traceError = '';
    /* T-430：本轮请求发出的时刻（记冷启动耗时的起点）与「就绪只报一次」的闸门 */
    const streamStartedAt = Date.now();
    let engineReadyReported = false;
    const reportEngineReady = () => {
      if (engineReadyReported) return;
      engineReadyReported = true;
      pushBootSample(Date.now() - streamStartedAt);
      callbacks.onEngineReady?.();
    };

    /** 接到内核真流式（status/session 帧）后接管轨迹；沿用后端签发的 request/generation id，不另造一套 */
    const activateTrace = () => {
      if (traceActive) return;
      traceActive = true;
      const active = useTraceStore.getState().activeTrace;
      const firstSeen = active && active.events.length ? Math.round(active.events[0].timestamp * 1000) : 0;
      traceStartedAt = firstSeen > 0 ? firstSeen : Date.now();
      if (active) {
        traceIds.requestId = active.request_id || '';
        traceIds.traceId = active.trace_id || active.request_id || '';
        traceIds.generationId = active.generation_id || active.request_id || '';
      }
    };

    /** 轨迹唯一写入口：整轮替换式投影（同源 ⇒ 不会出现两套条目/重复条目） */
    const syncTrace = () => {
      if (!traceActive) return;
      const requestId = traceIds.requestId || `stream-${traceStartedAt}`;
      const events = projectTrace({
        timeline,
        itemSeq,
        itemAt,
        markers: traceMarkers,
        status: traceStatus,
        startedAt: traceStartedAt || Date.now(),
        endedAt: traceEndedAt,
        requestId,
        traceId: traceIds.traceId || requestId,
        generationId: traceIds.generationId || requestId,
        errorMessage: traceError || undefined,
      });
      const store = useTraceStore.getState();
      if (!store.activeTrace || store.activeTrace.request_id !== requestId) {
        store.addTraceRequest(requestId, events[0]?.generation_id || requestId);
      }
      const current = useTraceStore.getState().activeTrace;
      if (!current || current.request_id !== requestId) return;
      useTraceStore.getState().setActiveTrace({
        ...current,
        events,
        updatedAt: Date.now(),
        isActive: traceStatus === 'running',
      });
    };

    /** 收尾：完成 / 失败 / 中断都走这里——轨迹绝不允许停在「进行中」 */
    const finalizeTrace = (status: TraceRunStatus, message?: string) => {
      activateTrace();
      if (!traceActive) return;
      traceStatus = status;
      traceEndedAt = Date.now();
      if (message) traceError = message;
      syncTrace();
    };

    /* 到达序只在「这一段真的有了内容」时才分配：T-359 的流首占位段（空 thinking）
       不算到达，否则它会抢在 turn_start 之前，轨迹顺序就与真实到达序不一致了。 */
    const pushTimeline = () => {
      while (itemSeq.length < timeline.length) {
        itemSeq.push(0);
        itemAt.push(0);
      }
      for (let i = 0; i < timeline.length; i += 1) {
        if (itemSeq[i] !== 0) continue;
        const item = timeline[i];
        const arrived = item.kind === 'tool' || item.text.trim() !== '';
        if (!arrived) continue;
        itemSeq[i] = traceSeq;
        itemAt[i] = Date.now();
        traceSeq += 1;
      }
      callbacks.onTimeline?.(timeline.slice());
      syncTrace();
    };
    /** T-359：收尾时去掉没被填充的占位段（没有思考内容的轮次不留空段） */
    const settledTimeline = () =>
      timeline.filter((it) => !(it.kind === 'thinking' && it.text.trim() === ''));
    // T-359：流一开就落一个「占位段」。内核 headless 首字要 8~20s（CLI 冷启动 + 模型
    // 思考），这段窗口里 SSE 一条事件都没有：消息若还没有时间线，渲染层就退回旧的等待态
    //（只有「正在思考」四个字、没有秒数）。占位段让渲染层从第 0 秒起显示
    //「正在准备… N 秒」；首条思考/正文到达时被 appendTimelineEvent 原地合并，不留痕。
    timeline = [{ kind: 'thinking', text: '' }];
    lastKind = 'thinking';
    pushTimeline();
    let usage: ChatUsage | null = null;
    let finalToolDecision: ToolDecisionInfo | null = null;
    let finalSources: ChatSource[] = [];
    // 认知 L4：本轮上下文清单（拿不到就是 undefined，界面不假装有）
    let finalContextManifest: ChatContextManifest | null = null;
    // C-12：后端 done.citations（引用回查结论）。拿不到就是 null —— 界面就不显示那一行
    let finalCitations: CitationReportWire | null = null;
    // C-13：后端 done 的「本轮证据」（unverified_claims / tool_calls / memory_written）。
    // null = 这个后端还没给这个字段（旧后端），调用方据此回落本地判定；false 是「给了并且是否」，
    // 所以下面绝不用 || 兜默认值，三种状态必须分得开。
    let finalUnverifiedClaims: boolean | null = null;
    let finalToolCalls: number | null = null;
    let finalMemoryWritten: boolean | null = null;
    let finalQualityGate: QualityGateInfo | null = null;
    // 助手主动提问（ask_user_question）：本轮提出问题后结束，等用户选择进入下一轮
    let finalUserQuestions: ChatUserQuestion[] | null = null;
    // 实测首 token 延迟（TTFT）：后端在首个正文分片处打点，经 metrics 事件回传
    let finalTtftMs: number | null = null;
    /** T-395：这一轮的实测用时（秒）。只认后端 done 里的 elapsed_s，拿不到就是 null（不估） */
    let finalElapsedSecs: number | null = null;
    let finalResearchStatus: 'DONE' | 'TIMEOUT' | 'ERROR' | 'CANCELLED' | null = null;
    // 协议体检：模型输出了本软件不认的工具语法，用它替换正文（绝不能当答案展示）
    let finalProtocolGuard: ProtocolGuardInfo | null = null;
    try {
      // SSE 走裸 fetch 不经过 axios 拦截器，鉴权头必须自己带——
      // 过去所有 SSE 都裸奔，token 只在 axios 拦截器里，这是一批历史补丁的根因
      let authHeaders: Record<string, string> = { 'Content-Type': 'application/json' };
      try {
        const token = localStorage.getItem('token');
        if (token) authHeaders.Authorization = `Bearer ${token}`;
      } catch { /* 隐私模式 */ }
      // T-449：连接与读取交给传输层 —— 它默认走 SSE，判定「被边缘缓冲」就掐断并切 WS
      // 重放本轮；两种通道的输出都是 data: {json} 行，下面这份解析器一个字都不用改。
      const transport = openChatStreamTransport({
        payload,
        body: JSON.stringify(payload),
        sseEndpoint: options.endpoint || LEGACY_CHAT_STREAM_ENDPOINT,
        authHeaders,
        signal: controller.signal,
        onSwitch: (info) => {
          // 用户无感：不弹提示、不清空已显示内容；判定原因与切换时刻只落日志（排障用）
          console.warn(
            '[AI 对话流] SSE 卡顿判定 reason=' + info.reason +
              ' (+' + info.msSinceOpen + 'ms) ⇒ 切 WS 重放，已显示 ' + info.shownChars + ' 字（前缀去重）',
          );
        },
      });
      const reader = transport.stream.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let currentSseEvent = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) {
            currentSseEvent = '';
            continue;
          }
          if (trimmed.startsWith('event: ')) {
            currentSseEvent = trimmed.slice(7).trim();
            continue;
          }
          if (!trimmed.startsWith('data: ')) continue;
          try {
            const data = JSON.parse(trimmed.slice(6));
            if (currentSseEvent === 'assistant_trace' && !data.type) {
              data.type = 'assistant_trace';
            }
            currentSseEvent = '';
            if (data.type === 'content' || data.type === 'chunk') {
              accumulated += data.content || '';
              timeline = appendTimelineEvent(timeline, { type: 'content', content: data.content || '' }, lastKind);
              lastKind = kindOfEvent(data.type);
              callbacks.onChunk(accumulated);
              pushTimeline();
              resetIdleTimer();
            } else if (data.type === 'text_retract' && data.scope === 'turn') {
              // 熔炼续轮整轮撤回：第一遍正文/思考清掉只留工具步，第二遍从零渲染，防轮内拼接
              const keptIdx = timeline.map((it, i) => (it.kind === 'tool' ? i : -1)).filter((i) => i >= 0);
              timeline = retractTurnTimeline(timeline);
              itemSeq = keptIdx.map((i) => itemSeq[i] ?? 0);
              itemAt = keptIdx.map((i) => itemAt[i] ?? 0);
              accumulated = '';
              accumulatedThinking = '';
              stepAccumulatedStart = 0;
              stepThinkingStart = 0;
              stepTimelineStart = timeline.length;
              stepTailTextLen = 0;
              lastKind = timeline.length ? 'tool' : null;
              callbacks.onChunk(accumulated);
              callbacks.onThinking?.(accumulatedThinking);
              pushTimeline();
              resetIdleTimer();
            } else if (data.type === 'text_retract') {
              // 同一步内模型重试撤回：回滚本步已渲染的未提交正文/思考分片（含合并进占位段/尾段的文本），防止重复
              accumulated = accumulated.slice(0, stepAccumulatedStart);
              accumulatedThinking = accumulatedThinking.slice(0, stepThinkingStart);
              timeline = timeline.slice(0, stepTimelineStart);
              if (stepTimelineStart > 0 && timeline.length === stepTimelineStart) {
                const tail = timeline[timeline.length - 1];
                if (tail && (tail.kind === 'thinking' || tail.kind === 'text') && tail.text.length > stepTailTextLen) {
                  timeline = [...timeline.slice(0, -1), { ...tail, text: tail.text.slice(0, stepTailTextLen) }];
                }
              }
              itemSeq = itemSeq.slice(0, stepTimelineStart);
              itemAt = itemAt.slice(0, stepTimelineStart);
              lastKind = timeline.length ? timeline[timeline.length - 1].kind : null;
              callbacks.onChunk(accumulated);
              callbacks.onThinking?.(accumulatedThinking);
              pushTimeline();
              resetIdleTimer();
            } else if (data.type === 'thinking' || data.type === 'reasoning') {
              accumulatedThinking += data.content || '';
              timeline = appendTimelineEvent(timeline, { type: 'thinking', content: data.content || '' }, lastKind);
              lastKind = kindOfEvent(data.type);
              callbacks.onThinking?.(accumulatedThinking);
              pushTimeline();
              resetIdleTimer();
            } else if (data.type === 'tool_decision') {
              const td: ToolDecisionInfo = {
                mode: data.mode,
                reason_code: data.reason_code,
                confidence: data.confidence,
              };
              finalToolDecision = td;
              hasToolActivity = true;
              callbacks.onToolDecision?.(td);
            } else if (data.type === 'sources') {
              const srcs: ChatSource[] = Array.isArray(data.sources) ? data.sources : [];
              finalSources = srcs;
              callbacks.onSources?.(srcs);
              resetIdleTimer();
            } else if (data.type === 'context_manifest') {
              const manifest: ChatContextManifest = {
                engine: typeof data.engine === 'string' ? data.engine : undefined,
                items: Array.isArray(data.items)
                  ? data.items.filter((it: any) => it && typeof it.id === 'string' && typeof it.label === 'string')
                  : [],
              };
              finalContextManifest = manifest;
              callbacks.onContextManifest?.(manifest);
              resetIdleTimer();
            } else if (data.type === 'tool_progress') {
              // 工具进度事件：重置空闲定时器，防止搜索/生图期间超时
              resetIdleTimer();
              hasToolActivity = true;
              timeline = appendTimelineEvent(timeline, {
                type: 'tool_progress',
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: data.status || '',
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                result: (data.result as string) || undefined,
                duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
                error: typeof data.error === 'string' ? data.error : undefined,
              }, lastKind);
              lastKind = kindOfEvent(data.type);
              pushTimeline();
              callbacks.onToolProgress?.({
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: data.status || '',
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                result: (data.result as string) || undefined,
                duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
                error: typeof data.error === 'string' ? data.error : undefined,
              });
            } else if (data.type === 'tool_call') {
              // T-342：内核的工具调用事件（DSH --json 的 tool_call）——开始执行
              resetIdleTimer();
              hasToolActivity = true;
              timeline = appendTimelineEvent(timeline, {
                type: 'tool_call',
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: 'running',
                message: data.summary || data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                kind: data.kind === 'code' ? 'code' : 'tool',
                summary: typeof data.summary === 'string' ? data.summary : undefined,
              }, lastKind);
              lastKind = kindOfEvent(data.type);
              pushTimeline();
              callbacks.onToolProgress?.({
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: 'running',
                message: data.summary || data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
              });
            } else if (data.type === 'tool_start') {
              // 工具开始事件：重置空闲定时器
              resetIdleTimer();
              hasToolActivity = true;
              timeline = appendTimelineEvent(timeline, {
                type: 'tool_start',
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: 'starting',
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
              }, lastKind);
              lastKind = kindOfEvent(data.type);
              pushTimeline();
              callbacks.onToolProgress?.({
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: 'starting',
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                result: (data.result as string) || undefined,
                duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
                error: typeof data.error === 'string' ? data.error : undefined,
              });
            } else if (data.type === 'tool_result') {
              // 工具结果事件：重置空闲定时器
              resetIdleTimer();
              hasToolActivity = true;
              timeline = appendTimelineEvent(timeline, {
                type: 'tool_result',
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: data.status || 'done',
                kind: data.kind === 'code' ? 'code' : undefined,
                summary: typeof data.summary === 'string' ? data.summary : undefined,
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                result: (data.result as string) || undefined,
                duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
                error: typeof data.error === 'string' ? data.error : undefined,
                // P1-3：后端结构化视图（退出码 / 截断 / 落点 / 错误类别）原样带进时间线
                view: (data.view && typeof data.view === 'object') ? data.view : undefined,
                result_chars: typeof data.result_chars === 'number' ? data.result_chars : undefined,
                result_preview: typeof data.result_preview === 'string' ? data.result_preview : undefined,
                truncated: data.truncated === true,
                exit_code: typeof data.exit_code === 'number' ? data.exit_code : undefined,
                signal: typeof data.signal === 'string' ? data.signal : undefined,
                error_kind: typeof data.error_kind === 'string' ? data.error_kind : undefined,
              }, lastKind);
              lastKind = kindOfEvent(data.type);
              pushTimeline();
              callbacks.onToolProgress?.({
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                status: data.status || 'done',
                message: data.message || '',
                arguments: (data.arguments as Record<string, unknown>) || undefined,
                result: (data.result as string) || undefined,
                duration_ms: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
                error: typeof data.error === 'string' ? data.error : undefined,
              });
            } else if (data.type === 'presented') {
              // T-466：present 的投递帧（后端 api/ai.py 从内核实事件转发而来）。
              // 内核没投递过就没有这一帧 —— 画布保持空态，不在前端补内容。
              resetIdleTimer();
              callbacks.onPresented?.({
                turn: typeof data.turn === 'number' ? data.turn : undefined,
                tool_call_id: typeof data.tool_call_id === 'string' ? data.tool_call_id : '',
                files: Array.isArray(data.files) ? data.files : [],
              });
            } else if (data.type === 'todo') {
              // P0-7：todo_write 的全量清单（后端已按 DSH 入参归一化）
              resetIdleTimer();
              const rawTodos = Array.isArray(data.todos) ? data.todos : [];
              const todos: ChatTodoItem[] = [];
              rawTodos.forEach((item: unknown) => {
                if (!item || typeof item !== 'object') return;
                const content = typeof (item as any).content === 'string' ? (item as any).content : '';
                const rawStatus = (item as any).status;
                const status: ChatTodoStatus = rawStatus === 'completed'
                  ? 'completed'
                  : rawStatus === 'in_progress' ? 'in_progress' : 'pending';
                if (content) todos.push({ content, status });
              });
              const rawCounts = data.counts && typeof data.counts === 'object' ? data.counts as Record<string, unknown> : {};
              callbacks.onTodo?.(todos, {
                pending: Number(rawCounts.pending) || 0,
                inProgress: Number(rawCounts.inProgress) || 0,
                completed: Number(rawCounts.completed) || 0,
              });
            } else if (data.type === 'goal') {
              // P0-7：goal 三件套结果（goal=null 表示没有目标）
              resetIdleTimer();
              const rawGoal = data.goal && typeof data.goal === 'object'
                ? data.goal as Record<string, unknown> : null;
              let goal: ChatGoalState | null = null;
              if (rawGoal && typeof rawGoal.id === 'string') {
                goal = {
                  id: rawGoal.id,
                  revision: Number(rawGoal.revision) || 0,
                  objective: typeof rawGoal.objective === 'string' ? rawGoal.objective : '',
                  phase: typeof rawGoal.phase === 'string' ? rawGoal.phase : 'active',
                  roundsStarted: Number(rawGoal.roundsStarted) || undefined,
                  maxGoalRounds: Number(rawGoal.maxGoalRounds) || undefined,
                  blockedReason: rawGoal.blockedReason && typeof rawGoal.blockedReason === 'object'
                    ? rawGoal.blockedReason as ChatGoalState['blockedReason'] : undefined,
                };
              }
              callbacks.onGoal?.(goal, {
                pending: data.pending === true,
                objective: typeof data.objective === 'string' ? data.objective : '',
              });
            } else if (data.type === 'schedule') {
              // P0-7：schedule_* 的列表/单条/删除投影
              resetIdleTimer();
              const rawItems = Array.isArray(data.items) ? data.items : [];
              const item = data.item && typeof data.item === 'object' && typeof (data.item as any).id === 'string'
                ? data.item as ChatScheduleItem : null;
              callbacks.onSchedule?.({
                action: typeof data.action === 'string' ? data.action : '',
                items: rawItems.filter((x: unknown): x is ChatScheduleItem =>
                  !!x && typeof x === 'object' && typeof (x as any).id === 'string'),
                item,
                id: typeof data.id === 'string' ? data.id : '',
                pending: data.pending === true,
                title: typeof data.title === 'string' ? data.title : '',
                prompt: typeof data.prompt === 'string' ? data.prompt : '',
              });
            } else if (data.type === 'agent_child_started') {
              // P1-1：子代理启动（内核 subagent/start；字段由后端归一化）
              resetIdleTimer();
              callbacks.onSubagentStarted?.({
                runId: typeof data.run_id === 'string' ? data.run_id : '',
                provider: typeof data.provider === 'string' ? data.provider : '',
                role: typeof data.role === 'string' && data.role ? data.role : undefined,
                childSessionId: typeof data.child_session_id === 'string' ? data.child_session_id : '',
                local: data.local === true,
                status: 'running',
                startedAt: Date.now(),
              });
            } else if (data.type === 'agent_child_finished') {
              resetIdleTimer();
              const stopReason = typeof data.stop_reason === 'string' ? data.stop_reason : '';
              callbacks.onSubagentFinished?.({
                runId: typeof data.run_id === 'string' ? data.run_id : '',
                provider: typeof data.provider === 'string' ? data.provider : '',
                role: typeof data.role === 'string' && data.role ? data.role : undefined,
                childSessionId: typeof data.child_session_id === 'string' ? data.child_session_id : '',
                local: true,
                status: stopReason === 'completed' ? 'done'
                  : (stopReason === 'aborted' || stopReason === 'interrupted') ? 'cancelled' : 'failed',
                stopReason,
                finishedAt: Date.now(),
                lastMessage: typeof data.last_assistant_message === 'string'
                  ? data.last_assistant_message : undefined,
              });
            } else if (
              data.type === 'workflow_started'
              || data.type === 'workflow_phase'
              || data.type === 'workflow_log'
              || data.type === 'workflow_agent_started'
              || data.type === 'workflow_agent_finished'
              || data.type === 'workflow_result'
            ) {
              // P1-1：工作流阶段/日志/成员（按 workflowId 累积由界面负责）
              resetIdleTimer();
              callbacks.onWorkflow?.({
                type: data.type,
                workflowId: typeof data.workflow_id === 'string' ? data.workflow_id : '',
                meta: data.meta && typeof data.meta === 'object' ? data.meta : undefined,
                title: typeof data.title === 'string' ? data.title : '',
                phase: typeof data.phase === 'string' ? data.phase : '',
                message: typeof data.message === 'string' ? data.message : '',
                seq: typeof data.seq === 'number' ? data.seq : undefined,
                label: typeof data.label === 'string' ? data.label : '',
                childId: typeof data.child_id === 'string' ? data.child_id : '',
                outcome: typeof data.outcome === 'string' ? data.outcome : '',
                stopReason: typeof data.stop_reason === 'string' ? data.stop_reason : '',
                error: typeof data.error === 'string' ? data.error : '',
                agentsStarted: typeof data.agents_started === 'number' ? data.agents_started : undefined,
              });
            } else if (data.type === 'job_event') {
              // P1-1：后台作业事件（job 形状由内核决定，前端只读安全字段）
              resetIdleTimer();
              callbacks.onJob?.({
                jobType: typeof data.job_type === 'string' ? data.job_type : '',
                job: data.job && typeof data.job === 'object' ? data.job as Record<string, unknown> : null,
              });
            } else if (data.type === 'tool_confirm') {
              // P2 确认门：WRITE 工具调用，流内未执行，等作者确认
              resetIdleTimer();
              hasToolActivity = true;
              const confirmArgs = (data.arguments as Record<string, unknown>) || {};
              const confirmToken = typeof data.confirm_token === 'string' ? data.confirm_token : '';
              // T-088：先把这次确认的凭据与「工具名 + 参数」记住，作者点允许时原样回传
              rememberToolConfirm(data.tool || '', confirmArgs, confirmToken);
              timeline = appendTimelineEvent(timeline, {
                type: 'tool_confirm',
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                arguments: confirmArgs,
              }, lastKind);
              lastKind = kindOfEvent(data.type);
              pushTimeline();
              callbacks.onToolConfirm?.({
                tool: data.tool || '',
                tool_call_id: data.tool_call_id || data.id,
                arguments: confirmArgs,
                confirm_token: confirmToken || undefined,
                card_id: typeof data.card_id === 'string' ? data.card_id : undefined,
                capability: typeof data.capability === 'string' ? data.capability : undefined,
                capability_label: typeof data.capability_label === 'string' ? data.capability_label : undefined,
              });
            } else if (data.type === 'draft_patch' || data.type === 'draft_diff' || data.type === 'trust_dialog') {
              // P1-B：改写补丁/草稿 Diff 事件，实时驱动无损预览与审批流
              resetIdleTimer();
              hasToolActivity = true;
              const patchData = {
                content: typeof data.content === 'string' ? data.content : (typeof data.draft === 'string' ? data.draft : ''),
                diff: data.diff || null,
                dialogId: typeof data.dialog_id === 'string' ? data.dialog_id : (typeof data.id === 'string' ? data.id : ''),
                intent: typeof data.intent === 'string' ? data.intent : '',
                stats: data.stats || null,
              };
              callbacks.onDraftPatch?.(patchData);
              window.dispatchEvent(
                new CustomEvent('agent-draft-patch', {
                  detail: patchData,
                })
              );
            } else if (data.type === 'search_query') {
              // 搜索查询事件：重置空闲定时器
              resetIdleTimer();
              hasToolActivity = true;
            } else if (data.type === 'retrieval_chunk') {
              // 检索结果事件：重置空闲定时器
              resetIdleTimer();
              hasToolActivity = true;
            } else if (data.type === 'quality_gate') {
              // Answer Integrity V1 / P0-8：门禁决策 + 提交指令（FAIL 不得 Commit）
              const decision = data.decision === 'FAIL' ? 'FAIL' : data.decision === 'PARTIAL' ? 'PARTIAL' : 'PASS';
              const action = data.commit_action === 'block' ? 'block'
                : data.commit_action === 'commit_repaired' ? 'commit_repaired'
                  : data.commit_action === 'commit_with_disclaimer' ? 'commit_with_disclaimer' : 'commit';
              finalQualityGate = {
                decision,
                allow_commit: data.allow_commit !== false && action !== 'block',
                commit_action: action,
                disclaimer: typeof data.disclaimer === 'string' ? data.disclaimer : undefined,
                block_reason: typeof data.block_reason === 'string' ? data.block_reason : undefined,
                blocker_count: typeof data.blocker_count === 'number' ? data.blocker_count : undefined,
                major_count: typeof data.major_count === 'number' ? data.major_count : undefined,
                minor_count: typeof data.minor_count === 'number' ? data.minor_count : undefined,
                risk_tier: typeof data.risk_tier === 'string' ? data.risk_tier : undefined,
                repair_count: typeof data.repair_count === 'number' ? data.repair_count : undefined,
                answer_hash: typeof data.answer_hash === 'string' ? data.answer_hash : undefined,
                claim_count: typeof data.claim_count === 'number' ? data.claim_count : undefined,
                mode: data.mode === 'enforce' ? 'enforce' : 'observe',
                rewritten: data.rewritten === true,
                issue_count: typeof data.issue_count === 'number' ? data.issue_count : undefined,
                issues: Array.isArray(data.issues)
                  ? data.issues.filter((i: any) => i && typeof i === 'object').slice(0, 8)
                  : undefined,
                gate_decision: data.gate_decision === 'FAIL' ? 'FAIL'
                  : data.gate_decision === 'PARTIAL' ? 'PARTIAL' : (data.gate_decision === 'PASS' ? 'PASS' : undefined),
                severe: data.severe === true,
                repaired: data.repaired === true,
                repaired_answer: typeof data.repaired_answer === 'string' ? data.repaired_answer : undefined,
                guards: (data.guards && typeof data.guards === 'object')
                  ? {
                    available: data.guards.available === true,
                    mode: typeof data.guards.mode === 'string' ? data.guards.mode : undefined,
                    status: typeof data.guards.status === 'string' ? data.guards.status : undefined,
                    score: typeof data.guards.score === 'number' ? data.guards.score : undefined,
                    guards_run: typeof data.guards.guards_run === 'number' ? data.guards.guards_run : undefined,
                    summary: typeof data.guards.summary === 'string' ? data.guards.summary : undefined,
                    findings: Array.isArray(data.guards.findings)
                      ? data.guards.findings.filter((f: any) => f && typeof f === 'object').slice(0, 5)
                      : undefined,
                    findings_count: (data.guards.findings_count && typeof data.guards.findings_count === 'object')
                      ? data.guards.findings_count
                      : undefined,
                    error: typeof data.guards.error === 'string' ? data.guards.error : undefined,
                  }
                  : null,
              };
              resetIdleTimer();
            } else if (data.type === 'protocol_guard') {
              // 模型把别的 agent 宿主的工具协议当正文吐了出来（如 <tool_call>{"name":"bash"}）；
              // 后端已拦截并给出清洗后的正文 —— 用它替换气泡，绝不把协议语法当答案展示。
              finalProtocolGuard = {
                found: true,
                kinds: Array.isArray(data.kinds) ? data.kinds : [],
                names: Array.isArray(data.names) ? data.names : [],
                notice: typeof data.notice === 'string' ? data.notice : '',
                was_all_protocol: data.was_all_protocol === true,
                cleaned: typeof data.cleaned === 'string' ? data.cleaned : '',
              };
            } else if (data.type === 'metrics') {
              // 后端实测指标（当前只有 TTFT）；缺字段就保持 null，不补默认值
              if (typeof data.ttft_ms === 'number' && data.ttft_ms >= 0) {
                finalTtftMs = data.ttft_ms;
              }
            } else if (data.type === 'user_question') {
              // 助手主动提问（ask_user_question，对齐 DSH）：先让面板立刻显示卡片，
              // 本轮仍在等回答（不是“提问即结束”）。
              awaitingUserQuestion = true;
              transport.pauseStall();
              finalUserQuestions = Array.isArray(data.questions)
                ? data.questions.filter((q: any) => q && typeof q === 'object' && q.question)
                : null;
              callbacks.onUserQuestion?.(
                finalUserQuestions || [],
                String(data.call_id || ''),
                String(data.chat_session_id || ''),
              );
              resetIdleTimer();
            } else if (data.type === 'user_question_answered') {
              // 回答已送达内核：恢复空闲计时与零帧看门狗
              awaitingUserQuestion = false;
              transport.resumeStall();
              resetIdleTimer();
            } else if (data.type === 'research_status') {
              // V3：研究完成状态（DONE/TIMEOUT/ERROR），直接回答，不拦截
              const st = data.status;
              if (st === 'DONE' || st === 'TIMEOUT' || st === 'ERROR') {
                finalResearchStatus = st;
              }
              resetIdleTimer();
            } else if (data.type === 'session') {
              // T-430：引擎起来了（session 事件就是冷启动的终点，T-392 实测 8~13 秒）。
              // 记一次实测耗时给「预计还需」，并把阶段切到「已就绪，等待模型」。
              reportEngineReady();
              resetIdleTimer();
            } else if (data.type === 'status') {
              if (String(data.phase || '') === 'step_start') {
                stepAccumulatedStart = accumulated.length;
                stepThinkingStart = accumulatedThinking.length;
                stepTimelineStart = timeline.length;
                const tail = timeline.length > 0 ? timeline[timeline.length - 1] : null;
                stepTailTextLen = tail && (tail.kind === 'thinking' || tail.kind === 'text') ? tail.text.length : 0;
              }
              // T-360：内核的轮/步生命周期（对话侧不消费；轨迹用它定「轮次 / 步 / token 用量」）
              // T-430：收到轮/步生命周期同样说明引擎已在跑（session 帧缺失时的兜底）
              // T-451：换候选的进度帧（phase=model_retry）也是一条活性 —— 不能算空闲
              resetIdleTimer();
              reportEngineReady();
              activateTrace();
              const markerKind = markerKindOfPhase(String(data.phase || ''));
              if (markerKind) {
                traceMarkers.push({
                  kind: markerKind,
                  at: Date.now(),
                  seq: traceSeq,
                  turn: typeof data.turn === 'number' ? data.turn : null,
                  step: typeof data.step === 'number' ? data.step : null,
                  usage: data.usage && typeof data.usage === 'object'
                    ? (data.usage as Record<string, unknown>)
                    : null,
                });
                traceSeq += 1;
              }
              syncTrace();
            } else if (data.type === 'done') {
              // T-360：正常收尾 ⇒ 整轮标记完成（轨迹不得再挂"进行中"）
              finalizeTrace('completed');
              // T-395：轮级耗时的唯一数据源（后端 ai.py done 事件的 elapsed_s）。
              // 缺字段/非法值一律留 null —— 界面就不显示"用时"，绝不自己算一个充数。
              if (typeof data.elapsed_s === 'number' && Number.isFinite(data.elapsed_s) && data.elapsed_s >= 0) {
                finalElapsedSecs = data.elapsed_s;
              }

              // C-12：引用回查结论（后端逐条查过），结构不对就按没有处理 —— 不猜
              if (data.citations && typeof data.citations === 'object') {
                const cite = data.citations as Record<string, unknown>;
                const strList = (v: unknown) =>
                  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
                finalCitations = {
                  total: Number(cite.total) || 0,
                  verified: Number(cite.verified) || 0,
                  missing: strList(cite.missing),
                  unreachable: strList(cite.unreachable),
                };
              }
              // C-13：本轮证据字段（T-390 后端已在 done 里下发）。类型不对就当没给 —— 不猜
              if (typeof data.unverified_claims === 'boolean') {
                finalUnverifiedClaims = data.unverified_claims;
              }
              if (typeof data.tool_calls === 'number' && Number.isFinite(data.tool_calls)) {
                finalToolCalls = data.tool_calls;
              }
              if (typeof data.memory_written === 'boolean') {
                finalMemoryWritten = data.memory_written;
              }
              if (data.prompt_tokens || data.completion_tokens) {
                usage = {
                  promptTokens: data.prompt_tokens || 0,
                  completionTokens: data.completion_tokens || 0,
                  cachedTokens: data.cached_tokens || 0,
                  totalTokens: (data.prompt_tokens || 0) + (data.completion_tokens || 0),
                  llmCalls: data.llm_calls || 1,
                };
              }
            } else if (data.type === 'waiting') {
              // T-451：传输层的零帧看门狗在报「模型还在响应（已 N 秒）」。
              // 它只是一条读数，不是正文；界面那一行由 MessageTimelineBlock 自己按
              // 「多久没有新内容」计时（两条通道都适用），这里只把空闲兜底往后推。
              resetIdleTimer();
            } else if (data.type === 'error') {
              // T-360：出错同样收尾（否则轨迹永远"进行中"）。
              // 后端把「哪一步不行」(content) 与「下一步」(suggestion) 分开发，
              // 这里不再拼成一句带逗号的重复建议：原样交给 failureCopy 去重、分行。
              const failReason = String(data.content || data.message || '').trim();
              const failSuggestion = String(data.suggestion || '').trim();
              const failText = failReason || failSuggestion || '流式响应错误';
              const attempts = Array.isArray(data.attempts)
                ? data.attempts.filter((a: unknown) => a && typeof a === 'object').slice(0, 8)
                : undefined;
              const failure: ChatFailureDetails = {
                reasonKind: String(data.reason_kind || ''),
                rawReason: String(data.reason || data.error || '').slice(0, 2000),
                status: String(data.status || ''),
                ...(failSuggestion ? { suggestion: failSuggestion } : {}),
                ...(attempts && attempts.length > 0 ? { attempts } : {}),
              };
              finalizeTrace('failed', [failReason, failSuggestion].filter(Boolean).join('；') || '流式响应错误');
              settleError(failText, failure);
              return;
            } else if (data.type === 'a2ui') {
              resetIdleTimer();
              hasToolActivity = true;
              if (data.a2ui_type === 'confirm_delete_novels') {
                window.dispatchEvent(
                  new CustomEvent('agent-confirm-delete-novels', {
                    detail: {
                      novels: Array.isArray(data.novels) ? data.novels : [],
                      message: data.message || '',
                      proposalToken: typeof data.confirm_token === 'string' ? data.confirm_token : '',
                      proposalIds: Array.isArray(data.proposal_ids) ? data.proposal_ids : [],
                    },
                  })
                );
              }
              window.dispatchEvent(
                new CustomEvent('agent-a2ui', {
                  detail: data,
                })
              );
            } else if (data.type === 'assistant_trace' || (data.trace_id && data.event_type)) {
              // V2: Trace Event - Real-time processing trace
              const traceEvent = { ...data, type: 'assistant_trace' };
              resetIdleTimer();
              // Store trace event in trace store
              const traceStore = useTraceStore.getState();
              if (!traceStore.activeTrace || traceStore.activeTrace.request_id !== traceEvent.request_id) {
                // Create new trace request if not exists
                traceStore.addTraceRequest(traceEvent.request_id, traceEvent.generation_id);
              }
              traceStore.addTraceEvent(traceEvent.request_id, traceEvent as any);
              callbacks.onTraceEvent?.(traceEvent);
            }
          } catch { /* skip malformed lines */ }
        }
      }
      // T-360：流读完了却没收到 done/error ⇒ 轨迹按「中断」收尾，保留已收到的条目
      if (traceStatus === 'running') finalizeTrace('interrupted');
      settleDone(usage, {
        thinking: accumulatedThinking,
        toolDecision: finalToolDecision ?? undefined,
        sources: finalSources,
        hasToolActivity,
        qualityGate: finalQualityGate ?? undefined,
        userQuestions: finalUserQuestions ?? undefined,
        ttftMs: finalTtftMs ?? undefined,
        protocolGuard: finalProtocolGuard ?? undefined,
        researchStatus: finalResearchStatus ?? undefined,
        timeline: settledTimeline(),
        ...(finalCitations ? { citations: finalCitations } : {}),
        ...(finalContextManifest ? { contextManifest: finalContextManifest } : {}),
        // C-13：只透传后端真给了的字段（null 一律不出现 ⇒ 组件回落本地判定）
        ...(finalUnverifiedClaims !== null ? { unverifiedClaims: finalUnverifiedClaims } : {}),
        ...(finalToolCalls !== null ? { toolCalls: finalToolCalls } : {}),
        ...(finalMemoryWritten !== null ? { memoryWritten: finalMemoryWritten } : {}),
        // T-395：正常结束才给用时；停止（aborted）走的是另一条 settle 分支，不给
        ...(finalElapsedSecs !== null ? { elapsedSeconds: finalElapsedSecs } : {}),
      });
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        // 用户停止生成/组件卸载/外部取消：保留已生成内容并正常结束，让调用方 Promise settle
      // T-360：中断同样要收尾（保留已收到的事件，但不许停在"进行中"）
      if (traceStatus === 'running') finalizeTrace('interrupted');
      settleDone(usage, {
        thinking: accumulatedThinking,
        toolDecision: finalToolDecision ?? undefined,
        sources: finalSources,
        aborted: true,
        qualityGate: finalQualityGate ?? undefined,
        userQuestions: finalUserQuestions ?? undefined,
        ttftMs: finalTtftMs ?? undefined,
        protocolGuard: finalProtocolGuard ?? undefined,
        researchStatus: finalResearchStatus ?? 'CANCELLED',
        timeline: settledTimeline(),
        ...(finalContextManifest ? { contextManifest: finalContextManifest } : {}),
      });
      } else {
        // T-360：异常路径也要把轨迹收尾（失败），否则面板永远"进行中"
        if (traceStatus === 'running') finalizeTrace('failed', String(e?.message || ''));
        settleError(e?.message || '流式请求失败');
      }
    }
  })();

  return controller;
}

/**
 * AI 创作正文（SSE 流式生成，编辑器侧门禁隔离后落稿）
 * - 服务端自动装配完整 Chapter-Context（当前章节/上章衔接/大纲/人物/关系/世界观/
 *   冲突/时间线/已发生事实/字数情报），前端只传当前章节与已写正文。
 * - 每个 onDelta 回调携带增量文本；调用方只进隔离预览，done 帧带
 *   narrative_engine 门禁报告（defects/gate_passed），过门禁才插入正文，
 *   未过待作者采纳（见 useWriteStream / writeStreamGate，编辑器 P0-2）。
 * - 返回 AbortController，供「停止生成」使用（abort 后已生成部分隔离待采纳）。
 */
export function aiWriteStream(
  payload: {
    novelId: string;
    chapterId: string;
    chapterNumber?: number;
    title?: string;
    existingText: string;
    instruction?: string;
    targetWordCount?: number;
    contextEnabled?: boolean;
    contextCharCount?: number;
    contextChapterCount?: number | null;
    /** 批次 G：创作策略（作者锁定内容/边界/去AI味/补充要求），随正文生成一并下发。 */
    strategy?: Record<string, any>;
  },
  model: { modelId?: string; temperature?: number },
  callbacks: {
    onDelta: (delta: string) => void;
    onDone: (report?: Record<string, any>) => void;
    onError: (error: string) => void;
    /** 推理模型思考帧：只作保活/进度，绝不当正文 */
    onThinking?: () => void;
  },
): AbortController {
  const controller = new AbortController();
  const settingsState = useSettingsStore.getState();
  let resolved = settingsState.getCurrentModel();
  if (model.modelId) {
    resolved = settingsState.models.find((m) => m.id === model.modelId) || resolved;
  }

  const body: Record<string, any> = {
    novel_id: payload.novelId,
    chapter_id: payload.chapterId,
    chapter_number: payload.chapterNumber ?? 0,
    title: payload.title ?? '',
    existing_text: payload.existingText,
    instruction: payload.instruction ?? '',
    target_word_count: payload.targetWordCount ?? 0,
    context_enabled: payload.contextEnabled,
    context_char_count: payload.contextCharCount,
    context_chapter_count: payload.contextChapterCount,
    temperature: model.temperature ?? resolved?.temperature ?? 1,
  };
  if (payload.strategy) body.strategy = payload.strategy;
  if (resolved) {
    body.provider = resolved.provider;
    body.model = resolved.model;
    body.apiKey = resolved.apiKey;
    body.baseUrl = resolved.baseUrl;
    body.top_p = resolved.topP ?? 0.9;
    body.max_tokens = resolved.maxTokens ?? 0;
  } else if (model.modelId) {
    body.model = model.modelId; // 透传由后端做别名解析
  }

  (async () => {
    try {
      const resp = await fetch('/api/ai/write/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (!resp.ok) {
        callbacks.onError(`HTTP ${resp.status}: ${resp.statusText}`);
        return;
      }
      const reader = resp.body?.getReader();
      if (!reader) {
        callbacks.onError('无法读取响应流');
        return;
      }
      const decoder = new TextDecoder();
      let buffer = '';
      let receivedDone = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith('data: ')) continue;
          try {
            const data = JSON.parse(trimmed.slice(6));
            if (data.type === 'thinking') {
              callbacks.onThinking?.();
            } else if (data.type === 'content') {
              const delta = String(data.content || '');
              if (delta) callbacks.onDelta(delta);
            } else if (data.type === 'done') {
              receivedDone = true;
              callbacks.onDone(data.report || undefined);
              return;
            } else if (data.type === 'error') {
              callbacks.onError(data.content || '流式响应错误');
              return;
            }
          } catch { /* skip malformed lines */ }
        }
      }
      if (!receivedDone) callbacks.onDone();
    } catch (e: any) {
      if (e?.name === 'AbortError') return; // 用户「停止生成」= 正常路径，内容已保留
      callbacks.onError(e?.message || '流式请求失败');
    }
  })();

  return controller;
}
export async function aiChat(
  messages: Array<{ role: string; content: string }>,
  options?: { temperature?: number; maxTokens?: number; stream?: boolean; modelId?: string; novelId?: number; referenceNovelIds?: number[]; webSearch?: boolean; signal?: AbortSignal },
): Promise<string> {
  const { content } = await aiChatWithUsage(messages, options);
  return content;
}

/**
 * P0-6：把一条纠偏消息塞进仍在跑的这一轮（DSH steer）。
 *
 * 后端按产品会话 id 找到当前活跃的内核轮次；没有活跃轮次时返回 false，
 * 调用方退回「只入队、不打断当前轮」的旧行为。这个函数不 stop 当前流，
 * 也不会把已生成内容丢掉。
 */
export async function steerChat(sessionId: string, message: string): Promise<boolean> {
  const sid = String(sessionId || '').trim();
  const text = String(message || '').trim();
  if (!sid || !text) return false;
  try {
    const resp = await client.post<any, any>('/ai/chat/steer', {
      session_id: sid,
      message: text,
    });
    // client 拦截器已返回信封 { code, message, data }：负载在 resp.data（resp?.data?.data 是空层）
    const payload = unwrapPayload<{ steered?: boolean }>(resp);
    return Boolean(resp?.code === 0 && payload?.steered === true);
  } catch {
    return false;
  }
}

/**
 * P0-3：回答内核挂起的提问（ask_user_question / plan review）。
 * answers 的每一项必须是 {id, selected, custom?}，与 DSH 的答案批同形。
 */
export async function answerChatQuestion(
  sessionId: string,
  callId: string,
  answers: Array<{ id: string; selected: string[]; custom?: string }>,
): Promise<boolean> {
  return (await answerChatQuestionDetailed(sessionId, callId, answers)) === 'answered';
}

/**
 * 同上，但分清三种结果（取消提问收卡要用）：
 * answered=后端确认收到；ended=提问已结束/不存在，收卡安全；
 * failed=没送到后端（断网/服务异常），卡必须保留，不能假装已取消。
 */
export async function answerChatQuestionDetailed(
  sessionId: string,
  callId: string,
  answers: Array<{ id: string; selected: string[]; custom?: string }>,
): Promise<'answered' | 'ended' | 'failed'> {
  const sid = String(sessionId || '').trim();
  const cid = String(callId || '').trim();
  if (!cid || !Array.isArray(answers)) return 'ended';
  try {
    const resp = await client.post<any, any>('/ai/chat/answer', {
      session_id: sid,
      call_id: cid,
      answers,
    });
    const payload = unwrapPayload<{ answered?: boolean }>(resp);
    if (resp?.code === 0 && payload?.answered === true) return 'answered';
    // 后端明确回了信封（code=1：已结束/没在等）⇒ 不是传输失败
    if (resp && typeof resp.code === 'number') return 'ended';
    return 'failed';
  } catch {
    return 'failed';
  }
}


/** P0-10：产品级会话分支的结果（后端明确 kernel_fork=false，不谎称内核 fork）。 */
export interface ChatForkResult {
  sessionId: string;
  parentSessionId: string;
  parentTitle: string;
  forkTurn: number;
  kernelFork: boolean;
  title: string;
  messages: Array<{ role: string; content: string }>;
}

/**
 * P0-10：从某轮消息分叉出一条新会话。
 *
 * 后端只做「对话内容继承 + 分支关系落库」；内核没有 headless session/fork，
 * 所以返回 kernelFork=false。新会话下一轮以新的 session id 开内核会话，
 * 前端把这段前缀作为种子（与 P0-4 的「无 session ⇒ 完整历史摊平」同一路径）。
 *
 * 失败必须抛出，让界面显示中性错误；绝不本地伪造一条"分叉成功"。
 */
export async function forkChatSession(params: {
  sessionId: string;
  turnSeq: number;
  title?: string;
  messages: Array<{ role: string; content: string; created_at?: string }>;
  newSessionId?: string;
  model?: string;
  mode?: string;
}): Promise<ChatForkResult> {
  const resp = await client.post<any, any>('/ai/chat/fork', {
    session_id: params.sessionId,
    turn_seq: params.turnSeq,
    title: params.title ?? '',
    messages: params.messages,
    new_session_id: params.newSessionId ?? '',
    model: params.model ?? '',
    mode: params.mode ?? '',
  });
  const data = unwrapPayload<any>(resp);
  if (!resp || resp.code !== 0 || !data?.session_id) {
    throw new Error(typeof resp?.message === 'string' ? resp.message : '分叉失败');
  }
  const session = data.session ?? {};
  return {
    sessionId: String(data.session_id),
    parentSessionId: String(data.parent_session_id ?? params.sessionId),
    parentTitle: String(data.parent_title ?? ''),
    forkTurn: Number(data.fork_turn ?? params.turnSeq),
    kernelFork: data.kernel_fork === true,
    title: String(session.title ?? params.title ?? ''),
    messages: Array.isArray(session.messages)
      ? session.messages.map((m: any) => ({ role: String(m?.role ?? 'user'), content: String(m?.content ?? '') }))
      : [],
  };
}

/**
 * 统一 AI 错误分类唯一实现在 `utils/aiErrorHandler.ts`（classifyAIError）。
 * 这里曾有第二份同名实现（返回 errorType/message 旧形状），零调用方，已删除——
 * 两份文案表必然漂移，归因口径必须只有一个来源。
 */

/**
 * P2 确认门执行：对话通道 WRITE 工具，作者在前端确认后调用。
 *
 * T-088：必须带确认门签发的一次性凭据（confirm_token）。服务端会核对凭据是否
 * 存在/未过期/未使用、工具名是否一致、参数指纹是否与作者确认时那一致，然后重跑
 * 档位/权限档门禁与工作区围栏才执行。凭据缺失或参数在确认后被改动 → 拒绝执行。
 */
export async function executeAgentTool(
  name: string,
  args: Record<string, unknown>,
  confirmToken?: string,
  capabilityGrant?: 'temp' | 'always',
): Promise<{ success: boolean; data?: any; error?: string }> {
  const token = confirmToken || takeToolConfirmToken(name, args);
  if (!token) {
    return { success: false, error: '请重新确认后再试' };
  }
  const resp = await client.post<any, any>('/ai/agent-tool/execute', {
    name,
    arguments: args,
    ...(capabilityGrant ? { capability_grant: capabilityGrant } : {}),
    confirm_token: token,
  });
  return resp?.data ?? resp;
}

/**
 * 测试模型连接
 */
export async function testModelConnection(modelConfig: {
  provider: string;
  apiKey: string;
  baseUrl: string;
  modelId: string;
  capabilities?: string[];
}): Promise<{ status: string; message: string; latency_ms?: number }> {
  const resp = await aiClient.post<any, any>('/ai/model-config/test', modelConfig);
  const data = resp?.data || resp;
  return { status: data?.status || 'error', message: data?.message || '测试失败', latency_ms: data?.latency_ms };
}

// ===== 跨会话记忆 API =====

export interface SessionMemory {
  topic_group: string;
  consensus: string[];
  controversies: string[];
  todos: string[];
  message_count?: number;
  updated_at?: string;
}

export async function listMemories(): Promise<{ success: boolean; memories: SessionMemory[]; count: number }> {
  const resp = await aiClient.get<any, any>('/ai/group/memory/list?limit=20');
  const data = unwrapPayload(resp);
  return {
    success: data.success !== false,
    memories: data.memories || [],
    count: data.count || 0,
  };
}

export async function deleteMemory(topicGroup: string): Promise<{ success: boolean }> {
  const resp = await aiClient.delete<any, any>(`/ai/group/memory/${encodeURIComponent(topicGroup)}`);
  const data = unwrapPayload(resp);
  return { success: data.success !== false };
}

// ===== 用户偏好控制 API（复用 Memory/Governance，不新增状态机） =====

export interface PreferenceDisplayItem {
  key: string;
  value: string;
  source: string;
  confidence: number;
  raw_query: string;
  reason?: string;
  status: string;
  display: string;
  quality?: string;
}

export interface PreferenceAsk {
  kind: string;
  key: string;
  value: string;
  message: string;
  actions: string[];
  require_confirm: boolean;
}

export interface PreferenceUnderstanding {
  scope: string;
  label: string;
  text: string;
}

export async function fetchPreferenceStatus(): Promise<{
  success: boolean;
  active: PreferenceDisplayItem[];
  candidates: PreferenceDisplayItem[];
  asks: PreferenceAsk[];
  understanding: PreferenceUnderstanding[];
}> {
  const resp = await aiClient.get<any, any>('/ai/preferences/status');
  const data = unwrapPayload(resp) || {};
  const rawAsks = data.asks;
  const asks: PreferenceAsk[] = Array.isArray(rawAsks)
    ? rawAsks
    : rawAsks && typeof rawAsks === 'object' && rawAsks.ask
      ? [rawAsks.ask]
      : [];
  const rawUnderstanding =
    Array.isArray(data.understanding)
      ? data.understanding
      : rawAsks && typeof rawAsks === 'object' && Array.isArray(rawAsks.understanding)
        ? rawAsks.understanding
        : [];
  return {
    success: data.success !== false,
    active: Array.isArray(data.active) ? data.active : [],
    candidates: Array.isArray(data.candidates) ? data.candidates : [],
    asks,
    understanding: rawUnderstanding,
  };
}

export interface PreferenceTransparency {
  applied: Array<{ preference: string; key: string; value: string; status: string; quality: string; why_matched: string }>;
  not_applied: Array<{ preference: string; status: string; source: string; reason: string }>;
  ask: { kind: string; key: string; value: string; message: string; category: string; note: string } | null;
  not_asked: Array<{ preference: string; reason: string }>;
  understanding: PreferenceUnderstanding[];
  control: PreferenceControl;
  control_note: string;
}

export async function fetchTransparency(query = ''): Promise<{ success: boolean } & PreferenceTransparency> {
  const resp = await aiClient.get<any, any>(`/ai/preferences/transparency?query=${encodeURIComponent(query)}`);
  const data = unwrapPayload(resp) || {};
  const notApplied = data.not_applied ?? data.notApplied;
  const notAsked = data.not_asked ?? data.notAsked;
  return {
    success: data.success !== false,
    applied: Array.isArray(data.applied) ? data.applied : [],
    not_applied: Array.isArray(notApplied) ? notApplied : [],
    ask: data.ask || null,
    not_asked: Array.isArray(notAsked) ? notAsked : [],
    understanding: Array.isArray(data.understanding) ? data.understanding : [],
    control: data.control || { proactive_enabled: true, ask_enabled: true, updated_at: null },
    control_note: data.control_note ?? data.controlNote ?? '',
  };
}

export async function fetchProactiveDecision(params: {
  query: string;
  request_id?: string;
  persona?: string;
}): Promise<{
  success: boolean;
  auto_applied: Array<{ key: string; value: string; message: string }>;
  ask: PreferenceAsk | null;
  understanding: PreferenceUnderstanding[];
  suppressed: Array<{ key: string; value: string; reason: string }>;
}> {
  const resp = await aiClient.post<any, any>('/ai/preferences/proactive', params);
  const data = unwrapPayload(resp) || {};
  const autoApplied = data.auto_applied ?? data.autoApplied;
  return {
    success: data.success !== false,
    auto_applied: Array.isArray(autoApplied) ? autoApplied : [],
    ask: data.ask || null,
    understanding: Array.isArray(data.understanding) ? data.understanding : [],
    suppressed: Array.isArray(data.suppressed) ? data.suppressed : [],
  };
}

export async function confirmPreference(key: string, value: string): Promise<{ success: boolean; reason?: string; action?: string }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/confirm', { key, value });
  const data = unwrapPayload(resp);
  return { success: data.success === true || data.ok === true, reason: data.reason, action: data.action };
}

export async function rejectPreference(key: string, value: string): Promise<{ success: boolean }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/reject', { key, value });
  const data = unwrapPayload(resp);
  return { success: data.success === true || data.ok === true };
}

export async function revokePreference(key: string, value: string): Promise<{ success: boolean }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/revoke', { key, value });
  const data = unwrapPayload(resp);
  return { success: data.success === true };
}

export async function updatePreference(key: string, newValue: string): Promise<{ success: boolean; needs_confirm?: boolean; reason?: string }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/update', { key, new_value: newValue });
  const data = unwrapPayload(resp);
  return { success: data.success === true, needs_confirm: data.needs_confirm, reason: data.reason || data.conflict };
}

export async function sendPreferenceFeedback(action: string, key: string, value: string): Promise<{ success: boolean; feedback_type?: string }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/feedback', { action, key, value, candidate_id: `${key}:${value}` });
  const data = unwrapPayload(resp);
  return { success: data.success !== false, feedback_type: data.feedback_type };
}

export interface PreferenceControl {
  proactive_enabled: boolean;
  ask_enabled: boolean;
  updated_at: number | null;
}

function normalizePreferenceControl(raw: any): PreferenceControl {
  const src = raw && typeof raw.control === 'object' && raw.control !== null ? raw.control : raw || {};
  return {
    proactive_enabled: (src.proactive_enabled ?? src.proactiveEnabled) !== false,
    ask_enabled: (src.ask_enabled ?? src.askEnabled) !== false,
    updated_at: src.updated_at ?? src.updatedAt ?? null,
  };
}

export async function fetchPreferenceControl(): Promise<{ success: boolean; control: PreferenceControl }> {
  const resp = await aiClient.get<any, any>('/ai/preferences/control');
  const data = unwrapPayload(resp) || {};
  return { success: data.success !== false, control: normalizePreferenceControl(data) };
}

export async function setPreferenceControl(params: { proactive_enabled?: boolean; ask_enabled?: boolean }): Promise<{ success: boolean; control: PreferenceControl }> {
  const resp = await aiClient.post<any, any>('/ai/preferences/control', params);
  const data = unwrapPayload(resp) || {};
  return { success: data.success !== false, control: normalizePreferenceControl(data) };
}


// ===== 对话摘要标题 API（T-349） =====

/** 摘要标题最多几个字（与后端 SUMMARY_TITLE_MAX_CHARS 同一口径） */
export const SUMMARY_TITLE_MAX_CHARS = 20;

/** 单次请求自己掐表：超时就当没生成，界面继续显示首条消息截断（不弹窗、不占位） */
export const SUMMARY_TITLE_REQUEST_TIMEOUT_MS = 20000;

/**
 * 让后端给一段对话起一句 ≤20 字的摘要标题（"这段对话在干什么"，不是复述首条消息）。
 *
 * 失败语义刻意做成"不说谎也不打扰"：请求失败/超时/返回空只回 success=false，
 * 由调用方回落到首条消息截断 —— 界面不报错、不弹窗、不显示"生成中"占位。
 */
export async function generateChatSummaryTitle(
  messages: Array<{ role: string; content: string }>,
): Promise<{ success: boolean; title: string }> {
  try {
    const resp = await aiClient.post<any, any>(
      '/ai/chat/summary-title',
      { messages },
      { timeout: SUMMARY_TITLE_REQUEST_TIMEOUT_MS },
    );
    const data = unwrapPayload<any>(resp) || {};
    const title = typeof data.summary_title === 'string' ? data.summary_title.trim() : '';
    return { success: data.success === true && title.length > 0, title };
  } catch (e: any) {
    console.warn('[AIAssistant] 会话摘要标题请求失败（保持首条消息标题）:', e?.message);
    return { success: false, title: '' };
  }
}

// ===== 群聊相关类型 =====
export type GroupCollaborationMode = 'auto' | 'serial' | 'parallel' | 'hybrid';

export interface GroupModelOption {
  id: string;
  provider: string;
  name: string;
  modelId?: string;
}

export interface GroupConversationEntry {
  role: 'user' | 'assistant';
  content: string;
  model_id?: string;
  model_name?: string;
  provider?: string;
  role_label?: string;      // 发起者/挑战者/整合者/补充者
  role_color?: string;      // blue/red/green/orange
  round?: number;
  status?: 'success' | 'error';
  error_msg?: string;
  latency_ms?: number;
  fragments?: string[];     // 碎片化消息（长回复拆分为多条短消息）
  truncated?: boolean;      // 发言是否被截断（超过500字）
  duplicate_warning?: string; // 观点重复警告（被重复的模型名）
  is_agent_initiated?: boolean; // 主动性引擎触发：该消息包含 AI 主动发起的新话题
  /** 混合模式的评审聚合条目（role_label=评审）。 */
  is_aggregator?: boolean;
}

export interface GroupChatResponse {
  success: boolean;
  conversation: GroupConversationEntry[];
  total_messages: number;
  rounds_completed: number;
  msg?: string;
  saved_memory?: boolean;   // 跨会话记忆是否已保存
  topic_group?: string;     // 本次群聊的主题分组
}

/**
 * 多模型群聊 - 串行接力式讨论
 */
export async function groupChat(
  models: GroupModelOption[],
  messages: Array<{ role: string; content: string }>,
  rounds: number = 2,
  options?: { temperature?: number; maxTokens?: number },
): Promise<GroupChatResponse> {
  const resp = await aiClient.post<any, any>('/ai/group/chat', {
    models,
    messages,
    rounds,
    temperature: options?.temperature ?? 1,
    max_tokens: options?.maxTokens ?? 2000,
  });
  
  // 兼容拦截器解包
  const data = unwrapPayload(resp);
  return {
    success: data.success !== false,
    conversation: data.conversation || [],
    total_messages: data.total_messages || 0,
    rounds_completed: data.rounds_completed || 0,
    msg: data.msg || '',
  };
}

/**
 * 单模型重试（群聊中某个模型失败后的单独重试）
 */
export async function groupChatSingleRetry(
  model: GroupModelOption,
  messages: Array<{ role: string; content: string }>,
  options?: { temperature?: number; maxTokens?: number },
): Promise<{ success: boolean; content: string; msg?: string }> {
  const resp = await aiClient.post<any, any>('/ai/group/chat/single', {
    model,
    messages,
    temperature: options?.temperature ?? 1,
    max_tokens: options?.maxTokens ?? 2000,
  });
  const data = unwrapPayload(resp);
  return {
    success: data.success !== false,
    content: data.content || data.data?.response || '',
    msg: data.msg || '',
  };
}

// ===== SSE 群聊类型 =====
export interface GroupSSEStatus {
  event: 'status' | 'response' | 'complete';
  phase?: string;        // start|loading|thinking|unloading|error|vram_insufficient|quota_insufficient|timeout|abort
  mode?: GroupCollaborationMode;          // 协作模式（批次 F）
  requested_mode?: GroupCollaborationMode;
  is_aggregator?: boolean;                // response 事件：混合模式的评审聚合条目
  model_name?: string;
  model_id?: string;
  role_label?: string;
  role_color?: string;
  round?: number;
  completed?: number;
  total_calls?: number;
  message?: string;
  // response 事件
  content?: string;
  fragments?: string[];
  truncated?: boolean;
  duplicate_warning?: string;
  latency_ms?: number;
  is_agent_initiated?: boolean; // 主动性引擎触发标记
  // complete 事件
  conversation?: GroupConversationEntry[];
  success_count?: number;
  error_count?: number;
  rounds_completed?: number;
  truncated_overall?: boolean;
  success?: boolean;
  saved_memory?: boolean;   // 跨会话记忆是否已保存
  topic_group?: string;     // 本次群聊的主题分组（用于记忆关联）
}

/**
 * SSE 流式群聊 - 实时推送每个模型的状态和回复
 * 使用 fetch + ReadableStream 消费 SSE 流
 */
export async function groupChatStream(
  models: GroupModelOption[],
  messages: Array<{ role: string; content: string }>,
  rounds: number,
  options?: {
    temperature?: number;
    maxTokens?: number;
    /** 批次 F：协作模式（auto=按任务结构自动选择）。 */
    mode?: GroupCollaborationMode;
    /** 混合模式的评审模型 id（必须是群聊已选模型；空=默认第一个）。 */
    reviewerModelId?: string;
    /** 旧字段：仅在后端不支持 mode 时兜底（parallel=true 等价 mode=parallel）。 */
    parallel?: boolean;
    onEvent?: (data: GroupSSEStatus) => void;
    signal?: AbortSignal;
  },
): Promise<GroupChatResponse> {
  const url = '/api/ai/group/chat/stream';
  const body: Record<string, unknown> = {
    models,
    messages,
    rounds,
    temperature: options?.temperature ?? 1,
    max_tokens: options?.maxTokens ?? 2000,
    parallel: options?.mode ? options.mode === 'parallel' : options?.parallel === true,
  };
  if (options?.mode) body.mode = options.mode;
  if (options?.reviewerModelId) body.reviewer_model_id = options.reviewerModelId;

  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: options?.signal,
  });

  if (!resp.ok) {
    throw new Error(`SSE 请求失败: HTTP ${resp.status}`);
  }

  const reader = resp.body?.getReader();
  if (!reader) {
    throw new Error('无法创建 SSE 读取流');
  }

  const decoder = new TextDecoder();
  let buffer = '';
  let finalConversation: GroupConversationEntry[] = [];
  let finalResult: GroupChatResponse = {
    success: true,
    conversation: [],
    total_messages: 0,
    rounds_completed: 0,
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      try {
        const data: GroupSSEStatus = JSON.parse(line.slice(6));

        if (options?.onEvent) {
          options.onEvent(data);
        }

        if (data.event === 'complete') {
          finalConversation = data.conversation || [];
          finalResult = {
            success: data.success !== false,
            conversation: finalConversation,
            total_messages: data.conversation?.length || 0,
            rounds_completed: data.rounds_completed || 0,
            msg: data.message || '',
            saved_memory: data.saved_memory || false,
            topic_group: data.topic_group || '',
          };
        }
      } catch (e) {
        // 忽略解析错误
      }
    }
  }

  return finalResult;
}

// ── 独立导出供组件直接引用 ─────────────────────────────────────
export const commitCard = (params: { card_id: string; instruction?: string; model?: string }) =>
  aiApi.commitCard(params);

export const generateCards = (params: Parameters<typeof aiApi.generateCards>[0], config?: any) =>
  aiApi.generateCards(params, config);

// 单卡重抽
export const rerollCard = (params: { card_id: string; task_id?: string; instruction?: string }) =>
  aiClient.post<any, any>('/ai/reroll-card', params);

// 历史候选卡查询
export const getHistoricalCards = (params: { novel_id: string; chapter_id?: string; limit?: number }) =>
  aiClient.post<any, any>('/ai/historical-cards', params);

// ── P4 创作技能（V17 策展系统的作者可见性）──────────────────
export const skillsApi = {
  /** 已沉淀技能列表（名称/描述/使用场景）；对话内模型可经 skill.list/load 自取 */
  list: () => client.get<any, any>('/ai/skills/list'),
};

// ── P3 跨会话记忆管理（可见性 + 控制权）────────────────────
// 对话链路已把轮次写入情节记忆（persist + recall 注入），
// 这里给作者「看得到、删得掉」的通道。
export const memoryApi = {
  /** 记忆统计（总数/会话数/平均重要性/时间范围） */
  stats: () => client.get<any, any>('/ai/memory/stats'),
  /** 最近记忆列表（时间倒序） */
  list: (limit = 20) => client.get<any, any>('/ai/memory/list', { params: { limit } }),
  /** 删除单条记忆 */
  remove: (episodeId: string) => client.delete<any, any>(`/ai/memory/${episodeId}`),
  /** 清空全部记忆（前端必须经确认门调用） */
  clear: () => client.post<any, any>('/ai/memory/clear'),
  /** 跨会话全文检索（SQLite FTS5 + LIKE 降级，返回匹配片段与相关度） */
  search: (query: string, limit = 40) => client.get<any, any>('/ai/memory/search', { params: { query, limit } }),
};

// ── Agent 任务规划与执行 (Plan Mode) ─────────────────────────
export const agentPlanApi = {
  /** 动态生成 3-5 步执行计划 */
  generate: (params: { goal: string; novel_id?: string | number; context?: string; model?: string }) =>
    aiClient.post<any, any>('/ai/agent-plan/generate', params),
  /** 调度执行单个规划步骤并产出结构化交付物 */
  executeStep: (params: { step_id: string; step: any; goal: string; novel_id?: string | number; model?: string; approval_ticket_id?: string; task_id?: string; plan_version?: string }) =>
    aiClient.post<any, any>('/ai/agent-plan/execute-step', params),
  /** 批准或拒绝写操作审批提案 */
  approveStep: (params: { ticket_id: string; action: 'approve' | 'reject'; step?: any; goal?: string; novel_id?: string | number; model?: string; task_id?: string; plan_version?: string }) =>
    aiClient.post<any, any>('/ai/agent-plan/approve-step', params),
  /** 获取任务执行状态与规划进度（支持断点恢复与防重复执行） */
  getTaskStatus: (taskId: string, novelId?: string | number) =>
    client.get<any, any>(`/ai/agent-plan/task-status/${taskId}`, { params: { novel_id: novelId } }),
};


/* ────────── T-358 按模型分流：思考强度探针（唯一客户端入口）──────────
 * 结论由后端 core/effort_probe.py 落缓存，这里只做两件事：读缓存 / 请求检测。
 * 用 aiClient（300s）：探针最长 90s，默认 60s 的 client 会被切断。
 * 一律不抛：探针读不到就返回 null，界面按「未检测」渲染，绝不打断用户打字。
 */
export type EffortProbeVerdict = 'binary' | 'multi' | 'unknown';

export interface EffortProbeResult {
  verdict: EffortProbeVerdict;
  /** 探针时间（秒）；null = 没探过 */
  probedAt: number | null;
  reason?: string;
  probeTimeout?: boolean;
  cached?: boolean;
}

function normalizeProbeVerdict(raw: unknown): EffortProbeVerdict {
  const value = String(raw ?? '').trim().toLowerCase();
  return value === 'multi' || value === 'binary' ? value : 'unknown';
}

/** 后端记录（snake_case，拦截器不保证改键名）→ 前端形状 */
export function toEffortProbeResult(raw: any): EffortProbeResult | null {
  if (!raw || typeof raw !== 'object') return null;
  const probedAtRaw = raw.probed_at ?? raw.probedAt;
  const probedAt = typeof probedAtRaw === 'number' ? probedAtRaw : null;
  return {
    verdict: normalizeProbeVerdict(raw.verdict),
    probedAt,
    reason: typeof raw.reason === 'string' ? raw.reason : undefined,
    probeTimeout: Boolean(raw.probe_timeout ?? raw.probeTimeout),
    cached: Boolean(raw.cached),
  };
}

function pickProbe(resp: any): EffortProbeResult | null {
  const payload = unwrapPayload(resp);
  const body = Array.isArray(payload) ? payload[0] : payload;
  const probe = body?.probe ?? body?.data?.probe ?? body;
  return toEffortProbeResult(probe);
}

/** 读缓存结论（不触发检测）。读不到 / 没缓存 → null（界面按未检测渲染） */
export async function fetchEffortProbe(
  model: string,
  provider = '',
): Promise<EffortProbeResult | null> {
  if (!model) return null;
  try {
    const resp = await aiClient.get<any, any>('/ai/effort-probe', {
      params: { model, provider },
    });
    return pickProbe(resp);
  } catch (err) {
    console.warn('[EffortProbe] 读取检测结果失败，按「未检测」处理', err);
    return null;
  }
}

/** 跑一次检测（force=false 时后端命中缓存直接返回，不会重复花钱） */
export async function requestEffortProbe(
  model: string,
  provider = '',
  force = false,
): Promise<EffortProbeResult | null> {
  if (!model) return null;
  try {
    const resp = await aiClient.post<any, any>('/ai/effort-probe', {
      model,
      provider,
      force,
    });
    return pickProbe(resp);
  } catch (err) {
    console.warn('[EffortProbe] 检测请求失败，按「未检测」处理', err);
    return null;
  }
}

export interface StoredSessionAttachment {
  attachmentId: string;
  name: string;
  totalChars: number;
  segmentCount: number;
  stub: string;
}

/**
 * 全站通用：将超长文本附件无损托管到后端会话附件库，返回带目录与翻阅工具指引的摘要块，
 * 取代原来的硬截断丢弃。
 */
export async function storeSessionAttachment(
  sessionId: string,
  name: string,
  content: string,
): Promise<StoredSessionAttachment | null> {
  try {
    const res = await client.post('/ai/chat/attachments/store', {
      session_id: sessionId,
      name,
      content,
    });
    const raw = res.data?.data ?? res.data;
    if (!raw || !raw.stub) return null;
    return {
      attachmentId: String(raw.attachmentId ?? raw.attachment_id ?? ''),
      name: String(raw.name ?? name),
      totalChars: Number(raw.totalChars ?? raw.total_chars ?? content.length),
      segmentCount: Number(raw.segmentCount ?? raw.segment_count ?? 1),
      stub: String(raw.stub),
    };
  } catch (err) {
    console.warn('[storeSessionAttachment] 托管大文本附件失败，将回退直传:', err);
    return null;
  }
}


