/**
 * incubationApi - 作品孵化中心 AI 端点（V22.19）
 *
 * 全部使用 aiClient（300s 超时，规则 D）。端点对应 backend/app/api/incubate.py。
 * 返回统一 { code, message, data } 结构，此处解包 data 并做防御。
 */
import client, { aiClient, zhErr, unwrapData } from '@/api/client';
import { unwrapPayload } from '@/api/unwrap';
import { inspirationApi } from '@/api/inspiration';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { CardCategory } from '@/types/cardPool';

export interface IncubateContextPayload {
  blueprint: Record<string, unknown>;
  stage_contents: Record<string, unknown>;
  /** AI 生成/已确认内容（流水线后续步骤参考前序结果，见 useAutoIncubation latestRef） */
  ai_content?: Record<string, unknown>;
  sources_text?: string;
}

/** 榜上结构判定的一项缺项处方（后端用同一套 0-token 判据现算） */
export interface ScorePack {
  score: number;
  max_score: number;
  /** recommend 达中位线 / floor 过兜底线 / below 线下 */
  line: 'recommend' | 'floor' | 'below';
  percentile: number;
  missing: string[];
  missing_detail: string[];
}

/** 评级所依据的基准本身：只报"5/7"不说按哪个分类多少本算的，用户没法信 */
export interface BenchmarkMeta {
  available: boolean;
  reason?: string;
  category?: string;
  sample_n?: number;
  synced_at?: string;
  floor_line?: number;
  median_line?: number;
  length_band?: number[];
}

/** 书名候选（v2：按番茄公式产出，formula 标注公式，hook 说明钩子；v3 带榜上结构分与撞梗判定） */
export interface TitleCandidate {
  title: string;
  formula?: string;
  hook?: string;
  /** 模型自称的书名内具体意象词 */
  image?: string;
  /** image 是否真在书名里（不在就是空话） */
  image_ok?: boolean;
  score?: number | null;
  max_score?: number | null;
  line?: string | null;
  percentile?: number | null;
  missing?: string[];
  missing_detail?: string[];
  clash?: { sim: number | null; with: string; threshold: number };
  duplicate_of?: string | null;
  /** 达标且既不撞梗也不与同批重复：只有它进「推荐采纳」。null = 无基准可判 */
  recommended?: boolean | null;
  /** 短篇 16~25 字公式机械校验；长篇为 null */
  length_ok?: boolean | null;
  /** 熔炉：这条熔的是哪几味料（如「A 的机制 + B 的反差」）。没熔时为空，界面不显示 */
  fusion?: string;
}

export interface GenerateStageResult {
  stage: string;
  /** title / intro 阶段的纯文本（title 为首个候选，兼容旧流程） */
  text?: string;
  /** title v2：3 个差异化候选，前端点选采纳 */
  candidates?: TitleCandidate[];
  /** intro v2：模型自检结果（前50字含冲突/字数/踩雷区），如实展示 */
  selfCheck?: Record<string, string>;
  /** fields 型阶段的字段对象 */
  fields?: Record<string, string>;
  /** 书名/简介的榜上结构分与基准（无基准时 available=false） */
  benchmark?: BenchmarkMeta;
  intro_score?: ScorePack | null;
  /** 简介的硬缺陷（讲述腔元词汇、漏进正文的英文词）。不进结构分，但不给推荐资格 */
  intro_defects?: string[];
  defect_free?: boolean;
  /** 整批不达标时后端编译好的改写处方 */
  directive?: string;
  /** 现在这条书名的实测分（换名不许换得更差） */
  incumbent?: { title: string; score: number; max_score: number; line: string; percentile: number } | null;
  downgrade?: boolean;
  /** 提示标题：分两种——这批更差 / 现名自己就不进推荐 */
  downgrade_head?: string;
  downgrade_note?: string;
  max_rounds?: number;
  degraded?: boolean;
  /** fields 输出被截断时后端逐格抢救成功（已清洗，不含原始 JSON） */
  salvaged?: boolean;
  missing_fields?: string[];
  /** 书名：熔炉实况（熔了哪几本、每本带什么料；书不够时给 reason） */
  fusion?: StageFusionMeta;
  /** 书名：本轮要了几条（3/6/12）；未指定时后端按默认 12 */
  title_count_target?: number;
  /** 每步合同质检门：不合格由全自动流水线自动重生成，耗尽明示降级 */
  quality?: { passed: boolean; issues: string[]; degraded: boolean };
  /** 书名/简介/开篇独立评审门（后端 pilot）：没过且重写耗尽时 degraded=true，
   *  原因在 degraded_reasons，界面必须原样明示，不能套「结构没返回」的降级文案 */
  degraded_reasons?: string[];
  pilot_gate?: {
    passed: boolean;
    degraded: boolean;
    degraded_reasons: string[];
    rewrite_count: number;
    llm_calls: number;
    elapsed_s: number;
  };
}

/** 重写轮带回的上一版结论（后端把它拼进提示词，而不是让模型再赌一次） */
export interface StageRevisePayload {
  directive: string;
  rejected: string[];
}

/** 书名阶段的「爆款熔炉融合」实况：熔了哪几本、每本带了什么料；书不够时给 reason，不假装熔过 */
export interface StageFusionMeta {
  enabled: boolean;
  books: { title: string; has_intel: boolean; materials: string[] }[];
  reason?: string;
}

/** 阶段生成的附加选项（目前只有书名用得上：熔炉 + 本轮条数） */
export interface StageGenExtra {
  /** 爆款熔炉融合：把多本对标书拆开重熔（A 机制 + B 反差 + C 开篇），不是拼书名 */
  fuse?: boolean;
  /** 熔炉参与的书名（≤3）；空 = 后端按素材卡自动挑 */
  fuseBooks?: string[];
  /** 本轮要几条：3 / 6 / 12；0/未传 = 后端默认 12 */
  titleCount?: number;
}

/** 单步生成（AI 全自动孵化流水线） */
export async function generateStage(
  stage: IncubationStageKey,
  context: IncubateContextPayload
): Promise<GenerateStageResult | null> {
  try {
    const res = await aiClient.post('/incubate/generate-stage', { stage, context });
    // 响应拦截器已解包为 { code, message, data }，业务数据在 data；兼容未解包时嵌套读取
    const d = unwrapPayload<any>(res);
    if (!d) return null;
    if (d.self_check && !d.selfCheck) {
      d.selfCheck = d.self_check;
    }
    return d as GenerateStageResult;
  } catch (err) {
    console.error('generate-stage 失败:', err);
    return null;
  }
}

/**
 * 把生成失败原因翻成能看懂的中文并抛出。
 * 后端全局异常处理器把 HTTPException 归一成 {success:false, msg}，少数路径仍给真 5xx + detail：
 * 两种键名都要认，否则只剩 axios 的英文原文（实测弹窗显示 "Request failed with status code 502"）。
 */
function rethrowGenerateError(err: any): never {
  const body = err?.response?.data ?? {};
  const detail = body?.detail ?? body?.msg ?? body?.message ?? body?.error_msg ?? err?.message;
  const text = typeof detail === 'string' && detail.trim() ? detail : 'AI 生成失败，请稍后重试';
  throw new Error(zhErr(text));
}

/** 单步生成（严格版）：失败时抛出后端 detail（如前置门禁 400 的「前置阶段未完成：…」），供预览弹窗展示真实原因 */
export async function generateStageStrict(
  stage: IncubationStageKey,
  context: IncubateContextPayload,
  revise?: StageRevisePayload,
  signal?: AbortSignal,
  extra?: StageGenExtra
): Promise<GenerateStageResult> {
  const body: Record<string, unknown> = { stage, context, revise };
  // 只在真要的时候带字段：连「没勾熔炉」都写成 fuse:false 混进请求体，
  // 事后查日志就分不清「用户没勾」还是「勾了没料可熔」。
  if (extra?.fuse) {
    body.fuse = true;
    if (extra.fuseBooks?.length) body.fuse_books = extra.fuseBooks.slice(0, 3);
  }
  if (typeof extra?.titleCount === 'number' && extra.titleCount > 0) {
    body.title_count = extra.titleCount;
  }
  try {
    const res = await aiClient.post(
      '/incubate/generate-stage',
      body,
      signal ? { signal } : undefined
    );
    const d = unwrapData<any>(res);
    if (!d) throw new Error('AI 未返回内容，请稍后重试');
    if (d.self_check && !d.selfCheck) {
      d.selfCheck = d.self_check;
    }
    return d as GenerateStageResult;
  } catch (err) {
    rethrowGenerateError(err);
  }
}

/** 单格生成的目标维度（label/hint 取自表单分节定义，后端不另抄一份） */
export interface FieldTargetPayload {
  key: string;
  label: string;
  hint?: string;
  placeholder?: string;
  /** 这一格现有的草稿（非空时后端按「可推翻重写」提示模型） */
  current?: string;
  /** 同模块已确定的其它维度（label：内容），保证单格不与整模块打架 */
  siblings?: string;
  /** true = 只补没过的几件（自动重写的第 2..N 轮）；false = 整格推翻重写。
   *  有草稿不等于要保留草稿，两者搞混会让用户点"重写"却拿回一份打补丁的旧稿。 */
  revise?: boolean;
}

/** 单格形状验收结果：missing 是缺的那几件，criteria=false 表示这一格还没有判据 */
export interface FieldShape {
  criteria: boolean;
  /** true 过 / false 没过 / null 这格没有判据（不许当成通过） */
  passed: boolean | null;
  missing: string[];
  rounds: number;
}

/**
 * 整模块形状验收（0 token）：把橙牌和「只补缺项」的入口还给重进阶段的用户。
 * 验收结果原本只活在组件 state 里，刷新即消失——缺陷从脸上消失，用户会以为它过了。
 */
export async function checkStageShapes(
  stage: string,
  fields: Record<string, string>
): Promise<Record<string, FieldShape>> {
  const res = await client.post('/incubate/field-shape-check', { stage, fields });
  const d = unwrapData<{ cells?: Array<Partial<FieldShape> & { key?: string }> }>(res);
  const out: Record<string, FieldShape> = {};
  for (const c of d?.cells ?? []) {
    const key = String(c?.key ?? '');
    if (!key) continue;
    out[key] = {
      criteria: !!c.criteria,
      passed: c.passed === true || c.passed === false ? c.passed : null,
      missing: Array.isArray(c.missing) ? c.missing.map(String) : [],
      rounds: 0,
    };
  }
  return out;
}

/** 整模块一次生成：全篇写完再切回各格，验收反馈也是整篇一起给模型 */
export interface StageModuleResult {
  fields: Record<string, string>;
  shapes: Record<string, FieldShape>;
  unfilled: string[];
  unresolved: string[];
  rounds: number;
  /** 重写轮次上限：由后端给，前端不另抄一份数字（抄了就会和判据漂移） */
  max_rounds: number;
  /** 这一轮是不是修订（请求里带了上一版正文） */
  revised: boolean;
  /** 下一轮要补什么：与判定同源，界面直接显示的就是这句 */
  directive: string;
}

export async function generateStageModule(
  stage: string,
  targets: FieldTargetPayload[],
  context: unknown,
  signal?: AbortSignal
): Promise<StageModuleResult> {
  // 一次整模块生成要几分钟，中途点「停止补齐」必须能真的掐掉这条请求，
  // 而不是让前端继续等一个已经不需要的结果。
  let d: any;
  try {
    const res = await aiClient.post('/incubate/generate-stage', { stage, context, targets }, { signal });
    d = unwrapData<any>(res);
    if (!d || typeof d.fields !== 'object' || d.fields === null) {
      throw new Error('整模块生成没有返回可切分的文稿');
    }
  } catch (err) {
    // 必须走和单格一样的出口：后端 502 的 detail 里带着「末轮输出前 200 字」，
    // 那是判断切分成败的唯一证据；漏掉就只剩一句 Request failed with status code 502。
    rethrowGenerateError(err);
  }
  const shapes: Record<string, FieldShape> = {};
  for (const [k, v] of Object.entries((d.shapes ?? {}) as Record<string, any>)) {
    shapes[k] = {
      criteria: !!v.criteria,
      passed: v.passed === true || v.passed === false ? v.passed : null,
      missing: Array.isArray(v.missing) ? v.missing.map(String) : [],
      rounds: Number(v.rounds ?? 0),
    };
  }
  return {
    fields: Object.fromEntries(
      Object.entries(d.fields as Record<string, unknown>).map(([k, v]) => [k, String(v ?? '')])
    ),
    shapes,
    unfilled: Array.isArray(d.unfilled) ? d.unfilled.map(String) : [],
    unresolved: Array.isArray(d.unresolved) ? d.unresolved.map(String) : [],
    rounds: Number(d.rounds ?? 0),
    max_rounds: Number(d.max_rounds ?? 5),
    revised: d.revised === true,
    directive: String(d.directive ?? ''),
  };
}

export interface FieldGenResult {
  text: string;
  shape: FieldShape;
  /** 下一轮要补什么（与判定同源）；过了就是空串 */
  directive: string;
  /** 重写轮次上限：由后端给，前端不另抄一份数字 */
  max_rounds: number;
}

/**
 * 只补写一个维度，返回这一格的正文 + 形状验收结果。
 *
 * 存在的理由：四阶段 44 个格子原本只有 4 个「整批生成」按钮，而提示词只要求
 * 4/2/5 个键——补一空格子的唯一路径是重跑整阶段（实测 3 分钟 / 6.5 分钟各一次）。
 * 后端会先按该格的 0-token 判据查一遍，缺件照实报（不假绿）并把"下一轮补什么"
 * 编译成 directive 一起带回。一次请求只出一轮：轮次由调用方驱动，才停得下来。
 */
export async function generateStageField(
  stage: IncubationStageKey,
  target: FieldTargetPayload,
  context: IncubateContextPayload,
  signal?: AbortSignal
): Promise<FieldGenResult> {
  try {
    const res = await aiClient.post('/incubate/generate-stage', { stage, context, target_field: target }, { signal });
    const d = unwrapData<{
      field?: string; text?: string; shape?: Partial<FieldShape>; directive?: string; max_rounds?: number;
    }>(res);
    const text = (d?.text ?? '').trim();
    if (!text) throw new Error(`AI 没有给出「${target.label || target.key}」的内容`);
    return {
      text,
      shape: {
        criteria: d?.shape?.criteria !== false,
        passed: d?.shape?.passed ?? null,
        missing: Array.isArray(d?.shape?.missing) ? d!.shape!.missing! : [],
        rounds: d?.shape?.rounds ?? 1,
      },
      directive: String(d?.directive ?? ''),
      max_rounds: Number(d?.max_rounds ?? 1),
    };
  } catch (err) {
    rethrowGenerateError(err);
  }
}

export interface AssistantResult {
  analysis: string;
  advice: string;
  candidates: string[];
  action?: string;
  degraded?: boolean;
  /** 后端降级时的真实原因（如输出被 token 上限截断），必须原样带给用户 */
  reason?: string;
  /** 素材覆盖情况：超长素材后端走 map-reduce 时会回填 */
  coverage?: {
    chars: number;
    chunks: number;
    reduced: boolean;
    levels: number;
  };
}

export interface AssistantOptions {
  /** 多轮对话历史（action='chat' 时携带） */
  history?: Array<{ role: 'user' | 'assistant'; content: string }>;
  /** 孵化阶段上下文（蓝图+各阶段内容摘要），让助手做跨阶段诊断 */
  contextText?: string;
}

/**
 * 把「生成跑完了但一条候选都没有」翻译成用户能据此决定下一步的一句话。
 * 后端给了具体原因（如输出被 token 上限截断）时必须原样转达——
 * 一句「请重试」会把 4 分半的等待变成无法归因的玄学。
 */
export function describeAssistantFailure(res: AssistantResult | null): string {
  if (!res) return 'AI 助手没有返回任何结果：请求可能超时或后端中断，请重试';
  const reason = String(res.reason ?? '').trim();
  if (reason) return reason;
  return 'AI 这次没有解析出任何候选方案（模型没按约定结构输出），可重试或把构思方向写得更具体';
}

/** 统一 AI 助手：AI分析 / AI建议 / AI候选（可携带对话历史与孵化上下文） */
export async function runAssistant(
  stage: IncubationStageKey,
  content: string,
  action: string,
  /** 作品定位上下文：阶段内容为空时，AI 依据定位直接起草（action='draft'） */
  anchors?: Record<string, unknown>,
  opts?: AssistantOptions
): Promise<AssistantResult | null> {
  try {
    const res = await aiClient.post('/incubate/assistant', {
      stage,
      content,
      action,
      anchors: anchors ?? {},
      history: opts?.history ?? [],
      context_text: opts?.contextText ?? '',
    });
    const d = unwrapPayload(res);
    if (!d) return null;
    return {
      analysis: d.analysis ?? '',
      advice: d.advice ?? '',
      candidates: Array.isArray(d.candidates) ? d.candidates.map(String) : [],
      action: d.action,
      degraded: !!d.degraded,
      reason: d.reason ? String(d.reason) : '',
      coverage: d.coverage,
    };
  } catch (err) {
    console.error('assistant 失败:', err);
    return null;
  }
}

export interface AssistantChatStreamCallbacks {
  onChunk: (accumulated: string) => void;
  onThinking?: (thinking: string) => void;
  onDone: (finalText: string) => void;
  onError: (error: string, failure?: {
    reasonKind?: string;
    rawReason?: string;
    suggestion?: string;
    attempts?: Array<Record<string, unknown>>;
  }) => void;
}

/**
 * AI 助手多轮对话（真流式）：
 * 接入 SSE /api/incubate/assistant/stream，逐字打字机输出、实时思考与状态下发
 */
export function runAssistantChatStream(
  stage: IncubationStageKey,
  message: string,
  history: Array<{ role: 'user' | 'assistant'; content: string }>,
  anchors?: Record<string, unknown>,
  contextText?: string,
  novelId?: string,
  opts?: { modelId?: string; webSearch?: boolean; authorRules?: boolean; chatSessionId?: string; action?: string; incubationProjectId?: string },
  callbacks?: AssistantChatStreamCallbacks,
  signal?: AbortSignal
): AbortController {
  const controller = new AbortController();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener('abort', () => controller.abort(), { once: true });
    }
  }

  const payload = {
    stage,
    content: message,
    action: opts?.action ?? 'chat',
    anchors: anchors ?? {},
    history,
    context_text: contextText ?? '',
    novel_id: novelId ?? '',
    ...(opts?.modelId ? { model_id: opts.modelId } : {}),
    ...(opts?.webSearch !== undefined ? { web_search: opts.webSearch } : {}),
    // P1-7：作者规则两态 —— 只有「关」显式携带 author_rules=false（后端默认开）
    ...(opts?.authorRules === false ? { author_rules: false } : {}),
    // P1-8：会话账本归属键（孵化面板传项目级稳定键，空则账本不记）
    ...(opts?.chatSessionId ? { chat_session_id: opts.chatSessionId } : {}),
    // 记忆隔离：项目归属（后端按 project:<id> 召回/写入）
    ...(opts?.incubationProjectId ? { project_id: opts.incubationProjectId } : {}),
  };

  const authHeaders: Record<string, string> = { 'Content-Type': 'application/json' };
  try {
    const token = localStorage.getItem('token');
    if (token) authHeaders.Authorization = `Bearer ${token}`;
  } catch { /* 隐私模式 */ }

  (async () => {
    let accumulated = '';
    let accumulatedThinking = '';
    let settled = false;

    const settleDone = (text: string) => {
      if (settled) return;
      settled = true;
      callbacks?.onDone(text);
    };

    const settleError = (err: string, failure?: {
      reasonKind?: string;
      rawReason?: string;
      suggestion?: string;
      attempts?: Array<Record<string, unknown>>;
    }) => {
      if (settled) return;
      settled = true;
      callbacks?.onError(err, failure);
    };

    try {
      const resp = await fetch('/api/incubate/assistant/stream', {
        method: 'POST',
        headers: authHeaders,
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}: ${resp.statusText}`);
      }

      if (!resp.body) {
        throw new Error('响应体为空');
      }

      const reader = resp.body.getReader();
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
          const jsonStr = trimmed.slice(6).trim();
          if (!jsonStr) continue;
          try {
            const data = JSON.parse(jsonStr);
            if (data.type === 'content' || data.type === 'chunk') {
              accumulated += data.content || '';
              callbacks?.onChunk(accumulated);
            } else if (data.type === 'thinking' || data.type === 'reasoning') {
              accumulatedThinking += data.content || '';
              callbacks?.onThinking?.(accumulatedThinking);
            } else if (data.type === 'error') {
              if (data.interim) {
                continue;
              }
              const reason = String(data.content || data.message || '').trim();
              const suggestion = String(data.suggestion || '').trim();
              settleError(reason || suggestion || 'AI 对话异常', {
                reasonKind: String(data.reason_kind || ''),
                rawReason: String(data.reason || data.error || ''),
                ...(suggestion ? { suggestion } : {}),
                ...(Array.isArray(data.attempts) ? { attempts: data.attempts.slice(0, 8) } : {}),
              });
              return;
            } else if (data.type === 'done') {
              settleDone(accumulated);
            }
          } catch {
            // 忽略非 JSON 行
          }
        }
      }

      settleDone(accumulated);
    } catch (err: unknown) {
      const anyErr = err as { name?: string; message?: string };
      if (anyErr?.name === 'AbortError' || controller.signal.aborted) {
        settleDone(accumulated);
        return;
      }
      settleError(anyErr?.message || '网络连接异常');
    }
  })();

  return controller;
}

/** AI 助手多轮对话：底层全面基于真流式传输（流式打字机通道），收集完整结果返回 */
export async function runAssistantChat(
  stage: IncubationStageKey,
  message: string,
  history: Array<{ role: 'user' | 'assistant'; content: string }>,
  anchors?: Record<string, unknown>,
  contextText?: string,
  novelId?: string,
  /** 与全局/创作 AI 同步的能力：模型选择 + 联网搜索（缺省走系统默认模型 / 不联网） */
  opts?: { modelId?: string; webSearch?: boolean }
): Promise<string> {
  return new Promise((resolve, reject) => {
    runAssistantChatStream(
      stage,
      message,
      history,
      anchors,
      contextText,
      novelId,
      opts,
      {
        onChunk: () => {},
        onDone: (finalText) => {
          if (!finalText.trim()) {
            reject(new Error('AI 未返回内容，请稍后重试'));
          } else {
            resolve(finalText.trim());
          }
        },
        onError: (err) => reject(new Error(err)),
      }
    );
  });
}

export interface QualityCheckItem {
  name: string;
  passed: boolean;
  detail: string;
}

export interface QualityCheckResult {
  checks: QualityCheckItem[];
  /** null = 无结论（解析失败/无检查项），不是未通过 */
  passed: boolean | null;
  summary: string;
  degraded?: boolean;
  /** unparsed = 解析失败未评分（无结论），parsed = 已得出结论 */
  score_status?: string;
}

/** 质量门 AI 检查（跨模块一致性 / 商业潜力 / 创新度 / 冲突检测） */
export async function aiQualityCheck(
  blueprint: Record<string, unknown>,
  stageContents: Record<string, unknown>
): Promise<QualityCheckResult | null> {
  try {
    const res = await aiClient.post('/incubate/quality-check', { blueprint, stage_contents: stageContents });
    const d = unwrapPayload(res);
    if (!d) return null;
    return {
      checks: Array.isArray(d.checks) ? d.checks : [],
      passed: d.passed === null || d.passed === undefined ? null : !!d.passed,
      summary: d.summary ?? '',
      degraded: !!d.degraded,
      score_status: typeof d.score_status === 'string' ? d.score_status : undefined,
    };
  } catch (err) {
    console.error('quality-check 失败:', err);
    return null;
  }
}

/** 成品质感黄牌（0 token 本地计算，走普通 client：不调模型，不该占 AI 超时预算） */
export interface ProseQualityCard {
  key: string;
  name: string;
  status: 'pass' | 'warning' | 'fail' | 'skipped';
  score: number | null;
  headline: string;
  evidence: string[];
  metrics: Record<string, unknown>;
}

export interface ProseQualityResult {
  score: number | null;
  chars: number;
  worst_label: string;
  cards: ProseQualityCard[];
  notes: string[];
  /** 命中了哪几类套话 → 该换成什么（与守卫判据同源，只给人看） */
  fix_hints?: Record<string, string>;
  /** 分数口径：本地规则参考分、封顶规则，未经市场校准（后端明示，前端原样展示） */
  score_basis?: string;
  score_cap?: number | null;
}

/**
 * 孵化成品质感检测：套话密度 / 抽象词密度 / 纯结论句 / 仿写查重 / 书名撞梗。
 * 只出黄牌不阻断——机械门查"填没填"、AI 门查"自不自洽"，这一条查的是"新不新、实不实"。
 */
export async function proseCheck(
  project: IncubationProject,
  opts?: { onlyStage?: string; text?: string }
): Promise<ProseQualityResult | null> {
  try {
    const res = await client.post('/incubate/prose-check', {
      blueprint: project.blueprint,
      stage_contents: project.stage_contents,
      source_cards: (project.ai_content as Record<string, unknown> | undefined)?.source_cards ?? [],
      only_stage: opts?.onlyStage ?? null,
      // 弹窗里传预览文本：检的必须是"将要采纳的那一份"，不是已存的上一版
      text: opts?.text ?? null,
    });
    const d = unwrapPayload(res);
    if (!d || !Array.isArray(d.cards)) return null;
    return {
      score: typeof d.score === 'number' ? d.score : null,
      chars: Number(d.chars) || 0,
      worst_label: String(d.worst_label ?? ''),
      cards: d.cards as ProseQualityCard[],
      notes: Array.isArray(d.notes) ? d.notes.map(String) : [],
      score_basis: typeof d.score_basis === 'string' ? d.score_basis : undefined,
      score_cap: typeof d.score_cap === 'number' ? d.score_cap : null,
      fix_hints: d.fix_hints && typeof d.fix_hints === 'object'
        ? Object.fromEntries(
          Object.entries(d.fix_hints as Record<string, unknown>).map(([k, v]) => [String(k), String(v)]),
        )
        : undefined,
    };
  } catch (err) {
    console.error('prose-check 失败:', err);
    return null;
  }
}

export interface DrawCardItem {
  category: CardCategory | string;
  title: string;
  content: string;
}

export interface DrawResult {
  cards: DrawCardItem[];
  fusion: string;
  conflict_warnings: string[];
  degraded?: boolean;
}

/** AI 抽卡：卡池 + 锚点 → 方案（含融合解释） */
export async function aiDraw(
  anchors: Record<string, unknown>,
  pool: Array<{ id: string; category: string; title: string; content: string }>,
  count: number,
  mode: 'random' | 'associated'
): Promise<DrawResult | null> {
  try {
    const res = await aiClient.post('/incubate/draw', { anchors, pool, count, mode });
    const d = unwrapPayload(res);
    if (!d) return null;
    return {
      cards: Array.isArray(d.cards) ? d.cards : [],
      fusion: d.fusion ?? '',
      conflict_warnings: Array.isArray(d.conflict_warnings) ? d.conflict_warnings.map(String) : [],
      degraded: !!d.degraded,
    };
  } catch (err) {
    console.error('draw 失败:', err);
    return null;
  }
}

export interface FuseResult {
  fusion: string;
  notes: string;
  degraded?: boolean;
}

/** 多方案融合解释 */
export async function aiFuse(
  plans: Array<{ cards: Array<{ title: string; category: string }> }>,
  anchors: Record<string, unknown>
): Promise<FuseResult | null> {
  try {
    const res = await aiClient.post('/incubate/fuse', { plans, anchors });
    const d = unwrapPayload(res);
    if (!d) return null;
    return { fusion: d.fusion ?? '', notes: d.notes ?? '', degraded: !!d.degraded };
  } catch (err) {
    console.error('fuse 失败:', err);
    return null;
  }
}

export interface PoolSourceCard {
  category: CardCategory | string;
  title: string;
  content: string;
  /** 一句话卖点（≤30 字：「谁+死局+翻盘+爽点」），灵感构思 v2 验证字段，仅 ai 来源 */
  pitch?: string;
  /** 熟悉感（≤12 字）：沿用了哪条已验证套路 */
  familiar?: string;
  /** 陌生感（≤15 字）：具体新在哪里 */
  novelty?: string;
}

/** 本次来源基于的真实榜单书目实证（数据实证扫榜） */
export interface PoolSourceEvidence {
  name: string;
  author: string;
  category: string;
  words: number;
  heat?: number;
  tags?: string;
}

/** 宁缺毋滥阻断原因（LLM 失败 / 无真实数据时不产出占位内容） */
export interface PoolSourceReason {
  code: string;
  msg: string;
  suggestion?: string;
}

/** 市场分析参考（题材 / 脑洞 / 点子方向）——每次 AI 发散或熔炼附带 */
export interface MarketAnalysisRef {
  themes: string[];
  brainholes: string[];
  idea_directions: string[];
  source?: string;
  note?: string;
}

/** 脑洞完整概括 20 项中的一项 */
export interface BrainholeSummaryItem {
  index: number;
  field: string;
  content: string;
}

export interface MarketCognitionResponse {
  code: number;
  message?: string;
  data: {
    markdown: string;
    meta: Record<string, unknown>;
    market_reference: MarketAnalysisRef;
  };
}

export interface PoolSourceResult {
  cards: PoolSourceCard[];
  degraded?: boolean;
  blocked?: boolean;
  evidence?: PoolSourceEvidence[];
  reason?: PoolSourceReason;
  /** 生成后自检出的约束偏差（如排除词仍出现、必含要素未覆盖），用于如实提示用户 */
  violations?: string[];
  /** 本轮生成策略（灵感构思 v2）：what_if / mashup / flip / collision / limit / emotion，仅 ai 来源 */
  strategy?: string;
  strategy_label?: string;
  /** 市场分析参考（题材/脑洞/点子方向） */
  market_analysis?: MarketAnalysisRef;
  /** 模型列出的思考过的脑洞（含淘汰项） */
  ideas_considered?: string[];
  /** 选中的脑洞与理由 */
  chosen_idea?: string;
  /** 脑洞完整概括（20 项） */
  brainhole_summary?: BrainholeSummaryItem[];
  summary_item_count?: number;
  /** 数据侧市场认知元信息（版块/日期/统计） */
  market_cognition?: Record<string, unknown>;
}

/** pool-source 可选的创作约束（用户强制指定的创作要素） */
export interface PoolSourceOptions {
  /** 必须包含的创作要素（如「末世」「国家」「学姐」「多子多福」），硬性前提 */
  must_include?: string[];
  /** 必须避免的要素（如「系统」「金手指」） */
  must_exclude?: string[];
  /** 额外自由要求，叠加在系统提示词之后 */
  custom_prompt?: string;
  /** 创造性（LLM 温度），0-1；不传则用网关默认 */
  temperature?: number;
  /** 期望卡片数量；不传则用后端默认 */
  count?: number;
  /** 请求 ID：后端据此上报生成心跳（GET /incubate/pool-source/progress/{id}） */
  request_id?: string;
}

/** 动态卡池素材来源：ai / scan_ranking / deconstruct / ranking（materials = 真实资料文本，作为提炼依据） */
export async function fetchPoolSource(
  source: string,
  anchors: Record<string, unknown>,
  market?: Record<string, number>,
  materials?: string[],
  options?: PoolSourceOptions
): Promise<PoolSourceResult | null> {
  try {
    const res = await aiClient.post('/incubate/pool-source', {
      source,
      anchors,
      market: market ?? {},
      materials: materials ?? [],
      must_include: options?.must_include ?? [],
      must_exclude: options?.must_exclude ?? [],
      custom_prompt: options?.custom_prompt ?? '',
      ...(options?.temperature !== undefined ? { temperature: options.temperature } : {}),
      count: options?.count ?? 0,
      request_id: options?.request_id ?? '',
    });
    const d = unwrapPayload(res);
    if (!d) return null;
    return {
      cards: Array.isArray(d.cards) ? d.cards : [],
      degraded: !!d.degraded,
      blocked: !!d.blocked,
      evidence: Array.isArray(d.evidence) ? d.evidence : [],
      reason: d.reason || undefined,
      violations: Array.isArray(d.violations) ? d.violations.map(String) : [],
      strategy: typeof d.strategy === 'string' ? d.strategy : undefined,
      strategy_label: typeof d.strategy_label === 'string' ? d.strategy_label : undefined,
    };
  } catch (err) {
    console.error('pool-source 失败:', err);
    return null;
  }
}

/** 生成心跳：后端每 3 秒更新一次「已生成 X 秒」，前端轮询展示；心跳停更=后端失联 */
export async function getPoolSourceProgress(requestId: string): Promise<{ message: string } | null> {
  try {
    const res = await aiClient.get(`/incubate/pool-source/progress/${encodeURIComponent(requestId)}`);
    const d = unwrapPayload(res);
    return { message: String(d?.message || '') };
  } catch {
    return null;
  }
}

/** pool-source 流式事件 */
export interface PoolSourceStreamEvent {
  type: 'delta' | 'partial_cards' | 'side_error' | 'done' | 'error';
  part?: number;
  label?: string;
  kind?: 'reasoning' | 'content';
  content?: string;
  detail?: string;
  data?: {
    cards?: PoolSourceCard[];
    want?: number;
    evidence?: unknown[];
    deduped?: number;
    violations?: string[];
    partial?: boolean;
    partial_note?: string;
    degraded?: boolean;
    blocked?: boolean;
    reason?: { code: string; msg: string };
    market_analysis?: MarketAnalysisRef;
    ideas_considered?: string[];
    chosen_idea?: string;
    brainhole_summary?: BrainholeSummaryItem[];
    summary_item_count?: number;
    market_cognition?: Record<string, unknown>;
  };
}

export interface PoolSourceStreamHandlers {
  onDelta?: (part: number, label: string, kind: 'reasoning' | 'content', content: string) => void;
  onPartialCards?: (cards: PoolSourceCard[], want?: number) => void;
  onSideError?: (part: number, detail: string) => void;
}

/**
 * V26.5: 素材卡自动选材——AI 读「一句话定位索引」挑出最相关的 ≤limit 张卡。
 * 返回 [{id, reason}]；失败返回 []（调用方回退手工勾选/前 N 张）。
 */
export async function autoSelectMaterials(
  anchors: Record<string, unknown>,
  candidates: Array<{ id: string; self_desc: string }>,
  limit = 12,
): Promise<Array<{ id: string; reason: string }>> {
  try {
    const res: any = await aiClient.post(
      '/v1/inspiration/pool-source/auto-select',
      { anchors, candidates, limit },
    );
    // 拦截器已解一层（client.ts 响应拦截器末尾 return response.data）
    // ⇒ res 就是后端信封 {code, message, data} 本身，负载直接挂在 res.data 上。
    // 后端真形（backend/app/api/v1/inspiration.py:133）：
    //   {"code":0,"data":{"ids":[{"id":"…","reason":"…"}]}}
    // 旧写法在「已经剥过壳的负载」上又取一层 d.data.ids ⇒ 恒 undefined ⇒ 永远返回 []，
    // 孵化里的「自动选材」于是每次都静默回退默认值。口径统一走 api/unwrap.ts。
    const payload = unwrapPayload<any>(res);
    const ids = payload?.ids;
    if (!Array.isArray(ids)) {
      // data:null / 缺 ids 键 = 响应不合形，不是「AI 认为没有相关素材」：
      // 必须留痕再回退，不能静默变成默认选材。
      console.warn('autoSelectMaterials 响应不合形（payload 无 ids 数组，回退默认选材）:', payload);
      return [];
    }
    return ids;
  } catch (e) {
    console.warn('autoSelectMaterials 失败（回退默认选材）:', e);
    return [];
  }
}

/**
 * 流式版 pool-source（SSE）：双路并行生成（设定侧/剧情侧），实时下发思考与草稿增量。
 * 用原生 fetch + ReadableStream（axios 不适合 SSE），逐条解析 data: 行。
 * 返回 done 事件携带的完整结果（与 fetchPoolSource 相同结构）；整体失败时抛错。
 */
export async function streamPoolSource(
  source: string,
  anchors: Record<string, unknown>,
  market: Record<string, number> | undefined,
  materials: string[] | undefined,
  options: PoolSourceOptions | undefined,
  handlers: PoolSourceStreamHandlers,
  signal?: AbortSignal,
): Promise<PoolSourceResult> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  try {
    const token = localStorage.getItem('token');
    if (token) headers.Authorization = `Bearer ${token}`;
  } catch { /* 忽略隐私模式读取异常 */ }
  const res = await fetch('/api/incubate/pool-source/stream', {
    method: 'POST',
    headers,
    body: JSON.stringify({
      source,
      anchors,
      market: market ?? {},
      materials: materials ?? [],
      must_include: options?.must_include ?? [],
      must_exclude: options?.must_exclude ?? [],
      custom_prompt: options?.custom_prompt ?? '',
      ...(options?.temperature !== undefined ? { temperature: options.temperature } : {}),
      count: options?.count ?? 0,
    }),
    signal,
  });
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '');
    let detail = `HTTP ${res.status}`;
    try {
      detail = (JSON.parse(text) as { detail?: string }).detail ?? detail;
    } catch {
      /* 忽略非 JSON 响应 */
    }
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let doneData: PoolSourceStreamEvent['data'] | null = null;
  const sideErrors: string[] = [];
  const handle = (evt: PoolSourceStreamEvent) => {
    if (evt.type === 'delta') {
      handlers.onDelta?.(Number(evt.part) || 0, String(evt.label || ''), (evt.kind === 'reasoning' ? 'reasoning' : 'content'), String(evt.content || ''));
    } else if (evt.type === 'partial_cards') {
      if (Array.isArray(evt.data?.cards)) {
        handlers.onPartialCards?.(evt.data.cards, evt.data.want);
      }
    } else if (evt.type === 'side_error') {
      sideErrors.push(String(evt.detail || '单路生成失败'));
      handlers.onSideError?.(Number(evt.part) || 0, String(evt.detail || ''));
    } else if (evt.type === 'done') {
      doneData = evt.data ?? {};
    } else if (evt.type === 'error') {
      throw new Error(String(evt.detail || '生成失败'));
    }
  };
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith('data:')) continue;
      try {
        handle(JSON.parse(trimmed.slice(5).trim()) as PoolSourceStreamEvent);
      } catch (e) {
        if (e instanceof Error && e.message && e.message !== 'Unexpected end of JSON input') throw e;
      }
    }
  }
  if (!doneData) throw new Error('生成未返回结果，请重试');
  const d = doneData as NonNullable<PoolSourceStreamEvent['data']>;
  if (d.blocked) {
    return { cards: [], degraded: true, blocked: true, evidence: [], reason: d.reason, violations: [] };
  }
  return {
    cards: Array.isArray(d.cards) ? d.cards : [],
    degraded: !!d.degraded,
    blocked: false,
    evidence: Array.isArray(d.evidence) ? (d.evidence as PoolSourceEvidence[]) : [],
    violations: Array.isArray(d.violations) ? d.violations.map(String) : [],
    strategy: typeof (d as any).strategy === 'string' ? (d as any).strategy : undefined,
    strategy_label: typeof (d as any).strategy_label === 'string' ? (d as any).strategy_label : undefined,
    market_analysis: d.market_analysis,
    ideas_considered: Array.isArray(d.ideas_considered) ? d.ideas_considered.map(String) : [],
    chosen_idea: typeof d.chosen_idea === 'string' ? d.chosen_idea : '',
    brainhole_summary: Array.isArray(d.brainhole_summary) ? d.brainhole_summary : [],
    summary_item_count: typeof d.summary_item_count === 'number' ? d.summary_item_count : (Array.isArray(d.brainhole_summary) ? d.brainhole_summary.length : 0),
    market_cognition: d.market_cognition,
  };
}

/** AI 熔炼前置：按篇幅分流拉取市场认知数据包（榜单 + 昨日首秀 + 对标书选定章节正文） */
export async function fetchMarketCognition(params: {
  story_length?: string;
  channel?: string;
  category?: string;
  genres?: string[];
  tags?: string[];
  chapter_start?: number;
  chapter_end?: number;
  include_chapters?: boolean;
  /** 前端等待上限（毫秒），默认 15s；超时返回 null 走降级，不拖住熔炼入口 */
  timeoutMs?: number;
}): Promise<MarketCognitionResponse['data'] | null> {
  try {
    const res = await client.post(
      '/incubate/market-cognition',
      {
        story_length: params.story_length || 'long',
        channel: params.channel || '',
        category: params.category || '',
        genres: params.genres || [],
        tags: params.tags || [],
        chapter_start: params.chapter_start || 1,
        chapter_end: params.chapter_end || 10,
        include_chapters: params.include_chapters !== false,
      },
      { timeout: params.timeoutMs ?? 15000 },
    );
    const data = unwrapPayload(res) as MarketCognitionResponse['data'] | undefined;
    if (data && typeof data.markdown === 'string') return data;
    return null;
  } catch (err) {
    console.warn('[incubate] market-cognition failed:', err);
    return null;
  }
}

/** 获取拆书历史（用于加载缓存结果）
 *
 * 路径说明：后端灵感系统路由注册在 `/api/v1` 下（`router prefix="/inspiration"`），
 * 而 client 的 baseURL 已是 `/api`，因此这里必须带 `/v1`，否则会 404。
 *
 * 走 X-Silent-Error：该接口依赖后端的解构历史能力，后端不可用/版本较旧时
 * 不应弹全局「内容不存在或已被删除」（曾因此让用户误以为数据被删），
 * 由调用方按空历史降级处理。
 */
export async function getDeconstructHistory(params?: { limit?: number; task_id?: string }): Promise<any> {
  try {
    const res = await aiClient.get('/v1/inspiration/deconstruct/history', {
      params,
      headers: { 'X-Silent-Error': '1' },
    });
    return unwrapPayload(res) ?? res;
  } catch (err) {
    console.warn('getDeconstructHistory 不可用（按空历史降级）:', err);
    return [];
  }
}

export { zhErr, inspirationApi };
