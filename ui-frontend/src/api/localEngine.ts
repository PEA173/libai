/**
 * 本地推理引擎状态客户端（T-017）
 *
 * 数据源：GET /ollama/engines（axios baseURL 已是 /api，路径里禁止再写 /api）。
 * 后端返回 snake_case，本模块统一映射为 camelCase 供页面使用；
 * 映射时逐字段兜底，后端缺字段也不会让页面炸掉。
 */
import client, { aiClient } from './client';
import { unwrapPayload } from './unwrap';
import { healthApi } from './health';

/**
 * 引擎三态（后端 engine_state）：
 * - not_listening：端口没监听 → 引擎未启动
 * - warming_up：端口有监听但接口没就绪 → 正在预热（冷启动），页面自动重试
 * - ready：接口已就绪
 * - conflict：端口被其他程序占用（真冲突）
 */
export type EngineState = 'not_listening' | 'warming_up' | 'ready' | 'conflict' | 'unknown';

/**
 * 这次用的引擎可执行文件是哪一份（后端 binary_source）：
 * - embedded：随软件走的那份（bin/ollama.exe，旧包）
 * - downloaded：可选引擎一键下载的那份（data/engines/ollama/）
 * - system：用户机器上自己装的 Ollama（自有引擎缺失时的兜底）
 * - missing：都没有 → 引擎未就绪，可在可选引擎区一键下载
 * - unknown：旧后端没给这个字段，页面不猜，退回 binaryPresent 判断
 */
export type EngineBinarySource = 'embedded' | 'downloaded' | 'system' | 'missing' | 'unknown';

/**
 * GPU 层卸载情况（对应后端 gpu_layers 字段）：
 * - llama_server：本项目自己决定 -ngl，所以有确切层数；
 * - ollama：层数由 Ollama 自己分派，后端返回 null，前端不要编造 0。
 */
export interface GpuLayersInfo {
  /** 已卸载到显存的层数 */
  offloaded: number;
  /** 模型总层数 */
  total: number;
  /** true = 按可用显存估算出来的层数；false = 配置里明确指定 */
  estimated: boolean;
}

/**
 * Flash Attention 的真实生效状态（后端 flash_attn）：
 * - on / off：本机实际生效与否；
 * - unsupported：显卡架构低于 SM7.0（如 GTX 10 系），这一项在本机不生效；
 * - unknown：后端没给这个字段（旧版本），前端不猜。
 */
export type FlashAttnState = 'on' | 'off' | 'unsupported' | 'unknown';

/**
 * 这次到底用什么在跑（对应后端 accel 字段，T-188）：
 * - cpu / cuda / vulkan 是探测结论，不是配置口号；
 * - gpuLayers 为 -1 表示层由引擎自己分派（本项目读不到确切层数），0 才是「没用显存」；
 * - reason 是后端给的人话理由（含显卡型号 / 显存 / 驱动 / 缺哪个库）；
 * - verifiedBy 只有引擎真的起来并真跑过一次推理后才是 runtime，否则一律 probe。
 */
export type AccelKind = 'cpu' | 'cuda' | 'vulkan';
export type AccelVerifiedBy = 'runtime' | 'probe';

export interface EngineAccel {
  kind: AccelKind;
  /** 卸载到显存的层数；-1 = 由引擎自行分派，本项目读不到 */
  gpuLayers: number;
  /** 为什么这么选（后端原话） */
  reason: string;
  verifiedBy: AccelVerifiedBy;
}

/** 进程内缓存的最近一次实测吞吐（对应后端 last_benchmark 字段） */
export interface BenchmarkRecord {
  tokensPerSecond: number;
  /** 后端记录的测速时间（ISO 形式字符串） */
  at: string;
  model: string;
}

/** 单套运行时的状态（llama_server / ollama 各一条） */
export interface EngineInfo {
  name: 'llama_server' | 'ollama';
  label: string;
  running: boolean;
  port: number;
  host: string;
  baseUrl: string;
  pid: number | null;
  processName: string;
  uptimeSeconds: number | null;
  binaryPresent: boolean;
  binaryPath: string;
  /** 用的哪一份引擎文件（backend binary_source）；unknown = 后端没给，不猜 */
  binarySource: EngineBinarySource;
  model: string | null;
  loadedModels: string[];
  installedModels: string[];
  portOpen: boolean;
  error: string | null;
  /** 三态判定结果（后端 engine_state），旧后端缺字段时为 unknown */
  engineState: EngineState;
  /** 端口监听者是否就是本引擎：false 才是真端口冲突，null 表示确认不了（继续重试） */
  listenerIsEngine: boolean | null;
  /** 本次探测的 HTTP 尝试次数（预热时会 >1） */
  probeAttempts: number;
  /** RuntimeManager 的进程内生命周期状态（READY / STOPPED / STARTING…），不可用时为 null */
  runtimeState: string | null;
  /** GPU 层卸载：null 表示由 Ollama 自行分派（后端不谎报层数） */
  gpuLayers: GpuLayersInfo | null;
  /** Flash Attention 真实状态；旧后端缺字段时为 unknown */
  flashAttn: FlashAttnState;
  /** 本进程最近一次实测结果；没测过为 null */
  lastBenchmark: BenchmarkRecord | null;
  /** 这次到底用什么在跑（后端 accel）；旧后端没这个字段时为 null，页面不猜 */
  accel: EngineAccel | null;
}

/** 显存水位（来自 vram_detector.get_vram_status_bar_cached） */
export interface VramInfo {
  gpuName: string;
  totalVramGb: number;
  usedVramGb: number;
  freeVramGb: number;
  effectiveFreeVramGb: number;
  level: string;
  text: string;
  hasGpu: boolean;
  modelName: string;
  inferenceMode: string;
}

/**
 * 推荐模型的一个下载文件。
 * ModelScope 上较大的量化版本会按 -0000N-of-0000M 分片发布，此时一条推荐对应多个文件，
 * 逐片给出链接，不能拼一个单文件 URL（那个 URL 会 404）。
 */
export interface RecommendationFile {
  filename: string;
  downloadUrl: string;
  /** 分片序号（从 1 开始）；单文件模型为 null */
  shardIndex: number | null;
  /** 分片总数；单文件模型为 1 */
  shardCount: number;
}

export interface RecommendationUseCase {
  key: string;
  label: string;
}

/** 按显存档位推荐的 GGUF（来自 model_recommend_engine.get_recommendations） */
export interface RecommendedModel {
  name: string;
  zone: string;
  zoneLabel: string;
  useCases?: RecommendationUseCase[];
  tag: string;
  params: string;
  /** 模型体积近似（GB） */
  sizeGb: number;
  /** 预计显存占用（体积 + 8K 上下文 KV 开销，GB） */
  vramEstimateGb: number;
  fitsFreeVram: boolean;
  downloadUrl: string;
  repoPath: string;
  description: string;
  /** 全部下载文件（分片模型长度 ≥ 2） */
  files: RecommendationFile[];
  /** 是否分片发布：为 true 时前端必须逐片渲染，不能只给一个按钮 */
  isSharded: boolean;
  /** 分片总数 */
  shardCount: number;
}

export interface DownloadedModel {
  filename: string;
  sizeGb: number | null;
  source: 'gguf_file' | 'ollama' | string;
}

export interface ModelsScan {
  ggufCount: number;
  ollamaModelsDir: string;
  /** 模型目录是否真在软件目录内（后端算好，前端只照抄路径，不自己拼） */
  ollamaModelsDirInAppDir: boolean;
  ollamaModelsFromTags: number;
  ollamaModelsFromFiles: number;
  ollamaTagsOk: boolean;
  /** 清单是否可信：引擎在线或磁盘 manifests 可读。为 false 时「空」不可当真空态 */
  listAuthoritative: boolean;
}

export interface GpuRuntimeStatus {
  state:
    | 'idle'
    | 'checking'
    | 'downloading_vulkan'
    | 'vulkan_ready'
    | 'downloading_cuda'
    | 'cuda_ready'
    | 'skipped'
    | 'error'
    | string;
  stage: string;
  percent: number;
  downloadedMb: number;
  totalMb: number;
  message: string;
  runtimeDir: string;
  ollamaVersion: string;
  installedTiers: string[];
  recommendedCudaTier: string | null;
}

export interface LocalEngineSnapshot {
  generatedAt: string;
  engines: EngineInfo[];
  active: { activeModel: string | null; provider: string | null; engine: string | null };
  vram: VramInfo;
  recommendations: RecommendedModel[];
  downloadedModels: DownloadedModel[];
  hasDownloadedModels: boolean;
  modelsScan: ModelsScan;
  ollamaPerf: { kvCacheType: string; flashAttentionEnabled: boolean; flashAttentionSupported: boolean };
  gpuRuntime?: GpuRuntimeStatus | null;
  warnings: string[];
}

const str = (v: unknown, fallback = ''): string => (typeof v === 'string' ? v : fallback);
const num = (v: unknown, fallback = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const bool = (v: unknown, fallback = false): boolean => (typeof v === 'boolean' ? v : fallback);
const strArray = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];

const ENGINE_STATES: EngineState[] = ['not_listening', 'warming_up', 'ready', 'conflict'];
const FLASH_ATTN_STATES: FlashAttnState[] = ['on', 'off', 'unsupported'];

const mapFlashAttn = (value: unknown): FlashAttnState => {
  const text = typeof value === 'string' ? value : '';
  return (FLASH_ATTN_STATES as string[]).includes(text) ? (text as FlashAttnState) : 'unknown';
};

/** gpu_layers 逐字段兜底：字段缺失或层数不成立时一律当"读不到"（null），不当 0 */
function mapGpuLayers(raw: Record<string, any> | null | undefined): GpuLayersInfo | null {
  if (!raw || typeof raw !== 'object') return null;
  const offloaded = num(raw.offloaded, -1);
  const total = num(raw.total, -1);
  if (offloaded < 0 || total <= 0 || offloaded > total) return null;
  return { offloaded, total, estimated: bool(raw.estimated) };
}

const ACCEL_KINDS: AccelKind[] = ['cpu', 'cuda', 'vulkan'];
const ACCEL_VERIFIED: AccelVerifiedBy[] = ['runtime', 'probe'];

/**
 * accel 逐字段兜底：
 * - kind 不认识 → null（不把未知后端说成 CPU）；
 * - gpu_layers 不是整数 → null（读不到就别显示）；
 * - verified_by 不认识 → 一律 probe（绝不把「没验证」当「已验证」）。
 */
function mapAccel(raw: Record<string, any> | null | undefined): EngineAccel | null {
  if (!raw || typeof raw !== 'object') return null;
  const kind = ACCEL_KINDS.includes(raw.kind) ? (raw.kind as AccelKind) : null;
  if (!kind) return null;
  const layers = num(raw.gpu_layers, NaN);
  if (!Number.isInteger(layers)) return null;
  return {
    kind,
    gpuLayers: layers,
    reason: str(raw.reason),
    verifiedBy: ACCEL_VERIFIED.includes(raw.verified_by) ? (raw.verified_by as AccelVerifiedBy) : 'probe',
  };
}

/** last_benchmark 逐字段兜底：没有可用吞吐值就当没测过 */
function mapBenchmarkRecord(raw: Record<string, any> | null | undefined): BenchmarkRecord | null {
  if (!raw || typeof raw !== 'object') return null;
  const tokensPerSecond = num(raw.tokens_per_second, -1);
  if (tokensPerSecond < 0) return null;
  return {
    tokensPerSecond,
    at: str(raw.at),
    model: str(raw.model),
  };
}

const ENGINE_BINARY_SOURCES: EngineBinarySource[] = ['embedded', 'downloaded', 'system', 'missing'];

const mapEngineState = (value: unknown): EngineState => {
  const text = typeof value === 'string' ? value : '';
  return (ENGINE_STATES as string[]).includes(text) ? (text as EngineState) : 'unknown';
};

const mapBinarySource = (value: unknown): EngineBinarySource => {
  const text = typeof value === 'string' ? value : '';
  return (ENGINE_BINARY_SOURCES as string[]).includes(text) ? (text as EngineBinarySource) : 'unknown';
};

function mapEngine(raw: Record<string, any> | null | undefined): EngineInfo {
  return {
    name: raw?.name === 'ollama' ? 'ollama' : 'llama_server',
    label: str(raw?.label, raw?.name === 'ollama' ? 'Ollama' : 'llama-server'),
    running: bool(raw?.running),
    port: num(raw?.port),
    host: str(raw?.host),
    baseUrl: str(raw?.base_url),
    pid: typeof raw?.pid === 'number' ? raw.pid : null,
    processName: str(raw?.process_name),
    uptimeSeconds: typeof raw?.uptime_seconds === 'number' ? raw.uptime_seconds : null,
    binaryPresent: bool(raw?.binary_present),
    binaryPath: str(raw?.binary_path),
    binarySource: mapBinarySource(raw?.binary_source),
    model: typeof raw?.model === 'string' ? raw.model : null,
    loadedModels: strArray(raw?.loaded_models),
    installedModels: strArray(raw?.installed_models),
    portOpen: bool(raw?.port_open),
    error: typeof raw?.error === 'string' && raw.error ? raw.error : null,
    engineState: mapEngineState(raw?.engine_state),
    listenerIsEngine: typeof raw?.listener_is_engine === 'boolean' ? raw.listener_is_engine : null,
    probeAttempts: num(raw?.probe_attempts),
    runtimeState: typeof raw?.runtime_state === 'string' ? raw.runtime_state : null,
    gpuLayers: mapGpuLayers(raw?.gpu_layers),
    flashAttn: mapFlashAttn(raw?.flash_attn),
    lastBenchmark: mapBenchmarkRecord(raw?.last_benchmark),
    accel: mapAccel(raw?.accel),
  };
}

function mapRecommendationFile(raw: Record<string, any> | null | undefined): RecommendationFile {
  return {
    filename: str(raw?.filename),
    downloadUrl: str(raw?.download_url),
    shardIndex: typeof raw?.shard_index === 'number' ? raw.shard_index : null,
    shardCount: num(raw?.shard_count, 1) || 1,
  };
}

function mapRecommendation(raw: Record<string, any> | null | undefined): RecommendedModel {
  const files: RecommendationFile[] = Array.isArray(raw?.files)
    ? raw.files.map(mapRecommendationFile).filter((f: RecommendationFile) => !!f.downloadUrl)
    : [];
  const downloadUrl = str(raw?.download_url) || files[0]?.downloadUrl || '';
  return {
    name: str(raw?.name),
    zone: str(raw?.zone),
    zoneLabel: str(raw?.zone_label),
    useCases: Array.isArray(raw?.use_cases)
      ? raw.use_cases
          .filter((u: any) => typeof u?.key === 'string' && typeof u?.label === 'string')
          .map((u: any) => ({ key: u.key, label: u.label }))
      : undefined,
    tag: str(raw?.tag),
    params: str(raw?.params),
    sizeGb: num(raw?.size_gb),
    vramEstimateGb: num(raw?.vram_estimate_gb),
    fitsFreeVram: bool(raw?.fits_free_vram, true),
    downloadUrl,
    repoPath: str(raw?.repo_path),
    description: str(raw?.description),
    files,
    isSharded: bool(raw?.is_sharded) || files.length > 1,
    shardCount: num(raw?.shard_count, files.length || 1) || 1,
  };
}

/** 后端快照 → 页面模型。导出是为了让「字段来自后端、不是前端写死」这件事可被单测钉死。 */
export function mapLocalEngineSnapshot(raw: Record<string, any> | null | undefined): LocalEngineSnapshot {
  const vram = raw?.vram ?? {};
  const scan = raw?.models_scan ?? {};
  const active = raw?.active ?? {};
  const perf = raw?.ollama_perf ?? {};
  const engines = Array.isArray(raw?.engines) ? raw.engines.map(mapEngine) : [];
  const recommendations = Array.isArray(raw?.recommendations) ? raw.recommendations.map(mapRecommendation) : [];
  const downloadedModels: DownloadedModel[] = Array.isArray(raw?.downloaded_models)
    ? raw.downloaded_models
        .filter((m: Record<string, any>) => typeof m?.filename === 'string')
        .map((m: Record<string, any>) => ({
          filename: m.filename,
          sizeGb: typeof m.size_gb === 'number' ? m.size_gb : null,
          source: str(m.source, 'ollama'),
        }))
    : [];

  return {
    generatedAt: str(raw?.generated_at),
    engines,
    active: {
      activeModel: typeof active.active_model === 'string' ? active.active_model : null,
      provider: typeof active.provider === 'string' ? active.provider : null,
      engine: typeof active.engine === 'string' ? active.engine : null,
    },
    vram: {
      gpuName: str(vram.gpu_name, '未检测到独立显卡'),
      totalVramGb: num(vram.total_vram_gb),
      usedVramGb: num(vram.used_vram_gb),
      freeVramGb: num(vram.free_vram_gb),
      effectiveFreeVramGb: num(vram.effective_free_vram_gb),
      level: str(vram.level, 'unknown'),
      text: str(vram.text, '显存状态未知'),
      hasGpu: bool(vram.has_gpu),
      modelName: str(vram.model_name),
      inferenceMode: str(vram.inference_mode, 'idle'),
    },
    recommendations,
    downloadedModels,
    hasDownloadedModels: bool(raw?.has_downloaded_models),
    modelsScan: {
      ggufCount: num(scan.gguf_count),
      ollamaModelsDir: str(scan.ollama_models_dir),
      ollamaModelsDirInAppDir: bool(scan.ollama_models_dir_in_app_dir),
      ollamaModelsFromTags: num(scan.ollama_models_from_tags),
      ollamaModelsFromFiles: num(scan.ollama_models_from_files),
      ollamaTagsOk: bool(scan.ollama_tags_ok),
      listAuthoritative: bool(scan.list_authoritative),
    },
    ollamaPerf: {
      kvCacheType: str(perf.kv_cache_type, 'q8_0'),
      flashAttentionEnabled: bool(perf.flash_attention_enabled),
      flashAttentionSupported: bool(perf.flash_attention_supported),
    },
    gpuRuntime:
      raw?.gpu_runtime && typeof raw.gpu_runtime === 'object'
        ? {
            state: str(raw.gpu_runtime.state, 'idle'),
            stage: str(raw.gpu_runtime.stage),
            percent: num(raw.gpu_runtime.percent),
            downloadedMb: num(raw.gpu_runtime.downloaded_mb),
            totalMb: num(raw.gpu_runtime.total_mb),
            message: str(raw.gpu_runtime.message),
            runtimeDir: str(raw.gpu_runtime.runtime_dir),
            ollamaVersion: str(raw.gpu_runtime.ollama_version),
            installedTiers: strArray(raw.gpu_runtime.installed_tiers),
            recommendedCudaTier:
              typeof raw.gpu_runtime.recommended_cuda_tier === 'string'
                ? raw.gpu_runtime.recommended_cuda_tier
                : null,
          }
        : null,
    warnings: strArray(raw?.warnings),
  };
}

/**
 * 读取引擎状态快照。
 * timeoutMs 默认 20s：显卡探测 + 端口探测串行最多约 6s，留足余量。
 */
export async function fetchLocalEngineSnapshot(options?: {
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<LocalEngineSnapshot> {
  const res = await client.get('/ollama/engines', {
    signal: options?.signal,
    timeout: options?.timeoutMs ?? 20000,
  });
  const payload = unwrapPayload(res);
  if (!payload || typeof payload !== 'object') {
    throw new Error('引擎状态接口没有返回内容');
  }
  return mapLocalEngineSnapshot(payload as Record<string, any>);
}

/** 点击「换一批」时实时从 ModelScope 拉取更多最新 GGUF 模型 */
export async function fetchMoreRecommendations(params: {
  query?: string;
  zone?: string;
  page?: number;
  limit?: number;
  fitOnly?: boolean;
  exclude?: string[];
}): Promise<RecommendedModel[]> {
  const res = await client.get('/ollama/recommendations/more', {
    params: {
      query: params.query || '',
      zone: params.zone || 'all',
      page: params.page ?? 1,
      limit: params.limit ?? 8,
      fit_only: params.fitOnly ?? false,
      exclude: (params.exclude || []).join(','),
    },
    timeout: 20000,
  });
  const payload = unwrapPayload(res);
  const items = Array.isArray(payload?.items) ? payload.items : [];
  return items.map(mapRecommendation);
}

/** ollama 的写操作复用既有 healthApi（不另造端点）：拉起引擎 */
export const startOllamaEngine = () => healthApi.startOllamaService();
/** ollama 的写操作复用既有 healthApi：卸载已加载模型以释放显存 */
export const unloadOllamaModel = (modelName: string) => healthApi.unloadOllamaModel(modelName);

/** 手动触发或重试 Ollama 两阶段 GPU 加速库补齐（Vulkan → CUDA，保存在软件数据目录内） */
export async function installOllamaGpuRuntime(mode: 'auto' | 'vulkan' | 'cuda' = 'auto') {
  return client.post('/ollama/gpu-runtime/install', { mode });
}

/* ===================== 实测 tok/s（POST /ollama/benchmark） ===================== */

/** 实测吞吐结果（后端 success=true 时的 data） */
export interface BenchmarkResult {
  engine: string;
  model: string;
  tokens: number;
  seconds: number;
  tokensPerSecond: number;
  /** tokens 是否为应用层估算（引擎没回 usage 时后端会估算） */
  tokensEstimated: boolean;
}

/** 测速失败分类：前端按类给不同的人话，不一律「失败了」 */
export type BenchmarkFailureKind = 'not_running' | 'timeout' | 'cancelled' | 'unknown_engine' | 'other';

export type BenchmarkOutcome =
  | { ok: true; result: BenchmarkResult }
  | { ok: false; kind: BenchmarkFailureKind; message: string };

/** 后端自己 60s 取消，这里留更长的客户端预算，好让后端的超时原因先回来 */
const BENCHMARK_REQUEST_TIMEOUT_MS = 120000;

const BENCHMARK_NOT_RUNNING_RE = /未在运行|没在运行|请先启动|未加载任何模型/;
const BENCHMARK_TIMEOUT_RE = /超时|timeout/i;
const BENCHMARK_UNKNOWN_ENGINE_RE = /未知引擎/;

function classifyBenchmarkFailure(message: string): BenchmarkFailureKind {
  if (BENCHMARK_NOT_RUNNING_RE.test(message)) return 'not_running';
  if (BENCHMARK_TIMEOUT_RE.test(message)) return 'timeout';
  if (BENCHMARK_UNKNOWN_ENGINE_RE.test(message)) return 'unknown_engine';
  return 'other';
}

const mapBenchmarkResult = (raw: Record<string, any> | null | undefined): BenchmarkResult | null => {
  if (!raw || typeof raw !== 'object') return null;
  const tokens = num(raw.tokens, -1);
  const seconds = num(raw.seconds, -1);
  const tokensPerSecond = num(raw.tokens_per_second, -1);
  if (tokens <= 0 || seconds <= 0 || tokensPerSecond < 0) return null;
  return {
    engine: str(raw.engine),
    model: str(raw.model),
    tokens,
    seconds,
    tokensPerSecond,
    tokensEstimated: bool(raw.tokens_estimated),
  };
};

/**
 * 对**已在运行**的引擎实测一次吞吐。
 *
 * 语义红线（后端已定）：本端点只测已在运行的引擎，**不会启动引擎**。
 * 因此失败不抛异常，而是返回 outcome，调用方按 kind 说人话：
 * 未运行 / 超时 / 取消 / 未知引擎 分开讲，不给一句含糊的「失败了」。
 */
export async function runEngineBenchmark(options: {
  engine: 'llama_server' | 'ollama';
  model?: string | null;
  maxTokens?: number;
  signal?: AbortSignal;
}): Promise<BenchmarkOutcome> {
  const body: Record<string, unknown> = { engine: options.engine };
  if (options.model) body.model = options.model;
  if (typeof options.maxTokens === 'number' && options.maxTokens > 0) body.max_tokens = options.maxTokens;

  try {
    const res = await aiClient.post('/ollama/benchmark', body, {
      signal: options.signal,
      timeout: BENCHMARK_REQUEST_TIMEOUT_MS,
      // 后端的失败原因由引擎卡片自己用人话展示，不要再多弹一条全局 toast
      headers: { 'X-Silent-Error': '1' },
    });
    const envelope = res && typeof res === 'object' ? (res as Record<string, any>) : null;
    const rawData = envelope?.data ?? (envelope && 'tokens_per_second' in envelope ? envelope : null);
    if (envelope?.success === true) {
      const result = mapBenchmarkResult(rawData);
      if (!result) {
        return { ok: false, kind: 'other', message: '后端说测速成功，但结果字段不完整（缺 tokens / seconds / tokens_per_second）' };
      }
      return { ok: true, result };
    }
    const message = str(envelope?.message, '测速失败（后端没有给出原因）');
    return { ok: false, kind: classifyBenchmarkFailure(message), message };
  } catch (err: unknown) {
    const e = err as { code?: string; name?: string; message?: string };
    const cancelled = e?.code === 'ERR_CANCELED' || e?.name === 'AbortError';
    if (cancelled) {
      return { ok: false, kind: 'cancelled', message: '已取消本次测速（引擎本身没有被中断）' };
    }
    const message = String(e?.message ?? err ?? '测速请求失败');
    return { ok: false, kind: classifyBenchmarkFailure(message), message };
  }
}

/* ===================== 可选本地引擎（strata）：引擎 + 固定目录模型 ===================== */

/** 探测四态（后端 state）：未检测到 / 已连接 / 连接失败 / 本机没有可用显卡 */
export type StrataProbeState =
  | 'not_detected'
  | 'connected'
  | 'failed'
  | 'unavailable_no_gpu'
  | 'unavailable_driver';
/** 引擎进程状态（后端 engine_state） */
export type StrataProcessState =
  | 'running'
  | 'stopped'
  | 'crashed'
  | 'no_gpu'
  | 'not_installed'
  | 'failed';

/** 固定目录 data/models/strata/<name>/ 里的一个模型（后端扫盘结果，前端不猜） */
export interface StrataLocalModel {
  name: string;
  fileCount: number;
  sizeGb: number;
}

export interface StrataEngineStatus {
  probeState: StrataProbeState;
  message: string;
  /** /v1/models 读到的模型名（引擎自己报的） */
  models: string[];
  modelCount: number;
  /** 固定目录里真实存在的模型目录 */
  localModels: StrataLocalModel[];
  /** 固定目录（软件内相对路径） */
  modelsDir: string;
  baseUrl: string;
  configuredBaseUrl: string;
  selectedModel: string;
  gpuAvailable: boolean | null;
  /** 驱动/显卡能力够不够跑随包变体；false = 太老（用不了），null = 没测出来 */
  driverOk: boolean | null;
  gpuName: string;
  variant: string;
  engineInstalled: boolean;
  processState: StrataProcessState;
  processMessage: string;
  pid: number | null;
  /** 后端算好的「能不能用」：没有可用显卡、或固定路径里没有引擎文件 ⇒ false（整块不展示） */
  available: boolean;
  timeoutS: number;
}

const PROBE_STATES: StrataProbeState[] = [
  'not_detected', 'connected', 'failed', 'unavailable_no_gpu', 'unavailable_driver',
];
const PROCESS_STATES: StrataProcessState[] = [
  'running', 'stopped', 'crashed', 'no_gpu', 'not_installed', 'failed',
];

const mapProbeState = (value: unknown): StrataProbeState => {
  const text = typeof value === 'string' ? value : '';
  return (PROBE_STATES as string[]).includes(text) ? (text as StrataProbeState) : 'failed';
};

const mapProcessState = (value: unknown): StrataProcessState => {
  const text = typeof value === 'string' ? value : '';
  return (PROCESS_STATES as string[]).includes(text) ? (text as StrataProcessState) : 'stopped';
};

/** 后端状态 → 页面模型（逐字段兜底；字段缺失也不让页面炸） */
export function mapStrataStatus(raw: Record<string, any> | null | undefined): StrataEngineStatus {
  const localModels: StrataLocalModel[] = Array.isArray(raw?.local_models)
    ? raw.local_models
        .filter((m: Record<string, any>) => typeof m?.name === 'string' && m.name)
        .map((m: Record<string, any>) => ({
          name: str(m.name),
          fileCount: num(m.file_count),
          sizeGb: num(m.size_gb),
        }))
    : [];
  return {
    probeState: mapProbeState(raw?.state),
    message: str(raw?.message),
    models: strArray(raw?.models),
    modelCount: num(raw?.model_count),
    localModels,
    modelsDir: str(raw?.models_dir),
    baseUrl: str(raw?.base_url),
    configuredBaseUrl: str(raw?.configured_base_url),
    selectedModel: str(raw?.selected_model),
    gpuAvailable: typeof raw?.gpu_available === 'boolean' ? raw.gpu_available : null,
    driverOk: typeof raw?.driver_ok === 'boolean' ? raw.driver_ok : null,
    gpuName: str(raw?.gpu_name),
    variant: str(raw?.variant),
    engineInstalled: bool(raw?.engine_installed),
    processState: mapProcessState(raw?.engine_state),
    processMessage: str(raw?.process_state_message, str(raw?.engine_process?.message)),
    pid: typeof raw?.engine_process?.pid === 'number' ? raw.engine_process.pid : null,
    available: bool(raw?.available),
    timeoutS: num(raw?.timeout_s, 2),
  };
}

const STRATA_REQUEST_TIMEOUT_MS = 8000;

const unwrapStrata = (res: unknown): Record<string, any> | null => {
  const envelope = res && typeof res === 'object' ? (res as Record<string, any>) : null;
  return unwrapPayload(envelope) as Record<string, any> | null;
};

/** 读引擎状态：探测（≤2s）+ 显卡 + 变体 + 固定目录模型。 */
export async function fetchStrataEngineStatus(options?: {
  signal?: AbortSignal;
}): Promise<StrataEngineStatus> {
  const res = await client.get('/ai/engines/strata/status', {
    signal: options?.signal,
    timeout: STRATA_REQUEST_TIMEOUT_MS,
    headers: { 'X-Silent-Error': '1' },
  });
  return mapStrataStatus(unwrapStrata(res));
}

/** 保存引擎地址 / 选中的模型（落 runtimeConfig），并立刻拿到一次新的探测结果。 */
export async function saveStrataEngineConfig(payload: {
  baseUrl?: string;
  model?: string;
}): Promise<StrataEngineStatus> {
  const body: Record<string, unknown> = {};
  if (typeof payload.baseUrl === 'string') body.baseUrl = payload.baseUrl;
  if (typeof payload.model === 'string') body.model = payload.model;
  const res = await client.post('/ai/engines/strata/config', body, {
    timeout: STRATA_REQUEST_TIMEOUT_MS,
    headers: { 'X-Silent-Error': '1' },
  });
  return mapStrataStatus(unwrapStrata(res));
}

/** 启动随包的本地引擎（只起一个：已经在跑就复用）。 */
export async function startStrataEngine(options?: {
  variant?: string;
}): Promise<{ processState: StrataProcessState; message: string; pid: number | null; reused: boolean }> {
  const body: Record<string, unknown> = {};
  if (options?.variant) body.variant = options.variant;
  const res = await aiClient.post('/ai/engines/strata/start', body, {
    timeout: 120000,
    headers: { 'X-Silent-Error': '1' },
  });
  const raw = unwrapStrata(res);
  return {
    processState: mapProcessState(raw?.engine_state),
    message: str(raw?.message),
    pid: typeof raw?.pid === 'number' ? raw.pid : null,
    reused: bool(raw?.reused),
  };
}

/** 收掉本地引擎进程（退出软件时后端也会自动收）。 */
export async function stopStrataEngine(): Promise<{ processState: StrataProcessState; message: string }> {
  const res = await client.post('/ai/engines/strata/stop', {}, {
    timeout: STRATA_REQUEST_TIMEOUT_MS,
    headers: { 'X-Silent-Error': '1' },
  });
  const raw = unwrapStrata(res);
  return {
    processState: mapProcessState(raw?.engine_state),
    message: str(raw?.message),
  };
}


