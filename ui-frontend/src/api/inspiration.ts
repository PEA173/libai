/**
 * 灵感系统 API
 * AI 扫榜与多轨微观基因反套路灵感系统
 */

import { clientV1 } from './client';
import { unwrapPayload } from './unwrap';

// ===== 类型定义 =====

export interface TropeTag {
  id: string;
  dimension: 'persona' | 'dialogue' | 'emotion' | 'action';
  label: string;
  description: string;
  selected: boolean;
  weight: number;
  source_book_id: string;
}

export interface MicroNarrativeGenes {
  persona: {
    drive_and_fear: string;
    mask_and_contradiction: string;
    moral_bandwidth: string;
    social_gravity: string;
  };
  dialogue: {
    power_dynamic: string;
    subtext_density: string;
    tone_token: string;
  };
  emotion: {
    deprivation_pace: string;
    climax_trigger: string;
    empathy_hook: string;
    somatic_marker: string;
  };
  action: {
    action_density: string;
    physics_hardness: string;
    body_language_reflection: string;
  };
  trope_tags: TropeTag[];
}

export interface CartBookItem {
  book_id: string;
  name: string;
  author: string;
  category: string;
  gender: string;
  platform: string;
  /** 在读人数；null = 未取到（后端按"在读: 未取到"渲染，不许写成 0） */
  heat: number | null;
  cover_url: string;
  description: string;
  /** V27: 阶段性拆书范围（1-based 闭区间）；未传退回批量级 max_chapters */
  decon_start?: number;
  decon_end?: number;
}

export interface DeconstructResponse {
  status: string;
  book_id: string;
  genes: MicroNarrativeGenes;
}

/** 流式本地解构的最终结果（含书名，便于直接入库） */
export interface DeconstructLocalStreamResult {
  status: string;
  book_id: string;
  book_name: string;
  genes: MicroNarrativeGenes;
  /** 真实覆盖情况（全本分块模式回填） */
  coverage?: {
    chars: number;
    chunks: number;
    chunk_size: number;
    covered_chars: number;
    truncated: boolean;
    /** 命中缓存的块数（-1 表示整体缓存直接返回） */
    cached_chunks?: number;
    cached_full?: boolean;
  };
}

export interface BatchDeconstructResponse {
  status: string;
  results: Record<string, MicroNarrativeGenes>;
  failed: string[];
  /** 逐本失败原因（book_id -> 原因）：缺了它前端只能报「拆书结果为空」 */
  errors?: Record<string, string>;
  /** 正文覆盖情况（book_id -> 覆盖报告）：拆书结论基于多少正文，如实报告 */
  coverage?: Record<
    string,
    {
      chars: number;
      channel: string;
      /** 本次请求的章数上限（null = 全本） */
      requested_max?: number | null;
      novel_id?: string;
      chapters_local?: number;
      chapters_total?: number;
      /** 目录真实总数（番茄 TOC，截断前）——判断「全书就这么多」还是「只拿了一部分」 */
      chapters_catalog?: number;
      ratio?: number | null;
    }
  >;
}

export type FusionOperator = 'skin_swap' | 'collision' | 'inversion' | 'cross_grafting';

export interface FusionRecipe {
  source_books: Array<{
    book_id: string;
    name: string;
    author: string;
    category: string;
    platform: string;
  }>;
  selected_genes: TropeTag[];
  operator: FusionOperator;
  anti_trope_intensity: number;
  author_profile?: Record<string, any>;
}

export interface EnhancedSeedData {
  // 兼容现有字段
  original_trope: string;
  subversion_seed_A: { title: string; concept: string; gold_finger: string };
  subversion_seed_B: { title: string; concept: string; gold_finger: string };
  // 新增字段
  fusion_recipe?: {
    source_books: Array<{ name: string; author: string; category: string }>;
    operator: FusionOperator;
    selected_genes: TropeTag[];
    anti_trope_intensity: number;
  };
  stress_test_result?: {
    passed: boolean;
    risk_points: string[];
    patching_suggestions: string[];
    // Phase 5 增强字段
    dimension_scores?: Record<string, { score: number; analysis: string }>;
    overall_verdict?: string;
    average_score?: number;
    skipped?: boolean;
  };
  adaptive_meta?: {
    total_attempts: number;
    history: Array<{
      attempt: number;
      operator: string;
      intensity: number;
      passed: boolean;
      average_score: number;
    }>;
    final_operator: string;
    final_intensity: number;
    exhausted?: boolean;
  };
  market_saturation?: {
    level: 'red_ocean' | 'yellow' | 'blue_ocean';
    density_score: number;
    recommendation: string;
  };
  traceability?: Array<{
    book_name: string;
    book_id: string;
    contribution: string;
  }>;
}

export interface FusionResponse {
  status: string;
  seed_data: EnhancedSeedData;
}

export interface SaturationResponse {
  category: string;
  saturation: {
    level: 'red_ocean' | 'yellow' | 'blue_ocean';
    density_score: number;
    recommendation: string;
  };
}

// ===== API 函数 =====

/**
 * 单本书微观解构
 */
export async function deconstructBook(
  bookId: string,
  platform: string = 'fanqie',
  resolution: 'L1' | 'L2' = 'L1',
): Promise<DeconstructResponse> {
  const res = await clientV1.post(
    '/inspiration/deconstruct',
    {
      book_id: bookId,
      platform,
      resolution,
    },
    { timeout: 300000 },
  );
  // 响应拦截器已返回 body（/deconstruct 直接返回 DeconstructResponse，无 code/data 包裹）
  return res as unknown as DeconstructResponse;
}

/**
 * 本地小说文本解构（拆书分析 · 上传本地 txt 正文）
 *
 * 直接把作者本地上传的小说正文（txt）提交到后端做 L2 真实文本拆解，
 * 无需书籍 ID、无需下载通道。文本过长时后端自动截取前 30000 字。
 */
/**
 * 本地 txt 全文解构（流式版）：全本分块分析时通过 SSE 推送真实进度。
 * 用原生 fetch + ReadableStream（axios 不适合 SSE），逐条解析 data: 行。
 */
export async function deconstructLocalStream(
  payload: {
    name: string;
    author?: string;
    category?: string;
    full_text: string;
    mode?: 'full' | 'head';
  },
  onProgress?: (current: number, total: number, chars: number, chapter?: string) => void,
  signal?: AbortSignal,
  onThinking?: (chapter: string, tail: string) => void,
): Promise<DeconstructLocalStreamResult> {
  const res = await fetch('/api/v1/inspiration/deconstruct-local-stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...payload, platform: 'local' }),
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
  let result: DeconstructLocalStreamResult | null = null;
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
        const evt = JSON.parse(trimmed.slice(5).trim());
        if (evt.type === 'progress' && onProgress) {
          onProgress(Number(evt.current) || 0, Number(evt.total) || 0, Number(evt.chars) || 0, evt.chapter);
        } else if (evt.type === 'thinking' && onThinking) {
          onThinking(String(evt.chapter || ''), String(evt.tail || ''));
        } else if (evt.type === 'done') {
          result = evt.data as DeconstructLocalStreamResult;
        } else if (evt.type === 'error') {
          throw new Error(String(evt.detail || '解构失败'));
        }
      } catch (e) {
        if (e instanceof Error && e.message && e.message !== 'Unexpected end of JSON input') throw e;
      }
    }
  }
  if (!result) throw new Error('解构未返回结果，请重试');
  return result;
}

export async function deconstructLocal(
  payload: { name: string; author?: string; category?: string; full_text: string; mode?: 'full' | 'head' },
): Promise<DeconstructResponse> {
  const res = await clientV1.post('/inspiration/deconstruct-local', payload, {
    timeout: 300000,
  });
  // 响应拦截器已返回 body（/deconstruct-local 直接返回 DeconstructLocalResponse，无 code/data 包裹）。
  // 之前误取 res.data（undefined）→ 上传 txt 拆解成功也报「解构未返回结果」。
  return res as unknown as DeconstructResponse;
}

/**
 * 批量解构（暂存箱一键解构）
 */
export async function deconstructBatch(
  books: CartBookItem[],
  resolution: 'L1' | 'L2' = 'L1',
  systemPrompt?: string,
): Promise<BatchDeconstructResponse> {
  const res = await clientV1.post(
    '/inspiration/deconstruct-batch',
    {
      books,
      resolution,
      ...(systemPrompt ? { system_prompt: systemPrompt } : {}),
    },
    { timeout: 300000 },
  );
  return res as unknown as BatchDeconstructResponse;
}

/**
 * 查询拆书引擎内存中最新的解构结果（genes + coverage）。
 * 场景：引擎侧已完成重拆（如后台批量重拆），但项目素材卡还是旧版结果——
 * 前端用它零模型调用直接升级为 v3 成果。后端重启后返回空对象。
 */
export async function fetchLatestDecon(
  bookIds: string[],
): Promise<Record<string, { genes?: any; coverage?: any; created_at?: string }>> {
  if (bookIds.length === 0) return {};
  const res: any = await clientV1.get(
    `/inspiration/deconstruct/latest?book_ids=${encodeURIComponent(bookIds.join(','))}`,
  );
  const d = unwrapPayload(res);
  return d && typeof d === 'object' ? d : {};
}

/** 拆书详情导出：前端排版好的文档内容 → 后端写入指定目录 */
export interface DeconExportResult {
  filepath: string;
  filename: string;
  size_bytes: number;
  /** 拆书包多文件时返回（合同 4.23），filepath 为包目录 */
  files?: { filename: string; size_bytes: number }[];
}

/**
 * 导出拆书详情到本地目录（txt / md / html）。
 * 排版在前端完成（与详情抽屉同源数据），后端只做文件名净化 + 落盘。
 * output_dir 为空时后端回落系统导出根目录下的「拆书详情/」。
 */
export async function exportDeconDetail(payload: {
  filename: string;
  content?: string;
  /** 拆书包：多文件落入以 filename 命名的子目录 */
  files?: { filename: string; content: string }[];
  format: 'txt' | 'md' | 'html';
  output_dir?: string;
}): Promise<DeconExportResult> {
  const res: any = await clientV1.post('/inspiration/deconstruct/export', payload, {
    timeout: 60000,
  });
  const d = unwrapPayload(res);
  if (!d?.filepath) throw new Error('导出失败：后端未返回文件路径');
  return d as DeconExportResult;
}

/** 打开拆书详情的导出目录（本地资源管理器） */
export async function openDeconExportDir(
  path: string,
): Promise<{ opened: boolean; path?: string }> {
  const res: any = await clientV1.post('/inspiration/deconstruct/export/open-dir', { path }, {
    timeout: 15000,
  });
  const d = unwrapPayload(res);
  return (d && typeof d === 'object' ? d : { opened: false }) as { opened: boolean; path?: string };
}

/**
 * 全本解构（自动下载全本小说 → 解密 → 基于全文 L2 级深度解构）
 * 如果 Cookie 无效或下载失败，自动降级为 L1 元数据解构
 * @param channel 下载通道: "cookie"=快速拆书(Cookie通道), "book_source"=详细下载(书源通道)
 */
/**
 * V23.0: 拆书请求韧性 — 后端重启窗口期 vite 代理会秒回 500（ECONNREFUSED），
 * 此时任务尚未开始，自动重试是安全的；正常拆书请求耗时以分钟计，
 * 只有「快速失败」（elapsed < 15s）才判定为服务未就绪并重试。
 */
const DECON_RETRYABLE = new Set([500, 502, 503, 504]);
const DECON_FAST_FAIL_MS = 15000;

/**
 * V26.2: 拆书异步任务化。
 * 长任务（全本 = 下载 + 100 块级 AI 分析）墙钟可达 30~60 分钟，HTTP 长连接
 * 必然撞前端/代理超时。改为：提交即返回 task_id → 每 3s 轮询 → done 时取回
 * 完整结果。失败/超时后重新提交是安全的（后端有整体+分块缓存，不重复计费）。
 */
const DECON_ASYNC_POLL_INTERVAL_MS = 3000;
/** 轮询上限 90 分钟（全本拆书的理论上限 + 余量；超限按失败处理，可重提交续跑） */
const DECON_ASYNC_POLL_MAX_MS = 90 * 60 * 1000;

interface DeconTaskStatusResp {
  task_id: string;
  status: 'running' | 'done' | 'failed' | 'cancelled';
  books?: string[];
  message?: string | null;
  error?: string | null;
  elapsed?: number | null;
  result?: BatchDeconstructResponse;
}

async function deconstructSubmitOnce(payload: Record<string, unknown>) {
  const res: any = await clientV1.post('/inspiration/deconstruct-full-async', payload, {
    timeout: 30000,
  });
  const d = unwrapPayload(res);
  if (!d?.task_id) throw new Error('拆书任务提交失败：后端未返回 task_id');
  return d.task_id as string;
}

// V26.6: bookId → taskId 映射（供「取消拆书」按书查找后端任务）
// V26.9: 落 localStorage——原先是模块内存 Map，页面一刷新即空，此时点「取消」
// 找不到 taskId 却照样弹「已取消」，后端任务继续烧额度（实测 78 分钟那轮）。
const DECON_TASKID_LS_KEY = 'decon_task_ids_v1';
const deconTaskIds = new Map<string, string>();
try {
  const stored = localStorage.getItem(DECON_TASKID_LS_KEY);
  const obj = stored ? JSON.parse(stored) : null;
  if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
    for (const [k, v] of Object.entries(obj)) {
      if (k && typeof v === 'string') deconTaskIds.set(k, v);
    }
  }
} catch (err) {
  console.warn('[拆书] 任务映射读取失败，按空映射继续:', err);
}
function persistDeconTaskIds() {
  try {
    localStorage.setItem(DECON_TASKID_LS_KEY, JSON.stringify(Object.fromEntries(deconTaskIds)));
  } catch (err) {
    console.warn('[拆书] 任务映射持久化失败（仅影响刷新后取消）:', err);
  }
}

/** 任务到达终态：摘掉仍指向它的映射，避免残留过期 taskId */
function releaseDeconTaskIds(books: CartBookItem[], taskId: string) {
  for (const b of books ?? []) {
    const raw = String(b?.book_id ?? '').replace(/^fanqie_/, '');
    if (raw && deconTaskIds.get(raw) === taskId) deconTaskIds.delete(raw);
  }
  persistDeconTaskIds();
}

/** 用户主动取消（区别于「拆书失败」：不应渲染成红色报错，也不该覆写下载面板） */
export class DeconstructCancelledError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'DeconstructCancelledError';
  }
}

/** V26.6: 取消指定书的拆书任务（后端置 cancelled 标志，前端立即停止轮询）。 */
export async function cancelDeconstructByBook(bookId: string): Promise<boolean> {
  const raw = String(bookId).replace(/^fanqie_/, '');
  const taskId = deconTaskIds.get(raw);
  if (!taskId) return false;
  try {
    await clientV1.post(`/inspiration/deconstruct-full-task/${taskId}/cancel`, {}, { timeout: 10000 });
  } catch (err: any) {
    // 404 = 后端重启丢了任务；其余为瞬时不可达。两种都算「没停住」，交调用方如实提示
    console.warn(`[拆书] 取消请求未成功（${raw}）:`, err?.response?.status ?? err);
    return false;
  }
  deconTaskIds.delete(raw);
  persistDeconTaskIds();
  return true;
}

async function deconstructPollOnce(taskId: string): Promise<DeconTaskStatusResp> {
  const res: any = await clientV1.get(`/inspiration/deconstruct-full-task/${taskId}`, {
    timeout: 15000,
  });
  return unwrapPayload(res) as DeconTaskStatusResp;
}

/** 拆书进度回写（可选）：孵化面板把任务态文案并进逐书进度展示 */
let deconTaskProgressListener: ((msg: string) => void) | null = null;
export function setDeconTaskProgressListener(fn: ((msg: string) => void) | null) {
  deconTaskProgressListener = fn;
}

export async function deconstructFull(
  books: CartBookItem[],
  systemPrompt?: string,
  channel: string = 'book_source',
  /** 下载章数上限：null/undefined = 全部；拆书场景传 50/100 即可，不必整本 */
  maxChapters?: number | null,
  /** 兼容参数：异步化后不再约束总时长（轮询上限见 DECON_ASYNC_POLL_MAX_MS） */
  _timeoutMs: number = 300000,
  /** 强制重新拆书：绕过整体/分块缓存，全部重新调用模型 */
  forceRefresh: boolean = false,
  /** V26.5: 拆书参数暴露（不传走环境默认） */
  chunkChars?: number,
  chunkConcurrency?: number,
  /** 长线抽样：>0 时全书均匀取 N 窗拆（报告/台账只代表抽样段） */
  sampleWindows?: number,
): Promise<BatchDeconstructResponse> {  const payload = {
    books,
    resolution: 'L2',
    channel,
    max_chapters: maxChapters ?? null,
    force_refresh: forceRefresh,
    ...(systemPrompt ? { system_prompt: systemPrompt } : {}),
    ...(chunkChars ? { chunk_chars: chunkChars } : {}),
    ...(chunkConcurrency ? { chunk_concurrency: chunkConcurrency } : {}),
    ...(sampleWindows ? { sample_windows: sampleWindows } : {}),
  };

  // ① 提交（保留 V23 韧性：后端重启窗口期的快速失败重试）
  let taskId = '';
  let lastErr: any;
  for (let attempt = 0; attempt <= 2; attempt++) {
    const start = Date.now();
    try {
      taskId = await deconstructSubmitOnce(payload);
      // V26.6 → V26.9: 逐本登记（原先只记 books[0]，多本购物车里第 2 本点取消无效）
      for (const b of books ?? []) {
        const raw = String(b?.book_id ?? '').replace(/^fanqie_/, '');
        if (raw) deconTaskIds.set(raw, taskId);
      }
      persistDeconTaskIds();
      break;
    } catch (err: any) {
      lastErr = err;
      const status = err?.response?.status;
      const elapsed = Date.now() - start;
      const networkDown = !err?.response || DECON_RETRYABLE.has(status);
      const fastFail = elapsed < DECON_FAST_FAIL_MS;
      if (networkDown && fastFail && attempt < 2) {
        await new Promise((r) => setTimeout(r, 3000));
        continue;
      }
      if (!err?.response || DECON_RETRYABLE.has(status)) {
        err.message = fastFail
          ? '后端服务暂不可用（可能正在重启），请稍后重试'
          : '后端服务中断（响应异常），请检查后端后重试';
      }
      throw err;
    }
  }
  if (!taskId) throw lastErr ?? new Error('拆书任务提交失败');

  // ② 轮询直到 done / failed / 超上限
  const pollStart = Date.now();
  while (Date.now() - pollStart < DECON_ASYNC_POLL_MAX_MS) {
    await new Promise((r) => setTimeout(r, DECON_ASYNC_POLL_INTERVAL_MS));
    let st: DeconTaskStatusResp;
    try {
      st = await deconstructPollOnce(taskId);
    } catch (err: any) {
      // 单次轮询失败（后端瞬时不可达）：不终止，等下一轮；404 = 任务没了才终止
      if (err?.response?.status === 404) {
        throw new Error('拆书任务已丢失（后端可能重启过），请重新点击拆书（已有缓存不会重复计费）');
      }
      continue;
    }
    if (st.status === 'cancelled') {
      // V26.9: 此前无此分支——后端已 cancelled，轮询照样每 3s 打到 90 分钟上限
      //（实测网络面板可见持续请求），且面板状态与任务状态各说各话
      releaseDeconTaskIds(books, taskId);
      throw new DeconstructCancelledError(st.message || '拆书已取消');
    }
    if (st.status === 'done' && st.result) {
      releaseDeconTaskIds(books, taskId);
      return st.result;
    }
    if (st.status === 'failed') {
      releaseDeconTaskIds(books, taskId);
      throw new Error(st.error || st.message || '拆书失败');
    }
    if (st.message && deconTaskProgressListener) {
      try {
        deconTaskProgressListener(st.message);
      } catch {
        /* 监听器异常不影响轮询 */
      }
    }
  }
  throw new Error('拆书任务超时（90 分钟仍未完成）。后端任务仍在后台运行，稍后重新点击拆书可直接载入缓存结果。');
}

/**
 * 多轨融合生成灵感种子
 * @deprecated 已由融合工作台 V2 取代（POST /api/v1/fusion/sessions/{id}/generate）。
 *   V22.24 后旧 CartBook 主流程退役，此函数仅为历史数据兼容保留，新功能请勿调用。
 */
export async function fuseInspiration(recipe: FusionRecipe): Promise<FusionResponse> {
  const res: any = await clientV1.post('/inspiration/fuse', { recipe }, { timeout: 300000 });
  return (res?.data ?? res) as FusionResponse;
}

/**
 * 查询分类套路饱食度
 */
export async function getSaturation(category: string): Promise<SaturationResponse> {
  const res: any = await clientV1.get(`/inspiration/saturation/${encodeURIComponent(category)}`);
  return (res?.data ?? res) as SaturationResponse;
}

// ===== Phase 6: 灵感沙盒分叉 =====

export interface ForkVariant {
  title: string;
  concept: string;
  gold_finger: string;
  divergence_point: string;
}

export interface ForkResponse {
  status: string;
  variant: ForkVariant;
}

export interface BatchForkResponse {
  status: string;
  variants: ForkVariant[];
}

/**
 * 分叉灵感种子
 */
export async function forkSeed(
  seedData: EnhancedSeedData,
  variant: 'A' | 'B' = 'A',
  forkDirection: string = '',
): Promise<ForkResponse> {
  const res: any = await clientV1.post(
    '/inspiration/fork',
    {
      seed_data: seedData,
      variant,
      fork_direction: forkDirection,
    },
    { timeout: 300000 },
  );
  return (res?.data ?? res) as ForkResponse;
}

/**
 * Remix 灵感种子（强度调整）
 */
export async function remixSeed(
  seedData: EnhancedSeedData,
  variant: 'A' | 'B' = 'A',
  targetIntensity: number = 0.5,
): Promise<ForkResponse> {
  const res: any = await clientV1.post(
    '/inspiration/remix',
    {
      seed_data: seedData,
      variant,
      target_intensity: targetIntensity,
    },
    { timeout: 300000 },
  );
  return (res?.data ?? res) as ForkResponse;
}

/**
 * 批量分叉
 */
export async function batchFork(
  seedData: EnhancedSeedData,
  forkCount: number = 2,
): Promise<BatchForkResponse> {
  const res: any = await clientV1.post(
    '/inspiration/batch-fork',
    {
      seed_data: seedData,
      fork_count: forkCount,
    },
    { timeout: 300000 },
  );
  return (res?.data ?? res) as BatchForkResponse;
}

// ===== V2: 基因积木 & 拼装棋盘 =====

/** 基因维度 */
export type GeneDimension = 'world_rules' | 'persona' | 'conflict' | 'dialogue' | 'action';

/** 维度特征定义 */
export interface FeatureDef {
  key: string;
  label: string;
  desc: string;
}

/** 基因矩阵定义 */
export interface GeneMatrix {
  dimensions: Record<GeneDimension, FeatureDef[]>;
  slot_types: string[];
  slot_labels: Record<string, string>;
}

/** 基因积木 */
export interface GeneBlock {
  id: string;
  source_book_id: string;
  source_book_name: string;
  dimension: GeneDimension;
  feature_key: string;
  feature_label: string;
  core_tag: string;
  description: string;
  sample_text: string;
  weight: number;
  created_at: string;
}

/** 基因积木箱 */
export interface GeneBlockBox {
  blocks: GeneBlock[];
  max_capacity: number;
}

/** 萃取请求 */
export interface ExtractGeneRequest {
  book_id: string;
  features: string[];
}

/** 萃取响应 */
export interface ExtractGeneResponse {
  status: string;
  blocks: GeneBlock[];
}

/** 拼装槽位 */
export interface AssemblySlot {
  slot_type: string;
  block_id: string | null;
  block: GeneBlock | null;
}

/** 拼装棋盘 */
export interface AssemblyBoard {
  slots: Record<string, AssemblySlot>;
  conflict_warnings: string[];
}

/** 拼装请求 */
export interface AssembleRequest {
  assignments: Record<string, string | null>;
}

/** 拼装响应 */
export interface AssembleResponse {
  status: string;
  board: AssemblyBoard;
}

/** 冲突检测结果 */
export interface ConflictCheckResult {
  has_conflict: boolean;
  warnings: string[];
  suggestions: string[];
}

/** 棋盘融合请求 */
export interface AssemblyFuseRequest {
  board: AssemblyBoard;
  operator: FusionOperator;
  anti_trope_intensity: number;
}

// ===== V2 API 函数 =====

/** 获取基因矩阵定义 */
export async function getGeneMatrix(): Promise<GeneMatrix> {
  const res: any = await clientV1.get('/inspiration/gene-matrix');
  return (res?.data ?? res) as GeneMatrix;
}

/** 基因萃取 */
export async function extractGenes(req: ExtractGeneRequest): Promise<ExtractGeneResponse> {
  const res: any = await clientV1.post('/inspiration/extract-genes', req, { timeout: 300000 });
  return (res?.data ?? res) as ExtractGeneResponse;
}

/** 获取积木箱 */
export async function getGeneBlocks(): Promise<GeneBlockBox> {
  const res: any = await clientV1.get('/inspiration/gene-blocks');
  return (res?.data ?? res) as GeneBlockBox;
}

/** 按维度获取积木 */
export async function getBlocksByDimension(dimension: string): Promise<{ dimension: string; blocks: GeneBlock[] }> {
  const res: any = await clientV1.get(`/inspiration/gene-blocks/by-dimension/${dimension}`);
  return (res?.data ?? res) as { dimension: string; blocks: GeneBlock[] };
}

/** 移除积木 */
export async function removeGeneBlock(blockId: string): Promise<{ status: string }> {
  const res: any = await clientV1.delete(`/inspiration/gene-blocks/${blockId}`);
  return (res?.data ?? res) as { status: string };
}

/** 清空积木箱 */
export async function clearGeneBlocks(): Promise<{ status: string }> {
  const res: any = await clientV1.post('/inspiration/gene-blocks/clear');
  return (res?.data ?? res) as { status: string };
}

/** 获取拼装棋盘 */
export async function getAssemblyBoard(): Promise<AssemblyBoard> {
  const res: any = await clientV1.get('/inspiration/assembly/board');
  return (res?.data ?? res) as AssemblyBoard;
}

/** 拼装（将积木放入槽位） */
export async function assembleBoard(assignments: Record<string, string | null>): Promise<AssembleResponse> {
  const res: any = await clientV1.post('/inspiration/assembly/assemble', { assignments });
  return (res?.data ?? res) as AssembleResponse;
}

/** 冲突检测 */
export async function checkConflicts(): Promise<ConflictCheckResult> {
  const res: any = await clientV1.post('/inspiration/assembly/conflict-check');
  return (res?.data ?? res) as ConflictCheckResult;
}

/**
 * 棋盘融合
 * @deprecated 已由融合工作台 V2 取代（POST /api/v1/fusion/sessions/{id}/generate）。
 *   V22.24 后旧 AssemblyBoard 拼装棋盘退役，此函数仅为历史兼容保留，新功能请勿调用。
 */
export async function fuseAssembly(req: AssemblyFuseRequest): Promise<FusionResponse> {
  const res: any = await clientV1.post('/inspiration/assembly/fuse', req, { timeout: 300000 });
  return (res?.data ?? res) as FusionResponse;
}

/** 获取拼装 Prompt（调试） */
export async function getAssemblyPrompt(): Promise<{ prompt: string }> {
  const res: any = await clientV1.post('/inspiration/assembly/prompt');
  return (res?.data ?? res) as { prompt: string };
}

/** 灵感系统统一 API 对象（便于统一导入） */
export const inspirationApi = {
  list: (params?: any) => clientV1.get('/inspiration/objects', { params }),
  create: (data: any) => clientV1.post('/inspiration/objects', data),
  search: (params: any) => clientV1.post('/inspiration/search', params),
  deconstruct: deconstructBook,
  deconstructBatch,
  deconstructFull,
  // 旧版融合接口（已弃用，保留兼容）
  fuse: fuseInspiration,
  getSaturation,
  fork: forkSeed,
  remix: remixSeed,
  batchFork,
  // V2 基因系统
  getGeneMatrix,
  extractGenes,
  getGeneBlocks,
  getBlocksByDimension,
  removeGeneBlock,
  clearGeneBlocks,
  getAssemblyBoard,
  assembleBoard,
  checkConflicts,
  fuseAssembly,
  getAssemblyPrompt,
};

/**
 * V26.6: 结构骨架借鉴——从拆书成果（事件卡+爽点节奏）生成用户自己故事的大纲草案。
 * 只借结构力学（事件节奏/爽点间隔/钩子布点/卷型），不复用原书内容。
 */
export async function borrowOutlineDraft(payload: {
  book_title: string;
  event_cards: any[];
  pacing?: any;
  blueprint?: any;
  user_idea?: string;
}): Promise<string> {
  const res: any = await clientV1.post('/inspiration/deconstruct/outline-borrow', payload, {
    timeout: 300000,
  });
  const d = unwrapPayload(res);
  return String(d?.data?.draft ?? d?.draft ?? '');
}
