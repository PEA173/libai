/**
 * AI 能力管理 API — Prompt Registry / 版本 / Diff / 发布回滚 / 评测 / 审计
 *
 * 对应后端规则 B 独立新域 `/api/ai-caps/*`（backend/app/api/prompt_ops.py）。
 *
 * 纪律：
 * - 路径**不加** /api 前缀（client/aiClient 的 baseURL 已是 /api）；
 * - CRUD 走 client（60s）；评测是 LLM 推理，走 aiClient（300s）；
 * - client.ts 的 responseInterceptor 末尾 `return response.data`：await 出来的
 *   **已经是信封负载本身**（不是 AxiosResponse），`success:false` 也已被拦截器
 *   转成异常抛出——调用方只做字段提取，不做二次错误判断。
 */
import client, { aiClient } from './client';

export interface PromptVersionMeta {
  id: number;
  prompt_id: string;
  version: number;
  author: string;
  reason: string;
  eval_score: number | null;
  eval_run_id: number | null;
  status: string;
  created_at: string;
  content_length: number;
}

export interface PromptEntry {
  prompt_id: string;
  feature: string;
  title: string;
  description: string;
  owner: string;
  file_path: string;
  /** prompt_file=运行时已接线生效；pending_adoption=已受控但运行时仍硬编码 */
  activation: string;
  current_version: number;
  published_version: number;
  created_at: string;
  updated_at: string;
  published_eval_score: number | null;
  file_exists: boolean;
  versions: PromptVersionMeta[];
  /** 当前线上态内容（发布版本全文；未发布时为 null） */
  published_content: string | null;
}

export interface PromptDiff {
  prompt_id: string;
  base_version: number;
  target_version: number;
  diff: string;
  base_status: string;
  target_status: string;
}

export interface CreateVersionResult {
  success: boolean;
  prompt_id: string;
  version: number;
  status: string;
  diff: string;
}

export interface PublishResult {
  success: boolean;
  prompt_id: string;
  version: number;
  previous_version: number;
  file: string;
  eval_score: number | null;
  forced: boolean;
  bypass_reasons: string[];
  activation: string;
  /** false = 写了文件但运行时消费点未接线（pending_adoption），发布 ≠ 生效 */
  effective: boolean;
}

export interface EvaluateResult {
  success: boolean;
  run_id: number;
  prompt_id: string;
  version: number;
  baseline_version: number | null;
  score: number;
  baseline_score: number | null;
  delta: number | null;
  passed: boolean;
  gate_detail: string;
  keyword_ratio: number;
}

/**
 * 拦截器已返回信封负载；此函数只做「字段存在性」兜底（缺失=后端响应结构异常）。
 */
function pick<T>(payload: unknown, key: string, fallbackMsg: string): T {
  const p = payload as Record<string, unknown> | null | undefined;
  if (!p || typeof p !== 'object' || p[key] === undefined) {
    throw new Error(fallbackMsg);
  }
  return p[key] as T;
}

/** Prompt 详情（元数据 + 版本列表 + 线上内容） */
export async function getPrompt(promptId: string): Promise<PromptEntry> {
  const payload = await client.get(`/ai-caps/prompts/${encodeURIComponent(promptId)}`);
  return pick<PromptEntry>(payload, 'prompt', '加载 Prompt 失败');
}

/** 版本历史（不含全文，content_length 供展示） */
export async function listPromptVersions(promptId: string): Promise<PromptVersionMeta[]> {
  const payload = await client.get(`/ai-caps/prompts/${encodeURIComponent(promptId)}/versions`);
  return pick<PromptVersionMeta[]>(payload, 'versions', '加载版本历史失败');
}

/** 两版 unified diff（裸对象返回，无信封） */
export async function getPromptDiff(
  promptId: string,
  base: number,
  target: number,
): Promise<PromptDiff> {
  const payload = await client.get(`/ai-caps/prompts/${encodeURIComponent(promptId)}/diff`, {
    params: { base, target },
  });
  const d = payload as unknown as PromptDiff;
  if (!d || typeof d.diff !== 'string') throw new Error('对比失败');
  return d;
}

/** 创建 draft 版本（不影响线上；内容与当前版本完全相同时后端拒绝） */
export async function createPromptVersion(
  promptId: string,
  content: string,
  author = 'user',
  reason = '',
): Promise<CreateVersionResult> {
  const payload = await client.post(
    `/ai-caps/prompts/${encodeURIComponent(promptId)}/versions`,
    { content, author, reason },
  );
  return payload as unknown as CreateVersionResult;
}

/** 发布指定版本（写 config/prompts 文件 → 运行时 get_prompt 即刻生效） */
export async function publishPromptVersion(
  promptId: string,
  version: number,
  opts: { actor?: string; reason?: string; requireEval?: boolean; force?: boolean } = {},
): Promise<PublishResult> {
  const payload = await client.post(
    `/ai-caps/prompts/${encodeURIComponent(promptId)}/publish`,
    {
      version,
      actor: opts.actor ?? 'user',
      reason: opts.reason ?? '',
      require_eval: opts.requireEval ?? false,
      force: opts.force ?? false,
    },
  );
  return payload as unknown as PublishResult;
}

/** 回滚到历史版本（以旧内容建新版并发布，历史线性不改写） */
export async function rollbackPromptVersion(
  promptId: string,
  targetVersion: number,
  actor = 'user',
  reason = '',
): Promise<PublishResult> {
  const payload = await client.post(
    `/ai-caps/prompts/${encodeURIComponent(promptId)}/rollback`,
    { target_version: targetVersion, actor, reason },
  );
  return payload as unknown as PublishResult;
}

/** 跑评测（LLM-as-judge + 关键词地板，回填 eval_score；AI 推理走 aiClient 300s） */
export async function evaluatePromptVersion(
  promptId: string,
  version: number,
  opts: { baselineVersion?: number; actor?: string } = {},
): Promise<EvaluateResult> {
  const payload = await aiClient.post(
    `/ai-caps/prompts/${encodeURIComponent(promptId)}/evaluate`,
    {
      version,
      baseline_version: opts.baselineVersion ?? null,
      actor: opts.actor ?? 'user',
    },
  );
  return payload as unknown as EvaluateResult;
}

/** Prompt 操作审计（注册/建版/发布/回滚/评测全留痕） */
export async function listPromptAudit(
  promptId = '',
  limit = 50,
): Promise<AuditRecord[]> {
  const payload = await client.get('/ai-caps/audit', {
    params: { prompt_id: promptId, limit },
  });
  return pick<AuditRecord[]>(payload, 'audit', '加载审计失败');
}

export interface AuditRecord {
  id: number;
  prompt_id: string;
  action: string;
  from_version: number | null;
  to_version: number | null;
  actor: string;
  reason: string;
  detail: string;
  created_at: string;
}
