import client from './client';

export interface ScannedSDFile {
  name: string;
  path: string;
  size_mb?: number;
  sizeMb?: number;
  ext?: string;
  model_mode?: 'diffusion' | 'checkpoint';
  modelMode?: 'diffusion' | 'checkpoint';
}

export interface RecommendedSDModelFile {
  role: string;
  filename: string;
  note: string;
  url?: string;
  size?: number;
  sha256?: string;
  installed?: boolean;
}

export interface RecommendedSDModel {
  id: string;
  name: string;
  badge: string;
  license: string;
  vram_required?: string;
  vramRequired?: string;
  recommended_resolution?: string;
  recommendedResolution?: string;
  size: string;
  best_for?: string;
  bestFor?: string;
  description: string;
  files: RecommendedSDModelFile[];
  installed_count?: number;
  installedCount?: number;
  total_files?: number;
  totalFiles?: number;
  is_complete?: boolean;
  isComplete?: boolean;
  missing_files?: string[];
  missingFiles?: string[];
  recommended_for_gpu?: boolean;
  recommendedForGpu?: boolean;
  default_steps?: number;
  defaultSteps?: number;
  default_cfg?: number;
  defaultCfg?: number;
  search_url?: string;
  searchUrl?: string;
}

export interface SDBinaryVariant {
  id: string;
  label: string;
  backendName: string;
}

export interface SDDownloadProgress {
  active: boolean;
  kind: string;
  targetId: string;
  stage: string;
  message: string;
  currentFile: string;
  fileIndex: number;
  fileTotal: number;
  downloadedBytes: number;
  totalBytes: number;
  percent: number;
  speedBps: number;
  error: string;
}

export interface SDEngineStatus {
  available: boolean;
  binaryPath: string;
  cudaReady: boolean;
  vulkanReady: boolean;
  backend: string;
  running: boolean;
  pid: number | null;
  port: number;
  baseUrl: string;
  activeModel: string;
  activeModelName: string;
  uptimeS: number;
  lowVramRecommended: boolean;
  gpuName: string;
  vramMb: number;
  vramTier: string;
  recommendedBinaryVariant: string;
  recommendedModelId: string;
  recommendedResolution: string;
  binaryVariants: SDBinaryVariant[];
  download: SDDownloadProgress;
  lastError: string;
  modelsDir: string;
  scannedModels: ScannedSDFile[];
  vaes: ScannedSDFile[];
  textEncoders: ScannedSDFile[];
  recommendedModels: RecommendedSDModel[];
}

function normalizeDownload(raw: any): SDDownloadProgress {
  const d = raw?.data?.data ?? raw?.data ?? raw ?? {};
  return {
    active: Boolean(d.active),
    kind: String(d.kind ?? ''),
    targetId: String(d.targetId ?? d.target_id ?? ''),
    stage: String(d.stage ?? 'idle'),
    message: String(d.message ?? ''),
    currentFile: String(d.currentFile ?? d.current_file ?? ''),
    fileIndex: Number(d.fileIndex ?? d.file_index ?? 0),
    fileTotal: Number(d.fileTotal ?? d.file_total ?? 0),
    downloadedBytes: Number(d.downloadedBytes ?? d.downloaded_bytes ?? 0),
    totalBytes: Number(d.totalBytes ?? d.total_bytes ?? 0),
    percent: Number(d.percent ?? 0),
    speedBps: Number(d.speedBps ?? d.speed_bps ?? 0),
    error: String(d.error ?? ''),
  };
}

function normalizeStatus(raw: any): SDEngineStatus {
  const d = raw?.data?.data ?? raw?.data ?? raw ?? {};
  const rawVariants = Array.isArray(d.binaryVariants ?? d.binary_variants)
    ? (d.binaryVariants ?? d.binary_variants)
    : [];
  return {
    available: Boolean(d.available),
    binaryPath: String(d.binaryPath ?? d.binary_path ?? ''),
    cudaReady: Boolean(d.cudaReady ?? d.cuda_ready),
    vulkanReady: Boolean(d.vulkanReady ?? d.vulkan_ready),
    backend: String(d.backend ?? 'CPU'),
    running: Boolean(d.running),
    pid: typeof d.pid === 'number' ? d.pid : null,
    port: Number(d.port ?? 18081),
    baseUrl: String(d.baseUrl ?? d.base_url ?? 'http://127.0.0.1:18081/v1'),
    activeModel: String(d.activeModel ?? d.active_model ?? ''),
    activeModelName: String(d.activeModelName ?? d.active_model_name ?? ''),
    uptimeS: Number(d.uptimeS ?? d.uptime_s ?? 0),
    lowVramRecommended: Boolean(d.lowVramRecommended ?? d.low_vram_recommended ?? true),
    gpuName: String(d.gpuName ?? d.gpu_name ?? ''),
    vramMb: Number(d.vramMb ?? d.vram_mb ?? 0),
    vramTier: String(d.vramTier ?? d.vram_tier ?? '6GB'),
    recommendedBinaryVariant: String(d.recommendedBinaryVariant ?? d.recommended_binary_variant ?? 'vulkan'),
    recommendedModelId: String(d.recommendedModelId ?? d.recommended_model_id ?? 'flux2_klein_4b_q4'),
    recommendedResolution: String(d.recommendedResolution ?? d.recommended_resolution ?? '768x1024'),
    binaryVariants: rawVariants.map((v: any) => ({
      id: String(v?.id ?? ''),
      label: String(v?.label ?? ''),
      backendName: String(v?.backendName ?? v?.backend_name ?? ''),
    })),
    download: normalizeDownload(d.download),
    lastError: String(d.lastError ?? d.last_error ?? ''),
    modelsDir: String(d.modelsDir ?? d.models_dir ?? ''),
    scannedModels: Array.isArray(d.scannedModels ?? d.scanned_models) ? (d.scannedModels ?? d.scanned_models) : [],
    vaes: Array.isArray(d.vaes) ? d.vaes : [],
    textEncoders: Array.isArray(d.textEncoders ?? d.text_encoders) ? (d.textEncoders ?? d.text_encoders) : [],
    recommendedModels: Array.isArray(d.recommendedModels ?? d.recommended_models) ? (d.recommendedModels ?? d.recommended_models) : [],
  };
}

export const sdEngineApi = {
  async status(): Promise<SDEngineStatus> {
    const res = await client.get('/sd-engine/status');
    return normalizeStatus(res);
  },
  async start(params: {
    modelPath: string;
    vaePath?: string;
    llmPath?: string;
    lowVram?: boolean;
  }): Promise<{ success: boolean; message?: string; status: SDEngineStatus }> {
    const res = await client.post(
      '/sd-engine/start',
      {
        model_path: params.modelPath,
        vae_path: params.vaePath || '',
        llm_path: params.llmPath || '',
        low_vram: params.lowVram,
      },
      { timeout: 150000 },
    ) as any;
    const body = res?.data && typeof res.data === 'object' && 'success' in res.data ? res.data : res;
    return {
      success: body?.success !== false,
      message: body?.message,
      status: normalizeStatus(body),
    };
  },
  async stop(): Promise<SDEngineStatus> {
    const res = await client.post('/sd-engine/stop');
    return normalizeStatus(res);
  },
  async downloadBinary(variant = 'auto'): Promise<{ success: boolean; message?: string; download: SDDownloadProgress }> {
    const res = await client.post('/sd-engine/download-binary', { variant }) as any;
    const body = res?.data && typeof res.data === 'object' && 'success' in res.data ? res.data : res;
    return {
      success: body?.success !== false,
      message: body?.message,
      download: normalizeDownload(body),
    };
  },
  async downloadModel(modelId: string): Promise<{ success: boolean; message?: string; download: SDDownloadProgress }> {
    const res = await client.post('/sd-engine/download', { model_id: modelId }) as any;
    const body = res?.data && typeof res.data === 'object' && 'success' in res.data ? res.data : res;
    return {
      success: body?.success !== false,
      message: body?.message,
      download: normalizeDownload(body),
    };
  },
  async downloadStatus(): Promise<SDDownloadProgress> {
    const res = await client.get('/sd-engine/download/status');
    return normalizeDownload(res);
  },
  async cancelDownload(): Promise<SDDownloadProgress> {
    const res = await client.post('/sd-engine/download/cancel');
    return normalizeDownload(res);
  },
  async openModelsDir(): Promise<void> {
    await client.post('/sd-engine/open-models-dir');
  },
};
