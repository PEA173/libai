import client, { aiClient } from './client';

/** 后端 /api/health/status 真实返回结构（修正版：app_db / crawler_db / redis 无 version 字段） */
export interface DbHealthInfo {
  exists: boolean;
  size_mb?: number;
  tables?: string[];
  row_counts?: Record<string, number>;
  error?: string;
}

export interface RedisHealthInfo {
  status: 'connected' | 'disconnected';
  used_memory_human?: string;
  error?: string;
}

export interface DiskHealthInfo {
  total_gb?: number;
  used_gb?: number;
  free_gb?: number;
  path?: string;
  error?: string;
}

export interface CacheHealthInfo {
  mode: 'external' | 'in_process';
  state: 'external_connected' | 'in_process' | 'external_unreachable' | 'external_conflict' | 'in_process_failed';
  label: string;
  summary: string;
  level: 'ok' | 'warning';
  is_problem: boolean;
  explicit_external: boolean;
  used_memory_human?: string;
}

export interface LocalEngineHealthInfo {
  state: 'running' | 'installed_not_running' | 'not_installed';
  label: string;
  summary: string;
  level: 'ok' | 'warning';
  is_problem: boolean;
  wanted: boolean;
  downloaded_count?: number;
  selected_local?: boolean;
  /** 模型真状态五态（与健康诊断同真源 health_state）：引擎在线 ≠ 有模型可用 */
  model_state?: 'no_model' | 'installed_not_loaded' | 'loading' | 'running' | 'engine_not_running' | 'engine_not_installed';
  model_label?: string;
  model_tone?: 'neutral' | 'processing' | 'success' | 'warning';
  installed_count?: number;
  loaded_count?: number;
  loaded_models?: string[];
}

export interface HealthStatus {
  app_db: DbHealthInfo;
  crawler_db: DbHealthInfo;
  redis: RedisHealthInfo;
  /** 与健康诊断同真源的缓存判定（进程内/外部）；旧后端可能缺失 */
  cache?: CacheHealthInfo;
  /** 与健康诊断同真源的本地引擎判定（运行中/已安装未启动/未安装） */
  local_engine?: LocalEngineHealthInfo;
  disk: DiskHealthInfo;
}

/** 诊断问题条目（健康诊断 2.0：支持四态、分层与三档修复） */
export interface HealthIssue {
  id: string;
  level: 'error' | 'warning' | 'incomplete';
  layer?: 'L0' | 'L1' | 'CLIENT';
  tier?: 'L1' | 'L2' | 'L3';
  title: string;
  detail: string;
  cause: string;
  impact?: string;
  evidence?: string;
  fixable: boolean;
  fix_action: string | null;
  fix_label?: string;
  needs_input: boolean;
  goto: string | null;
  guide?: string;
}

export interface HealthCheckRecord {
  id: string;
  title: string;
  layer: 'L0' | 'L1' | 'CLIENT';
  status: 'ok' | 'warning' | 'error' | 'incomplete';
  elapsed_ms: number;
  summary: string;
}

export interface DiagnoseResult {
  success: boolean;
  mode?: 'fast' | 'deep';
  healthy: boolean;
  checked_at: string;
  summary: { error: number; warning: number; ok: number; incomplete?: number };
  /** 按问题条目计的顶部计数（与问题列表一致，信息级不计） */
  issue_counts?: { error: number; warning: number; incomplete: number };
  checks?: HealthCheckRecord[];
  issues: HealthIssue[];
}

export interface RepairResult {
  success: boolean;
  verified?: boolean;
  after_status?: string | null;
  message: string;
  action?: string;
}

export interface HardwareDiagnostic {
  os: string;
  cpu_cores: number;
  ram_gb: number;
  gpu_name: string | null;
  vram_gb: number;
  ollama_status: string;
  registry_version: string;
  recommendations: Array<{
    name: string;
    ollama_tag: string;
    category: string;
    quantization: string;
    reason: string;
    command: string;
    score: number;
    status?: string;
    params_b?: number;
    required_vram_gb?: number;
    download_url?: string;
    tag_type?: string;
    [key: string]: unknown;
  }>;
}

export const healthApi = {
  getStatus: () => client.get('/health/status') as any,
  /** 运行分层诊断：fast（L0 秒级快检）或 deep（L0 + L1 深度探针） */
  diagnose: (mode: 'fast' | 'deep' = 'fast') =>
    client.get('/health/diagnose', { params: { mode } }) as any,
  /** 执行一键修复：传入后端 fix_action 中的动作标识 */
  repair: (action: string) => client.post('/health/repair', { action }) as any,
  rebuildFts: () => client.post('/health/rebuild-fts') as any,
  clearCache: () => client.post('/health/clear-cache') as any,
  testLlm: (modelName?: string) => aiClient.post('/health/test-llm', modelName ? { model_name: modelName } : undefined) as any,
  getHardwareDiagnostic: (forceRefresh = false) => client.get('/health/hardware-diagnostic', { params: { force_refresh: forceRefresh } }) as any,
  getVramStatus: () => client.get('/health/vram-status') as any,
  getWorkerPool: () => client.get('/health/worker-pool') as any,
  getVramProcesses: () => client.get('/health/vram-processes') as any,
  /** 批量强杀：传入同一程序的所有 PID（pids 数组），一次性全部释放 */
  killVramProcess: (pids: number[]) => client.post('/health/vram-kill', { pids }) as any,
  getDiskSpace: () => client.get('/health/disk-space') as any,
  /** 读取 GGUF 文件头元数据（模型名称/上下文长度等），用于本地模型自动识别 */
  detectGguf: (filePath: string) => client.post('/ai/models/detect-gguf', { file_path: filePath }) as any,
  /** 查询本地 Ollama 服务运行状态与已加载模型 */
  getOllamaStatus: () => client.get('/ollama/status') as any,
  /** 卸载 Ollama 模型，释放显存 */
  unloadOllamaModel: (modelName: string) => client.post('/ollama/unload', { model_name: modelName }) as any,
  /** 手动拉起本地 Ollama 服务（调用方自行提示，避免 axios 拦截器重复弹窗） */
  startOllamaService: () => client.post('/ollama/start', undefined, { headers: { 'X-Silent-Error': '1' } }) as any,
  /** 测试 Ollama 模型连通性与单次延迟 */
  testOllamaModel: (modelName: string) => client.post('/ollama/test', { model_name: modelName }) as any,
};

export interface OllamaStatusData {
  is_running: boolean;
  is_embedded?: boolean;
  pid?: number | null;
  url?: string;
  port?: number;
  models?: string[];
  running_models?: string[];
  model_count?: number;
  models_dir?: string;
}

export interface VramStatusData {
  gpu_name: string;
  total_vram_gb: number;
  used_vram_gb: number;
  free_vram_gb: number;
  effective_free_vram_gb: number;
  level: 'none' | 'critical' | 'low' | 'medium' | 'high';
  color: string;
  text: string;
  driver_version?: string;
  cuda_version?: string;
  ollama_service_online?: boolean;
  model_name?: string | null;
  model_size_gb?: number;
  model_vram_gb?: number;
  model_sys_ram_gb?: number;
  total_used_gb?: number;
  inference_mode?: 'gpu' | 'cpu' | 'idle';
  has_gpu?: boolean;
}
