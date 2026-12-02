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

export interface RecommendedSDModel {
  id: string;
  name: string;
  badge: string;
  license: string;
  vram_required?: string;
  vramRequired?: string;
  size: string;
  best_for?: string;
  bestFor?: string;
  description: string;
  files: Array<{ role: string; filename: string; note: string }>;
  default_steps?: number;
  defaultSteps?: number;
  default_cfg?: number;
  defaultCfg?: number;
  search_url?: string;
  searchUrl?: string;
}

export interface SDEngineStatus {
  available: boolean;
  binaryPath: string;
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
  lastError: string;
  modelsDir: string;
  scannedModels: ScannedSDFile[];
  vaes: ScannedSDFile[];
  textEncoders: ScannedSDFile[];
  recommendedModels: RecommendedSDModel[];
}

function normalizeStatus(raw: any): SDEngineStatus {
  const d = raw?.data?.data ?? raw?.data ?? raw ?? {};
  return {
    available: Boolean(d.available),
    binaryPath: String(d.binaryPath ?? d.binary_path ?? ''),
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
    const res = await client.post('/sd-engine/start', {
      model_path: params.modelPath,
      vae_path: params.vaePath || '',
      llm_path: params.llmPath || '',
      low_vram: params.lowVram,
    }) as any;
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
  async openModelsDir(): Promise<void> {
    await client.post('/sd-engine/open-models-dir');
  },
};
